# -*- coding: utf-8 -*-
"""CLI contracts: argument isolation, reply syntax, JSON fields, exception paths.

Covers branch ``fix/cli-and-ipc-contracts``.
"""
import io
import json
import os
import subprocess
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from unittest import mock

import support


def capture(fn, *args):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = fn(*args)
    return code, buf.getvalue().strip()


def send_args(**kw):
    base = dict(agy=None, codex=None, codex_resume=None, claude=None,
                resume=False, target=None, message="hello", title="t",
                codex_model=None, bypass_sandbox=False)
    base.update(kw)
    return Namespace(**base)


class NormTests(unittest.TestCase):
    def setUp(self):
        self.hcb = support.load("hcb")

    def test_drive_root_does_not_double_separator(self):
        recs = [{"participant": "p1", "state": "open",
                 "checkoutRoot": "D:\\", "mtime": 1}]
        with mock.patch.object(self.hcb, "scan_acc_sessions",
                               return_value=recs):
            got = self.hcb._resolve_own_participant("D:\\sub")
        self.assertIsNotNone(got)
        self.assertEqual(got[0]["participant"], "p1")

    def test_subdirectory_still_matches(self):
        recs = [{"participant": "p2", "state": "open",
                 "checkoutRoot": "D:\\work\\proj", "mtime": 1}]
        with mock.patch.object(self.hcb, "scan_acc_sessions",
                               return_value=recs):
            got = self.hcb._resolve_own_participant("D:\\work\\proj\\src")
        self.assertEqual(got[0]["participant"], "p2")


class ReplySyntaxTests(unittest.TestCase):
    def setUp(self):
        self.hcb = support.load("hcb")

    def test_old_three_argument_syntax(self):
        got = self.hcb._parse_reply_args("part", "message_1", "body")
        self.assertEqual(got, {"participant": "part",
                               "message_id": "message_1", "body": "body"})

    def test_new_two_argument_syntax(self):
        got = self.hcb._parse_reply_args("message_1", "body", None)
        self.assertEqual(got, {"participant": None,
                               "message_id": "message_1", "body": "body"})

    def test_participant_named_message_prefix_stays_participant(self):
        got = self.hcb._parse_reply_args("message_agent", "message_9", "body")
        self.assertEqual(got["participant"], "message_agent")
        self.assertEqual(got["message_id"], "message_9")

    def test_reply_uses_message_workspace_when_cwd_omitted(self):
        lookup = mock.Mock(return_value={"workspaceId": "W1",
                                         "recipients": ["p"]})
        attach_cwd = mock.Mock(return_value="C:/work")
        fake_proc = mock.Mock(returncode=0, stdout=b"ok", stderr=b"")
        with mock.patch.object(self.hcb, "_lookup_message", lookup), \
                mock.patch.object(self.hcb, "_attach_cwd", attach_cwd), \
                mock.patch.object(self.hcb, "_attach",
                                  return_value=(("s", "g"), None)), \
                mock.patch.object(self.hcb, "_acc",
                                  return_value=fake_proc):
            code, out = capture(self.hcb.do_reply, "p", "message_1",
                                "body", None)
        self.assertEqual(code, 0)
        self.assertEqual(attach_cwd.call_args.kwargs.get("workspace_id"), "W1")
        self.assertEqual(json.loads(out)["status"], "sent")


class InboxCandidateTests(unittest.TestCase):
    def setUp(self):
        self.hcb = support.load("hcb")

    def test_newest_open_record_wins(self):
        recs = [
            {"participant": "p", "state": "open", "mtime": 1,
             "harness": "old", "checkoutRoot": "C:/old"},
            {"participant": "p", "state": "open", "mtime": 9,
             "harness": "new", "checkoutRoot": "C:/new"},
            {"participant": "closed", "state": "closed", "mtime": 99},
        ]
        with mock.patch.object(self.hcb, "scan_acc_sessions",
                               return_value=recs):
            cands = self.hcb._inbox_candidates(".")
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["harness"], "new")


class SendContractTests(unittest.TestCase):
    def setUp(self):
        self.hcb = support.load("hcb")
        patcher = mock.patch.object(self.hcb, "detect_self",
                                    return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_target_and_explicit_flag_conflict_is_refused(self):
        code, out = capture(self.hcb.do_send,
                            send_args(target="tid-a", agy="conv-b"))
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "failed")
        self.assertIn("conflict", payload["detail"].lower())

    def test_resume_rejects_non_codex_platform(self):
        with mock.patch.object(self.hcb, "resolve_target",
                               return_value={"ok": True, "platform": "agy",
                                             "id": "conv-full"}):
            code, out = capture(self.hcb.do_send,
                                send_args(target="conv", resume=True))
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertIn("only applies to codex", payload["detail"])

    def test_resume_rejects_unknown_id_without_spawning(self):
        with mock.patch.object(self.hcb, "resolve_target",
                               return_value={"ok": False,
                                             "detail": "unknown id 'x'"}), \
                mock.patch.object(self.hcb.subprocess, "run") as run:
            code, out = capture(self.hcb.do_send,
                                send_args(target="x", resume=True))
        self.assertEqual(code, 2)
        self.assertIn("unknown", json.loads(out)["detail"])
        run.assert_not_called()

    def test_ambiguous_auto_target_is_refused(self):
        rows = [{"platform": "claude", "id": "s1"},
                {"platform": "claude", "id": "s2"}]
        with mock.patch.object(self.hcb, "resolve_target",
                               return_value={"ok": False,
                                             "detail": "ambiguous",
                                             "candidates": rows}):
            code, out = capture(self.hcb.do_send, send_args(target="s"))
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(len(payload["candidates"]), 2)

    def test_send_timeout_is_unknown_exit_3(self):
        ok = {"ok": True, "platform": "codex",
              "id": "aaaaaaaa-1111-2222-3333-444444444444"}
        with mock.patch.object(self.hcb, "resolve_target", return_value=ok), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  side_effect=subprocess.TimeoutExpired(
                                      ["x"], 1)):
            code, out = capture(self.hcb.do_send, send_args(target="aaaaaa"))
        payload = json.loads(out)
        self.assertEqual(code, 3)
        self.assertEqual(payload["status"], "unknown")

    def test_send_oserror_is_failed_exit_2(self):
        ok = {"ok": True, "platform": "codex",
              "id": "aaaaaaaa-1111-2222-3333-444444444444"}
        with mock.patch.object(self.hcb, "resolve_target", return_value=ok), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  side_effect=FileNotFoundError("missing")):
            code, out = capture(self.hcb.do_send, send_args(target="aaaaaa"))
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "failed")

    def test_message_is_passed_via_stdin(self):
        ok = {"ok": True, "platform": "codex",
              "id": "aaaaaaaa-1111-2222-3333-444444444444"}
        proc = mock.Mock(returncode=0, stdout=b'{"status":"sent"}',
                         stderr=b"")
        with mock.patch.object(self.hcb, "resolve_target", return_value=ok), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  return_value=proc) as run:
            capture(self.hcb.do_send, send_args(target="aaaaaa",
                                                message="- item"))
        cmd = run.call_args.args[0]
        self.assertIn("--stdin", cmd)
        self.assertNotIn("- item", cmd)
        self.assertEqual(run.call_args.kwargs.get("input"), b"- item")

    def test_codex_reasoning_effort_flag_reaches_native_send(self):
        proc = mock.Mock(returncode=0, stdout=b'{"status":"sent"}',
                         stderr=b"")
        args = send_args(codex_resume="tid", codex_model="gpt-6",
                         codex_reasoning_effort="high")
        with mock.patch.object(self.hcb, "_codex_matches",
                               return_value=["tid-full"]), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  return_value=proc) as run:
            capture(self.hcb.do_send, args)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--codex-reasoning-effort") + 1], "high")
        self.assertEqual(cmd[cmd.index("--codex-model") + 1], "gpt-6")
        parsed = self.hcb.build_parser().parse_args(
            ["send", "--codex-resume", "tid", "--codex-reasoning-effort",
             "xhigh", "hello"])
        self.assertEqual(parsed.codex_reasoning_effort, "xhigh")


class ListContractTests(unittest.TestCase):
    def setUp(self):
        self.hcb = support.load("hcb")
        self.hcb.detect_self = lambda: None
        self.proc = mock.Mock(returncode=0, stdout=b"{}", stderr=b"")

    def test_default_list_is_fast_even_with_json(self):
        with mock.patch.object(self.hcb.subprocess, "run",
                               return_value=self.proc) as run:
            capture(self.hcb.do_list,
                    Namespace(probe=False, json=True, json_out=None))
        self.assertIn("--fast", run.call_args.args[0])

    def test_probe_disables_fast(self):
        with mock.patch.object(self.hcb.subprocess, "run",
                               return_value=self.proc) as run:
            capture(self.hcb.do_list,
                    Namespace(probe=True, json=True, json_out=None))
        self.assertNotIn("--fast", run.call_args.args[0])

    def test_list_timeout_returns_failed_json(self):
        with mock.patch.object(self.hcb.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired(
                                   ["x"], 1)):
            code, out = capture(self.hcb.do_list,
                                Namespace(probe=False, json=True,
                                          json_out=None))
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["status"], "failed")

    def test_list_missing_executable_returns_failed_json(self):
        with mock.patch.object(self.hcb.subprocess, "run",
                               side_effect=FileNotFoundError("python")):
            code, out = capture(self.hcb.do_list,
                                Namespace(probe=False, json=True,
                                          json_out=None))
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["status"], "failed")


class NativeClaudeContractTests(unittest.TestCase):
    def setUp(self):
        self.nc = support.load("claude")

    def test_double_dash_keeps_dash_prefixed_target(self):
        with mock.patch.object(self.nc, "send",
                               return_value=("sent", None)) as send, \
                mock.patch.object(self.nc, "find_sessions",
                                  return_value=[]):
            code, out = capture(self.nc.main, ["--", "--list", "hello"])
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["channel"], "claude-pipe")
        self.assertEqual(payload["action"], "send")
        self.assertEqual(payload["target"], "--list")
        send.assert_called_once_with("--list", "hello")

    def test_list_flag_prints_sessions(self):
        sessions = [{"pid": 7, "sessionId": "sid-7"}]
        with mock.patch.object(self.nc, "find_sessions",
                               return_value=sessions):
            code, out = capture(self.nc.main, ["--list"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), sessions)

    def test_missing_arguments_returns_usage(self):
        code, _out = capture(self.nc.main, ["only-target"])
        self.assertEqual(code, 2)

    def test_pipe_probe_is_read_only(self):
        if os.name != "nt":
            self.skipTest("Windows named-pipe API")
        rfd, wfd = os.pipe()
        reader = os.fdopen(rfd, "rb", 0)
        try:
            alive, _why = self.nc._pipe_alive(reader)
            self.assertTrue(alive)
        finally:
            reader.close()
            os.close(wfd)


class NativeSendContractTests(unittest.TestCase):
    def setUp(self):
        self.ns = support.load("send")

    def test_emit_adds_action_send(self):
        code, out = capture(self.ns.emit, "sent", "agentapi", "conv-1", None)
        payload = json.loads(out)
        self.assertEqual(code, "sent")
        self.assertEqual(payload["action"], "send")
        self.assertEqual(payload["channel"], "agentapi")
        self.assertTrue(payload["ok"])

    def test_rollout_snapshot_detects_new_file(self):
        before = {"a": (100.0, 10)}
        after = {"a": (100.0, 10), "b": (50.0, 5)}
        self.assertTrue(self.ns._rollout_changed(before, after))

    def test_rollout_snapshot_detects_growth(self):
        self.assertTrue(self.ns._rollout_changed(
            {"a": (100.0, 10)}, {"a": (100.0, 11)}))
        self.assertTrue(self.ns._rollout_changed(
            {"a": (100.0, 10)}, {"a": (101.0, 10)}))
        self.assertFalse(self.ns._rollout_changed(
            {"a": (100.0, 10)}, {"a": (100.0, 10)}))


if __name__ == "__main__":
    unittest.main()
