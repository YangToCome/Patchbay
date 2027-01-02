# -*- coding: utf-8 -*-
"""Ten-harness one-to-one delivery verdicts.

Covers branch ``feature/ten-harness-one-to-one-send``:
- honest ``*_requires_resume`` verdicts for workbuddy / dsh / zcode / opencode
  (a normal ``hcb send`` never triggers a model round on its own)
- cold-wake command assembly: body travels on stdin, ZCode stays in
  ``--mode guarded`` unless ``--bypass-sandbox`` is given, OpenCode never gets
  ``--auto``
- StepCode live HTTP is only reachable with an explicitly provided
  ``HCB_STEPCODE_COOKIE`` (no credential file is ever read)
- ``*_pull_only`` verdicts for pi / minimax, which have no inbound door
- explicit platform flags and their aliases
"""
import json
import os
import posixpath
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import support

UUID_A = "aaaaaaaa-1111-2222-3333-444444444444"


def _db(path, statements):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    con = sqlite3.connect(path)
    try:
        for sql in statements:
            con.execute(sql)
        con.commit()
    finally:
        con.close()


class _StepCodeHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep the test output clean
        pass

    def do_GET(self):
        # /healthz 是 StepCode 的公开健康检查（端口探测靠它）
        payload = json.dumps({"ok": True}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        self.server.seen.append({"path": self.path, "body": body,
                                 "cookie": self.headers.get("Cookie")})
        status = self.server.reply_status
        payload = json.dumps({"ok": status == 202}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class _TempCase(unittest.TestCase):
    def setUp(self):
        provider_env = mock.patch.dict(os.environ)
        provider_env.start()
        self.addCleanup(provider_env.stop)
        for key in ("ZCODE_BUILTIN_PROVIDER_CONFIG_FILE",
                    "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"):
            os.environ.pop(key, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        self.harnesses = support.load("harnesses")
        self.hcb = support.load("hcb")
        self.patch(self.harnesses, "WORKBUDDY_DIRS",
                   (os.path.join(self.root, "workbuddy"),))
        self.patch(self.harnesses, "DSH_HOME",
                   os.path.join(self.root, "dsh"))
        self.patch(self.harnesses, "ZCODE_HOME",
                   os.path.join(self.root, "zcode"))
        self.patch(self.harnesses, "MINIMAX_HOME",
                   os.path.join(self.root, "minimax"))
        self.patch(self.harnesses, "STEPCODE_HOME",
                   os.path.join(self.root, "stepcode"))
        self.patch(self.harnesses, "PI_HOME",
                   os.path.join(self.root, "pi-desktop"))
        self.patch(self.harnesses, "CODEBUDDY_AUTH_DIR",
                   os.path.join(self.root, "codebuddy-auth"))
        self.patch(self.harnesses, "CODEBUDDY_HOME_DIR",
                   os.path.join(self.root, "codebuddy-home"))
        self.real_global_codebuddy_runner = getattr(
            self.harnesses, "_global_codebuddy_runner", None)
        self.patch(self.harnesses, "_global_codebuddy_runner", lambda: None)
        self.real_opencode_cli = self.harnesses._opencode_cli
        self.patch(self.harnesses, "_opencode_cli", lambda: None)
        self.patch(self.hcb, "_load_native_harnesses",
                   lambda: self.harnesses)
        self.patch(self.hcb, "detect_self", lambda: None)

    def patch(self, obj, name, value):
        p = mock.patch.object(obj, name, value, create=True)
        p.start()
        self.addCleanup(p.stop)

    def fake_run(self, returncode=0, stdout=b"", stderr=b""):
        """Replace subprocess.run and record the assembled command."""
        calls = []

        def _run(cmd, **kwargs):
            calls.append({"cmd": list(cmd), "kwargs": kwargs})
            return mock.Mock(returncode=returncode, stdout=stdout,
                              stderr=stderr)

        return calls, _run


class RequiresResumeTests(_TempCase):
    def _verdict(self, platform, sid="sess-1"):
        return self.harnesses.send_extra_harness(platform, sid, "hello")

    def test_workbuddy_requires_resume(self):
        v = self._verdict("workbuddy", "wb-1")
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "workbuddy_requires_resume")
        self.assertIn("--resume", v["detail"]["hint"])

    def test_dsh_requires_resume(self):
        v = self._verdict("dsh", UUID_A)
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "dsh_requires_resume")

    def test_zcode_requires_resume(self):
        v = self._verdict("zcode", "sess_1")
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "zcode_requires_resume")

    def test_opencode_requires_resume(self):
        v = self._verdict("opencode", "ses_1")
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "opencode_requires_resume")
        self.assertIn("--resume", v["detail"]["hint"])

    def test_no_subprocess_is_started_without_resume(self):
        calls, runner = self.fake_run()
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            self.harnesses.send_extra_harness("workbuddy", "wb-1", "hello")
        self.assertEqual(calls, [])


class ColdWakeCommandTests(_TempCase):
    def test_workbuddy_resume_passes_prompt_as_positional_argument(self):
        # 2026-12-31 真机：CLI 读 stdin 首字节只有 500ms 超时，冷启动稍慢就读不到
        # 正文 -> hasPrompt=false、只回放旧历史并 exit 0。正文改走 -- 后的位置参数。
        script = os.path.join(self.root, "workbuddy", "codebuddy-lite-wb.mjs")
        support.write(script, "// runner\n")
        session = os.path.join(self.root, "workbuddy", "projects",
                               "p", "wb-1.jsonl")
        support.write(session, '{"id": "old"}\n')
        calls = []

        def runner(cmd, **kwargs):
            calls.append({"cmd": list(cmd), "kwargs": kwargs})
            with open(session, "a", encoding="utf-8") as fh:
                fh.write('{"id": "new", "type": "message", "role": "user"}\n')
            return mock.Mock(
                returncode=0, stderr=b"",
                stdout=b'{"type": "result", "subtype": "success"}')

        self.patch(self.harnesses, "_find_workbuddy_runner", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness("workbuddy", "wb-1",
                                                  "hello", resume=True)
        self.assertEqual(v["status"], "sent")
        self.assertEqual(v["channel"], "workbuddy-resume")
        cmd = calls[0]["cmd"]
        self.assertEqual(cmd[:3], ["node", script, "-p"])
        self.assertEqual(cmd[cmd.index("--resume") + 1], "wb-1")
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "json")
        self.assertEqual(cmd[-2:], ["--", "hello"])
        self.assertNotIn("input", calls[0]["kwargs"])

    def test_workbuddy_exit_zero_without_session_growth_is_failed(self):
        # 2026-12-31 真机复现：stdin 读取超时 -> hasPrompt=false -> CLI 把旧会话
        # 历史当 JSON 数组打印出来并 exit 0；会话 .jsonl 没增长就绝不能报 sent
        script = os.path.join(self.root, "workbuddy", "codebuddy-lite-wb.mjs")
        support.write(script, "// runner\n")
        session = os.path.join(self.root, "workbuddy", "projects",
                               "p", "wb-1.jsonl")
        history = '[{"id": "01a1e25c-old", "type": "message", "role": "user"}]\n'
        support.write(session, history)
        calls, runner = self.fake_run(returncode=0, stdout=history.encode("utf-8"))
        self.patch(self.harnesses, "_find_workbuddy_runner", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness("workbuddy", "wb-1",
                                                  "你好", resume=True)
        self.assertEqual(v["status"], "failed")
        detail = v["detail"]
        self.assertEqual(detail["reason"],
                         "workbuddy_resume_no_session_growth")
        self.assertEqual(detail["exitCode"], 0)
        self.assertIn("01a1e25c-old", detail["evidence"])
        self.assertNotIn("visibleInDesktop", detail)

    def test_workbuddy_new_session_file_counts_as_delivery(self):
        script = os.path.join(self.root, "workbuddy", "codebuddy-lite-wb.mjs")
        support.write(script, "// runner\n")
        session = os.path.join(self.root, "workbuddy", "projects",
                               "p", "wb-1.jsonl")

        def runner(cmd, **kwargs):
            support.write(session, '{"id": "new", "role": "user"}\n')
            return mock.Mock(
                returncode=0, stderr=b"",
                stdout=b'{"type": "result", "subtype": "success"}')

        self.patch(self.harnesses, "_find_workbuddy_runner", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness("workbuddy", "wb-1",
                                                  "hello", resume=True)
        self.assertEqual(v["status"], "sent")

    def test_workbuddy_nonzero_exit_is_failed(self):
        script = os.path.join(self.root, "workbuddy", "codebuddy-lite-wb.mjs")
        support.write(script, "// runner\n")
        calls, runner = self.fake_run(returncode=3, stderr=b"boom")
        self.patch(self.harnesses, "_find_workbuddy_runner", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness("workbuddy", "wb-1",
                                                  "hello", resume=True)
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["exitCode"], 3)

    def test_workbuddy_timeout_is_unknown(self):
        script = os.path.join(self.root, "workbuddy", "codebuddy-lite-wb.mjs")
        support.write(script, "// runner\n")
        self.patch(self.harnesses, "_find_workbuddy_runner", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")

        def _boom(cmd, **kwargs):
            raise self.harnesses.subprocess.TimeoutExpired(cmd, 1)

        with mock.patch.object(self.harnesses.subprocess, "run", _boom):
            v = self.harnesses.send_extra_harness("workbuddy", "wb-1",
                                                  "hello", resume=True)
        self.assertEqual(v["status"], "unknown")

    def test_missing_runner_is_reported_without_guessing(self):
        self.patch(self.harnesses, "_find_workbuddy_runner", lambda: None)
        v = self.harnesses.send_extra_harness("workbuddy", "wb-1", "hello",
                                              resume=True)
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "workbuddy_cli_unavailable")

    def test_dsh_resume_uses_headless_profile_and_stdin(self):
        calls, runner = self.fake_run(stdout=b"{}")
        self.patch(self.harnesses, "_find_dsh_launcher",
                   lambda: "C:/apps/dsh.cmd")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness("dsh", UUID_A, "hello",
                                                  resume=True)
        self.assertEqual(v["status"], "sent")
        self.assertEqual(v["channel"], "dsh-headless")
        line = " ".join(calls[0]["cmd"]).replace('"', "")
        self.assertIn("dsh.cmd", line)
        self.assertEqual(calls[0]["cmd"][-6:],
                         ["--profile", "headless", "--session-id",
                          "session-%s" % UUID_A, "--json", "-"])
        self.assertEqual(calls[0]["kwargs"]["input"], b"hello")

    def test_zcode_resume_forces_guarded_mode(self):
        script = os.path.join(self.root, "zcode", "bin", "zcode.cjs")
        support.write(script, "// zcode\n")
        calls, runner = self.fake_run(stdout=b"{}")
        self.patch(self.harnesses, "_find_zcode_cli", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness("zcode", "sess_1", "hello",
                                                  resume=True)
        self.assertEqual(v["status"], "sent")
        cmd = calls[0]["cmd"]
        self.assertEqual(cmd[cmd.index("--mode") + 1], "guarded")
        self.assertNotIn("yolo", cmd)

    def test_zcode_bypass_sandbox_is_the_only_way_to_yolo(self):
        script = os.path.join(self.root, "zcode", "bin", "zcode.cjs")
        support.write(script, "// zcode\n")
        calls, runner = self.fake_run(stdout=b"{}")
        self.patch(self.harnesses, "_find_zcode_cli", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            self.harnesses.send_extra_harness("zcode", "sess_1", "hello",
                                              resume=True,
                                              bypass_sandbox=True)
        cmd = calls[0]["cmd"]
        self.assertEqual(cmd[cmd.index("--mode") + 1], "yolo")

    def test_zcode_resume_passes_the_session_cwd(self):
        script = os.path.join(self.root, "zcode", "bin", "zcode.cjs")
        support.write(script, "// zcode\n")
        _db(os.path.join(self.root, "zcode", "cli", "db", "db.sqlite"), [
            "CREATE TABLE session (id TEXT, directory TEXT, path TEXT, "
            "title TEXT, task_type TEXT, time_created INTEGER, "
            "time_updated INTEGER, time_archived INTEGER, time_deleted INTEGER, "
            "last_outcome TEXT, permission TEXT)",
            "INSERT INTO session VALUES ('sess_1','C:/z','C:/z','z',"
            "'interactive',1000,2000,NULL,NULL,NULL,NULL)",
        ])
        calls, runner = self.fake_run(stdout=b"{}")
        self.patch(self.harnesses, "_find_zcode_cli", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            self.harnesses.send_extra_harness("zcode", "sess_1", "hello",
                                              resume=True)
        cmd = calls[0]["cmd"]
        self.assertEqual(cmd[cmd.index("--cwd") + 1], "C:/z")

    def test_opencode_resume_never_enables_auto_mode(self):
        self.patch(self.harnesses, "_opencode_sessions", lambda: [{"id": "ses_1"}])
        calls, runner = self.fake_run(stdout=b"{}")
        self.patch(self.harnesses, "_opencode_cli", lambda: "opencode-cli")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness("opencode", "ses_1",
                                                  "hello", resume=True)
        self.assertEqual(v["status"], "sent")
        cmd = calls[0]["cmd"]
        self.assertEqual(cmd, ["opencode-cli", "run", "--session", "ses_1",
                               "--format", "json"])
        self.assertNotIn("--auto", cmd)
        self.assertEqual(calls[0]["kwargs"]["input"], b"hello")


class ColdWakeRealityTests(_TempCase):
    """Real CLI probes (2026-12-24) turned into regression tests.

    - exit 0 with an error on stderr is NOT sent (WorkBuddy printed
      ``No conversation found`` / ``Authentication required`` and exited 0)
    - failed verdicts keep stdout evidence (OpenCode puts its model error
      JSON on stdout)
    - ZCode takes the prompt as ``--prompt <text>`` (``-p`` is ambiguous)
      and needs the provider config env vars when launched outside its
      bundled layout
    - WorkBuddy needs the session cwd plus ``CODEBUDDY_CONFIG_DIR``
    - DSH desktop sessions under an agent preset get a room hint
    """

    def test_cli_exit_zero_with_stderr_error_is_failed(self):
        calls, runner = self.fake_run(
            returncode=0, stdout=b'{"ok": true}',
            stderr=b"No conversation found with session ID: wb-1")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses._run_cli(["node", "runner.mjs"], "hello", 10,
                                        "workbuddy-resume")
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"],
                         "workbuddy_resume_cli_reported_error")
        self.assertEqual(v["detail"]["exitCode"], 0)
        self.assertIn("No conversation found", v["detail"]["stderr"])
        self.assertIn('"ok": true', v["detail"]["stdout"])

    def test_auth_required_on_stderr_gets_sign_in_hint(self):
        calls, runner = self.fake_run(
            returncode=0, stdout=b"",
            stderr=b"Authentication required. Please use /login command to "
                   b"sign in to your account")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses._run_cli(["node", "runner.mjs"], "hello", 10,
                                        "workbuddy-resume")
        self.assertEqual(v["status"], "failed")
        self.assertIn("/login", v["detail"]["hint"])

    def test_cli_failed_keeps_stdout_evidence(self):
        calls, runner = self.fake_run(
            returncode=1,
            stdout=b'{"type":"error","error":{"message":"Model unavailable"}}',
            stderr=b"")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses._run_cli(["opencode-cli", "run"], "hello", 10,
                                        "opencode-run")
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "opencode_run_cli_failed")
        self.assertIn("Model unavailable", v["detail"]["stdout"])

    def test_zcode_resume_passes_prompt_as_argument(self):
        script = os.path.join(self.root, "zcode", "bin", "zcode.cjs")
        support.write(script, "// zcode\n")
        calls, runner = self.fake_run(stdout=b'{"response": "HCB_PING_OK"}')
        self.patch(self.harnesses, "_find_zcode_cli", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness("zcode", "sess_1",
                                                  "Reply with ONLY: HCB_PING_OK",
                                                  resume=True)
        self.assertEqual(v["status"], "sent")
        cmd = calls[0]["cmd"]
        self.assertNotIn("-p", cmd)
        self.assertEqual(cmd[cmd.index("--prompt") + 1],
                         "Reply with ONLY: HCB_PING_OK")
        self.assertEqual(cmd[cmd.index("--resume") + 1], "sess_1")
        self.assertNotIn("input", calls[0]["kwargs"])

    def test_zcode_resume_sets_provider_env(self):
        script = os.path.join(self.root, "zcode", "bin", "zcode.cjs")
        support.write(script, "// zcode\n")
        builtin = os.path.join(self.root, "zcode", "v2", "runtime", "provider",
                               "windows-x86_64", "4.2.1", "endpoint-x",
                               "zcode-builtin.json")
        personal = os.path.join(self.root, "zcode", "v2",
                                "provider_config.json")
        support.write(builtin, "{}\n")
        support.write(personal, "{}\n")
        calls, runner = self.fake_run(stdout=b"{}")
        self.patch(self.harnesses, "_find_zcode_cli", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            self.harnesses.send_extra_harness("zcode", "sess_1", "hello",
                                              resume=True)
        env = calls[0]["kwargs"]["env"]
        self.assertEqual(env["ZCODE_BUILTIN_PROVIDER_CONFIG_FILE"], builtin)
        self.assertEqual(env["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"], personal)

    def test_zcode_without_provider_config_leaves_env_unset(self):
        script = os.path.join(self.root, "zcode", "bin", "zcode.cjs")
        support.write(script, "// zcode\n")
        calls, runner = self.fake_run(stdout=b"{}")
        self.patch(self.harnesses, "_find_zcode_cli", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            self.harnesses.send_extra_harness("zcode", "sess_1", "hello",
                                              resume=True)
        env = calls[0]["kwargs"]["env"]
        self.assertNotIn("ZCODE_BUILTIN_PROVIDER_CONFIG_FILE", env)
        self.assertNotIn("ZCODE_PERSONAL_PROVIDER_CONFIG_FILE", env)

    def test_workbuddy_resume_uses_session_cwd_and_config_dir(self):
        empty = os.path.join(self.root, "wb-empty")
        data = os.path.join(self.root, "wb-data")
        os.makedirs(empty, exist_ok=True)
        session = os.path.join(data, "projects", "p", "wb-1.jsonl")
        support.write(session, "{}\n")
        self.patch(self.harnesses, "WORKBUDDY_DIRS", (empty, data))
        self.patch(self.harnesses, "find_session",
                   lambda platform, sid: {"cwd": "C:/w"})
        script = os.path.join(self.root, "workbuddy", "codebuddy-lite-wb.mjs")
        support.write(script, "// runner\n")
        calls = []

        def runner(cmd, **kwargs):
            calls.append({"cmd": list(cmd), "kwargs": kwargs})
            with open(session, "a", encoding="utf-8") as fh:
                fh.write('{"id": "new"}\n')
            return mock.Mock(returncode=0, stderr=b"", stdout=b'{"ok": true}')

        self.patch(self.harnesses, "_find_workbuddy_runner", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness("workbuddy", "wb-1",
                                                  "hello", resume=True)
        self.assertEqual(v["status"], "sent")
        self.assertEqual(calls[0]["kwargs"]["cwd"], "C:/w")
        self.assertEqual(calls[0]["kwargs"]["env"]["CODEBUDDY_CONFIG_DIR"],
                         data)

    def test_dsh_agent_preset_error_gets_room_hint(self):
        calls, runner = self.fake_run(
            returncode=1,
            stderr=b'dsh: session "session-x" runs under agent preset '
                   b'"standard", which the one-shot runner does not compose')
        self.patch(self.harnesses, "_find_dsh_launcher",
                   lambda: "C:/apps/dsh.cmd")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness("dsh", UUID_A, "hello",
                                                  resume=True)
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "dsh_headless_cli_failed")
        self.assertIn("hcb room", v["detail"]["hint"])


    def test_cold_resume_success_receipts_mark_not_visible_in_desktop(self):
        expected_note = ("该会话经后台冷唤醒写入，桌面端不会自动热刷新，"
                         "请重新点开该会话查看")
        channels = {
            channel: platform
            for platform, channel in self.harnesses._CHANNEL.items()
            if platform not in ("stepcode", "pi", "minimax")}
        self.assertEqual(len(channels), 4)
        for channel, platform in channels.items():
            calls, runner = self.fake_run(returncode=0,
                                          stdout=b'{"ok": true}')
            with mock.patch.object(self.harnesses.subprocess, "run", runner):
                v = self.harnesses._run_cli(["node", "runner.mjs"], "hello",
                                            10, channel)
            self.assertEqual(v["status"], "sent", channel)
            detail = v["detail"]
            self.assertIs(detail["visibleInDesktop"], False, channel)
            self.assertEqual(detail["reason"],
                             "%s_cold_resume_reopen_to_view" % platform)
            self.assertEqual(detail["note"], expected_note, channel)
            self.assertEqual(v["channel"], channel)

    def test_cold_resume_failure_and_timeout_do_not_claim_desktop_visibility(self):
        channels = [
            channel for platform, channel in self.harnesses._CHANNEL.items()
            if platform not in ("stepcode", "pi", "minimax")]
        for channel in channels:
            calls, runner = self.fake_run(returncode=1, stderr=b"boom")
            with mock.patch.object(self.harnesses.subprocess, "run", runner):
                v = self.harnesses._run_cli(["node", "runner.mjs"], "hello",
                                            10, channel)
            self.assertEqual(v["status"], "failed", channel)
            self.assertNotIn("visibleInDesktop", v["detail"], channel)

        def timeout_run(cmd, **kwargs):
            raise self.harnesses.subprocess.TimeoutExpired(cmd, 10)

        with mock.patch.object(self.harnesses.subprocess, "run", timeout_run):
            v = self.harnesses._run_cli(["node", "runner.mjs"], "hello", 10,
                                        channels[0])
        self.assertEqual(v["status"], "unknown")
        self.assertNotIn("visibleInDesktop", v["detail"])

class StepCodeHttpTests(_TempCase):
    def _server(self, status=202):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _StepCodeHandler)
        server.seen = []
        server.reply_status = status
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_missing_cookie_is_refused_with_a_room_hint(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HCB_STEPCODE_COOKIE", None)
            v = self.harnesses.send_extra_harness("stepcode", "sc-1", "hello")
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "stepcode_auth_required")
        self.assertIn("hcb room send", v["detail"]["hint"])

    def test_cookie_and_accepted_message_is_sent(self):
        server = self._server(202)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        with mock.patch.dict(os.environ, {
                "HCB_STEPCODE_COOKIE": "sid=secret",
                "HCB_STEPCODE_URL": base}, clear=False):
            v = self.harnesses.send_extra_harness("stepcode", "sc-1",
                                                  "hello")
        self.assertEqual(v["status"], "sent")
        self.assertEqual(v["channel"], "stepcode-http")
        self.assertEqual(len(server.seen), 1)
        self.assertEqual(server.seen[0]["path"],
                         "/api/v1/sessions/sc-1/messages")
        self.assertEqual(server.seen[0]["cookie"], "sid=secret")
        self.assertEqual(json.loads(server.seen[0]["body"])["text"], "hello")

    def test_rejected_cookie_is_failed_not_retried(self):
        server = self._server(401)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        with mock.patch.dict(os.environ, {
                "HCB_STEPCODE_COOKIE": "sid=secret",
                "HCB_STEPCODE_URL": base}, clear=False):
            v = self.harnesses.send_extra_harness("stepcode", "sc-1",
                                                  "hello")
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "stepcode_auth_rejected")

    def test_cookie_is_never_echoed_in_the_verdict(self):
        server = self._server(401)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        with mock.patch.dict(os.environ, {
                "HCB_STEPCODE_COOKIE": "cookie-secret-value",
                "HCB_STEPCODE_URL": base}, clear=False):
            v = self.harnesses.send_extra_harness("stepcode", "sc-1",
                                                  "hello")
        self.assertNotIn("cookie-secret-value", json.dumps(v))


class PullOnlyTests(_TempCase):
    def test_pi_is_pull_only(self):
        v = self.harnesses.send_extra_harness("pi", "pi-1", "hello")
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "pi_pull_only")
        self.assertIn("hcb room send", v["detail"]["hint"])

    def test_pi_stays_pull_only_with_resume(self):
        v = self.harnesses.send_extra_harness("pi", "pi-1", "hello",
                                              resume=True)
        self.assertEqual(v["detail"]["reason"], "pi_pull_only")

    def test_minimax_is_pull_only(self):
        v = self.harnesses.send_extra_harness("minimax", "mvs_1", "hello")
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "minimax_pull_only")
        self.assertIn("hcb room send", v["detail"]["hint"])


class RegistryDiscoveryTests(_TempCase):
    """安装目录来自 Windows 卸载注册表，而不是 which / glob 猜测。"""

    def _registry(self, entries):
        self.patch(self.harnesses, "_uninstall_entries", lambda: entries)

    def test_workbuddy_runner_comes_from_the_uninstall_registry(self):
        base = os.path.join(self.root, "WorkBuddy")
        script = os.path.join(base, "versions", "5.13.2", "resources",
                              "app.asar.unpacked", "cli", "dist",
                              "codebuddy-lite-wb.mjs")
        support.write(script, "// runner\n")
        self._registry([("WorkBuddy 5.13.2", base)])
        self.assertEqual(self.harnesses._find_workbuddy_runner(), script)

    def test_zcode_cli_comes_from_the_uninstall_registry(self):
        base = os.path.join(self.root, "ZCode")
        cli = os.path.join(base, "resources", "glm", "zcode.cjs")
        support.write(cli, "// zcode\n")
        self._registry([("ZCode 4.2.1", base)])
        self.assertEqual(self.harnesses._find_zcode_cli(), cli)

    def test_dsh_launcher_comes_from_the_uninstall_registry(self):
        base = os.path.join(self.root, "Deepseek Harness")
        launcher = os.path.join(base, "resources", "runtime", "cli", "bin",
                                "dsh.cmd")
        support.write(launcher, "@echo off\n")
        self._registry([("DeepSeek Harness 0.9.64", base)])
        self.assertEqual(self.harnesses._find_dsh_launcher(), launcher)

    def test_opencode_cli_comes_from_the_uninstall_registry(self):
        base = os.path.join(self.root, "ai.opencode.desktop")
        exe = os.path.join(base, "opencode-cli.exe")
        support.write(exe, "binary")
        self._registry([("OpenCode", base)])
        self.patch(self.harnesses, "_opencode_cli", self.real_opencode_cli)
        self.assertEqual(self.harnesses._opencode_cli(), exe)

    def test_node_comes_from_the_uninstall_registry(self):
        base = os.path.join(self.root, "nodejs")
        exe = os.path.join(base, "node.exe")
        support.write(exe, "binary")
        self._registry([("Node.js", base)])
        self.assertEqual(self.harnesses._node_exe(), exe)

    def test_install_dirs_match_the_display_name_prefix(self):
        base = os.path.join(self.root, "ZCode")
        os.makedirs(base)
        other = os.path.join(self.root, "Other")
        os.makedirs(other)
        self._registry([("ZCode 4.2.1", base), ("Other Tool", other)])
        self.assertEqual(self.harnesses._install_dirs(("ZCode",)), [base])

    def test_display_icon_path_yields_the_install_dir(self):
        posix_os = mock.Mock(path=posixpath)
        with mock.patch.object(self.harnesses, "os", posix_os):
            self.assertEqual(
                self.harnesses._dir_from_executable(
                    r"C:\Apps\WorkBuddy\versions\5.13.2\WorkBuddy-app.exe,0"),
                r"C:\Apps\WorkBuddy\versions\5.13.2")
            self.assertEqual(
                self.harnesses._dir_from_executable(
                    r'"C:\Apps\ZCode\unins000.exe" --uninstall'),
                r"C:\Apps\ZCode")

    def test_unknown_tool_yields_no_cli(self):
        self._registry([])
        self.assertIsNone(self.harnesses._find_zcode_cli())
        self.assertIsNone(self.harnesses._find_dsh_launcher())
        self.assertIsNone(self.harnesses._find_workbuddy_runner())
        self.assertIsNone(self.harnesses._opencode_cli())

    def test_dsh_resume_runs_the_registry_launcher(self):
        base = os.path.join(self.root, "Deepseek Harness")
        launcher = os.path.join(base, "resources", "runtime", "cli", "bin",
                                "dsh.cmd")
        support.write(launcher, "@echo off\n")
        calls, runner = self.fake_run(stdout=b"{}")
        self._registry([("DeepSeek Harness", base)])
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness("dsh", UUID_A, "hello",
                                                  resume=True)
        self.assertEqual(v["status"], "sent")
        cmd = calls[0]["cmd"]
        self.assertIn("dsh.cmd", " ".join(cmd))
        self.assertEqual(cmd[-6:],
                         ["--profile", "headless", "--session-id",
                          "session-%s" % UUID_A, "--json", "-"])
        self.assertEqual(calls[0]["kwargs"]["input"], b"hello")

    def test_dsh_without_registry_entry_is_unavailable(self):
        self._registry([])
        v = self.harnesses.send_extra_harness("dsh", UUID_A, "hello",
                                              resume=True)
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "dsh_cli_unavailable")


class StepCodeProtocolTests(_TempCase):
    """StepCode 的请求体字段与动态端口。"""

    def _server(self, status=202):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _StepCodeHandler)
        server.seen = []
        server.reply_status = status
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_message_body_uses_the_text_field(self):
        server = self._server(202)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        with mock.patch.dict(os.environ, {"HCB_STEPCODE_COOKIE": "sid=x",
                                          "HCB_STEPCODE_URL": base},
                             clear=False):
            self.harnesses.send_extra_harness("stepcode", "sc-1", "hello")
        self.assertEqual(json.loads(server.seen[0]["body"]), {"text": "hello"})

    def test_port_is_discovered_from_the_running_process(self):
        server = self._server(202)
        port = server.server_address[1]
        self.patch(self.harnesses, "_stepcode_pids", lambda: [4242])
        self.patch(self.harnesses, "_listening_ports", lambda pids: [port])
        env = support.clean_env(HCB_STEPCODE_COOKIE="sid=x")
        env.pop("HCB_STEPCODE_URL", None)
        env.pop("STEPCODE_WEB_PORT", None)
        with mock.patch.dict(os.environ, env, clear=True):
            v = self.harnesses.send_extra_harness("stepcode", "sc-1",
                                                  "hello")
        self.assertEqual(v["status"], "sent")
        self.assertEqual(len(server.seen), 1)

    def test_explicit_url_wins_over_discovery(self):
        server = self._server(202)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        self.patch(self.harnesses, "_stepcode_pids", lambda: [4242])
        self.patch(self.harnesses, "_listening_ports", lambda pids: [9999])
        with mock.patch.dict(os.environ, {"HCB_STEPCODE_COOKIE": "sid=x",
                                          "HCB_STEPCODE_URL": base},
                             clear=False):
            v = self.harnesses.send_extra_harness("stepcode", "sc-1",
                                                  "hello")
        self.assertEqual(v["status"], "sent")
        self.assertEqual(len(server.seen), 1)


class CliFlagTests(_TempCase):
    def parser(self):
        return self.hcb.build_parser()

    def _capture(self, args):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = self.hcb.do_send(args)
        return code, buf.getvalue()

    def test_platform_flags_parse(self):
        parser = self.parser()
        for flag, dest in (("--workbuddy", "workbuddy"),
                           ("--dsh", "dsh"),
                           ("--zcode", "zcode"),
                           ("--opencode", "opencode"),
                           ("--stepcode", "stepcode"),
                           ("--pi", "pi"),
                           ("--minimax", "minimax")):
            args = parser.parse_args(["send", flag, "sid-1"])
            self.assertEqual(getattr(args, dest), "sid-1")

    def test_aliases_parse(self):
        parser = self.parser()
        self.assertEqual(parser.parse_args(
            ["send", "--pi-desktop", "sid-1"]).pi, "sid-1")
        self.assertEqual(parser.parse_args(
            ["send", "--minmax", "sid-1"]).minimax, "sid-1")
        self.assertEqual(parser.parse_args(
            ["send", "--minmaxcode", "sid-1"]).minimax, "sid-1")

    def test_platform_flag_combines_with_resume(self):
        # `hcb send --<platform> <id> --resume "..."` 是文档化的冷唤醒写法，
        # 不能被 argparse 的互斥组挡住
        parser = self.parser()
        for flag, dest in (("--workbuddy", "workbuddy"),
                           ("--dsh", "dsh"), ("--zcode", "zcode"),
                           ("--opencode", "opencode")):
            args = parser.parse_args(["send", flag, "sid-1", "--resume",
                                      "hello"])
            self.assertEqual(getattr(args, dest), "sid-1")
            self.assertTrue(args.resume)
            self.assertEqual(args.message, "hello")
            self.assertIsNone(args.target)

    def test_platform_flag_and_resume_reach_the_cold_wake(self):
        parser = self.hcb.build_parser()
        args = parser.parse_args(["send", "--opencode", "ses_1", "--resume",
                                  "hello"])
        seen = {}

        def fake_send(platform, sid, body, resume=False,
                      bypass_sandbox=False):
            seen.update(platform=platform, sid=sid, body=body, resume=resume)
            return {"status": "sent", "channel": "opencode-run",
                    "detail": {"delivery": "cli-resume"}}

        with mock.patch.object(self.harnesses, "send_extra_harness",
                               side_effect=fake_send):
            code, out = self._capture(args)
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["status"], "sent")
        self.assertEqual(seen["platform"], "opencode")
        self.assertEqual(seen["sid"], "ses_1")
        self.assertTrue(seen["resume"])

    def test_platform_flags_are_mutually_exclusive(self):
        parser = self.parser()
        with self.assertRaises(SystemExit):
            parser.parse_args(["send", "--pi", "a", "--minimax", "b"])

    def test_explicit_flag_makes_a_single_positional_the_message(self):
        parser = self.parser()
        args = parser.parse_args(["send", "--zcode", "sid-1", "hello"])
        self.assertEqual(args.zcode, "sid-1")
        self.assertIsNone(args.target)
        self.assertEqual(args.message, "hello")

    def test_two_positionals_keep_target_and_message(self):
        parser = self.parser()
        args = parser.parse_args(["send", "other", "hi", "--zcode", "sid-1"])
        self.assertEqual(args.target, "other")
        self.assertEqual(args.message, "hi")
        self.assertEqual(args.zcode, "sid-1")


class HcbSendRoutingTests(_TempCase):
    def setUp(self):
        super().setUp()
        self.patch(self.hcb, "_claude_matches", lambda tid: [])

    def _workbuddy_store(self, sid="wb-1"):
        _db(os.path.join(self.root, "workbuddy", "workbuddy.db"), [
            "CREATE TABLE sessions (id TEXT, cwd TEXT, title TEXT, "
            "custom_title TEXT, status TEXT, created_at INTEGER, "
            "updated_at INTEGER, last_activity_at INTEGER, deleted_at INTEGER, "
            "mode TEXT, model TEXT)",
            "INSERT INTO sessions VALUES ('%s','C:/w','t',NULL,'active',"
            "1,2,3,NULL,'local','m')" % sid,
        ])

    def _capture(self, args):
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = self.hcb.do_send(args)
        return code, buf.getvalue()

    def test_plain_send_to_a_workbuddy_id_asks_for_resume(self):
        self._workbuddy_store()
        parser = self.hcb.build_parser()
        args = parser.parse_args(["send", "wb-1", "hello"])
        code, out = self._capture(args)
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["detail"]["reason"],
                         "workbuddy_requires_resume")
        self.assertEqual(payload["detail"]["platform"], "workbuddy")

    def test_plain_send_to_a_pi_id_is_pull_only(self):
        _db(os.path.join(self.root, "pi-desktop", "pi.sqlite"), [
            "CREATE TABLE sessions (id TEXT, title TEXT, project_id INTEGER, "
            "mode TEXT, permission_mode TEXT, source TEXT, deleted_at INTEGER, "
            "created_at INTEGER, updated_at INTEGER, last_seq INTEGER)",
            "INSERT INTO sessions VALUES ('pi-1','t',NULL,'agent','inherit',"
            "'desktop',NULL,1,2,3)",
        ])
        parser = self.hcb.build_parser()
        args = parser.parse_args(["send", "pi-1", "hello"])
        code, out = self._capture(args)
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["detail"]["reason"], "pi_pull_only")

    def test_explicit_flag_routes_to_the_named_platform(self):
        self._workbuddy_store()
        parser = self.hcb.build_parser()
        args = parser.parse_args(["send", "--workbuddy", "wb-1", "hello"])
        code, out = self._capture(args)
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["detail"]["reason"],
                         "workbuddy_requires_resume")

    def test_stepcode_without_cookie_fails_auth(self):
        parser = self.hcb.build_parser()
        args = parser.parse_args(["send", "--stepcode", "sc-1", "hello"])
        with mock.patch.dict(os.environ, {"HCB_STEPCODE_COOKIE": ""},
                             clear=False):
            code, out = self._capture(args)
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["detail"]["reason"], "stepcode_auth_required")

    def test_conflicting_target_and_flag_is_still_refused(self):
        parser = self.hcb.build_parser()
        args = parser.parse_args(["send", "other-id", "hello", "--workbuddy",
                                  "wb-1"])
        code, out = self._capture(args)
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertIn("conflict", payload["detail"].lower())

    def test_resume_flag_reaches_the_cold_wake_path(self):
        self._workbuddy_store()
        script = os.path.join(self.root, "workbuddy", "codebuddy-lite-wb.mjs")
        support.write(script, "// runner\n")
        session = os.path.join(self.root, "workbuddy", "projects",
                               "p", "wb-1.jsonl")
        calls = []

        def runner(cmd, **kwargs):
            calls.append({"cmd": list(cmd), "kwargs": kwargs})
            support.write(session, '{"id": "new"}\n')
            return mock.Mock(returncode=0, stderr=b"", stdout=b"{}")

        self.patch(self.harnesses, "_find_workbuddy_runner", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        parser = self.hcb.build_parser()
        args = parser.parse_args(["send", "wb-1", "hello", "--resume"])
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            code, out = self._capture(args)
        payload = json.loads(out)
        self.assertEqual(code, 0)
        self.assertEqual(payload["status"], "sent")
        self.assertEqual(payload["channel"], "workbuddy-resume")
        self.assertTrue(calls)


class WorkBuddyRunnerAuthTests(_TempCase):
    """Runner/auth selection regressions. Credential files are only stat'ed,
    never opened, so sentinel contents must never leak into verdicts."""

    def _runner(self, base, rel_parts, product_id):
        script = os.path.join(base, *rel_parts)
        support.write(script, "// runner\n")
        if product_id:
            root = os.path.dirname(os.path.dirname(script))
            support.write(os.path.join(root, "product.json"),
                          json.dumps({"authentication": {"id": product_id}}))
        return script

    def _auth(self, product_id, mtime):
        path = os.path.join(self.harnesses.CODEBUDDY_AUTH_DIR,
                            product_id + ".info")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("sentinel-not-a-real-token\n")
        os.utime(path, (mtime, mtime))
        return path

    def _wb_script(self, product_id="workbuddy-desktop"):
        base = os.path.join(self.root, "WorkBuddy")
        script = self._runner(
            base, ("versions", "5.13.2", "resources",
                   "app.asar.unpacked", "cli", "dist",
                   "codebuddy-lite-wb.mjs"), product_id)
        self.patch(self.harnesses, "_uninstall_entries",
                   lambda: [("WorkBuddy 5.13.2", base)])
        return script

    def test_runner_selection_prefers_freshest_matching_product_auth(self):
        wb_base = os.path.join(self.root, "WorkBuddy")
        wb_script = self._wb_script()
        ai_base = os.path.join(self.root, "WorkBuddyAI")
        ai_script = self._runner(
            ai_base, ("resources", "app.asar.unpacked", "cli", "dist",
                      "codebuddy-lite-wb.mjs"), "workbuddy-desktop-ai")
        self.patch(self.harnesses, "_uninstall_entries", lambda: [
            ("WorkBuddy 5.13.2", wb_base),
            ("WorkBuddyAI", ai_base)])
        self._auth("workbuddy-desktop", 1000)
        self._auth("workbuddy-desktop-ai", 2000)
        self.assertEqual(self.harnesses._find_workbuddy_runner(), ai_script)
        self._auth("workbuddy-desktop", 3000)
        self.assertEqual(self.harnesses._find_workbuddy_runner(), wb_script)

    def test_runner_selection_prefers_global_codebuddy_when_auth_is_freshest(self):
        wb_script = self._wb_script()
        pkg = os.path.join(self.root, "codebuddy-npm")
        global_script = self._runner(
            pkg, ("dist", "codebuddy-lite-wb.mjs"),
            "Tencent-Cloud.coding-copilot")
        self.patch(self.harnesses, "_global_codebuddy_runner",
                   lambda: global_script)
        self._auth("workbuddy-desktop", 1000)
        self._auth("Tencent-Cloud.coding-copilot", 2000)
        self.assertEqual(self.harnesses._find_workbuddy_runner(),
                         global_script)
        self.assertNotEqual(wb_script, global_script)

    def test_global_codebuddy_runner_resolves_npm_package_layout(self):
        appdata = os.path.join(self.root, "appdata")
        script = os.path.join(
            appdata, "npm", "node_modules", "@tencent-ai", "codebuddy-code",
            "dist", "codebuddy-lite-wb.mjs")
        support.write(script, "// runner\n")
        os.environ["APPDATA"] = appdata
        os.environ["LOCALAPPDATA"] = os.path.join(self.root, "localappdata")
        self.patch(self.harnesses.shutil, "which", lambda name: None)
        self.assertIsNotNone(self.real_global_codebuddy_runner)
        self.assertEqual(self.real_global_codebuddy_runner(), script)

    def test_config_dir_prefers_newest_matching_session_including_dot_codebuddy(self):
        wb1 = os.path.join(self.root, "wb1")
        wb2 = os.path.join(self.root, "wb2")
        cb = os.path.join(self.root, "dotcodebuddy")
        self.patch(self.harnesses, "WORKBUDDY_DIRS", (wb1, wb2))
        self.patch(self.harnesses, "CODEBUDDY_HOME_DIR", cb)
        p1 = os.path.join(wb1, "projects", "p", "wb-1.jsonl")
        p2 = os.path.join(cb, "projects", "p", "wb-1.jsonl")
        support.write(p1, "{}\n")
        support.write(p2, "{}\n")
        os.utime(p1, (1000, 1000))
        os.utime(p2, (2000, 2000))
        self.assertEqual(self.harnesses._workbuddy_config_dir("wb-1"), cb)
        os.remove(p2)
        self.assertEqual(self.harnesses._workbuddy_config_dir("wb-1"), wb1)

    def test_missing_auth_file_fails_before_spawn_with_precise_hint(self):
        script = self._wb_script("workbuddy-desktop")
        config_base = os.path.join(self.root, "workbuddy")
        session = os.path.join(config_base, "projects", "p", "wb-1.jsonl")
        support.write(session, "{}\n")
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        self.patch(self.harnesses, "find_session",
                   lambda platform, sid: {"cwd": "C:/w"})
        calls, runner = self.fake_run()
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness(
                "workbuddy", "wb-1", "hello", resume=True)
        self.assertEqual(v["status"], "failed")
        detail = v["detail"]
        self.assertEqual(detail["reason"], "workbuddy_cli_unauthenticated")
        self.assertEqual(calls, [])
        hint = detail["hint"]
        self.assertIn(script, hint)
        self.assertIn("node", hint)
        self.assertIn(self.harnesses.CODEBUDDY_AUTH_DIR, hint)
        self.assertIn("workbuddy-desktop", hint)
        self.assertIn(config_base, hint)
        self.assertIn("登录", hint)

    def test_auth_required_stderr_returns_precise_hint_and_env(self):
        script = self._wb_script("workbuddy-desktop")
        config_base = os.path.join(self.root, "workbuddy")
        session = os.path.join(config_base, "projects", "p", "wb-1.jsonl")
        support.write(session, "{}\n")
        auth_file = self._auth("workbuddy-desktop", 2000)
        self.patch(self.harnesses, "_find_workbuddy_runner", lambda: script)
        self.patch(self.harnesses, "_node_exe", lambda: "node")
        calls, runner = self.fake_run(
            returncode=0, stderr=b"Authentication required. Please use "
                                 b"/login command to sign in to your account")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness(
                "workbuddy", "wb-1", "hello", resume=True)
        self.assertEqual(v["status"], "failed")
        detail = v["detail"]
        self.assertEqual(detail["reason"],
                         "workbuddy_resume_cli_reported_error")
        hint = detail["hint"]
        self.assertIn(script, hint)
        self.assertIn(auth_file, hint)
        self.assertIn("workbuddy-desktop", hint)
        self.assertIn(config_base, hint)
        self.assertIn("登录", hint)
        self.assertEqual(detail.get("runner"), script)
        env = calls[0]["kwargs"]["env"]
        self.assertEqual(env["CODEBUDDY_CONFIG_DIR"], config_base)
        self.assertEqual(env["WORKBUDDY_CONFIG_DIR"], config_base)
        self.assertNotIn("sentinel-not-a-real-token", json.dumps(v))

    def test_send_uses_freshest_global_runner_and_passes_config_dirs(self):
        self._wb_script("workbuddy-desktop")
        pkg = os.path.join(self.root, "codebuddy-npm")
        global_script = self._runner(
            pkg, ("dist", "codebuddy-lite-wb.mjs"),
            "Tencent-Cloud.coding-copilot")
        self.patch(self.harnesses, "_global_codebuddy_runner",
                   lambda: global_script)
        self._auth("workbuddy-desktop", 1000)
        self._auth("Tencent-Cloud.coding-copilot", 2000)
        config_base = os.path.join(self.root, "workbuddy")
        session = os.path.join(config_base, "projects", "p", "wb-1.jsonl")
        support.write(session, "{}\n")
        calls = []

        def runner(cmd, **kwargs):
            calls.append({"cmd": list(cmd), "kwargs": kwargs})
            with open(session, "a", encoding="utf-8") as fh:
                fh.write('{"id": "new"}\n')
            return mock.Mock(returncode=0, stderr=b"",
                             stdout=b'{"type": "result"}')

        self.patch(self.harnesses, "_node_exe", lambda: "node")
        with mock.patch.object(self.harnesses.subprocess, "run", runner):
            v = self.harnesses.send_extra_harness(
                "workbuddy", "wb-1", "hello", resume=True)
        self.assertEqual(v["status"], "sent")
        self.assertEqual(calls[0]["cmd"][:3],
                         ["node", global_script, "-p"])
        env = calls[0]["kwargs"]["env"]
        self.assertEqual(env["CODEBUDDY_CONFIG_DIR"], config_base)
        self.assertEqual(env["WORKBUDDY_CONFIG_DIR"], config_base)

    def test_missing_runner_hint_names_desktop_and_global_cli(self):
        self.patch(self.harnesses, "_find_workbuddy_runner", lambda: None)
        self.patch(self.harnesses, "_node_exe", lambda: None)
        v = self.harnesses.send_extra_harness(
            "workbuddy", "wb-1", "hello", resume=True)
        self.assertEqual(v["status"], "failed")
        self.assertEqual(v["detail"]["reason"], "workbuddy_cli_unavailable")
        hint = v["detail"]["hint"]
        self.assertIn("WorkBuddy", hint)
        self.assertIn("codebuddy", hint.lower())
        self.assertIn("node", hint.lower())


if __name__ == "__main__":
    unittest.main()
