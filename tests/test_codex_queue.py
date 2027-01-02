# -*- coding: utf-8 -*-
"""Codex 0.180+ desktop live queue channel (``codex queue``) regression tests.

Covers branch ``feature/codex-desktop-live-queue``:
- ``_desktop_thread_locked`` distinguishes a live Win32/POSIX writer lock
  from a stale leftover ``.lock`` file;
- ``send_codex`` routes an open desktop thread to ``codex queue`` when no
  app-server daemon is reachable, and never queues into a cold thread;
- ``resume_codex`` falls back to ``codex queue`` instead of colliding with
  the desktop writer lock;
- ``hcb room send`` treats cold Codex members as ``stored_for_pull`` without
  ``--resume`` and cold-wakes them with ``--resume``.
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import support

TID = "01a2bfc9-b9cb-7b03-843e-bd27bc500ec9"
TID_COLD = "01a2bfc9-b9cb-7b03-843e-bd27bc500ec8"
QUEUED_ID = "11111111-2222-3333-4444-555555555555"
RECEIPT = ("Queued message %s for thread %s.\n" % (QUEUED_ID, TID)).encode("utf-8")


def _make_queue_db(path, rows):
    con = sqlite3.connect(path)
    try:
        con.execute(
            "CREATE TABLE IF NOT EXISTS queued_items ("
            "id TEXT PRIMARY KEY, thread_id TEXT, payload_json TEXT, "
            "queue_order INTEGER, created_at_ms INTEGER, updated_at_ms INTEGER)")
        for row in rows:
            con.execute(
                "INSERT INTO queued_items "
                "(id, thread_id, payload_json, queue_order, created_at_ms, updated_at_ms) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (row, TID, "{}", 1, 1, 1))
        con.commit()
    finally:
        con.close()


class _CodexCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        self.send = support.load("send")
        self.sessions = support.load("sessions")
        self.sessions_dir = os.path.join(self.home, "sessions")
        self.locks_dir = os.path.join(self.home, "thread-writer-locks")
        self.queue_db = os.path.join(self.home, "queue_1.sqlite")
        os.makedirs(self.sessions_dir)
        os.makedirs(self.locks_dir)
        self.rollout = os.path.join(
            self.sessions_dir,
            "rollout-2026-12-29T10-00-00-%s.jsonl" % TID)
        support.write(self.rollout, json.dumps(
            {"type": "session_meta", "payload": {"id": TID}}) + "\n")
        self.cold_rollout = os.path.join(
            self.sessions_dir,
            "rollout-2026-12-29T10-00-01-%s.jsonl" % TID_COLD)
        support.write(self.cold_rollout, json.dumps(
            {"type": "session_meta", "payload": {"id": TID_COLD}}) + "\n")
        self.patch(self.send, "CODEX_SESSIONS", self.sessions_dir)
        self.patch(self.send, "CODEX_LOCKS_DIR", self.locks_dir)
        self.patch(self.send, "CODEX_QUEUE_DB", self.queue_db)
        self.patch(self.send, "CODEX_EXE", "codex-stub")
        self.patch(self.send, "CODEX_QUEUE_SETTLE", 0.05)
        self.patch(self.sessions, "CODEX_SESSIONS", self.sessions_dir)
        self.patch(self.sessions, "CODEX_LOCKS_DIR", self.locks_dir)

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value)
        p.start()
        self.addCleanup(p.stop)

    def lock_path(self, tid=TID):
        return os.path.join(self.locks_dir, "%s.lock" % tid)

    def hold_lock(self, tid=TID):
        """Hold the real writer lock through another file handle."""
        path = self.lock_path(tid)
        if not os.path.exists(path):
            with open(path, "wb") as fh:
                fh.write(b"\0")
        fh = open(path, "r+b")
        self.addCleanup(fh.close)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            self.addCleanup(lambda: msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1))
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.addCleanup(lambda: fcntl.flock(fh.fileno(), fcntl.LOCK_UN))
        return fh

    def capture(self, func, *args, **kwargs):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = func(*args, **kwargs)
        return code, json.loads(buf.getvalue())


class DesktopLockProbeTests(_CodexCase):
    def test_missing_lock_file_is_false(self):
        self.assertFalse(self.send._desktop_thread_locked(TID))

    def test_stale_unlocked_lock_file_is_false(self):
        with open(self.lock_path(), "wb") as fh:
            fh.write(b"")
        self.assertFalse(self.send._desktop_thread_locked(TID))

    def test_actively_held_lock_is_true(self):
        self.hold_lock()
        self.assertTrue(self.send._desktop_thread_locked(TID))

    def test_sessions_marks_open_in_desktop(self):
        self.hold_lock()
        with mock.patch.object(self.sessions.subprocess, "run",
                               side_effect=FileNotFoundError("stub")):
            threads = self.sessions.codex_threads()
        by_id = {t["threadId"]: t for t in threads}
        self.assertEqual(by_id[TID]["status"], "openInDesktop")
        self.assertEqual(by_id[TID_COLD]["status"], "notLoaded")


class QueueSendTests(_CodexCase):
    def test_old_cli_thread_parse_error_uses_desktop_cli(self):
        _make_queue_db(self.queue_db, [])
        rejected = subprocess.CompletedProcess([], 2, b"", b"unexpected argument '--thread' found")
        accepted = subprocess.CompletedProcess([], 0, RECEIPT, b"")
        with mock.patch.object(self.send, "_desktop_queue_exe", return_value="desktop-cli"), \
                mock.patch.object(self.send.subprocess, "run", side_effect=[rejected, accepted]) as run:
            status, payload = self.capture(self.send.queue_codex, TID, "hello")
        self.assertEqual(status, "sent")
        self.assertEqual(payload["detail"]["queuedMessageId"], QUEUED_ID)
        self.assertEqual(run.call_args_list[1].args[0],
                         ["desktop-cli", "queue", "--thread", TID, "--message", "hello"])

    def test_other_queue_errors_do_not_resend(self):
        rejected = subprocess.CompletedProcess([], 2, b"", b"unknown thread")
        with mock.patch.object(self.send, "_desktop_queue_exe") as lookup, \
                mock.patch.object(self.send.subprocess, "run", return_value=rejected) as run:
            status, _ = self.capture(self.send.queue_codex, TID, "hello")
        self.assertEqual(status, "failed")
        lookup.assert_not_called()
        self.assertEqual(run.call_count, 1)

    def test_open_desktop_thread_sends_via_codex_queue(self):
        self.hold_lock()
        _make_queue_db(self.queue_db, [])  # row already consumed by desktop
        calls = []

        def run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, 0, RECEIPT, b"")

        with mock.patch.object(self.send, "daemon_reachable", return_value=False), \
                mock.patch.object(self.send.subprocess, "run", side_effect=run):
            status, payload = self.capture(self.send.send_codex, TID, "hello")
        self.assertEqual(status, "sent")
        self.assertEqual(payload["channel"], "codex-queue")
        self.assertEqual(calls[0][0],
                         ["codex-stub", "queue", "--thread", TID,
                          "--message", "hello"])
        env = calls[0][1].get("env") or {}
        self.assertNotIn("CODEX_THREAD_ID", env)
        self.assertEqual(payload["detail"]["queuedMessageId"], QUEUED_ID)

    def test_rollout_growth_counts_as_sent(self):
        self.hold_lock()

        def run(cmd, **kwargs):
            with open(self.rollout, "a", encoding="utf-8") as fh:
                fh.write('{"type":"response_item"}\n')
            return subprocess.CompletedProcess(cmd, 0, RECEIPT, b"")

        with mock.patch.object(self.send, "daemon_reachable", return_value=False), \
                mock.patch.object(self.send.subprocess, "run", side_effect=run):
            status, payload = self.capture(self.send.send_codex, TID, "hello")
        self.assertEqual(status, "sent")
        self.assertEqual(payload["channel"], "codex-queue")

    def test_still_queued_returns_queued(self):
        self.hold_lock()
        _make_queue_db(self.queue_db, [QUEUED_ID])
        with mock.patch.object(self.send, "daemon_reachable", return_value=False), \
                mock.patch.object(self.send.subprocess, "run",
                                  return_value=subprocess.CompletedProcess(
                                      ["codex"], 0, RECEIPT, b"")):
            status, payload = self.capture(self.send.send_codex, TID, "hello")
        self.assertEqual(status, "queued")
        self.assertEqual(payload["channel"], "codex-queue")
        self.assertEqual(payload["detail"]["delivery"], "queued_in_sqlite")

    def test_cli_failure_reports_codex_queue_failed(self):
        self.hold_lock()
        proc = subprocess.CompletedProcess(
            ["codex"], 2, b"", b"unexpected argument 'queue'")
        with mock.patch.object(self.send, "daemon_reachable", return_value=False), \
                mock.patch.object(self.send.subprocess, "run", return_value=proc):
            status, payload = self.capture(self.send.send_codex, TID, "hello")
        self.assertEqual(status, "failed")
        self.assertEqual(payload["channel"], "codex-queue")
        self.assertEqual(payload["detail"]["reason"], "codex_queue_failed")

    def test_cold_thread_never_calls_codex_queue(self):
        with mock.patch.object(self.send, "daemon_reachable", return_value=False), \
                mock.patch.object(self.send.subprocess, "run") as run:
            status, payload = self.capture(self.send.send_codex, TID, "hello")
        self.assertEqual(status, "failed")
        self.assertEqual(payload["channel"], "codex-daemon")
        self.assertEqual(payload["detail"]["reason"], "daemon_unreachable")
        run.assert_not_called()

    def test_queue_db_is_opened_read_only(self):
        self.hold_lock()
        _make_queue_db(self.queue_db, [QUEUED_ID])
        seen = {}
        real_connect = sqlite3.connect

        def spy(*args, **kwargs):
            seen["uri"] = kwargs.get("uri")
            seen["target"] = args[0]
            return real_connect(*args, **kwargs)

        with mock.patch.object(self.send, "daemon_reachable", return_value=False), \
                mock.patch.object(self.send.subprocess, "run",
                                  return_value=subprocess.CompletedProcess(
                                      ["codex"], 0, RECEIPT, b"")), \
                mock.patch.object(self.send.sqlite3, "connect", side_effect=spy):
            self.capture(self.send.send_codex, TID, "hello")
        self.assertTrue(seen["uri"])
        self.assertIn("mode=ro", seen["target"])


class ResumeFallbackTests(_CodexCase):
    def test_resume_on_desktop_locked_thread_uses_queue(self):
        self.hold_lock()
        _make_queue_db(self.queue_db, [])
        calls = []

        def run(cmd, **kwargs):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, RECEIPT, b"")

        with mock.patch.object(self.send.subprocess, "run", side_effect=run):
            status, payload = self.capture(self.send.resume_codex, TID, "hello")
        self.assertEqual(status, "sent")
        self.assertEqual(payload["channel"], "codex-queue")
        self.assertNotIn("visibleInDesktop", payload["detail"])
        self.assertEqual(calls, [["codex-stub", "queue", "--thread", TID,
                                  "--message", "hello"]])

    def test_resume_cold_thread_keeps_exec_resume(self):
        proc = subprocess.CompletedProcess(["codex"], 0, b"done", b"")
        with mock.patch.object(self.send.subprocess, "run",
                               return_value=proc) as run:
            status, payload = self.capture(self.send.resume_codex, TID_COLD, "hi")
        self.assertEqual(status, "sent")
        self.assertEqual(payload["channel"], "codex-exec-resume")
        self.assertFalse(payload["detail"]["visibleInDesktop"])
        self.assertEqual(payload["detail"]["reason"],
                         "codex_not_loaded_reopen_to_view")
        self.assertEqual(payload["detail"]["note"],
                         "该会话未在桌面端打开，需重新打开才能看到消息")
        self.assertIn("resume", run.call_args.args[0])

    def test_resume_cold_thread_passes_reasoning_effort_config(self):
        proc = subprocess.CompletedProcess(["codex"], 0, b"done", b"")
        with mock.patch.object(self.send.subprocess, "run",
                               return_value=proc) as run:
            status, payload = self.capture(
                self.send.resume_codex, TID_COLD, "hi",
                reasoning_effort="xhigh")
        self.assertEqual(status, "sent")
        cmd = run.call_args.args[0]
        flag = cmd.index("-c")
        self.assertEqual(cmd[flag + 1], "model_reasoning_effort=xhigh")
        self.assertEqual(cmd[cmd.index("resume") + 1], TID_COLD)
        with mock.patch.object(self.send.subprocess, "run",
                               return_value=proc) as run2:
            self.capture(self.send.resume_codex, TID_COLD, "hi")
        self.assertNotIn("model_reasoning_effort",
                         " ".join(run2.call_args.args[0]))

    def test_cli_flag_forwards_reasoning_effort_to_resume_codex(self):
        with mock.patch.object(self.send, "resume_codex",
                               return_value="sent") as resume, \
                mock.patch.object(
                    sys, "argv",
                    ["native-send.py", "--codex-resume", TID_COLD, "hi",
                     "--codex-model", "gpt-6",
                     "--codex-reasoning-effort", "max"]), \
                self.assertRaises(SystemExit) as raised:
            self.send.main()
        self.assertEqual(raised.exception.code, 0)
        self.assertEqual(resume.call_args.kwargs.get("model"), "gpt-6")
        self.assertEqual(resume.call_args.kwargs.get("reasoning_effort"),
                         "max")


class RoomCodexQueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, support.clean_env(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.dict(os.environ, {"HCB_HOME": self.home}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.hcb = support.load("hcb")
        self.room = support.load("room")
        self.room.create_room("demo", members=[
            {"key": "codex:live", "platform": "codex", "id": "live"},
            {"key": "codex:cold", "platform": "codex", "id": "cold"},
        ])

    def fake_child(self, live_status="sent"):
        def run(cmd, body, timeout=120):
            mode = "--codex" if "--codex" in cmd else "--codex-resume"
            sid = cmd[cmd.index(mode) + 1]
            if mode == "--codex-resume":
                return {"status": "sent", "channel": "codex-exec-resume"}
            if sid == "live":
                return {"status": live_status, "channel": "codex-queue"}
            return {"status": "failed", "channel": "codex-daemon",
                    "detail": {"reason": "daemon_unreachable"}}
        return run

    def test_room_send_without_resume_marks_cold_codex_stored_for_pull(self):
        with mock.patch.object(self.hcb, "_room_run_child",
                               side_effect=self.fake_child()):
            verdict = self.room.send_event("demo", "hi", sender="claude:me",
                                           pusher=self.hcb._room_pusher)
        by_member = {d["member"]: d for d in verdict["deliveries"]}
        self.assertEqual(by_member["codex:live"]["delivery"], "sent")
        self.assertEqual(by_member["codex:live"]["channel"], "codex-queue")
        self.assertEqual(by_member["codex:cold"]["delivery"], "stored_for_pull")

    def test_room_send_with_resume_wakes_cold_codex(self):
        with mock.patch.object(self.hcb, "_room_run_child",
                               side_effect=self.fake_child()) as run:
            verdict = self.room.send_event("demo", "hi", sender="claude:me",
                                           resume=True,
                                           pusher=self.hcb._room_pusher)
        by_member = {d["member"]: d for d in verdict["deliveries"]}
        self.assertEqual(by_member["codex:live"]["channel"], "codex-queue")
        self.assertEqual(by_member["codex:cold"]["channel"], "codex-exec-resume")
        self.assertEqual(by_member["codex:cold"]["delivery"], "sent")
        modes = [(c.args[0][2], c.args[0][3]) for c in run.call_args_list]
        self.assertIn(("--codex-resume", "cold"), modes)

    def test_room_send_queued_live_codex_is_queued(self):
        with mock.patch.object(self.hcb, "_room_run_child",
                               side_effect=self.fake_child("queued")):
            verdict = self.room.send_event("demo", "hi", sender="claude:me",
                                           pusher=self.hcb._room_pusher)
        by_member = {d["member"]: d for d in verdict["deliveries"]}
        self.assertEqual(by_member["codex:live"]["delivery"], "queued")


if __name__ == "__main__":
    unittest.main()
