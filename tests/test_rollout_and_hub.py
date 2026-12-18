# -*- coding: utf-8 -*-
"""Codex rollout parsing, daemon reachability, Antigravity hub liveness.

Covers branch ``fix/codex-rollout-and-hub-liveness``:
- dual-UUID paginated rollout filenames resolve to the authoritative threadId
- list/send/sessions agree on the same threadId and aggregate every file
- Codex app-server reachability and ``daemon_unreachable`` classification
- live Antigravity hub selection over stale hub files, with error reasons
"""
import io
import json
import os
import socket
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import support

UUID_A = "11111111-2222-3333-4444-555555555555"
UUID_B = "66666666-7777-8888-9999-aaaaaaaaaaaa"
UUID_C = "bbbbbbbb-cccc-dddd-eeee-ffffffffffff"


class _TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.addCleanup(self.tmp.cleanup)

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value, create=True)
        p.start()
        self.addCleanup(p.stop)

    def capture(self, fn, *args, **kwargs):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = fn(*args, **kwargs)
        return code, buf.getvalue().strip()


def write_rollout(path, meta=None, mtime=None):
    support.write(path, json.dumps(meta) + "\n" if meta else "{}\n")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def session_meta(thread_id, cwd="C:/work"):
    return {"type": "session_meta",
            "payload": {"id": thread_id, "session_id": thread_id, "cwd": cwd}}


class RolloutParsingTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")
        self.send = support.load("send")
        self.sessions = support.load("sessions")
        self.codex = os.path.join(self.root, "codex")
        os.makedirs(self.codex, exist_ok=True)
        for mod in (self.hcb, self.send, self.sessions):
            self.patch(mod, "CODEX_SESSIONS", self.codex)

    def path(self, name, meta=None, mtime=None):
        p = os.path.join(self.codex, "2026", "12", "16", name)
        write_rollout(p, meta, mtime)
        return p

    def test_dual_uuid_falls_back_to_first_uuid(self):
        name = "rollout-2026-12-16T16-29-58-%s_%s.jsonl" % (UUID_A, UUID_B)
        self.path(name)
        for mod in (self.hcb, self.send, self.sessions):
            self.assertEqual(mod._rollout_thread_id(
                os.path.join(self.codex, "2026", "12", "16", name)), UUID_A)

    def test_session_meta_id_wins_over_filename(self):
        name = "rollout-2026-12-16T16-29-58-%s_%s.jsonl" % (UUID_A, UUID_B)
        self.path(name, session_meta(UUID_C))
        for mod in (self.hcb, self.send, self.sessions):
            self.assertEqual(mod._rollout_thread_id(
                os.path.join(self.codex, "2026", "12", "16", name)), UUID_C)

    def test_single_uuid_still_parses(self):
        name = "rollout-2026-12-14T10-14-59-%s.jsonl" % UUID_A
        self.path(name, session_meta(UUID_A))
        self.assertEqual(self.hcb._rollout_thread_id(
            os.path.join(self.codex, "2026", "12", "16", name)), UUID_A)

    def test_non_rollout_file_is_ignored(self):
        p = os.path.join(self.codex, "rollout-bad-name.jsonl")
        write_rollout(p)
        self.assertIsNone(self.hcb._rollout_thread_id(p))

    def test_rollouts_group_dual_and_single_under_one_thread(self):
        self.path("rollout-2026-12-14T10-14-59-%s.jsonl" % UUID_A,
                  session_meta(UUID_A), mtime=1000)
        self.path("rollout-2026-12-16T16-29-58-%s_%s.jsonl" % (UUID_A, UUID_B),
                  session_meta(UUID_A), mtime=2000)
        rollouts = self.hcb._codex_rollouts()
        self.assertEqual(list(rollouts), [UUID_A])
        self.assertEqual(len(rollouts[UUID_A]), 2)
        self.assertEqual(self.hcb._codex_matches(UUID_A), [UUID_A])

    def test_send_resolve_rollout_covers_all_files(self):
        first = self.path("rollout-2026-12-14T10-14-59-%s.jsonl" % UUID_A,
                          session_meta(UUID_A), mtime=1000)
        newest = self.path(
            "rollout-2026-12-16T16-29-58-%s_%s.jsonl" % (UUID_A, UUID_B),
            session_meta(UUID_A), mtime=2000)
        thread, files, err = self.send._resolve_rollout(UUID_A)
        self.assertIsNone(err)
        self.assertEqual(thread, UUID_A)
        self.assertEqual(files, [newest, first])

    def test_sessions_threads_dedupe_to_one_entry(self):
        self.path("rollout-2026-12-14T10-14-59-%s.jsonl" % UUID_A,
                  session_meta(UUID_A), mtime=1000)
        newest = self.path(
            "rollout-2026-12-16T16-29-58-%s_%s.jsonl" % (UUID_A, UUID_B),
            session_meta(UUID_A), mtime=2000)
        threads = self.sessions.codex_threads()
        self.assertEqual(len(threads), 1)
        self.assertEqual(threads[0]["threadId"], UUID_A)
        self.assertEqual(threads[0]["rollout"], newest)


class DaemonReachabilityTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.send = support.load("send")
        self.sessions = support.load("sessions")

    def closed_port(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    def test_closed_port_is_unreachable(self):
        port = self.closed_port()
        self.assertFalse(self.send.daemon_reachable(port))
        self.assertFalse(self.sessions.daemon_reachable(port))

    def test_listening_port_is_reachable(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        # the connect probe consumes the backlog slot; re-arm before the 2nd probe
        self.assertTrue(self.send.daemon_reachable(port))
        self.assertTrue(self.sessions.daemon_reachable(port))

    def test_send_codex_precheck_reports_daemon_unreachable(self):
        with mock.patch.object(self.send, "daemon_reachable",
                               return_value=False), \
                mock.patch.object(self.send.subprocess, "run") as run:
            code, out = self.capture(self.send.send_codex, UUID_A, "hello")
        self.assertEqual(code, "failed")
        run.assert_not_called()
        payload = json.loads(out)
        self.assertEqual(payload["detail"]["reason"], "daemon_unreachable")
        self.assertIn("codex app-server --listen", json.dumps(payload))

    def test_connection_refused_text_is_classified(self):
        proc = mock.Mock(returncode=2, stdout=b"",
                         stderr=b"codex-sendmessage: Could not connect to "
                                b"Codex app-server at ws://127.0.0.1:4599: "
                                b"[WinError 10061]")
        with mock.patch.object(self.send, "daemon_reachable",
                               return_value=True), \
                mock.patch.object(self.send.subprocess, "run",
                                  return_value=proc):
            _code, out = self.capture(self.send.send_codex, UUID_A, "hello")
        payload = json.loads(out)
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["detail"]["reason"], "daemon_unreachable")


class HubLivenessTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.sessions = support.load("sessions")
        self.send = support.load("send")
        self.agy = os.path.join(self.root, "agy")
        self.daemon = os.path.join(self.agy, "daemon")
        os.makedirs(self.daemon, exist_ok=True)
        self.patch(self.sessions, "AGY_DIR", self.agy)
        self.patch(self.send, "AGY_DAEMON", self.daemon)

    def hub(self, port, pid, mtime, token="tok"):
        p = os.path.join(self.daemon, "hub_%d.json" % port)
        support.write(p, json.dumps({"pid": pid, "httpPort": port,
                                     "httpsPort": port - 1,
                                     "csrfToken": token,
                                     "lsVersion": "2.41.1"}) + "\n")
        os.utime(p, (mtime, mtime))

    def test_live_hub_skips_newer_dead_process(self):
        self.hub(5001, 111, 2000)
        self.hub(5002, 222, 1000)
        with mock.patch.object(self.sessions, "_pid_alive",
                               side_effect=lambda pid: pid == 222), \
                mock.patch.object(self.sessions, "_port_open",
                                  return_value=True):
            hub, stale = self.sessions.live_hub()
        self.assertEqual(hub["httpPort"], 5002)
        self.assertEqual(stale, 1)

    def test_live_hub_counts_all_stale_files(self):
        self.hub(5001, 111, 3000)
        self.hub(5002, 222, 2000)
        self.hub(5003, 333, 1000)
        with mock.patch.object(self.sessions, "_pid_alive",
                               side_effect=lambda pid: pid == 333), \
                mock.patch.object(self.sessions, "_port_open",
                                  return_value=True):
            hub, stale = self.sessions.live_hub()
        self.assertEqual(hub["httpPort"], 5003)
        self.assertEqual(stale, 2)

    def test_live_hub_skips_unlistening_port(self):
        self.hub(5001, 111, 2000)
        with mock.patch.object(self.sessions, "_pid_alive", return_value=True), \
                mock.patch.object(self.sessions, "_port_open",
                                  return_value=False):
            hub, stale = self.sessions.live_hub()
        self.assertIsNone(hub)
        self.assertEqual(stale, 1)

    def test_build_result_exposes_alive_and_stale_count(self):
        with mock.patch.object(self.sessions, "live_hub",
                               return_value=({"pid": 9, "httpPort": 5001,
                                              "httpsPort": 5000,
                                              "csrfToken": "t", "alive": True},
                                             3)), \
                mock.patch.object(self.sessions, "daemon_reachable",
                                  return_value=False), \
                mock.patch.object(self.sessions, "enum_windows",
                                  return_value=[]), \
                mock.patch.object(self.sessions, "read_summaries",
                                  return_value=[]), \
                mock.patch.object(self.sessions, "codex_threads",
                                  return_value=[]), \
                mock.patch.object(self.sessions, "acc_bindings",
                                  return_value={}), \
                mock.patch.object(self.sessions, "_load_claude_sessions",
                                  return_value=[]):
            result = self.sessions.build_result(fast=True)
        endpoint = result["antigravity"]["desktopEndpoint"]
        self.assertTrue(endpoint["alive"])
        self.assertEqual(endpoint["staleHubCount"], 3)
        self.assertFalse(result["codex"]["daemonReachable"])


class SendAgyReasonTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.send = support.load("send")
        self.hub = {"pid": 1, "httpPort": 5001, "csrfToken": "t", "alive": True}

    def run_with(self, stdout=b"", stderr=b"", returncode=1):
        proc = mock.Mock(returncode=returncode, stdout=stdout, stderr=stderr)
        with mock.patch.object(self.send, "live_hub",
                               return_value=(self.hub, 0)), \
                mock.patch.object(self.send.subprocess, "run",
                                  return_value=proc):
            _code, out = self.capture(self.send.send_agy, "conv-1", "hi", "t")
        return json.loads(out)

    def test_cross_project_denied(self):
        payload = self.run_with(
            stdout=b"PermissionDenied: source project_id 1 does not match target")
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["detail"]["reason"], "cross_project_denied")
        self.assertIn("response", payload["detail"])

    def test_csrf_rejected(self):
        payload = self.run_with(stdout=b"403 invalid csrf token")
        self.assertEqual(payload["detail"]["reason"], "csrf_rejected")

    def test_language_server_unreachable(self):
        payload = self.run_with(stderr=b"connection refused", returncode=1)
        self.assertEqual(payload["detail"]["reason"],
                         "language_server_unreachable")

    def test_no_live_hub(self):
        with mock.patch.object(self.send, "live_hub", return_value=(None, 2)):
            _code, out = self.capture(self.send.send_agy, "conv-1", "hi", "t")
        payload = json.loads(out)
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["detail"]["reason"],
                         "language_server_unreachable")


class ChildOutputFallbackTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")
        self.patch(self.hcb, "detect_self", lambda: None)

    def test_empty_child_stdout_becomes_failed_json(self):
        ok = {"ok": True, "platform": "codex", "id": UUID_A}
        proc = mock.Mock(returncode=2, stdout=b"", stderr=b"boom")
        with mock.patch.object(self.hcb, "resolve_target", return_value=ok), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  return_value=proc):
            code, out = self.capture(self.hcb.do_send, self._args())
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["action"], "send")
        self.assertEqual(payload["status"], "failed")
        self.assertIn("childExit", payload["detail"])

    def test_unparseable_child_stdout_becomes_failed_json(self):
        ok = {"ok": True, "platform": "claude", "id": "sid-1"}
        proc = mock.Mock(returncode=2, stdout=b"Traceback (most recent call last)",
                         stderr=b"")
        with mock.patch.object(self.hcb, "resolve_target", return_value=ok), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  return_value=proc):
            code, out = self.capture(self.hcb.do_send, self._args())
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["status"], "failed")

    def test_valid_child_json_passes_through(self):
        ok = {"ok": True, "platform": "codex", "id": UUID_A}
        proc = mock.Mock(returncode=0,
                         stdout=b'{"ok": true, "status": "sent"}', stderr=b"")
        with mock.patch.object(self.hcb, "resolve_target", return_value=ok), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  return_value=proc):
            code, out = self.capture(self.hcb.do_send, self._args())
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "sent")

    def _args(self):
        from argparse import Namespace
        return Namespace(agy=None, codex=None, codex_resume=None, claude=None,
                         resume=False, target=UUID_A, message="hello",
                         title="t", codex_model=None, bypass_sandbox=False)


if __name__ == "__main__":
    unittest.main()
