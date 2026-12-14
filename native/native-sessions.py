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
import argparse, ctypes, glob, json, os, re, sqlite3, subprocess, sys
from datetime import datetime, timezone

HOME = os.path.expanduser("~")
AGY_DIR = os.path.join(HOME, ".gemini", "antigravity")
AGY_EXE = os.path.join(HOME, "AppData", "Local", "magpie-agy-cli", "agy.exe")
ACC_DATA = os.path.join(HOME, "AppData", "Local", "acc", "workspaces")
CODEX_SESSIONS = os.path.join(HOME, ".codex", "sessions")
CODEX_SEND = os.path.join(HOME, ".local", "bin", "codex-sendmessage.exe")
CODEX_WS_URL = "ws://127.0.0.1:4599"

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def newest_hub():
    """桌面 LS 端点：hub_<httpPort>.json（pid/端口/CSRF token）。"""
    hubs = glob.glob(os.path.join(AGY_DIR, "daemon", "hub_*.json"))
    if not hubs:
        return None
    hub = max(hubs, key=os.path.getmtime)
    try:
        data = json.load(open(hub, encoding="utf-8"))
        data["_path"] = hub
        data["_mtime"] = os.path.getmtime(hub)
        return data
    except Exception as exc:
        return {"_error": str(exc), "_path": hub}


def enum_windows():
    """可见顶层窗口 -> [(hwnd, pid, title, w, h, exeName)]"""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    rows = []

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    WM_GETTEXTLENGTH = 0x000E
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_long)

    def get_exe(pid):
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return None
        try:
            buf = ctypes.create_unicode_buffer(512)
            size = ctypes.c_uint(512)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value)
        finally:
            kernel32.CloseHandle(h)
        return None

    def cb(hwnd, _l):
        if user32.IsWindowVisible(hwnd):
            pid = ctypes.c_ulong()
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
                rows.append({"hwnd": int(hwnd), "pid": pid.value, "title": buf.value,
                             "w": w, "h": h, "exe": get_exe(pid.value),
                             "minimized": mini})
        return True

    CBENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_long)
    user32.EnumWindows(CBENUMPROC(cb), 0)
    return rows


def read_summaries():
    """桌面+CLI 全部 Antigravity 会话概要（含运行状态）。"""
    db = os.path.join(AGY_DIR, "conversation_summaries.db")
    if not os.path.exists(db):
        return []
    out = []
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
        con.close()
    except Exception as exc:
        out.append({"_error": f"summaries db: {exc}"})
    return out


def agentapi_reachable(hub, conv_id, timeout=8):
    if not hub or "_error" in hub:
        return False
    env = dict(os.environ)
    env["ANTIGRAVITY_LS_ADDRESS"] = f"127.0.0.1:{hub['httpPort']}"
    env["ANTIGRAVITY_CSRF_TOKEN"] = hub["csrfToken"]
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
                    d = json.load(open(sf, encoding="utf-8"))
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
                b = json.load(open(bf, encoding="utf-8"))
            except Exception:
                continue
            hs = b.get("harnessSessionId")
            if not hs:
                continue
            acc_sess = b.get("accSessionId")
            result[hs] = {"participant": sess_part.get(acc_sess), "accSession": acc_sess,
                          "generation": b.get("generation"), "workspace": wsname}
    return result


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
    # 2) rollout 文件（完整 threadId + 最近活动时间）——唯一权威清单
    files = []
    for root, _dirs, names in os.walk(CODEX_SESSIONS):
        for n in names:
            if n.startswith("rollout-") and n.endswith(".jsonl"):
                files.append(os.path.join(root, n))
    files.sort(key=os.path.getmtime, reverse=True)
    out = []
    for f in files[:25]:
        base = os.path.basename(f)[:-6]
        m = re.match(r"rollout-(.+?)-([0-9a-f]{8}-[0-9a-f]{4}.+)$", base)
        if not m:
            continue
        tid = m.group(2)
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
        if any(t["threadId"] == tid for t in out):  # resume 产生同 id 新文件，保留最新
            continue
        out.append({
            "threadId": tid,
            "title": info.get("title") or first_user[:40],
            "cwd": meta.get("cwd") or info.get("cwd") or "",
            "status": info.get("status", "notLoaded"),
            "lastActivity": datetime.fromtimestamp(os.path.getmtime(f), timezone.utc).isoformat(),
            "rollout": f,
            "originator": meta.get("originator"),
        })
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true", help="跳过 agentapi 可达性探测")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args()

    hub = newest_hub()
    wins = enum_windows()
    bindings = acc_bindings()

    agy_windows = [w for w in wins if (w.get("exe") or "").lower().startswith("antigravity")]
    codex_windows = [w for w in wins if (w.get("exe") or "").lower() == "codex.exe"]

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
            "agentapi": None if args.fast else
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

    result = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "antigravity": {
            "desktopEndpoint": ({k: hub[k] for k in ("pid", "httpsPort", "httpPort", "lsVersion")}
                                if hub and "_error" not in hub else hub),
            "windows": [{k: w[k] for k in ("pid", "title", "w", "h", "minimized")} for w in agy_windows],
            "sessions": agy_sessions,
        },
        "codex": {
            "desktopApp": {"installed": True,
                           "windows": [{k: w[k] for k in ("pid", "title", "w", "h", "minimized")}
                                       for w in codex_windows]},
            "sessions": codex_sessions,
        },
        "accBindingsTotal": len(bindings),
    }
    text = json.dumps(result, ensure_ascii=False, indent=1)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)


if __name__ == "__main__":
    main()
