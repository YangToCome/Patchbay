# -*- coding: utf-8 -*-
"""Read-only member trace extractors and room delivery receipts.

Covers branch ``feature/room-member-traces-and-receipts``:
- all ten platform extractors normalize to user / thinking / tool_call /
  tool_result / assistant steps from tempfile fixtures (no real stores)
- Codex encrypted reasoning is reported honestly instead of dumping ciphertext
- long content is truncated with a head+tail marker; tail reads keep memory flat
- source guard: no forbidden credential/DB literals, no path traversal
- ``room.send_event`` persists fan-out deliveries to ``receipts.jsonl`` and
  ``history_with_receipts`` joins them back by eventId
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import support


def _write_jsonl(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


class _TraceCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        self.traces = support.load("traces")
        self.traces.AGY_ROOT = os.path.join(self.root, "agy")
        self.traces.CLAUDE_ROOT = os.path.join(self.root, "claude")
        self.traces.CODEX_ROOT = os.path.join(self.root, "codex")
        self.traces.WORKBUDDY_ROOTS = (
            os.path.join(self.root, "wb"),
            os.path.join(self.root, "wb-ai"),
        )
        self.traces.ZCODE_DB = os.path.join(self.root, "zcode.sqlite")
        self.traces.DSH_ROOT = os.path.join(self.root, "dsh")
        self.traces.MINIMAX_DB = os.path.join(self.root, "minimax.sqlite")
        self.traces.STEPCODE_ROOT = os.path.join(self.root, "stepcode")
        self.traces.PI_DB = os.path.join(self.root, "pi.sqlite")
        self.traces.OPENCODE_CLI = "opencode-cli"

    def kinds(self, result):
        self.assertTrue(result["ok"], result)
        return [s["kind"] for s in result["steps"]]


class PlatformParserTests(_TraceCase):
    def test_agy_transcript(self):
        sid = "agy-1"
        path = os.path.join(self.traces.AGY_ROOT, sid, ".system_generated",
                            "logs", "transcript.jsonl")
        _write_jsonl(path, [
            {"step_index": 0, "type": "USER_INPUT", "status": "DONE",
             "created_at": "2026-12-29T03:00:00Z", "content": "hi"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE",
             "created_at": "2026-12-29T03:00:01Z", "model": "gemini-x",
             "thinking": "let me look", "tool_calls": [
                 {"name": "run_command",
                  "args": {"CommandLine": "hcb room history demo"}}]},
            {"step_index": 2, "type": "GENERIC", "status": "DONE",
             "created_at": "2026-12-29T03:00:02Z", "content": "exit 0 ok"},
            {"step_index": 3, "type": "PLANNER_RESPONSE", "status": "DONE",
             "created_at": "2026-12-29T03:00:03Z", "model": "gemini-x",
             "content": "done"},
            {"step_index": 4, "type": "SYSTEM_MESSAGE",
             "created_at": "2026-12-29T03:00:04Z", "content": "heartbeat"},
            {"step_index": 5, "type": "ERROR_MESSAGE",
             "created_at": "2026-12-29T03:00:05Z", "error": "boom"},
        ])
        res = self.traces.read_member_trace("agy", sid)
        self.assertEqual(self.kinds(res),
                         ["user", "thinking", "tool_call", "tool_result",
                          "assistant", "error"])
        self.assertIn("hcb room history", res["steps"][2]["title"])
        self.assertEqual(res["steps"][2]["meta"]["model"], "gemini-x")

    def test_claude_transcript_blocks(self):
        sid = "claude-1"
        path = os.path.join(self.traces.CLAUDE_ROOT, "proj", sid + ".jsonl")
        _write_jsonl(path, [
            {"type": "user", "timestamp": "2026-12-29T03:00:00Z",
             "message": {"role": "user", "content": "hello"}},
            {"type": "assistant", "timestamp": "2026-12-29T03:00:01Z",
             "message": {"role": "assistant", "model": "claude-x",
                         "content": [
                             {"type": "thinking", "thinking": "plan it"},
                             {"type": "tool_use", "id": "tu_1",
                              "name": "Bash",
                              "input": {"command": "hcb list"}},
                             {"type": "text", "text": "running"},
                         ]}},
            {"type": "user", "timestamp": "2026-12-29T03:00:02Z",
             "message": {"role": "user", "content": [
                 {"type": "tool_result", "tool_use_id": "tu_1",
                  "content": "ok output", "is_error": False}]}},
        ])
        res = self.traces.read_member_trace("claude", sid)
        self.assertEqual(self.kinds(res),
                         ["user", "thinking", "tool_call", "assistant",
                          "tool_result"])
        self.assertIn("Bash: hcb list", res["steps"][2]["title"])
        self.assertEqual(res["steps"][4]["meta"]["tool_use_id"], "tu_1")

    def test_codex_encrypted_reasoning_is_honest(self):
        sid = "codex-1"
        path = os.path.join(self.traces.CODEX_ROOT, "2026", "12",
                            "rollout-2026-12-29-%s.jsonl" % sid)
        _write_jsonl(path, [
            {"timestamp": "2026-12-29T03:00:00Z", "type": "response_item",
             "payload": {"type": "message", "role": "developer",
                         "content": [{"type": "input_text", "text": "sys"}]}},
            {"timestamp": "2026-12-29T03:00:01Z", "type": "response_item",
             "payload": {"type": "message", "role": "user",
                         "content": [{"type": "input_text",
                                      "text": "ping"}]}},
            {"timestamp": "2026-12-29T03:00:02Z", "type": "response_item",
             "payload": {"type": "reasoning", "summary": [],
                         "encrypted_content": "gAAAA-secret-blob"}},
            {"timestamp": "2026-12-29T03:00:03Z", "type": "response_item",
             "payload": {"type": "custom_tool_call", "name": "exec",
                         "call_id": "c1",
                         "input": "const r = await tools.exec_command({cmd:\"hcb room history x\"})"}},
            {"timestamp": "2026-12-29T03:00:04Z", "type": "response_item",
             "payload": {"type": "custom_tool_call_output", "call_id": "c1",
                         "output": [{"type": "input_text",
                                     "text": "Script completed\nOK"}]}},
            {"timestamp": "2026-12-29T03:00:05Z", "type": "response_item",
             "payload": {"type": "message", "role": "assistant",
                         "content": [{"type": "output_text",
                                      "text": "收到"}]}},
        ])
        res = self.traces.read_member_trace("codex", sid)
        self.assertEqual(self.kinds(res),
                         ["user", "thinking", "tool_call", "tool_result",
                          "assistant"])
        self.assertEqual(res["steps"][1]["content"],
                         "[Codex 原生加密推理步骤 (encrypted reasoning)]")
        self.assertNotIn("gAAAA", json.dumps(res, ensure_ascii=False))
        self.assertIn("hcb room history x", res["steps"][2]["title"])

    def test_workbuddy_jsonl(self):
        sid = "wb-1"
        path = os.path.join(self.traces.WORKBUDDY_ROOTS[0], "p",
                            sid + ".jsonl")
        _write_jsonl(path, [
            {"type": "message", "role": "user", "timestamp": 1798500000000,
             "content": [{"type": "input_text", "text": "hello"}]},
            {"type": "reasoning", "timestamp": 1798500001000,
             "content": [{"type": "reasoning_text", "text": "think"}],
             "rawContent": [{"type": "reasoning_text", "text": "think"}]},
            {"type": "function_call", "timestamp": 1798500002000,
             "name": "Skill", "arguments": "{\"skill\":\"hcb\"}",
             "callId": "call_1"},
            {"type": "function_call_result", "timestamp": 1798500003000,
             "name": "Skill", "callId": "call_1", "status": "completed",
             "output": {"type": "text", "text": "loaded"}},
            {"type": "message", "role": "assistant", "timestamp": 1798500004000,
             "content": [{"type": "output_text", "text": "done"}]},
        ])
        res = self.traces.read_member_trace("workbuddy", sid)
        self.assertEqual(self.kinds(res),
                         ["user", "thinking", "tool_call", "tool_result",
                          "assistant"])
        self.assertIn("Skill: hcb", res["steps"][2]["title"])

    def test_zcode_sqlite_ro(self):
        sid = "sess_1"
        con = sqlite3.connect(self.traces.ZCODE_DB)
        con.execute("CREATE TABLE message (id TEXT, session_id TEXT, "
                    "data TEXT, sequence INTEGER)")
        con.execute("CREATE TABLE part (id TEXT, message_id TEXT, "
                    "session_id TEXT, time_created INTEGER, data TEXT, "
                    "sequence INTEGER)")
        con.execute("INSERT INTO message VALUES ('m1', ?, ?, 1)",
                    (sid, json.dumps({"role": "user"})))
        con.execute("INSERT INTO message VALUES ('m2', ?, ?, 2)",
                    (sid, json.dumps({"role": "assistant"})))
        parts = [
            ("p0", "m1", 1000, {"type": "text", "text": "hi"}),
            ("p1", "m2", 2000, {"type": "reasoning", "text": "thinking"}),
            ("p2", "m2", 3000, {
                "type": "tool", "callID": "c1", "tool": "Bash",
                "state": {"status": "completed",
                          "input": {"command": "git status"},
                          "output": "clean"}}),
            ("p3", "m2", 4000, {"type": "text", "text": "all good"}),
        ]
        for pid, mid, ts, data in parts:
            con.execute("INSERT INTO part VALUES (?,?,?,?,?,0)",
                        (pid, mid, sid, ts, json.dumps(data)))
        con.commit()
        con.close()
        res = self.traces.read_member_trace("zcode", sid)
        self.assertEqual(self.kinds(res),
                         ["user", "thinking", "tool_call", "tool_result",
                          "assistant"])
        self.assertIn("Bash: git status", res["steps"][2]["title"])

    def test_dsh_jsonl(self):
        sid = "dsh-1"
        path = os.path.join(self.traces.DSH_ROOT, "proj", sid,
                            "session.v4.jsonl")
        _write_jsonl(path, [
            {"type": "user/message", "time": 1798500000000,
             "data": {"content": [{"type": "text", "text": "check"}]}},
            {"type": "assistant/message", "time": 1798500001000,
             "data": {"message": {"role": "assistant", "content": [
                 {"type": "text", "text": "running"},
                 {"type": "tool-call", "id": "call_1", "name": "pwsh",
                  "arguments": "{\"command\":\"ls\"}"}]}}},
            {"type": "tool/result", "time": 1798500002000,
             "data": {"message": {"toolCallId": "call_1",
                                  "isError": False,
                                  "content": [{"type": "text",
                                               "text": "files"}]}}},
            {"type": "turn/end", "time": 1798500003000,
             "data": {"reason": {"kind": "completed"}}},
        ])
        res = self.traces.read_member_trace("dsh", sid)
        self.assertEqual(self.kinds(res),
                         ["user", "assistant", "tool_call", "tool_result"])
        self.assertIn("pwsh: ls", res["steps"][2]["title"])

    def test_minimax_sqlite(self):
        sid = "mvs_1"
        con = sqlite3.connect(self.traces.MINIMAX_DB)
        con.execute("CREATE TABLE local_runtime_message_rows "
                    "(id INTEGER PRIMARY KEY, session_id TEXT, data_json TEXT)")
        rows = [
            {"role": "user", "msg_content": "go", "timestamp": 1000},
            {"role": "assistant", "msg_content": "working",
             "thinking_content": "deep thought", "timestamp": 2000,
             "tool_calls": [{
                 "tool_name": "bash", "tool_call_id": "tc1",
                 "tool_call_status": 2,
                 "tool_call_args": "{\"command\":\"pwd\"}",
                 "tool_call_result_data":
                     "{\"content\":[{\"type\":\"text\",\"text\":\"/tmp\"}],"
                     "\"details\":{\"execution\":{\"status\":\"succeeded\"}}}"}]},
        ]
        for idx, row in enumerate(rows, 1):
            con.execute("INSERT INTO local_runtime_message_rows VALUES (?,?,?)",
                        (idx, sid, json.dumps(row)))
        con.commit()
        con.close()
        res = self.traces.read_member_trace("minimax", sid)
        self.assertEqual(self.kinds(res),
                         ["user", "thinking", "assistant", "tool_call",
                          "tool_result"])

    def test_opencode_cli_export_is_mocked(self):
        payload = {"messages": [
            {"type": "user", "timestamp": "2026-12-29T03:00:00Z",
             "text": "hello"},
            {"type": "assistant", "timestamp": "2026-12-29T03:00:01Z",
             "parts": [
                 {"type": "thinking", "text": "hmm"},
                 {"type": "tool", "tool": "bash", "callID": "c1",
                  "state": {"status": "completed",
                            "input": {"command": "echo hi"},
                            "output": "hi"}},
                 {"type": "text", "text": "done"}]}]}
        proc = mock.Mock(returncode=0,
                         stdout=json.dumps(payload).encode("utf-8"),
                         stderr=b"")
        self.traces.OPENCODE_CLI = "C:/mock/opencode-cli.exe"
        with mock.patch.object(self.traces.subprocess, "run",
                               return_value=proc) as run:
            res = self.traces.read_member_trace("opencode", "ses_1")
        self.assertEqual(self.kinds(res),
                         ["user", "thinking", "tool_call", "tool_result",
                          "assistant"])
        args, = run.call_args[0]
        self.assertEqual(args[:3], ["C:/mock/opencode-cli.exe",
                                    "session", "export"])
        self.assertEqual(args[3], "ses_1")

    def test_opencode_cli_registry_fallback_when_default(self):
        self.traces.OPENCODE_CLI = "opencode-cli"
        payload = {"messages": [
            {"type": "user", "timestamp": "2026-12-29T03:00:00Z",
             "text": "hello"}]}
        proc = mock.Mock(returncode=0,
                         stdout=json.dumps(payload).encode("utf-8"),
                         stderr=b"")
        fake = "C:\\Program Files\\OpenCode\\opencode-cli.exe"
        with mock.patch.object(self.traces.shutil, "which",
                               return_value=None), \
                mock.patch.object(self.traces, "_opencode_registry_cli",
                                  return_value=fake), \
                mock.patch.object(self.traces.subprocess, "run",
                                  return_value=proc) as run:
            res = self.traces.read_member_trace("opencode", "ses_2")
        self.assertEqual(self.kinds(res), ["user"])
        args, = run.call_args[0]
        self.assertEqual(args[:3], [fake, "session", "export"])
        self.assertEqual(args[3], "ses_2")

    def test_opencode_cli_prefers_which_hit(self):
        self.traces.OPENCODE_CLI = "opencode-cli"
        fake = "C:/found/opencode-cli.exe"
        with mock.patch.object(self.traces.shutil, "which",
                               return_value=fake):
            self.assertEqual(self.traces._find_opencode_cli(), fake)

    def test_opencode_registry_wrapper_uses_native_harnesses(self):
        fake = "C:/registry/opencode-cli.exe"
        mod = mock.Mock()
        mod._opencode_cli.return_value = fake
        with mock.patch.object(self.traces, "_load_native_harnesses",
                               return_value=mod):
            self.assertEqual(self.traces._opencode_registry_cli(), fake)
        mod._opencode_cli.assert_called_once_with()

    def test_stepcode_jsonl(self):
        sid = "sc-1"
        path = os.path.join(self.traces.STEPCODE_ROOT, "enc",
                            "2026_%s.jsonl" % sid)
        _write_jsonl(path, [
            {"type": "session", "id": sid},
            {"type": "message", "timestamp": "2026-12-29T03:00:00Z",
             "message": {"role": "user", "content": [
                 {"type": "text", "text": "hi"}]}},
            {"type": "message", "timestamp": "2026-12-29T03:00:01Z",
             "message": {"role": "assistant", "content": [
                 {"type": "thinking", "thinking": "hmm"},
                 {"type": "toolCall", "id": "t1", "name": "Read",
                  "arguments": {"path": "a.py"}},
                 {"type": "text", "text": "done"}]}},
            {"type": "message", "timestamp": "2026-12-29T03:00:02Z",
             "message": {"role": "tool", "content": [
                 {"type": "toolResult", "tool_use_id": "t1",
                  "content": "file text", "is_error": False}]}},
        ])
        res = self.traces.read_member_trace("stepcode", sid)
        self.assertEqual(self.kinds(res),
                         ["user", "thinking", "tool_call", "assistant",
                          "tool_result"])

    def test_pi_sqlite(self):
        sid = "pi-1"
        con = sqlite3.connect(self.traces.PI_DB)
        con.execute("CREATE TABLE messages (mid INTEGER, session_id TEXT, "
                    "seq INTEGER, role TEXT, tool_name TEXT, "
                    "is_error INTEGER, text TEXT, created_at INTEGER)")
        rows = [
            (1, sid, 0, "user", None, 0, "hi", 1000),
            (2, sid, 1, "assistant", None, 0, "hello", 2000),
            (3, sid, 2, "tool", "Bash", 0, "ok", 3000),
        ]
        con.executemany("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)", rows)
        con.commit()
        con.close()
        res = self.traces.read_member_trace("pi", sid)
        self.assertEqual(self.kinds(res),
                         ["user", "assistant", "tool_result"])
        self.assertEqual(res["steps"][2]["meta"]["tool"], "Bash")


class TraceGuardTests(_TraceCase):
    def test_source_never_mentions_forbidden_sources(self):
        with open(os.path.join(support.REPO_ROOT, "native", "traces.py"),
                  encoding="utf-8") as fh:
            source = fh.read().lower()
        for forbidden in ("opencode.db", "auth.json", "web-auth-secret",
                          ".key", "ticket"):
            self.assertNotIn(forbidden, source)

    def test_invalid_ids_and_unknown_platform_are_refused(self):
        for bad in ("../evil", "a/b", "..", "", "x" * 200):
            res = self.traces.read_member_trace("claude", bad)
            self.assertFalse(res["ok"])
            self.assertEqual(res["steps"], [])
        res = self.traces.read_member_trace("no-such-tool", "abc")
        self.assertFalse(res["ok"])
        self.assertIn("unsupported", res["error"])

    def test_long_content_is_truncated_with_marker(self):
        sid = "claude-big"
        path = os.path.join(self.traces.CLAUDE_ROOT, "p", sid + ".jsonl")
        huge = "A" * 20000 + "Z" * 5000
        _write_jsonl(path, [
            {"type": "user", "timestamp": "2026-12-29T03:00:00Z",
             "message": {"role": "user", "content": huge}},
        ])
        res = self.traces.read_member_trace("claude", sid)
        content = res["steps"][0]["content"]
        self.assertLess(len(content), self.traces.MAX_CONTENT_CHARS + 200)
        self.assertIn("已截断", content)
        self.assertIn("共 25000 字符", content)

    def test_tail_read_returns_last_limit_steps(self):
        sid = "claude-tail"
        path = os.path.join(self.traces.CLAUDE_ROOT, "p", sid + ".jsonl")
        rows = [{"type": "user", "timestamp": "2026-12-29T03:00:00Z",
                 "message": {"role": "user", "content": "msg-%03d" % i}}
                for i in range(200)]
        _write_jsonl(path, rows)
        res = self.traces.read_member_trace("claude", sid, limit=10)
        self.assertTrue(res["truncated"])
        self.assertEqual(res["totalSteps"], 200)
        self.assertEqual(len(res["steps"]), 10)
        self.assertEqual(res["steps"][0]["content"], "msg-190")
        self.assertEqual(res["steps"][-1]["content"], "msg-199")
        self.assertEqual([s["index"] for s in res["steps"]], list(range(1, 11)))


class ReceiptsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"HCB_HOME": self.home},
                                  clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.room = support.load("room")

    def test_send_event_persists_receipts_and_history_merges(self):
        self.room.create_room("demo", members=[
            {"key": "claude:a", "platform": "claude", "id": "a"},
            {"key": "pi:b", "platform": "pi", "id": "b"}])

        def pusher(member, payload):
            return {"delivery": "sent", "channel": "claude-pipe"}

        verdict = self.room.send_event(
            "demo", "hello", sender="claude:a", pusher=pusher)
        self.assertTrue(verdict["ok"])
        receipts_path = os.path.join(self.home, "rooms", "demo",
                                     "receipts.jsonl")
        self.assertTrue(os.path.isfile(receipts_path))
        with open(receipts_path, encoding="utf-8") as fh:
            lines = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["seq"], verdict["seq"])
        self.assertEqual(lines[0]["eventId"], verdict["eventId"])
        self.assertEqual(len(lines[0]["deliveries"]), 1)
        self.assertEqual(lines[0]["deliveries"][0]["member"], "pi:b")
        self.assertEqual(lines[0]["deliveries"][0]["delivery"], "sent")
        # events.jsonl 保持原有兼容结构，不被塞入 receipts
        raw_event = self.room.read_events("demo")[0]
        self.assertNotIn("deliveries", raw_event)
        merged = self.room.history_with_receipts("demo")
        self.assertEqual(merged[0]["deliveries"], lines[0]["deliveries"])
        self.assertEqual(self.room.history_with_receipts("demo", since=1), [])


if __name__ == "__main__":
    unittest.main()
