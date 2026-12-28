# -*- coding: utf-8 -*-
"""Self identification, reply envelope, zero-escape input, ACC summary.

Covers branch ``feature/envelope-self-and-stdin``:
- ``hcb list --self`` resolves the caller's own session deterministically
- ``hcb send`` prefixes a single-line reply envelope only for AI callers
- ``--stdin`` / ``--message-file`` avoid shell quoting entirely
- ``hcb list --json`` exposes ACC open sessions; inbox failures give commands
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
PID = "100"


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


class SelfIdentityTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")
        self.nc = support.load("claude")
        self.sessions = os.path.join(self.root, "sessions")
        self.patch(self.nc, "SESSIONS_DIR", self.sessions)
        self.patch(self.nc, "USER_SETTINGS_PATH", os.path.join(self.root, "settings.json"))
        self.patch(self.nc, "HOST_SESSIONS_DIR", os.path.join(self.root, "host"))
        self.patch(self.nc, "PROJECTS_DIR", os.path.join(self.root, "projects"))
        self.patch(self.hcb, "_load_native_claude", lambda: self.nc)
        support.write(os.path.join(self.sessions, PID + ".json"),
                      json.dumps({"sessionId": SID, "name": "demo",
                                  "cwd": self.root, "status": "idle",
                                  "updatedAt": 1,
                                  "messagingSocketPath": "x"}) + "\n")

    def test_self_resolves_from_env_and_registry(self):
        with mock.patch.dict(os.environ,
                             support.clean_env(CLAUDE_CODE_SESSION_ID=SID,
                                               CLAUDE_PID=PID), clear=True):
            me = self.hcb.detect_self()
        self.assertEqual(me["platform"], "claude")
        self.assertEqual(me["id"], SID)
        self.assertEqual(me["confidence"], "exact")
        self.assertEqual(me["cwd"], self.root)

    def test_self_ignores_env_id_missing_from_registry(self):
        with mock.patch.dict(os.environ,
                             support.clean_env(
                                 CLAUDE_CODE_SESSION_ID="not-a-session"),
                             clear=True):
            self.assertIsNone(self.hcb.detect_self())

    def test_self_none_without_env(self):
        with mock.patch.dict(os.environ, support.clean_env(), clear=True):
            self.assertIsNone(self.hcb.detect_self())

    def test_list_self_prints_only_self(self):
        with mock.patch.dict(os.environ,
                             support.clean_env(CLAUDE_CODE_SESSION_ID=SID,
                                               CLAUDE_PID=PID), clear=True):
            code, out = self.capture(self.hcb.do_list,
                                     Namespace(probe=False, json=True,
                                               json_out=None, self_only=True))
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["self"]["id"], SID)

    def test_list_self_without_identity_fails(self):
        with mock.patch.dict(os.environ, support.clean_env(), clear=True):
            code, out = self.capture(self.hcb.do_list,
                                     Namespace(probe=False, json=True,
                                               json_out=None, self_only=True))
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["action"], "list")

    def test_self_flag_marks_matching_session(self):
        data = {"claude": {"sessions": [
            {"sessionId": SID, "pid": int(PID)},
            {"sessionId": "other", "pid": 2}]}}
        me = {"platform": "claude", "id": SID}
        marked = self.hcb._mark_self(data, me)
        self.assertTrue(marked["claude"]["sessions"][0]["self"])
        self.assertNotIn("self", marked["claude"]["sessions"][1])


class EnvelopeTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")

    def test_envelope_added_for_known_sender(self):
        me = {"platform": "claude", "id": SID}
        text = self.hcb._with_envelope("hello", me, raw=False)
        self.assertTrue(text.startswith("[hcb from=claude:%s" % SID))
        self.assertIn('reply="hcb send %s' % SID, text)
        self.assertTrue(text.endswith("\nhello"))
        self.assertEqual(len(text.split("\n")), 2)

    def test_no_envelope_for_human_terminal(self):
        self.assertEqual(self.hcb._with_envelope("hello", None, raw=False),
                         "hello")

    def test_raw_disables_envelope(self):
        me = {"platform": "claude", "id": SID}
        self.assertEqual(self.hcb._with_envelope("hello", me, raw=True),
                         "hello")

    def test_explicit_from_is_used(self):
        me = self.hcb._parse_from("codex:" + SID)
        self.assertEqual(me, {"platform": "codex", "id": SID})
        me2 = self.hcb._parse_from(SID)
        self.assertEqual(me2, {"platform": None, "id": SID})

    def test_send_uses_envelope_and_stdin(self):
        res = {"ok": True, "platform": "codex", "id": SID}
        proc = mock.Mock(returncode=0,
                         stdout=b'{"ok": true, "status": "sent"}', stderr=b"")
        args = Namespace(agy=None, codex=None, codex_resume=None, claude=None,
                         claude_resume=None, resume=False, target=SID,
                         message="hello", title="t", codex_model=None,
                         bypass_sandbox=False, from_="claude:" + SID,
                         raw=False, stdin=False, message_file=None)
        with mock.patch.object(self.hcb, "resolve_target", return_value=res), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  return_value=proc) as run:
            self.capture(self.hcb.do_send, args)
        kwargs = run.call_args.kwargs
        self.assertIn("input", kwargs)
        self.assertIn(b"[hcb from=claude:", kwargs["input"])
        self.assertIn(b"hello", kwargs["input"])
        self.assertIn("--stdin", run.call_args.args[0])


class MessageInputTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")

    def test_resolve_message_stdin_strips_bom(self):
        payload = "\ufeffline1\nline2 \"quoted\" \\ path\n".encode("utf-8")
        with mock.patch.object(self.hcb.sys, "stdin",
                               io.TextIOWrapper(io.BytesIO(payload),
                                                encoding="utf-8")):
            text = self.hcb._resolve_message(None, use_stdin=True,
                                             message_file=None)
        self.assertEqual(text, 'line1\nline2 "quoted" \\ path\n')

    def test_resolve_message_file(self):
        path = os.path.join(self.root, "msg.txt")
        support.write(path, "\ufeffhello\nworld\n")
        text = self.hcb._resolve_message(None, use_stdin=False,
                                         message_file=path)
        self.assertEqual(text, "hello\nworld\n")

    def test_resolve_message_positional(self):
        self.assertEqual(self.hcb._resolve_message("- item", False, None),
                         "- item")

    def test_empty_input_is_rejected(self):
        path = os.path.join(self.root, "empty.txt")
        support.write(path, "")
        with self.assertRaises(ValueError):
            self.hcb._resolve_message(None, False, path)

    def test_conflicting_inputs_rejected(self):
        with self.assertRaises(ValueError):
            self.hcb._resolve_message("hi", True, None)

    def test_native_claude_accepts_stdin(self):
        nc = support.load("claude")
        argv = ["--stdin", "--", SID]
        payload = "\ufeffmulti\nline\n"
        with mock.patch.object(nc.sys, "stdin",
                               io.TextIOWrapper(
                                   io.BytesIO(payload.encode("utf-8")),
                                   encoding="utf-8")), \
                mock.patch.object(nc, "send",
                                  return_value=("sent", None)) as send:
            code, _out = self.capture(nc.main, argv)
        self.assertEqual(code, 0)
        send.assert_called_once_with(SID, "multi\nline\n")


class ReplyStdinRoutingTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")

    def run_main(self, argv, body="reply body\n"):
        captured = {}

        def fake_reply(first, second, third, cwd):
            captured.update(first=first, second=second, third=third, cwd=cwd)
            return 0

        stdin = io.TextIOWrapper(io.BytesIO(body.encode("utf-8")),
                                 encoding="utf-8")
        with mock.patch.object(self.hcb.sys, "argv", argv), \
                mock.patch.object(self.hcb.sys, "stdin", stdin), \
                mock.patch.object(self.hcb, "do_reply", side_effect=fake_reply):
            with self.assertRaises(SystemExit) as ctx:
                self.hcb.main()
        return ctx.exception.code, captured

    def test_new_syntax_reply_stdin(self):
        code, got = self.run_main(["hcb", "reply", "message_1", "--stdin"])
        self.assertEqual(code, 0)
        self.assertEqual((got["first"], got["second"], got["third"]),
                         ("message_1", "reply body\n", None))

    def test_old_syntax_reply_stdin(self):
        code, got = self.run_main(
            ["hcb", "reply", "part", "message_1", "--stdin"])
        self.assertEqual(code, 0)
        self.assertEqual((got["first"], got["second"], got["third"]),
                         ("part", "message_1", "reply body\n"))

    def test_three_positionals_plus_stdin_is_refused(self):
        code, got = self.run_main(
            ["hcb", "reply", "part", "message_1", "inline", "--stdin"])
        self.assertEqual(code, 2)
        self.assertEqual(got, {})


class AccSummaryTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")
        self.sessions = support.load("sessions")

    def test_acc_summary_lists_open_sessions(self):
        recs = [{"participant": "p1", "workspaceId": "workspace_W1",
                 "checkoutRoot": "C:/w1", "harness": "cli", "state": "open",
                 "mtime": 5},
                {"participant": "p1", "workspaceId": "workspace_W0",
                 "checkoutRoot": None, "harness": "cli", "state": "closed",
                 "mtime": 1}]
        with mock.patch.object(self.hcb, "scan_acc_sessions",
                               return_value=recs):
            summary = self.hcb.acc_summary()
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["participant"], "p1")
        self.assertEqual(summary[0]["workspaceId"], "workspace_W1")

    def test_inbox_failure_gives_actionable_commands(self):
        recs = [{"participant": "patchbay", "workspaceId": "workspace_W1",
                 "checkoutRoot": "C:/w1", "harness": "cli", "state": "open",
                 "mtime": 5}]
        with mock.patch.object(self.hcb, "scan_acc_sessions",
                               return_value=recs):
            code, out = self.capture(self.hcb.do_receive, None, 15,
                                     "D:/no/such/cwd")
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertIn("hcb inbox patchbay", payload["detail"])
        self.assertEqual(payload["candidates"][0]["participant"], "patchbay")


class SelfEnvIsolationTests(unittest.TestCase):
    """单测必须与宿主 harness 注入的自身份变量隔离。"""

    def test_support_filter_covers_the_runtime_priority_chain(self):
        hcb = support.load("hcb")
        names = {name for _platform, name in hcb._SELF_ENV_PRIORITY}
        names |= {"CLAUDE_SESSION_ID", "CLAUDE_PID"}
        missing = names - set(support.SELF_ENV_VARS)
        self.assertEqual(missing, set(),
                         "support.SELF_ENV_VARS 落后于 hcb._SELF_ENV_PRIORITY")

    def test_clean_env_drops_the_ambient_self_variables(self):
        hcb = support.load("hcb")
        names = [name for _platform, name in hcb._SELF_ENV_PRIORITY]
        with mock.patch.dict(os.environ,
                             {name: "sentinel" for name in names},
                             clear=False):
            cleaned = support.clean_env()
        self.assertEqual([name for name in names if name in cleaned], [])


if __name__ == "__main__":
    unittest.main()
