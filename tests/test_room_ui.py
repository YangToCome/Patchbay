# -*- coding: utf-8 -*-
"""Standalone room UI window server (`hcb room ui` / `view` / `window`).

Covers branch ``feature/room-standalone-ui-window``:
- real ThreadingHTTPServer on 127.0.0.1:0 serving the embedded single-file UI
- embedded UI has no external CDN references and all details are collapsed
- /api/rooms, /api/rooms/<room> (full + ?since incremental, receipts merged,
  member metadata enrichment), member-trace and /api/trace endpoints
- path traversal and non-member trace queries are refused
- Edge/Chrome --app independent window launcher with webbrowser fallback
- CLI aliases ui/view/window parse and --help exits zero
"""
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

import support

ROOT = support.REPO_ROOT


class _UICase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, support.clean_env(), clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.dict(os.environ, {"HCB_HOME": self.home},
                                  clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.room = support.load("room")
        self.hcb = support.load("hcb")
        self.traces = support.load("traces")
        self.ui = support.load("room_ui")
        self.ui.ROOM = self.room
        self.ui.TRACES = self.traces
        self.traces.AGY_ROOT = os.path.join(self.home, "agy")
        self.traces.CLAUDE_ROOT = os.path.join(self.home, "claude")
        self.traces.CODEX_ROOT = os.path.join(self.home, "codex")
        self.traces.ZCODE_DB = os.path.join(self.home, "zcode.sqlite")
        self.traces.DSH_ROOT = os.path.join(self.home, "dsh")
        self.traces.MINIMAX_DB = os.path.join(self.home, "minimax.sqlite")
        self.traces.STEPCODE_ROOT = os.path.join(self.home, "stepcode")
        self.traces.PI_DB = os.path.join(self.home, "pi.sqlite")
        self.agy_sid = "agy-111"
        self.claude_sid = "claude-222"
        self._write_agy_trace()
        self.room.create_room("demo", topic="ui test", members=[
            {"key": "agy:" + self.agy_sid, "platform": "agy",
             "id": self.agy_sid},
            {"key": "claude:" + self.claude_sid, "platform": "claude",
             "id": self.claude_sid},
        ])

        def pusher(member, payload):
            if member["platform"] == "claude":
                return {"delivery": "sent", "channel": "claude-pipe"}
            return {"delivery": "stored_for_pull"}

        first = self.room.send_event("demo", "hello from agy",
                                     sender="agy:" + self.agy_sid,
                                     pusher=pusher)
        self.event1 = first["eventId"]
        self.room.send_event("demo", "reply from claude",
                             sender="claude:" + self.claude_sid,
                             reply_to=first["eventId"], pusher=pusher)
        self.catalog = {
            "agy:" + self.agy_sid: {
                "title": "Antigravity 群聊会话", "cwd": "C:/work/agy",
                "status": "CASCADE_RUN_STATUS_IDLE", "state": "idle"},
            "claude:" + self.claude_sid: {
                "title": "Claude 群聊会话", "cwd": "C:/work/claude",
                "status": "running", "state": "live"},
        }
        self.ui.get_catalog = lambda max_age=30.0: dict(self.catalog)
        self.httpd = self.ui.make_server(host="127.0.0.1", port=0,
                                         room="demo")
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       kwargs={"poll_interval": 0.05},
                                       daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        try:
            self.httpd.shutdown()
        except Exception:
            pass
        try:
            self.httpd.server_close()
        except Exception:
            pass
        self.thread.join(timeout=2)

    def _write_agy_trace(self):
        now = int(time.time() * 1000)
        path = os.path.join(self.traces.AGY_ROOT, self.agy_sid,
                            ".system_generated", "logs", "transcript.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        rows = [
            {"type": "USER_INPUT", "created_at": "2026-12-29T03:00:00Z",
             "content": "say hello"},
            {"type": "PLANNER_RESPONSE", "created_at": "2026-12-29T03:00:01Z",
             "model": "gemini-test", "thinking": "decide to run hcb",
             "tool_calls": [{"name": "run_command",
                             "args": {"CommandLine":
                                      "hcb room send demo hello"}}]},
            {"type": "GENERIC", "created_at": "2026-12-29T03:00:02Z",
             "content": "exit 0"},
            {"type": "PLANNER_RESPONSE", "created_at": "2026-12-29T03:00:03Z",
             "model": "gemini-test", "content": "sent hello"},
        ]
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.trace_now_ms = now

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        conn.close()
        return resp.status, body

    def get_json(self, path):
        status, body = self.get(path)
        return status, json.loads(body)

    def run_ui_probe(self, probe):
        """Evaluate the embedded UI script in Node with a minimal DOM stub."""
        status, html = self.get("/")
        self.assertEqual(status, 200)
        match = re.search(r"<script>\s*(.*?)\s*</script>", html, re.S)
        self.assertIsNotNone(match)
        script = match.group(1)
        marker = 'document.addEventListener("DOMContentLoaded",boot);'
        self.assertIn(marker, script)
        export = (
            "globalThis.__ui={state:state,"
            "prevSameMemberTs:prevSameMemberTs,"
            "msgTimeWindow:msgTimeWindow,"
            "queryIntAttr:queryIntAttr,"
            "buildMsgTraceUrl:buildMsgTraceUrl,"
            "applyNarrowLayout:applyNarrowLayout,"
            "traceEmptyHtml:traceEmptyHtml,"
            "refreshMessageRoles:refreshMessageRoles,"
            "resolveEventRole:resolveEventRole,"
            "roleBadgeHtml:roleBadgeHtml,"
            "eventHtml:eventHtml};"
        )
        script = script.replace(marker, export)
        prelude = r"""
const __classes = new Set();
const __els = {};
globalThis.__classes = __classes;
globalThis.__els = __els;
const __classList = {
  add: function(c){__classes.add(c);},
  remove: function(c){__classes.delete(c);},
  toggle: function(c, force){
    if(force===undefined){ if(__classes.has(c))__classes.delete(c); else __classes.add(c); }
    else if(force)__classes.add(c); else __classes.delete(c);
  },
  contains: function(c){return __classes.has(c);}
};
globalThis.document = {
  addEventListener: function(){},
  getElementById: function(id){
    if(id === "rightPanel") return {classList: __classList};
    return __els[id] || null;
  }
};
globalThis.window = {innerWidth: 1360, addEventListener: function(){}};
globalThis.location = {search: ""};
globalThis.history = {replaceState: function(){}};
if(!globalThis.navigator) globalThis.navigator = {};
"""
        full = prelude + "\n" + script + "\n" + probe + "\n"
        path = os.path.join(self.tmp.name, "probe.js")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(full)
        proc = subprocess.run(["node", path], capture_output=True,
                              text=True, encoding="utf-8", timeout=30)
        self.assertEqual(proc.returncode, 0,
                         proc.stderr + "\n" + proc.stdout)
        self.assertIn("OK", proc.stdout)


class HttpApiTests(_UICase):
    def test_index_html_is_self_contained_and_collapsed(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("Patchbay 群聊监控台", html)
        self.assertIn("执行详情", html)
        self.assertIn("投递回执", html)
        self.assertIn("展开查看完整执行记录", html)
        self.assertIn("<details", html)
        self.assertIsNone(re.search(r"<details[^>]*\bopen\b", html))
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("<script src", html)
        self.assertNotIn("<link ", html)
        self.assertIn("function appendEvent", html)
        self.assertIn("since=", html)
        self.assertIn("insertAdjacentHTML", html)

    def test_embedded_ui_hardening_guards(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        # Time window is capped at 10 minutes and oversize windows focus a turn.
        self.assertIn("600000", html)
        self.assertIn("Math.max", html)
        self.assertIn("[hcb room=", html)
        self.assertIn("10000", html)
        self.assertIn("data-ts", html)
        # Unknown/legacy senders never request member-trace and get a clear note.
        self.assertIn("data-from", html)
        self.assertIn("无关联执行轨迹", html)
        # Existing cards refresh member names and stale cards are removed.
        self.assertIn(".member-name", html)
        self.assertIn("card.remove()", html)
        # The per-message open-member button stays available for valid senders.
        self.assertIn("open-member-btn", html)

    def test_embedded_message_time_window_never_emits_nan(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("Number.isFinite", html)
        self.assertIn("/^-?\\d+$/", html)
        probe = r"""
const ui = globalThis.__ui;
const ts1 = 1798514188000;
const ts2 = ts1 + 50000;
const p1 = ui.prevSameMemberTs("agy:s1", ts1);
if(p1 !== null) throw new Error("first prev must be null, got " + p1);
const w1 = ui.msgTimeWindow(p1, ts1);
const p2 = ui.prevSameMemberTs("agy:s1", ts2);
if(p2 !== ts1) throw new Error("second prev must be ts1, got " + p2);
const w2 = ui.msgTimeWindow(p2, ts2);
for (const pair of [["first", w1], ["second", w2]]) {
  for (const key of ["start", "end"]) {
    const v = pair[1][key];
    if(typeof v !== "number" || !Number.isFinite(v) || !Number.isInteger(v)){
      throw new Error(pair[0] + "." + key + " is not an integer: " + v);
    }
    if(!/^-?\d+$/.test(String(v))){
      throw new Error(pair[0] + "." + key + " is not decimal: " + v);
    }
  }
}
if(w1.start !== ts1 - 300000 || w1.end !== ts1 + 5000){
  throw new Error("first window wrong: " + JSON.stringify(w1));
}
if(w2.start !== Math.max(ts1, ts2 - 600000) || w2.end !== ts2 + 5000){
  throw new Error("second window wrong: " + JSON.stringify(w2));
}
const w3 = ui.msgTimeWindow(undefined, ts1);
if(w3.start !== ts1 - 300000 || w3.end !== ts1 + 5000){
  throw new Error("undefined prev leaked: " + JSON.stringify(w3));
}
if(ui.queryIntAttr("NaN") !== null) throw new Error("NaN accepted");
if(ui.queryIntAttr("undefined") !== null) throw new Error("undefined accepted");
if(ui.queryIntAttr("") !== null) throw new Error("empty accepted");
if(ui.queryIntAttr("-12") !== "-12") throw new Error("negative int rejected");
const badUrl = ui.buildMsgTraceUrl("agy:s1", "NaN", "undefined", 300, true);
if(/since_ts|until_ts/.test(badUrl)) throw new Error("bad url: " + badUrl);
const recentUrl = ui.buildMsgTraceUrl("agy:s1", String(ts1), String(ts2), 30, false);
if(/since_ts|until_ts/.test(recentUrl)) throw new Error("recent url: " + recentUrl);
if(recentUrl.indexOf("limit=30") < 0) throw new Error("limit missing: " + recentUrl);
const empty = ui.traceEmptyHtml("agy:s1");
if(empty.indexOf("加载该成员最近 30 步执行记录") < 0 ||
   empty.indexOf("load-recent-btn") < 0){
  throw new Error("empty trace fallback missing: " + empty);
}
ui.state.members = [];
ui.state.eventsRef = [];
ui.state.lastTsByMember = {};
const h1 = ui.eventHtml({seq: 1, from: "claude:s1", tsMs: ts1,
                         body: "one", deliveries: []});
if(h1.indexOf('data-start="' + (ts1 - 300000) + '"') < 0 ||
   h1.indexOf('data-end="' + (ts1 + 5000) + '"') < 0 ||
   h1.indexOf("NaN") >= 0){
  throw new Error("first eventHtml wrong: " + h1);
}
const h2 = ui.eventHtml({seq: 2, from: "claude:s1", tsMs: ts2,
                         body: "two", deliveries: []});
if(h2.indexOf('data-start="' + Math.max(ts1, ts2 - 600000) + '"') < 0 ||
   h2.indexOf('data-end="' + (ts2 + 5000) + '"') < 0 ||
   h2.indexOf("NaN") >= 0){
  throw new Error("second eventHtml wrong: " + h2);
}
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_narrow_window_collapses_right_drawer_by_default(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("✕ 收起", html)
        self.assertIn('id="closeRight"', html)
        self.assertIn("@media (max-width: 1080px)", html)
        probe = r"""
const ui = globalThis.__ui;
globalThis.window.innerWidth = 862;
ui.applyNarrowLayout(true);
if(!globalThis.__classes.has("collapsed")){
  throw new Error("narrow boot did not collapse right panel");
}
globalThis.window.innerWidth = 1360;
ui.applyNarrowLayout(false);
if(globalThis.__classes.has("collapsed")){
  throw new Error("wide resize kept right panel collapsed");
}
globalThis.window.innerWidth = 862;
ui.applyNarrowLayout(false);
if(!globalThis.__classes.has("collapsed")){
  throw new Error("narrow resize did not collapse drawer");
}
console.log("OK");
"""
        self.run_ui_probe(probe)
        boot = re.search(r"async function boot\(\)\{(.*?)\n\}", html, re.S)
        self.assertIsNotNone(boot)
        self.assertIn("applyNarrowLayout(true)", boot.group(1))
        self.assertIn("bindEvents()", boot.group(1))
        self.assertIn('addEventListener("resize"', html)

    def test_rooms_list_and_full_room_detail(self):
        status, payload = self.get_json("/api/rooms")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["rooms"][0]["room"], "demo")
        self.assertEqual(payload["rooms"][0]["topic"], "ui test")

        self.room.write_cursor("demo", "agy:" + self.agy_sid, 1)
        status, data = self.get_json("/api/rooms/demo")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["room"], "demo")
        self.assertEqual(data["meta"]["topic"], "ui test")
        self.assertEqual(data["lastSeq"], 2)
        self.assertEqual(len(data["events"]), 2)
        self.assertEqual([e["seq"] for e in data["events"]], [1, 2])
        first = data["events"][0]
        self.assertEqual(first["body"], "hello from agy")
        self.assertEqual(first["deliveries"][0]["member"],
                         "claude:" + self.claude_sid)
        self.assertEqual(first["deliveries"][0]["delivery"], "sent")
        self.assertEqual(first["deliveries"][0]["channel"], "claude-pipe")
        self.assertEqual(data["events"][1]["replyTo"], self.event1)
        self.assertEqual(data["cursors"]["agy:" + self.agy_sid], 1)
        members = {m["key"]: m for m in data["members"]}
        self.assertEqual(members["agy:" + self.agy_sid]["title"],
                         "Antigravity 群聊会话")
        self.assertEqual(members["claude:" + self.claude_sid]["state"],
                         "live")
        self.assertEqual(members["claude:" + self.claude_sid]["cwd"],
                         "C:/work/claude")

    def test_room_detail_since_is_incremental(self):
        status, data = self.get_json("/api/rooms/demo?since=1")
        self.assertEqual(status, 200)
        self.assertEqual([e["seq"] for e in data["events"]], [2])
        status, data = self.get_json("/api/rooms/demo?since=2")
        self.assertEqual(status, 200)
        self.assertEqual(data["events"], [])
        self.assertEqual(data["lastSeq"], 2)

    def test_member_trace_endpoint_returns_structured_steps(self):
        member = "agy:" + self.agy_sid
        status, data = self.get_json(
            "/api/rooms/demo/member-trace?member=" + member + "&limit=50")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        kinds = [s["kind"] for s in data["steps"]]
        self.assertEqual(kinds, ["user", "thinking", "tool_call",
                                 "tool_result", "assistant"])
        self.assertIn("hcb room send demo hello", data["steps"][2]["title"])
        self.assertEqual(data["room"], "demo")
        self.assertEqual(data["member"], member)

    def test_member_trace_time_window_and_no_global_trace_route(self):
        member = "agy:" + self.agy_sid
        status, data = self.get_json(
            "/api/rooms/demo/member-trace?member=" + member)
        self.assertEqual(status, 200)
        self.assertEqual(len(data["steps"]), 5)
        status, data = self.get_json(
            "/api/rooms/demo/member-trace?member=" + member +
            "&since_ts=0&until_ts=1")
        self.assertEqual(status, 200)
        self.assertEqual(data["steps"], [])
        status, payload = self.get_json(
            "/api/trace?platform=agy&id=" + self.agy_sid)
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"], "not_found")

    def test_unknown_sender_and_invalid_member_trace(self):
        self.room.send_event("demo", "legacy unauthenticated message")
        status, data = self.get_json("/api/rooms/demo")
        self.assertEqual(status, 200)
        self.assertEqual(data["events"][-1]["from"], "unknown")
        status, payload = self.get_json(
            "/api/rooms/demo/member-trace?member=unknown")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "invalid_member")

    def test_unloaded_claude_member_metadata_is_read_only(self):
        root = os.path.join(self.traces.CLAUDE_ROOT, "coldproj")
        os.makedirs(root, exist_ok=True)
        sid = "claude-cold-1"
        with open(os.path.join(root, sid + ".jsonl"), "w",
                  encoding="utf-8", newline="\n") as fh:
            for row in (
                {"type": "user", "sessionId": sid,
                 "cwd": "C:/cold/project", "message": {"content": "hi"}},
                {"type": "custom-title", "sessionId": sid,
                 "customTitle": "群聊测试"},
                {"type": "agent-name", "sessionId": sid,
                 "agentName": "备用名"},
            ):
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        sid2 = "claude-cold-2"
        with open(os.path.join(root, sid2 + ".jsonl"), "w",
                  encoding="utf-8", newline="\n") as fh:
            for row in (
                {"type": "user", "sessionId": sid2,
                 "cwd": "C:/cold/two"},
                {"type": "agent-name", "sessionId": sid2,
                 "agentName": "仅代理名"},
            ):
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.room.create_room("coldroom", topic="cold", members=[
            {"key": "claude:" + sid, "platform": "claude", "id": sid},
            {"key": "claude:" + sid2, "platform": "claude", "id": sid2},
            {"key": "claude:claude-missing", "platform": "claude",
             "id": "claude-missing"},
        ])
        status, data = self.get_json("/api/rooms/coldroom")
        self.assertEqual(status, 200)
        members = {m["key"]: m for m in data["members"]}
        first = members["claude:" + sid]
        self.assertEqual(first["state"], "unloaded")
        self.assertEqual(first["title"], "群聊测试")
        self.assertEqual(first["cwd"], "C:/cold/project")
        second = members["claude:" + sid2]
        self.assertEqual(second["state"], "unloaded")
        self.assertEqual(second["title"], "仅代理名")
        self.assertEqual(second["cwd"], "C:/cold/two")
        missing = members["claude:claude-missing"]
        self.assertEqual(missing["state"], "idle")
        self.assertEqual(missing["title"], "")

    def test_path_traversal_and_non_member_queries_are_refused(self):
        status, _ = self.get("/api/rooms/../evil")
        self.assertIn(status, (400, 403, 404))
        status, _ = self.get("/api/rooms/%2e%2e%2fevil")
        self.assertIn(status, (400, 403, 404))
        status, payload = self.get_json("/api/rooms/missing")
        self.assertEqual(status, 404)
        status, payload = self.get_json(
            "/api/rooms/demo/member-trace?member=claude:not-in-room")
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"], "member_not_in_room")
        status, _ = self.get("/api/trace?platform=claude&id=../secret")
        self.assertEqual(status, 404)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/rooms/demo")
        resp = conn.getresponse()
        resp.read()
        conn.close()
        self.assertEqual(resp.status, 405)


class RoleIdentityTests(_UICase):
    def post_json(self, path, payload, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs = {"Content-Type": "application/json"}
        hdrs.update(headers or {})
        conn.request("POST", path, body=body, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        conn.close()
        try:
            data = json.loads(raw)
        except Exception:
            data = raw
        return resp.status, data

    def test_api_exposes_roles_and_full_platform_labels(self):
        self.room.create_room("rolelab", topic="roles", members=[
            {"key": "agy:agy-1", "platform": "agy", "id": "agy-1",
             "role": "主控"},
            {"key": "claude:claude-2", "platform": "claude", "id": "claude-2",
             "role": "审查员"},
            {"key": "codex:codex-3", "platform": "codex", "id": "codex-3"},
        ])
        self.room.send_event("rolelab", "kickoff", sender="agy:agy-1",
                             no_push=True)
        self.room.send_event("rolelab", "review", sender="claude:claude-2",
                             no_push=True)
        status, data = self.get_json("/api/rooms/rolelab")
        self.assertEqual(status, 200)
        members = {m["key"]: m for m in data["members"]}
        self.assertEqual(members["agy:agy-1"]["role"], "主控")
        self.assertEqual(members["agy:agy-1"]["displayRole"], "主控")
        self.assertEqual(members["agy:agy-1"]["platformLabel"],
                         "Antigravity")
        self.assertEqual(members["claude:claude-2"]["displayRole"], "审查员")
        self.assertEqual(members["claude:claude-2"]["platformLabel"],
                         "Claude Code")
        self.assertEqual(members["codex:codex-3"]["platformLabel"], "Codex")
        first, second = data["events"]
        self.assertEqual(first["role"], "主控")
        self.assertEqual(first["displayRole"], "主控")
        self.assertEqual(first["platformLabel"], "Antigravity")
        self.assertEqual(second["displayRole"], "审查员")
        self.assertEqual(second["platformLabel"], "Claude Code")

    def test_topology_default_roles_and_platform_full_names(self):
        spec = [
            ("agy", "a1", "Antigravity"),
            ("claude", "c1", "Claude Code"),
            ("codex", "x1", "Codex"),
            ("workbuddy", "w1", "WorkBuddy"),
            ("zcode", "z1", "ZCode"),
            ("dsh", "d1", "DeepSeek Harness (DSH)"),
            ("minimax", "m1", "MiniMax"),
            ("opencode", "o1", "OpenCode"),
            ("stepcode", "s1", "StepCode"),
            ("pi", "p1", "PI-Desktop"),
        ]
        members = [{"key": "%s:%s" % (p, sid), "platform": p, "id": sid}
                   for p, sid, _ in spec]
        members[-1]["push"] = False
        self.room.create_room("labels", topic="labels", members=members)
        self.room.send_event("labels", "first broadcast",
                             sender="workbuddy:w1", no_push=True)
        self.room.send_event("labels", "second", sender="agy:a1",
                             no_push=True)
        status, data = self.get_json("/api/rooms/labels")
        self.assertEqual(status, 200)
        by_key = {m["key"]: m for m in data["members"]}
        for platform, sid, label in spec:
            self.assertEqual(by_key["%s:%s" % (platform, sid)]
                             ["platformLabel"], label)
        self.assertEqual(by_key["workbuddy:w1"]["displayRole"],
                         "发起人 / 主控")
        self.assertEqual(by_key["agy:a1"]["displayRole"], "协作成员")
        self.assertEqual(by_key["pi:p1"]["displayRole"], "拉取成员")
        first, second = data["events"]
        self.assertEqual(first["displayRole"], "发起人 / 主控")
        self.assertEqual(first["platformLabel"], "WorkBuddy")
        self.assertEqual(second["displayRole"], "协作成员")

    def test_builtin_role_protocol_labels_are_inferred(self):
        self.room.create_room("proto", topic="proto", members=[
            {"key": "claude:c1", "platform": "claude", "id": "c1"},
            {"key": "codex:x1", "platform": "codex", "id": "x1"},
        ])
        self.room.send_event("proto", "《需求契约》：要一个小功能",
                             sender="claude:c1", no_push=True)
        self.room.send_event("proto", "[EVIDENCE] 已核对工程约束",
                             sender="codex:x1", no_push=True)
        status, data = self.get_json("/api/rooms/proto")
        self.assertEqual(status, 200)
        self.assertEqual(data["events"][0]["displayRole"], "宦官（需求侧）")
        self.assertEqual(data["events"][1]["displayRole"], "首相（工程侧）")

    def test_post_member_role_updates_meta_and_refreshes_events(self):
        self.room.create_room("roleedit", topic="edit", members=[
            {"key": "claude:cid", "platform": "claude", "id": "cid"},
        ])
        self.room.send_event("roleedit", "hello", sender="claude:cid",
                             no_push=True)
        status, data = self.get_json("/api/rooms/roleedit")
        self.assertEqual(status, 200)
        self.assertNotEqual(data["events"][0]["displayRole"], "首相")
        origin = "http://127.0.0.1:%d" % self.port
        status, data = self.post_json(
            "/api/rooms/roleedit/member-role",
            {"member": "claude:cid", "role": "首相"},
            {"Origin": origin})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["action"], "room")
        self.assertEqual(data["status"], "updated")
        self.assertEqual(data["role"], "首相")
        meta = self.room.read_meta("roleedit")
        self.assertEqual(meta["members"][0]["role"], "首相")
        status, data = self.get_json("/api/rooms/roleedit")
        self.assertEqual(status, 200)
        self.assertEqual(data["members"][0]["displayRole"], "首相")
        self.assertEqual(data["events"][0]["displayRole"], "首相")

    def test_post_member_role_rejects_bad_requests(self):
        self.room.create_room("rolebad", topic="bad", members=[
            {"key": "claude:cid", "platform": "claude", "id": "cid"},
        ])
        origin = "http://127.0.0.1:%d" % self.port
        status, _ = self.post_json(
            "/api/rooms/rolebad/member-role",
            {"member": "claude:cid", "role": "主控"},
            {"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        status, _ = self.post_json(
            "/api/rooms/rolebad/member-role",
            {"member": "claude:cid", "role": ""},
            {"Origin": origin})
        self.assertEqual(status, 400)
        status, _ = self.post_json(
            "/api/rooms/rolebad/member-role",
            {"member": "claude:cid", "role": "超" * 41},
            {"Origin": origin})
        self.assertEqual(status, 400)
        status, _ = self.post_json(
            "/api/rooms/rolebad/member-role",
            {"member": "claude:nope", "role": "主控"},
            {"Origin": origin})
        self.assertIn(status, (403, 404))
        status, _ = self.post_json(
            "/api/rooms/..%2fevil/member-role",
            {"member": "claude:cid", "role": "主控"},
            {"Origin": origin})
        self.assertIn(status, (400, 403, 404))
        status, _ = self.post_json(
            "/api/rooms/rolebad", {"member": "claude:cid", "role": "主控"},
            {"Origin": origin})
        self.assertEqual(status, 405)

    def test_ui_renders_role_badge_full_names_and_live_refresh(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in ("role-badge", "Antigravity", "Claude Code", "Codex",
                      "WorkBuddy", "DeepSeek Harness (DSH)", "设角色",
                      "member-role", "主控", "宦官", "首相",
                      "用户/入站指令", "内部思考", "调用工具", "工具返回",
                      "角色输出"):
            self.assertIn(token, html)
        probe = r"""
const ui = globalThis.__ui;
ui.state.members = [{key:"claude:s1",platform:"claude",id:"s1",
  title:"群聊测试",role:"member",displayRole:"主题角色",
  platformLabel:"Claude Code",push:true,state:"idle",ack:0}];
ui.state.eventsRef = [];
const ts = 1798514188000;
const h = ui.eventHtml({seq:1,from:"claude:s1",tsMs:ts,body:"hello",
  displayRole:"主控",platformLabel:"Claude Code",deliveries:[]});
if(h.indexOf("role-badge") < 0) throw new Error("missing role badge: " + h);
if(h.indexOf("主控") < 0) throw new Error("missing role text: " + h);
if(h.indexOf("Claude Code") < 0) throw new Error("missing full platform");
if(/<details[^>]*\bopen\b/.test(h)) throw new Error("details must stay closed");
const badges = [];
globalThis.__els["timeline"] = {
  querySelectorAll: function(sel){ return badges; }
};
const b1 = {textContent:"", className:""};
const b2 = {textContent:"", className:""};
badges.push(b1, b2);
ui.refreshMessageRoles([{key:"claude:s1",role:"首相",displayRole:"首相",
  platformLabel:"Claude Code",push:true}]);
if(b1.textContent.indexOf("首相") < 0 || b2.textContent.indexOf("首相") < 0){
  throw new Error("role badge did not refresh: " + b1.textContent);
}
console.log("OK");
"""
        self.run_ui_probe(probe)
        body = re.search(r"function refreshMessageRoles\(members\)\{(.*?)\n\}",
                         html, re.S)
        self.assertIsNotNone(body)
        self.assertNotIn("innerHTML", body.group(1))
        self.assertNotRegex(body.group(1), r"\.open\s*=")


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.ui = support.load("room_ui")
        self.url = "http://127.0.0.1:4567/?room=demo"

    def test_prefers_edge_or_chrome_app_window(self):
        fake_exe = os.path.join("C:", "fake", "msedge.exe")
        popen = mock.Mock()
        with mock.patch.object(self.ui, "_find_app_browser",
                               return_value=fake_exe), \
                mock.patch.object(self.ui.subprocess, "Popen", popen):
            res = self.ui._launch_app_window(self.url)
        self.assertEqual(res["opened"], "app")
        self.assertEqual(res["browser"], fake_exe)
        args = popen.call_args[0][0]
        self.assertEqual(args[0], fake_exe)
        self.assertIn("--app=" + self.url, args)
        self.assertIn("--new-window", args)
        self.assertIn("--window-size=1360,860", args)

    def test_falls_back_to_webbrowser_when_no_browser(self):
        opened = mock.Mock(return_value=True)
        with mock.patch.object(self.ui, "_find_app_browser",
                               return_value=None), \
                mock.patch.object(self.ui.webbrowser, "open", opened):
            res = self.ui._launch_app_window(self.url)
        self.assertEqual(res["opened"], "webbrowser")
        opened.assert_called_once_with(self.url, new=1)

    def test_find_browser_respects_env_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = os.path.join(tmp, "browser.exe")
            with open(fake, "w") as fh:
                fh.write("")
            with mock.patch.dict(os.environ, {"HCB_UI_BROWSER": fake}):
                self.assertEqual(self.ui._find_app_browser(), fake)


class CliTests(unittest.TestCase):
    def test_parser_accepts_ui_and_aliases(self):
        hcb = support.load("hcb")
        for verb in ("ui", "view", "window"):
            args = hcb.build_parser().parse_args(
                ["room", verb, "demo", "--no-open", "--port", "0"])
            self.assertEqual(args.room_cmd, verb)
            self.assertEqual(args.room, "demo")
            self.assertTrue(args.no_open)
            self.assertEqual(args.port, 0)
            self.assertEqual(args.host, "127.0.0.1")

    def test_help_exits_zero_for_ui_and_aliases(self):
        for verb in ("ui", "view", "window"):
            proc = subprocess.run(
                [sys.executable, "hcb.py", "room", verb, "--help"],
                cwd=ROOT, capture_output=True)
            self.assertEqual(proc.returncode, 0,
                             proc.stderr.decode("utf-8", errors="replace"))

    def test_no_open_once_prints_serving_json(self):
        with tempfile.TemporaryDirectory() as home:
            support_room = support.load("room")
            with mock.patch.dict(os.environ, {"HCB_HOME": home}, clear=False):
                support_room.create_room("demo", members=[])
            env = dict(os.environ)
            env["HCB_HOME"] = home
            proc = subprocess.Popen(
                [sys.executable, "hcb.py", "room", "ui", "demo",
                 "--no-open", "--once", "--port", "0"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE)
            try:
                line = proc.stdout.readline().decode("utf-8").strip()
                payload = json.loads(line)
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["action"], "room")
                self.assertEqual(payload["status"], "serving")
                self.assertEqual(payload["room"], "demo")
                self.assertTrue(payload["url"].startswith(
                    "http://127.0.0.1:"))
                with urllib.request.urlopen(payload["url"], timeout=5) as r:
                    self.assertEqual(r.status, 200)
                proc.wait(timeout=10)
                self.assertEqual(proc.returncode, 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.stdout.close()
                proc.stderr.close()

    def test_source_never_mentions_forbidden_sources(self):
        with open(os.path.join(ROOT, "native", "room_ui.py"),
                  encoding="utf-8") as fh:
            source = fh.read().lower()
        for forbidden in ("opencode.db", "auth.json", "web-auth-secret",
                          ".key", "ticket"):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
