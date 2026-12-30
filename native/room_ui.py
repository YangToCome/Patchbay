# -*- coding: utf-8 -*-
"""room_ui.py -- `hcb room ui` 独立群聊监控台窗口与本地只读 HTTP API。

- 纯 Python 标准库（http.server / json / subprocess / webbrowser）；
- 默认只监听 127.0.0.1 随机空闲端口，绝不暴露到局域网；
- 单文件内嵌 UI（零外部 CDN / 字体 / 脚本请求，离线可用）；
- 三栏布局：房间列表 / 全量群聊历史时间线 / 成员执行透视抽屉；
- 所有执行详情、子步骤正文、投递回执默认折叠隐藏，手动点击展开；
- 轮询只增量追加新消息、局部更新状态文本，绝不重绘已展开的折叠框；
- 只读安全边界：不读取任何凭据/密钥文件，轨迹读取全部委托 traces.py。
"""
import glob
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_HOST = "127.0.0.1"
CATALOG_TTL = 30.0
TRACE_DEFAULT_LIMIT = 120
TRACE_MAX_LIMIT = 600
MAX_POST_BYTES = 4096

PLATFORM_LABELS = {
    "agy": "Antigravity",
    "claude": "Claude Code",
    "codex": "Codex",
    "workbuddy": "WorkBuddy",
    "zcode": "ZCode",
    "dsh": "DeepSeek Harness (DSH)",
    "minimax": "MiniMax",
    "opencode": "OpenCode",
    "stepcode": "StepCode",
    "pi": "PI-Desktop",
    "unknown": "未知来源 (未记录 ID)",
}

ROOM = None
TRACES = None
_CATALOG_LOCK = threading.Lock()
_CATALOG = {"ts": 0.0, "data": {}, "loading": False}


def _load_sibling(name, filename):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(HERE, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def room_module():
    global ROOM
    if ROOM is None:
        ROOM = _load_sibling("native_room_ui_room", "room.py")
    return ROOM


def traces_module():
    global TRACES
    if TRACES is None:
        TRACES = _load_sibling("native_room_ui_traces", "traces.py")
    return TRACES


# ------------------------------------------------------------------ 会话元数据富化

def _norm_state(platform, status):
    raw = str(status or "").strip()
    low = raw.lower()
    if "openindesktop" in low:
        return "openInDesktop"
    if platform == "claude" and low in ("running", "busy", "active"):
        return "live"
    if "running" in low or "busy" in low or "executing" in low:
        return "busy"
    if platform in ("pi", "minimax") and not raw:
        return "pull"
    if platform == "agy" and "running" in low:
        return "busy"
    if low in ("", "none", "unknown"):
        return "idle"
    if "idle" in low or "completed" in low or "done" in low:
        return "idle"
    if "error" in low or "fail" in low:
        return "error"
    return low


def _catalog_from_record(record):
    out = {}

    def put(platform, sid, title=None, cwd=None, status=None, extra=None):
        if not platform or not sid:
            return
        key = "%s:%s" % (platform, sid)
        item = {
            "key": key,
            "platform": platform,
            "id": sid,
            "title": title or "",
            "cwd": cwd or "",
            "status": status or "",
            "state": _norm_state(platform, status),
        }
        item.update(extra or {})
        out[key] = item

    if not isinstance(record, dict):
        return out
    for s in ((record.get("antigravity") or {}).get("sessions") or []):
        if not isinstance(s, dict) or s.get("_error"):
            continue
        workspace = s.get("workspace")
        if isinstance(workspace, (list, tuple)):
            workspace = workspace[0] if workspace else ""
        status = s.get("status") or ""
        extra = {"activeInWindow": s.get("activeInWindow")}
        if s.get("activeInWindow") and _norm_state("agy", status) == "idle":
            extra["state"] = "live"
        put("agy", s.get("conversationId"), s.get("title"),
            workspace, status, extra)
    for t in ((record.get("codex") or {}).get("sessions") or []):
        if not isinstance(t, dict):
            continue
        put("codex", t.get("threadId"), t.get("title"), t.get("cwd"),
            t.get("status"),
            {"lastActivity": t.get("lastActivity")})
    for c in ((record.get("claude") or {}).get("sessions") or []):
        if not isinstance(c, dict):
            continue
        put("claude", c.get("sessionId") or c.get("pid"), c.get("name"),
            c.get("cwd"), c.get("status"),
            {"lastActivity": c.get("updatedAt"),
             "entrypoint": c.get("entrypoint")})
    harnesses = record.get("harnesses") or {}
    if isinstance(harnesses, dict):
        for platform, sessions in harnesses.items():
            if not isinstance(sessions, list):
                continue
            for s in sessions:
                if not isinstance(s, dict):
                    continue
                live = s.get("live") or {}
                status = s.get("status")
                if isinstance(live, dict) and live.get("available"):
                    status = status or "live"
                put(platform, s.get("id"), s.get("title"), s.get("cwd"),
                    status, {"lastActivity": s.get("lastActivity"),
                             "model": s.get("model"),
                             "mode": s.get("mode")})
    return out


def collect_session_catalog():
    """调用既有会话发现器（只读）生成 platform:id -> 元数据 映射。"""
    cmd = [sys.executable, os.path.join(HERE, "native-sessions.py"),
           "--fast"]
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=45,
                              creationflags=getattr(
                                  subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return {}
    if proc.returncode != 0:
        return {}
    try:
        record = json.loads(proc.stdout.decode("utf-8", errors="replace"))
    except Exception:
        return {}
    return _catalog_from_record(record)


def _catalog_worker():
    try:
        data = collect_session_catalog()
    except Exception:
        data = {}
    with _CATALOG_LOCK:
        _CATALOG["data"] = data or {}
        _CATALOG["ts"] = time.time()
        _CATALOG["loading"] = False


def refresh_catalog_sync():
    data = collect_session_catalog()
    with _CATALOG_LOCK:
        _CATALOG["data"] = data or {}
        _CATALOG["ts"] = time.time()
    return _CATALOG["data"]


def get_catalog(max_age=CATALOG_TTL):
    now = time.time()
    with _CATALOG_LOCK:
        fresh = (now - _CATALOG["ts"]) < max_age
        data = dict(_CATALOG["data"])
        should_start = not fresh and not _CATALOG["loading"]
        if should_start:
            _CATALOG["loading"] = True
    if should_start:
        threading.Thread(target=_catalog_worker, daemon=True).start()
    return data


def prewarm_catalog():
    with _CATALOG_LOCK:
        if _CATALOG["loading"]:
            return
        _CATALOG["loading"] = True
    threading.Thread(target=_catalog_worker, daemon=True).start()


def _claude_transcript_meta(sid):
    """只读扫描 ~/.claude/projects/**/<sid>.jsonl 提取冷会话标题与 cwd。"""
    sid = str(sid or "").strip()
    if (not sid or "/" in sid or "\\" in sid or ".." in sid
            or len(sid) > 128):
        return None
    try:
        root = getattr(traces_module(), "CLAUDE_ROOT", "") or ""
    except Exception:
        root = ""
    if not root or not os.path.isdir(root):
        return None
    matches = sorted(glob.glob(
        os.path.join(root, "**", sid + ".jsonl"), recursive=True))
    if not matches:
        return None
    title = ""
    agent = ""
    cwd = ""
    for path in matches:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    otype = obj.get("type")
                    if otype == "custom-title" and obj.get("customTitle"):
                        title = str(obj.get("customTitle"))
                    elif otype == "agent-name" and obj.get("agentName"):
                        agent = str(obj.get("agentName"))
                    if not cwd and obj.get("cwd"):
                        cwd = str(obj.get("cwd"))
        except OSError:
            continue
    return {"title": title or agent, "cwd": cwd}


def platform_label(platform, entrypoint=None):
    p = str(platform or "").strip()
    if p == "claude" and "desktop" in str(entrypoint or "").lower():
        return "Claude Desktop"
    if not p:
        return PLATFORM_LABELS["unknown"]
    return PLATFORM_LABELS.get(p, p)


def _role_is_default(role):
    text = str(role or "").strip()
    return not text or text == "member"


def _protocol_role(body):
    text = str(body or "")
    if "《需求契约" in text or "@shouxiang" in text:
        return "宦官（需求侧）"
    if "[EVIDENCE]" in text or "《工程裁决" in text:
        return "首相（工程侧）"
    return None


def _first_broadcast_sender(events):
    for event in events or []:
        if (int(event.get("seq") or 0) == 1
                and int(event.get("hop") or 0) == 1
                and not event.get("to")):
            return event.get("from") or ""
    return ""


def resolve_member_display_role(member, first_sender=None):
    raw = str((member or {}).get("role") or "").strip()
    if not _role_is_default(raw):
        return raw
    key = (member or {}).get("key") or ""
    if first_sender and key == first_sender:
        return "发起人 / 主控"
    if not (member or {}).get("push", True):
        return "拉取成员"
    return "协作成员"


def resolve_display_role(event, member=None, first_sender=None):
    explicit = str((event or {}).get("role") or "").strip()
    if not _role_is_default(explicit):
        return explicit
    if member:
        member_role = str(member.get("role") or "").strip()
        if not _role_is_default(member_role):
            return member_role
    proto = _protocol_role((event or {}).get("body"))
    if proto:
        return proto
    sender = str((event or {}).get("from") or "").strip()
    if not sender or sender.lower() == "unknown":
        return "未署名发送方"
    if ":" not in sender and member is None:
        return "未署名发送方"
    if first_sender and sender == first_sender:
        return "发起人 / 主控"
    if member is not None and not member.get("push", True):
        return "拉取成员"
    return "协作成员"


def enrich_events(events, members, first_sender=None):
    by_key = {m.get("key"): m for m in (members or [])}
    out = []
    for event in events or []:
        item = dict(event)
        member = by_key.get(event.get("from"))
        platform = str(event.get("from") or "").split(":", 1)[0]
        label = (member or {}).get("platformLabel") or platform_label(
            platform, (member or {}).get("entrypoint"))
        display_role = resolve_display_role(event, member, first_sender)
        item["role"] = display_role
        item["displayRole"] = display_role
        item["explicitRole"] = str(event.get("role") or "")
        item["platformLabel"] = label
        item["platformFullName"] = label
        out.append(item)
    return out


def enrich_members(room_mod, meta, cursors, catalog=None, first_sender=None):
    catalog = catalog or {}
    out = []
    for member in meta.get("members") or []:
        platform = member.get("platform") or ""
        sid = member.get("id") or ""
        key = member.get("key") or room_mod.member_key(platform, sid)
        info = dict(catalog.get(key) or {})
        push = bool(member.get("push", True))
        if not info:
            cold = _claude_transcript_meta(sid) if platform == "claude" \
                else None
            if cold is not None:
                info = {"title": cold.get("title") or "",
                        "cwd": cold.get("cwd") or "",
                        "status": "", "state": "unloaded"}
            else:
                info = {"title": "", "cwd": "", "status": "",
                        "state": "idle" if push else "pull"}
        role = member.get("role") or "member"
        label = platform_label(platform, info.get("entrypoint"))
        out.append({
            "key": key,
            "platform": platform,
            "id": sid,
            "role": role,
            "displayRole": resolve_member_display_role(
                {"key": key, "role": role, "push": push}, first_sender),
            "platformLabel": label,
            "platformFullName": label,
            "push": push,
            "title": info.get("title") or "",
            "cwd": info.get("cwd") or "",
            "status": info.get("status") or "",
            "state": info.get("state") or ("idle" if push else "pull"),
            "lastActivity": info.get("lastActivity"),
            "entrypoint": info.get("entrypoint"),
            "model": info.get("model"),
            "ack": int((cursors or {}).get(key) or 0),
            "joinedAt": member.get("joinedAt"),
        })
    return out


# ------------------------------------------------------------------ 独立窗口启动

def _find_app_browser():
    """查找本机 Edge / Chrome 可执行文件（优先 Edge）。"""
    override = os.environ.get("HCB_UI_BROWSER")
    if override and os.path.isfile(override):
        return override
    if os.name == "nt":
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER,
                         winreg.HKEY_LOCAL_MACHINE):
                for exe in ("msedge.exe", "chrome.exe"):
                    try:
                        key = winreg.OpenKey(
                            hive,
                            r"SOFTWARE\Microsoft\Windows\CurrentVersion"
                            r"\App Paths\%s" % exe)
                        val, _ = winreg.QueryValueEx(key, None)
                        winreg.CloseKey(key)
                        val = os.path.expandvars(str(val).strip('"'))
                        if val and os.path.isfile(val):
                            return val
                    except Exception:
                        continue
        except Exception:
            pass
    bases = []
    for env_name in ("PROGRAMFILES(X86)", "PROGRAMFILES",
                     "LOCALAPPDATA"):
        base = os.environ.get(env_name)
        if base:
            bases.append(base)
    rels = (
        ("Microsoft", "Edge", "Application", "msedge.exe"),
        ("Google", "Chrome", "Application", "chrome.exe"),
    )
    for base in bases:
        for rel in rels:
            candidate = os.path.join(base, *rel)
            if os.path.isfile(candidate):
                return candidate
    return None


def _launch_app_window(url):
    """用 Edge/Chrome 的 --app 独立窗口模式打开；找不到时回退浏览器标签。"""
    exe = _find_app_browser()
    if exe:
        args = [exe, "--app=%s" % url, "--new-window",
                "--window-size=1360,860"]
        try:
            subprocess.Popen(args,
                             creationflags=getattr(
                                 subprocess, "CREATE_NO_WINDOW", 0))
            return {"opened": "app", "browser": exe, "args": args}
        except OSError:
            pass
    try:
        webbrowser.open(url, new=1)
    except Exception:
        return {"opened": "failed"}
    return {"opened": "webbrowser"}


# ------------------------------------------------------------------ HTTP API

def _int_param(query, name, default=None):
    raw = (query.get(name) or [None])[0]
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except Exception:
        raise ValueError("invalid integer parameter %s" % name)


class RoomUIHandler(BaseHTTPRequestHandler):
    initial_room = None
    once_flag = False
    server_version = "PatchbayRoomUI/1"

    def log_message(self, fmt, *args):
        return

    def _send_bytes(self, status, body, ctype):
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_html(self, html):
        self._send_bytes(200, html.encode("utf-8"),
                         "text/html; charset=utf-8")

    def _maybe_once(self):
        if not getattr(self, "once_flag", False):
            return
        server = self.server
        threading.Thread(target=server.shutdown, daemon=True).start()

    def do_POST(self):
        try:
            self._route_post()
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": "internal_error",
                                  "detail": str(exc)})
        finally:
            self._maybe_once()

    def _local_origin_ok(self):
        try:
            port = self.server.server_address[1]
        except Exception:
            port = 0
        hosts = {"127.0.0.1:%d" % port, "localhost:%d" % port,
                 "[::1]:%d" % port}
        host = (self.headers.get("Host") or "").strip().lower()
        if host and host not in hosts:
            return False
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin:
            allowed = {"http://" + h for h in hosts}
            if origin.rstrip("/") not in allowed:
                return False
        return True

    def _read_json_body(self):
        raw_len = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_len)
        except Exception:
            raise ValueError("invalid_content_length")
        if length < 0 or length > MAX_POST_BYTES:
            raise ValueError("request_body_too_large")
        raw = self.rfile.read(length) if length else b""
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("invalid_json")
        if not isinstance(data, dict):
            raise ValueError("invalid_json")
        return data

    def _route_post(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        prefix = "/api/rooms/"
        if path.startswith(prefix):
            rest = path[len(prefix):]
            parts = rest.split("/")
            if len(parts) == 2 and parts[0] and parts[1] == "member-role":
                room = urllib.parse.unquote(parts[0])
                return self._member_role(room)
        return self._send_json(405, {"ok": False, "error": "method_not_allowed"})

    def _member_role(self, room):
        if not self._local_origin_ok():
            return self._send_json(403, {
                "ok": False, "error": "forbidden_origin"})
        room_mod = room_module()
        try:
            room_mod.validate_room_name(room)
        except Exception as exc:
            return self._send_json(400, {
                "ok": False, "error": "invalid_room_name",
                "detail": str(exc)})
        meta = room_mod.read_meta(room)
        if meta is None:
            return self._send_json(404, {
                "ok": False, "error": "room_not_found", "room": room})
        data = self._read_json_body()
        member = str(data.get("member") or "").strip()
        role = data.get("role")
        if not member:
            return self._send_json(400, {
                "ok": False, "error": "invalid_member"})
        keys = {m.get("key") or room_mod.member_key(
                    m.get("platform"), m.get("id"))
                for m in meta.get("members") or []}
        if member not in keys:
            return self._send_json(403, {
                "ok": False, "error": "member_not_in_room",
                "room": room, "member": member})
        if not isinstance(role, str):
            return self._send_json(400, {
                "ok": False, "error": "invalid_role"})
        try:
            entry = room_mod.set_member_role(room, member, role)
        except room_mod.RoomError as exc:
            return self._send_json(400, {
                "ok": False, "error": "invalid_role", "detail": str(exc)})
        try:
            first_sender = _first_broadcast_sender(room_mod.read_events(room))
        except Exception:
            first_sender = ""
        display_role = resolve_member_display_role(entry, first_sender)
        return self._send_json(200, {
            "ok": True, "action": "room", "status": "updated",
            "room": room, "member": member, "role": entry.get("role"),
            "displayRole": display_role,
            "detail": {"member": member, "role": entry.get("role"),
                       "displayRole": display_role}})

    def do_GET(self):
        try:
            self._route_get()
        except ValueError as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": "internal_error",
                                  "detail": str(exc)})
        finally:
            self._maybe_once()

    def _route_get(self):
        room_mod = room_module()
        traces = traces_module()
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        if path in ("/", "/index.html"):
            return self._send_html(PAGE_HTML)
        if path == "/api/rooms":
            return self._send_json(200, {
                "ok": True, "action": "room", "status": "received",
                "rooms": room_mod.list_rooms()})
        if path.startswith("/api/rooms/"):
            rest = path[len("/api/rooms/"):]
            parts = rest.split("/")
            if len(parts) == 1 and parts[0]:
                room = urllib.parse.unquote(parts[0])
                return self._room_detail(room_mod, room, query)
            if len(parts) == 2 and parts[0] and parts[1] == "member-trace":
                room = urllib.parse.unquote(parts[0])
                return self._member_trace(room_mod, traces, room, query)
        return self._send_json(404, {"ok": False, "error": "not_found"})

    def _room_detail(self, room_mod, room, query):
        try:
            room_mod.validate_room_name(room)
        except Exception as exc:
            return self._send_json(400, {
                "ok": False, "error": "invalid_room_name",
                "detail": str(exc)})
        meta = room_mod.read_meta(room)
        if meta is None:
            return self._send_json(404, {
                "ok": False, "error": "room_not_found", "room": room})
        since = _int_param(query, "since", 0) or 0
        try:
            events = room_mod.history_with_receipts(room, since=since)
            info = room_mod.room_info(room)
        except room_mod.RoomError as exc:
            return self._send_json(404, {
                "ok": False, "error": "room_not_found", "detail": str(exc)})
        cursors = {item["member"]: int(item.get("lastAckSeq") or 0)
                   for item in info.get("cursors") or []}
        all_events = room_mod.read_events(room) if since else events
        first_sender = _first_broadcast_sender(all_events)
        members = enrich_members(room_mod, meta, cursors, get_catalog(),
                                 first_sender=first_sender)
        enriched_events = enrich_events(events, members, first_sender)
        return self._send_json(200, {
            "ok": True,
            "action": "room",
            "status": "received",
            "room": room,
            "meta": meta,
            "cursors": cursors,
            "members": members,
            "events": enriched_events,
            "lastSeq": info.get("lastSeq") or 0,
            "serverTime": int(time.time() * 1000),
        })

    def _member_trace(self, room_mod, traces, room, query):
        try:
            room_mod.validate_room_name(room)
        except Exception as exc:
            return self._send_json(400, {
                "ok": False, "error": "invalid_room_name",
                "detail": str(exc)})
        meta = room_mod.read_meta(room)
        if meta is None:
            return self._send_json(404, {
                "ok": False, "error": "room_not_found", "room": room})
        member = (query.get("member") or [""])[0].strip()
        if not member:
            platform = (query.get("platform") or [""])[0].strip()
            sid = (query.get("id") or [""])[0].strip()
            if platform and sid:
                member = "%s:%s" % (platform, sid)
        if not member or ":" not in member:
            return self._send_json(400, {
                "ok": False, "error": "invalid_member"})
        platform, _, sid = member.partition(":")
        platform, sid = platform.strip(), sid.strip()
        allowed = set()
        for item in meta.get("members") or []:
            allowed.add(item.get("key") or room_mod.member_key(
                item.get("platform"), item.get("id")))
        try:
            for event in room_mod.read_events(room):
                if event.get("from"):
                    allowed.add(event["from"])
        except Exception:
            pass
        if member not in allowed:
            return self._send_json(403, {
                "ok": False, "error": "member_not_in_room",
                "room": room, "member": member})
        if not platform or not sid:
            return self._send_json(400, {
                "ok": False, "error": "invalid_member"})
        limit = _int_param(query, "limit", TRACE_DEFAULT_LIMIT)
        if limit <= 0:
            limit = TRACE_DEFAULT_LIMIT
        limit = min(limit, TRACE_MAX_LIMIT)
        around = _int_param(query, "around_ts", None)
        since_ts = _int_param(query, "since_ts", None)
        until_ts = _int_param(query, "until_ts", None)
        result = traces.read_member_trace(
            platform, sid, limit=limit, around_ts=around,
            since_ts=since_ts, until_ts=until_ts)
        if not result.get("ok"):
            code = 404 if "unsupported" in str(result.get("error")) else 400
            payload = dict(result)
            payload["room"] = room
            payload["member"] = member
            return self._send_json(code, payload)
        payload = dict(result)
        payload["room"] = room
        payload["member"] = member
        return self._send_json(200, payload)


def make_server(host=DEFAULT_HOST, port=0, room=None, once=False):
    attrs = {"initial_room": room, "once_flag": bool(once)}
    handler = type("BoundRoomUIHandler", (RoomUIHandler,), attrs)
    httpd = ThreadingHTTPServer((host, int(port)), handler)
    httpd.daemon_threads = True
    httpd.room = room
    httpd.once = bool(once)
    return httpd


def server_url(host, port, room=None):
    base = "http://%s:%d/" % (host, port)
    if room:
        base += "?room=" + urllib.parse.quote(room)
    return base


def serve(room=None, host=DEFAULT_HOST, port=0, open_window=True,
          once=False):
    httpd = make_server(host=host, port=port, room=room, once=once)
    actual_port = httpd.server_address[1]
    url = server_url(host, actual_port, room)
    prewarm_catalog()
    launch = None
    if open_window:
        launch = _launch_app_window(url)
    payload = {"ok": True, "action": "room", "status": "serving",
               "url": url, "room": room}
    if launch:
        payload["window"] = launch
    print(json.dumps(payload, ensure_ascii=False), flush=True)
    try:
        httpd.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return payload


# ------------------------------------------------------------------ 内嵌单文件 UI

PAGE_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Patchbay 群聊监控台</title>
<style>
:root{
  --bg:#0d1117;--bg2:#111822;--panel:#161d29;--panel2:#1b2433;
  --line:#263043;--text:#e6edf7;--muted:#8fa1bb;--dim:#6b7c96;
  --acc:#4f8cff;--ok:#3fb950;--warn:#d29922;--err:#f85149;--purple:#a371f7;
  --cyan:#39c5cf;--orange:#e8833a;--green:#3fb950;--pink:#db61a2;
}
@media (prefers-color-scheme: light){
  :root{--bg:#f4f6fa;--bg2:#ffffff;--panel:#ffffff;--panel2:#f0f3f8;
    --line:#d7deea;--text:#1b2433;--muted:#5b6b82;--dim:#7c8ca3;}
}
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{background:var(--bg);color:var(--text);font:13px/1.55 "Segoe UI","Microsoft YaHei",system-ui,sans-serif;display:flex;flex-direction:column;overflow:hidden}
button{font:inherit;color:inherit;cursor:pointer}
.topbar{height:46px;display:flex;align-items:center;gap:12px;padding:0 14px;background:var(--panel);border-bottom:1px solid var(--line);flex:0 0 auto}
.brand{font-weight:700;font-size:14px;letter-spacing:.2px}
.room-title{font-weight:600;color:var(--acc)}
.room-topic{color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:40vw}
.top-spacer{flex:1}
.live-dot{display:inline-flex;align-items:center;gap:6px;color:var(--ok);font-size:12px}
.live-dot i{width:8px;height:8px;border-radius:50%;background:var(--ok);box-shadow:0 0 8px var(--ok);display:inline-block}
.btn{background:var(--panel2);border:1px solid var(--line);border-radius:6px;padding:4px 10px;font-size:12px;color:var(--text)}
.btn:hover{border-color:var(--acc);color:var(--acc)}
.btn.small{padding:2px 7px;font-size:11px}
.layout{flex:1;display:flex;min-height:0}
.left{width:220px;flex:0 0 220px;background:var(--bg2);border-right:1px solid var(--line);display:flex;flex-direction:column;min-height:0}
.panel-head{padding:10px 12px;font-size:11px;letter-spacing:.8px;text-transform:uppercase;color:var(--dim);border-bottom:1px solid var(--line)}
.search{margin:8px 10px;padding:6px 8px;background:var(--panel);border:1px solid var(--line);border-radius:6px;color:var(--text);font:inherit;font-size:12px;outline:none}
.search:focus{border-color:var(--acc)}
.room-list{flex:1;overflow:auto;padding:4px 6px}
.room-item{padding:8px 9px;border-radius:7px;margin-bottom:4px;cursor:pointer;border:1px solid transparent}
.room-item:hover{background:var(--panel)}
.room-item.active{background:var(--panel2);border-color:var(--acc)}
.room-item .rname{font-weight:600;display:flex;justify-content:space-between;gap:6px}
.room-item .rsub{color:var(--muted);font-size:11px;margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.count-pill{background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:0 7px;font-size:10px;color:var(--muted);height:18px;line-height:17px}
.center{flex:1;display:flex;flex-direction:column;min-width:0;min-height:0}
.room-head{padding:10px 16px;border-bottom:1px solid var(--line);background:var(--bg2);display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;flex:0 0 auto}
.room-head h1{font-size:15px;margin:0}
.room-meta{color:var(--muted);font-size:12px}
.member-strip{display:flex;flex-wrap:wrap;gap:6px}
.chip{display:inline-flex;align-items:center;gap:5px;border:1px solid var(--line);background:var(--panel);border-radius:12px;padding:1px 8px;font-size:11px;color:var(--muted)}
.chip b{color:var(--text);font-weight:600}
.timeline{flex:1;overflow-y:auto;padding:14px 16px 40px;min-height:0;scroll-behavior:smooth}
.empty{color:var(--muted);text-align:center;padding:40px 10px}
.msg{background:var(--panel);border:1px solid var(--line);border-left:4px solid var(--plat-color,var(--line));border-radius:10px;padding:10px 12px;margin-bottom:10px}
.msg[data-plat="agy"]{--plat-color:#2f6feb}
.msg[data-plat="claude"]{--plat-color:#e8833a}
.msg[data-plat="codex"]{--plat-color:#2ea043}
.msg[data-plat="workbuddy"]{--plat-color:#8250df}
.msg[data-plat="zcode"]{--plat-color:#0f8f9c}
.msg[data-plat="dsh"]{--plat-color:#b45f06}
.msg[data-plat="minimax"]{--plat-color:#c93c8f}
.msg[data-plat="opencode"]{--plat-color:#4c8c4a}
.msg[data-plat="stepcode"]{--plat-color:#8b5cf6}
.msg[data-plat="pi"]{--plat-color:#0e7490}
.msg[data-plat="unknown"]{--plat-color:#57606a}
.msg.flash{animation:flash 1.2s ease-out}
@keyframes flash{from{border-color:var(--acc)}to{border-color:var(--line)}}
.msg-head{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;margin-bottom:6px}
.msg-avatar{width:26px;height:26px;border-radius:50%;display:inline-flex;align-items:center;justify-content:center;flex:0 0 auto;font-weight:800;font-size:13px;line-height:1;color:#fff;background:var(--plat-color,#57606a)}
.seq{color:var(--dim);font-family:Consolas,monospace;font-size:11px}
.badge{display:inline-block;border-radius:4px;padding:1px 6px;font-size:10px;font-weight:700;letter-spacing:.4px;color:#fff;background:#555}
.b-agy{background:#2f6feb}.b-claude{background:#e8833a}.b-codex{background:#2ea043}
.b-workbuddy{background:#8250df}.b-zcode{background:#0f8f9c}
.b-dsh{background:#b45f06}.b-minimax{background:#c93c8f}.b-opencode{background:#4c8c4a}
.b-stepcode{background:#8b5cf6}.b-pi{background:#0e7490}.b-unknown{background:#57606a}
.member-name{font-weight:600}
.member-id{color:var(--dim);font-family:Consolas,monospace;font-size:11px}
.role-badge{display:inline-flex;align-items:center;gap:3px;border-radius:8px;padding:3px 10px;font-size:14px;font-weight:800;border:1px solid var(--line);background:var(--panel2);color:var(--text);max-width:100%;white-space:normal;overflow-wrap:anywhere}
.role-badge.r-lead{color:#fff;background:#b8451f;border-color:#e8833a}
.role-badge.r-exec{color:#fff;background:#1c5f8a;border-color:#39c5cf}
.role-badge.r-review{color:#fff;background:#4d3b8f;border-color:#a371f7}
.role-badge.r-requirement{color:#1b2433;background:#e6c35c;border-color:#d29922}
.role-badge.r-engineering{color:#fff;background:#215e3a;border-color:#3fb950}
.role-badge.r-arch{color:#fff;background:#6b3fa0;border-color:#a371f7}
.role-badge.r-test{color:#1b2433;background:#8fd3a8;border-color:#3fb950}
.role-badge.r-pull{color:#fff;background:#4b5563;border-color:#8fa1bb}
.role-badge.r-collab{color:#fff;background:#2f6feb;border-color:#4f8cff}
.role-badge.r-unknown{color:var(--muted);background:var(--panel2);border:1px dashed #57606a}
.role-badge.r-member{color:var(--muted);background:var(--panel2)}
.plat-name{font-weight:700;font-size:13px;color:var(--text)}
.plat-agy{color:#6ea8fe}.plat-claude{color:#f0a35e}.plat-codex{color:#6fdc8c}
.plat-workbuddy{color:#c297ff}.plat-zcode{color:#5fd7e0}.plat-dsh{color:#e0a35a}
.plat-minimax{color:#f08cc0}.plat-opencode{color:#8ed18a}.plat-stepcode{color:#c4b5fd}.plat-pi{color:#67c7e0}
.msg-meta{display:flex;flex-wrap:wrap;align-items:center;gap:4px 8px;margin-top:4px;color:var(--dim);font-size:11px}
.role-filter-bar{display:flex;flex-wrap:wrap;gap:5px;padding:6px 16px;border-bottom:1px solid var(--line);background:var(--bg2);flex:0 0 auto}
.role-pill{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:1px 9px;font-size:11px;color:var(--muted)}
.role-pill.active{color:#fff;background:var(--acc);border-color:var(--acc)}
.msg.filtered-out{display:none}
.member-role-row{margin-top:4px}
.role-editor{margin-top:6px;padding:6px;border:1px dashed var(--line);border-radius:7px;background:var(--bg2)}
.role-presets{display:flex;flex-wrap:wrap;gap:4px;margin-bottom:5px}
.role-preset{font-size:10px;padding:1px 6px}
.role-input{width:100%;padding:4px 6px;border:1px solid var(--line);border-radius:5px;background:var(--panel);color:var(--text);font:inherit;font-size:12px;margin-bottom:4px}
.role-error{color:var(--err);font-size:11px;margin-top:3px}
.msg-tag{font-size:10px;color:var(--muted);border:1px solid var(--line);border-radius:4px;padding:0 5px}
.msg-tag.to{color:var(--warn);border-color:var(--warn)}
.msg-time{color:var(--dim);font-size:11px;margin-left:auto}
.reply-link{color:var(--acc);font-size:11px;text-decoration:none;cursor:pointer}
.msg-body{white-space:pre-wrap;word-break:break-word;font-size:13px;line-height:1.65}
.msg-tools{display:flex;justify-content:flex-end;margin-top:4px}
details.fold{margin-top:6px;border:1px solid var(--line);border-radius:7px;background:var(--bg2)}
details.fold>summary{cursor:pointer;padding:5px 9px;font-size:12px;color:var(--muted);list-style:none;user-select:none}
details.fold>summary::-webkit-details-marker{display:none}
details.fold>summary:hover{color:var(--acc)}
details.fold[open]>summary{border-bottom:1px solid var(--line);color:var(--text)}
.fold-body{padding:8px 10px}
.trace-bar{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:6px;color:var(--muted);font-size:11px}
.trace-bar .spacer{flex:1}
.step{border:1px solid var(--line);border-radius:6px;margin:5px 0;background:var(--panel)}
.step>summary{cursor:pointer;padding:5px 8px;display:flex;align-items:center;gap:6px;list-style:none;user-select:none;font-size:12px}
.step>summary::-webkit-details-marker{display:none}
.step-title{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.step-side{color:var(--dim);font-size:10px;white-space:nowrap}
.step-content{margin:0;padding:8px 10px;border-top:1px solid var(--line);white-space:pre-wrap;word-break:break-word;font:11.5px/1.55 Consolas,"Cascadia Mono",monospace;max-height:420px;overflow:auto}
.k{font-size:11px;padding:0 5px;border-radius:4px;border:1px solid var(--line);color:var(--muted);white-space:nowrap}
.k-thinking{color:var(--purple);border-color:var(--purple)}
.k-tool_call{color:var(--acc);border-color:var(--acc)}
.k-tool_result{color:var(--ok);border-color:var(--ok)}
.k-user{color:var(--cyan);border-color:var(--cyan)}
.k-assistant{color:var(--orange);border-color:var(--orange)}
.k-error{color:var(--err);border-color:var(--err)}
.k-system{color:var(--dim)}
.receipt-row{display:flex;flex-wrap:wrap;gap:6px;align-items:center;padding:4px 0;border-bottom:1px dashed var(--line);font-size:12px}
.receipt-row:last-child{border-bottom:0}
.receipt-hint{flex-basis:100%;color:var(--warn);font-size:11px}
.d-sent{color:var(--ok)}.d-queued{color:var(--warn)}.d-failed{color:var(--err)}.d-stored_for_pull,.d-stored_pull_only{color:var(--muted)}.d-unknown{color:var(--warn)}
.right{width:420px;flex:0 0 420px;background:var(--bg2);border-left:1px solid var(--line);display:flex;flex-direction:column;min-height:0}
.right.collapsed{display:none}
.right-head{display:flex;align-items:center;justify-content:space-between;padding:8px 12px;border-bottom:1px solid var(--line);font-size:12px;color:var(--muted)}
.right-head-actions{display:flex;align-items:center;gap:6px}
.right-close-btn{display:none}
.member-list{flex:1;overflow:auto;padding:8px 10px}
.member-card{background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:9px 10px;margin-bottom:9px}
.member-head{display:flex;align-items:center;flex-wrap:wrap;gap:6px}
.m-title{font-weight:600;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.m-state{font-size:10px;border:1px solid var(--line);border-radius:8px;padding:0 6px;color:var(--muted)}
.st-live,.st-openInDesktop{color:var(--ok);border-color:var(--ok)}
.st-busy{color:var(--warn);border-color:var(--warn)}
.st-pull{color:var(--purple);border-color:var(--purple)}
.st-error{color:var(--err);border-color:var(--err)}
.st-unloaded{color:var(--dim);border-color:var(--dim)}
.trace-unavailable{margin-top:6px;padding:5px 9px;border:1px dashed var(--line);border-radius:7px;font-size:11px;color:var(--dim)}
.member-sub{color:var(--muted);font-size:11px;margin-top:3px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.member-meta{display:flex;justify-content:space-between;gap:8px;color:var(--dim);font-size:10px;margin-top:2px}
.filter-bar{display:flex;flex-wrap:wrap;gap:4px;margin-bottom:6px}
.filter-btn{background:transparent;border:1px solid var(--line);border-radius:10px;padding:1px 7px;font-size:10px;color:var(--muted)}
.filter-btn.active{color:var(--acc);border-color:var(--acc)}
.hidden{display:none!important}
@media (max-width: 1080px){
  .left{width:170px;flex-basis:170px}
  .right{position:fixed;right:0;top:46px;bottom:0;width:min(440px,92vw);z-index:20;box-shadow:-8px 0 24px rgba(0,0,0,.35)}
  .right-close-btn{display:inline-flex}
}
</style>
</head>
<body>
<div class="topbar">
  <span class="brand">Patchbay 群聊监控台</span>
  <span class="room-title" id="topRoom">—</span>
  <span class="room-topic" id="topTopic"></span>
  <span class="top-spacer"></span>
  <span class="live-dot"><i></i><span id="liveText">实时同步中</span></span>
  <button class="btn small" id="refreshBtn">刷新</button>
  <button class="btn small" id="toggleRight">成员透视</button>
</div>
<div class="layout">
  <aside class="left">
    <div class="panel-head">房间列表</div>
    <input class="search" id="roomSearch" placeholder="搜索房间…">
    <div class="room-list" id="roomList"></div>
  </aside>
  <main class="center">
    <div class="room-head">
      <h1 id="roomName">请选择房间</h1>
      <span class="room-meta" id="roomMeta"></span>
      <div class="member-strip" id="memberStrip"></div>
    </div>
    <div class="role-filter-bar" id="roleFilterBar"></div>
    <div class="timeline" id="timeline"><div class="empty">正在加载…</div></div>
  </main>
  <aside class="right" id="rightPanel">
    <div class="right-head"><span>房间成员执行透视</span><span class="right-head-actions"><span id="memberCount"></span><button class="btn small right-close-btn" id="closeRight" title="收起成员透视抽屉">✕ 收起</button></span></div>
    <div class="member-list" id="memberList"></div>
  </aside>
</div>
<script>
(function(){
"use strict";
var state={
  room:null, rooms:[], lastSeq:0, meta:null, members:[], cursors:{},
  activeFilters:{}, loadedLimit:{}, pollTimer:null, lastTsByMember:{},
  traceCache:{}, roomToken:0, search:"", narrow:false, roleFilter:""
};
var PLAT={agy:"Antigravity",claude:"Claude Code",codex:"Codex",zcode:"ZCode",
  dsh:"DeepSeek Harness (DSH)",minimax:"MiniMax",opencode:"OpenCode",
  stepcode:"StepCode",pi:"PI-Desktop","workbuddy":"WorkBuddy",
  unknown:"未知来源 (未记录 ID)"};
var PLAT_SHORT={agy:"AGY",claude:"CLAUDE",codex:"CODEX",zcode:"ZCODE",
  dsh:"DSH",minimax:"MINIMAX",opencode:"OPENCODE",stepcode:"STEPCODE",
  pi:"PI","workbuddy":"WORKBUDDY"};
var PLAT_AVATAR={agy:"A",claude:"C",codex:"X","workbuddy":"W",zcode:"Z",
  dsh:"D",minimax:"M",opencode:"O",stepcode:"S",pi:"P",unknown:"?"};
function platAvatar(p){return PLAT_AVATAR[p]||"?";}
var ROLE_PRESETS=["主控","开发执行","代码审查","架构师","宦官(需求)",
  "首相(工程)","测试验收"];
var ROLE_STYLES=[
  {re:/主控|发起人|协调/,icon:"🎯",cls:"r-lead"},
  {re:/执行|开发/,icon:"🛠️",cls:"r-exec"},
  {re:/审查|审核/,icon:"🔍",cls:"r-review"},
  {re:/宦官|需求/,icon:"📜",cls:"r-requirement"},
  {re:/首相|工程/,icon:"⚖️",cls:"r-engineering"},
  {re:/架构/,icon:"🏗️",cls:"r-arch"},
  {re:/测试|验收/,icon:"🧪",cls:"r-test"},
  {re:/拉取/,icon:"📥",cls:"r-pull"},
  {re:/未署名|未知/,icon:"❓",cls:"r-unknown"},
  {re:/协作/,icon:"🤝",cls:"r-collab"}
];
function $(id){return document.getElementById(id);}
function esc(s){return String(s==null?"":s).replace(/[&<>"']/g,function(c){
  return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];});}
function platOf(key){var p=String(key||"").split(":")[0]||"unknown";return PLAT[p]?p:"unknown";}
function sidOf(key){var p=String(key||"").split(":");return p.length>1?p.slice(1).join(":"):key;}
function shortId(id){id=String(id||"");return id.length>12?id.slice(0,8)+"…"+id.slice(-4):id;}
function platLabel(p){return PLAT[p]||(p?String(p):PLAT.unknown);}
function platShort(p){return PLAT_SHORT[p]||String(p||"UNKNOWN").toUpperCase();}
function badge(p){return '<span class="badge b-'+esc(p)+'">'+esc(platShort(p))+'</span>';}
function isDefaultRole(r){r=String(r||"").trim();return !r||r==="member";}
function roleStyle(role){
  var r=String(role||"");
  for(var i=0;i<ROLE_STYLES.length;i++){
    if(ROLE_STYLES[i].re.test(r))return ROLE_STYLES[i];
  }
  return {icon:"🤖",cls:"r-member"};
}
function roleBadgeHtml(role){
  var text=String(role||"协作成员");
  var st=roleStyle(text);
  return '<span class="role-badge '+st.cls+'">'+st.icon+' '+esc(text)+'</span>';
}
function protocolRole(body){
  var t=String(body||"");
  if(t.indexOf("《需求契约")>=0||t.indexOf("@shouxiang")>=0)return "宦官（需求侧）";
  if(t.indexOf("[EVIDENCE]")>=0||t.indexOf("《工程裁决")>=0)return "首相（工程侧）";
  return null;
}
function firstBroadcastSender(){
  var evs=state.eventsRef||[];
  for(var i=0;i<evs.length;i++){
    var e=evs[i];
    if(Number(e.seq)===1&&Number(e.hop||1)===1&&(!e.to||!e.to.length))return e.from||"";
  }
  return "";
}
function inferredMemberRole(m){
  var key=(m&&m["key"])||"";
  if(key&&key===firstBroadcastSender())return "发起人 / 主控";
  if(m&&m.push===false)return "拉取成员";
  return "协作成员";
}
function resolveMemberRole(m){
  if(!m)return "协作成员";
  var r=m.displayRole||m.role;
  if(!isDefaultRole(r))return r;
  return inferredMemberRole(m);
}
function resolveEventRole(e){
  if(e&&e.displayRole&&!isDefaultRole(e.displayRole))return e.displayRole;
  if(e&&e.role&&!isDefaultRole(e.role))return e.role;
  var from=String((e&&e.from)||"").trim();
  var isUnknown=!from||from.toLowerCase()==="unknown";
  var m=isUnknown?null:memberInfo(from);
  if(m&&!isDefaultRole(m.displayRole||m.role))return m.displayRole||m.role;
  var p=protocolRole(e&&e.body);
  if(p)return p;
  if(isUnknown)return "未署名发送方";
  if(!m&&from.indexOf(":")<0)return "未署名发送方";
  if(from&&from===firstBroadcastSender())return "发起人 / 主控";
  if(m&&m.push===false)return "拉取成员";
  return "协作成员";
}
function memberInfo(key){
  for(var i=0;i<state.members.length;i++){if(state.members[i]["key"]===key)return state.members[i];}
  return null;
}
function memberName(key){
  var m=memberInfo(key);var p=platOf(key);
  if(m&&m.title)return m.title;
  return platLabel(p)+" · "+shortId(sidOf(key));
}
function fmtTime(ts){
  if(!ts)return "";
  var d=new Date(ts);if(isNaN(d.getTime()))return String(ts);
  function z(n){return n<10?"0"+n:""+n;}
  return d.getFullYear()+"-"+z(d.getMonth()+1)+"-"+z(d.getDate())+" "+z(d.getHours())+":"+z(d.getMinutes())+":"+z(d.getSeconds());
}
function tsMsOf(ts){if(!ts)return null;var t=new Date(ts).getTime();return isNaN(t)?null:t;}
function eventTsMs(e){
  if(e.ts){var t=tsMsOf(e.ts);if(t!==null)return t;}
  if(e.tsMs)return Number(e.tsMs);return null;
}
function errorText(err){return '<div class="empty">加载失败：'+esc(err)+'</div>';}

async function fetchJSON(url){
  var res=await fetch(url,{cache:"no-store"});
  var data=null;try{data=await res.json();}catch(e){}
  if(!res.ok||!data||data.ok===false){
    var msg=(data&&(data.error||data.detail))||("HTTP "+res.status);
    throw new Error(typeof msg==="string"?msg:JSON.stringify(msg));
  }
  return data;
}

async function loadRooms(){
  try{
    var data=await fetchJSON("/api/rooms");
    state.rooms=data.rooms||[];
    renderRooms();
    return state.rooms;
  }catch(e){$("roomList").innerHTML=errorText(e.message);return [];}
}
function renderRooms(){
  var q=state.search.toLowerCase();
  var html="";
  state.rooms.filter(function(r){return !q||r.room.toLowerCase().indexOf(q)>=0||String(r.topic||"").toLowerCase().indexOf(q)>=0;})
  .forEach(function(r){
    html+='<div class="room-item'+(r.room===state.room?" active":"")+'" data-room="'+esc(r.room)+'">'+
      '<div class="rname"><span>'+esc(r.room)+'</span><span class="count-pill">#'+esc(r.lastSeq)+'</span></div>'+
      '<div class="rsub">'+esc(r.topic||"（无 topic）")+' · '+esc(r.members)+' 成员</div></div>';
  });
  $("roomList").innerHTML=html||'<div class="empty">没有匹配的房间</div>';
}
function updateRoomItem(room,lastSeq){
  state.rooms.forEach(function(r){if(r.room===room&&lastSeq>r.lastSeq)r.lastSeq=lastSeq;});
  renderRooms();
}

function updateMemberStrip(){
  var html="";
  state.members.forEach(function(m){
    html+='<span class="chip" title="'+esc(m.id)+'">'+badge(m.platform)+'<b>'+esc(m.title||shortId(m.id))+'</b>'+
      roleBadgeHtml(resolveMemberRole(m))+
      '<span>'+esc(m.state||"idle")+'</span></span>';
  });
  $("memberStrip").innerHTML=html;
}
function renderRoleFilters(){
  var bar=$("roleFilterBar");if(!bar)return;
  var roles=[];var seen={};
  function addRole(r){
    r=String(r||"").trim();if(!r||seen[r])return;
    seen[r]=true;roles.push(r);
  }
  (state.members||[]).forEach(function(m){addRole(resolveMemberRole(m));});
  var tl=$("timeline");
  if(tl){
    tl.querySelectorAll(".msg[data-role]").forEach(function(el){
      addRole(el.getAttribute("data-role"));
    });
  }
  (state.eventsRef||[]).forEach(function(e){if(e)addRole(e.displayRole);});
  if(state.roleFilter&&!seen[state.roleFilter])state.roleFilter="";
  var html='<button class="role-pill'+(!state.roleFilter?' active':'')+'" data-role="">全部角色</button>';
  roles.forEach(function(r){
    var st=roleStyle(r);
    html+='<button class="role-pill'+(state.roleFilter===r?' active':'')+'" data-role="'+esc(r)+'">'+st.icon+' '+esc(r)+'</button>';
  });
  bar.innerHTML=html;
}
function applyRoleFilter(){
  var role=state.roleFilter||"";
  var tl=$("timeline");if(!tl)return;
  tl.querySelectorAll(".msg").forEach(function(el){
    var r=el.getAttribute("data-role")||"";
    el.classList.toggle("filtered-out",!!role&&r!==role);
  });
}
function refreshMessageRoles(members){
  var tl=$("timeline");if(!tl)return;
  (members||[]).forEach(function(m){
    var key=m["key"]||"";if(!key)return;
    var role=resolveMemberRole(m);
    var st=roleStyle(role);
    tl.querySelectorAll('.msg[data-from="'+cssEsc(key)+'"]').forEach(function(el){
      if(String(el.getAttribute("data-explicit-role")||"").trim())return;
      el.setAttribute("data-role",role);
      var badgeEl=el.querySelector(".role-badge");
      if(badgeEl){
        badgeEl.textContent=st.icon+" "+role;
        badgeEl.className="role-badge "+st.cls;
      }
    });
    (state.eventsRef||[]).forEach(function(e){
      if(!e||String(e.from||"")!==key)return;
      var ex=String(e.explicitRole||"").trim();
      if(ex&&!isDefaultRole(ex))return;
      e.displayRole=role;
    });
  });
}

function finiteInt(v){
  if(typeof v==="number")return Number.isFinite(v)&&Math.floor(v)===v?v:null;
  if(typeof v!=="string"||!/^-?\d+$/.test(v))return null;
  var n=Number(v);return Number.isFinite(n)&&Math.floor(n)===n?n:null;
}
function queryIntAttr(raw){
  var n=finiteInt(raw);return n===null?null:String(n);
}
function prevSameMemberTs(key,ts){
  var prev=state.lastTsByMember[key];
  if(ts!==null&&ts!==undefined)state.lastTsByMember[key]=ts;
  return typeof prev==="number"&&!isNaN(prev)&&Number.isFinite(prev)?prev:null;
}
function msgTimeWindow(prev,ts){
  var p=finiteInt(prev),t=finiteInt(ts);
  if(t===null)return {start:p,end:null};
  var floor=t-600000;
  var start=p!==null?Math.max(p,floor):t-300000;
  if(!Number.isFinite(start))start=t-300000;
  var end=t+5000;
  if(!Number.isFinite(end))end=null;
  return {start:start,end:end};
}
function intAttr(v){var n=finiteInt(v);return n===null?"":String(n);}
function buildMsgTraceUrl(member,start,end,limit,windowed){
  var url="/api/rooms/"+encodeURIComponent(state.room)+"/member-trace?member="+encodeURIComponent(member)+"&limit="+(limit||300);
  if(windowed!==false){
    var s=queryIntAttr(start),e=queryIntAttr(end);
    if(s!==null)url+="&since_ts="+encodeURIComponent(s);
    if(e!==null)url+="&until_ts="+encodeURIComponent(e);
  }
  return url;
}
function traceEmptyHtml(member){
  return '<div class="empty">该时间窗内未匹配到执行步骤（可能来自外部终端，或本地时钟存在偏差）。</div>'+
    '<div style="text-align:center;margin-top:8px"><button class="btn small load-recent-btn" data-member="'+esc(member)+'">加载该成员最近 30 步执行记录</button></div>';
}

var STEP_LABELS={thinking:"内部思考",tool_call:"调用工具",tool_result:"工具返回",
  user:"用户/入站指令",assistant:"角色输出",error:"错误",system:"系统"};
function stepHtml(step,idx){
  var kind=step.kind||"system";
  var icon={thinking:"💭",tool_call:"🔧",tool_result:"📤",user:"👤",assistant:"💬",error:"⚠️",system:"⚙️"}[kind]||"•";
  var side=[];
  if(step.status)side.push(step.status);
  if(step.ts)side.push((step.ts||"").replace("T"," ").slice(11,19)||step.ts);
  return '<details class="step" data-kind="'+esc(kind)+'"><summary>'+
    '<span class="k k-'+esc(kind)+'">'+icon+' '+esc(STEP_LABELS[kind]||kind)+'</span>'+
    '<span class="step-title">'+esc(step.title||kind)+'</span>'+
    '<span class="step-side">'+esc(side.join(" · "))+'</span></summary>'+
    '<pre class="step-content">'+esc(step.content||"")+'</pre></details>';
}
function stepsHtml(steps){
  if(!steps||!steps.length)return '<div class="empty">该筛选条件下没有步骤</div>';
  var out="";
  steps.forEach(function(s,i){out+=stepHtml(s,i);});
  return out;
}
function traceToolbar(containerSel,extra){
  return '<div class="trace-bar"><span class="trace-count"></span><span class="spacer"></span>'+
    '<button class="btn small expand-all-btn">全部展开</button>'+
    '<button class="btn small collapse-all-btn">全部折叠</button>'+ (extra||"") +'</div>';
}
function setAllSteps(scope,open){
  if(!scope)return;
  scope.querySelectorAll("details.step").forEach(function(d){d.open=open;});
}
function applyFilter(scope,filter){
  if(!scope)return;
  scope.querySelectorAll("details.step").forEach(function(d){
    var k=d.getAttribute("data-kind");
    var show=(filter==="all")||(filter==="dialogue"?(k==="user"||k==="assistant"||k==="error"||k==="system"):k===filter);
    d.classList.toggle("hidden",!show);
  });
}

function eventHtml(e){
  var key=e.from||"unknown";
  var platform=platOf(key);
  var memberSid=sidOf(key);
  var hasMember=platform!=="unknown"&&key.indexOf(":")>0&&memberSid&&memberSid!=="unknown";
  var ts=eventTsMs(e);
  var prev=prevSameMemberTs(key,ts);
  var win=msgTimeWindow(prev,ts);
  var start=win.start,end=win.end;
  var displayRole=resolveEventRole(e);
  var explicitRole=String(e.explicitRole||"").trim();
  var explicitAttr=(explicitRole&&!isDefaultRole(explicitRole))?explicitRole:"";
  var platformName=e.platformLabel||e.platformFullName||platLabel(platform);
  var mem=memberInfo(key);
  var sessionTitle=(mem&&mem.title)?('<span class="session-title">会话: '+esc(mem.title)+'</span>'):"";
  var tags="";
  if(e.hop)tags+='<span class="msg-tag">hop '+esc(e.hop)+'/'+esc(e.maxHops)+'</span>';
  if(e.to&&e.to.length)tags+='<span class="msg-tag to">→ '+e.to.map(function(t){return "@"+esc(t);}).join(" ")+'</span>';
  var replyHtml="";
  if(e.replyTo){
    var parentSeq=null;
    for(var i=0;i<state.eventsRef.length;i++){if(state.eventsRef[i].eventId===e.replyTo){parentSeq=state.eventsRef[i].seq;break;}}
    replyHtml='<a class="reply-link" data-reply-seq="'+esc(parentSeq||"")+'">↩ 回复 '+(parentSeq?("#"+parentSeq):"事件")+'</a>';
  }
  var traceHtml=hasMember?
    '<details class="fold msg-trace" data-seq="'+esc(e.seq)+'" data-ts="'+esc(ts==null?"":ts)+'"><summary>▶ 执行详情：查看 '+esc(platformName)+' 发送本条消息前后的内部执行过程</summary>'+
    '<div class="fold-body"><div class="trace-bar"><span class="trace-count">点击展开后加载…</span><span class="spacer"></span>'+
    '<button class="btn small expand-sub-btn">全部展开子步骤</button>'+
    '<button class="btn small collapse-sub-btn">全部折叠子步骤</button>'+
    '<button class="btn small open-member-btn" data-member="'+esc(key)+'">在右侧打开该成员完整会话记录</button></div>'+
    '<div class="trace-slot" data-member="'+esc(key)+'" data-seq="'+esc(e.seq)+'" data-ts="'+esc(ts==null?"":ts)+'" data-start="'+esc(intAttr(start))+'" data-end="'+esc(intAttr(end))+'"></div></div></details>'
    :'<div class="trace-unavailable">该消息未记录具体平台会话 ID，无关联执行轨迹</div>';
  var html='<article class="msg" id="msg-'+esc(e.seq)+'" data-seq="'+esc(e.seq)+'" data-from="'+esc(key)+'" data-plat="'+esc(platform)+'" data-role="'+esc(displayRole)+'" data-explicit-role="'+esc(explicitAttr)+'">'+
    '<div class="msg-head">'+
    '<span class="msg-avatar" title="'+esc(platformName)+'">'+esc(platAvatar(platform))+'</span>'+
    roleBadgeHtml(displayRole)+
    '<span class="plat-name plat-'+esc(platform)+'">'+esc(platformName)+'</span></div>'+
    '<div class="msg-meta"><span class="seq">#'+esc(e.seq)+'</span>'+
    sessionTitle+
    '<span class="member-id">'+esc(shortId(sidOf(key)))+'</span>'+tags+replyHtml+
    '<span class="msg-time">'+esc(fmtTime(e.ts))+'</span></div>'+
    '<div class="msg-body">'+esc(e.body||"").replace(/```([\s\S]*?)```/g,'<span style="font-family:Consolas,monospace">```$1```</span>')+'</div>'+
    '<div class="msg-tools"><button class="btn small copy-btn" data-seq="'+esc(e.seq)+'">复制正文</button></div>'+
    traceHtml+
    '<details class="fold msg-receipts"><summary>▶ 投递回执：查看本条消息向各成员扇出状态</summary>'+
    '<div class="fold-body">'+receiptsHtml(e.deliveries||[])+'</div></details>'+
    '</article>';
  return html;
}
function receiptHint(detail){
  if(!detail||typeof detail!=="object")return "";
  if(detail.visibleInDesktop===false||
     detail.reason==="codex_not_loaded_reopen_to_view"){
    return "该会话未在桌面端打开，需重新打开才能看到消息";
  }
  return "";
}
function receiptsHtml(list){
  if(!list||!list.length)return '<div class="trace-count" style="color:var(--muted)">该消息暂无持久化投递回执（可能为历史消息或旧版本写入）。</div>';
  var out="";
  list.forEach(function(d){
    var st=d.delivery||"unknown";
    var hint=receiptHint(d.detail);
    var detailHtml=hint?'<span class="receipt-hint">'+esc(hint)+'</span>':
      (d.detail?'<span class="trace-count" style="color:var(--muted)">'+esc(JSON.stringify(d.detail))+'</span>':"");
    out+='<div class="receipt-row"><span>'+badge(platOf(d.member))+'</span><span class="member-id">'+esc(d.member)+'</span>'+
      '<span class="d-'+esc(st)+'"><b>'+esc(st)+'</b></span>'+
      (d.channel?'<span class="msg-tag">'+esc(d.channel)+'</span>':"")+
      detailHtml+
      '</div>';
  });
  return out;
}

function appendEvent(e){
  var tl=$("timeline");
  if(tl.querySelector(".empty"))tl.innerHTML="";
  state.eventsRef.push(e);
  tl.insertAdjacentHTML("beforeend",eventHtml(e));
  var el=document.getElementById("msg-"+e.seq);
  if(el)el.classList.add("flash");
  applyRoleFilter();
}

function renderRoomHead(){
  var meta=state.meta||{};
  $("topRoom").textContent=state.room||"—";
  $("topTopic").textContent=meta.topic||"";
  $("roomName").textContent=state.room||"请选择房间";
  document.title="Patchbay 群聊监控台 — "+(state.room||"");
  $("roomMeta").textContent="Topic: "+(meta.topic||"—")+" · maxHops "+esc(meta.maxHops||"")+" · 共 "+state.eventsRef.length+" 条消息";
  updateMemberStrip();
}

function memberCardHtml(m){
  var cls="st-"+(m.state||"idle");
  var role=resolveMemberRole(m);
  var platformName=m.platformLabel||platLabel(m.platform);
  var presets=ROLE_PRESETS.map(function(r){
    return '<button class="btn small role-preset" data-role="'+esc(r)+'">'+esc(r)+'</button>';
  }).join("");
  return '<div class="member-card" data-member="'+esc(m["key"])+'">'+
    '<div class="member-head">'+badge(m.platform)+
    '<span class="plat-name plat-'+esc(m.platform)+'">'+esc(platformName)+'</span>'+
    '<span class="m-title">'+esc(m.title||shortId(m.id))+'</span>'+
    '<span class="m-state '+esc(cls)+'">'+esc(m.state||"idle")+'</span>'+
    '<button class="btn small role-edit-btn" data-member="'+esc(m["key"])+'">✏️ 设角色</button></div>'+
    '<div class="member-role-row">'+roleBadgeHtml(role)+'</div>'+
    '<div class="role-editor hidden" data-member="'+esc(m["key"])+'">'+
    '<div class="role-presets">'+presets+'</div>'+
    '<input class="role-input" maxlength="40" placeholder="自定义角色名（≤40 字）">'+
    '<button class="btn small role-save-btn" data-member="'+esc(m["key"])+'">保存</button> '+
    '<button class="btn small role-default-btn" data-member="'+esc(m["key"])+'">恢复默认</button> '+
    '<button class="btn small role-cancel-btn">取消</button>'+
    '<div class="role-error"></div></div>'+
    '<div class="member-sub m-cwd">'+esc(m.cwd||"（未发现工作目录）")+'</div>'+
    '<div class="member-meta"><span>'+esc(m.id)+'</span><span class="m-ack">ack '+esc(m.ack)+'</span></div>'+
    '<details class="fold member-trace" data-member="'+esc(m["key"])+'"><summary>▶ 展开查看完整执行记录</summary>'+
    '<div class="fold-body member-trace-body" data-member="'+esc(m["key"])+'"></div></details></div>';
}
function renderMemberCards(){
  var html="";
  state.members.forEach(function(m){html+=memberCardHtml(m);});
  $("memberList").innerHTML=html||'<div class="empty">该房间暂无成员</div>';
  $("memberCount").textContent=state.members.length+" 人";
}
function refreshMessageMemberNames(members){
  var tl=$("timeline");
  if(!tl)return;
  members.forEach(function(m){
    var key=m["key"]||"";
    if(!key)return;
    var label=memberName(key);
    tl.querySelectorAll('.msg[data-from="'+cssEsc(key)+'"] .member-name').forEach(function(el){
      el.textContent=label;
    });
  });
}
function updateMemberCards(members,cursors){
  if(!members)return;
  state.members=members;
  state.cursors=cursors||{};
  var list=$("memberList");
  if(!list.querySelector(".member-card")){
    renderMemberCards();
    updateMemberStrip();
    refreshMessageMemberNames(members);
    refreshMessageRoles(members);
    renderRoleFilters();
    applyRoleFilter();
    return;
  }
  var seen={};
  members.forEach(function(m){
    var key=m["key"];
    seen[key]=true;
    var card=list.querySelector('.member-card[data-member="'+cssEsc(key)+'"]');
    if(!card){
      list.insertAdjacentHTML("beforeend",memberCardHtml(m));
    }else{
      var t=card.querySelector(".m-title");if(t)t.textContent=m.title||shortId(m.id);
      var st=card.querySelector(".m-state");
      if(st){st.textContent=m.state||"idle";st.className="m-state st-"+(m.state||"idle");}
      var cwd=card.querySelector(".m-cwd");if(cwd)cwd.textContent=m.cwd||"（未发现工作目录）";
      var ack=card.querySelector(".m-ack");if(ack)ack.textContent="ack "+((cursors||{})[key]||m.ack||0);
      var roleEl=card.querySelector(".member-role-row .role-badge");
      if(roleEl){
        var rr=resolveMemberRole(m);var rst=roleStyle(rr);
        roleEl.textContent=rst.icon+" "+rr;roleEl.className="role-badge "+rst.cls;
      }
    }
  });
  list.querySelectorAll(".member-card").forEach(function(card){
    var key=card.getAttribute("data-member");
    if(!seen[key])card.remove();
  });
  if(!list.querySelector(".member-card"))list.innerHTML='<div class="empty">该房间暂无成员</div>';
  $("memberCount").textContent=members.length+" 人";
  refreshMessageMemberNames(members);
  refreshMessageRoles(members);
  renderRoleFilters();
  applyRoleFilter();
  updateMemberStrip();
}
function cssEsc(v){if(window.CSS&&CSS.escape)return CSS.escape(v);return String(v).replace(/["\\]/g,"\\$&");}

async function selectRoom(room){
  state.room=room;
  var token=++state.roomToken;
  state.lastSeq=0;state.eventsRef=[];state.lastTsByMember={};
  state.traceCache={};state.activeFilters={};state.loadedLimit={};
  state.roleFilter="";
  history.replaceState(null,"","?room="+encodeURIComponent(room));
  $("timeline").innerHTML='<div class="empty">正在加载完整历史记录…</div>';
  $("memberList").innerHTML="";
  renderRooms();
  try{
    var data=await fetchJSON("/api/rooms/"+encodeURIComponent(room));
    if(token!==state.roomToken)return;
    state.meta=data.meta||{};
    state.cursors=data.cursors||{};
    state.lastSeq=data.lastSeq||0;
    state.eventsRef=[];
    renderRoomHead();
    var tl=$("timeline");tl.innerHTML="";
    (data.events||[]).forEach(function(e){appendEvent(e);});
    if(!(data.events||[]).length)tl.innerHTML='<div class="empty">房间里还没有消息。</div>';
    updateMemberCards(data.members||[],data.cursors||{});
    renderRoomHead();
    tl.scrollTop=tl.scrollHeight;
    updateRoomItem(room,state.lastSeq);
  }catch(e){
    if(token!==state.roomToken)return;
    $("timeline").innerHTML=errorText(e.message);
  }
}

async function pollTick(){
  if(!state.room)return;
  var room=state.room;
  var token=state.roomToken;
  try{
    var data=await fetchJSON("/api/rooms/"+encodeURIComponent(room)+"?since="+state.lastSeq);
    if(token!==state.roomToken||state.room!==room)return;
    updateMemberCards(data.members||[],data.cursors||{});
    var tl=$("timeline");
    var nearBottom=(tl.scrollHeight-tl.scrollTop-tl.clientHeight)<160;
    var incoming=(data.events||[]).filter(function(e){return Number(e.seq)>state.lastSeq;});
    if(incoming.length){
      incoming.sort(function(a,b){return Number(a.seq)-Number(b.seq);});
      incoming.forEach(function(e){
        if(Number(e.seq)>state.lastSeq){appendEvent(e);state.lastSeq=Number(e.seq);}
      });
      renderRoomHead();
      updateRoomItem(room,state.lastSeq);
      if(nearBottom)tl.scrollTop=tl.scrollHeight;
    }else if((data.lastSeq||0)>state.lastSeq){
      state.lastSeq=data.lastSeq;
    }
    $("liveText").textContent="实时同步中";
  }catch(e){$("liveText").textContent="同步重试中";}
}

async function ensureMsgTrace(details,opts){
  opts=opts||{};
  var slot=details.querySelector(".trace-slot");
  if(!slot)return;
  if(slot.getAttribute("data-loaded")==="1"&&!opts.force&&!opts.recent)return;
  slot.setAttribute("data-loaded","1");
  var member=slot.getAttribute("data-member");
  var seq=slot.getAttribute("data-seq");
  var start=queryIntAttr(slot.getAttribute("data-start"));
  var end=queryIntAttr(slot.getAttribute("data-end"));
  var limit=opts.recent?30:300;
  var count=details.querySelector(".trace-count");
  slot.innerHTML='<div class="empty">正在只读加载成员执行轨迹…</div>';
  var url=buildMsgTraceUrl(member,start,end,limit,!opts.recent);
  try{
    var data=await fetchJSON(url);
    var steps=data.steps||[];
    var focusNote="";
    if(!opts.recent&&steps.length>40){
      var msgTs=finiteInt(slot.getAttribute("data-ts"));
      if(msgTs!==null){
        var anchor=null;
        for(var i=steps.length-1;i>=0;i--){
          var step=steps[i];
          var content=String(step.content||"");
          var isUser=(step.kind==="user")||content.indexOf("[hcb room=")>=0;
          if(!isUser)continue;
          var stepTs=finiteInt(step.tsMs);
          if(stepTs!==null&&stepTs<=msgTs){anchor=stepTs;break;}
        }
        if(anchor!==null){
          var focused=steps.filter(function(step){
            var t=finiteInt(step.tsMs);
            return t!==null&&t>=anchor&&t<=msgTs+10000;
          });
          if(focused.length&&focused.length<steps.length){
            steps=focused;
            focusNote="（已聚焦本轮回合）";
          }
        }
      }
    }
    if(!steps.length){
      if(count)count.textContent="匹配 0 步 · 总计 "+data.totalSteps+" 步 · "+data.elapsedMs+"ms";
      slot.innerHTML=traceEmptyHtml(member);
      var emptyMsg=document.getElementById("msg-"+seq);
      if(emptyMsg)emptyMsg.setAttribute("data-trace-loaded","1");
      return;
    }
    if(count)count.textContent=(opts.recent?"最近 ":"匹配 ")+steps.length+" 步"+focusNote+" · 总计 "+data.totalSteps+" 步 · "+data.elapsedMs+"ms";
    slot.innerHTML=stepsHtml(steps);
    var d=document.getElementById("msg-"+seq);
    if(d)d.setAttribute("data-trace-loaded","1");
  }catch(e){
    if(count)count.textContent="加载失败";
    slot.innerHTML=errorText(e.message);
  }
}

async function ensureMemberTrace(details,force){
  var key=details.getAttribute("data-member");
  var body=details.querySelector(".member-trace-body");
  if(!body)return;
  var limit=state.loadedLimit[key]||120;
  if(body.getAttribute("data-loaded")==="1"&&!force)return;
  body.innerHTML='<div class="empty">正在加载完整执行记录…</div>';
  try{
    var data=await fetchJSON("/api/rooms/"+encodeURIComponent(state.room)+"/member-trace?member="+encodeURIComponent(key)+"&limit="+limit);
    renderMemberTrace(body,key,data,limit);
  }catch(e){body.innerHTML=errorText(e.message);}
}
function renderMemberTrace(body,key,data,limit){
  var steps=data.steps||[];
  var filter=state.activeFilters[key]||"all";
  state.activeFilters[key]=filter;
  var filters=[["all","全部"],["thinking","💭 思考"],["tool_call","🔧 工具调用"],["tool_result","📤 输出结果"],["dialogue","💬 对话"]];
  var fb='<div class="filter-bar">'+filters.map(function(f){
    return '<button class="filter-btn'+(f[0]===filter?" active":"")+'" data-filter="'+f[0]+'" data-member="'+esc(key)+'">'+f[1]+'</button>';
  }).join("")+'</div>';
  var more='';
  if(steps.length<data.totalSteps){
    more='<div style="text-align:center;margin-top:8px"><button class="btn small load-more-btn" data-member="'+esc(key)+'" data-limit="'+limit+'">加载更多历史步骤（已显示 '+steps.length+' / '+data.totalSteps+'）</button></div>';
  }
  body.innerHTML='<div class="trace-bar"><span class="trace-count">共 '+data.totalSteps+' 步，显示最近 '+steps.length+' 步 · '+data.elapsedMs+'ms</span><span class="spacer"></span>'+
    '<button class="btn small expand-all-btn">全部展开</button><button class="btn small collapse-all-btn">全部折叠</button></div>'+
    fb+'<div class="member-steps">'+stepsHtml(steps)+'</div>'+more;
  body.setAttribute("data-loaded","1");
  applyFilter(body.querySelector(".member-steps"),filter);
}

function openMemberInPanel(key){
  var right=$("rightPanel");
  right.classList.remove("collapsed");
  var details=document.querySelector('.member-trace[data-member="'+cssEsc(key)+'"]');
  if(!details)return;
  details.open=true;
  ensureMemberTrace(details,false);
  details.scrollIntoView({behavior:"smooth",block:"center"});
}

async function saveMemberRole(key,role){
  if(!state.room)return;
  var card=document.querySelector('.member-card[data-member="'+cssEsc(key)+'"]');
  var errEl=card?card.querySelector(".role-error"):null;
  if(errEl)errEl.textContent="";
  try{
    var res=await fetch("/api/rooms/"+encodeURIComponent(state.room)+"/member-role",{
      method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({member:key,role:role})
    });
    var data=null;try{data=await res.json();}catch(e){}
    if(!res.ok||!data||data.ok===false){
      var msg=(data&&(data.error||data.detail))||("HTTP "+res.status);
      throw new Error(typeof msg==="string"?msg:JSON.stringify(msg));
    }
    state.members.forEach(function(m){
      if(m["key"]===key){m.role=data.role;m.displayRole=data.role;}
    });
    updateMemberCards(state.members,state.cursors);
    document.querySelectorAll(".role-editor").forEach(function(ed){ed.classList.add("hidden");});
  }catch(e){
    if(errEl)errEl.textContent="保存失败："+e.message;
  }
}

function bindEvents(){
  $("roomList").addEventListener("click",function(ev){
    var item=ev.target.closest(".room-item");if(!item)return;
    selectRoom(item.getAttribute("data-room"));
  });
  $("roomSearch").addEventListener("input",function(){state.search=this.value||"";renderRooms();});
  $("refreshBtn").addEventListener("click",function(){loadRooms();if(state.room)selectRoom(state.room);});
  $("toggleRight").addEventListener("click",function(){$("rightPanel").classList.toggle("collapsed");});
  $("closeRight").addEventListener("click",function(){$("rightPanel").classList.add("collapsed");});
  $("roleFilterBar").addEventListener("click",function(ev){
    var pill=ev.target.closest(".role-pill");if(!pill)return;
    state.roleFilter=pill.getAttribute("data-role")||"";
    renderRoleFilters();
    applyRoleFilter();
  });
  window.addEventListener("resize",function(){applyNarrowLayout(false);});

  var tl=$("timeline");
  tl.addEventListener("toggle",function(ev){
    var t=ev.target;
    if(t.classList&&t.classList.contains("msg-trace")&&t.open)ensureMsgTrace(t);
  },true);
  tl.addEventListener("click",function(ev){
    var copy=ev.target.closest(".copy-btn");
    if(copy){
      var seq=copy.getAttribute("data-seq");
      var evt=state.eventsRef.find(function(x){return String(x.seq)===String(seq);});
      if(evt&&navigator.clipboard)navigator.clipboard.writeText(evt.body||"").then(function(){copy.textContent="已复制";setTimeout(function(){copy.textContent="复制正文";},1200);});
      return;
    }
    var openMem=ev.target.closest(".open-member-btn");
    if(openMem){openMemberInPanel(openMem.getAttribute("data-member"));return;}
    var exp=ev.target.closest(".expand-sub-btn");
    if(exp){setAllSteps(exp.closest(".fold-body"),true);return;}
    var col=ev.target.closest(".collapse-sub-btn");
    if(col){setAllSteps(col.closest(".fold-body"),false);return;}
    var recent=ev.target.closest(".load-recent-btn");
    if(recent){
      var recentDetails=recent.closest(".msg-trace");
      if(recentDetails)ensureMsgTrace(recentDetails,{recent:true,force:true});
      return;
    }
    var reply=ev.target.closest(".reply-link");
    if(reply){
      var ps=reply.getAttribute("data-reply-seq");
      if(ps){var target=document.getElementById("msg-"+ps);if(target)target.scrollIntoView({behavior:"smooth",block:"center"});}
      return;
    }
  });

  var ml=$("memberList");
  ml.addEventListener("toggle",function(ev){
    var t=ev.target;
    if(t.classList&&t.classList.contains("member-trace")&&t.open)ensureMemberTrace(t,false);
  },true);
  ml.addEventListener("click",function(ev){
    var editBtn=ev.target.closest(".role-edit-btn");
    if(editBtn){
      var editCard=editBtn.closest(".member-card");
      var editor=editCard?editCard.querySelector(".role-editor"):null;
      if(editor){
        editor.classList.toggle("hidden");
        var inp=editor.querySelector(".role-input");
        if(inp&&!editor.classList.contains("hidden")){
          var em=memberInfo(editCard.getAttribute("data-member"));
          inp.value=(em&&em.role&&em.role!=="member")?em.role:"";
          inp.focus();
        }
      }
      return;
    }
    var resetRole=ev.target.closest(".role-default-btn");
    if(resetRole){
      saveMemberRole(resetRole.getAttribute("data-member"),"member");
      return;
    }
    var preset=ev.target.closest(".role-preset");
    if(preset){
      var pEditor=preset.closest(".role-editor");
      var pInput=pEditor?pEditor.querySelector(".role-input"):null;
      if(pInput){pInput.value=preset.getAttribute("data-role")||"";pInput.focus();}
      return;
    }
    var cancelRole=ev.target.closest(".role-cancel-btn");
    if(cancelRole){
      var cEditor=cancelRole.closest(".role-editor");
      if(cEditor)cEditor.classList.add("hidden");
      return;
    }
    var saveRole=ev.target.closest(".role-save-btn");
    if(saveRole){
      var sEditor=saveRole.closest(".role-editor");
      var sInput=sEditor?sEditor.querySelector(".role-input"):null;
      saveMemberRole(saveRole.getAttribute("data-member"),((sInput&&sInput.value)||"").trim());
      return;
    }
    var f=ev.target.closest(".filter-btn");
    if(f){
      var key=f.getAttribute("data-member");var filter=f.getAttribute("data-filter");
      state.activeFilters[key]=filter;
      var body=f.closest(".member-trace-body");
      body.querySelectorAll(".filter-btn").forEach(function(b){b.classList.toggle("active",b.getAttribute("data-filter")===filter);});
      applyFilter(body.querySelector(".member-steps"),filter);
      return;
    }
    var exp=ev.target.closest(".expand-all-btn");
    if(exp){setAllSteps(exp.closest(".member-trace-body"),true);return;}
    var col=ev.target.closest(".collapse-all-btn");
    if(col){setAllSteps(col.closest(".member-trace-body"),false);return;}
    var more=ev.target.closest(".load-more-btn");
    if(more){
      var key=more.getAttribute("data-member");
      var cur=Number(more.getAttribute("data-limit")||120);
      var next=cur<300?300:600;
      state.loadedLimit[key]=next;
      var details=document.querySelector('.member-trace[data-member="'+cssEsc(key)+'"]');
      if(details)ensureMemberTrace(details,true);
      return;
    }
  });
}

function applyNarrowLayout(force){
  var narrow=window.innerWidth<=1080;
  if(force||narrow!==state.narrow){
    state.narrow=narrow;
    var rp=$("rightPanel");
    if(rp)rp.classList.toggle("collapsed",narrow);
  }
}

async function boot(){
  state.eventsRef=[];
  bindEvents();
  applyNarrowLayout(true);
  var qp=new URLSearchParams(location.search);
  var want=qp.get("room");
  var rooms=await loadRooms();
  if(!want&&rooms.length)want=rooms[0].room;
  if(want)await selectRoom(want);
  state.pollTimer=setInterval(pollTick,1500);
}
document.addEventListener("DOMContentLoaded",boot);
})();
</script>
</body>
</html>
"""
