# -*- coding: utf-8 -*-
"""Claude delivery verdicts: permission parity, holds, unloaded sessions.

Covers branch ``fix/claude-delivery-verdict``:
- hostSessionId -> permissionMode / crossSessionInbound mapping
- four-state verdicts (sent/queued/failed/unknown) without false ``sent``
- unloaded-session detection and explicit ``--resume`` wake-up
"""
import io
import json
import os
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from unittest import mock

import support

SID = "11111111-2222-3333-4444-555555555555"
HOST_ID = "local_66666666-7777-8888-9999-aaaaaaaaaaaa"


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


class ClaudeSessionMetaTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.nc = support.load("claude")
        self.sessions = os.path.join(self.root, "sessions")
        self.host_root = os.path.join(self.root, "Claude-3p",
                                      "claude-code-sessions")
        self.projects = os.path.join(self.root, "projects")
        self.patch(self.nc, "SESSIONS_DIR", self.sessions)
        self.patch(self.nc, "HOST_SESSIONS_DIR", self.host_root)
        self.patch(self.nc, "PROJECTS_DIR", self.projects)

    def registry(self, pid=100, sid=SID, host=HOST_ID, cwd="C:/work",
                 status="idle", name="demo"):
        support.write(os.path.join(self.sessions, "%d.json" % pid),
                      json.dumps({"sessionId": sid, "name": name, "cwd": cwd,
                                  "status": status, "updatedAt": 1,
                                  "hostSessionId": host,
                                  "messagingSocketPath":
                                      "\\\\.\\pipe\\LOCAL\\cc-msg-" + "a" * 32})
                      + "\n")
        support.write(os.path.join(self.sessions, "%d.hash.key" % pid),
                      '{"peerToken": "t"}\n')

    def host_record(self, mode, host=HOST_ID, cli_sid=SID):
        support.write(os.path.join(self.host_root, "ws1", host + ".json"),
                      json.dumps({"sessionId": host, "cliSessionId": cli_sid,
                                  "permissionMode": mode,
                                  "isArchived": False}) + "\n")

    def test_permission_mode_is_resolved_from_host_record(self):
        self.registry()
        self.host_record("bypassPermissions")
        session = self.nc.find_sessions()[0]
        self.assertEqual(session["hostSessionId"], HOST_ID)
        self.assertEqual(session["permissionMode"], "bypassPermissions")

    def test_permission_mode_found_by_cli_session_id_scan(self):
        self.registry()
        support.write(os.path.join(self.host_root, "ws1",
                                   "local_other-name.json"),
                      json.dumps({"sessionId": "local_other-name",
                                  "cliSessionId": SID,
                                  "permissionMode": "auto"}) + "\n")
        self.assertEqual(self.nc.find_sessions()[0]["permissionMode"], "auto")

    def test_mismatched_cli_session_id_is_not_trusted(self):
        self.registry()
        self.host_record("bypassPermissions", cli_sid="other-session")
        self.assertIsNone(self.nc.find_sessions()[0]["permissionMode"])

    def test_cross_session_inbound_from_settings(self):
        cwd = os.path.join(self.root, "proj")
        support.write(os.path.join(cwd, ".claude", "settings.json"),
                      '{"crossSessionInbound": "refuse"}\n')
        self.assertEqual(self.nc._cross_session_inbound(cwd), "refuse")

    def test_cross_session_inbound_local_overrides(self):
        cwd = os.path.join(self.root, "proj")
        support.write(os.path.join(cwd, ".claude", "settings.json"),
                      '{"crossSessionInbound": "hold"}\n')
        support.write(os.path.join(cwd, ".claude", "settings.local.json"),
                      '{"crossSessionInbound": "always-deliver"}\n')
        self.assertEqual(self.nc._cross_session_inbound(cwd),
                         "always-deliver")

    def test_cross_session_inbound_absent(self):
        cwd = os.path.join(self.root, "proj")
        os.makedirs(cwd, exist_ok=True)
        self.assertIsNone(self.nc._cross_session_inbound(cwd))


class DeliveryVerdictTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.nc = support.load("claude")
        self.sessions = os.path.join(self.root, "sessions")
        self.host_root = os.path.join(self.root, "host")
        self.projects = os.path.join(self.root, "projects")
        self.cwd = os.path.join(self.root, "proj")
        os.makedirs(self.cwd, exist_ok=True)
        for name, value in (("SESSIONS_DIR", self.sessions),
                            ("HOST_SESSIONS_DIR", self.host_root),
                            ("PROJECTS_DIR", self.projects)):
            self.patch(self.nc, name, value)
        support.write(os.path.join(self.sessions, "100.json"),
                      json.dumps({"sessionId": SID, "name": "demo",
                                  "cwd": self.cwd, "status": "idle",
                                  "updatedAt": 1, "hostSessionId": HOST_ID,
                                  "messagingSocketPath":
                                      "\\\\.\\pipe\\LOCAL\\cc-msg-" + "b" * 32})
                      + "\n")
        support.write(os.path.join(self.sessions, "100.hash.key"),
                      '{"peerToken": "t"}\n')
        support.write(os.path.join(self.host_root, HOST_ID + ".json"),
                      json.dumps({"sessionId": HOST_ID, "cliSessionId": SID,
                                  "permissionMode": "auto"}) + "\n")

    def set_mode(self, mode):
        support.write(os.path.join(self.host_root, HOST_ID + ".json"),
                      json.dumps({"sessionId": HOST_ID, "cliSessionId": SID,
                                  "permissionMode": mode}) + "\n")

    def fake_pipe(self):
        """A pipe object that accepts writes and stays alive."""
        pipe = mock.MagicMock()
        pipe.write.return_value = 1
        pipe.fileno.return_value = 1
        return pipe

    def run_send(self, alive=True, status_after="idle", updated_after=1):
        pipe = self.fake_pipe()
        with mock.patch.object(self.nc, "_open_pipe",
                               side_effect=lambda *a, **k: pipe), \
                mock.patch.object(self.nc, "_pipe_alive",
                                  return_value=(alive, None)), \
                mock.patch.object(self.nc, "_registry_status",
                                  return_value=(status_after, updated_after)):
            return self.nc.send(SID, "hello")

    def test_bypass_mode_never_reports_sent(self):
        self.set_mode("bypassPermissions")
        status, detail = self.run_send()
        self.assertEqual(status, "unknown")
        self.assertEqual(detail["delivery"], "held_for_approval")
        self.assertEqual(detail["reason"], "claude_inbound_held")
        self.assertEqual(detail["permissionMode"], "bypassPermissions")

    def test_bypass_mode_reports_sent_when_target_starts_working(self):
        self.set_mode("bypassPermissions")
        status, detail = self.run_send(status_after="busy", updated_after=99)
        self.assertEqual(status, "sent")
        self.assertEqual(detail["delivery"], "accepted")

    def test_hold_setting_never_reports_sent(self):
        self.set_mode("auto")
        support.write(os.path.join(self.cwd, ".claude", "settings.json"),
                      '{"crossSessionInbound": "hold"}\n')
        status, detail = self.run_send()
        self.assertEqual(status, "unknown")
        self.assertEqual(detail["delivery"], "held_for_approval")

    def test_refuse_setting_fails_without_writing(self):
        self.set_mode("auto")
        support.write(os.path.join(self.cwd, ".claude", "settings.json"),
                      '{"crossSessionInbound": "refuse"}\n')
        with mock.patch.object(self.nc, "_open_pipe") as opener:
            status, detail = self.nc.send(SID, "hello")
        opener.assert_not_called()
        self.assertEqual(status, "failed")
        self.assertEqual(detail["reason"], "cross_session_refused")

    def test_idle_auto_target_is_sent(self):
        self.set_mode("auto")
        status, detail = self.run_send()
        self.assertEqual(status, "sent")
        self.assertEqual(detail["delivery"], "accepted")

    def test_busy_auto_target_is_queued(self):
        self.set_mode("auto")
        support.write(os.path.join(self.sessions, "100.json"),
                      json.dumps({"sessionId": SID, "name": "demo",
                                  "cwd": self.cwd, "status": "busy",
                                  "updatedAt": 1, "hostSessionId": HOST_ID,
                                  "messagingSocketPath":
                                      "\\\\.\\pipe\\LOCAL\\cc-msg-" + "b" * 32})
                      + "\n")
        status, detail = self.run_send(status_after="busy")
        self.assertEqual(status, "queued")
        self.assertEqual(detail["delivery"], "queued_on_busy_session")

    def test_bypass_mode_already_busy_without_growth_is_unknown(self):
        self.set_mode("bypassPermissions")
        support.write(os.path.join(self.sessions, "100.json"),
                      json.dumps({"sessionId": SID, "name": "demo",
                                  "cwd": self.cwd, "status": "busy",
                                  "updatedAt": 1, "hostSessionId": HOST_ID,
                                  "messagingSocketPath":
                                      "\\\\.\\pipe\\LOCAL\\cc-msg-" + "b" * 32})
                      + "\n")
        status, detail = self.run_send(status_after="busy", updated_after=1)
        self.assertEqual(status, "unknown")
        self.assertEqual(detail["delivery"], "held_for_approval")

    def test_closed_pipe_is_failed(self):
        self.set_mode("auto")
        status, detail = self.run_send(alive=False)
        self.assertEqual(status, "failed")
        self.assertIn("closed", detail)


class UnloadedSessionTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.nc = support.load("claude")
        self.sessions = os.path.join(self.root, "sessions")
        self.projects = os.path.join(self.root, "projects")
        self.patch(self.nc, "SESSIONS_DIR", self.sessions)
        self.patch(self.nc, "PROJECTS_DIR", self.projects)
        self.patch(self.nc, "HOST_SESSIONS_DIR",
                   os.path.join(self.root, "host"))
        os.makedirs(self.sessions, exist_ok=True)
        self.transcript = os.path.join(self.projects, "enc-cwd", SID + ".jsonl")
        support.write(self.transcript, '{"type":"user"}\n')

    def test_unloaded_session_matches_by_transcript(self):
        matches = self.nc.find_matches(SID)
        self.assertEqual(len(matches), 1)
        self.assertTrue(matches[0]["unloaded"])

    def test_unloaded_send_fails_with_hint(self):
        status, detail = self.nc.send(SID, "hello")
        self.assertEqual(status, "failed")
        self.assertEqual(detail["reason"], "claude_session_unloaded")
        self.assertIn("--resume", detail["note"])

    def test_resume_runs_cli_and_reports_sent_on_growth(self):
        proc = mock.Mock(returncode=0, stdout=b"ok", stderr=b"")

        def fake_run(cmd, **kwargs):
            with open(self.transcript, "a", encoding="utf-8") as fh:
                fh.write('{"type":"assistant"}\n')
            return proc

        with mock.patch.object(self.nc.subprocess, "run",
                               side_effect=fake_run) as run:
            status, detail = self.nc.resume_session(SID, "hello")
        self.assertEqual(status, "sent")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[1:], ["-p", "--resume", SID])
        self.assertEqual(run.call_args.kwargs.get("input"), b"hello")

    def test_resume_refuses_when_session_is_live(self):
        support.write(os.path.join(self.sessions, "100.json"),
                      json.dumps({"sessionId": SID,
                                  "messagingSocketPath": "x"}) + "\n")
        with mock.patch.object(self.nc.subprocess, "run") as run:
            status, detail = self.nc.resume_session(SID, "hello")
        run.assert_not_called()
        self.assertEqual(status, "failed")
        self.assertEqual(detail["reason"], "claude_session_already_live")

    def test_resume_unknown_transcript_is_failed(self):
        status, detail = self.nc.resume_session(
            "22222222-3333-4444-5555-666666666666", "hello")
        self.assertEqual(status, "failed")
        self.assertEqual(detail["reason"], "claude_session_not_found")


class HcbClaudeWiringTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")
        self.patch(self.hcb, "detect_self", lambda: None)

    def args(self, **kw):
        base = dict(agy=None, codex=None, codex_resume=None, claude=None,
                    claude_resume=None, resume=False, target=None,
                    message="hello", title="t", codex_model=None,
                    bypass_sandbox=False)
        base.update(kw)
        return Namespace(**base)

    def test_unloaded_claude_target_without_resume_is_refused(self):
        res = {"ok": True, "platform": "claude", "id": SID,
               "unloaded": True}
        with mock.patch.object(self.hcb, "resolve_target", return_value=res), \
                mock.patch.object(self.hcb.subprocess, "run") as run:
            code, out = self.capture(self.hcb.do_send, self.args(target=SID))
        run.assert_not_called()
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["detail"]["reason"],
                         "claude_session_unloaded")

    def test_resume_routes_claude_target_to_resume_mode(self):
        res = {"ok": True, "platform": "claude", "id": SID,
               "unloaded": True}
        proc = mock.Mock(returncode=0,
                         stdout=b'{"ok": true, "status": "sent"}', stderr=b"")
        with mock.patch.object(self.hcb, "resolve_target", return_value=res), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  return_value=proc) as run:
            code, out = self.capture(self.hcb.do_send,
                                     self.args(target=SID, resume=True))
        cmd = run.call_args.args[0]
        self.assertIn("--resume", cmd)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "sent")

    def test_explicit_claude_resume_flag(self):
        res = {"ok": True, "platform": "claude", "id": SID,
               "unloaded": True}
        proc = mock.Mock(returncode=0,
                         stdout=b'{"ok": true, "status": "sent"}', stderr=b"")
        with mock.patch.object(self.hcb, "resolve_target", return_value=res), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  return_value=proc) as run:
            code, _out = self.capture(
                self.hcb.do_send, self.args(claude_resume=SID))
        self.assertIn("--resume", run.call_args.args[0])
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
