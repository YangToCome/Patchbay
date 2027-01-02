# -*- coding: utf-8 -*-
"""room_ui.py -- `hcb room ui` 独立群聊监控台窗口与本地回环 HTTP API。

- 纯 Python 标准库（http.server / json / subprocess / webbrowser）；
- 默认只监听 127.0.0.1 随机空闲端口，绝不暴露到局域网；
- 离线单页模板拆在同目录 room_ui_page.html（零外部 CDN / 字体 / 脚本请求）；
- 三栏布局：房间列表 / 全量群聊历史时间线 / 成员执行透视抽屉；
- 所有执行详情、子步骤正文、投递回执默认折叠隐藏，手动点击展开；
- 轮询与发送只增量追加新消息、局部更新状态文本，绝不重绘已展开的折叠框；
- 写操作仅限本机回环的人类发言（user:ui），永远不触发冷唤醒；
- 不读取任何凭据/密钥文件，轨迹读取全部委托 traces.py。
"""
import glob
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_HOST = "127.0.0.1"
HOME = os.path.expanduser("~")
CODEX_HOME = os.environ.get("CODEX_HOME") or os.path.join(HOME, ".codex")
CLAUDE_CONFIG_DIR = (os.environ.get("CLAUDE_CONFIG_DIR")
                     or os.path.join(HOME, ".claude"))
ZCODE_HOME = os.path.join(HOME, ".zcode")
AGY_HOME = os.path.join(HOME, ".gemini", "antigravity")
CODEX_CONFIG_PATH = os.path.join(CODEX_HOME, "config.toml")
CODEX_MODELS_CACHE_PATH = os.path.join(CODEX_HOME, "models_cache.json")
CODEX_SESSIONS_DIR = os.path.join(CODEX_HOME, "sessions")
CLAUDE_SETTINGS_PATH = os.path.join(CLAUDE_CONFIG_DIR, "settings.json")
CLAUDE_PROJECTS_DIR = os.path.join(CLAUDE_CONFIG_DIR, "projects")
AGY_STATE_PATH = os.path.join(AGY_HOME, "antigravity_state.pbtxt")
AGY_BRAIN_DIR = os.path.join(AGY_HOME, "brain")
ZCODE_DB_PATH = os.path.join(ZCODE_HOME, "cli", "db", "db.sqlite")
CATALOG_TTL = 30.0
TRACE_DEFAULT_LIMIT = 120
TRACE_MAX_LIMIT = 600
MAX_POST_BYTES = 4096
MAX_SEND_BODY_BYTES = 32 * 1024
MAX_SEND_REQUEST_BYTES = MAX_SEND_BODY_BYTES * 2 + 4096
UI_SENDER = "user:ui"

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
    "user": "Web 监控台",
    "unknown": "未知来源 (未记录 ID)",
}

ROOM = None
TRACES = None
ICONS = None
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


def icons_module():
    global ICONS
    if ICONS is None:
        ICONS = _load_sibling("native_room_ui_icons", "room_ui_icons.py")
    return ICONS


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


CATALOG_FIELDS = ("key", "platform", "platformLabel", "id", "title",
                  "cwd", "state", "model")


def catalog_sessions(data):
    """把发现器缓存映射收敛为 UI 可用的只读会话白名单（绝不带凭据）。"""
    items = []
    for key, info in (data or {}).items():
        if not isinstance(info, dict):
            continue
        platform = str(info.get("platform") or "").strip()
        sid = str(info.get("id") or "").strip()
        if not platform or not sid:
            if ":" in str(key):
                p, _, s = str(key).partition(":")
                platform = platform or p
                sid = sid or s
        if not platform or not sid:
            continue
        label = platform_label(platform, info.get("entrypoint"))
        items.append({
            "key": str(key),
            "platform": platform,
            "platformLabel": label,
            "id": sid,
            "title": str(info.get("title") or ""),
            "cwd": str(info.get("cwd") or ""),
            "state": str(info.get("state") or "idle"),
            "model": str(info.get("model") or ""),
        })
    items.sort(key=lambda item: (item["platformLabel"].lower(),
                                 item["key"].lower()))
    return items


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
    sender = str((event or {}).get("from") or "").strip()
    if sender == UI_SENDER:
        return "人类指挥官"
    proto = _protocol_role((event or {}).get("body"))
    if proto:
        return proto
    if not sender or sender.lower() == "unknown":
        return "未署名发送方"
    if ":" not in sender and member is None:
        return "未署名发送方"
    if first_sender and sender == first_sender:
        return "发起人 / 主控"
    if member is not None and not member.get("push", True):
        return "拉取成员"
    return "协作成员"


def platform_icon_url(platform):
    platform = str(platform or "unknown")
    if platform not in PLATFORM_LABELS:
        platform = "unknown"
    return "/api/platform-icon/" + urllib.parse.quote(platform, safe="")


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
        item["avatarUrl"] = ((member or {}).get("avatarUrl")
                             or platform_icon_url(platform))
        out.append(item)
    return out


def _clean_model_name(value):
    """仅接受短小、单行的模型名称字符串；其它一律丢弃。"""
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > 120:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return ""
    if text.startswith("<") or text.upper().startswith("MODEL_PLACEHOLDER_"):
        return ""
    return text


def _read_codex_config_models(path=None):
    """只读提取 ~/.codex/config.toml 的 model = "..." 行，不输出其它配置。"""
    path = CODEX_CONFIG_PATH if path is None else path
    out = []
    try:
        if not path or not os.path.isfile(path):
            return out
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                stripped = line.strip()
                if (not stripped or stripped.startswith("#")
                        or stripped.startswith("[")):
                    continue
                match = re.match(r'^model\s*=\s*["\']([^"\']+)["\']', stripped)
                if not match:
                    continue
                name = _clean_model_name(match.group(1))
                if name and name not in out:
                    out.append(name)
    except Exception:
        return []
    return out


def _read_claude_settings_models(path=None):
    """只读提取 ~/.claude/settings.json 顶层的 model 字段，忽略其它键。"""
    path = CLAUDE_SETTINGS_PATH if path is None else path
    try:
        if not path or not os.path.isfile(path):
            return []
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return []
        name = _clean_model_name(data.get("model"))
        return [name] if name else []
    except Exception:
        return []


def _append_model(out, value):
    name = _clean_model_name(value)
    if name and name not in out:
        out.append(name)


def _iter_jsonl_tail(path, tail_bytes=256 * 1024):
    """只从文件尾部（或整个小文件）解析 JSONL；丢弃首条半行。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            if size > tail_bytes:
                fh.seek(size - tail_bytes)
                text = fh.read().decode("utf-8", errors="replace")
                if "\n" not in text:
                    return
                text = text.split("\n", 1)[1]
            else:
                text = fh.read().decode("utf-8", errors="replace")
    except Exception:
        return
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if isinstance(obj, dict):
            yield obj


def _recent_files(directory, pattern_match, limit, recursive=True):
    found = []
    if not directory or not os.path.isdir(directory):
        return found
    if recursive:
        walker = os.walk(directory)
        for dirpath, _dirs, files in walker:
            for name in files:
                if pattern_match(name):
                    path = os.path.join(dirpath, name)
                    try:
                        found.append((os.path.getmtime(path), path))
                    except OSError:
                        continue
    else:
        for name in os.listdir(directory):
            if pattern_match(name):
                path = os.path.join(directory, name)
                try:
                    found.append((os.path.getmtime(path), path))
                except OSError:
                    continue
    found.sort(reverse=True)
    return [path for _mtime, path in found[:limit]]


def _read_codex_models_cache_models(path=None):
    """只读提取 ~/.codex/models_cache.json 的模型 slug/id/model。"""
    path = CODEX_MODELS_CACHE_PATH if path is None else path
    out = []
    try:
        if not path or not os.path.isfile(path):
            return out
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
        items = []
        if isinstance(data, dict):
            models = data.get("models")
            if isinstance(models, list):
                items = models
            elif isinstance(models, dict):
                items = list(models.values())
            elif isinstance(data.get("data"), list):
                items = data["data"]
        elif isinstance(data, list):
            items = data
        for item in items[:500]:
            if isinstance(item, dict):
                for key in ("slug", "id", "model", "model_id", "modelId",
                            "model_name", "modelName"):
                    _append_model(out, item.get(key))
            elif isinstance(item, str):
                _append_model(out, item)
        return out
    except Exception:
        return []


def _read_codex_session_models(directory=None, limit=12):
    """只读扫描最近 rollout JSONL 的 turn/state model 字段。"""
    directory = CODEX_SESSIONS_DIR if directory is None else directory
    out = []
    try:
        files = _recent_files(
            directory,
            lambda n: n.startswith("rollout-") and n.endswith(".jsonl"),
            limit)
        for path in files:
            try:
                with open(path, "rb") as fh:
                    text = fh.read(512 * 1024).decode(
                        "utf-8", errors="replace")
            except Exception:
                continue
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                payload = obj.get("payload") if isinstance(obj, dict) else None
                if not isinstance(payload, dict):
                    continue
                _append_model(out, payload.get("model"))
                for key in ("thread_settings", "collaboration_mode",
                            "state", "item"):
                    sub = payload.get(key)
                    if not isinstance(sub, dict):
                        continue
                    _append_model(out, sub.get("model"))
                    settings = sub.get("settings")
                    if isinstance(settings, dict):
                        _append_model(out, settings.get("model"))
                    if key == "state":
                        collab = sub.get("collaboration_mode")
                        if isinstance(collab, dict):
                            _append_model(out, collab.get("model"))
                        nested = sub.get("model")
                        if isinstance(nested, dict):
                            _append_model(out, nested.get("model"))
            if len(out) >= 40:
                break
        return out
    except Exception:
        return []


def _read_claude_recent_models(projects_dir=None, limit=30):
    """只读扫描最近 Claude 会话 JSONL 尾部的 message.model。"""
    projects_dir = CLAUDE_PROJECTS_DIR if projects_dir is None else projects_dir
    out = []
    try:
        files = _recent_files(
            projects_dir, lambda n: n.endswith(".jsonl"), limit)
        for path in files:
            for obj in _iter_jsonl_tail(path):
                message = obj.get("message")
                if isinstance(message, dict):
                    _append_model(out, message.get("model"))
            if len(out) >= 60:
                break
        return out
    except Exception:
        return []


def _read_agy_state_models(path=None):
    """只读提取 Antigravity state.pbtxt 中 *model 字段的字符串值。"""
    path = AGY_STATE_PATH if path is None else path
    out = []
    try:
        if not path or not os.path.isfile(path):
            return out
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or ":" not in stripped:
                    continue
                key, value = stripped.split(":", 1)
                key = key.strip()
                lower_key = key.lower()
                if not (lower_key == "model" or lower_key.endswith("_model")):
                    continue
                if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
                    continue
                value = value.strip()
                if not value or value[0] not in ("'", '"'):
                    continue
                quote = value[0]
                end = value.find(quote, 1)
                if end < 0:
                    continue
                _append_model(out, value[1:end])
        return out
    except Exception:
        return []


def _read_agy_transcript_models(brain_dir=None, limit=20):
    """只读扫描最近 Antigravity brain 记录尾部的 model 字段。"""
    brain_dir = AGY_BRAIN_DIR if brain_dir is None else brain_dir
    out = []
    try:
        if not brain_dir or not os.path.isdir(brain_dir):
            return out
        pattern = os.path.join(
            brain_dir, "*", ".system_generated", "logs", "transcript.jsonl")
        found = []
        for path in glob.glob(pattern):
            try:
                found.append((os.path.getmtime(path), path))
            except OSError:
                continue
        found.sort(reverse=True)
        for _mtime, path in found[:limit]:
            for obj in _iter_jsonl_tail(path):
                _append_model(out, obj.get("model"))
            if len(out) >= 40:
                break
        return out
    except Exception:
        return []


def _collect_model_names(obj, out, depth=0):
    """从 zcode 消息 JSON 中只提取模型名字段。"""
    if depth > 4 or not isinstance(obj, dict):
        return
    keys = ("modelID", "modelId", "model_id", "modelName", "model_name", "model")
    if depth > 0:
        keys = keys + ("id", "name")
    for key in keys:
        value = obj.get(key)
        if isinstance(value, str):
            name = _clean_model_name(value)
            if name and name not in out:
                out.append(name)
        elif isinstance(value, dict):
            _collect_model_names(value, out, depth + 1)


def _read_zcode_recent_models(path=None):
    """只读打开 ~/.zcode/cli/db/db.sqlite，提取最近会话/消息用过的模型名。"""
    path = ZCODE_DB_PATH if path is None else path
    out = []
    con = None
    try:
        if not path or not os.path.isfile(path):
            return []
        uri = ("file:" + urllib.parse.quote(path.replace("\\", "/"), safe="/:")
               + "?mode=ro")
        con = sqlite3.connect(uri, uri=True)
        tables = {row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "message" in tables:
            cols = {row[1] for row in con.execute("PRAGMA table_info(message)")}
            order = ("time_created DESC, rowid DESC"
                     if "time_created" in cols else "rowid DESC")
            if "data" in cols:
                rows = con.execute(
                    "SELECT data FROM message WHERE data IS NOT NULL ORDER BY "
                    + order + " LIMIT 200").fetchall()
                for (raw,) in rows:
                    if len(out) >= 20:
                        break
                    try:
                        obj = json.loads(raw) if isinstance(raw, str) else None
                    except Exception:
                        continue
                    if isinstance(obj, dict):
                        _collect_model_names(obj, out)
            for col in ("model", "model_id", "modelID", "model_name"):
                if col not in cols:
                    continue
                rows = con.execute(
                    "SELECT %s FROM message WHERE %s IS NOT NULL AND %s != '' "
                    "ORDER BY %s LIMIT 20" % (col, col, col, order)).fetchall()
                for (val,) in rows:
                    name = _clean_model_name(val)
                    if name and name not in out:
                        out.append(name)
                break
        if "session" in tables:
            cols = {row[1] for row in con.execute("PRAGMA table_info(session)")}
            order = ("time_updated DESC"
                     if "time_updated" in cols else "rowid DESC")
            for col in ("model", "model_id", "modelID", "model_name"):
                if col not in cols:
                    continue
                rows = con.execute(
                    "SELECT %s FROM session WHERE %s IS NOT NULL AND %s != '' "
                    "ORDER BY %s LIMIT 20" % (col, col, col, order)).fetchall()
                for (val,) in rows:
                    name = _clean_model_name(val)
                    if name and name not in out:
                        out.append(name)
                break
    except Exception:
        return out if out else []
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass
    return out


def discover_models(catalog=None):
    """聚合本机真实存在的模型名（只读、只含模型名称字符串）。"""
    by_platform = {}

    def add(platform, model):
        p = str(platform or "").strip()
        name = _clean_model_name(model)
        if not p or not name:
            return
        models = by_platform.setdefault(p, [])
        if name not in models:
            models.append(name)

    try:
        if catalog is None:
            catalog = get_catalog()
    except Exception:
        catalog = {}
    if isinstance(catalog, dict):
        for key, item in catalog.items():
            if not isinstance(item, dict):
                continue
            platform = item.get("platform")
            if not platform and isinstance(key, str) and ":" in key:
                platform = key.split(":", 1)[0]
            add(platform, item.get("model"))
    for platform, reader in (
            ("codex", _read_codex_config_models),
            ("codex", _read_codex_models_cache_models),
            ("codex", _read_codex_session_models),
            ("claude", _read_claude_settings_models),
            ("claude", _read_claude_recent_models),
            ("zcode", _read_zcode_recent_models),
            ("agy", _read_agy_state_models),
            ("agy", _read_agy_transcript_models)):
        try:
            for name in reader() or []:
                add(platform, name)
        except Exception:
            continue
    sorted_by_platform = {
        p: sorted(models, key=lambda s: s.lower())
        for p, models in sorted(by_platform.items())
    }
    all_models = sorted(
        {m for models in sorted_by_platform.values() for m in models},
        key=lambda s: s.lower())
    return {"byPlatform": sorted_by_platform, "all": all_models}


def _safe_member_avatar_url(room_mod, room, platform, avatar):
    if isinstance(room, str) and isinstance(avatar, str) and avatar:
        try:
            return room_mod.validate_avatar(avatar, room_name=room)
        except Exception:
            pass
    return platform_icon_url(platform)


def enrich_members(room_mod, meta, cursors, catalog=None, first_sender=None,
                   room=None):
    catalog = catalog or {}
    room = room or meta.get("room")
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
        configured_model = str(member.get("model") or "").strip()
        detected_model = info.get("model") or ""
        permissions = room_mod.member_permissions(member)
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
            "model": configured_model or detected_model,
            "configuredModel": configured_model,
            "detectedModel": detected_model,
            "reasoningEffort": str(member.get("reasoningEffort") or "").strip(),
            "avatarUrl": _safe_member_avatar_url(
                room_mod, room, platform, member.get("avatar")),
            "permissions": permissions,
            "accessLevel": permissions.get("accessLevel"),
            "ack": int((cursors or {}).get(key) or 0),
            "joinedAt": member.get("joinedAt"),
        })
    return out


# ------------------------------------------------------------------ 独立窗口启动

def _find_app_browser(platform=None, isfile=None, which=None):
    """查找本机 Edge / Chrome 可执行文件（Windows / macOS / Linux 三端）。"""
    platform = sys.platform if platform is None else platform
    isfile = os.path.isfile if isfile is None else isfile
    which = shutil.which if which is None else which
    override = os.environ.get("HCB_UI_BROWSER")
    if override and isfile(override):
        return override
    if platform.startswith("win"):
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
                        if val and isfile(val):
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
                if isfile(candidate):
                    return candidate
        return None
    if platform == "darwin":
        home = os.path.expanduser("~")
        candidates = (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            os.path.join(home, "Applications", "Google Chrome.app",
                         "Contents", "MacOS", "Google Chrome"),
            os.path.join(home, "Applications", "Microsoft Edge.app",
                         "Contents", "MacOS", "Microsoft Edge"),
        )
        for candidate in candidates:
            if isfile(candidate):
                return candidate
        return None
    for name in ("google-chrome", "google-chrome-stable", "chromium",
                 "chromium-browser", "microsoft-edge",
                 "microsoft-edge-stable"):
        found = which(name)
        if found:
            return found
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


AVATAR_ROUTES = _load_sibling(
    "native_room_ui_avatar_routes", "room_ui_avatars.py")


class RoomUIHandler(AVATAR_ROUTES.AvatarRoutesMixin, BaseHTTPRequestHandler):
    initial_room = None
    once_flag = False
    server_version = "PatchbayRoomUI/1"

    def _avatar_room_module(self):
        return room_module()

    def _avatar_default_url(self, platform):
        return platform_icon_url(platform)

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

    def _read_json_body(self, max_bytes=MAX_POST_BYTES):
        raw_len = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_len)
        except Exception:
            raise ValueError("invalid_content_length")
        if length < 0 or length > max_bytes:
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
        if path == "/api/rooms":
            return self._create_room()
        prefix = "/api/rooms/"
        if path.startswith(prefix):
            rest = path[len(prefix):]
            parts = rest.split("/")
            if len(parts) == 2 and parts[0]:
                room = urllib.parse.unquote(parts[0])
                action = parts[1]
                if action == "member-avatar":
                    return self._member_avatar(room)
                if action == "member-role":
                    return self._member_role(room)
                if action == "member-config":
                    return self._member_config(room)
                if action == "members":
                    return self._room_members(room)
                if action == "config":
                    return self._room_config(room)
                if action == "delete":
                    return self._room_delete(room)
                if action == "send":
                    return self._send_message(room)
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

    def _forbidden_origin(self):
        if not self._local_origin_ok():
            self._send_json(403, {"ok": False, "error": "forbidden_origin"})
            return True
        return False

    def _parse_member_spec(self, room_mod, item):
        """解析并校验单个成员规格 -> (spec, error_code, detail)。"""
        if isinstance(item, str):
            raw = item.strip()
            platform, sep, sid = raw.partition(":")
            platform, sid = platform.strip(), sid.strip()
            if not sep or not platform or not sid:
                return None, "invalid_member", "member must be platform:id"
            data = {"platform": platform, "id": sid}
        elif isinstance(item, dict):
            data = dict(item)
            platform = data.get("platform")
            sid = data.get("id")
            key = data.get("key")
            if ((not platform or not sid) and isinstance(key, str)
                    and ":" in key):
                p, _, s = key.partition(":")
                platform = platform or p.strip()
                sid = sid or s.strip()
            if (not isinstance(platform, str) or not platform.strip()
                    or not isinstance(sid, str) or not sid.strip()):
                return None, "invalid_member", "platform and id are required"
            platform, sid = platform.strip(), sid.strip()
            normalized_key = "%s:%s" % (platform, sid)
            if key not in (None, "") and key != normalized_key:
                return None, "invalid_member", "member key mismatch"
            data["platform"] = platform
            data["id"] = sid
        else:
            return None, "invalid_member", "member must be object or string"
        spec = {"platform": data["platform"], "id": data["id"],
                "key": "%s:%s" % (data["platform"], data["id"])}
        if "role" in data and data["role"] is not None:
            if not isinstance(data["role"], str):
                return None, "invalid_role", "role must be a string"
            try:
                role = room_mod.clean_role(data["role"])
            except room_mod.RoomError as exc:
                return None, "invalid_role", str(exc)
            if role:
                spec["role"] = role
        if "model" in data and data["model"] is not None:
            if not isinstance(data["model"], str):
                return None, "invalid_model", "model must be a string"
            try:
                spec["model"] = room_mod.validate_model(data["model"])
            except room_mod.RoomError as exc:
                return None, "invalid_model", str(exc)
        if "push" in data and data["push"] is not None:
            if not isinstance(data["push"], bool):
                return None, "invalid_push", "push must be a boolean"
            spec["push"] = data["push"]
        if "permissions" in data and data["permissions"] is not None:
            if not isinstance(data["permissions"], dict):
                return None, "invalid_permissions", \
                    "permissions must be an object"
            try:
                spec["permissions"] = room_mod.normalize_permissions(
                    data["permissions"])
            except room_mod.RoomError as exc:
                return None, "invalid_permissions", str(exc)
        return spec, None, None

    def _validate_member_defaults(self, room_mod, data):
        defaults = {}
        if data.get("role") is not None:
            if not isinstance(data["role"], str):
                return None, ("invalid_role", "role must be a string")
            try:
                role = room_mod.clean_role(data["role"])
            except room_mod.RoomError as exc:
                return None, ("invalid_role", str(exc))
            if role:
                defaults["role"] = role
        if data.get("model") is not None:
            if not isinstance(data["model"], str):
                return None, ("invalid_model", "model must be a string")
            try:
                defaults["model"] = room_mod.validate_model(data["model"])
            except room_mod.RoomError as exc:
                return None, ("invalid_model", str(exc))
        if data.get("push") is not None:
            if not isinstance(data["push"], bool):
                return None, ("invalid_push", "push must be a boolean")
            defaults["push"] = data["push"]
        if data.get("permissions") is not None:
            if not isinstance(data["permissions"], dict):
                return None, ("invalid_permissions",
                              "permissions must be an object")
            try:
                defaults["permissions"] = room_mod.normalize_permissions(
                    data["permissions"])
            except room_mod.RoomError as exc:
                return None, ("invalid_permissions", str(exc))
        return defaults, None

    def _create_room(self):
        if self._forbidden_origin():
            return
        data = self._read_json_body()
        room_mod = room_module()
        room = data.get("room")
        if not isinstance(room, str):
            return self._send_json(400, {
                "ok": False, "error": "invalid_room_name"})
        try:
            room_mod.validate_room_name(room)
        except Exception as exc:
            return self._send_json(400, {
                "ok": False, "error": "invalid_room_name",
                "detail": str(exc)})
        topic = data.get("topic", "")
        if topic is None:
            topic = ""
        if not isinstance(topic, str):
            return self._send_json(400, {
                "ok": False, "error": "invalid_topic"})
        try:
            room_mod.validate_topic(topic)
        except room_mod.RoomError as exc:
            return self._send_json(400, {
                "ok": False, "error": "invalid_topic", "detail": str(exc)})
        raw_hops = data.get("maxHops", room_mod.DEFAULT_MAX_HOPS)
        if raw_hops is None:
            raw_hops = room_mod.DEFAULT_MAX_HOPS
        try:
            max_hops = room_mod.validate_max_hops(raw_hops)
        except room_mod.RoomError as exc:
            return self._send_json(400, {
                "ok": False, "error": "invalid_max_hops",
                "detail": str(exc)})
        raw_members = data.get("members", [])
        if raw_members is None:
            raw_members = []
        if not isinstance(raw_members, list):
            return self._send_json(400, {
                "ok": False, "error": "invalid_members"})
        members = []
        for item in raw_members:
            spec, error, detail = self._parse_member_spec(room_mod, item)
            if error:
                return self._send_json(400, {
                    "ok": False, "error": error, "detail": detail})
            members.append(spec)
        try:
            meta = room_mod.create_room(
                room, topic=topic, members=members, max_hops=max_hops)
        except room_mod.RoomError as exc:
            return self._send_json(400, {
                "ok": False, "error": "room_error", "detail": str(exc)})
        return self._send_json(200, {
            "ok": True, "action": "room", "status": "created",
            "room": room, "meta": meta,
            "detail": {"created": bool(meta.get("created")),
                       "members": len(meta.get("members") or [])}})

    def _room_config(self, room):
        if self._forbidden_origin():
            return
        room_mod = room_module()
        try:
            room_mod.validate_room_name(room)
        except Exception as exc:
            return self._send_json(400, {
                "ok": False, "error": "invalid_room_name",
                "detail": str(exc)})
        if room_mod.read_meta(room) is None:
            return self._send_json(404, {
                "ok": False, "error": "room_not_found", "room": room})
        data = self._read_json_body()
        topic = data.get("topic", None)
        max_hops = data.get("maxHops", None)
        if topic is None and max_hops is None:
            return self._send_json(400, {
                "ok": False, "error": "invalid_config"})
        if topic is not None:
            if not isinstance(topic, str):
                return self._send_json(400, {
                    "ok": False, "error": "invalid_topic"})
            try:
                room_mod.validate_topic(topic)
            except room_mod.RoomError as exc:
                return self._send_json(400, {
                    "ok": False, "error": "invalid_topic",
                    "detail": str(exc)})
        if max_hops is not None:
            try:
                room_mod.validate_max_hops(max_hops)
            except room_mod.RoomError as exc:
                return self._send_json(400, {
                    "ok": False, "error": "invalid_max_hops",
                    "detail": str(exc)})
        try:
            meta = room_mod.update_room(
                room, topic=topic, max_hops=max_hops)
        except room_mod.RoomError as exc:
            return self._send_json(400, {
                "ok": False, "error": "room_error", "detail": str(exc)})
        return self._send_json(200, {
            "ok": True, "action": "room", "status": "updated",
            "room": room, "meta": meta})

    def _room_delete(self, room):
        if self._forbidden_origin():
            return
        room_mod = room_module()
        try:
            room_mod.validate_room_name(room)
        except Exception as exc:
            return self._send_json(400, {
                "ok": False, "error": "invalid_room_name",
                "detail": str(exc)})
        if room_mod.read_meta(room) is None:
            return self._send_json(404, {
                "ok": False, "error": "room_not_found", "room": room})
        data = self._read_json_body()
        confirm = data.get("confirm")
        if not isinstance(confirm, str) or confirm != room:
            return self._send_json(400, {
                "ok": False, "error": "confirm_mismatch"})
        try:
            result = room_mod.delete_room(room)
        except room_mod.RoomError as exc:
            return self._send_json(404, {
                "ok": False, "error": "room_not_found",
                "detail": str(exc)})
        return self._send_json(200, {
            "ok": True, "action": "room", "status": "deleted",
            "room": room, "detail": result})

    def _room_members(self, room):
        if self._forbidden_origin():
            return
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
        action = data.get("action")
        if action not in ("add", "remove"):
            return self._send_json(400, {
                "ok": False, "error": "invalid_action"})
        raw_items = data.get("members")
        if raw_items is None and "member" in data:
            raw_items = [data.get("member")]
        if raw_items is None:
            raw_items = []
        if not isinstance(raw_items, list) or not raw_items:
            return self._send_json(400, {
                "ok": False, "error": "invalid_members"})
        existing = {
            m.get("key") or room_mod.member_key(
                m.get("platform"), m.get("id"))
            for m in meta.get("members") or []}
        if action == "add":
            defaults, bad = self._validate_member_defaults(room_mod, data)
            if bad:
                return self._send_json(400, {
                    "ok": False, "error": bad[0], "detail": bad[1]})
            specs = []
            for item in raw_items:
                spec, error, detail = self._parse_member_spec(room_mod, item)
                if error:
                    return self._send_json(400, {
                        "ok": False, "error": error, "detail": detail})
                for field, value in defaults.items():
                    if field not in spec:
                        spec[field] = value
                specs.append(spec)
            try:
                new_meta = room_mod.join_room(room, specs)
            except room_mod.RoomError as exc:
                return self._send_json(400, {
                    "ok": False, "error": "room_error",
                    "detail": str(exc)})
            added = [spec["key"] for spec in specs]
            return self._send_json(200, {
                "ok": True, "action": "room", "status": "updated",
                "room": room, "meta": new_meta, "added": added,
                "members": [m.get("key") for m in
                            new_meta.get("members") or []]})
        keys = []
        for item in raw_items:
            if isinstance(item, str):
                key = item.strip()
            elif isinstance(item, dict):
                spec, error, detail = self._parse_member_spec(room_mod, item)
                if error:
                    return self._send_json(400, {
                        "ok": False, "error": error, "detail": detail})
                key = spec["key"]
            else:
                key = ""
            if not key:
                return self._send_json(400, {
                    "ok": False, "error": "invalid_member"})
            if key not in existing:
                return self._send_json(403, {
                    "ok": False, "error": "member_not_in_room",
                    "room": room, "member": key})
            keys.append(key)
        try:
            result = room_mod.leave_room(
                room, [{"key": key} for key in keys])
        except room_mod.RoomError as exc:
            return self._send_json(400, {
                "ok": False, "error": "room_error", "detail": str(exc)})
        new_meta = result.get("meta") or {}
        return self._send_json(200, {
            "ok": True, "action": "room", "status": "updated",
            "room": room, "meta": new_meta,
            "removed": result.get("removed", 0), "members": keys})

    def _member_config(self, room):
        if self._forbidden_origin():
            return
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
        member = data.get("member")
        if not isinstance(member, str) or not member.strip():
            return self._send_json(400, {
                "ok": False, "error": "invalid_member"})
        member = member.strip()
        keys = {
            m.get("key") or room_mod.member_key(
                m.get("platform"), m.get("id"))
            for m in meta.get("members") or []}
        if member not in keys:
            return self._send_json(403, {
                "ok": False, "error": "member_not_in_room",
                "room": room, "member": member})
        kwargs = {}
        if "role" in data:
            if not isinstance(data["role"], str):
                return self._send_json(400, {
                    "ok": False, "error": "invalid_role"})
            try:
                room_mod.validate_role(data["role"])
            except room_mod.RoomError as exc:
                return self._send_json(400, {
                    "ok": False, "error": "invalid_role",
                    "detail": str(exc)})
            kwargs["role"] = data["role"]
        if "model" in data:
            if not isinstance(data["model"], str):
                return self._send_json(400, {
                    "ok": False, "error": "invalid_model"})
            try:
                room_mod.validate_model(data["model"])
            except room_mod.RoomError as exc:
                return self._send_json(400, {
                    "ok": False, "error": "invalid_model",
                    "detail": str(exc)})
            kwargs["model"] = data["model"]
        if "reasoningEffort" in data:
            if not isinstance(data["reasoningEffort"], str):
                return self._send_json(400, {
                    "ok": False, "error": "invalid_reasoning_effort"})
            try:
                room_mod.validate_reasoning_effort(data["reasoningEffort"])
            except room_mod.RoomError as exc:
                return self._send_json(400, {
                    "ok": False, "error": "invalid_reasoning_effort",
                    "detail": str(exc)})
            kwargs["reasoning_effort"] = data["reasoningEffort"]
        if "push" in data:
            if not isinstance(data["push"], bool):
                return self._send_json(400, {
                    "ok": False, "error": "invalid_push"})
            kwargs["push"] = data["push"]
        if "permissions" in data:
            if not isinstance(data["permissions"], dict):
                return self._send_json(400, {
                    "ok": False, "error": "invalid_permissions"})
            try:
                room_mod.normalize_permissions(data["permissions"])
            except room_mod.RoomError as exc:
                return self._send_json(400, {
                    "ok": False, "error": "invalid_permissions",
                    "detail": str(exc)})
            kwargs["permissions"] = data["permissions"]
        try:
            entry = room_mod.set_member_config(room, member, **kwargs)
        except room_mod.RoomError as exc:
            return self._send_json(400, {
                "ok": False, "error": "invalid_config",
                "detail": str(exc)})
        try:
            first_sender = _first_broadcast_sender(
                room_mod.read_events(room))
        except Exception:
            first_sender = ""
        display_role = resolve_member_display_role(entry, first_sender)
        permissions = room_mod.member_permissions(entry)
        return self._send_json(200, {
            "ok": True, "action": "room", "status": "updated",
            "room": room, "member": member,
            "role": entry.get("role"),
            "displayRole": display_role,
            "model": entry.get("model") or "",
            "reasoningEffort": entry.get("reasoningEffort") or "",
            "push": bool(entry.get("push", True)),
            "permissions": permissions,
            "accessLevel": permissions.get("accessLevel"),
            "memberConfig": entry,
            "detail": {"member": member, "role": entry.get("role"),
                       "displayRole": display_role,
                       "model": entry.get("model") or "",
                       "reasoningEffort": entry.get("reasoningEffort") or "",
                       "push": bool(entry.get("push", True)),
                       "permissions": permissions}})

    def _enriched_event(self, room_mod, room, seq):
        meta = room_mod.read_meta(room) or {}
        events = room_mod.history_with_receipts(room)
        target = None
        for event in events:
            if int(event.get("seq") or 0) == int(seq):
                target = event
                break
        if target is None:
            return None
        all_events = room_mod.read_events(room)
        first_sender = _first_broadcast_sender(all_events)
        try:
            info = room_mod.room_info(room)
            cursors = {item["member"]: int(item.get("lastAckSeq") or 0)
                       for item in info.get("cursors") or []}
        except Exception:
            cursors = {}
        members = enrich_members(room_mod, meta, cursors, get_catalog(),
                                 first_sender=first_sender, room=room)
        enriched = enrich_events([target], members, first_sender)
        return enriched[0] if enriched else target

    def _send_message(self, room):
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
        data = self._read_json_body(max_bytes=MAX_SEND_REQUEST_BYTES)
        body = data.get("body")
        if not isinstance(body, str) or not body.strip():
            return self._send_json(400, {
                "ok": False, "error": "invalid_body"})
        if len(body.encode("utf-8")) > MAX_SEND_BODY_BYTES:
            return self._send_json(413, {
                "ok": False, "error": "body_too_large",
                "maxBytes": MAX_SEND_BODY_BYTES})
        sender = data.get("from")
        if sender not in (None, "", UI_SENDER):
            return self._send_json(400, {
                "ok": False, "error": "invalid_from"})
        no_push = data.get("noPush", True)
        if not isinstance(no_push, bool):
            return self._send_json(400, {
                "ok": False, "error": "invalid_no_push"})
        resume = data.get("resume", False)
        if not isinstance(resume, bool) or (resume and no_push):
            return self._send_json(400, {
                "ok": False, "error": "invalid_resume"})
        member_keys = {
            m.get("key") or room_mod.member_key(m.get("platform"), m.get("id"))
            for m in meta.get("members") or []}
        raw_to = data.get("to")
        targets = None
        if raw_to is not None:
            if not isinstance(raw_to, list):
                return self._send_json(400, {
                    "ok": False, "error": "invalid_to"})
            seen = set()
            targets = []
            for value in raw_to:
                if not isinstance(value, str) or not value.strip():
                    return self._send_json(400, {
                        "ok": False, "error": "invalid_to"})
                key = value.strip()
                if key not in member_keys:
                    return self._send_json(400, {
                        "ok": False, "error": "invalid_to", "target": key})
                if key not in seen:
                    seen.add(key)
                    targets.append(key)
            if not targets:
                targets = None
        role = data.get("role")
        if role is not None and not isinstance(role, str):
            return self._send_json(400, {
                "ok": False, "error": "invalid_role"})
        try:
            role = room_mod.clean_role(role) if role is not None else None
        except room_mod.RoomError as exc:
            return self._send_json(400, {
                "ok": False, "error": "invalid_role", "detail": str(exc)})
        reply_to = data.get("replyTo")
        if reply_to is not None:
            if not isinstance(reply_to, str):
                return self._send_json(400, {
                    "ok": False, "error": "invalid_reply_to"})
            reply_to = reply_to.strip() or None
        # 仅在实时推送且目标成员 allowResume=true 时才允许冷唤醒离线成员。
        # 实时推送交给后台守护线程扇出：HTTP 立即返回 queued，慢速冷唤醒
        # 不再卡住前端；最终投递回执由轮询 receiptsRev 局部刷新。
        verdict = room_mod.send_event(
            room, body, sender=UI_SENDER, to=targets, no_push=no_push,
            resume=resume, pusher=getattr(self.server, "pusher", None),
            role=role, force_resume=False, reply_to=reply_to,
            async_fanout=not no_push)
        if not verdict.get("ok"):
            fail_detail = verdict.get("detail") or {}
            if (reply_to
                    and fail_detail.get("reason") == "room_error"
                    and "parent event" in str(fail_detail.get("error") or "")):
                return self._send_json(400, {
                    "ok": False, "error": "invalid_reply_to",
                    "replyTo": reply_to})
            return self._send_json(400, {
                "ok": False, "error": "send_failed",
                "detail": fail_detail})
        seq = int(verdict.get("seq") or 0)
        event = self._enriched_event(room_mod, room, seq)
        detail = verdict.get("detail") or {}
        pending = bool(detail.get("pendingFanout"))
        return self._send_json(200, {
            "ok": True, "action": "room",
            "status": verdict.get("status") or "queued",
            "room": room, "seq": seq, "eventId": verdict.get("eventId"),
            "deliveries": verdict.get("deliveries") or [],
            "pendingFanout": pending,
            "event": event,
            "detail": {"noPush": no_push, "to": targets, "resume": resume,
                       "role": role, "replyTo": reply_to,
                       "hop": detail.get("hop"),
                       "maxHops": detail.get("maxHops"),
                       "pendingFanout": pending},
        })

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
        if path == "/api/catalog":
            refresh = str((query.get("refresh") or [""])[0]).strip().lower()
            try:
                data = (refresh_catalog_sync()
                        if refresh in ("1", "true", "yes") else get_catalog())
            except Exception:
                data = {}
            sessions = catalog_sessions(data)
            return self._send_json(200, {
                "ok": True, "action": "catalog", "status": "received",
                "sessions": sessions, "catalog": sessions,
                "count": len(sessions)})
        if path.startswith("/api/platform-icon/"):
            platform = urllib.parse.unquote(
                path[len("/api/platform-icon/"):])
            svg = icons_module().platform_icon_svg(platform)
            if svg is None or "/" in platform:
                return self._send_json(404, {
                    "ok": False, "error": "platform_icon_not_found"})
            return self._send_bytes(
                200, svg.encode("utf-8"), "image/svg+xml; charset=utf-8")
        if path == "/api/models":
            try:
                models = discover_models()
            except Exception:
                models = {"byPlatform": {}, "all": []}
            return self._send_json(200, {
                "ok": True, "action": "models",
                "byPlatform": models.get("byPlatform") or {},
                "all": models.get("all") or []})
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
            if (len(parts) == 3 and parts[0]
                    and parts[1] == "avatars"):
                room = urllib.parse.unquote(parts[0])
                filename = urllib.parse.unquote(parts[2])
                return self._member_avatar_file(room, filename)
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
        receipts_rev = _int_param(query, "receiptsRev", None)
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
                                 first_sender=first_sender, room=room)
        enriched_events = enrich_events(events, members, first_sender)
        # 回执游标：receipts.jsonl 按追加顺序的记录条数。轮询携带上次的
        # 条数，只取之后追加的回执（后台异步扇出完成后自动下发）。
        _, receipt_log = room_mod.read_receipt_log(room)
        receipts_rev_now = len(receipt_log)
        receipts_updated = []
        if receipts_rev is not None and receipts_rev < receipts_rev_now:
            tail = {}
            for rec in receipt_log[max(0, receipts_rev):]:
                tail[rec.get("eventId")] = rec
            receipts_updated = [
                {"eventId": rec.get("eventId"), "seq": rec.get("seq"),
                 "receiptTs": rec.get("ts"),
                 "deliveries": list(rec.get("deliveries") or [])}
                for rec in tail.values()]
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
            "receiptsRev": receipts_rev_now,
            "receiptsUpdated": receipts_updated,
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


def _desktop_config_path(home=None):
    """~/.hcb/desktop.json 路径（HCB_HOME 可覆盖；仅存放本机桌面端定位信息）。"""
    base = home if home is not None else (
        os.environ.get("HCB_HOME") or os.path.join(os.path.expanduser("~"), ".hcb"))
    return os.path.join(base, "desktop.json")


def record_desktop_repo_root(repo_root=None, home=None):
    """把当前仓库路径写入 ~/.hcb/desktop.json 的 repoRoot（只写路径，不碰凭据）。

    供安装版 Tauri 桌面前端在脱离仓库目录时自动定位 hcb.py；合并已有 JSON 的
    其它键，坏文件/写入失败静默忽略，绝不阻塞监控台启动。
    """
    root = repo_root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    root = os.path.realpath(root)
    if not os.path.isfile(os.path.join(root, "hcb.py")):
        return None
    path = _desktop_config_path(home)
    try:
        data = {}
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    loaded = json.load(fh)
                if isinstance(loaded, dict):
                    data = dict(loaded)
            except Exception:
                data = {}
        data["repoRoot"] = root
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
        return path
    except Exception:
        return None


def make_server(host=DEFAULT_HOST, port=0, room=None, once=False, pusher=None):
    attrs = {"initial_room": room, "once_flag": bool(once)}
    handler = type("BoundRoomUIHandler", (RoomUIHandler,), attrs)
    httpd = ThreadingHTTPServer((host, int(port)), handler)
    httpd.daemon_threads = True
    httpd.room = room
    httpd.once = bool(once)
    httpd.pusher = pusher
    return httpd


def server_url(host, port, room=None):
    base = "http://%s:%d/" % (host, port)
    if room:
        base += "?room=" + urllib.parse.quote(room)
    return base


def serve(room=None, host=DEFAULT_HOST, port=0, open_window=True,
          once=False, pusher=None):
    record_desktop_repo_root()
    httpd = make_server(host=host, port=port, room=room, once=once,
                        pusher=pusher)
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


# ------------------------------------------------------------------ 静态单页 UI

def _load_page_html():
    """读取与后端同目录的离线单页模板（零外部 CDN）。"""
    path = os.path.join(HERE, "room_ui_page.html")
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


PAGE_HTML = _load_page_html()
