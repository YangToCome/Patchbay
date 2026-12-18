# -*- coding: utf-8 -*-
"""Review hardening: resume stdin/cwd/exe, prefix resolve, list outputs, --from.

Covers branch ``fix/review-hardening`` (5 findings from the main review).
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
SID2 = "11111111-9999-8888-7777-666666666666"
HOST_ID = "local_aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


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


class ResumeHardeningTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.nc = support.load("claude")
        self.sessions = os.path.join(self.root, "sessions")
        self.projects = os.path.join(self.root, "projects")
        self.hosts = os.path.join(self.root, "host")
        os.makedirs(self.sessions, exist_ok=True)
        self.patch(self.nc, "SESSIONS_DIR", self.sessions)
        self.patch(self.nc, "PROJECTS_DIR", self.projects)
        self.patch(self.nc, "HOST_SESSIONS_DIR", self.hosts)
        self.transcript = os.path.join(self.projects, "enc", SID + ".jsonl")
        support.write(self.transcript, '{"type":"user","cwd":"C:/none"}\n')

    def host_record(self, cwd, cli_sid=SID):
        support.write(os.path.join(self.hosts, HOST_ID + ".json"),
                      json.dumps({"sessionId": HOST_ID,
                                  "cliSessionId": cli_sid,
                                  "permissionMode": "auto",
                                  "cwd": cwd}) + "\n")

    def fake_proc(self):
        proc = mock.Mock(returncode=0, stdout=b"ok", stderr=b"")

        def fake_run(cmd, **kwargs):
            with open(self.transcript, "a", encoding="utf-8") as fh:
                fh.write('{"type":"assistant"}\n')
            return proc
        return fake_run

    def test_message_passed_via_stdin_not_argv(self):
        with mock.patch.object(self.nc.subprocess, "run",
                               side_effect=self.fake_proc()) as run:
            status, _detail = self.nc.resume_session(SID, "- item\nline2")
        self.assertEqual(status, "sent")
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[1:], ["-p", "--resume", SID])
        self.assertNotIn("- item\nline2", cmd)
        self.assertEqual(run.call_args.kwargs.get("input"),
                         b"- item\nline2")

    def test_cwd_prefers_host_record(self):
        self.host_record(self.root)
        with mock.patch.object(self.nc.subprocess, "run",
                               side_effect=self.fake_proc()) as run:
            self.nc.resume_session(SID, "hello")
        self.assertEqual(run.call_args.kwargs.get("cwd"), self.root)

    def test_cwd_falls_back_to_transcript(self):
        project = os.path.join(self.root, "proj")
        os.makedirs(project, exist_ok=True)
        support.write(self.transcript,
                      json.dumps({"type": "user", "cwd": project}) + "\n")
        with mock.patch.object(self.nc.subprocess, "run",
                               side_effect=self.fake_proc()) as run:
            self.nc.resume_session(SID, "hello")
        self.assertEqual(run.call_args.kwargs.get("cwd"), project)

    def test_cwd_none_when_not_a_directory(self):
        self.host_record(os.path.join(self.root, "does-not-exist"))
        support.write(self.transcript, '{"type":"user"}\n')
        with mock.patch.object(self.nc.subprocess, "run",
                               side_effect=self.fake_proc()) as run:
            self.nc.resume_session(SID, "hello")
        self.assertIsNone(run.call_args.kwargs.get("cwd"))

    def test_claude_exe_prefers_which(self):
        self.patch(self.nc.shutil, "which", lambda name: "C:/bin/claude.exe")
        self.assertEqual(self.nc._find_claude_exe(), "C:/bin/claude.exe")

    def test_claude_exe_falls_back_to_newest_localappdata(self):
        base = os.path.join(self.root, "Claude-3p", "claude-code")
        old = os.path.join(base, "v1", "claude.exe")
        new = os.path.join(base, "v2", "claude.exe")
        support.write(old, "old")
        support.write(new, "new")
        os.utime(old, (100, 100))
        os.utime(new, (200, 200))
        self.patch(self.nc.shutil, "which", lambda name: None)
        self.patch(self.nc, "CLAUDE_3P_DIR", base)
        self.assertEqual(self.nc._find_claude_exe(), new)

    def test_claude_exe_last_resort(self):
        self.patch(self.nc.shutil, "which", lambda name: None)
        self.patch(self.nc, "CLAUDE_3P_DIR",
                   os.path.join(self.root, "empty"))
        self.assertEqual(self.nc._find_claude_exe(), "claude")


class ResumeTargetResolutionTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.nc = support.load("claude")
        self.sessions = os.path.join(self.root, "sessions")
        self.projects = os.path.join(self.root, "projects")
        os.makedirs(self.sessions, exist_ok=True)
        for name, value in (("SESSIONS_DIR", self.sessions),
                            ("PROJECTS_DIR", self.projects),
                            ("HOST_SESSIONS_DIR",
                             os.path.join(self.root, "host"))):
            self.patch(self.nc, name, value)
        self.transcript = os.path.join(self.projects, "enc", SID + ".jsonl")
        support.write(self.transcript, '{"type":"user"}\n')

    def test_prefix_resolves_to_full_session_id(self):
        def fake_run(cmd, **kwargs):
            with open(self.transcript, "a", encoding="utf-8") as fh:
                fh.write('{"type":"assistant"}\n')
            return mock.Mock(returncode=0, stdout=b"ok", stderr=b"")

        stdin = io.TextIOWrapper(io.BytesIO(b"hello"), encoding="utf-8")
        with mock.patch.object(self.nc.subprocess, "run",
                               side_effect=fake_run), \
                mock.patch.object(self.nc.sys, "argv",
                                  ["native-claude.py", "--resume", SID[:8],
                                   "hello"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = self.nc.main(["--resume", SID[:8], "hello"])
        payload = json.loads(buf.getvalue().strip())
        self.assertEqual(code, 0)
        self.assertEqual(payload["target"], SID)
        self.assertEqual(payload["status"], "sent")

    def test_ambiguous_prefix_is_refused(self):
        support.write(os.path.join(self.projects, "enc", SID2 + ".jsonl"),
                      '{"type":"user"}\n')
        with mock.patch.object(self.nc.subprocess, "run") as run:
            status, detail = self.nc.resume_session(SID[:8], "hello")
        run.assert_not_called()
        self.assertEqual(status, "failed")
        self.assertEqual(detail["reason"], "claude_session_ambiguous")
        self.assertEqual(sorted(detail["candidates"]), sorted([SID, SID2]))


class HcbListHardeningTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.hcb = support.load("hcb")

    def _proc(self):
        data = {
            "generatedAt": "now",
            "antigravity": {"sessions": [], "windows": [],
                            "desktopEndpoint": {}},
            "codex": {"sessions": [], "windows": [],
                      "desktopApp": {"installed": False}},
            "claude": {"sessions": [{"sessionId": SID, "pid": 7}]},
            "accBindingsTotal": 0,
        }
        return mock.Mock(returncode=0,
                         stdout=json.dumps(data).encode("utf-8"),
                         stderr=b"")

    def test_json_out_file_matches_json_stdout(self):
        out_path = os.path.join(self.root, "list.json")
        me = {"platform": "claude", "id": SID}
        acc = [{"participant": "p1"}]
        with mock.patch.object(self.hcb, "detect_self", return_value=me), \
                mock.patch.object(self.hcb, "acc_summary",
                                  return_value=acc), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  return_value=self._proc()) as run:
            code, out = self.capture(
                self.hcb.do_list,
                Namespace(probe=False, json=True, json_out=out_path,
                          self_only=False))
        self.assertEqual(code, 0)
        self.assertNotIn("--json-out", run.call_args.args[0])
        stdout_payload = json.loads(out)
        file_payload = json.load(open(out_path, encoding="utf-8"))
        self.assertEqual(stdout_payload, file_payload)
        self.assertEqual(file_payload["acc"], {"openSessions": acc})
        self.assertTrue(file_payload["claude"]["sessions"][0]["self"])

    def test_json_out_written_in_text_mode_too(self):
        out_path = os.path.join(self.root, "list.json")
        me = {"platform": "claude", "id": SID}
        with mock.patch.object(self.hcb, "detect_self", return_value=me), \
                mock.patch.object(self.hcb, "acc_summary", return_value=[]), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  return_value=self._proc()):
            code, _out = self.capture(
                self.hcb.do_list,
                Namespace(probe=False, json=False, json_out=out_path,
                          self_only=False))
        self.assertEqual(code, 0)
        payload = json.load(open(out_path, encoding="utf-8"))
        self.assertIn("acc", payload)
        self.assertTrue(payload["claude"]["sessions"][0]["self"])

    def test_list_self_skips_discovery_subprocess(self):
        me = {"platform": "claude", "id": SID}
        with mock.patch.object(self.hcb, "detect_self", return_value=me), \
                mock.patch.object(self.hcb.subprocess, "run",
                                  side_effect=AssertionError("must not run")):
            code, out = self.capture(
                self.hcb.do_list,
                Namespace(probe=False, json=True, json_out=None,
                          self_only=True))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["self"], me)

    def test_parse_from_rejects_empty_and_whitespace(self):
        for bad in ("claude:", ":", "claude: ", "bad id", "bad\nid", ""):
            with self.assertRaises(ValueError, msg=bad):
                self.hcb._parse_from(bad)
        self.assertIsNone(self.hcb._parse_from(None))

    def test_send_with_invalid_from_fails_structured(self):
        args = Namespace(agy=None, codex=None, codex_resume=None, claude=None,
                         claude_resume=None, resume=False, target="tid",
                         message="hello", title="t", codex_model=None,
                         bypass_sandbox=False, from_="claude:", raw=False,
                         stdin=False, message_file=None)
        with mock.patch.object(self.hcb, "detect_self", return_value=None):
            code, out = self.capture(self.hcb.do_send, args)
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "failed")
        self.assertIn("from", payload["detail"].lower())


if __name__ == "__main__":
    unittest.main()
