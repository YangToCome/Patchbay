# -*- coding: utf-8 -*-
"""Claude delivery verdicts: permission parity, holds, unloaded sessions.

Covers branch ``fix/claude-delivery-verdict``:
- hostSessionId -> permissionMode / crossSessionInbound mapping
- four-state verdicts (sent/queued/failed/unknown) without false ``sent``
- unloaded-session detection and explicit ``--resume`` wake-up
"""
import io
import itertools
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
        self.nc = support.load("claude")
        self.user_settings = os.path.join(self.root, "user", "settings.json")
        self.patch(self.nc, "USER_SETTINGS_PATH", self.user_settings)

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
        self.sessions = os.path.join(self.root, "sessions")
        self.host_root = os.path.join(self.root, "Claude-3p",
                                      "claude-code-sessions")
        self.projects = os.path.join(self.root, "projects")
        self.patch(self.nc, "SESSIONS_DIR", self.sessions)
        self.patch(self.nc, "HOST_SESSIONS_DIR", self.host_root)
        self.patch(self.nc, "PROJECTS_DIR", self.projects)

    def registry(self, pid=100, sid=SID, host=HOST_ID, cwd=None,
                 status="idle", name="demo"):
        support.write(os.path.join(self.sessions, "%d.json" % pid),
                      json.dumps({"sessionId": sid, "name": name,
                                  "cwd": cwd or os.path.join(self.root, "proj"),
                                  "status": status, "updatedAt": 1,
                                  "hostSessionId": host,
                                  "messagingSocketPath": "fake-pipe"}) + "\n")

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

    def test_user_policy_also_applies_without_a_cwd(self):
        support.write(self.user_settings, '{"crossSessionInbound": "refuse"}')
        self.assertEqual(self.nc._cross_session_inbound(None), "refuse")

    def test_project_and_local_settings_can_only_tighten_inbound(self):
        cwd = os.path.join(self.root, "proj")
        paths = [self.user_settings, os.path.join(cwd, ".claude", "settings.json"),
                 os.path.join(cwd, ".claude", "settings.local.json")]
        for user, project, local, expected in (
                ("hold", "accept", "accept", "hold"),
                ("refuse", "hold", "accept", "refuse"),
                ("accept", "refuse", "hold", "refuse"),
                ("accept", "hold", "refuse", "refuse"),
                ("accept", "hold", "accept", "hold"),
                ("accept", None, None, "accept"),
                (None, "accept", "accept", None),
                (None, "hold", "always-deliver", "hold"),
                ("always-deliver", None, None, "hold"),
                ("accept", None, ["invalid"], "hold"),
                ("invalid", None, "refuse", "refuse")):
            with self.subTest(user=user, project=project, local=local):
                for path, value in zip(paths, (user, project, local)):
                    settings = {} if value is None else {"crossSessionInbound": value}
                    support.write(path, json.dumps(settings))
                self.assertEqual(self.nc._cross_session_inbound(cwd), expected)

    def test_cross_session_inbound_absent(self):
        cwd = os.path.join(self.root, "proj")
        os.makedirs(cwd, exist_ok=True)
        self.assertIsNone(self.nc._cross_session_inbound(cwd))


class DeliveryVerdictTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.sessions = os.path.join(self.root, "sessions")
        self.host_root = os.path.join(self.root, "host")
        self.projects = os.path.join(self.root, "projects")
        self.cwd = os.path.join(self.root, "proj")
        os.makedirs(self.cwd, exist_ok=True)
        for name, value in (("SESSIONS_DIR", self.sessions),
                            ("HOST_SESSIONS_DIR", self.host_root),
                            ("PROJECTS_DIR", self.projects)):
            self.patch(self.nc, name, value)
        self.registry()
        self.set_mode("auto")
        # Discovery sees only an empty placeholder. No credential I/O, even
        # on the red path: authentication and the pipe are in-memory doubles.
        self.key_path = os.path.join(self.sessions, "100.hash.key")
        support.write(self.key_path, "")
        read_json = self.nc._read_json
        self.auth = mock.Mock(return_value={"peerToken": "synthetic"})

        def read(path):
            if path == self.key_path:
                return self.auth()
            return read_json(path)

        self.patch(self.nc, "_read_json", read)
        self.opener = mock.Mock(return_value=mock.MagicMock())
        self.patch(self.nc, "_open_pipe", self.opener)
        self.patch(self.nc, "_pipe_alive", mock.Mock(return_value=(True, None)))
        self.patch(self.nc, "_registry_status", mock.Mock(return_value=("idle", 1)))
        self.patch(self.nc, "time", mock.Mock(time=itertools.count().__next__))

    def registry(self, **overrides):
        record = dict(sessionId=SID, name="demo", cwd=self.cwd, status="idle",
                      updatedAt=1, hostSessionId=HOST_ID, kind="interactive",
                      entrypoint="claude-desktop-3p", messagingSocketPath="fake-pipe")
        record.update(overrides)
        support.write(os.path.join(self.sessions, "100.json"), json.dumps(record))

    def terminal(self, status="idle"):
        self.registry(entrypoint="cli", hostSessionId=None, status=status)
        self.set_mode("bypassPermissions")

    def set_mode(self, mode):
        support.write(os.path.join(self.host_root, HOST_ID + ".json"),
                      json.dumps({"sessionId": HOST_ID, "cliSessionId": SID,
                                  "permissionMode": mode}) + "\n")

    def run_send(self, alive=True, status_after="idle", updated_after=1):
        self.nc._pipe_alive.return_value = (alive, None)
        self.nc._registry_status.return_value = (status_after, updated_after)
        return self.nc.send(SID, "hello")

    def assert_blocked(self):
        self.auth.reset_mock()
        self.opener.reset_mock()
        code, out = self.capture(self.nc.main, [SID[:8], "hello"])
        self.auth.assert_not_called()
        self.opener.assert_not_called()
        self.nc._registry_status.assert_not_called()
        self.assertEqual(code, 2)
        verdict = json.loads(out)
        self.assertEqual(verdict["status"], "failed")
        detail = verdict["detail"]
        self.assertEqual(detail["reason"], "claude_desktop_inbound_held_unsupported")
        self.assertEqual(detail["delivery"], "dropped_or_unapprovable")
        self.assertNotIn("approve in Claude Desktop", detail["note"])
        return detail

    def test_desktop_default_hold_precedes_auth_and_pipe(self):
        self.set_mode("bypassPermissions")
        detail = self.assert_blocked()
        self.assertEqual(detail["permissionMode"], "bypassPermissions")
        self.assertEqual(detail["entrypoint"], "claude-desktop-3p")
        for text in ("Auto", '~/.claude/settings.json',
                     '"crossSessionInbound": "accept"', "5 minutes"):
            self.assertIn(text, detail["note"])

    def test_explicit_local_hold_blocks_desktop_even_in_auto(self):
        support.write(self.user_settings, '{"crossSessionInbound":"accept"}')
        support.write(os.path.join(self.cwd, ".claude", "settings.local.json"),
                      '{"crossSessionInbound":"hold"}')
        detail = self.assert_blocked()
        self.assertEqual(detail["permissionMode"], "auto")
        self.assertIn("settings.local.json", detail["note"])
        self.assertNotIn("5 minutes", detail["note"])

    def test_non_dialog_hosts_are_blocked_independently_of_entrypoint(self):
        self.set_mode("bypassPermissions")
        for entry, host, kind in (("cli", HOST_ID, "interactive"),
                                  ("Claude-Desktop", None, "interactive"),
                                  ("vscode", None, "interactive"),
                                  ("ide", None, None), ("sdk-cli", None, None),
                                  ("cli", None, "non-interactive"),
                                  (None, None, "non-interactive")):
            with self.subTest(entry=entry, host=host, kind=kind):
                self.registry(entrypoint=entry, hostSessionId=host, kind=kind)
                self.assertEqual(self.assert_blocked()["entrypoint"], entry)

    def test_project_accept_cannot_relax_default_or_trusted_hold(self):
        support.write(os.path.join(self.cwd, ".claude", "settings.json"),
                      '{"crossSessionInbound":"accept"}')
        self.set_mode("bypassPermissions")
        self.assert_blocked()
        self.set_mode("auto")
        support.write(self.user_settings, '{"crossSessionInbound":"hold"}')
        self.assert_blocked()

    def test_trusted_accept_overrides_bypass_default(self):
        self.set_mode("bypassPermissions")
        support.write(self.user_settings, '{"crossSessionInbound":"accept"}')
        for before, expected in (("idle", "sent"), ("busy", "queued")):
            with self.subTest(before=before):
                self.registry(status=before)
                self.assertEqual(self.run_send()[0], expected)
                self.opener.assert_called_once_with("fake-pipe")
                self.opener.reset_mock()
                self.nc._registry_status.assert_not_called()

    def test_prompting_modes_are_direct_by_default(self):
        for mode in ("dontAsk", "manual", "default", "acceptEdits", "plan", None):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                self.assertEqual(self.run_send()[0], "sent")
                self.nc._registry_status.assert_not_called()

    def test_temporarily_unknown_mode_does_not_authorize_a_desktop_write(self):
        self.set_mode("future-mode")
        self.assert_blocked()

    def test_cli_default_hold_requires_terminal_approval(self):
        self.terminal()
        code, out = self.capture(self.nc.main, [SID, "hello"])
        self.assertEqual(code, 3)
        self.opener.assert_called_once_with("fake-pipe")
        self.assertEqual(self.opener.return_value.write.call_count, 2)
        self.nc._registry_status.assert_called()
        detail = json.loads(out)["detail"]
        self.assertEqual(detail["delivery"], "held_for_approval")
        self.assertEqual(detail["reason"], "claude_inbound_held")
        self.assertIn("terminal", detail["note"])
        self.assertIn("5 minutes", detail["note"])
        self.assertNotIn("Desktop", detail["note"])

    def test_cli_default_hold_reports_sent_on_new_activity(self):
        self.terminal()
        status, detail = self.run_send(status_after="busy", updated_after=99)
        self.assertEqual(status, "sent")
        self.assertEqual(detail["delivery"], "accepted")

    def test_cli_explicit_hold_is_not_an_expiring_dialog(self):
        self.terminal()
        support.write(self.user_settings, '{"crossSessionInbound":"hold"}')
        status, detail = self.run_send(status_after="busy", updated_after=99)
        self.assertEqual(status, "unknown")
        self.assertEqual(detail["reason"], "claude_inbound_held")
        self.assertEqual(detail["delivery"], "held_by_policy")
        self.assertIn("accept", detail["note"])
        self.assertNotIn("5 minutes", detail["note"])
        self.opener.assert_called_once_with("fake-pipe")

    def test_refuse_setting_fails_without_writing(self):
        self.set_mode("auto")
        support.write(os.path.join(self.cwd, ".claude", "settings.json"),
                      '{"crossSessionInbound": "refuse"}\n')
        support.write(os.path.join(self.cwd, ".claude", "settings.local.json"),
                      '{"crossSessionInbound":"accept"}')
        status, detail = self.nc.send(SID, "hello")
        self.auth.assert_not_called()
        self.opener.assert_not_called()
        self.assertEqual(status, "failed")
        self.assertEqual(detail["reason"], "cross_session_refused")

    def test_idle_auto_target_is_sent(self):
        self.set_mode("auto")
        status, detail = self.run_send()
        self.assertEqual(status, "sent")
        self.assertEqual(detail["delivery"], "accepted")

    def test_busy_auto_target_is_queued(self):
        self.registry(status="busy")
        status, detail = self.run_send(status_after="busy")
        self.assertEqual(status, "queued")
        self.assertEqual(detail["delivery"], "queued_on_busy_session")

    def test_bypass_mode_already_busy_without_growth_is_unknown(self):
        self.terminal(status="busy")
        status, detail = self.run_send(status_after="busy", updated_after=1)
        self.assertEqual(status, "unknown")
        self.assertEqual(detail["delivery"], "held_for_approval")

    def test_unhosted_cli_uses_its_own_registered_mode(self):
        self.patch(self.nc, "HOST_SESSIONS_DIR", os.path.join(self.root, "empty"))
        self.registry(entrypoint="cli", hostSessionId=None,
                      permissionMode="bypassPermissions")
        status, detail = self.run_send()
        self.assertEqual(status, "unknown")
        self.assertEqual(detail["delivery"], "held_for_approval")

    def test_list_displays_the_same_inbound_decision_as_send(self):
        hcb = support.load("hcb")
        self.patch(hcb, "detect_self", lambda: None)
        self.patch(hcb, "acc_summary", lambda: [])
        args = Namespace(probe=False, json=False, json_out=None)
        self.set_mode("bypassPermissions")
        for setting, expected in ((None, "hold(no-dialog)"), ("accept", "accept"),
                                  ("refuse", "refuse")):
            with self.subTest(setting=setting):
                if setting:
                    support.write(self.user_settings,
                                  json.dumps({"crossSessionInbound": setting}))
                data = {"antigravity": {"sessions": []}, "codex": {"sessions": []},
                        "claude": {"sessions": self.nc.find_sessions()}}
                proc = mock.Mock(stdout=json.dumps(data).encode(), returncode=0)
                with mock.patch.object(hcb.subprocess, "run", return_value=proc):
                    code, out = self.capture(hcb.do_list, args)
                self.assertEqual(code, 0)
                self.assertIn("perm=bypassPermissions inbound=" + expected, out)
        self.auth.assert_not_called()
        self.opener.assert_not_called()

    def test_closed_pipe_is_failed(self):
        self.set_mode("auto")
        status, detail = self.run_send(alive=False)
        self.assertEqual(status, "failed")
        self.assertIn("closed", detail)


class UnloadedSessionTests(_TempCase):
    def setUp(self):
        super().setUp()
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
        self.patch(self.hcb, "_claude_matches", lambda tid: [])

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
