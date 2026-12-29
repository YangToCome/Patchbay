# -*- coding: utf-8 -*-
"""
native-sessions.py -- HCB 原生桌面会话发现
发现当前正在运行的 Harness 桌面窗口及其活动会话，并关联 ACC 身份。

概念区分（输出字段体现）:
- window:      操作系统顶层窗口（可见、有标题）
- conversation: Harness 内部会话（Antigravity conversation / Codex thread）
- active:      该会话当前是否显示在某个桌面窗口标题中（≠历史会话）
- source:      desktop(桌面) / CLI(后台命令行会话)
- acc:         该会话被 ACC hook 注册出的 participant/session（可能为空）

用法: python native-sessions.py [--fast] [--json-out <path>]
  --fast  跳过 agentapi 逐会话可达性探测
"""
import argparse, ctypes, glob, json, os, re, shutil, socket, sqlite3, subprocess, sys
from datetime import datetime, timezone

HOME = os.path.expanduser("~")
AGY_DIR = os.path.join(HOME, ".gemini", "antigravity")
AGY_EXE = shutil.which("agy") or os.path.join(
    HOME, "AppData", "Local", "magpie-agy-cli", "agy.exe")
ACC_DATA = os.path.join(HOME, "AppData", "Local", "acc", "workspaces")
CODEX_SESSIONS = os.path.join(HOME, ".codex", "sessions")
CODEX_LOCKS_DIR = os.path.join(HOME, ".codex", "thread-writer-locks")
CODEX_SEND = shutil.which("codex-sendmessage") or os.path.join(
    HOME, ".local", "bin", "codex-sendmessage.exe")
CODEX_WS_HOST = "127.0.0.1"
CODEX_WS_PORT = 4599
CODEX_WS_URL = "ws://%s:%d" % (CODEX_WS_HOST, CODEX_WS_PORT)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def daemon_reachable(port=CODEX_WS_PORT, timeout=1.0, host=CODEX_WS_HOST):
    """Codex app-server 端口是否可连接（只读探测）。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _pid_alive(pid):
    """Win32 OpenProcess + GetExitCodeProcess 判定 PID 存活（259=STILL_ACTIVE）。"""
    try:
        from ctypes import wintypes
    except ImportError:
        return None
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                     wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE,
                                            ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    try:
        code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259
    finally:
        kernel32.CloseHandle(handle)


def _port_open(port, timeout=0.3, host="127.0.0.1"):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def live_hub():
    """-> (存活 hub 或 None, 僵尸 hub 文件数)。

    遍历全部 hub_*.json（mtime 降序），逐个校验字段齐全、PID 存活、
    端口可连接；返回首个存活 hub，并统计所有非存活文件数量。
    """
    hubs = glob.glob(os.path.join(AGY_DIR, "daemon", "hub_*.json"))
    hubs.sort(key=os.path.getmtime, reverse=True)
    live = None
    stale = 0
    for path in hubs:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            stale += 1
            continue
        ok = (data.get("pid") and data.get("httpPort")
              and data.get("csrfToken")
              and _pid_alive(data.get("pid"))
              and _port_open(data["httpPort"]))
        if not ok:
            stale += 1
            continue
        if live is None:
            data["alive"] = True
            data["_path"] = path
            data["_mtime"] = os.path.getmtime(path)
            live = data
    return live, stale


def newest_hub():
    """兼容包装：首个存活 hub（无存活则为 None）。"""
    hub, _stale = live_hub()
    return hub


def enum_windows():
    """可见顶层窗口 -> [{hwnd, pid, title, w, h, exe, minimized}]。

    Win64 下 HWND/HANDLE 是 64 位值：所有 Win32 入口显式声明 argtypes/restype，
    避免默认 c_int 截断高地址句柄或抛出 OverflowError。"""
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    rows = []

    class RECT(ctypes.Structure):
        _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                    ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                                     wintypes.LPARAM)
    WM_GETTEXTLENGTH = 0x000E
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = wintypes.LPARAM
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR,
                                      ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                     wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    def get_exe(pid):
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,
                                      False, pid)
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = wintypes.DWORD(512)
            if kernel32.QueryFullProcessImageNameW(
                    handle, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value)
        finally:
            kernel32.CloseHandle(handle)
        return None

    def cb(hwnd, _l):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        length = user32.SendMessageW(hwnd, WM_GETTEXTLENGTH, 0, 0)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        r = RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        w, h = r.right - r.left, r.bottom - r.top
        mini = bool(user32.IsIconic(hwnd))
        # 最小化窗口的 rect 缩成小条，不能按尺寸过滤掉
        if (w > 250 and h > 150) or (mini and h > 20):
            rows.append({"hwnd": int(hwnd), "pid": pid.value,
                         "title": buf.value, "w": w, "h": h,
                         "exe": get_exe(pid.value), "minimized": mini})
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return rows


def read_summaries():
    """桌面+CLI 全部 Antigravity 会话概要（含运行状态）。"""
    db = os.path.join(AGY_DIR, "conversation_summaries.db")
    if not os.path.exists(db):
        return []
    out = []
    con = None
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        cols = [r[1] for r in con.execute("PRAGMA table_info(conversation_summaries)")]
        for row in con.execute("SELECT * FROM conversation_summaries"):
            d = dict(zip(cols, row))
            out.append({
                "conversationId": d.get("conversation_id"),
                "title": d.get("title") or (d.get("preview") or "")[:40],
                "preview": (d.get("preview") or "")[:80],
                "status": d.get("status"),
                "stepCount": d.get("step_count"),
                "lastModified": d.get("last_modified_time"),
                "lastUserInput": d.get("last_user_input_time"),
                "workspace": d.get("workspace_uris"),
                "source": d.get("source") or "desktop",
                "parent": d.get("parent_conversation_id") or None,
            })
    except Exception as exc:
        out.append({"_error": f"summaries db: {exc}"})
    finally:
        if con is not None:
            con.close()
    return out


def agentapi_reachable(hub, conv_id, timeout=8):
    if not hub or "_error" in hub:
        return False
    port = hub.get("httpPort")
    token = hub.get("csrfToken")
    if not port or not token:
        return False
    env = dict(os.environ)
    env["ANTIGRAVITY_LS_ADDRESS"] = f"127.0.0.1:{port}"
    env["ANTIGRAVITY_CSRF_TOKEN"] = token
    env["ANTIGRAVITY_CONVERSATION_ID"] = conv_id
    try:
        p = subprocess.run([AGY_EXE, "agentapi", "get-conversation-metadata", conv_id],
                           env=env, capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.returncode == 0 and b"conversationMetadata" in p.stdout
    except Exception:
        return False


def acc_bindings():
    """全部 ACC 绑定: harnessSessionId -> {participant, accSession, workspace}
    participant 只从 session 记录（state/session 与 ephemeral/session）精确解析，
    解析不到就置 null，不做跨 harness 猜测。"""
    result = {}
    if not os.path.isdir(ACC_DATA):
        return result
    for wsdir in glob.glob(os.path.join(ACC_DATA, "workspace_*")):
        wsname = os.path.basename(wsdir)
        sess_part = {}
        for sub in ("state", "ephemeral"):
            for sf in glob.glob(os.path.join(wsdir, sub, "session", "*.json")):
                try:
                    with open(sf, encoding="utf-8") as fh:
                        d = json.load(fh)
                    # state/session 记录外层包 {"record": {...}}，与 hcb.py
                    # scan_acc_sessions() 一致，先解包再取字段。
                    if isinstance(d.get("record"), dict):
                        d = d["record"]
                    if d.get("sessionId"):
                        sess_part[d["sessionId"]] = d.get("participantId")
                except Exception:
                    continue
        bdir = os.path.join(wsdir, "bindings")
        for bf in glob.glob(os.path.join(bdir, "*.json")):
            try:
                with open(bf, encoding="utf-8") as fh:
                    b = json.load(fh)
            except Exception:
                continue
            hs = b.get("harnessSessionId")
            if not hs:
                continue
            acc_sess = b.get("accSessionId")
            result[hs] = {"participant": sess_part.get(acc_sess), "accSession": acc_sess,
                          "generation": b.get("generation"), "workspace": wsname}
    return result


ROLLOUT_RE = re.compile(
    r"^rollout-.+?-([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
    r"(?:_[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})?\.jsonl$")
UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _read_session_meta_id(path):
    """rollout 首行 session_meta.payload.id/session_id 是权威 threadId。"""
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            d = json.loads(fh.readline())
    except Exception:
        return None
    if d.get("type") != "session_meta":
        return None
    payload = d.get("payload") or {}
    for key in ("id", "session_id"):
        val = payload.get(key)
        if isinstance(val, str) and UUID_RE.match(val):
            return val.lower()
    return None


def _rollout_thread_id(path):
    """rollout 文件 -> 权威 threadId 或 None（优先 session_meta，回退首段 UUID）。"""
    m = ROLLOUT_RE.match(os.path.basename(path))
    if not m:
        return None
    return _read_session_meta_id(path) or m.group(1).lower()


def _desktop_thread_locked(tid):
    """该 Codex 线程是否正被桌面进程持有活跃 writer 锁（只读探测）。

    未加锁的残留 ``.lock`` 文件加锁会成功并立即释放 -> False；
    加锁抛 PermissionError/OSError -> 桌面端真实持有 -> True。
    """
    path = os.path.join(CODEX_LOCKS_DIR, "%s.lock" % tid)
    if not os.path.isfile(path):
        return False
    try:
        fh = open(path, "r+b")
    except PermissionError:
        return True
    except OSError:
        return False
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            return False
        import fcntl
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        return False
    finally:
        fh.close()


def codex_threads():
    """Codex 线程清单（与桌面 App 共享 CODEX_HOME）。
    codex-sendmessage sessions 给名称/预览/CWD；rollout 文件给完整 id 与 mtime。"""
    threads = {}
    # 1) codex-sendmessage 表格
    try:
        p = subprocess.run([CODEX_SEND, "--url", CODEX_WS_URL, "sessions"],
                           capture_output=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for line in p.stdout.decode("utf-8", errors="replace").splitlines()[1:]:
            m = re.match(r"^([0-9a-f]{8})\s+(\S+)\s+(.*?)\s{2,}(\S.*)$", line)
            if m:
                threads.setdefault(m.group(1), {}).update(
                    {"status": m.group(2), "title": m.group(3).strip(), "cwd": m.group(4).strip()})
    except Exception:
        pass
    # 2) rollout 文件（权威 threadId + 最近活动时间）
    by_thread = {}
    for root, _dirs, names in os.walk(CODEX_SESSIONS):
        for n in names:
            if not (n.startswith("rollout-") and n.endswith(".jsonl")):
                continue
            path = os.path.join(root, n)
            tid = _rollout_thread_id(path)
            if tid:
                by_thread.setdefault(tid, []).append(path)
    files = sorted((max(paths, key=os.path.getmtime), tid)
                   for tid, paths in by_thread.items())
    files.sort(key=lambda pair: os.path.getmtime(pair[0]), reverse=True)
    out = []
    for f, tid in files[:25]:
        info = threads.get(tid[:8], {})
        meta = {}
        first_user = ""
        try:
            with open(f, encoding="utf-8", errors="ignore") as fh:
                first = fh.readline()
                d = json.loads(first)
                meta = d.get("payload", {}) if d.get("type") == "session_meta" else {}
                for line in fh:
                    if '"role":"user"' not in line and '"role": "user"' not in line:
                        continue
                    try:
                        ld = json.loads(line)
                        for c in (ld.get("payload", {}).get("content") or []):
                            t = (c.get("text") or "").strip()
                            if t and not t.startswith("<") and not t.startswith("#"):
                                first_user = t
                                break
                        if first_user:
                            break
                    except Exception:
                        continue
        except Exception:
            pass
        out.append({
            "threadId": tid,
            "title": info.get("title") or first_user[:40],
            "cwd": meta.get("cwd") or info.get("cwd") or "",
            "status": ("openInDesktop" if _desktop_thread_locked(tid)
                       else info.get("status", "notLoaded")),
            "lastActivity": datetime.fromtimestamp(os.path.getmtime(f), timezone.utc).isoformat(),
            "rollout": f,
            "rollouts": sorted(by_thread[tid],
                               key=os.path.getmtime, reverse=True),
            "originator": meta.get("originator"),
        })
    return out


def _load_claude_sessions():
    """调用 native-claude.py 的 find_sessions()，让 list --json 与文本摘要
    共用同一份 Claude 会话数据源。"""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "native-claude.py")
    spec = importlib.util.spec_from_file_location("native_claude_sessions",
                                                  path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.find_sessions()


def _load_harnesses():
    """加载 native-harnesses.py（新增 7 款工具的只读发现层）。"""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "native-harnesses.py")
    spec = importlib.util.spec_from_file_location("native_harnesses_sessions",
                                                  path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def harness_sessions():
    """新增 7 款工具的会话记录 -> {platform: [record]}；失败降级为空字典。"""
    try:
        return _load_harnesses().discover_all()
    except Exception:
        return {}


def codex_installed(codex_windows=None):
    """桌面 App 是否可用的确定性判定，不再硬编码 True。"""
    return bool(codex_windows or os.path.isdir(CODEX_SESSIONS)
                or shutil.which("codex"))


def build_result(fast=False):
    hub, stale_hubs = live_hub()
    wins = enum_windows()
    bindings = acc_bindings()

    agy_windows = [w for w in wins
                   if (w.get("exe") or "").lower().startswith("antigravity")]
    codex_windows = [w for w in wins
                     if (w.get("exe") or "").lower() == "codex.exe"]

    agy_sessions = []
    for s in read_summaries():
        if s.get("_error") or not s.get("conversationId"):
            if s.get("_error"):
                agy_sessions.append(s)
            continue
        cid = s["conversationId"]
        # 窗口标题匹配 = 当前活动会话（活动会话的标题会出现在窗口标题最前）
        active_in = None
        for w in agy_windows:
            t = s.get("title") or ""
            if t and t in w["title"]:
                active_in = w["title"]
                break
        bind = bindings.get(cid) or bindings.get(cid.upper())
        agy_sessions.append({**s,
            "activeInWindow": active_in,
            "agentapi": None if fast else
                {"httpPort": hub.get("httpPort") if hub else None,
                 "reachable": agentapi_reachable(hub, cid)},
            "acc": bind})
    # 只保留非空骨架会话（0 步、无标题的 CLI 空壳）
    agy_sessions = [s for s in agy_sessions
                    if s.get("_error") or s.get("stepCount") not in ("0", 0, None)]

    codex_sessions = codex_threads()
    for t in codex_sessions:
        bind = bindings.get(t["threadId"])
        t["acc"] = bind
        t["activeInWindow"] = None  # Codex 桌面窗口标题不含会话名（目前无法静态映射）

    try:
        claude_block = {"sessions": _load_claude_sessions()}
    except Exception as exc:
        claude_block = {"sessions": [], "_error": str(exc)}

    if hub and "_error" not in hub:
        endpoint = {k: hub.get(k) for k in
                    ("pid", "httpsPort", "httpPort", "lsVersion")}
        endpoint["alive"] = True
        endpoint["staleHubCount"] = stale_hubs
    else:
        endpoint = {"alive": False, "staleHubCount": stale_hubs}

    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "antigravity": {
            "desktopEndpoint": endpoint,
            "windows": [{k: w[k] for k in ("pid", "title", "w", "h", "minimized")}
                        for w in agy_windows],
            "sessions": agy_sessions,
        },
        "codex": {
            "desktopApp": {"installed": codex_installed(codex_windows),
                           "windows": [{k: w[k] for k in
                                        ("pid", "title", "w", "h", "minimized")}
                                       for w in codex_windows]},
            "daemonReachable": daemon_reachable(),
            "sessions": codex_sessions,
        },
        "claude": claude_block,
        "harnesses": harness_sessions(),
        "accBindingsTotal": len(bindings),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true", help="跳过 agentapi 可达性探测")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args()

    result = build_result(fast=args.fast)
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)


if __name__ == "__main__":
    main()
