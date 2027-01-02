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
import base64
import http.client
import json
import os
import re
import sqlite3
import struct
import subprocess
import zlib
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

    def wait_for(self, predicate, timeout=3.0):
        """轮询等待后台扇出完成（异步回执写盘）。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.02)
        return predicate()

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

    def get_bytes(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", path)
        resp = conn.getresponse()
        status = resp.status
        content_type = resp.getheader("Content-Type")
        body = resp.read()
        conn.close()
        return status, content_type, body

    def get_json(self, path):
        status, body = self.get(path)
        return status, json.loads(body)

    def _origin(self):
        return "http://127.0.0.1:%d" % self.port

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
            "renderRoleFilters:renderRoleFilters,"
            "applyRoleFilter:applyRoleFilter,"
            "resolveMemberRole:resolveMemberRole,"
            "resolveEventRole:resolveEventRole,"
            "roleBadgeHtml:roleBadgeHtml,"
            "memberCardHtml:memberCardHtml,"
            "eventHtml:eventHtml,"
            "fmtTime:fmtTime,"
            "buildMarkdown:buildMarkdown,"
            "sendComposerMessage:sendComposerMessage,"
            "memberPermissions:memberPermissions,"
            "permBadgeHtml:permBadgeHtml,"
            "modelLabel:modelLabel,"
            "catalogItemHtml:catalogItemHtml,"
            "renderComposerTargets:renderComposerTargets,"
            "composerTargetChipHtml:composerTargetChipHtml,"
            "composerSelectedKeys:composerSelectedKeys,"
            "composerTargetsSummary:composerTargetsSummary,"
            "receiptHint:receiptHint,"
            "applyReceiptUpdates:applyReceiptUpdates,"
            "pollTick:pollTick,"
            "updateComposerWakeState:updateComposerWakeState};"
            # 新增钩子按条件导出：缺失时既有探针仍能运行，新增用例显式失败（TDD RED）
            "if(typeof cleanCwd==='function')globalThis.__ui.cleanCwd=cleanCwd;"
            "if(typeof avatarUrl==='function')globalThis.__ui.avatarUrl=avatarUrl;"
            "if(typeof avatarHtml==='function')globalThis.__ui.avatarHtml=avatarHtml;"
            "if(typeof platformIconUrl==='function')globalThis.__ui.platformIconUrl=platformIconUrl;"
            "if(typeof uploadMemberAvatar==='function')globalThis.__ui.uploadMemberAvatar=uploadMemberAvatar;"
            "if(typeof resetMemberAvatar==='function')globalThis.__ui.resetMemberAvatar=resetMemberAvatar;"
            "if(typeof postMemberAvatar==='function')globalThis.__ui.postMemberAvatar=postMemberAvatar;"
            "if(typeof setAvatarImage==='function')globalThis.__ui.setAvatarImage=setAvatarImage;"
            "if(typeof validateAvatarFile==='function')globalThis.__ui.validateAvatarFile=validateAvatarFile;"
            "if(typeof setCatalogPlatform==='function')globalThis.__ui.setCatalogPlatform=setCatalogPlatform;"
            "if(typeof refreshCatalogView==='function')globalThis.__ui.refreshCatalogView=refreshCatalogView;"
            "if(typeof renderPlatFilters==='function')globalThis.__ui.renderPlatFilters=renderPlatFilters;"
            "if(typeof renderMarkdown==='function')globalThis.__ui.renderMarkdown=renderMarkdown;"
            "if(typeof fuzzyMatch==='function')globalThis.__ui.fuzzyMatch=fuzzyMatch;"
            "if(typeof commandItems==='function')globalThis.__ui.commandItems=commandItems;"
            "if(typeof filterCommandItems==='function')globalThis.__ui.filterCommandItems=filterCommandItems;"
            "if(typeof mentionQueryAt==='function')globalThis.__ui.mentionQueryAt=mentionQueryAt;"
            "if(typeof mentionMatches==='function')globalThis.__ui.mentionMatches=mentionMatches;"
            "if(typeof renderMentionPopup==='function')globalThis.__ui.renderMentionPopup=renderMentionPopup;"
            "if(typeof pickMention==='function')globalThis.__ui.pickMention=pickMention;"
            "if(typeof syncUnread==='function')globalThis.__ui.syncUnread=syncUnread;"
            "if(typeof markRoomRead==='function')globalThis.__ui.markRoomRead=markRoomRead;"
            "if(typeof renderRooms==='function')globalThis.__ui.renderRooms=renderRooms;"
            "if(typeof setOnlyFrom==='function')globalThis.__ui.setOnlyFrom=setOnlyFrom;"
            "if(typeof clearAllFilters==='function')globalThis.__ui.clearAllFilters=clearAllFilters;"
            "if(typeof fmtClock==='function')globalThis.__ui.fmtClock=fmtClock;"
            "if(typeof updateMemberStrip==='function')globalThis.__ui.updateMemberStrip=updateMemberStrip;"
            "if(typeof focusMemberCard==='function')globalThis.__ui.focusMemberCard=focusMemberCard;"
            "if(typeof loadModels==='function')globalThis.__ui.loadModels=loadModels;"
            "if(typeof memberModelOptions==='function')globalThis.__ui.memberModelOptions=memberModelOptions;"
            "if(typeof modelPickerHtml==='function')globalThis.__ui.modelPickerHtml=modelPickerHtml;"
            "if(typeof refreshModelPickers==='function')globalThis.__ui.refreshModelPickers=refreshModelPickers;"
            "if(typeof reasoningBadgeHtml==='function')globalThis.__ui.reasoningBadgeHtml=reasoningBadgeHtml;"
            "if(typeof reasoningEffortSelectHtml==='function')globalThis.__ui.reasoningEffortSelectHtml=reasoningEffortSelectHtml;"
            "if(typeof readMemberConfigEditor==='function')globalThis.__ui.readMemberConfigEditor=readMemberConfigEditor;"
            "if(typeof updateMemberCardDom==='function')globalThis.__ui.updateMemberCardDom=updateMemberCardDom;"
            "if(typeof readUiSettings==='function')globalThis.__ui.readUiSettings=readUiSettings;"
            "if(typeof updateUiSettings==='function')globalThis.__ui.updateUiSettings=updateUiSettings;"
            "if(typeof applyTheme==='function')globalThis.__ui.applyTheme=applyTheme;"
            "if(typeof setMessageExpanded==='function')globalThis.__ui.setMessageExpanded=setMessageExpanded;"
            "if(typeof notifyNewEvent==='function')globalThis.__ui.notifyNewEvent=notifyNewEvent;"
            "if(typeof jumpToEvent==='function')globalThis.__ui.jumpToEvent=jumpToEvent;"
            "if(typeof selectRoom==='function')globalThis.__ui.selectRoom=selectRoom;"
            "if(typeof appendEvent==='function')globalThis.__ui.appendEvent=appendEvent;"
            "if(typeof setReplyTo==='function')globalThis.__ui.setReplyTo=setReplyTo;"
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
  querySelector: function(){return null;},
  querySelectorAll: function(){return [];},
  getElementById: function(id){
    if(id === "rightPanel") return {classList: __classList};
    return __els[id] || null;
  }
};
globalThis.window = {innerWidth: 1360, addEventListener: function(){}};
globalThis.location = {search: ""};
globalThis.history = {replaceState: function(){}};
if(!globalThis.navigator) globalThis.navigator = {};
globalThis.__lsStore = {};
globalThis.localStorage = {
  getItem: function(k){
    return Object.prototype.hasOwnProperty.call(globalThis.__lsStore, k) ? globalThis.__lsStore[k] : null;
  },
  setItem: function(k, v){ globalThis.__lsStore[k] = String(v); },
  removeItem: function(k){ delete globalThis.__lsStore[k]; }
};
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


class ComposerSendTests(_UICase):
    def _origin(self):
        return "http://127.0.0.1:%d" % self.port

    def test_post_send_records_user_ui_without_push_by_default(self):
        calls = []

        def pusher(member, payload):
            calls.append((member["key"], payload.get("resume")))
            return {"delivery": "sent", "channel": "fake"}

        self.httpd.pusher = pusher
        status, data = self.post_json(
            "/api/rooms/demo/send",
            {"body": "人类指令", "to": None, "noPush": True, "role": None},
            {"Origin": self._origin()})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        self.assertEqual(data["action"], "room")
        self.assertEqual(data["status"], "queued")
        evt = data["event"]
        self.assertEqual(evt["from"], "user:ui")
        self.assertEqual(evt["body"], "人类指令")
        self.assertEqual(evt["displayRole"], "人类指挥官")
        self.assertEqual(evt["platformLabel"], "Web 监控台")
        self.assertEqual(evt["seq"], 3)
        self.assertEqual(calls, [])
        self.assertIs(data["detail"]["resume"], False)
        self.assertIs(data["pendingFanout"], False)
        self.assertTrue(all(
            d["delivery"] in ("stored_pull_only", "stored_for_pull")
            for d in evt["deliveries"]))
        rec = self.room.read_receipts("demo").get(data["eventId"])
        self.assertIsNotNone(rec)
        self.assertTrue(all(d["delivery"] == "stored_pull_only"
                            for d in rec["deliveries"]))
        self.assertEqual(self.room.read_events("demo")[-1]["from"], "user:ui")

    def test_post_send_no_push_false_resume_true_targets_member(self):
        calls = []

        def pusher(member, payload):
            calls.append({"key": member["key"],
                          "resume": payload.get("resume"),
                          "body": payload.get("body")})
            return {"delivery": "sent", "channel": "fake-channel"}

        self.httpd.pusher = pusher
        target = "claude:" + self.claude_sid
        self.room.set_member_config(
            "demo", target, permissions={"accessLevel": "admin"})
        status, data = self.post_json(
            "/api/rooms/demo/send",
            {"body": "定向指令", "to": [target], "noPush": False,
             "role": "主控", "resume": True, "from": "user:ui"},
            {"Origin": self._origin()})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        self.assertIs(data["pendingFanout"], True)
        self.assertIs(data["detail"]["resume"], True)
        self.assertTrue(self.wait_for(lambda: len(calls) == 1))
        self.assertTrue(self.wait_for(
            lambda: self.room.read_receipts("demo").get(data["eventId"])))
        rec = self.room.read_receipts("demo")[data["eventId"]]
        self.assertEqual([d["member"] for d in rec["deliveries"]], [target])
        self.assertEqual(rec["deliveries"][0]["delivery"], "sent")
        self.assertEqual(rec["deliveries"][0]["channel"], "fake-channel")
        evt = data["event"]
        self.assertEqual(evt["to"], [target])
        self.assertEqual(evt["displayRole"], "主控")
        self.assertEqual(evt["explicitRole"], "主控")
        self.assertEqual([c["key"] for c in calls], [target])
        self.assertIs(calls[0]["resume"], True)
        self.assertIn("定向指令", calls[0]["body"])

    def test_post_send_resume_respects_allow_resume_permission(self):
        calls = []

        def pusher(member, payload):
            calls.append({"key": member["key"],
                          "resume": payload.get("resume")})
            return {"delivery": "sent", "channel": "fake-channel"}

        self.httpd.pusher = pusher
        allowed = "claude:" + self.claude_sid
        denied = "agy:" + self.agy_sid
        self.room.set_member_config(
            "demo", allowed, permissions={"accessLevel": "admin"})
        status, data = self.post_json(
            "/api/rooms/demo/send",
            {"body": "唤醒检查", "to": [denied], "noPush": False,
             "resume": True}, {"Origin": self._origin()})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        self.assertTrue(self.wait_for(lambda: len(calls) == 1))
        self.assertEqual(calls[0]["key"], denied)
        self.assertIs(calls[0]["resume"], False)
        calls.clear()
        status, data = self.post_json(
            "/api/rooms/demo/send",
            {"body": "唤醒检查", "to": [allowed], "noPush": False,
             "resume": True}, {"Origin": self._origin()})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        self.assertTrue(self.wait_for(lambda: len(calls) == 1))
        self.assertEqual(calls[0]["key"], allowed)
        self.assertIs(calls[0]["resume"], True)

    def test_post_send_resume_respects_legacy_member_default_permissions(self):
        calls = []

        def pusher(member, payload):
            calls.append({"key": member["key"],
                          "resume": payload.get("resume")})
            return {"delivery": "sent", "channel": "fake-channel"}

        meta = self.room.read_meta("demo")
        for member in meta["members"]:
            member.pop("permissions", None)
        self.room.write_meta("demo", meta)
        self.httpd.pusher = pusher
        target = "agy:" + self.agy_sid
        status, data = self.post_json(
            "/api/rooms/demo/send",
            {"body": "旧成员唤醒检查", "to": [target], "noPush": False,
             "resume": True}, {"Origin": self._origin()})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        self.assertTrue(self.wait_for(lambda: len(calls) == 1))
        self.assertEqual(calls[0]["key"], target)
        self.assertIs(calls[0]["resume"], False)

    def test_post_send_rejects_unsafe_or_invalid_requests(self):
        origin = self._origin()
        before = len(self.room.read_events("demo"))
        status, data = self.post_json(
            "/api/rooms/demo/send", {"body": "x"},
            {"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(data["error"], "forbidden_origin")
        status, data = self.post_json(
            "/api/rooms/demo/send", {"body": "x"},
            {"Origin": origin, "Host": "evil.example"})
        self.assertEqual(status, 403)
        status, _ = self.post_json(
            "/api/rooms/..%2fevil/send", {"body": "x"}, {"Origin": origin})
        self.assertEqual(status, 400)
        status, data = self.post_json(
            "/api/rooms/missing/send", {"body": "x"}, {"Origin": origin})
        self.assertEqual(status, 404)
        for payload, err in (
                ({"body": "   "}, "invalid_body"),
                ({"body": 123}, "invalid_body"),
                ({"body": "x", "to": ["claude:nope"]}, "invalid_to"),
                ({"body": "x", "to": "claude:" + self.claude_sid},
                 "invalid_to"),
                ({"body": "x", "role": 123}, "invalid_role"),
                ({"body": "x", "role": "超" * 41}, "invalid_role"),
                ({"body": "x", "from": "claude:spoof"}, "invalid_from"),
                ({"body": "x", "noPush": "false"}, "invalid_no_push"),
                ({"body": "x", "resume": "yes"}, "invalid_resume"),
                ({"body": "x", "resume": 1}, "invalid_resume"),
                ({"body": "x", "noPush": True, "resume": True},
                 "invalid_resume")):
            status, data = self.post_json(
                "/api/rooms/demo/send", payload, {"Origin": origin})
            self.assertEqual(status, 400, (payload, data))
            self.assertEqual(data["error"], err, (payload, data))
        status, data = self.post_json(
            "/api/rooms/demo/send", {"body": "x" * 32769},
            {"Origin": origin})
        self.assertEqual(status, 413, data)
        self.assertEqual(data["error"], "body_too_large")
        self.assertEqual(len(self.room.read_events("demo")), before)


    def test_post_send_live_push_returns_immediately_and_poll_updates_receipt(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        started = threading.Event()

        def slow_pusher(member, payload):
            started.set()
            gate.wait(timeout=5)
            return {"delivery": "sent", "channel": "slow-fake"}

        self.httpd.pusher = slow_pusher
        began = time.time()
        status, data = self.post_json(
            "/api/rooms/demo/send",
            {"body": "秒发检查", "to": None, "noPush": False},
            {"Origin": self._origin()})
        elapsed = time.time() - began
        self.assertEqual(status, 200, data)
        self.assertEqual(data["status"], "queued")
        self.assertIs(data["pendingFanout"], True)
        self.assertEqual(data["deliveries"], [])
        self.assertLess(elapsed, 1.0)
        seq = data["seq"]
        event_id = data["eventId"]
        # 事件先同步落盘，后台扇出此时仍被慢速 pusher 阻塞
        self.assertEqual(self.room.read_events("demo")[-1]["seq"], seq)
        self.assertTrue(started.wait(timeout=2))
        self.assertNotIn(event_id, self.room.read_receipts("demo"))
        status, detail = self.get_json("/api/rooms/demo?since=%d" % seq)
        self.assertEqual(status, 200)
        self.assertEqual(detail["events"], [])
        rev = detail["receiptsRev"]
        self.assertIsInstance(rev, int)
        self.assertEqual(detail.get("receiptsUpdated"), [])
        gate.set()
        updated = []
        deadline = time.time() + 3
        while time.time() < deadline:
            status, poll = self.get_json(
                "/api/rooms/demo?since=%d&receiptsRev=%d" % (seq, rev))
            self.assertEqual(status, 200, poll)
            updated = poll.get("receiptsUpdated") or []
            rev = poll["receiptsRev"]
            if any(item["eventId"] == event_id for item in updated):
                break
            time.sleep(0.03)
        items = [x for x in updated if x["eventId"] == event_id]
        self.assertEqual(len(items), 1, updated)
        self.assertEqual(items[0]["seq"], seq)
        self.assertEqual(
            [(d["member"], d["delivery"], d.get("channel"))
             for d in items[0]["deliveries"]],
            [("agy:" + self.agy_sid, "sent", "slow-fake"),
             ("claude:" + self.claude_sid, "sent", "slow-fake")])
        status, again = self.get_json(
            "/api/rooms/demo?since=%d&receiptsRev=%d" % (seq, rev))
        self.assertEqual(again.get("receiptsUpdated"), [])

    def test_post_send_permission_guard_fails_sync_even_in_async_mode(self):
        calls = []

        def pusher(member, payload):
            calls.append(member["key"])
            return {"delivery": "sent"}

        self.httpd.pusher = pusher
        self.room.create_room("strict", members=[
            {"platform": "user", "id": "ui",
             "permissions": {"accessLevel": "observer"}},
            {"platform": "claude", "id": self.claude_sid},
        ])
        status, data = self.post_json(
            "/api/rooms/strict/send",
            {"body": "禁止发送", "to": None, "noPush": False},
            {"Origin": self._origin()})
        self.assertEqual(status, 400, data)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"], "send_failed")
        self.assertEqual(data["detail"]["reason"], "member_send_forbidden")
        self.assertEqual(self.room.read_events("strict"), [])
        time.sleep(0.1)
        self.assertEqual(calls, [])


class RoleIdentityTests(_UICase):
    def test_event_explicit_role_preserves_raw_snapshot(self):
        events = self.ui.enrich_events([
            {"eventId": "evt_1", "seq": 1, "from": "claude:cid",
             "role": " 观察员 ", "body": "hello"},
            {"eventId": "evt_2", "seq": 2, "from": "unknown", "body": "hi"},
        ], [{"key": "claude:cid", "platform": "claude", "id": "cid",
             "role": "member"}])
        self.assertEqual(events[0]["explicitRole"], " 观察员 ")
        self.assertEqual(events[0]["displayRole"], "观察员")
        self.assertEqual(events[1]["explicitRole"], "")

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
        for alias in ("member", "auto", "default"):
            status, data = self.post_json(
                "/api/rooms/roleedit/member-role",
                {"member": "claude:cid", "role": alias},
                {"Origin": origin})
            self.assertEqual(status, 200, alias)
            self.assertEqual(data["role"], "member", alias)
            self.assertEqual(data["displayRole"], "发起人 / 主控", alias)
            meta = self.room.read_meta("roleedit")
            self.assertEqual(meta["members"][0]["role"], "member", alias)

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
const b1 = {textContent:"", className:""};
const b2 = {textContent:"", className:""};
function stubMsg(badge){
  return {
    attrs:{"data-from":"claude:s1","data-role":"协作成员","data-explicit-role":""},
    getAttribute: function(n){return this.attrs[n]||null;},
    setAttribute: function(n,v){this.attrs[n]=String(v);},
    querySelector: function(sel){return sel===".role-badge"?badge:null;}
  };
}
const msg1 = stubMsg(b1), msg2 = stubMsg(b2);
globalThis.__els["timeline"] = {
  querySelectorAll: function(sel){
    if(sel.indexOf("data-from") >= 0) return [msg1, msg2];
    return [];
  }
};
ui.refreshMessageRoles([{key:"claude:s1",role:"首相",displayRole:"首相",
  platformLabel:"Claude Code",push:true}]);
if(b1.textContent.indexOf("首相") < 0 || b2.textContent.indexOf("首相") < 0){
  throw new Error("role badge did not refresh: " + b1.textContent);
}
if(msg1.getAttribute("data-role") !== "首相" ||
   msg2.getAttribute("data-role") !== "首相"){
  throw new Error("data-role did not refresh: " + msg1.getAttribute("data-role"));
}
console.log("OK");
"""
        self.run_ui_probe(probe)
        body = re.search(r"function refreshMessageRoles\(members\)\{(.*?)\n\}",
                         html, re.S)
        self.assertIsNotNone(body)
        self.assertNotIn("innerHTML", body.group(1))
        self.assertNotRegex(body.group(1), r"\.open\s*=")

    def test_cold_codex_receipt_has_chinese_reopen_hint_and_stays_collapsed(self):
        probe = r"""
const ui = globalThis.__ui;
const html = ui.eventHtml({seq: 9, from: "codex:cold", body: "hello",
  deliveries: [{member: "codex:cold", delivery: "sent",
    channel: "codex-exec-resume", detail: {
      visibleInDesktop: false,
      reason: "codex_not_loaded_reopen_to_view",
      note: "该会话未在桌面端打开，需重新打开才能看到消息"
    }}]});
const receiptStart = html.indexOf('<details class="fold msg-receipts">');
const receiptEnd = html.indexOf("</details>", receiptStart);
const receipt = receiptStart >= 0 && receiptEnd >= 0 ? html.slice(receiptStart, receiptEnd) : "";
if(!receipt) throw new Error("missing delivery receipt fold");
if(receipt.indexOf("receipt-hint") < 0 ||
   receipt.indexOf("该会话未在桌面端打开，需重新打开才能看到消息") < 0){
  throw new Error("missing readable desktop visibility hint: " + receipt);
}
if(receipt.indexOf("visibleInDesktop") >= 0){
  throw new Error("raw JSON should be replaced by the localized hint");
}
if(receiptStart >= 0 && html.slice(receiptStart, receiptStart + 80).indexOf(" open") >= 0){
  throw new Error("receipt must stay collapsed");
}
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_cold_resume_note_is_shown_in_receipt_hint(self):
        probe = r"""
const ui = globalThis.__ui;
const note = "该会话经后台冷唤醒写入，桌面端不会自动热刷新，请重新点开该会话查看";
const html = ui.eventHtml({seq: 12, from: "zcode:sess_1", body: "hello",
  deliveries: [{member: "zcode:sess_1", delivery: "sent",
    channel: "zcode-resume", detail: {
      visibleInDesktop: false,
      reason: "zcode_cold_resume_reopen_to_view",
      note: note
    }}]});
if(html.indexOf(note) < 0){
  throw new Error("missing cold resume note in receipt: " + html);
}
if(html.indexOf("zcode_cold_resume_reopen_to_view") >= 0 ||
   html.indexOf("visibleInDesktop") >= 0){
  throw new Error("raw detail JSON should be replaced by the note");
}
if(ui.receiptHint({visibleInDesktop: false, note: note}) !== note){
  throw new Error("note should win when visibleInDesktop is false");
}
const fallback = ui.receiptHint({visibleInDesktop: false});
if(fallback.indexOf("重新打开") < 0){
  throw new Error("missing fallback hint: " + fallback);
}
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_pending_receipt_shows_progress_and_apply_updates_keeps_details_open(self):
        probe = r"""
const ui = globalThis.__ui;
const els = globalThis.__els;
const fold = {innerHTML: ""};
const details = {open: true};
els["msg-3"] = {querySelector: function(sel){
  if(sel === ".msg-receipts .fold-body") return fold;
  if(sel === ".msg-receipts") return details;
  return null;
}};
ui.state.eventsRef = [{seq: 3, eventId: "evt_pending", from: "user:ui",
  body: "hi", deliveries: [], pendingFanout: true}];
const pendingHtml = ui.eventHtml(ui.state.eventsRef[0]);
if(pendingHtml.indexOf("投递中") < 0){
  throw new Error("missing pending fanout hint: " + pendingHtml);
}
ui.applyReceiptUpdates([{eventId: "evt_pending", seq: 3,
  receiptTs: "2026-12-31T10:00:00",
  deliveries: [{member: "claude:s1", delivery: "sent", channel: "fake"}]}]);
if(fold.innerHTML.indexOf("sent") < 0 || fold.innerHTML.indexOf("claude:s1") < 0){
  throw new Error("receipt body not refreshed: " + fold.innerHTML);
}
if(details.open !== true) throw new Error("expanded details must stay open");
const ev = ui.state.eventsRef[0];
if(ev.deliveries.length !== 1 || ev.pendingFanout){
  throw new Error("event state not updated after receipt refresh");
}
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_poll_tick_requests_receipts_rev_and_applies_updates(self):
        probe = r"""
(async function(){
const ui = globalThis.__ui;
const els = globalThis.__els;
function el(extra){
  return Object.assign({textContent: "", innerHTML: "", value: "", checked: false,
    disabled: false, scrollTop: 0, scrollHeight: 100, clientHeight: 100,
    querySelector: function(){return null;},
    querySelectorAll: function(){return [];},
    insertAdjacentHTML: function(){},
    classList: {add: function(){}, remove: function(){}, toggle: function(){}}},
    extra || {});
}
["liveText", "memberStrip", "memberCount"].forEach(function(id){ els[id] = el({}); });
els["timeline"] = el({});
els["memberList"] = el({querySelector: function(sel){
  return sel === ".member-card" ? {} : null;
}});
const fold = {innerHTML: ""};
els["msg-3"] = {querySelector: function(sel){
  return sel === ".msg-receipts .fold-body" ? fold : null;
}};
ui.state.room = "demo";
ui.state.roomToken = 1;
ui.state.lastSeq = 2;
ui.state.receiptsRev = 4;
ui.state.rooms = [];
ui.state.members = [];
ui.state.eventsRef = [{seq: 3, eventId: "evt_pending", from: "user:ui",
  body: "hi", deliveries: [], pendingFanout: true}];
let capturedUrl = null;
globalThis.fetch = async function(url){
  capturedUrl = url;
  return {ok: true, status: 200, json: async function(){
    return {ok: true, action: "room", status: "received", room: "demo",
      meta: {topic: "t", maxHops: 4}, cursors: {}, members: [], events: [],
      lastSeq: 3, receiptsRev: 5,
      receiptsUpdated: [{eventId: "evt_pending", seq: 3,
        receiptTs: "2026-12-31T10:00:00",
        deliveries: [{member: "claude:s1", delivery: "sent", channel: "fake"}]}]};
  }};
};
await ui.pollTick();
if(!capturedUrl || capturedUrl.indexOf("since=2") < 0){
  throw new Error("poll lost since cursor: " + capturedUrl);
}
if(capturedUrl.indexOf("receiptsRev=4") < 0){
  throw new Error("poll lost receiptsRev cursor: " + capturedUrl);
}
if(ui.state.receiptsRev !== 5){
  throw new Error("receiptsRev cursor not advanced: " + ui.state.receiptsRev);
}
if(fold.innerHTML.indexOf("sent") < 0){
  throw new Error("receipt not refreshed from poll: " + fold.innerHTML);
}
if(!ui.state.eventsRef[0].deliveries.length || ui.state.eventsRef[0].pendingFanout){
  throw new Error("event state not updated from poll receipt");
}
console.log("OK");
})().catch(function(e){ console.error(e); process.exit(1); });
"""
        self.run_ui_probe(probe)

    def test_ui_default_role_button_and_custom_prefill(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn('class="btn small role-default-btn"', html)
        self.assertIn("恢复默认", html)
        self.assertIn('(em&&em.role&&em.role!=="member")?em.role:""', html)
        self.assertNotIn('em.role!=="member")?(em.displayRole||em.role)', html)

    def test_ui_role_sync_unknown_sender_filters_and_card_identity(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in ("data-plat", "msg-avatar", "未署名发送方", "r-unknown",
                      "会话: "):
            self.assertIn(token, html)
        # Editor prefills only persisted custom role, never inferred displayRole.
        self.assertIn('(em&&em.role&&em.role!=="member")?em.role:""', html)
        self.assertNotIn('em.role!=="member")?(em.displayRole||em.role)', html)
        probe = r"""
const ui = globalThis.__ui;
ui.state.uiSettings={theme:"system",notifications:false,
  collapseLongMessages:true,developerDetails:true};
const ts = 1798514188000;
function mkMsg(attrs, badgeText, badgeClass){
  const attrsCopy = Object.assign({}, attrs);
  const badge = {textContent: badgeText || "", className: badgeClass || "role-badge"};
  const classSet = new Set();
  const details = [{open: true}];
  return {
    _attrs: attrsCopy,
    _badge: badge,
    _details: details,
    classList: {
      toggle: function(c, force){
        if(force === undefined){ if(classSet.has(c)) classSet.delete(c); else classSet.add(c); }
        else if(force) classSet.add(c); else classSet.delete(c);
      },
      contains: function(c){ return classSet.has(c); }
    },
    getAttribute: function(n){ return attrsCopy[n] === undefined ? null : attrsCopy[n]; },
    setAttribute: function(n, v){ attrsCopy[n] = String(v); },
    querySelector: function(sel){ return sel === ".role-badge" ? badge : null; }
  };
}
const msgs = [];
function timelineFor(list){
  return {
    querySelectorAll: function(sel){
      if(sel === ".msg") return list;
      if(sel === ".msg[data-role]") {
        return list.filter(function(m){ return !!m.getAttribute("data-role"); });
      }
      const m = sel.match(/^\.msg\[data-from="(.*)"\]$/);
      if(m){
        const key = m[1].replace(/\\(["\\])/g, "$1");
        return list.filter(function(el){ return el.getAttribute("data-from") === key; });
      }
      return [];
    }
  };
}
globalThis.__els["timeline"] = timelineFor(msgs);
const bar = {innerHTML: ""};
globalThis.__els["roleFilterBar"] = bar;

// 1) eventHtml identity layout + unknown sender role.
const unknownRole = ui.resolveEventRole({from: "unknown", body: "who?"});
if(unknownRole !== "未署名发送方") throw new Error("unknown role: " + unknownRole);
const ghostRole = ui.resolveEventRole({from: "ghost", body: "who?"});
if(ghostRole !== "未署名发送方") throw new Error("ghost role: " + ghostRole);
const resetCard = ui.memberCardHtml({key:"claude:s1",platform:"claude",id:"s1",
  title:"群聊测试",role:"member",displayRole:"发起人 / 主控",
  platformLabel:"Claude Code",push:true,state:"idle",ack:0});
if(resetCard.indexOf('class="btn small role-default-btn"') < 0 ||
   resetCard.indexOf('data-member="claude:s1"') < 0){
  throw new Error("missing member default role control");
}
ui.state.members = [{key: "claude:s1", platform: "claude", id: "s1",
  title: "群聊测试", role: "member", displayRole: "协作成员",
  platformLabel: "Claude Code", push: true, state: "idle", ack: 0}];
const h = ui.eventHtml({seq: 1, from: "claude:s1", tsMs: ts, body: "hello",
  displayRole: "协作成员", explicitRole: "", platformLabel: "Claude Code",
  deliveries: []});
const head = (h.match(/<div class="msg-head">([\s\S]*?)<\/div>/) || [])[1] || "";
const meta = (h.match(/<div class="msg-meta">([\s\S]*?)<\/div>/) || [])[1] || "";
if(h.indexOf('data-plat="claude"') < 0) throw new Error("missing data-plat: " + h);
if(h.indexOf('class="msg-avatar"') < 0) throw new Error("missing avatar: " + h);
if(head.indexOf("msg-avatar") < 0 || head.indexOf("role-badge") < 0 ||
   head.indexOf("Claude Code") < 0 || head.indexOf("msg-time") >= 0){
  throw new Error("bad primary identity row: " + head);
}
if(meta.indexOf("会话: 群聊测试") < 0 || meta.indexOf("msg-time") < 0){
  throw new Error("missing secondary metadata: " + meta);
}
if(meta.indexOf("Claude Code") >= 0) throw new Error("platform repeated in meta: " + meta);
const hu = ui.eventHtml({seq: 8, from: "unknown", tsMs: ts, body: "who?",
  displayRole: "未署名发送方", explicitRole: "", deliveries: []});
if(hu.indexOf('data-plat="unknown"') < 0) throw new Error("unknown plat: " + hu);
if(hu.indexOf("未署名发送方") < 0 || hu.indexOf("r-unknown") < 0 ||
   hu.indexOf("msg-avatar") < 0){
  throw new Error("unknown sender card: " + hu);
}

// 2) Live role change syncs data-role, eventsRef, filters, and preserves open details.
const m1 = mkMsg({"data-from": "claude:s1", "data-role": "协作成员",
  "data-explicit-role": ""}, "🤝 协作成员", "role-badge r-collab");
const m2 = mkMsg({"data-from": "claude:s1", "data-role": "观察员",
  "data-explicit-role": "观察员"}, "🤖 观察员", "role-badge r-member");
const m3 = mkMsg({"data-from": "claude:s1", "data-role": "协作成员",
  "data-explicit-role": ""}, "🤝 协作成员", "role-badge r-collab");
const m4 = mkMsg({"data-from": "unknown", "data-role": "未署名发送方",
  "data-explicit-role": ""}, "❓ 未署名发送方", "role-badge r-unknown");
msgs.push(m1, m2, m3, m4);
ui.state.members = [
  {key: "claude:s1", platform: "claude", id: "s1", title: "群聊测试",
   role: "开发执行", displayRole: "开发执行",
   platformLabel: "Claude Code", push: true, state: "idle", ack: 0},
  {key: "codex:x1", platform: "codex", id: "x1", title: "其他",
   role: "member", displayRole: "协作成员",
   platformLabel: "Codex", push: true, state: "idle", ack: 0}
];
ui.state.eventsRef = [
  {seq: 1, from: "claude:s1", displayRole: "协作成员", explicitRole: ""},
  {seq: 2, from: "claude:s1", displayRole: "观察员", explicitRole: "观察员"},
  {seq: 3, from: "claude:s1", displayRole: "协作成员", explicitRole: ""},
  {seq: 8, from: "unknown", displayRole: "未署名发送方", explicitRole: ""}
];
ui.refreshMessageRoles(ui.state.members);
if(m1.getAttribute("data-role") !== "开发执行") throw new Error("m1 data-role: " + m1.getAttribute("data-role"));
if(m3.getAttribute("data-role") !== "开发执行") throw new Error("m3 data-role: " + m3.getAttribute("data-role"));
if(m1._badge.textContent.indexOf("开发执行") < 0 || m1._badge.className.indexOf("r-exec") < 0){
  throw new Error("m1 badge not refreshed: " + m1._badge.textContent + " / " + m1._badge.className);
}
if(m2.getAttribute("data-role") !== "观察员" || m2._badge.textContent.indexOf("观察员") < 0){
  throw new Error("explicit snapshot role was overwritten: " + m2.getAttribute("data-role"));
}
if(m1._details[0].open !== true) throw new Error("open details was closed");
if(ui.state.eventsRef[0].displayRole !== "开发执行" ||
   ui.state.eventsRef[2].displayRole !== "开发执行"){
  throw new Error("eventsRef displayRole not synced");
}
if(ui.state.eventsRef[1].displayRole !== "观察员"){
  throw new Error("eventsRef explicit displayRole changed");
}
ui.renderRoleFilters();
if(bar.innerHTML.indexOf('data-role="开发执行"') < 0) throw new Error("missing new role pill: " + bar.innerHTML);
if(bar.innerHTML.indexOf('data-role="观察员"') < 0) throw new Error("missing timeline-only pill: " + bar.innerHTML);
if(bar.innerHTML.indexOf('data-role="未署名发送方"') < 0) throw new Error("missing unknown pill: " + bar.innerHTML);
if(bar.innerHTML.indexOf('data-role="协作成员"') < 0) throw new Error("missing member pill: " + bar.innerHTML);
ui.state.roleFilter = "开发执行";
ui.applyRoleFilter();
if(m1.classList.contains("filtered-out") || m3.classList.contains("filtered-out")){
  throw new Error("new role filter did not match synced messages");
}
if(!m2.classList.contains("filtered-out") || !m4.classList.contains("filtered-out")){
  throw new Error("new role filter matched wrong messages");
}
ui.state.roleFilter = "未署名发送方";
ui.applyRoleFilter();
if(m4.classList.contains("filtered-out") || !m1.classList.contains("filtered-out")){
  throw new Error("unknown role filter did not match");
}

// 3) Resetting to default member role refreshes to inferred role.
msgs.length = 0;
const r1 = mkMsg({"data-from": "claude:s1", "data-role": "开发执行",
  "data-explicit-role": ""}, "🛠️ 开发执行", "role-badge r-exec");
msgs.push(r1);
ui.state.roleFilter = "";
ui.state.eventsRef = [{seq: 1, from: "claude:s1", displayRole: "开发执行",
  explicitRole: ""}];
ui.state.members = [{key: "claude:s1", platform: "claude", id: "s1",
  title: "群聊测试", role: "member", displayRole: "发起人 / 主控",
  platformLabel: "Claude Code", push: true, state: "idle", ack: 0}];
ui.refreshMessageRoles(ui.state.members);
if(r1.getAttribute("data-role") !== "发起人 / 主控"){
  throw new Error("reset did not refresh data-role: " + r1.getAttribute("data-role"));
}
if(r1._badge.textContent.indexOf("发起人 / 主控") < 0 ||
   r1._badge.className.indexOf("r-lead") < 0){
  throw new Error("reset did not refresh badge: " + r1._badge.textContent);
}
if(ui.state.eventsRef[0].displayRole !== "发起人 / 主控"){
  throw new Error("reset did not refresh eventsRef: " + ui.state.eventsRef[0].displayRole);
}
ui.renderRoleFilters();
if(bar.innerHTML.indexOf('data-role="发起人 / 主控"') < 0){
  throw new Error("reset role missing from filter bar: " + bar.innerHTML);
}
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_post_member_role_member_resets_to_inferred_role(self):
        self.room.create_room("rolereset", topic="reset", members=[
            {"key": "agy:a1", "platform": "agy", "id": "a1"},
            {"key": "claude:c1", "platform": "claude", "id": "c1"},
        ])
        self.room.send_event("rolereset", "kickoff", sender="agy:a1",
                             no_push=True)
        self.room.send_event("rolereset", "reply", sender="claude:c1",
                             no_push=True)
        origin = "http://127.0.0.1:%d" % self.port
        status, data = self.post_json(
            "/api/rooms/rolereset/member-role",
            {"member": "agy:a1", "role": "首相"}, {"Origin": origin})
        self.assertEqual(status, 200)
        self.assertEqual(data["role"], "首相")
        self.assertEqual(data["displayRole"], "首相")
        status, data = self.post_json(
            "/api/rooms/rolereset/member-role",
            {"member": "agy:a1", "role": "member"}, {"Origin": origin})
        self.assertEqual(status, 200)
        self.assertEqual(data["role"], "member")
        self.assertEqual(data["displayRole"], "发起人 / 主控")
        status, data = self.post_json(
            "/api/rooms/rolereset/member-role",
            {"member": "claude:c1", "role": "首相"}, {"Origin": origin})
        self.assertEqual(status, 200)
        status, data = self.post_json(
            "/api/rooms/rolereset/member-role",
            {"member": "claude:c1", "role": "auto"}, {"Origin": origin})
        self.assertEqual(status, 200)
        self.assertEqual(data["role"], "member")
        self.assertEqual(data["displayRole"], "协作成员")
        meta = self.room.read_meta("rolereset")
        self.assertEqual([m["role"] for m in meta["members"]],
                         ["member", "member"])
        status, data = self.get_json("/api/rooms/rolereset")
        self.assertEqual(status, 200)
        self.assertEqual([e["displayRole"] for e in data["events"]],
                         ["发起人 / 主控", "协作成员"])
        self.assertEqual([e["explicitRole"] for e in data["events"]],
                         ["", ""])

    def test_unknown_sender_and_explicit_role_metadata(self):
        self.room.create_room("anon", topic="anon", members=[
            {"key": "claude:c1", "platform": "claude", "id": "c1"},
            {"key": "codex:x1", "platform": "codex", "id": "x1"},
        ])
        self.room.send_event("anon", "from nobody", sender=None, no_push=True)
        self.room.send_event("anon", "plain", sender="claude:c1", no_push=True)
        self.room.send_event("anon", "ghosted", sender="ghost", no_push=True)
        self.room.send_event("anon", "explicit", sender="codex:x1",
                             role="临时观察员", no_push=True)
        status, data = self.get_json("/api/rooms/anon")
        self.assertEqual(status, 200)
        ev1, ev2, ev3, ev4 = data["events"]
        self.assertEqual(ev1["from"], "unknown")
        self.assertEqual(ev1["displayRole"], "未署名发送方")
        self.assertEqual(ev1["explicitRole"], "")
        self.assertEqual(ev2["displayRole"], "协作成员")
        self.assertEqual(ev2["explicitRole"], "")
        self.assertEqual(ev3["from"], "ghost")
        self.assertEqual(ev3["displayRole"], "未署名发送方")
        self.assertEqual(ev3["explicitRole"], "")
        self.assertEqual(ev4["displayRole"], "临时观察员")
        self.assertEqual(ev4["explicitRole"], "临时观察员")


class ComposerUiTests(_UICase):
    def test_page_html_lives_in_sibling_template_file(self):
        page_path = os.path.join(ROOT, "native", "room_ui_page.html")
        self.assertTrue(os.path.isfile(page_path))
        with open(page_path, encoding="utf-8") as fh:
            page = fh.read()
        self.assertEqual(self.ui.PAGE_HTML, page)
        self.assertIn("Patchbay 群聊监控台", page)
        self.assertNotIn("<script src", page)
        self.assertNotIn("<link ", page)
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)

    def test_ui_exposes_composer_search_and_export_controls(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in ('id="composerBody"', 'id="composerTargets"',
                      'id="composerLive" checked', "实时推送给在线成员",
                      "仅记录到群聊，不通知任何 AI", 'id="composerResume"',
                      "唤醒离线成员 (WorkBuddy/冷Codex)",
                      "将冷唤醒已开启“允许冷唤醒”权限的离线成员",
                      "我的署名", 'placeholder="默认: 人类指挥官"',
                      "全体成员（广播）", 'id="msgSearch"',
                      "搜索消息正文…", 'id="exportMdBtn"', "导出 MD",
                      "/send", "new Blob", "URL.createObjectURL",
                      "user:ui", "人类指挥官", "Web 监控台"):
            self.assertIn(token, html)

    def test_ui_keyword_search_combines_with_role_filter(self):
        probe = r"""
const ui = globalThis.__ui;
function mkMsg(attrs){
  const classes = new Set();
  return {
    attrs: Object.assign({}, attrs),
    getAttribute: function(n){ return this.attrs[n] === undefined ? null : this.attrs[n]; },
    setAttribute: function(n,v){ this.attrs[n]=String(v); },
    classList: {
      toggle: function(c, force){
        if(force === undefined){ if(classes.has(c)) classes.delete(c); else classes.add(c); }
        else if(force) classes.add(c); else classes.delete(c);
      },
      contains: function(c){ return classes.has(c); }
    }
  };
}
const msgs = [
  mkMsg({"data-role":"主控","data-from":"claude:s1","data-search":"hello alpha"}),
  mkMsg({"data-role":"主控","data-from":"codex:x1","data-search":"beta"}),
  mkMsg({"data-role":"开发执行","data-from":"claude:s1","data-search":"alpha"})
];
globalThis.__els["timeline"] = {
  querySelectorAll: function(sel){ return sel === ".msg" ? msgs : []; }
};
ui.state.members = [
  {key:"claude:s1", title:"群聊测试", role:"member", displayRole:"协作成员", push:true},
  {key:"codex:x1", title:"其他会话", role:"member", displayRole:"协作成员", push:true}
];
ui.state.roleFilter = "主控";
ui.state.msgQuery = "alpha";
ui.applyRoleFilter();
if(msgs[0].classList.contains("filtered-out")) throw new Error("matching body should stay visible");
if(!msgs[1].classList.contains("filtered-out")) throw new Error("role match without keyword should hide");
if(!msgs[2].classList.contains("filtered-out")) throw new Error("keyword match without role should hide");
ui.state.msgQuery = "群聊测试";
ui.applyRoleFilter();
if(msgs[0].classList.contains("filtered-out")) throw new Error("sender name should match");
if(!msgs[1].classList.contains("filtered-out")) throw new Error("wrong sender should hide");
ui.state.roleFilter = "";
ui.state.msgQuery = "其他会话";
ui.applyRoleFilter();
if(msgs[1].classList.contains("filtered-out")) throw new Error("member title should match");
if(!msgs[0].classList.contains("filtered-out")) throw new Error("non-matching should hide");
ui.state.msgQuery = "";
ui.state.roleFilter = "";
ui.applyRoleFilter();
for(const m of msgs){
  if(m.classList.contains("filtered-out")) throw new Error("clearing search should restore all");
}
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_ui_markdown_export_contains_room_and_all_messages(self):
        probe = r"""
const ui = globalThis.__ui;
const ts = 1798514188000;
ui.state.room = "demo";
ui.state.meta = {topic:"协作主题", maxHops:4};
ui.state.members = [{key:"claude:s1", title:"群聊测试", role:"主控",
  displayRole:"主控", platformLabel:"Claude Code", push:true}];
ui.state.eventsRef = [
  {seq:1, from:"claude:s1", tsMs:ts, body:"第一行\n```code```",
   displayRole:"主控", explicitRole:"主控", platformLabel:"Claude Code", deliveries:[]},
  {seq:2, from:"user:ui", tsMs:ts+1000, body:"人类指令",
   displayRole:"人类指挥官", explicitRole:"", platformLabel:"Web 监控台", deliveries:[]}
];
const md = ui.buildMarkdown();
if(md.indexOf("# demo") < 0) throw new Error("missing room title: " + md);
if(md.indexOf("协作主题") < 0) throw new Error("missing topic: " + md);
if(md.indexOf("#1") < 0 || md.indexOf("#2") < 0) throw new Error("missing seq: " + md);
if(md.indexOf("主控") < 0 || md.indexOf("人类指挥官") < 0) throw new Error("missing roles: " + md);
if(md.indexOf("Claude Code") < 0 || md.indexOf("Web 监控台") < 0) throw new Error("missing full tools: " + md);
if(md.indexOf(ui.fmtTime(ts)) < 0) throw new Error("missing time: " + md);
if(md.indexOf("第一行") < 0 || md.indexOf("人类指令") < 0) throw new Error("missing bodies: " + md);
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_ui_composer_live_push_defaults_and_multiselect_targets(self):
        probe = r"""
(async function(){
const ui = globalThis.__ui;
const els = globalThis.__els;
function el(extra){
  return Object.assign({value:"", checked:false, textContent:"", innerHTML:"",
    disabled:false, classList:{add:function(){},remove:function(){},toggle:function(){}}},
    extra||{});
}
els["composerBody"] = el({value:"网页消息"});
els["composerLive"] = el({checked:true});
els["composerResume"] = el({checked:false});
els["composerRole"] = el({value:""});
els["composerStatus"] = el({textContent:""});
els["sendBtn"] = el({disabled:false});
["topRoom","topTopic","roomName","roomMeta","memberStrip","memberCount",
 "memberList","roomList","liveText"].forEach(function(id){ els[id] = el({}); });
const existingDetails = {open:true};
const inserted = [];
let resets = 0;
const timeline = {
  scrollTop:0, scrollHeight:100, clientHeight:100,
  querySelector: function(sel){ return null; },
  querySelectorAll: function(sel){ return []; },
  insertAdjacentHTML: function(pos, html){ inserted.push({pos:pos, html:html}); }
};
Object.defineProperty(timeline, "innerHTML", {
  get: function(){ return ""; },
  set: function(v){ if(v === "") resets++; }
});
els["timeline"] = timeline;
ui.state.room = "demo";
ui.state.roomToken = 1;
ui.state.lastSeq = 1;
ui.state.meta = {topic:"t", maxHops:4};
ui.state.members = [{key:"claude:s1", platform:"claude", id:"s1",
  title:"群聊测试", role:"主控", displayRole:"主控",
  platformLabel:"Claude Code", push:true, state:"live", ack:0}];
ui.state.rooms = [{room:"demo", topic:"t", members:1, lastSeq:1}];
ui.state.eventsRef = [{seq:1, from:"claude:s1", tsMs:1798514188000,
  body:"old", displayRole:"主控", explicitRole:"主控",
  platformLabel:"Claude Code", deliveries:[]}];
ui.state.composerAll = true;
ui.state.composerSelected = {};
let captured = null;
let nextSeq = 1;
globalThis.fetch = async function(url, opts){
  captured = {url:url, opts:opts};
  nextSeq += 1;
  const seq = nextSeq;
  const bodyText = JSON.parse(opts.body).body;
  return {ok:true, status:200, json:async function(){
    return {ok:true, action:"room", status:"queued", room:"demo", seq:seq,
      event:{seq:seq, from:"user:ui", tsMs:1798514189000, body:bodyText,
        displayRole:"人类指挥官", explicitRole:"",
        platformLabel:"Web 监控台", deliveries:[], to:null}};
  }};
};
await ui.sendComposerMessage();
if(!captured || captured.url !== "/api/rooms/demo/send") throw new Error("wrong send url");
if(captured.opts.method !== "POST") throw new Error("must POST");
let sentBody = JSON.parse(captured.opts.body);
if(sentBody.body !== "网页消息") throw new Error("body missing");
if(sentBody.noPush !== false) throw new Error("default live push must send noPush=false");
if(sentBody.resume !== false) throw new Error("default resume must be false");
if(sentBody.to !== null) throw new Error("default broadcast to must be null");
if(inserted.length !== 1 || inserted[0].pos !== "beforeend") throw new Error("new message not appended incrementally");
if(inserted[0].html.indexOf("人类指挥官") < 0 ||
   inserted[0].html.indexOf("Web 监控台") < 0){
  throw new Error("appended event missing human identity");
}
if(existingDetails.open !== true) throw new Error("open details was closed");
if(resets !== 0) throw new Error("timeline was reset");

// Multi-select member targets + explicit offline wake.
els["composerBody"].value = "定向唤醒";
els["composerResume"].checked = true;
ui.state.composerAll = false;
ui.state.composerSelected = {"claude:s1":true};
captured = null;
await ui.sendComposerMessage();
sentBody = JSON.parse(captured.opts.body);
if(JSON.stringify(sentBody.to) !== JSON.stringify(["claude:s1"])) throw new Error("targets not sent: " + JSON.stringify(sentBody));
if(sentBody.noPush !== false) throw new Error("live push expected");
if(sentBody.resume !== true) throw new Error("resume flag not forwarded");
if(els["composerResume"].disabled) throw new Error("resume should be enabled while live push is on");

// Unchecked live push must disable wake and always send resume=false.
els["composerBody"].value = "仅记录";
els["composerLive"].checked = false;
els["composerResume"].checked = true;
captured = null;
await ui.sendComposerMessage();
sentBody = JSON.parse(captured.opts.body);
if(sentBody.noPush !== true) throw new Error("unchecked live push must send noPush=true");
if(sentBody.resume !== false) throw new Error("noPush must force resume=false");
if(Object.prototype.hasOwnProperty.call(sentBody, "resume") === false) throw new Error("resume field missing");
if(ui.state.eventsRef.length !== 4 || ui.state.lastSeq !== 4) throw new Error("state not incremented");
if(els["composerBody"].value !== "") throw new Error("composer not cleared");
console.log("OK");
})().catch(function(e){ console.error(e); process.exit(1); });
"""
        self.run_ui_probe(probe)

    def test_ui_composer_target_chips_show_roles_and_tools(self):
        probe = r"""
const ui = globalThis.__ui;
const els = globalThis.__els;
const box = {innerHTML:""};
els["composerTargets"] = box;
ui.state.members = [
  {key:"claude:s1", platform:"claude", id:"s1", title:"主控会话",
   role:"首相", displayRole:"首相", platformLabel:"Claude Code",
   push:true, state:"live"},
  {key:"codex:t2", platform:"codex", id:"t2", title:"协作会话",
   role:"member", displayRole:"协作成员", platformLabel:"Codex",
   push:true, state:"idle"}
];
ui.state.composerAll = false;
ui.state.composerSelected = {"claude:s1":true};
ui.renderComposerTargets();
if(box.innerHTML.indexOf('id="composerAll"') < 0) throw new Error("missing broadcast checkbox");
if(box.innerHTML.indexOf("全体成员（广播）") < 0) throw new Error("missing broadcast label");
if(box.innerHTML.indexOf('data-member="claude:s1"') < 0 ||
   box.innerHTML.indexOf("首相") < 0 ||
   box.innerHTML.indexOf("Claude Code") < 0){
  throw new Error("missing selected member chip: " + box.innerHTML);
}
if(box.innerHTML.indexOf('data-member="codex:t2"') < 0 ||
   box.innerHTML.indexOf("协作成员") < 0 ||
   box.innerHTML.indexOf("Codex") < 0){
  throw new Error("missing second member chip: " + box.innerHTML);
}
if(box.innerHTML.indexOf("已选 1 人") < 0) throw new Error("missing selected count");
const keys = ui.composerSelectedKeys();
if(JSON.stringify(keys) !== JSON.stringify(["claude:s1"])) throw new Error("selected keys wrong: " + JSON.stringify(keys));
if(ui.composerTargetsSummary() !== "已选 1 人") throw new Error("summary wrong");
ui.state.composerAll = true;
if(ui.composerTargetsSummary() !== "全体成员（广播）") throw new Error("broadcast summary wrong");
ui.state.composerAll = false;
ui.state.composerSelected = {};
if(ui.composerTargetsSummary() !== "未选单项=全体广播") throw new Error("empty summary wrong");
console.log("OK");
"""
        self.run_ui_probe(probe)


class AppleHigUiTests(_UICase):
    """Apple HIG visual language and Agent-tool filtering (2026-12-31)."""

    def test_ui_apple_hig_visual_tokens(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in (
                'html[data-theme="dark"]', 'html[data-theme="light"]',
                "--bg:#111216", "--panel:#1a1c22", "--bg:#f6f7fb",
                "--panel:#ffffff", "--tool-claude:#ff5c7c",
                "--tool-agy:#5b5ce6", "--tool-codex:#2563eb",
                "--tool-workbuddy:#10b981", "--tool-zcode:#f97316",
                "blur(20px) saturate(180%)",
                "0 8px 28px rgba(15, 23, 42, 0.06)",
                '"-apple-system"', '"SF Pro Text"', '"Segoe UI Variable"',
                '"Microsoft YaHei UI"', "0 0 0 3px rgba(37,99,235,0.22)",
                "::-webkit-scrollbar", 'class="catalog-plat-bar"',
                'id="newRoomPlatBar"', 'id="addMemberPlatBar"',
                'id="newRoomSelectedCount"', 'id="addMemberSelectedCount"',
                'id="platFilterBar"'):
            self.assertIn(token, html)
        for btn_id in ("newRoomSubmit", "addMemberSubmit", "sendBtn",
                       "saveRoomConfigBtn"):
            self.assertRegex(
                html,
                r'class="btn[^"]*\bprimary\b[^"]*"[^>]*id="%s"' % btn_id)
        self.assertIsNone(re.search(r"<details[^>]*\bopen\b", html))
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)

    def test_ui_clean_cwd_helper_cleans_file_urls(self):
        probe = r"""
const ui = globalThis.__ui;
if(typeof ui.cleanCwd !== 'function') throw new Error('cleanCwd is not exported');
const cases = [
  ['["file:///d%3A/Work/Demo"]', 'D:/Work/Demo'],
  [["file:///d%3A/Work/Demo"], 'D:/Work/Demo'],
  ['file:///D:/Work/Demo', 'D:/Work/Demo'],
  ['C:\\work\\agy', 'C:/work/agy'],
  ['["file:///d%3A/Work/Demo","file:///e%3A/other"]', 'D:/Work/Demo'],
  ['', ''],
  [null, '']
];
for(const pair of cases){
  const got = ui.cleanCwd(pair[0]);
  if(got !== pair[1]) throw new Error('cleanCwd(' + JSON.stringify(pair[0]) + ')=' + got + ' expected ' + pair[1]);
}
console.log('OK');
"""
        self.run_ui_probe(probe)

    def test_ui_catalog_item_two_line_layout_and_clean_cwd(self):
        probe = r"""
const ui = globalThis.__ui;
const item = ui.catalogItemHtml({key:'codex:t1', platform:'codex',
  platformLabel:'Codex', id:'t1', title:'完整的会话标题',
  cwd:'["file:///d%3A/Work/Demo"]', state:'live', model:'gpt-5.4'},
  {}, 'new');
if(item.indexOf('catalog-line1') < 0 || item.indexOf('catalog-line2') < 0){
  throw new Error('catalog item must use two-line layout: ' + item);
}
if(item.indexOf('完整的会话标题') < 0) throw new Error('full title missing');
if(item.indexOf('data-catalog-key="codex:t1"') < 0) throw new Error('checkbox hook missing');
if(item.indexOf('D:/Work/Demo') < 0) throw new Error('cwd not cleaned: ' + item);
if(item.indexOf('file:///') >= 0 || item.indexOf('d%3A') >= 0){
  throw new Error('raw cwd leaked into item: ' + item);
}
if(item.indexOf('state-dot') < 0) throw new Error('state dot missing');
if(item.indexOf('st-live') < 0) throw new Error('state class missing');
if(item.indexOf('gpt-5.4') < 0) throw new Error('model tag missing');
console.log('OK');
"""
        self.run_ui_probe(probe)

    def test_ui_catalog_platform_pills_filter_combined_with_search(self):
        probe = r"""
const ui = globalThis.__ui;
const els = globalThis.__els;
if(typeof ui.setCatalogPlatform !== 'function'){
  throw new Error('setCatalogPlatform is not exported');
}
function el(){ return {innerHTML:'', textContent:'', value:''}; }
els['newRoomMembers'] = el();
els['newRoomPlatBar'] = el();
els['newRoomSelectedCount'] = el();
els['newRoomMemberFilter'] = el();
ui.state.catalog = [
  {key:'agy:a1', platform:'agy', platformLabel:'Antigravity', id:'a1',
   title:'A会话', cwd:'C:/work/agy', state:'live'},
  {key:'codex:c1', platform:'codex', platformLabel:'Codex', id:'c1',
   title:'C会话一', cwd:'C:/work/codex', state:'idle'},
  {key:'codex:c2', platform:'codex', platformLabel:'Codex', id:'c2',
   title:'C会话二', cwd:'C:/work/codex2', state:'idle'}
];
ui.state.newRoomSelected = {};
ui.state.catalogPlat = {};
ui.setCatalogPlatform('newRoomMembers', '');
const bar = els['newRoomPlatBar'].innerHTML;
if(bar.indexOf('全部 (3)') < 0) throw new Error('missing all pill: ' + bar);
if(bar.indexOf('data-plat="agy"') < 0 || bar.indexOf('Antigravity (1)') < 0){
  throw new Error('missing agy pill: ' + bar);
}
if(bar.indexOf('data-plat="codex"') < 0 || bar.indexOf('Codex (2)') < 0){
  throw new Error('missing codex pill: ' + bar);
}
if(els['newRoomMembers'].innerHTML.indexOf('agy:a1') < 0){
  throw new Error('all list should include agy');
}
ui.setCatalogPlatform('newRoomMembers', 'codex');
let list = els['newRoomMembers'].innerHTML;
if(list.indexOf('agy:a1') >= 0) throw new Error('codex filter leaked agy: ' + list);
if(list.indexOf('codex:c1') < 0 || list.indexOf('codex:c2') < 0){
  throw new Error('codex filter dropped items: ' + list);
}
els['newRoomMemberFilter'].value = '二';
ui.setCatalogPlatform('newRoomMembers', 'codex');
list = els['newRoomMembers'].innerHTML;
if(list.indexOf('codex:c2') < 0 || list.indexOf('codex:c1') >= 0){
  throw new Error('platform + search must combine: ' + list);
}
ui.state.newRoomSelected = {'codex:c1':true, 'codex:c2':true};
ui.setCatalogPlatform('newRoomMembers', 'codex');
if(els['newRoomSelectedCount'].textContent !== '已选 2 个会话'){
  throw new Error('selected count wrong: ' + els['newRoomSelectedCount'].textContent);
}
console.log('OK');
"""
        self.run_ui_probe(probe)

    def test_ui_timeline_platform_filter_combines_with_role_and_search(self):
        probe = r"""
const ui = globalThis.__ui;
const els = globalThis.__els;
if(typeof ui.renderPlatFilters !== 'function'){
  throw new Error('renderPlatFilters is not exported');
}
function mkMsg(attrs){
  const classes = new Set();
  return {
    attrs: Object.assign({}, attrs),
    getAttribute: function(n){ return this.attrs[n] === undefined ? null : this.attrs[n]; },
    setAttribute: function(n,v){ this.attrs[n]=String(v); },
    classList: {
      toggle: function(c, force){
        if(force === undefined){ if(classes.has(c)) classes.delete(c); else classes.add(c); }
        else if(force) classes.add(c); else classes.delete(c);
      },
      contains: function(c){ return classes.has(c); }
    }
  };
}
const msgs = [
  mkMsg({'data-role':'主控','data-from':'claude:s1','data-plat':'claude','data-search':'alpha'}),
  mkMsg({'data-role':'主控','data-from':'codex:x1','data-plat':'codex','data-search':'alpha'}),
  mkMsg({'data-role':'开发执行','data-from':'claude:s1','data-plat':'claude','data-search':'beta'})
];
els['timeline'] = { querySelectorAll: function(sel){ return sel === '.msg' ? msgs : []; } };
els['platFilterBar'] = {innerHTML:''};
ui.state.members = [
  {key:'claude:s1', platform:'claude', title:'Claude 会话'},
  {key:'codex:x1', platform:'codex', title:'Codex 会话'}
];
ui.state.eventsRef = [];
ui.state.roleFilter = '';
ui.state.msgQuery = '';
ui.state.platFilter = '';
ui.renderPlatFilters();
const bar = els['platFilterBar'].innerHTML;
if(bar.indexOf('全部工具') < 0 || bar.indexOf('data-plat="claude"') < 0 ||
   bar.indexOf('data-plat="codex"') < 0){
  throw new Error('platform filter bar missing: ' + bar);
}
ui.state.platFilter = 'codex';
ui.applyRoleFilter();
if(!msgs[0].classList.contains('filtered-out')){
  throw new Error('claude message must hide under codex filter');
}
if(msgs[1].classList.contains('filtered-out')){
  throw new Error('codex message must stay under codex filter');
}
ui.state.roleFilter = '主控';
ui.state.msgQuery = 'alpha';
ui.applyRoleFilter();
if(msgs[1].classList.contains('filtered-out')){
  throw new Error('platform + role + search must stack and keep the codex match');
}
if(!msgs[2].classList.contains('filtered-out')){
  throw new Error('non-matching message must hide when filters stack');
}
ui.state.platFilter = '';
ui.state.roleFilter = '';
ui.state.msgQuery = '';
ui.applyRoleFilter();
for(const m of msgs){
  if(m.classList.contains('filtered-out')) throw new Error('clearing filters should restore all');
}
console.log('OK');
"""
        self.run_ui_probe(probe)


class InteractionUiTests(_UICase):
    """Linear/Slack 风格交互升级：命令面板、引用回复、@补全、Markdown、未读红点。"""

    def test_ui_render_markdown_xss_and_code_blocks(self):
        probe = r"""
const ui = globalThis.__ui;
if(typeof ui.renderMarkdown !== 'function') throw new Error('renderMarkdown is not exported');
const src = [
  '### 今日进展',
  '- 完成 **Markdown** 渲染',
  '- 行内 `code_span` 测试',
  '',
  '1. 第一步',
  '2. 第二步',
  '',
  '普通段落 **加粗** 与 `inline`',
  '',
  '```js',
  'const a = 1 < 2 && x;',
  '```',
  '',
  '<img src=x onerror=alert(1)> <script>alert(2)</script>'
].join('\n');
const out = ui.renderMarkdown(src);
if(out.indexOf('<h3') < 0 || out.indexOf('今日进展') < 0) throw new Error('heading not rendered: ' + out);
if(out.indexOf('<ul') < 0 || out.indexOf('<li>完成 <strong>Markdown</strong> 渲染</li>') < 0) throw new Error('unordered list/bold wrong: ' + out);
if(out.indexOf('<ol') < 0 || out.indexOf('<li>第一步</li>') < 0) throw new Error('ordered list wrong: ' + out);
if(out.indexOf('<code class="md-inline">code_span</code>') < 0 ||
   out.indexOf('<code class="md-inline">inline</code>') < 0) throw new Error('inline code wrong: ' + out);
if(out.indexOf('<strong>加粗</strong>') < 0) throw new Error('bold wrong: ' + out);
if(out.indexOf('md-code') < 0 || out.indexOf('md-code-lang">js<') < 0 ||
   out.indexOf('md-copy-btn') < 0) throw new Error('code block chrome missing: ' + out);
if(out.indexOf('const a = 1 &lt; 2 &amp;&amp; x;') < 0) throw new Error('code block content must stay escaped: ' + out);
if(/<img/i.test(out) || /<script/i.test(out)) throw new Error('xss payload leaked: ' + out);
if(out.indexOf('&lt;img src=x onerror=alert(1)&gt;') < 0) throw new Error('escaped text missing: ' + out);
const badLang = ui.renderMarkdown('```js" onmouseover="alert(1)\ncode()\n```');
if(badLang.indexOf('onmouseover="') >= 0) throw new Error('lang attribute injection: ' + badLang);
if(ui.renderMarkdown('') !== '') throw new Error('empty markdown should be empty');
console.log('OK');
"""
        self.run_ui_probe(probe)

    def test_ui_event_html_hover_bar_and_markdown_body(self):
        probe = r"""
const ui = globalThis.__ui;
ui.state.members = [{key:"claude:s1", platform:"claude", id:"s1", title:"群聊测试",
  role:"主控", displayRole:"主控", platformLabel:"Claude Code", push:true,
  state:"live", ack:0}];
ui.state.eventsRef = [];
const ts = 1798514188000;
const body = "**重点** 与 `inline`\n```python\nprint('<x>')\n```\n<img src=x onerror=alert(1)>";
const h = ui.eventHtml({seq:3, eventId:"evt_abc", from:"claude:s1", tsMs:ts,
  body:body, displayRole:"主控", platformLabel:"Claude Code", deliveries:[]});
if(h.indexOf('data-event-id="evt_abc"') < 0) throw new Error('missing data-event-id: ' + h);
if(h.indexOf('class="msg-hover-bar"') < 0) throw new Error('missing hover bar: ' + h);
if(!/msg-hover-bar[\s\S]*data-act="reply"[\s\S]*data-act="copy"[\s\S]*data-act="only"[\s\S]*<\/div>/.test(h)){
  throw new Error('hover bar actions/order wrong: ' + h);
}
if(h.indexOf('引用回复') < 0 || h.indexOf('复制') < 0 || h.indexOf('只看 TA') < 0){
  throw new Error('hover bar labels missing: ' + h);
}
if(h.indexOf('class="msg-body md"') < 0) throw new Error('msg-body not markdown-rendered: ' + h);
if(h.indexOf('<strong>重点</strong>') < 0) throw new Error('bold not rendered: ' + h);
if(h.indexOf('md-code-lang">python<') < 0) throw new Error('code fence not rendered: ' + h);
if(h.indexOf('&lt;x&gt;') < 0) throw new Error('code content not escaped: ' + h);
const avatarImgs = h.split("<img").length - 1;
if(avatarImgs !== 1 || h.indexOf('class="avatar-img" src="/api/platform-icon/claude"') < 0){
  throw new Error('avatar must be one local, fixed-source image: ' + h);
}
if(h.indexOf('&lt;img src=x onerror=alert(1)&gt;') < 0){
  throw new Error('untrusted image markup was not escaped: ' + h);
}
console.log('OK');
"""
        self.run_ui_probe(probe)

    def test_ui_command_palette_mention_and_reply_dom_structure(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in ('id="cmdKBtn"', '⌘K 命令', 'id="cmdKModal"',
                      'id="cmdKInput"', 'id="cmdKList"', 'id="cmdKPalette"',
                      'class="cmd-palette"', 'id="mentionPopup"',
                      'class="mention-popup', 'id="replyStrip"',
                      'id="replyCancel"', 'id="onlyFromClear"',
                      'class="msg-hover-bar"', 'data-act="reply"',
                      'data-act="copy"', 'data-act="only"'):
            self.assertIn(token, html)
        self.assertRegex(html, r'id="cmdKModal"[^>]*role="dialog"')
        self.assertLess(html.index('id="mentionPopup"'),
                        html.index('id="composerBody"'))
        self.assertLess(html.index('id="replyStrip"'),
                        html.index('id="composerBody"'))
        self.assertIsNone(re.search(r"<details[^>]*\bopen\b", html))
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)

    def test_ui_command_palette_builds_rooms_and_actions(self):
        probe = r"""
const ui = globalThis.__ui;
if(typeof ui.commandItems !== 'function' || typeof ui.filterCommandItems !== 'function'){
  throw new Error('command palette helpers not exported');
}
ui.state.rooms = [{room:"alpha", topic:"Alpha 主题", members:2, lastSeq:5},
                  {room:"beta", topic:"", members:1, lastSeq:2}];
ui.state.room = "alpha";
const items = ui.commandItems();
const titles = items.map(function(it){ return it.title; });
["切换房间: alpha", "切换房间: beta", "新建房间", "拉人入群",
 "管理当前房间", "导出当前房间 Markdown", "清空所有筛选", "刷新房间与成员目录"
].forEach(function(t){
  if(titles.indexOf(t) < 0) throw new Error('missing command ' + t + ': ' + JSON.stringify(titles));
});
const filtered = ui.filterCommandItems("新建");
if(filtered.length !== 1 || filtered[0].title !== "新建房间"){
  throw new Error('fuzzy filter failed: ' + JSON.stringify(filtered.map(function(x){return x.title;})));
}
const roomHits = ui.filterCommandItems("beta");
if(!roomHits.some(function(it){ return it.title === "切换房间: beta"; })){
  throw new Error('room fuzzy match failed: ' + JSON.stringify(roomHits.map(function(x){return x.title;})));
}
if(typeof ui.fuzzyMatch !== 'function') throw new Error('fuzzyMatch not exported');
if(!ui.fuzzyMatch("新建", "新建房间") || ui.fuzzyMatch("间房", "新建房间")){
  throw new Error('fuzzyMatch subsequence semantics wrong');
}
console.log('OK');
"""
        self.run_ui_probe(probe)

    def test_ui_mention_popup_filters_members_and_autochecks_target(self):
        probe = r"""
const ui = globalThis.__ui;
const els = globalThis.__els;
if(typeof ui.mentionQueryAt !== 'function' || typeof ui.pickMention !== 'function'){
  throw new Error('mention helpers not exported');
}
const hit = ui.mentionQueryAt("hello @cla", 10);
if(!hit || hit.query !== "cla" || hit.start !== 6) throw new Error('mentionQueryAt wrong: ' + JSON.stringify(hit));
if(ui.mentionQueryAt("hello @", 7).query !== "") throw new Error('empty query should match all');
if(ui.mentionQueryAt("email@x", 7) !== null) throw new Error('@ inside word must not trigger');
ui.state.members = [
  {key:"claude:s1", platform:"claude", id:"s1", title:"群聊测试",
   role:"主控", displayRole:"主控", platformLabel:"Claude Code", push:true,
   state:"live", ack:0},
  {key:"codex:t2", platform:"codex", id:"t2", title:"",
   role:"member", displayRole:"协作成员", platformLabel:"Codex", push:true,
   state:"idle", ack:0}
];
const ta = {value:"hello @cla", selectionStart:10, selectionEnd:10, focus:function(){},
  setSelectionRange:function(a, b){ this.selectionStart = a; this.selectionEnd = b; }};
els["composerBody"] = ta;
const pop = {innerHTML:"", classList:{add:function(){}, remove:function(){}, toggle:function(){}}};
els["mentionPopup"] = pop;
const box = {innerHTML:""};
els["composerTargets"] = box;
ui.state.composerAll = true;
ui.state.composerSelected = {};
ui.renderMentionPopup(false);
if(pop.innerHTML.indexOf("mention-item") < 0 ||
   pop.innerHTML.indexOf("Claude Code") < 0 ||
   pop.innerHTML.indexOf("role-badge") < 0 ||
   pop.innerHTML.indexOf("mention-avatar") < 0){
  throw new Error('mention popup structure missing: ' + pop.innerHTML);
}
if(pop.innerHTML.indexOf("Codex") >= 0) throw new Error('mention popup must be filtered by query: ' + pop.innerHTML);
if(ui.pickMention(0) !== true) throw new Error('pickMention failed');
if(ta.value !== "hello @Claude Code ") throw new Error('mention text not inserted: ' + JSON.stringify(ta.value));
if(ui.state.composerAll !== false || ui.state.composerSelected["claude:s1"] !== true){
  throw new Error('target checkbox state not updated: ' + JSON.stringify(ui.state.composerSelected));
}
if(!/data-member="claude:s1" checked/.test(box.innerHTML)){
  throw new Error('matching target checkbox not auto-checked: ' + box.innerHTML);
}
console.log('OK');
"""
        self.run_ui_probe(probe)

    def test_ui_unread_badges_from_polling_and_cleared_on_enter(self):
        probe = r"""
const ui = globalThis.__ui;
const els = globalThis.__els;
if(typeof ui.syncUnread !== 'function' || typeof ui.markRoomRead !== 'function' ||
   typeof ui.renderRooms !== 'function'){
  throw new Error('unread helpers not exported');
}
els["roomList"] = {innerHTML:""};
ui.state.room = "alpha";
ui.state.rooms = [{room:"alpha", topic:"", members:1, lastSeq:5},
                  {room:"beta", topic:"", members:1, lastSeq:3}];
ui.state.readSeq = {};
ui.state.unread = {};
ui.syncUnread(ui.state.rooms);
if(ui.state.unread.beta) throw new Error('first sight must baseline, not badge: ' + JSON.stringify(ui.state.unread));
ui.state.rooms[1].lastSeq = 5;
ui.syncUnread(ui.state.rooms);
if(ui.state.unread.beta !== 2) throw new Error('unread count wrong: ' + JSON.stringify(ui.state.unread));
if(ui.state.unread.alpha) throw new Error('current room must never be unread');
ui.renderRooms();
if(els.roomList.innerHTML.indexOf("unread-badge") < 0 ||
   els.roomList.innerHTML.indexOf(">2<") < 0 ||
   els.roomList.innerHTML.indexOf("has-unread") < 0){
  throw new Error('unread badge missing: ' + els.roomList.innerHTML);
}
const stored = JSON.parse(globalThis.localStorage.getItem("patchbay.roomReadSeq.v1") || "{}");
if(stored.beta !== 3) throw new Error('read seq not persisted: ' + JSON.stringify(stored));
ui.state.room = "beta";
ui.markRoomRead("beta", 5);
if(ui.state.unread.beta) throw new Error('entering room must clear unread');
if(els.roomList.innerHTML.indexOf("unread-badge") >= 0) throw new Error('badge not removed after read: ' + els.roomList.innerHTML);
const stored2 = JSON.parse(globalThis.localStorage.getItem("patchbay.roomReadSeq.v1") || "{}");
if(stored2.beta !== 5) throw new Error('read seq not updated: ' + JSON.stringify(stored2));
console.log('OK');
"""
        self.run_ui_probe(probe)

    def test_ui_only_ta_filter_and_clear_all_filters(self):
        probe = r"""
const ui = globalThis.__ui;
const els = globalThis.__els;
if(typeof ui.setOnlyFrom !== 'function' || typeof ui.clearAllFilters !== 'function'){
  throw new Error('filter helpers not exported');
}
function cls(){
  var s = new Set();
  return {add:function(c){s.add(c);}, remove:function(c){s.delete(c);},
    contains:function(c){return s.has(c);},
    toggle:function(c, v){ if(v === undefined){ if(s.has(c)) s.delete(c); else s.add(c); } else if(v) s.add(c); else s.delete(c); }};
}
els["onlyFromClear"] = {classList:cls()};
els["onlyFromName"] = {textContent:""};
els["msgSearch"] = {value:"needle"};
els["roleFilterBar"] = {innerHTML:""};
els["platFilterBar"] = {innerHTML:""};
ui.state.members = [{key:"claude:s1", platform:"claude", id:"s1", title:"群聊测试",
  role:"主控", displayRole:"主控", platformLabel:"Claude Code", push:true,
  state:"live", ack:0}];
ui.state.eventsRef = [];
ui.state.roleFilter = "";
ui.state.platFilter = "";
ui.state.msgQuery = "";
function mkMsg(from, role, plat){
  var c = new Set();
  return {getAttribute:function(n){
      return ({"data-from":from, "data-role":role, "data-plat":plat, "data-search":from})[n] || "";
    },
    classList:{toggle:function(k, v){ if(v) c.add(k); else c.delete(k); }, contains:function(k){ return c.has(k); }}};
}
const msgs = [mkMsg("claude:s1", "主控", "claude"), mkMsg("codex:t2", "协作成员", "codex")];
els["timeline"] = {querySelectorAll:function(sel){ return sel === ".msg" ? msgs : []; }};
ui.setOnlyFrom("claude:s1");
if(ui.state.onlyFrom !== "claude:s1") throw new Error('onlyFrom state wrong');
if(els.onlyFromName.textContent !== "群聊测试") throw new Error('onlyFrom chip name wrong: ' + els.onlyFromName.textContent);
if(els.onlyFromClear.classList.contains("hidden")) throw new Error('onlyFrom chip must show');
ui.applyRoleFilter();
if(msgs[0].classList.contains("filtered-out")) throw new Error('target member message must stay');
if(!msgs[1].classList.contains("filtered-out")) throw new Error('other member message must hide');
ui.state.roleFilter = "主控";
ui.state.platFilter = "claude";
ui.state.msgQuery = "needle";
ui.clearAllFilters();
if(ui.state.roleFilter !== "" || ui.state.platFilter !== "" ||
   ui.state.msgQuery !== "" || ui.state.onlyFrom !== ""){
  throw new Error('filters not cleared: ' + JSON.stringify({r:ui.state.roleFilter,p:ui.state.platFilter,q:ui.state.msgQuery,o:ui.state.onlyFrom}));
}
if(els.msgSearch.value !== "") throw new Error('msgSearch input not cleared');
if(!els.onlyFromClear.classList.contains("hidden")) throw new Error('onlyFrom chip must hide');
for(const m of msgs){ if(m.classList.contains("filtered-out")) throw new Error('clearAllFilters must restore all messages'); }
console.log('OK');
"""
        self.run_ui_probe(probe)

    def test_ui_composer_reply_to_forwarded_and_cleared(self):
        probe = r"""
(async function(){
const ui = globalThis.__ui;
const els = globalThis.__els;
function el(extra){
  var s = new Set();
  return Object.assign({value:"", checked:false, textContent:"", innerHTML:"",
    disabled:false,
    classList:{add:function(c){s.add(c);}, remove:function(c){s.delete(c);},
      toggle:function(c, v){ if(v === undefined){ if(s.has(c)) s.delete(c); else s.add(c); } else if(v) s.add(c); else s.delete(c); },
      contains:function(c){return s.has(c);}}},
    extra || {});
}
els["composerBody"] = el({value:"引用回复内容"});
els["composerLive"] = el({checked:true});
els["composerResume"] = el({checked:false});
els["composerRole"] = el({value:""});
els["composerStatus"] = el({textContent:""});
els["sendBtn"] = el({disabled:false});
els["replyStrip"] = el({});
els["replyStripText"] = el({textContent:"正在回复 #1（群聊测试）"});
["topRoom","topTopic","roomName","roomMeta","memberStrip","memberCount",
 "memberList","roomList","liveText"].forEach(function(id){ els[id] = el({}); });
const timeline = {scrollTop:0, scrollHeight:100, clientHeight:100,
  querySelector:function(){return null;}, querySelectorAll:function(){return [];},
  insertAdjacentHTML:function(pos, html){ this._html = html; }};
Object.defineProperty(timeline, "innerHTML", {get:function(){return "";}, set:function(v){}});
els["timeline"] = timeline;
ui.state.room = "demo";
ui.state.roomToken = 1;
ui.state.lastSeq = 2;
ui.state.meta = {topic:"t", maxHops:4};
ui.state.members = [{key:"claude:s1", platform:"claude", id:"s1", title:"群聊测试",
  role:"主控", displayRole:"主控", platformLabel:"Claude Code", push:true,
  state:"live", ack:0}];
ui.state.rooms = [{room:"demo", topic:"t", members:1, lastSeq:2}];
ui.state.eventsRef = [{seq:1, eventId:"evt_parent", from:"claude:s1",
  tsMs:1798514188000, body:"old", displayRole:"主控", explicitRole:"主控",
  platformLabel:"Claude Code", deliveries:[]}];
ui.state.composerAll = true;
ui.state.composerSelected = {};
ui.state.replyTo = {eventId:"evt_parent", seq:1, from:"claude:s1", name:"群聊测试"};
let captured = null;
globalThis.fetch = async function(url, opts){
  captured = {url:url, opts:opts};
  return {ok:true, status:200, json:async function(){
    return {ok:true, action:"room", status:"queued", room:"demo", seq:3,
      event:{seq:3, eventId:"evt_child", replyTo:"evt_parent", from:"user:ui",
        tsMs:1798514189000, body:"引用回复内容", displayRole:"人类指挥官",
        explicitRole:"", platformLabel:"Web 监控台", deliveries:[], to:null}};
  }};
};
await ui.sendComposerMessage();
if(!captured) throw new Error("send was not called");
const sentBody = JSON.parse(captured.opts.body);
if(sentBody.replyTo !== "evt_parent") throw new Error("replyTo not forwarded: " + JSON.stringify(sentBody));
if(ui.state.replyTo !== null) throw new Error("reply state must clear after send");
if(!els["replyStrip"].classList.contains("hidden")) throw new Error("reply strip must hide after send");
if(els["replyStripText"].textContent !== "") throw new Error("reply strip text must clear");
console.log("OK");
})().catch(function(e){ console.error(e); process.exit(1); });
"""
        self.run_ui_probe(probe)

    def test_post_send_reply_to_passthrough_and_validation(self):
        origin = "http://127.0.0.1:%d" % self.port
        before = len(self.room.read_events("demo"))
        status, data = self.post_json(
            "/api/rooms/demo/send",
            {"body": "引用回复", "to": None, "noPush": True,
             "replyTo": self.event1},
            {"Origin": origin})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        evt = data["event"]
        self.assertEqual(evt["replyTo"], self.event1)
        self.assertEqual(evt["hop"], 2)
        self.assertEqual(data["detail"]["replyTo"], self.event1)
        raw = self.room.read_events("demo")[-1]
        self.assertEqual(raw["replyTo"], self.event1)
        self.assertEqual(len(self.room.read_events("demo")), before + 1)
        after = len(self.room.read_events("demo"))
        for payload in (
                {"body": "x", "replyTo": 123},
                {"body": "x", "replyTo": ["evt_parent"]},
                {"body": "x", "replyTo": "evt_missing"}):
            status, data = self.post_json(
                "/api/rooms/demo/send", payload, {"Origin": origin})
            self.assertEqual(status, 400, (payload, data))
            self.assertEqual(data["error"], "invalid_reply_to", (payload, data))
        self.assertEqual(len(self.room.read_events("demo")), after)
        status, data = self.post_json(
            "/api/rooms/demo/send",
            {"body": "无引用", "to": None, "noPush": True, "replyTo": ""},
            {"Origin": origin})
        self.assertEqual(status, 200, data)
        self.assertIsNone(data["event"].get("replyTo"))


class CompactChatUiTests(_UICase):
    """Slack/Discord-style compact message stream (2026-12-31)."""

    def test_ui_compact_message_stream_layout_contracts(self):
        probe = r"""
const ui = globalThis.__ui;
const ts = 1798514188000;
ui.state.members = [{key:"claude:s1", platform:"claude", id:"s1", title:"群聊测试",
  role:"主控", displayRole:"主控", platformLabel:"Claude Code", push:true, state:"live", ack:0}];
ui.state.eventsRef = [];
const h = ui.eventHtml({seq:7, eventId:"evt_x", from:"claude:s1", tsMs:ts,
  body:"紧凑消息流", displayRole:"主控", platformLabel:"Claude Code",
  hop:2, maxHops:4, deliveries:[]});
if(h.indexOf('class="msg-topline"') < 0) throw new Error("missing compact topline: " + h);
if(h.indexOf('class="msg-tools"') >= 0 || h.indexOf("复制正文") >= 0 || h.indexOf("copy-btn") >= 0){
  throw new Error("legacy msg-tools/copy row must be removed: " + h);
}
const top = h.indexOf('class="msg-topline"');
const head = h.indexOf('class="msg-head"');
const meta = h.indexOf('class="msg-meta"');
const body = h.indexOf('class="msg-body md"');
if(!(top >= 0 && head > top && meta > head && body > meta)){
  throw new Error("topline/head/meta/body order wrong: " + h);
}
const metaHtml = (h.match(/<div class="msg-meta">([\s\S]*?)<\/div>/) || [])[1] || "";
if(metaHtml.indexOf("#7") >= 0 || metaHtml.indexOf("hop 2/4") >= 0){
  throw new Error("clean mode must hide sequence and hop details: " + metaHtml);
}
if(!/<span class="msg-time" title="[^"]+">\d{2}:\d{2}:\d{2}<\/span>/.test(metaHtml)){
  throw new Error("msg-time must be HH:MM:SS text with full date in title: " + metaHtml);
}
if(typeof ui.fmtClock !== "function" || !/^\d{2}:\d{2}:\d{2}$/.test(ui.fmtClock(ts))){
  throw new Error("fmtClock missing or wrong: " + (ui.fmtClock ? ui.fmtClock(ts) : "undefined"));
}
const fullTime = ui.fmtTime(ts);
if(metaHtml.indexOf('title="' + fullTime + '"') < 0) throw new Error("full date tooltip missing: " + metaHtml);
if(h.indexOf('class="msg-folds"') < 0) throw new Error("missing msg-folds wrapper: " + h);
const folds = h.slice(h.indexOf('class="msg-folds"'));
const traceAt = folds.indexOf('<details class="fold msg-trace"');
const receiptAt = folds.indexOf('<details class="fold msg-receipts">');
if(traceAt < 0 || receiptAt < 0) throw new Error("fold contracts broken: " + folds);
if(!/<summary[^>]*>▶ 执行详情<\/summary>/.test(folds)) throw new Error("trace summary not compact: " + folds);
if(folds.indexOf("执行详情：") >= 0) throw new Error("verbose trace summary remains");
if(folds.indexOf("投递回执：") >= 0) throw new Error("verbose receipt summary remains");
if(!/<summary[^>]*>▶ 投递回执<\/summary>/.test(folds)) throw new Error("receipt summary not compact: " + folds);
if(/\bopen\b/.test(folds.slice(0, 220))) throw new Error("folds must default closed");
const h1 = ui.eventHtml({seq:8, from:"claude:s1", tsMs:ts, body:"x", hop:1, maxHops:4, deliveries:[]});
if(h1.indexOf("hop 1/4") >= 0) throw new Error("hop 1 must stay hidden: " + h1);
const hu = ui.eventHtml({seq:9, from:"user:ui", tsMs:ts, body:"人类指令", displayRole:"人类指挥官", deliveries:[]});
if(hu.indexOf('data-plat="user"') < 0 || hu.indexOf('class="msg-topline"') < 0) throw new Error("user compact msg wrong: " + hu);
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_ui_compact_css_and_member_strip_tokens(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in (
                '.msg-self{align-self:flex-end;max-width:76%;background:linear-gradient(135deg, #2563eb, #4f46e5)',
                ".msg-topline{display:flex",
                ".msg-folds{display:flex;flex-wrap:wrap",
                ".msg-folds>details.fold[open]{flex:1 1 100%",
                ".member-strip{display:flex;flex-wrap:wrap;gap:5px;overflow:visible",
                ".msg-avatar{width:32px;height:32px",
                "height:22px"):
            self.assertIn(token, html, "compact chat CSS token missing: %s" % token)
        for contract in ('class="fold msg-trace"', 'class="fold msg-receipts"',
                         'class="role-badge', 'class="msg-avatar"',
                         'class="msg-head"', 'class="msg-meta"'):
            self.assertIn(contract, html)

    def test_ui_member_strip_has_no_scrollbar_and_minimal_chip_css(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        rule = re.search(r"\.member-strip\{([^}]*)\}", html)
        self.assertIsNotNone(rule, "member-strip CSS rule missing")
        body = rule.group(1)
        self.assertIn("display:flex", body)
        self.assertIn("flex-wrap:wrap", body)
        self.assertIn("overflow:visible", body)
        self.assertNotIn("overflow-x", body)
        self.assertNotIn("scrollbar-width", body)
        self.assertNotIn("::-webkit-scrollbar", body)
        for token in (
                ".member-strip .chip{",
                ".chip-dot{width:7px;height:7px",
                ".chip-dot.online{background:var(--ok)",
                ".chip-dot.busy{background:var(--warn)",
                ".chip-dot.offline{background:var(--dim)",
                ".member-card.member-card-focus{"):
            self.assertIn(token, html, "member strip CSS token missing: %s" % token)
        self.assertIn('$("memberStrip").addEventListener("click"', html)

    def test_ui_member_strip_chips_are_single_layer_and_focus_member_card(self):
        probe = r"""
const ui = globalThis.__ui;
const els = globalThis.__els;
els["memberStrip"] = {innerHTML:""};
ui.state.members = [
  {key:"claude:s-full-123456", platform:"claude", id:"s-full-123456",
   title:"完整的 Claude 长会话标题", displayRole:"主控", role:"主控",
   platformLabel:"Claude Code", push:true, state:"live", ack:0},
  {key:"codex:c2", platform:"codex", id:"c2", title:"Codex 标题",
   displayRole:"开发执行", role:"开发执行", state:"busy", ack:0},
  {key:"agy:a3", platform:"agy", id:"a3", title:"Antigravity 标题",
   role:"member", state:"idle", push:true, ack:0},
  {key:"workbuddy:w4", platform:"workbuddy", id:"w4", title:"WorkBuddy 标题",
   displayRole:"测试验收", role:"测试验收", state:"offline", ack:0},
  {key:"zcode:z5", platform:"zcode", id:"z5", title:"ZCode 标题",
   displayRole:"架构师", role:"架构师", state:"live", ack:0}
];
if(typeof ui.updateMemberStrip !== "function") throw new Error("updateMemberStrip not exported");
ui.updateMemberStrip();
const html = els["memberStrip"].innerHTML;
if((html.match(/<button type="button" class="chip"/g) || []).length !== 5) throw new Error("expected 5 chip buttons: " + html);
if(html.indexOf('class="role-badge') >= 0 || html.indexOf('class="badge') >= 0 || html.indexOf('badge b-') >= 0){
  throw new Error("chips must not nest role-badge or badge: " + html);
}
["Antigravity","Claude","Codex","WorkBuddy","ZCode"].forEach(function(label){
  if(html.indexOf(">" + label + "</span>") < 0) throw new Error("platform label missing: " + label + " / " + html);
});
["plat-claude","plat-codex","plat-agy","plat-workbuddy","plat-zcode"].forEach(function(cls){
  if(html.indexOf(cls) < 0) throw new Error("platform color class missing: " + cls);
});
if((html.match(/class="chip-dot online"/g) || []).length !== 2) throw new Error("online dot count wrong: " + html);
if((html.match(/class="chip-dot busy"/g) || []).length !== 1) throw new Error("busy dot count wrong: " + html);
if((html.match(/class="chip-dot offline"/g) || []).length !== 2) throw new Error("offline dot count wrong: " + html);
if((html.match(/class="chip-dot/g) || []).length !== 5) throw new Error("every chip needs exactly one dot: " + html);
["· 主控","· 开发执行","· 协作","· 测试验收","· 架构师"].forEach(function(roleText){
  if(html.indexOf(roleText) < 0) throw new Error("role text missing: " + roleText + " / " + html);
});
if(html.indexOf('title="完整的 Claude 长会话标题 · s-full-123456"') < 0) throw new Error("full title + id tooltip missing: " + html);
if(html.indexOf('data-member="claude:s-full-123456"') < 0) throw new Error("chip missing data-member: " + html);

__classes.add("collapsed");
let scrolled = null;
const card = {
  classList:{added:[],add:function(c){this.added.push(c);},remove:function(){},contains:function(){return false;}},
  scrollIntoView:function(opts){scrolled = opts;}
};
globalThis.document.querySelector = function(sel){
  return sel === '.member-card[data-member="claude:s-full-123456"]' ? card : null;
};
if(typeof ui.focusMemberCard !== "function") throw new Error("focusMemberCard not exported");
ui.focusMemberCard("claude:s-full-123456");
if(__classes.has("collapsed")) throw new Error("right panel stayed collapsed");
if(!scrolled || scrolled.block !== "center") throw new Error("member card not scrolled into view");
if(card.classList.added.indexOf("member-card-focus") < 0) throw new Error("member card not highlighted");
console.log("OK");
"""
        self.run_ui_probe(probe)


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

    def test_room_ui_cli_passes_live_pusher_to_server(self):
        hcb = support.load("hcb")
        args = hcb.build_parser().parse_args(
            ["room", "ui", "demo", "--no-open"])
        room_mod = mock.Mock()
        room_mod.read_meta.return_value = {"room": "demo"}
        fake_ui = mock.Mock()
        fake_ui.DEFAULT_HOST = "127.0.0.1"
        with mock.patch.object(hcb, "_load_native_room_ui",
                               return_value=fake_ui):
            code = hcb._room_ui(room_mod, args)
        self.assertEqual(code, 0)
        self.assertIs(fake_ui.serve.call_args.kwargs.get("pusher"),
                      hcb._room_pusher)

    def test_source_never_mentions_forbidden_sources(self):
        with open(os.path.join(ROOT, "native", "room_ui.py"),
                  encoding="utf-8") as fh:
            source = fh.read().lower()
        for forbidden in ("opencode.db", "auth.json", "web-auth-secret",
                          ".key", "ticket"):
            self.assertNotIn(forbidden, source)


class GovernanceApiTests(_UICase):
    def _origin(self):
        return "http://127.0.0.1:%d" % self.port

    def test_catalog_endpoint_is_read_only_and_whitelisted(self):
        secret_catalog = {
            "codex:t1": {
                "key": "codex:t1", "platform": "codex", "id": "t1",
                "title": "Codex 会话", "cwd": "C:/work/codex",
                "state": "idle", "model": "gpt-5.4", "status": "running",
                "entrypoint": "desktop", "apiKey": "SECRET",
                "token": "tok", "activeInWindow": True,
            },
            "claude:c1": {
                "title": "Claude 会话", "cwd": "C:/work/claude",
                "status": "running", "state": "live",
                "entrypoint": "claude-desktop", "lastActivity": "now",
                "secret": "nope",
            },
        }
        with mock.patch.object(self.ui, "refresh_catalog_sync",
                               return_value=secret_catalog) as refresh:
            status, data = self.get_json("/api/catalog?refresh=1")
        self.assertEqual(status, 200)
        self.assertTrue(refresh.called)
        sessions = data["sessions"]
        self.assertEqual(len(sessions), 2)
        allowed = {"key", "platform", "platformLabel", "id", "title",
                   "cwd", "state", "model"}
        for item in sessions:
            self.assertEqual(set(item.keys()), allowed)
        by_key = {item["key"]: item for item in sessions}
        self.assertEqual(by_key["claude:c1"]["platformLabel"],
                         "Claude Desktop")
        self.assertEqual(by_key["codex:t1"]["platformLabel"], "Codex")
        self.assertEqual(by_key["codex:t1"]["model"], "gpt-5.4")
        raw = json.dumps(data, ensure_ascii=False)
        for forbidden in ("SECRET", "apiKey", "token", "entrypoint",
                          "lastActivity", "activeInWindow", "secret"):
            self.assertNotIn(forbidden, raw)
        for item in sessions:
            self.assertNotIn("status", item)
            self.assertNotIn("secret", item)
        # The default path reads the cached catalog.
        status, data = self.get_json("/api/catalog")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["sessions"]), 2)

    def test_create_room_endpoint(self):
        origin = self._origin()
        payload = {
            "room": "team", "topic": "协作房间", "maxHops": 5,
            "members": [
                {"key": "codex:t1", "platform": "codex", "id": "t1",
                 "model": "gpt-5.4", "role": "执行",
                 "permissions": {"accessLevel": "admin"}},
                {"platform": "claude", "id": "c1", "push": False,
                 "role": "观察"},
            ],
        }
        status, data = self.post_json("/api/rooms", payload,
                                      {"Origin": origin})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        self.assertEqual(data["action"], "room")
        self.assertEqual(data["room"], "team")
        meta = data["meta"]
        self.assertEqual(meta["topic"], "协作房间")
        self.assertEqual(meta["maxHops"], 5)
        by_key = {m["key"]: m for m in meta["members"]}
        self.assertEqual(by_key["codex:t1"]["model"], "gpt-5.4")
        self.assertTrue(by_key["codex:t1"]["permissions"]["allowResume"])
        self.assertFalse(by_key["claude:c1"]["push"])
        self.assertEqual(by_key["claude:c1"]["permissions"],
                         self.room.DEFAULT_PERMISSIONS)
        status, detail = self.get_json("/api/rooms/team")
        self.assertEqual(status, 200)
        members = {m["key"]: m for m in detail["members"]}
        self.assertEqual(members["codex:t1"]["model"], "gpt-5.4")
        self.assertEqual(members["codex:t1"]["permissions"]["accessLevel"],
                         "admin")
        self.assertEqual(members["claude:c1"]["permissions"]["accessLevel"],
                         "member")

        status, _ = self.post_json("/api/rooms", {"room": "x"},
                                   {"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        bad_payloads = (
            {"room": "../evil"},
            {"room": "bad", "maxHops": 0},
            {"room": "bad", "maxHops": "many"},
            {"room": "bad", "topic": 123},
            {"room": "bad", "members": "codex:t1"},
            {"room": "bad", "members": [{"platform": "codex"}]},
            {"room": "bad", "members": [{"platform": "codex", "id": "t1",
                                         "model": "x" * 81}]},
            {"room": "bad", "members": [{"platform": "codex", "id": "t1",
                                         "permissions": "admin"}]},
        )
        for bad in bad_payloads:
            with self.subTest(bad=bad):
                status, data = self.post_json("/api/rooms", bad,
                                              {"Origin": origin})
                self.assertEqual(status, 400, (bad, data))

    def test_room_config_endpoint(self):
        self.room.create_room("team", topic="old", max_hops=3)
        origin = self._origin()
        status, data = self.post_json(
            "/api/rooms/team/config",
            {"topic": "new topic", "maxHops": 7}, {"Origin": origin})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["meta"]["topic"], "new topic")
        self.assertEqual(data["meta"]["maxHops"], 7)
        meta = self.room.read_meta("team")
        self.assertEqual(meta["topic"], "new topic")
        self.assertEqual(meta["maxHops"], 7)
        status, _ = self.post_json(
            "/api/rooms/team/config", {"topic": "x"},
            {"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        status, _ = self.post_json(
            "/api/rooms/missing/config", {"topic": "x"},
            {"Origin": origin})
        self.assertEqual(status, 404)
        status, _ = self.post_json(
            "/api/rooms/..%2fevil/config", {"topic": "x"},
            {"Origin": origin})
        self.assertIn(status, (400, 403, 404))
        for bad in ({"topic": 123}, {"maxHops": 0}, {"maxHops": "x"}, {}):
            with self.subTest(bad=bad):
                status, data = self.post_json(
                    "/api/rooms/team/config", bad, {"Origin": origin})
                self.assertEqual(status, 400, (bad, data))
        self.assertEqual(self.room.read_meta("team")["topic"], "new topic")

    def test_room_delete_endpoint(self):
        self.room.create_room("doomed")
        origin = self._origin()
        room_dir = os.path.join(self.home, "rooms", "doomed")
        status, data = self.post_json(
            "/api/rooms/doomed/delete", {"confirm": "wrong"},
            {"Origin": origin})
        self.assertEqual(status, 400, data)
        self.assertTrue(os.path.isdir(room_dir))
        status, _ = self.post_json(
            "/api/rooms/doomed/delete", {"confirm": "doomed"},
            {"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertTrue(os.path.isdir(room_dir))
        status, data = self.post_json(
            "/api/rooms/doomed/delete", {"confirm": "doomed"},
            {"Origin": origin})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        self.assertEqual(data["status"], "deleted")
        self.assertFalse(os.path.exists(room_dir))
        status, _ = self.post_json(
            "/api/rooms/doomed/delete", {"confirm": "doomed"},
            {"Origin": origin})
        self.assertEqual(status, 404)
        status, _ = self.post_json(
            "/api/rooms/..%2fevil/delete", {"confirm": "../evil"},
            {"Origin": origin})
        self.assertIn(status, (400, 403, 404))

    def test_members_add_and_remove_endpoints(self):
        self.room.create_room("team")
        origin = self._origin()
        status, data = self.post_json(
            "/api/rooms/team/members",
            {"action": "add",
             "members": [
                 {"key": "codex:t1", "platform": "codex", "id": "t1"},
                 {"platform": "claude", "id": "c1", "role": "审查"},
             ],
             "role": "执行", "permissions": {"accessLevel": "observer"}},
            {"Origin": origin})
        self.assertEqual(status, 200, data)
        meta = self.room.read_meta("team")
        by_key = {m["key"]: m for m in meta["members"]}
        self.assertEqual(set(by_key), {"codex:t1", "claude:c1"})
        self.assertEqual(by_key["codex:t1"]["role"], "执行")
        self.assertEqual(by_key["claude:c1"]["role"], "审查")
        self.assertEqual(by_key["codex:t1"]["permissions"]["accessLevel"],
                         "observer")
        self.assertFalse(by_key["codex:t1"]["permissions"]["canSend"])
        status, data = self.post_json(
            "/api/rooms/team/members",
            {"action": "add", "member": "codex:t2", "model": "gpt-5.4",
             "push": False},
            {"Origin": origin})
        self.assertEqual(status, 200, data)
        meta = self.room.read_meta("team")
        by_key = {m["key"]: m for m in meta["members"]}
        self.assertEqual(by_key["codex:t2"]["model"], "gpt-5.4")
        self.assertFalse(by_key["codex:t2"]["push"])
        status, data = self.post_json(
            "/api/rooms/team/members",
            {"action": "remove", "member": "codex:t2"},
            {"Origin": origin})
        self.assertEqual(status, 200, data)
        self.assertEqual([m["key"] for m in
                          self.room.read_meta("team")["members"]],
                         ["codex:t1", "claude:c1"])
        status, data = self.post_json(
            "/api/rooms/team/members",
            {"action": "remove", "member": "codex:nope"},
            {"Origin": origin})
        self.assertIn(status, (403, 404))
        status, _ = self.post_json(
            "/api/rooms/team/members", {"action": "add", "member": "codex:t3"},
            {"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        status, _ = self.post_json(
            "/api/rooms/missing/members", {"action": "add", "member": "codex:t3"},
            {"Origin": origin})
        self.assertEqual(status, 404)
        for bad in ({"action": "kick", "member": "codex:t1"},
                    {"action": "add"},
                    {"action": "add", "members": []},
                    {"action": "add", "member": "bad"},
                    {"action": "add", "member": "codex:t3",
                     "permissions": {"accessLevel": "god"}},
                    {"action": "add", "member": "codex:t3", "push": "no"}):
            with self.subTest(bad=bad):
                status, data = self.post_json(
                    "/api/rooms/team/members", bad, {"Origin": origin})
                self.assertEqual(status, 400, (bad, data))

    def test_member_config_endpoint_and_compat(self):
        self.room.create_room("team", members=[
            {"platform": "claude", "id": "c1"},
        ])
        status, detail = self.get_json("/api/rooms/team")
        self.assertEqual(detail["members"][0]["reasoningEffort"], "")
        origin = self._origin()
        status, data = self.post_json(
            "/api/rooms/team/member-config",
            {"member": "claude:c1", "role": "首相", "model": "gpt-5.4",
             "reasoningEffort": "high",
             "push": False, "permissions": {"accessLevel": "observer"}},
            {"Origin": origin})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["member"], "claude:c1")
        self.assertEqual(data["role"], "首相")
        self.assertEqual(data["model"], "gpt-5.4")
        self.assertEqual(data["reasoningEffort"], "high")
        self.assertEqual(data["memberConfig"]["reasoningEffort"], "high")
        self.assertEqual(data["detail"]["reasoningEffort"], "high")
        self.assertFalse(data["push"])
        self.assertEqual(data["permissions"]["accessLevel"], "observer")
        self.assertFalse(data["permissions"]["canSend"])
        persisted = self.room.read_meta("team")["members"][0]
        self.assertEqual(persisted["role"], "首相")
        self.assertEqual(persisted["model"], "gpt-5.4")
        self.assertEqual(persisted["reasoningEffort"], "high")
        self.assertFalse(persisted["push"])
        self.assertEqual(persisted["permissions"]["accessLevel"], "observer")
        status, detail = self.get_json("/api/rooms/team")
        member = detail["members"][0]
        self.assertEqual(member["model"], "gpt-5.4")
        self.assertEqual(member["reasoningEffort"], "high")
        self.assertEqual(member["permissions"]["accessLevel"], "observer")
        status, data = self.post_json(
            "/api/rooms/team/member-config",
            {"member": "claude:c1", "model": "", "reasoningEffort": ""},
            {"Origin": origin})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["model"], "")
        self.assertEqual(data["reasoningEffort"], "")
        persisted = self.room.read_meta("team")["members"][0]
        self.assertEqual(persisted["reasoningEffort"], "")
        status, detail = self.get_json("/api/rooms/team")
        self.assertEqual(detail["members"][0]["reasoningEffort"], "")
        status, data = self.post_json(
            "/api/rooms/team/member-role",
            {"member": "claude:c1", "role": "主控"}, {"Origin": origin})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["role"], "主控")
        status, _ = self.post_json(
            "/api/rooms/team/member-config",
            {"member": "claude:c1", "role": "主控"},
            {"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        status, _ = self.post_json(
            "/api/rooms/team/member-config",
            {"member": "claude:nope", "role": "主控"}, {"Origin": origin})
        self.assertEqual(status, 403)
        status, _ = self.post_json(
            "/api/rooms/missing/member-config",
            {"member": "claude:c1", "role": "主控"}, {"Origin": origin})
        self.assertEqual(status, 404)
        for bad in (
                {"member": "claude:c1", "role": ""},
                {"member": "claude:c1", "role": "超" * 41},
                {"member": "claude:c1", "model": "x" * 81},
                {"member": "claude:c1", "model": 123},
                {"member": "claude:c1", "reasoningEffort": "ultra"},
                {"member": "claude:c1", "reasoningEffort": "HIGH"},
                {"member": "claude:c1", "reasoningEffort": 3},
                {"member": "claude:c1", "push": "false"},
                {"member": "claude:c1", "permissions": "observer"},
                {"member": "claude:c1",
                 "permissions": {"accessLevel": "god"}},
                {"member": "claude:c1", "permissions": {"canSend": 1}}):
            with self.subTest(bad=bad):
                status, data = self.post_json(
                    "/api/rooms/team/member-config", bad,
                    {"Origin": origin})
                self.assertEqual(status, 400, (bad, data))

    def test_ui_has_governance_controls(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in (
                'id="newRoomBtn"', "+ 新建房间", 'id="manageRoomBtn"',
                "⚙️ 管理房间", 'id="addMemberBtn"', "+ 拉人入群",
                "⚙️ 配置", "设角色", "保存配置", "移出房间", "权限治理",
                "允许发言", "允许全员广播", "允许实时推送",
                "允许自动冷唤醒", "客户端默认",
                "Codex 冷唤醒实效，其余桌面工具以客户端当前模型为准",
                "/api/catalog", "member-config", "newRoomModal",
                "roomConfigModal", "addMemberModal", "deleteRoomConfirm",
                "data-close"):
            self.assertIn(token, html)
        self.assertIsNone(re.search(r"<details[^>]*\bopen\b", html))
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        probe = r"""
const ui = globalThis.__ui;
const obs = ui.memberPermissions({permissions:{accessLevel:"observer"}});
if(obs.canSend !== false || obs.canMentionAll !== false ||
   obs.allowResume !== false) throw new Error("observer preset wrong: " + JSON.stringify(obs));
const adm = ui.permBadgeHtml({permissions:{accessLevel:"admin"}});
if(adm.indexOf("主控") < 0) throw new Error("admin badge missing: " + adm);
const ro = ui.permBadgeHtml({permissions:{accessLevel:"observer"}});
if(ro.indexOf("只读") < 0) throw new Error("observer badge missing: " + ro);
if(ui.modelLabel({model:"gpt-5.4"}) !== "🧠 gpt-5.4"){
  throw new Error("model label wrong: " + ui.modelLabel({model:"gpt-5.4"}));
}
if(ui.modelLabel({configuredModel:"", model:""}) !== "🧠 客户端默认"){
  throw new Error("default model label wrong");
}
const item = ui.catalogItemHtml({key:"codex:t1", platform:"codex",
  platformLabel:"Codex", id:"t1", title:"任务", cwd:"C:/w",
  state:"idle", model:"gpt-5.4"}, {"codex:t1":true}, "new");
if(item.indexOf("checked") < 0 || item.indexOf("任务") < 0 ||
   item.indexOf("gpt-5.4") < 0) throw new Error("catalog item wrong: " + item);
console.log("OK");
"""
        self.run_ui_probe(probe)


class ModelDiscoveryTests(unittest.TestCase):
    """Read-only local model discovery backed by /api/models."""

    def setUp(self):
        self.ui = support.load("room_ui")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.codex = os.path.join(self.root, "codex", "config.toml")
        self.codex_cache = os.path.join(
            self.root, "codex", "models_cache.json")
        self.codex_sessions = os.path.join(self.root, "codex", "sessions")
        self.claude = os.path.join(self.root, "claude", "settings.json")
        self.claude_projects = os.path.join(
            self.root, "claude", "projects")
        self.agy_state = os.path.join(
            self.root, "agy", "antigravity_state.pbtxt")
        self.agy_brain = os.path.join(self.root, "agy", "brain")
        self.zcode = os.path.join(self.root, "zcode", "cli", "db", "db.sqlite")
        for attr, val in (("CODEX_CONFIG_PATH", self.codex),
                          ("CODEX_MODELS_CACHE_PATH", self.codex_cache),
                          ("CODEX_SESSIONS_DIR", self.codex_sessions),
                          ("CLAUDE_SETTINGS_PATH", self.claude),
                          ("CLAUDE_PROJECTS_DIR", self.claude_projects),
                          ("AGY_STATE_PATH", self.agy_state),
                          ("AGY_BRAIN_DIR", self.agy_brain),
                          ("ZCODE_DB_PATH", self.zcode)):
            patcher = mock.patch.object(self.ui, attr, val)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def _write_zcode(self, rows):
        os.makedirs(os.path.dirname(self.zcode), exist_ok=True)
        con = sqlite3.connect(self.zcode)
        try:
            con.execute(
                "CREATE TABLE message (id TEXT, session_id TEXT, data TEXT, "
                "time_created INTEGER)")
            for idx, (data, ts) in enumerate(rows):
                con.execute(
                    "INSERT INTO message VALUES (?,?,?,?)",
                    ("m%d" % idx, "s1", data, ts))
            con.commit()
        finally:
            con.close()

    def test_discover_models_merges_catalog_and_read_only_local_configs(self):
        self._write(self.codex,
                    'model = "gpt-5.4"\n# model = "commented-model"\n'
                    '[profiles.fast]\nmodel = "gpt-5.3-codex"\n')
        self._write(self.claude, json.dumps({
            "model": "claude-opus-4-6",
            "env": {"ANTHROPIC_TOKEN": "must-not-leak-secret",
                    "model": "nested-must-not-appear"}}))
        self._write_zcode([
            (json.dumps({"role": "assistant", "modelID": "glm-5"}), 2000),
            (json.dumps({"role": "assistant", "model": {"id": "glm-4.6"}}), 1000),
            ("not-json", 1500),
        ])
        catalog = {
            "codex:t1": {"platform": "codex", "model": "gpt-5.4"},
            "codex:t2": {"platform": "codex", "model": "gpt-5.4"},
            "codex:t3": {"platform": "codex", "model": "  "},
            "claude:c1": {"platform": "claude", "model": "claude-sonnet-4-6"},
            "workbuddy:w1": {"platform": "workbuddy", "model": "glm-5"},
        }
        with mock.patch.object(self.ui, "get_catalog", return_value=catalog):
            res = self.ui.discover_models()
        self.assertEqual(set(res["byPlatform"]["codex"]),
                         {"gpt-5.4", "gpt-5.3-codex"})
        self.assertEqual(len(res["byPlatform"]["codex"]), 2)
        self.assertEqual(set(res["byPlatform"]["claude"]),
                         {"claude-opus-4-6", "claude-sonnet-4-6"})
        self.assertEqual(res["byPlatform"]["workbuddy"], ["glm-5"])
        self.assertIn("glm-5", res["byPlatform"]["zcode"])
        self.assertIn("glm-4.6", res["byPlatform"]["zcode"])
        self.assertEqual(set(res["all"]), {
            "gpt-5.4", "gpt-5.3-codex", "claude-opus-4-6",
            "claude-sonnet-4-6", "glm-5", "glm-4.6"})
        dumped = json.dumps(res, ensure_ascii=False)
        self.assertNotIn("commented-model", dumped)
        self.assertNotIn("must-not-leak-secret", dumped)
        self.assertNotIn("nested-must-not-appear", dumped)

    def test_discover_models_degrades_silently_when_sources_fail(self):
        self._write(self.codex, "not valid toml [[[ model = ???\n")
        self._write(self.claude, "{broken json")
        self._write(self.codex_cache, "{broken cache json")
        self._write(os.path.join(
            self.codex_sessions, "2026", "rollout-2026-12-31-bad.jsonl"),
            "{broken rollout\n")
        self._write(os.path.join(self.claude_projects, "p", "bad.jsonl"),
                    "{broken transcript\n")
        self._write(self.agy_state, "garbage ::: [[[")
        self._write(os.path.join(
            self.agy_brain, "s1", ".system_generated", "logs",
            "transcript.jsonl"), "{broken agy\n")
        os.makedirs(os.path.dirname(self.zcode), exist_ok=True)
        with open(self.zcode, "wb") as fh:
            fh.write(b"not a sqlite database")
        with mock.patch.object(self.ui, "get_catalog",
                               side_effect=RuntimeError("boom")):
            res = self.ui.discover_models()
        self.assertEqual(res, {"byPlatform": {}, "all": []})

    def test_codex_models_cache_collects_slugs_and_model_ids_only(self):
        self._write(self.codex_cache, json.dumps({
            "client_version": "0.140.0",
            "models": [
                {"slug": "gpt-6.1-terra",
                 "display_name": "GPT-6.1 Terra",
                 "service_tiers": [{"id": "priority"}],
                 "api_key": "must-not-leak-cache-key"},
                {"slug": "gpt-6.1-sol", "id": "gpt-6.1-sol",
                 "token": "must-not-leak-cache-token"},
                {"id": "gpt-6-astra"},
                {"slug": "gpt-6.1-terra"},
                {"slug": "MODEL_PLACEHOLDER_M999"},
            ]}))
        res = self.ui.discover_models(catalog={})
        self.assertEqual(set(res["byPlatform"]["codex"]),
                         {"gpt-6.1-terra", "gpt-6.1-sol", "gpt-6-astra"})
        self.assertNotIn("priority", res["byPlatform"]["codex"])
        dumped = json.dumps(res, ensure_ascii=False)
        self.assertNotIn("must-not-leak-cache", dumped)
        self.assertNotIn("MODEL_PLACEHOLDER", dumped)

    def test_codex_recent_rollouts_collect_turn_model_fields(self):
        self._write(os.path.join(
            self.codex_sessions, "2026", "12", "31",
            "rollout-2026-12-31-a.jsonl"),
            "\n".join([
                json.dumps({"type": "session_meta",
                            "payload": {"api_key": "must-not-leak-rollout"}}),
                json.dumps({"type": "turn_context", "payload": {
                    "model": "gpt-6.3-astra",
                    "thread_settings": {"model": "gpt-6.1-sol"}}}),
                json.dumps({"payload": {"state": {
                    "collaboration_mode": {"model": "gpt-6-luna"}}}}),
                json.dumps({"payload": {"base_instructions": {
                    "provenance": {"model": "must-not-leak-provenance"}}}}),
                "not-json",
            ]) + "\n")
        self._write(os.path.join(
            self.codex_sessions, "2026", "12", "31", "notes.jsonl"),
            json.dumps({"payload": {"model": "must-not-leak-non-rollout"}}) + "\n")
        res = self.ui.discover_models(catalog={})
        codex = set(res["byPlatform"]["codex"])
        self.assertEqual(codex, {"gpt-6.3-astra", "gpt-6.1-sol", "gpt-6-luna"})
        dumped = json.dumps(res, ensure_ascii=False)
        for secret in ("must-not-leak-rollout", "must-not-leak-provenance",
                       "must-not-leak-non-rollout"):
            self.assertNotIn(secret, dumped)

    def test_claude_recent_project_transcripts_collect_message_models(self):
        self._write(os.path.join(self.claude_projects, "proj-a", "s1.jsonl"),
                    "\n".join([
                        json.dumps({"type": "assistant", "message": {
                            "model": "claude-opus-5-5-low",
                            "content": "must-not-leak-conversation"}}),
                        json.dumps({"message": {"model": "<synthetic>"}}),
                        json.dumps({"params": {"model": "params-ignored"}}),
                        json.dumps({"type": "user", "api_key": "must-not-leak"}),
                        "not-json",
                    ]) + "\n")
        self._write(os.path.join(self.claude_projects, "proj-b", "s2.jsonl"),
                    json.dumps({"type": "assistant", "message": {
                        "model": "claude-sonnet-5-5-low"}}) + "\n")
        res = self.ui.discover_models(catalog={})
        claude = set(res["byPlatform"]["claude"])
        self.assertEqual(claude, {"claude-opus-5-5-low",
                                  "claude-sonnet-5-5-low"})
        dumped = json.dumps(res, ensure_ascii=False)
        for leaked in ("synthetic", "params-ignored", "must-not-leak"):
            self.assertNotIn(leaked, dumped)

    def test_claude_transcript_tail_handles_large_files(self):
        path = os.path.join(self.claude_projects, "big", "s.jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("x" * 400000 + "\n")
            fh.write(json.dumps({"message": {"model": "claude-haiku-5-5"}}) + "\n")
        res = self.ui.discover_models(catalog={})
        self.assertIn("claude-haiku-5-5", res["byPlatform"]["claude"])

    def test_agy_state_and_brain_transcripts_collect_real_models(self):
        self._write(self.agy_state,
                    'last_selected_agent_model: "gemini-4-hydrogen-high"\n'
                    'api_key: "must-not-leak-agy-state"\n'
                    'product_skin: "default"\n')
        self._write(os.path.join(
            self.agy_brain, "s1", ".system_generated", "logs",
            "transcript.jsonl"),
            "\n".join([
                json.dumps({"type": "PLANNER_RESPONSE",
                            "model": "gemini-4-neon-low",
                            "content": "must-not-leak-agy-transcript"}),
                json.dumps({"type": "PLANNER_RESPONSE",
                            "model": "gemini-4-neon-low"}),
                json.dumps({"type": "USER_INPUT", "content": "hello"}),
                json.dumps({"type": "PLANNER_RESPONSE",
                            "model": "MODEL_PLACEHOLDER_M438"}),
            ]) + "\n")
        self._write(os.path.join(
            self.agy_brain, "s2", ".system_generated", "logs",
            "transcript.jsonl"),
            json.dumps({"type": "PLANNER_RESPONSE",
                        "model": "claude-sonnet-5-5-low"}) + "\n")
        res = self.ui.discover_models(catalog={})
        agy = set(res["byPlatform"]["agy"])
        self.assertEqual(agy, {"gemini-4-hydrogen-high",
                               "gemini-4-neon-low",
                               "claude-sonnet-5-5-low"})
        dumped = json.dumps(res, ensure_ascii=False)
        for leaked in ("must-not-leak", "MODEL_PLACEHOLDER"):
            self.assertNotIn(leaked, dumped)

    def test_agy_placeholder_state_model_is_ignored(self):
        self._write(self.agy_state,
                    'last_selected_agent_model: "MODEL_PLACEHOLDER_M534"\n')
        res = self.ui.discover_models(catalog={})
        self.assertNotIn("agy", res["byPlatform"])


class ModelDiscoveryApiTests(_UICase):
    def test_api_models_returns_platform_groups_and_all(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        codex = os.path.join(tmp.name, "config.toml")
        codex_cache = os.path.join(tmp.name, "models_cache.json")
        codex_sessions = os.path.join(tmp.name, "sessions")
        claude = os.path.join(tmp.name, "settings.json")
        claude_projects = os.path.join(tmp.name, "projects")
        agy_state = os.path.join(tmp.name, "state.pbtxt")
        agy_brain = os.path.join(tmp.name, "brain")
        zcode = os.path.join(tmp.name, "db.sqlite")
        with open(codex, "w", encoding="utf-8") as fh:
            fh.write('model = "gpt-5.4"\n')
        with open(codex_cache, "w", encoding="utf-8") as fh:
            json.dump({"models": [{"slug": "gpt-6.1-terra"}]}, fh)
        with open(claude, "w", encoding="utf-8") as fh:
            fh.write('{"model":"claude-opus-4-6"}\n')
        agy_log = os.path.join(
            agy_brain, "s1", ".system_generated", "logs", "transcript.jsonl")
        os.makedirs(os.path.dirname(agy_log), exist_ok=True)
        with open(agy_log, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "PLANNER_RESPONSE",
                                 "model": "gemini-4-neon-low"}) + "\n")
        with mock.patch.object(self.ui, "CODEX_CONFIG_PATH", codex), \
                mock.patch.object(self.ui, "CODEX_MODELS_CACHE_PATH",
                                  codex_cache), \
                mock.patch.object(self.ui, "CODEX_SESSIONS_DIR",
                                  codex_sessions), \
                mock.patch.object(self.ui, "CLAUDE_SETTINGS_PATH", claude), \
                mock.patch.object(self.ui, "CLAUDE_PROJECTS_DIR",
                                  claude_projects), \
                mock.patch.object(self.ui, "AGY_STATE_PATH", agy_state), \
                mock.patch.object(self.ui, "AGY_BRAIN_DIR", agy_brain), \
                mock.patch.object(self.ui, "ZCODE_DB_PATH", zcode), \
                mock.patch.object(self.ui, "get_catalog", return_value={
                    "codex:t1": {"platform": "codex", "model": "gpt-5.3-codex"}}):
            status, data = self.get_json("/api/models")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertIsInstance(data["byPlatform"], dict)
        self.assertEqual(data["byPlatform"]["codex"],
                         ["gpt-5.3-codex", "gpt-5.4", "gpt-6.1-terra"])
        self.assertEqual(data["byPlatform"]["claude"], ["claude-opus-4-6"])
        self.assertEqual(data["byPlatform"]["agy"], ["gemini-4-neon-low"])
        self.assertIn("gpt-5.4", data["all"])
        self.assertIn("gpt-6.1-terra", data["all"])
        self.assertIn("claude-opus-4-6", data["all"])
        self.assertIn("gemini-4-neon-low", data["all"])


class AvatarApiTests(_UICase):
    @staticmethod
    def _png(width=2, height=2):
        def chunk(kind, data):
            body = kind + data
            return struct.pack(">I", len(data)) + body + struct.pack(
                ">I", zlib.crc32(body) & 0xffffffff)
        rows = (b"\x00" + b"\x18\x60\xa0" * width) * height
        header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        return (bytes.fromhex("89504e470d0a1a0a") + chunk(b"IHDR", header)
                + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))

    def test_platform_icon_route_prefers_png_and_keeps_svg_fallbacks(self):
        wb_platform = next(
            key for key, label in self.ui.PLATFORM_LABELS.items()
            if label == "WorkBuddy")
        official_png_platforms = (
            "agy", "claude", "codex", wb_platform, "zcode", "minimax",
            "opencode",
        )
        for platform in official_png_platforms:
            with self.subTest(platform=platform):
                status, content_type, body = self.get_bytes(
                    "/api/platform-icon/" + platform)
                self.assertEqual(status, 200)
                self.assertEqual(content_type, "image/png")
                self.assertTrue(body.startswith(b"\x89PNG\r\n\x1a\n"))

        svg_fallback_platforms = ("dsh", "stepcode", "pi", "user", "unknown")
        for platform in svg_fallback_platforms:
            with self.subTest(platform=platform):
                status, content_type, body = self.get_bytes(
                    "/api/platform-icon/" + platform)
                self.assertEqual(status, 200)
                self.assertEqual(content_type, "image/svg+xml; charset=utf-8")
                self.assertIn(b"<svg", body)
                self.assertNotIn(b"<script", body)
                self.assertNotIn(b"<image", body)
                self.assertNotIn(b"href=", body)

        status, _ = self.get("/api/platform-icon/not-a-platform")
        self.assertEqual(status, 404)

    def test_missing_or_invalid_png_uses_svg_fallback(self):
        icons = self.ui.icons_module()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(icons, "_ICON_ASSET_DIR", directory):
                for content in (None, b"not a png"):
                    with self.subTest(content=content):
                        if content is not None:
                            with open(os.path.join(directory, "claude.png"), "wb") as fh:
                                fh.write(content)
                        status, content_type, body = self.get_bytes(
                            "/api/platform-icon/claude")
                        self.assertEqual(status, 200)
                        self.assertEqual(content_type, "image/svg+xml; charset=utf-8")
                        self.assertIn(b"<svg", body)

    def test_member_avatar_upload_serves_bytes_and_enriches_cards_and_events(self):
        png = self._png()
        status, data = self.post_json(
            "/api/rooms/demo/member-avatar",
            {"member": "claude:" + self.claude_sid,
             "dataUrl": "data:image/png;base64," +
                        base64.b64encode(png).decode("ascii")},
            {"Origin": self._origin()})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        self.assertTrue(data["avatar"].startswith(
            "/api/rooms/demo/avatars/claude_"))
        self.assertIn(".png?v=", data["avatar"])
        status, room = self.get_json("/api/rooms/demo")
        self.assertEqual(status, 200)
        member = next(m for m in room["members"]
                      if m["key"] == "claude:" + self.claude_sid)
        self.assertEqual(member["avatarUrl"], data["avatar"])
        event = next(e for e in room["events"]
                     if e["from"] == "claude:" + self.claude_sid)
        self.assertEqual(event["avatarUrl"], data["avatar"])

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", data["avatar"])
        response = conn.getresponse()
        raw = response.read()
        content_type = response.getheader("Content-Type")
        conn.close()
        self.assertEqual(response.status, 200)
        self.assertIn("image/png", content_type)
        self.assertEqual(raw, png)

        status, reset = self.post_json(
            "/api/rooms/demo/member-avatar",
            {"member": "claude:" + self.claude_sid, "reset": True},
            {"Origin": self._origin()})
        self.assertEqual(status, 200, reset)
        self.assertEqual(reset["avatar"], "")
        status, room = self.get_json("/api/rooms/demo")
        member = next(m for m in room["members"]
                      if m["key"] == "claude:" + self.claude_sid)
        self.assertEqual(member["avatarUrl"], "/api/platform-icon/claude")

    def test_member_avatar_accepts_all_allowed_formats(self):
        samples = (
            ("image/png", ".png", self._png()),
            ("image/jpeg", ".jpg", bytes.fromhex("ffd8ffc0000b080001000101011100ffda0008010100003f0000ffd9")),
            ("image/webp", ".webp", bytes.fromhex(
                "5249464612000000574542505650384c060000002f0000000000")),
            ("image/gif", ".gif", bytes.fromhex(
                "47494638396101000100800000000000ffffff2c00000000010001000002024401003b")),
        )
        for mime, extension, raw in samples:
            with self.subTest(mime=mime):
                status, data = self.post_json(
                    "/api/rooms/demo/member-avatar",
                    {"member": "agy:" + self.agy_sid,
                     "mime": mime,
                     "base64": base64.b64encode(raw).decode("ascii")},
                    {"Origin": self._origin()})
                self.assertEqual(status, 200, data)
                self.assertTrue(data["avatar"].endswith(extension +
                                                       "?v=" + data["avatar"].rsplit("?v=", 1)[-1]))

    def test_member_avatar_rejects_bad_mime_magic_size_member_and_origin(self):
        origin = self._origin()
        webp_header_only = (
            b"RIFF" + struct.pack("<I", 18) + b"WEBP" + b"VP8L"
            + struct.pack("<I", 5) + bytes.fromhex("2f00000000") + bytes([0]))
        cases = (
            ({"member": "claude:" + self.claude_sid, "mime": "image/svg+xml",
              "base64": base64.b64encode(b"<svg/>").decode("ascii")}, 400),
            ({"member": "claude:" + self.claude_sid, "mime": "image/png",
              "base64": base64.b64encode(b"not a png").decode("ascii")}, 400),
            ({"member": "claude:" + self.claude_sid, "mime": "image/png",
              "base64": base64.b64encode(
                  bytes.fromhex("89504e470d0a1a0a")).decode("ascii")}, 400),
            ({"member": "claude:" + self.claude_sid, "mime": "image/jpeg",
              "base64": base64.b64encode(
                  bytes.fromhex("ffd8ffd9")).decode("ascii")}, 400),
            ({"member": "claude:" + self.claude_sid, "mime": "image/webp",
              "base64": base64.b64encode(
                  bytes.fromhex("5249460400000057454250")).decode("ascii")}, 400),
            ({"member": "claude:" + self.claude_sid, "mime": "image/webp",
              "base64": base64.b64encode(webp_header_only).decode("ascii")}, 400),
            ({"member": "claude:" + self.claude_sid, "mime": "image/gif",
              "base64": base64.b64encode(b"GIF89a").decode("ascii")}, 400),
            ({"member": "claude:" + self.claude_sid, "mime": "image/png",
              "base64": "%%%"}, 400),
            ({"member": "missing:member", "mime": "image/png",
              "base64": base64.b64encode(b"\\x89PNG\\r\\n\\x1a\\n").decode("ascii")}, 403),
            ({"member": "claude:" + self.claude_sid, "reset": "yes"}, 400),
        )
        for payload, expected in cases:
            with self.subTest(payload=payload):
                status, _ = self.post_json(
                    "/api/rooms/demo/member-avatar", payload,
                    {"Origin": origin})
                self.assertEqual(status, expected)
        status, _ = self.post_json(
            "/api/rooms/demo/member-avatar",
            {"member": "claude:" + self.claude_sid, "reset": True},
            {"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        too_big = b"\\x89PNG\\r\\n\\x1a\\n" + b"x" * (2 * 1024 * 1024)
        status, data = self.post_json(
            "/api/rooms/demo/member-avatar",
            {"member": "claude:" + self.claude_sid, "mime": "image/png",
             "base64": base64.b64encode(too_big).decode("ascii")},
            {"Origin": origin})
        self.assertEqual(status, 400, data)
        oversized_image = self._png(width=4097, height=1)
        status, data = self.post_json(
            "/api/rooms/demo/member-avatar",
            {"member": "claude:" + self.claude_sid, "mime": "image/png",
             "base64": base64.b64encode(oversized_image).decode("ascii")},
            {"Origin": origin})
        self.assertEqual(status, 400, data)
        oversized_pixels = self._png(width=2049, height=2048)
        status, data = self.post_json(
            "/api/rooms/demo/member-avatar",
            {"member": "claude:" + self.claude_sid, "mime": "image/png",
             "base64": base64.b64encode(oversized_pixels).decode("ascii")},
            {"Origin": origin})
        self.assertEqual(status, 400, data)

    def test_member_avatar_get_refuses_traversal_and_missing_file(self):
        for path in (
                "/api/rooms/demo/avatars/%2e%2e%2fmeta.json",
                "/api/rooms/demo/avatars/..%5cmeta.json",
                "/api/rooms/missing/avatars/claude_c1.png"):
            with self.subTest(path=path):
                status, _ = self.get(path)
                self.assertIn(status, (400, 404))


class AvatarUiTests(_UICase):
    def test_platform_and_custom_avatars_render_in_messages_and_member_cards(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in (
                "avatar-img", "member-avatar", "avatar-preview",
                "member-avatar-file", "上传头像", "恢复默认 Logo",
                "/api/platform-icon/", "/member-avatar"):
            self.assertIn(token, html)
        probe = r"""
(function(){
const ui = globalThis.__ui;
if(typeof ui.avatarUrl !== "function" || typeof ui.avatarHtml !== "function"){
  throw new Error("avatar helpers missing");
}
const fallback = ui.avatarUrl({platform:"codex"});
if(fallback !== "/api/platform-icon/codex") throw new Error("platform fallback wrong: " + fallback);
const custom = "/api/rooms/demo/avatars/claude_s1-a1b2c3d4e5f6.png?v=123";
if(ui.avatarUrl({platform:"claude",avatarUrl:custom}) !== custom){
  throw new Error("custom avatar url ignored");
}
ui.state.room="demo";
ui.state.members=[{key:"claude:s1",platform:"claude",id:"s1",title:"Claude",
  role:"member",displayRole:"协作成员",avatarUrl:custom,push:true,state:"idle",ack:0}];
const event=ui.eventHtml({seq:1,from:"claude:s1",tsMs:1798514188000,body:"hi",deliveries:[]});
if(event.indexOf('class="avatar-img"')<0||event.indexOf(custom)<0){
  throw new Error("message custom avatar missing: "+event);
}
const cardHtml=ui.memberCardHtml(ui.state.members[0]);
for(const token of ["member-avatar","avatar-preview","member-avatar-file",
                    "上传头像","恢复默认 Logo",custom]){
  if(cardHtml.indexOf(token)<0)throw new Error("member avatar UI missing "+token);
}
const defaultCard=ui.memberCardHtml({key:"codex:t1",platform:"codex",id:"t1",
  title:"Codex",role:"member",state:"idle"});
if(defaultCard.indexOf("/api/platform-icon/codex")<0){
  throw new Error("member card default icon missing");
}
console.log("OK");
})();
"""
        self.run_ui_probe(probe)

    def test_avatar_refresh_updates_existing_card_and_message_without_closing_details(self):
        probe = r"""
(function(){
const ui=globalThis.__ui;
if(typeof ui.updateMemberCardDom!=="function")throw new Error("member update helper missing");
const oldUrl="/api/platform-icon/claude";
const newUrl="/api/rooms/demo/avatars/claude_s1-a1b2c3d4e5f6.png?v=456";
const image={src:oldUrl,setAttribute:function(k,v){if(k==="src")this.src=v;}};
const preview={src:oldUrl,setAttribute:function(k,v){if(k==="src")this.src=v;}};
const nodes={
  ".m-title":{textContent:""},".m-state":{textContent:"",className:""},
  ".m-cwd":{textContent:""},".m-ack":{textContent:""},
  ".member-role-row .role-badge":{textContent:"",className:""},
  ".member-role-row .perm-badge":{textContent:"",className:""},
  ".member-role-row .model-tag":{textContent:""},
  ".member-role-row .reasoning-tag":{textContent:"",hidden:true,
    setAttribute:function(){this.hidden=true;},removeAttribute:function(){this.hidden=false;}},
  ".member-avatar .avatar-img":image,
  ".avatar-preview .avatar-img":preview
};
const details={open:true};
const card={_details:details,querySelector:function(sel){return nodes[sel]||null;}};
ui.updateMemberCardDom(card,{key:"claude:s1",platform:"claude",id:"s1",
  role:"member",push:true,state:"idle",avatarUrl:newUrl},{});
if(image.src!==newUrl||preview.src!==newUrl)throw new Error("avatar views not refreshed");
if(details.open!==true)throw new Error("expanded details closed by avatar update");
console.log("OK");
})();
"""
        self.run_ui_probe(probe)

    def test_avatar_upload_and_reset_send_local_api_payloads(self):
        probe = r"""
(async function(){
const ui=globalThis.__ui;
if(typeof ui.uploadMemberAvatar!=="function"||typeof ui.resetMemberAvatar!=="function"){
  throw new Error("avatar actions missing");
}
ui.state.room="demo";
ui.state.members=[{key:"claude:s1",platform:"claude",id:"s1",
  avatarUrl:"/api/platform-icon/claude"}];
let requests=[];
globalThis.createImageBitmap=async function(){return {width:2,height:2,close:function(){}};};
globalThis.FileReader=function(){
  this.readAsDataURL=function(file){this.result=file.dataUrl;this.onload();};
};
globalThis.fetch=async function(url,opts){
  requests.push({url:url,payload:JSON.parse(opts.body)});
  const payload=requests[requests.length-1].payload;
  const avatar=payload.reset?"":"/api/rooms/demo/avatars/claude_s1-a1b2c3d4e5f6.png?v=789";
  return {ok:true,json:async function(){return {ok:true,avatar:avatar,
    avatarUrl:avatar||"/api/platform-icon/claude"};}};
};
const file={size:100,type:"image/png",dataUrl:"data:image/png;base64,iVBORw0KGgo="};
if(await ui.uploadMemberAvatar("claude:s1",file)!==true)throw new Error("upload failed");
if(requests.length!==1||requests[0].url!=="/api/rooms/demo/member-avatar"||
   requests[0].payload.member!=="claude:s1"||requests[0].payload.dataUrl!==file.dataUrl){
  throw new Error("upload payload wrong: "+JSON.stringify(requests));
}
if(ui.state.members[0].avatarUrl.indexOf("/api/rooms/demo/avatars/")!==0){
  throw new Error("local member state did not update");
}
if(await ui.resetMemberAvatar("claude:s1")!==true)throw new Error("reset failed");
if(requests.length!==2||requests[1].payload.reset!==true||
   ui.state.members[0].avatarUrl!=="/api/platform-icon/claude"){
  throw new Error("reset payload/state wrong: "+JSON.stringify(requests));
}
console.log("OK");
})().catch(function(e){console.error(e);process.exit(1);});
"""
        self.run_ui_probe(probe)

    def test_avatar_upload_stays_bound_to_originating_room(self):
        probe = r"""
(async function(){
const ui=globalThis.__ui;
ui.state.room="demo";
ui.state.members=[{key:"claude:s1",platform:"claude",id:"s1",
  avatarUrl:"/api/platform-icon/claude"}];
let reader=null;
globalThis.createImageBitmap=async function(){return {width:2,height:2,close:function(){}};};
globalThis.FileReader=function(){
  reader=this;
  this.readAsDataURL=function(){};
};
const requests=[];
globalThis.fetch=async function(url,opts){
  requests.push({url:url,payload:JSON.parse(opts.body)});
  return {ok:true,json:async function(){return {ok:true,
    avatarUrl:"/api/rooms/demo/avatars/claude_s1-a1b2c3d4e5f6.png?v=1"};}};
};
const file={size:100,type:"image/png",dataUrl:"data:image/png;base64,iVBORw0KGgo="};
const pending=ui.uploadMemberAvatar("claude:s1",file);
while(!reader)await new Promise(function(resolve){setTimeout(resolve,0);});
ui.state.room="other";
ui.state.members=[{key:"claude:s1",platform:"claude",id:"s1",
  avatarUrl:"/api/platform-icon/claude"}];
reader.result=file.dataUrl;
reader.onload();
if(await pending!==true)throw new Error("upload request did not finish");
if(requests.length!==1||requests[0].url!=="/api/rooms/demo/member-avatar"){
  throw new Error("upload escaped originating room: "+JSON.stringify(requests));
}
if(ui.state.members[0].avatarUrl!=="/api/platform-icon/claude"){
  throw new Error("stale response changed the active room");
}
console.log("OK");
})().catch(function(e){console.error(e);process.exit(1);});
"""
        self.run_ui_probe(probe)

    def test_unchanged_avatar_source_preserves_failed_fallback(self):
        probe = r"""
(function(){
const ui=globalThis.__ui;
if(typeof ui.setAvatarImage!=="function")throw new Error("avatar image setter missing");
const url="/api/platform-icon/claude";
const frame={failed:true,classList:{remove:function(name){
  if(name==="avatar-failed")frame.failed=false;
}}};
const image={src:url,writes:0,getAttribute:function(name){
  return name==="src"?this.src:null;
},setAttribute:function(name,value){
  if(name==="src"){this.src=value;this.writes++;}
},closest:function(){return frame;}};
ui.setAvatarImage(image,url);
if(image.writes!==0||frame.failed!==true){
  throw new Error("unchanged source retried or cleared its fallback");
}
ui.setAvatarImage(image,"/api/rooms/demo/avatars/claude_s1.png?v=2");
if(image.writes!==1||frame.failed!==false){
  throw new Error("changed source did not reset its fallback");
}
console.log("OK");
})();
"""
        self.run_ui_probe(probe)

    def test_avatar_upload_rejects_files_the_browser_cannot_decode(self):
        probe = r"""
(async function(){
const ui=globalThis.__ui;
ui.state.room="demo";
let fetchCount=0;
globalThis.fetch=async function(){fetchCount++;throw new Error("unexpected upload");};
globalThis.FileReader=function(){
  this.readAsDataURL=function(file){this.result=file.dataUrl;this.onload();};
};
const file={size:100,type:"image/png",dataUrl:"data:image/png;base64,iVBORw0KGgo="};
globalThis.createImageBitmap=async function(){throw new Error("invalid image");};
if(await ui.uploadMemberAvatar("claude:s1",file)!==false){
  throw new Error("undecodable image was accepted");
}
let closed=false;
globalThis.createImageBitmap=async function(){return {width:2049,height:2049,
  close:function(){closed=true;}};};
if(await ui.uploadMemberAvatar("claude:s1",file)!==false){
  throw new Error("oversized image was accepted");
}
if(fetchCount!==0||!closed)throw new Error("invalid image reached the API or stayed open");
console.log("OK");
})().catch(function(e){console.error(e);process.exit(1);});
"""
        self.run_ui_probe(probe)


class PromoRoomUiTests(_UICase):
    def test_reply_composer_hides_technical_ids_until_enabled(self):
        probe = r"""
(async function(){
const ui=globalThis.__ui,els=globalThis.__els;
ui.state.uiSettings={theme:"system",notifications:false,collapseLongMessages:true,developerDetails:false};
ui.state.members=[{key:"codex:session123456789",platform:"codex",id:"session123456789",role:"member"}];
els.replyStrip={classList:{add:function(){},remove:function(){}}};els.replyStripText={textContent:""};
ui.setReplyTo({eventId:"evt",seq:42,from:"codex:session123456789"});
if(els.replyStripText.textContent.includes("#42")||els.replyStripText.textContent.includes("session")){
 throw new Error("clean reply strip exposes machine details: "+els.replyStripText.textContent);
}
await ui.updateUiSettings({developerDetails:true});
if(!els.replyStripText.textContent.includes("#42"))throw new Error("developer reply strip did not update");
console.log("OK");
})().catch(function(e){console.error(e);process.exit(1);});
"""
        self.run_ui_probe(probe)

    def test_poll_does_not_notify_history_while_room_load_is_pending(self):
        probe = r"""
(async function(){
const ui=globalThis.__ui,els=globalThis.__els;
function el(){return {textContent:"",innerHTML:"",value:"",scrollHeight:100,scrollTop:0,clientHeight:100,
 classList:{add:function(){},remove:function(){},toggle:function(){}},
 querySelector:function(){return null;},querySelectorAll:function(){return [];},
 insertAdjacentHTML:function(_,html){this.innerHTML+=html;}};}
["timeline","roomList","memberList","memberCount","memberStrip","topRoom","topTopic",
 "roomName","roomMeta","composerTargets","roleFilterBar","platFilterBar","liveText"]
 .forEach(function(id){els[id]=el();});
let notices=[],polls=0,resolveHistory;
function FakeNotification(title,options){notices.push({title,options});}
FakeNotification.permission="granted";globalThis.Notification=FakeNotification;
document.hidden=true;document.hasFocus=function(){return false;};
ui.state.uiSettings={theme:"system",notifications:true,collapseLongMessages:true,developerDetails:false};
const history={meta:{},members:[],events:[{seq:1,eventId:"old",from:"claude:s1",body:"旧消息",deliveries:[]}],cursors:{},lastSeq:1};
globalThis.fetch=function(url){
 if(String(url).includes("?since=")){polls++;return Promise.resolve({ok:true,json:async function(){return history;}});}
 return new Promise(function(resolve){resolveHistory=function(){resolve({ok:true,json:async function(){return history;}});};});
};
const loading=ui.selectRoom("demo");
await ui.pollTick();
if(polls!==0||notices.length!==0)throw new Error("poll ran before history baseline was loaded");
resolveHistory();await loading;
if(notices.length!==0)throw new Error("history generated notifications");
console.log("OK");
})().catch(function(e){console.error(e);process.exit(1);});
"""
        self.run_ui_probe(probe)

    def test_room_history_uses_new_members_and_never_notifies(self):
        probe = r"""
(async function(){
const ui=globalThis.__ui, els=globalThis.__els;
function el(){return {textContent:"",innerHTML:"",value:"",scrollHeight:100,
 scrollTop:0,clientHeight:100,classList:{add:function(){},remove:function(){},toggle:function(){}},
 querySelector:function(){return null;},querySelectorAll:function(){return [];},
 insertAdjacentHTML:function(_,html){this.innerHTML+=html;}};}
["timeline","roomList","memberList","memberCount","memberStrip","topRoom","topTopic",
 "roomName","roomMeta","composerTargets","roleFilterBar","platFilterBar","liveText"]
 .forEach(function(id){els[id]=el();});
let notices=[];
function FakeNotification(title,options){notices.push({title,options});}
FakeNotification.permission="granted";globalThis.Notification=FakeNotification;
document.hidden=true;document.hasFocus=function(){return false;};
ui.state.uiSettings={theme:"system",notifications:true,collapseLongMessages:true,developerDetails:false};
ui.state.members=[{key:"claude:s1",platform:"claude",id:"s1",title:"旧房间名称"}];
ui.state.rooms=[{room:"demo",topic:"",members:1,lastSeq:2}];
const members=[{key:"claude:s1",platform:"claude",id:"s1",title:"新房间名称",role:"member"}];
const events=[{seq:1,eventId:"parent",from:"claude:s1",body:"原文",deliveries:[]},
 {seq:2,eventId:"reply",from:"codex:s2",body:"回复",to:["claude:s1"],replyTo:"parent",deliveries:[]}];
globalThis.fetch=async function(url){return {ok:true,json:async function(){
 return {meta:{topic:"test"},members:members,events:String(url).includes("?since=")?
 [{seq:3,eventId:"new",from:"claude:s1",body:"新消息",deliveries:[]}]:events,
 cursors:{},lastSeq:String(url).includes("?since=")?3:2};}};};
await ui.selectRoom("demo");
if(notices.length)throw new Error("room history generated desktop notifications");
if(!els.timeline.innerHTML.includes("新房间名称")||els.timeline.innerHTML.includes("旧房间名称")){
 throw new Error("history names came from previous room: "+els.timeline.innerHTML);
}
await ui.pollTick();
if(notices.length!==1||notices[0].options.body!=="新消息"){
 throw new Error("newly polled reply did not generate one notification: "+JSON.stringify(notices));
}
console.log("OK");
})().catch(function(e){console.error(e);process.exit(1);});
"""
        self.run_ui_probe(probe)

    def test_developer_settings_update_existing_messages_without_closing_details(self):
        probe = r"""
(async function(){
const ui=globalThis.__ui;
ui.state.uiSettings={theme:"system",notifications:false,collapseLongMessages:true,developerDetails:false};
const details={open:true};
const meta={innerHTML:"",querySelector:function(){return null;},insertAdjacentHTML:function(_,html){this.innerHTML+=html;}};
const article={querySelector:function(sel){if(sel===".msg-meta")return meta;return null;},
 getAttribute:function(n){return n==="data-seq"?"9":null;},_details:details};
ui.state.eventsRef=[{seq:9,eventId:"evt-9",from:"claude:session123456789",hop:2,maxHops:6,body:"hi"}];
document.querySelector=function(sel){return sel.indexOf('.msg[')===0?article:null;};
await ui.updateUiSettings({developerDetails:true});
if(meta.innerHTML.indexOf("#9")<0||meta.innerHTML.indexOf("hop 2/6")<0||meta.innerHTML.indexOf("session1")<0){
 throw new Error("existing message metadata did not update: "+meta.innerHTML);
}
if(!details.open)throw new Error("toggling details closed an expanded fold");
console.log("OK");
})().catch(function(e){console.error(e);process.exit(1);});
"""
        self.run_ui_probe(probe)

    def test_reply_preview_reveals_filtered_parent_before_scrolling(self):
        probe = r"""
const ui=globalThis.__ui;
let filtered=true,scrolled=false;
const parent={classList:{contains:function(c){return c==="filtered-out"&&filtered;},
 toggle:function(c,value){if(c==="filtered-out")filtered=!!value;},add:function(){},remove:function(){}},
 getAttribute:function(n){return n==="data-from"?"claude:s1":n==="data-plat"?"claude":n==="data-role"?"协作成员":"";},
 scrollIntoView:function(){scrolled=!filtered;}};
ui.state.eventsRef=[{seq:1,eventId:"parent",from:"claude:s1"}];
ui.state.roleFilter="代码审查";ui.state.platFilter="codex";ui.state.msgQuery="query";ui.state.onlyFrom="codex:s2";
globalThis.__els.timeline={querySelectorAll:function(sel){return sel===".msg"?[parent]:[];}};
globalThis.__els["msg-1"]=parent;
ui.jumpToEvent("parent");
if(!scrolled)throw new Error("filtered parent was not revealed before scrolling");
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_body_mentions_render_readable_names_without_altering_code(self):
        probe = r"""
const ui=globalThis.__ui;
const key="codex:session-123456789";
ui.state.members=[{key:key,platform:"codex",id:"session-123456789",title:"审查员",role:"member"}];
const h=ui.eventHtml({seq:1,eventId:"one",from:"claude:s1",body:"你好 @"+key+"！\\n`@"+key+"`",deliveries:[]});
const body=(h.match(/<div class="msg-body md[^\"]*">([\s\S]*?)<\/div><div class="msg-folds">/)||[])[1]||"";
if(!body.includes("@审查员"))throw new Error("visible prose mention not humanized: "+body);
if(!body.includes("<code class=\"md-inline\">@"+key+"</code>"))throw new Error("inline code mention was altered: "+body);
const punctuation=ui.eventHtml({seq:2,eventId:"two",from:"claude:s1",
 body:"请看 @"+key+". 未知 @codex:not-a-member.",deliveries:[]});
if(!punctuation.includes("@审查员 (协作成员).")||!punctuation.includes("@codex:not-a-member.")){
 throw new Error("punctuation or unknown mention was lost: "+punctuation);
}
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_promo_brand_theme_and_settings_persist(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in (
                'html[data-theme="light"]', 'html[data-theme="dark"]',
                "#f6f7fb", "#111216", "#ff5c7c", "#5b5ce6", "#2563eb",
                "#10b981", "#f97316", "linear-gradient(135deg, #2563eb, #4f46e5)",
                'id="settingsBtn"', 'id="settingsModal"', 'Patchbay',
                "跟随系统", "浅色", "深色"):
            self.assertIn(token, html, "promo theme token missing: %s" % token)
        self.assertNotIn("<script src", html)
        self.assertNotRegex(html, r"<link[^>]+href=[\"']https?://")
        probe = r"""
(async function(){
const ui=globalThis.__ui;
if(typeof ui.readUiSettings!=="function"||typeof ui.updateUiSettings!=="function"){
  throw new Error("persistent UI settings helpers missing");
}
globalThis.__lsStore={};
let changed=null;
const media={matches:false,addEventListener:function(type,fn){changed=fn;},
  addListener:function(fn){changed=fn;}};
window.matchMedia=function(query){if(query!=="(prefers-color-scheme: dark)"){
  throw new Error("unexpected media query "+query);
}return media;};
const root={attrs:{},setAttribute:function(k,v){this.attrs[k]=v;},
  getAttribute:function(k){return this.attrs[k]||null;}};
document.documentElement=root;
const defaults=ui.readUiSettings();
if(defaults.theme!=="system"||defaults.notifications!==false||
   defaults.collapseLongMessages!==true||defaults.developerDetails!==false){
  throw new Error("wrong settings defaults: "+JSON.stringify(defaults));
}
await ui.updateUiSettings({theme:"dark",collapseLongMessages:false});
let saved=JSON.parse(localStorage.getItem("patchbay.ui.settings.v1"));
if(saved.theme!=="dark"||saved.collapseLongMessages!==false){
  throw new Error("settings did not persist: "+JSON.stringify(saved));
}
await ui.updateUiSettings({theme:"system",collapseLongMessages:true});
if(root.getAttribute("data-theme")!=="light"||typeof changed!=="function"){
  throw new Error("system theme did not initialize or subscribe");
}
media.matches=true;
changed({matches:true});
if(root.getAttribute("data-theme")!=="dark")throw new Error("system theme did not follow changes");
console.log("OK");
})().catch(function(e){console.error(e);process.exit(1);});
"""
        self.run_ui_probe(probe)

    def test_promo_chat_flow_hides_technical_noise_by_default(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in ("align-self:flex-end", "max-width:76%",
                      "align-self:flex-start", "max-width:84%",
                      "box-shadow:0 8px 28px rgba(37,99,235,0.28)"):
            self.assertIn(token, html, "chat flow CSS missing: %s" % token)
        probe = r"""
const ui=globalThis.__ui;
ui.state.members=[];
ui.state.eventsRef=[];
ui.state.uiSettings={theme:"system",notifications:false,
  collapseLongMessages:true,developerDetails:false};
const selfHtml=ui.eventHtml({seq:12,eventId:"evt-self",from:"user:ui",
  tsMs:1798514188000,body:"human reply",hop:2,maxHops:6,deliveries:[]});
if(selfHtml.indexOf("msg-self")<0||selfHtml.indexOf("msg-peer")>=0){
  throw new Error("human message is not marked as the right-side bubble");
}
if(selfHtml.indexOf("#12")>=0||selfHtml.indexOf("hop 2/6")>=0||
   selfHtml.indexOf("无关联执行轨迹")>=0){
  throw new Error("clean-mode human message contains technical noise: "+selfHtml);
}
const aiHtml=ui.eventHtml({seq:13,eventId:"evt-ai",from:"claude:s1",
  tsMs:1798514188000,body:"AI reply",hop:2,maxHops:6,deliveries:[]});
if(aiHtml.indexOf("msg-peer")<0||aiHtml.indexOf("#13")>=0||aiHtml.indexOf("hop 2/6")>=0){
  throw new Error("clean-mode AI bubble or technical detail state is wrong: "+aiHtml);
}
ui.state.uiSettings.developerDetails=true;
const detailed=ui.eventHtml({seq:13,eventId:"evt-ai",from:"claude:session_123456789",
  tsMs:1798514188000,body:"AI reply",hop:2,maxHops:6,deliveries:[]});
if(detailed.indexOf("#13")<0||detailed.indexOf("hop 2/6")<0||
   detailed.indexOf("session_1234")<0){
  throw new Error("developer detail toggle did not reveal the metadata: "+detailed);
}
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_promo_long_messages_clamp_and_remember_expansion(self):
        probe = r"""
const ui=globalThis.__ui;
if(typeof ui.setMessageExpanded!=="function")throw new Error("message expansion helper missing");
ui.state.uiSettings={theme:"system",notifications:false,
  collapseLongMessages:true,developerDetails:false};
ui.state.messageExpanded={};
const body="A".repeat(381);
const evt={seq:21,eventId:"evt-long",from:"claude:s1",tsMs:1798514188000,
  body:body,deliveries:[]};
let html=ui.eventHtml(evt);
if(html.indexOf('class="msg-body md clamped"')<0||html.indexOf("展开全文")<0){
  throw new Error("long message did not start clamped: "+html);
}
ui.setMessageExpanded("evt-long",true);
html=ui.eventHtml(evt);
if(html.indexOf('class="msg-body md clamped"')>=0||html.indexOf("收起")<0){
  throw new Error("expanded state was lost during rerender: "+html);
}
ui.setMessageExpanded("evt-long",false);
html=ui.eventHtml(evt);
if(html.indexOf('class="msg-body md clamped"')<0){
  throw new Error("collapsed state was lost during rerender");
}
const byLines=ui.eventHtml({seq:22,eventId:"evt-lines",from:"claude:s1",
  body:"one\ntwo\nthree\nfour\nfive\nsix\nseven\neight\nnine",deliveries:[]});
if(byLines.indexOf("展开全文")<0)throw new Error("nine-line message was not clamped");
const emoji=ui.eventHtml({seq:23,eventId:"evt-emoji",from:"claude:s1",
  body:"😀".repeat(200),deliveries:[]});
if(emoji.indexOf("展开全文")>=0)throw new Error("200 emoji were counted as 400 characters");
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_promo_mentions_and_reply_previews_use_human_names(self):
        probe = r"""
const ui=globalThis.__ui;
if(typeof ui.jumpToEvent!=="function")throw new Error("reply jump helper missing");
const memberKey="workbuddy:60a5ebf1-6b4a-4546-bc17-c7aaeceb7e3e";
ui.state.members=[{key:memberKey,platform:"workbuddy",id:"60a5ebf1-6b4a-4546-bc17-c7aaeceb7e3e",
  platformLabel:"WorkBuddy",title:"",displayRole:"协作成员",role:"member"}];
ui.state.eventsRef=[{seq:4,eventId:"evt-parent",from:memberKey,body:"A".repeat(40)}];
ui.state.uiSettings={theme:"system",notifications:false,
  collapseLongMessages:true,developerDetails:false};
const html=ui.eventHtml({seq:5,eventId:"evt-reply",from:"claude:s1",
  body:"reply",to:[memberKey],replyTo:"evt-parent",deliveries:[]});
if(html.indexOf("@WorkBuddy")<0||html.indexOf(memberKey)>=0){
  throw new Error("mention did not use a readable member name: "+html);
}
if(html.indexOf("reply-preview")<0||html.indexOf("data-reply-event=\"evt-parent\"")<0||
   html.indexOf("A".repeat(36)+"…")<0){
  throw new Error("reply preview is missing a sender or truncated body: "+html);
}
let scrolled="",highlighted=0;
const target={scrollIntoView:function(opts){scrolled=JSON.stringify(opts);},
  classList:{add:function(c){if(c==="reply-target-flash")highlighted++;}}};
document.getElementById=function(id){return id==="msg-4"?target:null;};
ui.jumpToEvent("evt-parent");
if(!scrolled||highlighted!==1)throw new Error("reply preview did not scroll and highlight parent");
console.log("OK");
"""
        self.run_ui_probe(probe)

    def test_promo_settings_modal_and_notification_fallback(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in ("收到新回复时发送桌面通知", "长消息自动折叠",
                      "显示开发者技术细节（#seq / hop / 会话 ID）",
                      'role="dialog"', 'aria-modal="true"'):
            self.assertIn(token, html, "settings modal token missing: %s" % token)
        probe = r"""
(async function(){
const ui=globalThis.__ui;
if(typeof ui.updateUiSettings!=="function"||typeof ui.notifyNewEvent!=="function"){
  throw new Error("settings/notification helpers missing");
}
let permissionCalls=0,shown=[];
function FakeNotification(title,options){shown.push({title:title,options:options});}
FakeNotification.permission="granted";
FakeNotification.requestPermission=async function(){permissionCalls++;return "granted";};
globalThis.Notification=FakeNotification;
ui.state.members=[{key:"claude:s1",platform:"claude",id:"s1",platformLabel:"Claude Code",
  title:"",displayRole:"协作成员"}];
document.hasFocus=function(){return false;};
document.hidden=true;
await ui.updateUiSettings({notifications:true});
if(permissionCalls!==1)throw new Error("permission was not requested when enabled");
ui.notifyNewEvent({from:"claude:s1",body:"A new response arrived"});
if(shown.length!==1||shown[0].title.indexOf("Claude")<0||
   shown[0].options.body.indexOf("A new response arrived")<0){
  throw new Error("AI reply notification missing sender or summary");
}
ui.notifyNewEvent({from:"user:ui",body:"human message"});
if(shown.length!==1)throw new Error("human messages must not notify");
globalThis.Notification=undefined;
ui.notifyNewEvent({from:"claude:s1",body:"no notification API"});
console.log("OK");
})().catch(function(e){console.error(e);process.exit(1);});
"""
        self.run_ui_probe(probe)


class DynamicModelUiTests(_UICase):
    def test_ui_has_no_hardcoded_model_presets_and_uses_models_api(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for fake in ("gpt-5.4", "gpt-5.3-codex", "claude-opus-4-6",
                     "claude-sonnet-4-6", "MODEL_PRESETS"):
            self.assertNotIn(fake, html)
        for token in ("/api/models", "未探测到该工具的本地模型，可直接手动输入",
                      "model-preset-select", "model-preset", "loadModels",
                      "memberModelOptions", "refreshModelPickers"):
            self.assertIn(token, html, "dynamic model token missing: %s" % token)

    def test_ui_models_api_renders_platform_models_with_cache_and_fallback(self):
        probe = r"""
(async function(){
const ui = globalThis.__ui;
if(typeof ui.loadModels !== "function" || typeof ui.memberModelOptions !== "function" ||
   typeof ui.refreshModelPickers !== "function") throw new Error("model helpers not exported");
let calls = [];
globalThis.fetch = async function(url){
  calls.push(url);
  if(url === "/api/models") return {ok:true, status:200, json:async function(){
    return {ok:true, byPlatform:{codex:["gpt-5.4","gpt-5.3-codex"],claude:["claude-opus-4-6"]},
      all:["gpt-5.4","gpt-5.3-codex","claude-opus-4-6"]};
  }};
  throw new Error("unexpected fetch " + url);
};
ui.state.models = {byPlatform:{}, all:[], loaded:false};
await ui.loadModels(false);
if(calls.length !== 1 || calls[0] !== "/api/models") throw new Error("models api not fetched: " + JSON.stringify(calls));
const codexCard = ui.memberCardHtml({key:"codex:t1",platform:"codex",id:"t1",
  title:"任务",role:"member",state:"idle",model:"gpt-5.4",configuredModel:"gpt-5.4"});
if(codexCard.indexOf('class="model-preset-select"') < 0) throw new Error("missing model select");
if(codexCard.indexOf("gpt-5.4") < 0 || codexCard.indexOf("gpt-5.3-codex") < 0) throw new Error("codex models not rendered: " + codexCard);
if(codexCard.indexOf("claude-opus-4-6") >= 0) throw new Error("cross-platform models leaked: " + codexCard);
const claudeCard = ui.memberCardHtml({key:"claude:c1",platform:"claude",id:"c1",
  title:"Claude",role:"member",state:"idle",model:"claude-custom-local"});
if(claudeCard.indexOf("claude-opus-4-6") < 0 || claudeCard.indexOf("claude-custom-local") < 0) throw new Error("configured model not included: " + claudeCard);
if((claudeCard.match(/class="btn small model-preset"/g) || []).length !== 2) throw new Error("quick model chips not dynamic: " + claudeCard);
await ui.loadModels(false);
if(calls.length !== 1) throw new Error("models cache not used: " + JSON.stringify(calls));
await ui.loadModels(true);
if(calls.length !== 2) throw new Error("force refresh not fetched: " + JSON.stringify(calls));
ui.state.models = {byPlatform:{}, all:[], loaded:true};
const emptyCard = ui.memberCardHtml({key:"agy:a1",platform:"agy",id:"a1",
  title:"Antigravity",role:"member",state:"idle"});
if(emptyCard.indexOf("未探测到该工具的本地模型，可直接手动输入") < 0) throw new Error("empty platform hint missing: " + emptyCard);
if(emptyCard.indexOf("model-input") < 0) throw new Error("manual model input missing: " + emptyCard);
console.log("OK");
})().catch(function(e){ console.error(e); process.exit(1); });
"""
        self.run_ui_probe(probe)

    def test_ui_member_reasoning_effort_controls_badge_and_editor_payload(self):
        status, html = self.get("/")
        self.assertEqual(status, 200)
        for token in (
                "推理强度", "自动", "低 (low)", "中 (medium)", "高 (high)",
                "超高 (xhigh)", "极限 (max)",
                "Codex 冷唤醒实效，其余桌面工具以客户端当前设置为准",
                "reasoning-effort-select", "reasoningBadgeHtml",
                "reasoning-tag", "readMemberConfigEditor",
                "updateMemberCardDom", "reasoningEffort"):
            self.assertIn(token, html, "reasoning effort token missing: %s" % token)
        probe = r"""
(function(){
const ui = globalThis.__ui;
if(typeof ui.reasoningBadgeHtml !== "function" ||
   typeof ui.readMemberConfigEditor !== "function" ||
   typeof ui.updateMemberCardDom !== "function"){
  throw new Error("reasoning helpers not exported");
}
const withEffort = ui.memberCardHtml({key:"codex:t1",platform:"codex",id:"t1",
  title:"任务",role:"member",state:"idle",model:"gpt-6.1-sol",
  configuredModel:"gpt-6.1-sol",reasoningEffort:"high"});
if(withEffort.indexOf('class="reasoning-effort-select"') < 0){
  throw new Error("missing reasoning select: " + withEffort);
}
for(const pair of [["", "自动"], ["low", "低 (low)"], ["medium", "中 (medium)"],
                   ["high", "高 (high)"], ["xhigh", "超高 (xhigh)"],
                   ["max", "极限 (max)"]]){
  const opt = '<option value="' + pair[0] + '"' +
    (pair[0] === "high" ? " selected" : "") + '>' + pair[1] + '</option>';
  if(withEffort.indexOf(opt) < 0) throw new Error("missing option: " + opt);
}
if(withEffort.indexOf("Codex 冷唤醒实效，其余桌面工具以客户端当前设置为准") < 0){
  throw new Error("missing transparency note");
}
const badge = ui.reasoningBadgeHtml({reasoningEffort:"high"});
if(badge.indexOf('class="reasoning-tag"') < 0 || badge.indexOf("⚡ high") < 0 ||
   badge.indexOf("hidden") >= 0){
  throw new Error("reasoning badge wrong: " + badge);
}
const none = ui.reasoningBadgeHtml({reasoningEffort:""});
if(none.indexOf('class="reasoning-tag"') < 0 || none.indexOf("hidden") < 0 ||
   none.indexOf("⚡") >= 0){
  throw new Error("empty reasoning badge wrong: " + none);
}
const noEffort = ui.memberCardHtml({key:"codex:t1",platform:"codex",id:"t1",
  title:"任务",role:"member",state:"idle",model:"gpt-6.1-sol",
  configuredModel:"gpt-6.1-sol"});
if(noEffort.indexOf('title="推理强度" hidden') < 0){
  throw new Error("default reasoning badge should be hidden: " + noEffort);
}
const roleField = {value:"主控"};
const modelField = {value:"gpt-6.1-sol"};
const effortField = {value:"xhigh"};
const toggles = [
  {getAttribute:function(){return "canSend";},checked:true},
  {getAttribute:function(){return "canMentionAll";},checked:true},
  {getAttribute:function(){return "push";},checked:true},
  {getAttribute:function(){return "allowResume";},checked:true}
];
const editor = {
  querySelector:function(sel){
    if(sel === ".role-input:not(.model-input)") return roleField;
    if(sel === ".model-input") return modelField;
    if(sel === ".reasoning-effort-select") return effortField;
    return null;
  },
  querySelectorAll:function(sel){ return sel === ".perm-toggle" ? toggles : []; }
};
const cfg = ui.readMemberConfigEditor(editor);
if(cfg.reasoningEffort !== "xhigh" || cfg.model !== "gpt-6.1-sol" ||
   cfg.role !== "主控" || cfg.push !== true ||
   cfg.permissions.accessLevel !== "admin"){
  throw new Error("editor payload wrong: " + JSON.stringify(cfg));
}
const nodes = {
  ".m-title":{textContent:""},
  ".m-state":{textContent:"",className:""},
  ".m-cwd":{textContent:""},
  ".m-ack":{textContent:""},
  ".member-role-row .role-badge":{textContent:"",className:""},
  ".member-role-row .perm-badge":{textContent:"",className:""},
  ".member-role-row .model-tag":{textContent:""},
  ".member-role-row .reasoning-tag":{textContent:"",hidden:true,
    setAttribute:function(k,v){if(k === "hidden")this.hidden = true;},
    removeAttribute:function(k){if(k === "hidden")this.hidden = false;}}
};
const details = {open:true};
const card = {_details:details, querySelector:function(sel){return nodes[sel] || null;}};
ui.updateMemberCardDom(card, {key:"codex:t1",platform:"codex",id:"t1",
  title:"任务",role:"member",push:true,state:"idle",ack:2,
  configuredModel:"gpt-6.1-sol",reasoningEffort:"xhigh"}, {});
if(card._details.open !== true) throw new Error("open details was closed");
if(nodes[".member-role-row .reasoning-tag"].textContent !== "⚡ xhigh" ||
   nodes[".member-role-row .reasoning-tag"].hidden !== false){
  throw new Error("existing card badge not updated");
}
if(nodes[".member-role-row .model-tag"].textContent.indexOf("gpt-6.1-sol") < 0){
  throw new Error("model tag not updated");
}
ui.updateMemberCardDom(card, {key:"codex:t1",platform:"codex",id:"t1",
  title:"任务",role:"member",push:true,state:"idle",ack:2,
  configuredModel:"gpt-6.1-sol",reasoningEffort:""}, {});
if(nodes[".member-role-row .reasoning-tag"].textContent !== "" ||
   nodes[".member-role-row .reasoning-tag"].hidden !== true){
  throw new Error("reasoning badge not cleared");
}
if(card._details.open !== true) throw new Error("open details was closed");
console.log("OK");
})();
"""
        self.run_ui_probe(probe)


if __name__ == "__main__":
    unittest.main()
