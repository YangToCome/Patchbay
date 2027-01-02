# -*- coding: utf-8 -*-
"""
native-harnesses.py -- 十工具接入：新增 7 款 Harness 的只读会话发现

覆盖 workbuddy / dsh / zcode / minimax / opencode / stepcode / pi。
只读、零第三方依赖、优雅降级：任一工具缺库、缺可执行文件、超时或异常，
都不影响其余工具的发现结果（单工具失败只返回空列表）。

安全红线（不可放宽）：
- OpenCode 一律走 `opencode-cli api session.list`，绝不直读它的本地数据库
- 绝不读取任何凭据类文件（会话密钥、令牌、授权文件、票据）
- SQLite 一律以 file:...?mode=ro 只读打开，且 finally 关闭连接
- 发现过程不触发任何模型、不发送任何消息

用法: python native-harnesses.py [--json]
"""
import glob
import json
import ntpath
import os
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

import runpy

# Also loaded by path from native-sessions.py; do not depend on the caller's sys.path.
child_env = runpy.run_path(os.path.join(os.path.dirname(__file__), "identity_env.py"))["child_env"]


HOME = os.path.expanduser("~")
LOCALAPPDATA = os.environ.get("LOCALAPPDATA") or os.path.join(
    HOME, "AppData", "Local")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 各工具的权威存储根目录（测试可用 mock.patch.object 指向临时目录）
WORKBUDDY_DIRS = (os.path.join(HOME, ".workbuddy"),
                  os.path.join(HOME, ".workbuddy-ai"))
CODEBUDDY_HOME_DIR = os.path.join(HOME, ".codebuddy")
if os.name == "nt":
    _CODEBUDDY_DATA_DIR = os.path.join(LOCALAPPDATA, "CodeBuddyExtension")
elif sys.platform == "darwin":
    _CODEBUDDY_DATA_DIR = os.path.join(
        HOME, "Library", "Application Support", "CodeBuddyExtension")
else:
    _CODEBUDDY_DATA_DIR = os.path.join(
        HOME, ".local", "share", "CodeBuddyExtension")
# CodeBuddy CLI/扩展共用鉴权目录（与 CODEBUDDY_CONFIG_DIR 无关）；仅 stat 不读内容。
CODEBUDDY_AUTH_DIR = os.path.join(
    _CODEBUDDY_DATA_DIR, "Data", "Public", "auth")
DSH_HOME = os.path.join(HOME, ".dsh")
ZCODE_HOME = os.path.join(HOME, ".zcode")
MINIMAX_HOME = os.path.join(HOME, ".minimax")
STEPCODE_HOME = os.path.join(HOME, ".stepcode")
PI_HOME = os.path.join(HOME, ".pi-desktop")

OPENCODE_TIMEOUT = 20
ZSTD_TIMEOUT = 10
MIN_PREFIX = 6
SEND_TIMEOUT = 300
STEPCODE_TIMEOUT = 15
STEPCODE_DEFAULT_PORT = 3077

PLATFORMS = ("workbuddy", "dsh", "zcode", "minimax", "opencode",
             "stepcode", "pi")

# 各工具的通道能力（诚实标注，不假装有门）
CAPABILITY = {
    "workbuddy": {
        "live": {"available": False, "kind": "cli-service", "auth": "password"},
        "cold": {"available": True, "kind": "cli-resume", "verified": False},
        "capabilities": ["skill", "acc", "cold-resume"]},
    "dsh": {
        "live": {"available": False, "kind": "none", "auth": "none"},
        "cold": {"available": True, "kind": "cli-resume", "verified": False},
        "capabilities": ["skill", "acc", "cold-resume"]},
    "zcode": {
        "live": {"available": False, "kind": "none", "auth": "none"},
        "cold": {"available": True, "kind": "cli-resume", "verified": False},
        "capabilities": ["skill", "acc", "cold-resume"]},
    "minimax": {
        "live": {"available": False, "kind": "none", "auth": "none"},
        "cold": {"available": False, "kind": "none", "verified": False},
        "capabilities": ["skill", "acc", "native-collab"]},
    "opencode": {
        "live": {"available": True, "kind": "cli-service", "auth": "service"},
        "cold": {"available": True, "kind": "cli-resume", "verified": False},
        "capabilities": ["skill", "acc", "cold-resume"]},
    "stepcode": {
        "live": {"available": True, "kind": "http", "auth": "cookie"},
        "cold": {"available": False, "kind": "none", "verified": False},
        "capabilities": ["skill", "acc"]},
    "pi": {
        "live": {"available": False, "kind": "none", "auth": "private"},
        "cold": {"available": False, "kind": "none", "verified": False},
        "capabilities": ["skill", "acc", "native-collab"]},
}

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


# ------------------------------------------------------------------ 基础工具

def _pid_alive(pid):
    """Return process liveness using the native probe for each platform."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except Exception:
            return None
        return True
    try:
        import ctypes
        from ctypes import wintypes
    except ImportError:
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                     wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE,
                                            ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259
    finally:
        kernel32.CloseHandle(handle)


def _sqlite_rows(path, table, wanted, filters=(), order=None, limit=None):
    """只读查询一张表；只选实际存在的列，缺失列补 None。

    filters: [(column, sql_fragment, params)]；列不存在时该条件被丢弃。
    任何异常都返回空列表（优雅降级）。
    """
    if not path or not os.path.isfile(path):
        return []
    con = None
    try:
        uri = "file:" + path.replace("\\", "/") + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        con.row_factory = sqlite3.Row
        cols = {r[1] for r in con.execute("PRAGMA table_info(%s)" % table)}
        if not cols:
            return []
        select = [name if name in cols else "NULL AS %s" % name
                  for name in wanted]
        sql = "SELECT %s FROM %s" % (", ".join(select), table)
        where = []
        params = []
        for filt in filters:
            col, frag = filt[0], filt[1]
            frag_params = filt[2] if len(filt) > 2 else ()
            if col not in cols:
                continue
            where.append(frag)
            params.extend(frag_params)
        if where:
            sql += " WHERE " + " AND ".join(where)
        if order and all(c in cols for c in order[0]):
            sql += " ORDER BY " + ", ".join(order[0])
        if limit:
            sql += " LIMIT %d" % int(limit)
        return [dict(r) for r in con.execute(sql, params).fetchall()]
    except Exception:
        return []
    finally:
        if con is not None:
            try:
                con.close()
            except Exception:
                pass


def _sqlite_match(path, table, column, target, filters=()):
    """在只读表里做「精确 + 前缀」匹配，返回命中的 id 列表。

    精确命中优先；不足 6 位的前缀一律不匹配（与既有三端规则一致）。
    """
    if not path or not os.path.isfile(path):
        return []
    exact = _sqlite_rows(path, table, (column,),
                         filters=list(filters)
                         + [(column, "%s = ?" % column, (target,))],
                         limit=50)
    hits = [r[column] for r in exact if r.get(column)]
    if hits:
        return hits
    if not target or len(str(target)) < MIN_PREFIX:
        return []
    esc = str(target).replace("\\", "\\\\").replace("%", "\\%").replace(
        "_", "\\_")
    rows = _sqlite_rows(path, table, (column,),
                         filters=list(filters)
                         + [(column, "%s LIKE ? ESCAPE '\\'" % column,
                             (esc + "%",))],
                         limit=50)
    return [r[column] for r in rows
            if r.get(column) and str(r[column]).lower().startswith(
                str(target).lower())]


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def _epoch_ms(value):
    """各工具的权威库时间列统一是 epoch 毫秒，原样保留。"""
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _record(platform, sid, title=None, cwd=None, status=None,
            last_activity=None, source=None, live=False, confidence="exact",
            extra=None):
    """统一会话记录（字段与《十工具接入实证分析》3.1 对齐）。"""
    cap = CAPABILITY.get(platform, {})
    rec = {
        "platform": platform,
        "id": sid,
        "title": title,
        "cwd": cwd,
        "status": status,
        "lastActivity": last_activity,
        "source": source,
        "live": dict(cap.get("live", {"available": False, "kind": "none",
                                      "auth": "none"})),
        "cold": dict(cap.get("cold", {"available": False, "kind": "none",
                                      "verified": False})),
        "capabilities": list(cap.get("capabilities", ["skill", "acc"])),
        "confidence": confidence,
    }
    if live:
        rec["live"] = dict(rec["live"], available=True)
    if extra:
        rec.update(extra)
    return rec


# ------------------------------------------------------------------ WorkBuddy

def _workbuddy_live_index():
    """~/.workbuddy/sessions/<pid>.json -> sessionId -> 活会话信息。"""
    index = {}
    for base in WORKBUDDY_DIRS:
        for path in glob.glob(os.path.join(base, "sessions", "*.json")):
            data = _read_json(path)
            if not isinstance(data, dict):
                continue
            sid = data.get("sessionId")
            if not sid:
                continue
            pid = data.get("pid")
            try:
                pid = int(pid)
            except (TypeError, ValueError):
                pid = None
            index[sid] = {
                "pid": pid,
                "cwd": data.get("cwd"),
                "kind": data.get("kind"),
                "alive": bool(pid) and _pid_alive(pid) is True,
                "url": data.get("url") or data.get("endpoint"),
            }
    return index


def _workbuddy_sessions(target=None):
    db = os.path.join(WORKBUDDY_DIRS[0], "workbuddy.db")
    rows = _sqlite_rows(db, "sessions",
                         ("id", "cwd", "title", "custom_title", "status",
                          "created_at", "updated_at", "last_activity_at",
                          "deleted_at", "mode", "model"),
                         filters=[("deleted_at", "deleted_at IS NULL")],
                         order=(["updated_at DESC"],), limit=200)
    return rows


def discover_workbuddy():
    """workbuddy.db::sessions（排除已删除）+ 运行态 sessions/<pid>.json。"""
    live = _workbuddy_live_index()
    out = []
    seen = set()
    for base in WORKBUDDY_DIRS:
        db = os.path.join(base, "workbuddy.db")
        rows = _sqlite_rows(db, "sessions",
                             ("id", "cwd", "title", "custom_title", "status",
                              "created_at", "updated_at", "last_activity_at",
                              "deleted_at", "mode", "model"),
                             filters=[("deleted_at", "deleted_at IS NULL")],
                             order=(["updated_at DESC"],), limit=200)
        for row in rows:
            sid = row.get("id")
            if not sid or sid in seen:
                continue
            seen.add(sid)
            info = live.get(sid) or {}
            title = row.get("custom_title") or row.get("title")
            out.append(_record(
                "workbuddy", sid,
                title=title,
                cwd=row.get("cwd") or info.get("cwd"),
                status=row.get("status"),
                last_activity=_epoch_ms(row.get("last_activity_at")
                                        or row.get("updated_at")
                                        or row.get("created_at")),
                source="sqlite",
                live=bool(info.get("alive")) and info.get("kind")
                == "interactive",
                extra={"pid": info.get("pid"),
                       "mode": row.get("mode"),
                       "model": row.get("model")}))
    return out


def match_workbuddy(target):
    """WorkBuddy 会话 id 匹配（完整 id 或 >= 6 位唯一前缀）。"""
    hits = []
    for base in WORKBUDDY_DIRS:
        db = os.path.join(base, "workbuddy.db")
        for sid in _sqlite_match(db, "sessions", "id", target,
                                 filters=[("deleted_at", "deleted_at IS NULL")]):
            if sid not in hits:
                hits.append(sid)
    return hits


# ----------------------------------------------------------------------- DSH

def _dsh_uuid(name):
    name = os.path.basename(name)
    if name.startswith("session-"):
        name = name[len("session-"):]
    return name or None


def _dsh_projcache():
    """session_projcache.json -> {session-key: {"cwd","title"}}。"""
    data = _read_json(os.path.join(DSH_HOME, "storages",
                                   "session_projcache.json"))
    out = {}
    if not isinstance(data, dict):
        return out
    tables = data.get("tables")
    sessions = tables.get("sessions") if isinstance(tables, dict) else None
    if not isinstance(sessions, dict):
        return out
    for key, value in sessions.items():
        if not isinstance(value, dict):
            continue
        identity = value.get("identity") or {}
        rows = value.get("rows") or {}
        title = None
        raw_title = rows.get("title")
        if isinstance(raw_title, dict):
            title = raw_title.get("val")
        out[key] = {"cwd": identity.get("cwd"), "title": title}
    return out


def _read_zstd_first_line(path):
    """用系统 zstd CLI 只读解出首行；无 zstd 或失败返回 None。"""
    exe = shutil.which("zstd")
    if not exe:
        return None
    try:
        proc = subprocess.Popen([exe, "-dc", path], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL,
                                creationflags=CREATE_NO_WINDOW)
    except Exception:
        return None
    try:
        line = proc.stdout.readline()
    except Exception:
        line = b""
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=ZSTD_TIMEOUT)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    if not line:
        return None
    try:
        return json.loads(line.decode("utf-8", "replace"))
    except Exception:
        return None


def _dsh_header(path):
    """会话首行头：zstd 压缩走系统 CLI，普通 JSONL 直接读。"""
    if path.endswith(".zstd"):
        return _read_zstd_first_line(path)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            first = fh.readline()
        return json.loads(first)
    except Exception:
        return None


def _dsh_session_dirs():
    root = os.path.join(DSH_HOME, "sessions")
    for path in sorted(glob.glob(os.path.join(root, "*", "*"))):
        if os.path.isdir(path):
            yield path


def discover_dsh():
    """~/.dsh/sessions/**/<session-dir>/ + session_projcache.json。"""
    cache = _dsh_projcache()
    out = []
    seen = set()
    for path in _dsh_session_dirs():
        name = os.path.basename(path)
        uuid = _dsh_uuid(name)
        if not uuid:
            continue
        key = "session-%s" % uuid
        if uuid in seen:
            continue
        seen.add(uuid)
        info = cache.get(key) or cache.get(uuid) or {}
        header = None
        files = sorted(glob.glob(os.path.join(path, "*.jsonl*")))
        if files:
            header = _dsh_header(files[-1])
        cwd = (header or {}).get("cwd") or info.get("cwd")
        title = info.get("title")
        last = None
        if files:
            try:
                last = _epoch_ms(int(os.path.getmtime(files[-1]) * 1000))
            except Exception:
                last = None
        out.append(_record(
            "dsh", uuid,
            title=title,
            cwd=cwd,
            status=None,
            last_activity=last,
            source="jsonl",
            live=False,
            confidence="exact" if (header or info) else "weak",
            extra={"uuid": uuid,
                   "sessionKey": key,
                   "origin": (header or {}).get("origin"),
                   "parentSession": (header or {}).get("parentSession")}))
    return out


def match_dsh(target):
    """DSH 会话 id 匹配（裸 uuid 或 session-<uuid> 两种写法）。"""
    if not target:
        return []
    low = str(target).lower()
    hits = []
    for path in _dsh_session_dirs():
        uuid = _dsh_uuid(os.path.basename(path))
        if not uuid:
            continue
        if uuid.lower() == low or ("session-%s" % uuid).lower() == low:
            if uuid not in hits:
                hits.append(uuid)
    if hits:
        return hits
    if len(str(target)) < MIN_PREFIX:
        return []
    for path in _dsh_session_dirs():
        uuid = _dsh_uuid(os.path.basename(path))
        if not uuid:
            continue
        if uuid.lower().startswith(low):
            hits.append(uuid)
    return hits


# --------------------------------------------------------------------- ZCode

def _zcode_presence():
    presence = {}
    for row in _sqlite_rows(os.path.join(ZCODE_HOME, "cli", "db", "db.sqlite"),
                             "session_runtime_presence",
                             ("session_id", "owner_id", "process_id")):
        pid = row.get("process_id")
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            pid = None
        if pid and _pid_alive(pid) is True:
            presence[row.get("session_id")] = pid
    return presence


def _zcode_tasks():
    tasks = {}
    for row in _sqlite_rows(os.path.join(ZCODE_HOME, "v2", "tasks-index.sqlite"),
                             "tasks",
                             ("task_id", "title", "task_status", "workspace_path",
                              "updated_at", "deleted", "archived")):
        tid = row.get("task_id")
        if not tid:
            continue
        if row.get("deleted") or row.get("archived"):
            continue
        tasks[tid] = row
    return tasks


def discover_zcode():
    """zcode/cli/db/db.sqlite::session + session_runtime_presence，
    并用 zcode/v2/tasks-index.sqlite::tasks 聚合去重。"""
    presence = _zcode_presence()
    tasks = _zcode_tasks()
    out = []
    seen = set()
    for row in _sqlite_rows(os.path.join(ZCODE_HOME, "cli", "db", "db.sqlite"),
                             "session",
                             ("id", "directory", "path", "title", "task_type",
                              "time_created", "time_updated", "time_archived",
                              "time_deleted", "last_outcome", "permission"),
                             filters=[("time_deleted", "time_deleted IS NULL")],
                             order=(["time_updated DESC"],), limit=200):
        sid = row.get("id")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        task = tasks.get(sid) or {}
        out.append(_record(
            "zcode", sid,
            title=row.get("title") or task.get("title"),
            cwd=row.get("directory") or row.get("path")
            or task.get("workspace_path"),
            status=row.get("last_outcome") or task.get("task_status"),
            last_activity=_epoch_ms(row.get("time_updated")
                                    or task.get("updated_at")
                                    or row.get("time_created")),
            source="sqlite",
            live=sid in presence,
            extra={"pid": presence.get(sid),
                   "taskType": row.get("task_type"),
                   "permission": row.get("permission")}))
    for tid, task in tasks.items():
        if tid in seen:
            continue
        seen.add(tid)
        out.append(_record(
            "zcode", tid,
            title=task.get("title"),
            cwd=task.get("workspace_path"),
            status=task.get("task_status"),
            last_activity=_epoch_ms(task.get("updated_at")),
            source="sqlite",
            live=False,
            confidence="weak"))
    return out


def match_zcode(target):
    """ZCode 会话 id（sess_<uuid>）匹配。"""
    hits = []
    for sid in _sqlite_match(os.path.join(ZCODE_HOME, "cli", "db", "db.sqlite"),
                              "session", "id", target,
                              filters=[("time_deleted", "time_deleted IS NULL")]):
        if sid not in hits:
            hits.append(sid)
    for sid in _sqlite_match(os.path.join(ZCODE_HOME, "v2",
                                          "tasks-index.sqlite"),
                              "tasks", "task_id", target,
                              filters=[("deleted", "deleted = 0")]):
        if sid not in hits:
            hits.append(sid)
    return hits


# ------------------------------------------------------------------- MiniMax

def discover_minimax():
    """minimax/v2/sqlite/runtime-state.sqlite::local_runtime_sessions。"""
    rows = _sqlite_rows(
        os.path.join(MINIMAX_HOME, "v2", "sqlite", "runtime-state.sqlite"),
        "local_runtime_sessions",
        ("session_id", "title", "workspace_dir", "project_workspace_dir",
         "status", "archived", "created_at_ms", "updated_at_ms",
         "agent_name", "runtime", "session_type"),
        filters=[("archived", "archived = 0")],
        order=(["updated_at_ms DESC"],), limit=200)
    out = []
    for row in rows:
        sid = row.get("session_id")
        if not sid:
            continue
        out.append(_record(
            "minimax", sid,
            title=row.get("title"),
            cwd=row.get("workspace_dir") or row.get("project_workspace_dir"),
            status=row.get("status"),
            last_activity=_epoch_ms(row.get("updated_at_ms")
                                    or row.get("created_at_ms")),
            source="sqlite",
            live=False,
            extra={"agentName": row.get("agent_name"),
                   "runtime": row.get("runtime"),
                   "sessionType": row.get("session_type")}))
    return out


def match_minimax(target):
    """MiniMax 会话 id（mvs_<hex>）匹配。"""
    return _sqlite_match(
        os.path.join(MINIMAX_HOME, "v2", "sqlite", "runtime-state.sqlite"),
        "local_runtime_sessions", "session_id", target,
        filters=[("archived", "archived = 0")])


# ------------------------------------------------------------------ OpenCode

def _opencode_cli():
    """OpenCode CLI：卸载注册表的安装目录（opencode-cli.exe）。"""
    for base in _install_dirs(("OpenCode",)):
        for rel in (("opencode-cli.exe",), ("resources", "opencode-cli.exe")):
            path = os.path.join(base, *rel)
            if os.path.isfile(path):
                return path
    return None


def _opencode_sessions():
    """`opencode-cli api session.list` -> [session dict]（唯一权威入口）。"""
    exe = _opencode_cli()
    if not exe:
        return []
    try:
        proc = subprocess.run([exe, "api", "session.list"],
                              capture_output=True, timeout=OPENCODE_TIMEOUT,
                              creationflags=CREATE_NO_WINDOW)
    except Exception:
        return []
    if proc.returncode != 0:
        return []
    try:
        payload = json.loads(proc.stdout.decode("utf-8", "replace"))
    except Exception:
        return []
    rows = payload.get("data") if isinstance(payload, dict) else payload
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) \
        else []


def discover_opencode():
    """只走 `opencode-cli api session.list`（绝不直读本地数据库）。"""
    out = []
    for row in _opencode_sessions():
        sid = row.get("id")
        if not sid:
            continue
        location = row.get("location") or {}
        times = row.get("time") or {}
        out.append(_record(
            "opencode", sid,
            title=row.get("title"),
            cwd=location.get("directory"),
            status=row.get("outcome"),
            last_activity=_epoch_ms(times.get("updated")),
            source="cli-api",
            live=False,
            extra={"agent": row.get("agent"),
                   "projectID": row.get("projectID")}))
    return out


def match_opencode(target):
    """OpenCode 会话 id（ses_...）匹配：只认 CLI 列表结果。"""
    if not target:
        return []
    low = str(target).lower()
    exact = [r["id"] for r in _opencode_sessions()
             if r.get("id") and str(r["id"]).lower() == low]
    if exact:
        return exact
    if len(str(target)) < MIN_PREFIX:
        return []
    return [r["id"] for r in _opencode_sessions()
            if r.get("id") and str(r["id"]).lower().startswith(low)]


# ------------------------------------------------------------------ StepCode

def discover_stepcode():
    """stepcode/agent/index/session-search.v1.db::sessions，
    缺库时回退 agent/sessions/**/*.jsonl 首行。"""
    rows = _sqlite_rows(
        os.path.join(STEPCODE_HOME, "agent", "index", "session-search.v1.db"),
        "sessions",
        ("sid", "session_id", "cwd", "name", "first_message", "created_at",
         "modified_at", "last_activity_at", "message_count", "origin",
         "parent_session"),
        order=(["last_activity_at DESC"],), limit=200)
    out = []
    seen = set()
    for row in rows:
        sid = row.get("session_id")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        out.append(_record(
            "stepcode", sid,
            title=row.get("name"),
            cwd=row.get("cwd"),
            status=None,
            last_activity=_epoch_ms(row.get("last_activity_at")
                                    or row.get("modified_at")
                                    or row.get("created_at")),
            source="sqlite",
            live=False,
            extra={"origin": row.get("origin"),
                   "parentSession": row.get("parent_session"),
                   "messageCount": row.get("message_count")}))
    if out:
        return out
    for path in glob.glob(os.path.join(STEPCODE_HOME, "agent", "sessions",
                                       "**", "*.jsonl"), recursive=True):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                header = json.loads(fh.readline())
        except Exception:
            continue
        if not isinstance(header, dict):
            continue
        sid = header.get("id")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        last = None
        try:
            last = _epoch_ms(int(os.path.getmtime(path) * 1000))
        except Exception:
            last = None
        out.append(_record(
            "stepcode", sid,
            title=None,
            cwd=header.get("cwd"),
            status=None,
            last_activity=last,
            source="jsonl",
            live=False,
            confidence="weak"))
    return out


def match_stepcode(target):
    """StepCode 会话 id 匹配（索引库优先，回退 JSONL 首行）。"""
    hits = _sqlite_match(
        os.path.join(STEPCODE_HOME, "agent", "index", "session-search.v1.db"),
        "sessions", "session_id", target)
    if hits:
        return hits
    if not target:
        return []
    low = str(target).lower()
    out = []
    for path in glob.glob(os.path.join(STEPCODE_HOME, "agent", "sessions",
                                       "**", "*.jsonl"), recursive=True):
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                header = json.loads(fh.readline())
        except Exception:
            continue
        sid = (header or {}).get("id")
        if not sid:
            continue
        if str(sid).lower() == low:
            return [sid]
        if len(str(target)) >= MIN_PREFIX and str(sid).lower().startswith(low):
            out.append(sid)
    return out


# ------------------------------------------------------------------ PI 桌面版

def discover_pi():
    """pi-desktop/pi.sqlite::sessions LEFT JOIN projects + 最新 turns.status。"""
    db = os.path.join(PI_HOME, "pi.sqlite")
    projects = {}
    for row in _sqlite_rows(db, "projects", ("id", "cwd", "name")):
        projects[row.get("id")] = row
    latest_turn = {}
    for row in _sqlite_rows(db, "turns",
                             ("session_id", "status", "started_at", "ended_at"),
                             order=(["started_at DESC"],), limit=500):
        sid = row.get("session_id")
        if sid and sid not in latest_turn:
            latest_turn[sid] = row
    out = []
    seen = set()
    for row in _sqlite_rows(db, "sessions",
                             ("id", "title", "project_id", "mode",
                              "permission_mode", "source", "deleted_at",
                              "created_at", "updated_at", "last_seq"),
                             filters=[("deleted_at", "deleted_at IS NULL")],
                             order=(["updated_at DESC"],), limit=200):
        sid = row.get("id")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        project = projects.get(row.get("project_id")) or {}
        turn = latest_turn.get(sid) or {}
        out.append(_record(
            "pi", sid,
            title=row.get("title"),
            cwd=project.get("cwd"),
            status=turn.get("status"),
            last_activity=_epoch_ms(row.get("updated_at")
                                    or row.get("created_at")),
            source="sqlite",
            live=False,
            extra={"mode": row.get("mode"),
                   "permissionMode": row.get("permission_mode"),
                   "projectName": project.get("name")}))
    return out


def match_pi(target):
    """PI-Desktop 会话 id（uuid）匹配。"""
    return _sqlite_match(os.path.join(PI_HOME, "pi.sqlite"), "sessions",
                          "id", target,
                          filters=[("deleted_at", "deleted_at IS NULL")])


# ------------------------------------------------------------------ 1-to-1 投递

# 每个平台的投递通道名（出现在 verdict["channel"] 与 hcb 输出的 channel 字段）
_CHANNEL = {
    "workbuddy": "workbuddy-resume",
    "dsh": "dsh-headless",
    "zcode": "zcode-resume",
    "opencode": "opencode-run",
    "stepcode": "stepcode-http",
    "pi": "pi-pull",
    "minimax": "minimax-pull",
}


def _verdict(status, channel, **detail):
    """四值裁决：sent / queued / failed / unknown。"""
    return {"status": status, "channel": channel, "detail": detail}


def _excerpt(data, limit=400):
    if not data:
        return None
    if isinstance(data, bytes):
        text = data.decode("utf-8", errors="replace")
    else:
        text = str(data)
    text = text.strip()
    return text[:limit] or None


def _needs_resume(platform, sid):
    """普通 send 不擅自拉起冷进程：诚实告知 --resume 才是合法路径。"""
    return _verdict("failed", _CHANNEL.get(platform, "harness"),
                    reason="%s_requires_resume" % platform,
                    target=sid,
                    hint="hcb send %s \"...\" --resume" % sid)


# ------------------------------------------------------------------ 安装目录发现

# Windows 卸载注册表：安装事实的权威来源（DisplayName -> InstallLocation）
_UNINSTALL_ROOTS = (
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "HKCU"),
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "HKLM"),
    (r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
     "HKLM"),
)


def _winreg_value(winreg, key, name):
    try:
        value, _kind = winreg.QueryValueEx(key, name)
    except OSError:
        return None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _dir_from_executable(value):
    """从可执行文件路径推出安装目录。

    DisplayIcon 形如 `C:\\...\\WorkBuddy-app.exe,0`；UninstallString 形如
    `"C:\\...\\unins000.exe"` 或带 `--uninstall` 参数。
    """
    text = (value or "").strip()
    if not text:
        return None
    if "," in text:
        text = text.split(",", 1)[0].strip()
    text = text.strip('"')
    if " --" in text:
        text = text.split(" --", 1)[0].strip().strip('"')
    if not text:
        return None
    return ntpath.dirname(text)


def _uninstall_entries():
    """卸载注册表里的 (DisplayName, 安装目录) 列表。

    安装目录优先取 InstallLocation；为空时从 DisplayIcon / UninstallString
    的可执行文件路径反推。只读；非 Windows、没有 winreg 或读取失败时返回
    空列表（优雅降级）。
    """
    try:
        import winreg
    except ImportError:
        return []
    hives = {"HKCU": winreg.HKEY_CURRENT_USER,
             "HKLM": winreg.HKEY_LOCAL_MACHINE}
    entries = []
    for root, hive_name in _UNINSTALL_ROOTS:
        try:
            base = winreg.OpenKey(hives[hive_name], root)
        except OSError:
            continue
        with base:
            try:
                count = winreg.QueryInfoKey(base)[0]
            except OSError:
                continue
            for index in range(count):
                try:
                    name = winreg.EnumKey(base, index)
                    with winreg.OpenKey(base, name) as sub:
                        display = _winreg_value(winreg, sub, "DisplayName")
                        location = _winreg_value(winreg, sub, "InstallLocation")
                        icon = _winreg_value(winreg, sub, "DisplayIcon")
                        uninstall = _winreg_value(winreg, sub,
                                                  "UninstallString")
                except OSError:
                    continue
                if not display:
                    continue
                if not location:
                    location = _dir_from_executable(icon) or \
                        _dir_from_executable(uninstall)
                if location:
                    entries.append((display, location))
    return entries


def _install_dirs(display_names, fallbacks=()):
    """匹配 DisplayName 前缀的安装目录（注册表优先，其次已知回退目录）。"""
    wanted = [name.lower() for name in display_names or ()]
    dirs = []
    if wanted:
        for display, location in _uninstall_entries():
            low = display.lower()
            if any(low.startswith(name) for name in wanted):
                if location not in dirs:
                    dirs.append(location)
    for path in fallbacks or ():
        if path and path not in dirs:
            dirs.append(path)
    return [path for path in dirs if os.path.isdir(path)]


def _node_exe():
    """Node 可执行文件：卸载注册表的安装目录 -> %ProgramFiles%\\nodejs。

    不用 shutil.which 猜：注册表是安装事实的权威来源。
    """
    for base in _install_dirs(("Node.js",)):
        path = os.path.join(base, "node.exe")
        if os.path.isfile(path):
            return path
    program_files = os.environ.get("ProgramFiles") or r"C:\Program Files"
    fallback = os.path.join(program_files, "nodejs", "node.exe")
    return fallback if os.path.isfile(fallback) else None


def _global_codebuddy_runner():
    """全局 npm codebuddy 包内的 lite-wb runner（不扫描全盘）。"""
    candidates = []
    for env_key in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(env_key)
        if base:
            candidates.append(os.path.join(
                base, "npm", "node_modules", "@tencent-ai",
                "codebuddy-code", "dist", "codebuddy-lite-wb.mjs"))
    exe = shutil.which("codebuddy")
    if exe:
        try:
            exe = os.path.realpath(exe)
        except Exception:
            pass
        d = os.path.dirname(exe)
        candidates.extend([
            os.path.join(d, "node_modules", "@tencent-ai", "codebuddy-code",
                         "dist", "codebuddy-lite-wb.mjs"),
            os.path.join(d, "..", "lib", "node_modules", "@tencent-ai",
                         "codebuddy-code", "dist", "codebuddy-lite-wb.mjs"),
            os.path.join(d, "..", "node_modules", "@tencent-ai",
                         "codebuddy-code", "dist", "codebuddy-lite-wb.mjs"),
            os.path.join(d, "..", "dist", "codebuddy-lite-wb.mjs"),
            os.path.join(d, "..", "..", "dist", "codebuddy-lite-wb.mjs"),
        ])
    seen = set()
    for cand in candidates:
        path = os.path.normpath(cand)
        if path in seen:
            continue
        seen.add(path)
        if os.path.isfile(path):
            return path
    return None


def _runner_product_auth_id(script):
    """从 runner 包根的 product.json 读取产品鉴权 ID（非凭据配置）。"""
    if not script:
        return ""
    try:
        cur = os.path.dirname(os.path.abspath(script))
    except Exception:
        return ""
    allowed = ("abcdefghijklmnopqrstuvwxyz"
               "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")
    for _ in range(6):
        product = os.path.join(cur, "product.json")
        if os.path.isfile(product):
            data = _read_json(product)
            auth = data.get("authentication") if isinstance(data, dict) else None
            pid = auth.get("id") if isinstance(auth, dict) else None
            if (isinstance(pid, str) and pid not in ("", ".", "..")
                    and all(ch in allowed for ch in pid)):
                return pid
            return ""
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return ""


def _runner_auth_status(script):
    """只 stat 产品对应的 auth/<product>.info；绝不打开或读取内容。"""
    pid = _runner_product_auth_id(script)
    info = {"product": pid, "authFile": "", "authMtime": 0.0,
            "authenticated": False}
    if not pid or not CODEBUDDY_AUTH_DIR:
        return info
    path = os.path.join(CODEBUDDY_AUTH_DIR, "%s.info" % pid)
    info["authFile"] = path
    try:
        st = os.stat(path)
    except OSError:
        return info
    info["authMtime"] = st.st_mtime
    info["authenticated"] = st.st_size > 0
    return info


def _workbuddy_runner_candidates():
    """注册表安装目录下的全部 WorkBuddy/WorkBuddyAI runner。"""
    rel = ("resources", "app.asar.unpacked", "cli", "dist",
           "codebuddy-lite-wb.mjs")
    candidates = []
    for base in _install_dirs(("WorkBuddy", "WorkBuddy AI")):
        candidates.append(os.path.join(base, *rel))
        versions = os.path.join(base, "versions")
        if os.path.isdir(versions):
            try:
                names = sorted(os.listdir(versions), reverse=True)
            except OSError:
                names = []
            for name in names:
                candidates.append(os.path.join(versions, name, *rel))
    out = []
    for path in candidates:
        if path not in out and os.path.isfile(path):
            out.append(path)
    return out


def _find_workbuddy_runner():
    """按产品鉴权文件的新鲜度选 runner；无匹配登录态时保留首个。

    鉴权文件位于 CODEBUDDY_AUTH_DIR/<product>.info（与 CODEBUDDY_CONFIG_DIR
    无关）：WorkBuddy 桌面端、WorkBuddyAI 与全局 codebuddy 各用不同 product id。
    这里只比较 mtime/大小，不读取凭据内容。
    """
    candidates = _workbuddy_runner_candidates()
    try:
        global_runner = _global_codebuddy_runner()
    except Exception:
        global_runner = None
    if global_runner and global_runner not in candidates:
        candidates.append(global_runner)
    if not candidates:
        return None
    best = None
    best_mtime = -1.0
    for path in candidates:
        status = _runner_auth_status(path)
        if not status.get("authenticated"):
            continue
        mtime = status.get("authMtime") or 0.0
        if best is None or mtime > best_mtime:
            best = path
            best_mtime = mtime
    return best or candidates[0]


def _find_dsh_launcher():
    """DSH 启动器：<安装目录>/resources/runtime/cli/bin/dsh.cmd。"""
    for base in _install_dirs(("DeepSeek Harness",)):
        path = os.path.join(base, "resources", "runtime", "cli", "bin",
                            "dsh.cmd")
        if os.path.isfile(path):
            return path
    return None


def _find_zcode_cli():
    """ZCode CLI：<安装目录>/resources/glm/zcode.cjs。"""
    for base in _install_dirs(("ZCode",)):
        path = os.path.join(base, "resources", "glm", "zcode.cjs")
        if os.path.isfile(path):
            return path
    return None


def find_session(platform, sid):
    """-> 平台内会话记录（精确 id 优先，其次唯一前缀）；不确定返回 None。"""
    if not platform or not sid:
        return None
    try:
        rows = _DISCOVERERS.get(platform, lambda: [])() or []
    except Exception:
        return None
    exact = [r for r in rows if str(r.get("id")) == str(sid)]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None
    if len(str(sid)) >= MIN_PREFIX:
        low = str(sid).lower()
        pref = [r for r in rows
                if str(r.get("id") or "").lower().startswith(low)]
        if len(pref) == 1:
            return pref[0]
    return None


def _batch_command(script, args):
    """.cmd / .bat 启动器必须经 cmd.exe 执行（Windows 不能直接运行批处理）。

    实测可用形态：`cmd.exe /c "<脚本路径>" <参数...>`（路径含空格时由
    Python 的参数引号规则处理，cmd 只解析 /c 之后的整条命令行）。
    """
    if os.name == "nt" and script.lower().endswith((".cmd", ".bat")):
        comspec = os.environ.get("COMSPEC") or "cmd.exe"
        return [comspec, "/c", script] + list(args)
    return [script] + list(args)


# 冷唤醒 CLI 把消息写入本地会话存储（SQLite / JSONL）后进程即退出，已打开
# 的桌面端窗口不会自动热刷新。成功回执必须如实标注，提示用户重新点开会话。
_COLD_RESUME_CHANNELS = {
    channel: platform for platform, channel in _CHANNEL.items()
    if platform not in ("stepcode", "pi", "minimax")}
_COLD_RESUME_VISIBILITY_NOTE = (
    "该会话经后台冷唤醒写入，桌面端不会自动热刷新，请重新点开该会话查看")


def _run_cli(cmd, body, timeout, channel, env=None, cwd=None, auth_hint=None):
    """跑一次冷唤醒 CLI：退出码 0 且 stderr 无报错才算 sent。

    body 为 None 时表示正文已放进 argv（如 ZCode 的 --prompt），不再写 stdin。
    env 与 os.environ 合并后传给子进程；cwd 为空时沿用当前目录。
    """
    reason = channel.replace("-", "_")
    kwargs = {"capture_output": True, "timeout": timeout,
              "creationflags": CREATE_NO_WINDOW}
    if body is None:
        kwargs["stdin"] = subprocess.DEVNULL
    else:
        kwargs["input"] = (body or "").encode("utf-8")
    kwargs["env"] = child_env(env)
    if cwd:
        kwargs["cwd"] = cwd
    try:
        proc = subprocess.run(cmd, **kwargs)
    except subprocess.TimeoutExpired:
        return _verdict("unknown", channel,
                        reason="%s_timeout" % reason,
                        note="cold wake timed out; delivery state unknown")
    except OSError as exc:
        return _verdict("failed", channel,
                        reason="%s_spawn_failed" % reason,
                        error=str(exc))
    stderr = _excerpt(proc.stderr)
    stdout = _excerpt(proc.stdout)
    auth_failed = bool(stderr) and "authentication required" in stderr.lower()
    default_auth_hint = ("the CLI has no signed-in credentials; "
                         "sign in (e.g. /login) and retry")
    if proc.returncode == 0:
        # 实测：WorkBuddy 找不到会话/未登录时仍以 0 退出，只在 stderr 报错
        if stderr:
            detail = {"exitCode": 0, "stderr": stderr, "stdout": stdout}
            if auth_failed:
                detail["hint"] = auth_hint or default_auth_hint
            return _verdict("failed", channel,
                            reason="%s_cli_reported_error" % reason,
                            **detail)
        verdict = _verdict("sent", channel, delivery="cli-resume",
                           exitCode=0, evidence=stdout)
        platform = _COLD_RESUME_CHANNELS.get(channel)
        if platform:
            verdict["detail"].update({
                "visibleInDesktop": False,
                "reason": "%s_cold_resume_reopen_to_view" % platform,
                "note": _COLD_RESUME_VISIBILITY_NOTE})
        return verdict
    detail = {"exitCode": proc.returncode, "stderr": stderr, "stdout": stdout}
    if auth_failed:
        detail["hint"] = auth_hint or default_auth_hint
    return _verdict("failed", channel,
                    reason="%s_cli_failed" % reason,
                    **detail)


def _workbuddy_auth_hint(script, node, config_dir, auth):
    """中文鉴权修复提示：精确到 node/runner、product 与鉴权/配置目录。"""
    product = auth.get("product") or "未知"
    auth_file = auth.get("authFile") or ""
    auth_dir = os.path.dirname(auth_file) if auth_file else CODEBUDDY_AUTH_DIR
    state = ("已存在但可能已过期或与当前账号不匹配"
             if auth.get("authenticated") else "不存在或为空")
    exe = "\"%s\" \"%s\"" % (node or "node", script or "")
    auth_desc = ("\"" + auth_file + "\""
                 if auth_file else "目录 \"" + (auth_dir or "未知") + "\"")
    config_desc = "\"" + config_dir + "\"" if config_dir else "未设置"
    login = "在终端运行全局 codebuddy 并完成登录"
    try:
        global_runner = _global_codebuddy_runner() or ""
    except Exception:
        global_runner = ""
    if global_runner:
        login += "（可执行文件：\"" + global_runner + "\"）"
    else:
        login += "（npm install -g @tencent-ai/codebuddy-code）"
    if config_dir:
        login += "，建议先设置环境变量 CODEBUDDY_CONFIG_DIR=\"" + config_dir + "\""
    return ("WorkBuddy/CodeBuddy 冷唤醒鉴权失败：准备执行 %s（产品 %s），"
            "但所需的登录凭据 %s 当前%s（鉴权目录：%s；配置目录：%s）。"
            "修复：%s，或打开并登录匹配的 WorkBuddy 桌面端后重试。"
            % (exe, product, auth_desc, state, auth_dir or "未知",
               config_desc, login))


def _workbuddy_config_dir(sid):
    """含 projects/**/<sid>.jsonl 的 WorkBuddy/CodeBuddy 数据根目录。

    优先选择会话文件最新（mtime 最大）的根目录；候选包含 WORKBUDDY_DIRS
    与全局 codebuddy 默认的 ~/.codebuddy。
    """
    bases = []
    for base in tuple(WORKBUDDY_DIRS) + (CODEBUDDY_HOME_DIR,):
        if base and base not in bases:
            bases.append(base)
    matches = []
    for base in bases:
        projects = os.path.join(base, "projects")
        if not os.path.isdir(projects):
            continue
        for root, _dirs, files in os.walk(projects):
            name = "%s.jsonl" % sid
            if name in files:
                path = os.path.join(root, name)
                try:
                    matches.append((os.path.getmtime(path), base))
                except OSError:
                    matches.append((0.0, base))
    if matches:
        matches.sort(key=lambda item: item[0], reverse=True)
        return matches[0][1]
    for base in bases:
        if os.path.isdir(base):
            return base
    return None


def _zcode_provider_env():
    """ZCode 内置/个人 provider 配置的环境变量（脱离安装布局启动时必需）。"""
    env = {}
    personal = os.path.join(ZCODE_HOME, "v2", "provider_config.json")
    if os.path.isfile(personal):
        env["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"] = personal
    runtime = os.path.join(ZCODE_HOME, "v2", "runtime", "provider")
    found = []
    if os.path.isdir(runtime):
        pattern = os.path.join(runtime, "*", "*", "endpoint-*",
                               "zcode-builtin.json")
        for path in glob.glob(pattern):
            try:
                found.append((os.path.getmtime(path), path))
            except OSError:
                continue
    if found:
        found.sort()
        env["ZCODE_BUILTIN_PROVIDER_CONFIG_FILE"] = found[-1][1]
    return env


def _workbuddy_session_files(sid):
    """WORKBUDDY_DIRS/projects/**/<sid>.jsonl 的全部现存路径。"""
    paths = []
    for base in WORKBUDDY_DIRS:
        projects = os.path.join(base, "projects")
        if not os.path.isdir(projects):
            continue
        for root, _dirs, files in os.walk(projects):
            if "%s.jsonl" % sid in files:
                paths.append(os.path.join(root, "%s.jsonl" % sid))
    return paths


def _workbuddy_session_snapshot(sid):
    """{path: (mtime_ns, size)}：判定冷唤醒是否真的写入了会话。

    对照 Codex rollout 增长检测（native-send.py::_rollout_snapshot）。
    """
    snap = {}
    for path in _workbuddy_session_files(sid):
        try:
            st = os.stat(path)
        except OSError:
            continue
        snap[path] = (st.st_mtime_ns, st.st_size)
    return snap


def _workbuddy_session_grew(before, after):
    """出现新的会话文件，或任一文件 mtime/size 增长 -> 会话被写入。"""
    for path, sig in after.items():
        old = before.get(path)
        if old is None:
            return True
        if sig[0] > old[0] or sig[1] > old[1]:
            return True
    return False


def send_workbuddy(sid, body, resume=False, bypass_sandbox=False,
                   timeout=SEND_TIMEOUT, cwd=None):
    """WorkBuddy：只有冷唤醒（--resume）通道，无鉴权时绝不直投。

    正文走 `--` 之后的位置参数：lite CLI 读 stdin 首字节只有 500ms 超时，
    冷启动稍慢就读不到（hasPrompt=false），CLI 只回放旧历史并 exit 0
    （2026-12-31 实测）。调用前后对会话 .jsonl 做大小/mtime 快照：退出码 0
    但会话完全没有增长时绝不报 sent，按 failed 处理。
    """
    channel = _CHANNEL["workbuddy"]
    if not resume:
        return _needs_resume("workbuddy", sid)
    script = _find_workbuddy_runner()
    node = _node_exe()
    if not script or not node:
        return _verdict("failed", channel,
                        reason="workbuddy_cli_unavailable",
                        runner=script, node=node,
                        hint="未找到可用的 WorkBuddy/CodeBuddy 冷唤醒 runner 或 Node.js："
                             " runner=" + str(script or "未找到") +
                             "；node=" + str(node or "未找到") +
                             "。请确认已安装 WorkBuddy 桌面端或全局 codebuddy CLI"
                             "（npm install -g @tencent-ai/codebuddy-code），"
                             "并确保 Node.js 位于 PATH 或 %ProgramFiles%\\nodejs\\node.exe。")
    resolved = canonical_id("workbuddy", sid)
    sid = resolved or sid
    cmd = [node, script, "-p", "--resume", sid, "--output-format", "json",
           "--", body or ""]
    workdir = cwd or (find_session("workbuddy", sid) or {}).get("cwd")
    config_dir = _workbuddy_config_dir(sid)
    env = {"CODEBUDDY_SESSION_ID": sid} if resolved else {}
    if config_dir:
        env["CODEBUDDY_CONFIG_DIR"] = config_dir
        env["WORKBUDDY_CONFIG_DIR"] = config_dir
    auth = _runner_auth_status(script)
    if auth.get("product") and not auth.get("authenticated"):
        return _verdict("failed", channel,
                        reason="workbuddy_cli_unauthenticated",
                        runner=script, node=node, configDir=config_dir,
                        authFile=auth.get("authFile"),
                        product=auth.get("product"),
                        hint=_workbuddy_auth_hint(
                            script, node, config_dir, auth))
    auth_hint = (_workbuddy_auth_hint(script, node, config_dir, auth)
                 if auth.get("product") else None)
    before = _workbuddy_session_snapshot(sid)
    verdict = _run_cli(cmd, None, timeout, channel, env=env, cwd=workdir,
                       auth_hint=auth_hint)
    if verdict.get("status") != "sent":
        detail = verdict.get("detail")
        if (isinstance(detail, dict) and auth_hint
                and detail.get("hint") == auth_hint):
            detail.setdefault("runner", script)
            detail.setdefault("node", node)
            detail.setdefault("configDir", config_dir)
            detail.setdefault("authFile", auth.get("authFile"))
            detail.setdefault("product", auth.get("product"))
        return verdict
    after = _workbuddy_session_snapshot(sid)
    if _workbuddy_session_grew(before, after):
        return verdict
    detail = dict(verdict.get("detail") or {})
    detail.pop("visibleInDesktop", None)
    detail["reason"] = "workbuddy_resume_no_session_growth"
    detail["note"] = ("CLI 退出码为 0，但目标会话的 .jsonl 没有任何增长——"
                      "本次冷唤醒没有写入新回合（CLI 可能只回放了旧历史），"
                      "按未投递处理")
    return _verdict("failed", channel, **detail)


def send_dsh(sid, body, resume=False, bypass_sandbox=False,
             timeout=SEND_TIMEOUT, cwd=None):
    """DSH：headless profile 冷唤醒，正文走 stdin，不默认绕过审批。"""
    channel = _CHANNEL["dsh"]
    if not resume:
        return _needs_resume("dsh", sid)
    launcher = _find_dsh_launcher()
    if not launcher:
        return _verdict("failed", channel, reason="dsh_cli_unavailable",
                        hint="install the dsh CLI to cold wake a session")
    resolved = canonical_id("dsh", sid)
    sid = resolved or sid
    session_id = str(sid)
    if not session_id.startswith("session-"):
        session_id = "session-%s" % session_id
    args = ["--profile", "headless", "--session-id", session_id, "--json", "-"]
    cmd = _batch_command(launcher, args)
    verdict = _run_cli(cmd, body, timeout, channel,
                    env={"DSH_SESSION_ID": session_id} if resolved else None)
    detail = verdict.get("detail") or {}
    if verdict.get("status") == "failed" and \
            "agent preset" in (detail.get("stderr") or "").lower():
        detail["hint"] = ("desktop sessions run under an agent preset the "
                          "one-shot headless runner cannot compose; use "
                          "hcb room send to reach this session")
    return verdict


def send_zcode(sid, body, resume=False, bypass_sandbox=False,
               timeout=SEND_TIMEOUT, cwd=None):
    """ZCode：显式 --mode guarded；只有 --bypass-sandbox 才允许 yolo。"""
    channel = _CHANNEL["zcode"]
    if not resume:
        return _needs_resume("zcode", sid)
    script = _find_zcode_cli()
    node = _node_exe()
    if not script or not node:
        return _verdict("failed", channel, reason="zcode_cli_unavailable",
                        runner=script, node=node,
                        hint="zcode cold wake needs node and zcode.cjs")
    resolved = canonical_id("zcode", sid)
    sid = resolved or sid
    mode = "yolo" if bypass_sandbox else "guarded"
    # 实测：-p 在 zcode.cjs 里是 --prompt 的歧义缩写，必须用 --prompt <正文>
    cmd = [node, script, "--prompt", body or "", "--resume", sid,
           "--mode", mode, "--json"]
    workdir = cwd or (find_session("zcode", sid) or {}).get("cwd")
    if workdir:
        cmd += ["--cwd", workdir]
    env = _zcode_provider_env()
    if resolved:
        env["ZCODE_SESSION_ID"] = sid
    return _run_cli(cmd, None, timeout, channel, env=env, cwd=workdir)


def send_opencode(sid, body, resume=False, bypass_sandbox=False,
                  timeout=SEND_TIMEOUT, cwd=None):
    """OpenCode：`run` 会触发一轮模型执行，故普通 send 必须显式 --resume。"""
    channel = _CHANNEL["opencode"]
    if not resume:
        return _needs_resume("opencode", sid)
    exe = _opencode_cli()
    if not exe:
        return _verdict("failed", channel, reason="opencode_cli_unavailable",
                        hint="opencode-cli is not on PATH")
    resolved = canonical_id("opencode", sid)
    sid = resolved or sid
    cmd = [exe, "run", "--session", sid, "--format", "json"]
    return _run_cli(cmd, body, timeout, channel,
                    env={"OPENCODE_SESSION_ID": sid} if resolved else None)


def _stepcode_cookie():
    """只认显式注入的 Cookie；绝不读取任何授权文件。"""
    cookie = (os.environ.get("HCB_STEPCODE_COOKIE") or "").strip()
    return cookie or None


def _stepcode_pids():
    """运行中的 StepCode.exe 进程 PID（tasklist 按映像名过滤）。"""
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq StepCode.exe", "/NH", "/FO", "CSV"],
            capture_output=True, timeout=15, creationflags=CREATE_NO_WINDOW)
    except Exception:
        return []
    pids = []
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        parts = [part.strip('"') for part in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == "stepcode.exe":
            try:
                pids.append(int(parts[1]))
            except ValueError:
                continue
    return pids


def _listening_ports(pids):
    """这些 PID 正在监听的本机 TCP 端口（netstat -ano）。"""
    wanted = {str(pid) for pid in pids or ()}
    if not wanted:
        return []
    try:
        proc = subprocess.run(["netstat", "-ano", "-p", "TCP"],
                              capture_output=True, timeout=20,
                              creationflags=CREATE_NO_WINDOW)
    except Exception:
        return []
    ports = []
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP":
            continue
        local, state, pid = parts[1], parts[3], parts[4]
        if state.upper() != "LISTENING" or pid not in wanted:
            continue
        host, _, port = local.rpartition(":")
        if host not in ("127.0.0.1", "0.0.0.0", "::1", "[::1]"):
            continue
        try:
            ports.append(int(port))
        except ValueError:
            continue
    return sorted(set(ports))


def _stepcode_healthy(base, timeout=2):
    """GET <base>/healthz -> 200（StepCode 的公开健康检查）。"""
    try:
        req = urllib.request.Request(base + "/healthz")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _stepcode_base_url():
    """StepCode 服务地址。

    端口是动态的（STEPCODE_WEB_PORT，默认 3077，实测实例可能是 2592）：
    显式 HCB_STEPCODE_URL > STEPCODE_WEB_PORT > 运行中进程的监听端口 >
    默认端口 —— 每个候选都要通过 /healthz 探活才算数。
    """
    url = (os.environ.get("HCB_STEPCODE_URL") or "").strip()
    if url:
        return url.rstrip("/")
    candidates = []
    env_port = (os.environ.get("STEPCODE_WEB_PORT") or "").strip()
    if env_port.isdigit():
        candidates.append(int(env_port))
    candidates.append(STEPCODE_DEFAULT_PORT)
    candidates.extend(_listening_ports(_stepcode_pids()))
    for port in candidates:
        base = "http://127.0.0.1:%d" % port
        if _stepcode_healthy(base):
            return base
    return None


def send_stepcode(sid, body, resume=False, bypass_sandbox=False,
                  timeout=STEPCODE_TIMEOUT, cwd=None):
    """StepCode：仅 Live HTTP 通道，凭据必须由调用环境显式提供。"""
    channel = _CHANNEL["stepcode"]
    cookie = _stepcode_cookie()
    if not cookie:
        return _verdict("failed", channel, reason="stepcode_auth_required",
                        target=sid,
                        hint="StepCode needs an explicit cookie; export "
                             "HCB_STEPCODE_COOKIE=<cookie> or collaborate "
                             "through the room bus: hcb room send <room> "
                             "\"...\"")
    base = _stepcode_base_url()
    if not base:
        return _verdict("failed", channel,
                        reason="stepcode_endpoint_unavailable",
                        hint="set HCB_STEPCODE_URL or start StepCode locally")
    url = base + "/api/v1/sessions/%s/messages" % urllib.parse.quote(
        str(sid))
    # StepCode 的消息体字段是 `text`（另可选 files / entryId），不是 `message`
    data = json.dumps({"text": body or ""}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json",
        "Cookie": cookie})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = b""
    except Exception as exc:
        return _verdict("failed", channel, reason="stepcode_unreachable",
                        error=str(exc))
    if status == 202:
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            payload = {}
        if isinstance(payload, dict) and payload.get("ok") is True:
            return _verdict("sent", channel, delivery="http-202",
                            httpStatus=202)
        return _verdict("failed", channel, reason="stepcode_not_accepted",
                        httpStatus=202)
    if status in (401, 403):
        return _verdict("failed", channel, reason="stepcode_auth_rejected",
                        httpStatus=status)
    return _verdict("failed", channel, reason="stepcode_http_error",
                    httpStatus=status)


def send_pi(sid, body, resume=False, bypass_sandbox=False,
            timeout=SEND_TIMEOUT, cwd=None):
    """PI-Desktop：无入站门，只能靠房间总线或对方主动拉取。"""
    return _verdict("failed", _CHANNEL["pi"], reason="pi_pull_only",
                    target=sid,
                    hint="PI-Desktop has no inbound door; collaborate via "
                         "the room bus: hcb room send <room> \"...\"")


def send_minimax(sid, body, resume=False, bypass_sandbox=False,
                 timeout=SEND_TIMEOUT, cwd=None):
    """MiniMax：无入站门，只能靠房间总线或对方主动拉取。"""
    return _verdict("failed", _CHANNEL["minimax"],
                    reason="minimax_pull_only", target=sid,
                    hint="MiniMax has no inbound door; collaborate via the "
                         "room bus: hcb room send <room> \"...\"")


_SENDERS = {
    "workbuddy": send_workbuddy,
    "dsh": send_dsh,
    "zcode": send_zcode,
    "opencode": send_opencode,
    "stepcode": send_stepcode,
    "pi": send_pi,
    "minimax": send_minimax,
}


def send_extra_harness(platform, sid, body, resume=False,
                       bypass_sandbox=False, timeout=SEND_TIMEOUT, cwd=None):
    """1-to-1 投递裁决。

    -> {"status": "sent"|"queued"|"failed"|"unknown",
        "channel": <通道名>,
        "detail": {...}}
    """
    sender = _SENDERS.get(platform)
    channel = _CHANNEL.get(platform, "harness")
    if sender is None:
        return _verdict("failed", channel, reason="unsupported_platform",
                        platform=platform)
    if not sid:
        return _verdict("failed", channel, reason="missing_target")
    try:
        return sender(sid, body, resume=resume,
                      bypass_sandbox=bypass_sandbox, timeout=timeout,
                      cwd=cwd)
    except Exception as exc:
        return _verdict("failed", channel, reason="harness_send_exception",
                        error=str(exc))


# ------------------------------------------------------------------ 汇总入口

_DISCOVERERS = {
    "workbuddy": discover_workbuddy,
    "dsh": discover_dsh,
    "zcode": discover_zcode,
    "minimax": discover_minimax,
    "opencode": discover_opencode,
    "stepcode": discover_stepcode,
    "pi": discover_pi,
}

_MATCHERS = {
    "workbuddy": match_workbuddy,
    "dsh": match_dsh,
    "zcode": match_zcode,
    "minimax": match_minimax,
    "opencode": match_opencode,
    "stepcode": match_stepcode,
    "pi": match_pi,
}


def discover_all():
    """-> {platform: [session records]}；单工具失败降级为空列表。"""
    result = {}
    for platform in PLATFORMS:
        try:
            rows = _DISCOVERERS[platform]()
        except Exception:
            rows = []
        result[platform] = [r for r in rows if isinstance(r, dict)
                            and r.get("id")]
    return result


def match_extra_target(target):
    """跨 7 款新工具匹配目标 -> [{platform, id}]。

    精确命中优先，其次 >= 6 位前缀；跨工具同时命中时全部返回，
    由调用方按「歧义即拒绝」处理，绝不代选。
    """
    if not target:
        return []
    low = str(target).lower()
    out = []
    for platform in PLATFORMS:
        # OpenCode 只有 CLI 列表是权威源，且其 id 恒为 ses_ 前缀；
        # 不相关的前缀不触发 CLI 调用（确定性裁剪，不是猜测）。
        if platform == "opencode" and not low.startswith("ses"):
            continue
        try:
            hits = _MATCHERS[platform](target)
        except Exception:
            hits = []
        for sid in hits or []:
            out.append({"platform": platform, "id": sid})
    return out


def canonical_id(platform, sid):
    """平台内唯一命中返回规范 id，否则 None（绝不猜测、不代选）。"""
    if not platform or not sid:
        return None
    try:
        hits = _MATCHERS.get(platform, lambda _t: [])(sid) or []
    except Exception:
        return None
    if len(hits) != 1:
        return None
    return hits[0]


def resolve_self(platform, sid):
    """自身份校验：平台内唯一命中返回规范 id，否则 None（绝不猜测）。"""
    return canonical_id(platform, sid)


def main():
    payload = {"harnesses": discover_all()}
    print(json.dumps(payload, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
