# -*- coding: utf-8 -*-
"""
native-send.py -- 向一个原生会话发送消息（在原生界面可见、由原生会话处理）

通道:
  --agy <conversationId> "消息"     Antigravity 桌面/CLI 会话，走 language server
                                    的 agentapi HTTP 端点（token 读自 hub 文件）
  --codex <threadId> "消息"         Codex 线程投递：仅走 app-server daemon
                                    (codex-sendmessage send --json)，按结构化
                                    delivery 字段判定；daemon 未知线程时直接
                                    failed，不自动改道
  --codex-resume <threadId> "消息"  显式要求"恢复线程并跑一轮"（codex exec resume）。
                                    与普通投递分离：只有显式选择才触发对方模型；
                                    不在结果未知时自动重复发送

策略:
  - 不指定模型、不绕过沙箱/审批（遵循目标 Harness 自身配置）。
    如需覆盖，用 --codex-model <M> / --bypass-sandbox 显式传入（仅 resume 模式生效）。

结果状态（JSON status 字段，判定全部基于结构化回执/退出码/文件证据，无输出嗅探）:
  sent     已投递且有结构化回执（agentapi recipientId / delivery=started_turn / resume 退出码 0）
  queued   已排队（agentapi 注入排队 / delivery=queued_on_active_turn）
  failed   失败（detail 给原因，如 daemon 未知线程、线程被桌面 App 锁定、同项目限制）
  unknown  结果未知（无结构化回执且未失败；不自动重试，可用 list/receive 核实）

返回 JSON: {ok, status, channel, target, detail}   ok = status in (sent, queued)
"""
import argparse, glob, json, os, re, shutil, socket, sqlite3, subprocess, sys, time

import runpy

# Also loaded by path from native-sessions.py; do not depend on the caller's sys.path.
child_env = runpy.run_path(os.path.join(os.path.dirname(__file__), "identity_env.py"))["child_env"]


HOME = os.path.expanduser("~")
AGY_DAEMON = os.path.join(HOME, ".gemini", "antigravity", "daemon")
CODEX_SESSIONS = os.path.join(HOME, ".codex", "sessions")
CODEX_LOCKS_DIR = os.path.join(HOME, ".codex", "thread-writer-locks")
CODEX_QUEUE_DB = os.path.join(HOME, ".codex", "queue_1.sqlite")
CODEX_QUEUE_SETTLE = 2.0
CODEX_WS_HOST = "127.0.0.1"
CODEX_WS_PORT = 4599
CODEX_WS_URL = "ws://%s:%d" % (CODEX_WS_HOST, CODEX_WS_PORT)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def daemon_reachable(port=CODEX_WS_PORT, timeout=1.0, host=CODEX_WS_HOST):
    """Codex app-server 端口是否可连接（只读探测，不发协议帧）。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _resolve(name, fallbacks):
    """优先 PATH 探测，依次回退已知安装位置（避免硬编码版本路径）。"""
    exe = shutil.which(name)
    if exe:
        return exe
    for c in fallbacks:
        if os.path.exists(c):
            return c
    return name


AGY_EXE = _resolve("agy", [os.path.join(HOME, "AppData", "Local", "magpie-agy-cli", "agy.exe")])
CODEX_SEND = _resolve("codex-sendmessage", [os.path.join(HOME, ".local", "bin", "codex-sendmessage.exe")])
CODEX_EXE = _resolve("codex", [os.path.join(HOME, "bin", "codex.cmd")])


def emit(status, channel, target, detail):
    print(json.dumps({"ok": status in ("sent", "queued"), "action": "send",
                      "status": status, "channel": channel,
                      "target": target, "detail": detail},
                     ensure_ascii=False))
    return status


def _pid_alive(pid):
    """Win32 OpenProcess + GetExitCodeProcess 判定 PID 存活（STILL_ACTIVE=259）。"""
    try:
        import ctypes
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
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = wintypes.DWORD(0)
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _port_open(port, timeout=0.3, host="127.0.0.1"):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def live_hub():
    """-> (hub 或 None, 非存活 hub 文件数)。

    遍历全部 hub_*.json（mtime 降序），要求 pid/httpPort/csrfToken 齐全、
    PID 存活且端口可连接，返回首个真正存活的 hub；其余文件计入 stale。
    """
    hubs = glob.glob(os.path.join(AGY_DAEMON, "hub_*.json"))
    hubs.sort(key=os.path.getmtime, reverse=True)
    live = None
    stale = 0
    for path in hubs:
        try:
            with open(path, encoding="utf-8") as fh:
                hub = json.load(fh)
        except Exception:
            stale += 1
            continue
        ok = (hub.get("pid") and hub.get("httpPort") and hub.get("csrfToken")
              and _pid_alive(hub.get("pid"))
              and _port_open(hub["httpPort"]))
        if not ok:
            stale += 1
            continue
        if live is None:
            hub["alive"] = True
            hub["_path"] = path
            live = hub
    return live, stale


def newest_hub():
    """兼容包装：返回首个存活 hub（无存活则为 None）。"""
    hub, _stale = live_hub()
    return hub


def _agy_reason(text):
    """Antigravity agentapi 错误文本 -> 结构化 reason（仅错误分类）。"""
    low = text.lower()
    if "permissiondenied" in low or "does not match target" in low:
        return "cross_project_denied"
    if "csrf" in low or "forbidden" in low or "401" in low or "403" in low:
        return "csrf_rejected"
    if ("connection refused" in low or "connection reset" in low
            or "actively refused" in low or "10061" in low
            or "timed out" in low or "timeout" in low
            or "no such host" in low):
        return "language_server_unreachable"
    return None


def send_agy(conv, text, title):
    hub, stale = live_hub()
    if not hub:
        return emit("failed", "agentapi", conv,
                    {"reason": "language_server_unreachable",
                     "staleHubCount": stale,
                     "note": "no live antigravity language server "
                             "(all hub files are stale or missing)"})
    http_port = hub.get("httpPort")
    csrf_token = hub.get("csrfToken")
    if not http_port or not csrf_token:
        return emit("failed", "agentapi", conv,
                    "hub file missing httpPort or csrfToken")
    env = dict(os.environ)
    env["ANTIGRAVITY_LS_ADDRESS"] = f"127.0.0.1:{http_port}"
    env["ANTIGRAVITY_CSRF_TOKEN"] = csrf_token
    env["ANTIGRAVITY_CONVERSATION_ID"] = conv
    try:
        p = subprocess.run([AGY_EXE, "agentapi", "send-message", "--title", title,
                            conv, text],
                           env=env, capture_output=True, timeout=30,
                           creationflags=CREATE_NO_WINDOW)
    except Exception as exc:
        return emit("failed", "agentapi", conv, f"spawn failed: {exc}")
    out = p.stdout.decode("utf-8", errors="replace")
    err = p.stderr.decode("utf-8", errors="replace")
    # 结构化判定：agentapi 回执 JSON 里的 sendMessage.recipientId（顶层或 response 包裹）
    receipt = None
    try:
        j = json.loads(out)
        sm = j.get("sendMessage") or (j.get("response") or {}).get("sendMessage") or {}
        receipt = sm.get("recipientId")
    except Exception:
        pass
    if receipt:
        return emit("sent", "agentapi", conv,
                    {"recipientId": receipt, "httpPort": http_port,
                     "note": "message injected into native conversation"})
    combined = (out.strip() or err.strip())[:400]
    reason = _agy_reason(out + "\n" + err)
    if p.returncode == 0:
        # 未失败但拿不到结构化回执 -> unknown，不猜
        detail = {"response": combined}
        if reason:
            detail["reason"] = reason
        return emit("unknown", "agentapi", conv, detail)
    detail = {"response": combined}
    if reason:
        detail["reason"] = reason
    else:
        detail["reason"] = "language_server_unreachable"
    return emit("failed", "agentapi", conv, detail)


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
    """rollout 文件 -> 权威 threadId 或 None。

    优先首行 session_meta（分页历史可能让文件名带第二个 UUID），
    回退取文件名首段 UUID。
    """
    m = ROLLOUT_RE.match(os.path.basename(path))
    if not m:
        return None
    return _read_session_meta_id(path) or m.group(1).lower()


def _scan_rollouts():
    """threadId -> [rollout 路径]，单/双 UUID 文件归并到同一线程。"""
    out = {}
    if not os.path.isdir(CODEX_SESSIONS):
        return out
    for dirpath, _dirs, names in os.walk(CODEX_SESSIONS):
        for n in names:
            if not (n.startswith("rollout-") and n.endswith(".jsonl")):
                continue
            path = os.path.join(dirpath, n)
            tid = _rollout_thread_id(path)
            if tid:
                out.setdefault(tid, []).append(path)
    return out


def _resolve_rollout(tid):
    """-> (thread_id, [路径，新->旧], error)。完整 id 或 >= 6 的唯一前缀；
    前缀命中多个不同 threadId 时报歧义。"""
    rollouts = _scan_rollouts()
    low = (tid or "").lower()
    if low in rollouts:
        return (low,
                sorted(rollouts[low], key=os.path.getmtime, reverse=True),
                None)
    prefixes = sorted(t for t in rollouts
                      if len(low) >= 6 and t.startswith(low))
    if len(prefixes) == 1:
        return (prefixes[0],
                sorted(rollouts[prefixes[0]], key=os.path.getmtime,
                       reverse=True),
                None)
    if len(prefixes) > 1:
        return None, [], ("ambiguous threadId %r matched %d threads: %s"
                          % (tid, len(prefixes), ", ".join(prefixes)))
    return None, [], None


def _find_rollout(tid):
    """该 threadId 最新 rollout 文件（兼容旧调用）。"""
    _thread, files, _err = _resolve_rollout(tid)
    return files[0] if files else None


def _classify_send_error(text):
    """把 codex-sendmessage 的 CLI 错误分类为 reason（仅错误分类，非成功判定）。"""
    low = text.lower()
    if "timed out" in low or "etimedout" in low or "timeout" in low:
        return "daemon_timeout"
    if ("could not connect" in low or "connection refused" in low
            or "actively refused" in low or "10061" in low):
        return "daemon_unreachable"
    if "no root codex session" in low or "daemon does not know this thread" in low:
        return "daemon does not know this thread"
    if "active writer" in low or "cannot be resumed" in low:
        return "thread locked by another codex runtime (open in desktop app); close it there first"
    if "is active" in low and "start" in low:
        return "target turn is active; retry later or use daemon default mode=auto"
    return None


CODEX_QUEUE_RECEIPT = re.compile(
    r"Queued message ([0-9a-fA-F-]{36}) for thread ([0-9a-fA-F-]{36})")


def _desktop_thread_locked(tid):
    """该 Codex 线程是否正被桌面进程持有活跃 writer 锁（只读探测）。

    ``thread-writer-locks/<tid>.lock`` 存在但未被持有时只是死锁残留文件，
    必须尝试非阻塞加锁来区分：加锁成功 -> 释放并返回 False；加锁失败
    （EACCES / PermissionError）-> 证明桌面端真实持有 -> 返回 True。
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


def _queued_item_pending(queued_id):
    """只读查询 queued_items：True=仍在排队，False=已被桌面端取走，None=未知。"""
    if not queued_id or not os.path.isfile(CODEX_QUEUE_DB):
        return None
    con = None
    try:
        con = sqlite3.connect("file:%s?mode=ro" % CODEX_QUEUE_DB, uri=True)
        row = con.execute("SELECT 1 FROM queued_items WHERE id = ?",
                          (queued_id,)).fetchone()
        return row is not None
    except Exception:
        return None
    finally:
        if con is not None:
            con.close()


def _desktop_queue_exe():
    """Locate the registered Windows desktop CLI even when the UI has a stale PATH."""
    if os.name != "nt":
        return None
    shell = os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell",
                         "v1.0", "powershell.exe")
    try:
        result = subprocess.run(
            [shell, "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
             "(Get-AppxPackage -Name OpenAI.Codex).InstallLocation"],
            capture_output=True, timeout=8, env=child_env(),
            stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        root = result.stdout.decode("utf-8-sig").strip()
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return None
    if result.returncode or not os.path.isabs(root):
        return None
    exe = os.path.join(root, "app", "resources", "codex.exe")
    return exe if os.path.isfile(exe) else None


def queue_codex(tid, text, settle_window=None):
    """经官方 ``codex queue`` 向正打开的桌面窗口实时投递，并结构化核验消费。"""
    if settle_window is None:
        settle_window = CODEX_QUEUE_SETTLE
    thread, rollouts, err = _resolve_rollout(tid)
    if err:
        return emit("failed", "codex-queue", tid, err)
    if thread:
        tid = thread
    before = _rollout_snapshot(rollouts)
    cmd = [CODEX_EXE, "queue", "--thread", tid, "--message", text]
    try:
        opts = dict(capture_output=True, timeout=30, env=child_env(),
                    stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        p = subprocess.run(cmd, **opts)
        # Only a parser rejection proves that the first CLI did not enqueue.
        if p.returncode == 2 and b"unexpected argument '--thread'" in p.stderr:
            desktop = _desktop_queue_exe()
            if desktop and os.path.normcase(desktop) != os.path.normcase(cmd[0]):
                p = subprocess.run([desktop, *cmd[1:]], **opts)
    except subprocess.TimeoutExpired:
        return emit("failed", "codex-queue", tid,
                    {"reason": "codex_queue_timeout"})
    except Exception as exc:
        return emit("failed", "codex-queue", tid, f"spawn failed: {exc}")
    out = p.stdout.decode("utf-8", errors="replace")
    errtext = p.stderr.decode("utf-8", errors="replace")
    if p.returncode != 0:
        return emit("failed", "codex-queue", tid,
                    {"reason": "codex_queue_failed",
                     "exitCode": p.returncode,
                     "response": (out + errtext).strip()[:500]})
    m = CODEX_QUEUE_RECEIPT.search(out)
    queued_id = m.group(1) if m else None
    deadline = time.time() + max(0.0, settle_window)
    while True:
        if _queued_item_pending(queued_id) is False:
            return emit("sent", "codex-queue", tid,
                        {"delivery": "accepted_by_desktop",
                         "queuedMessageId": queued_id})
        _thread, after_files, _err = _resolve_rollout(tid)
        if _rollout_changed(before, _rollout_snapshot(after_files or rollouts)):
            return emit("sent", "codex-queue", tid,
                        {"delivery": "accepted_by_desktop",
                         "queuedMessageId": queued_id})
        if time.time() >= deadline:
            break
        time.sleep(0.15)
    return emit("queued", "codex-queue", tid,
                {"delivery": "queued_in_sqlite",
                 "queuedMessageId": queued_id,
                 "note": "queued for active desktop session; will run when "
                         "current turn finishes"})


def _desktop_queue_if_open(tid, text):
    """目标线程正被桌面端打开时走 codex queue；否则返回 None。"""
    thread, _rollouts, err = _resolve_rollout(tid)
    if err:
        return None
    target = thread or tid
    if not _desktop_thread_locked(target):
        return None
    return queue_codex(target, text)


def send_codex(tid, text):
    """投递模式：优先 daemon（codex-sendmessage send --json）；daemon 不可达或
    不认识该线程时，若该线程正被桌面端打开（活跃 writer 锁）则自动走官方
    ``codex queue`` 实时送入桌面窗口；冷线程绝不塞离线队列。"""
    if not daemon_reachable():
        res = _desktop_queue_if_open(tid, text)
        if res is not None:
            return res
        return emit("failed", "codex-daemon", tid,
                    {"reason": "daemon_unreachable",
                     "note": "start the Codex app-server first: "
                             "codex app-server --listen %s" % CODEX_WS_URL})
    try:
        p = subprocess.run([CODEX_SEND, "--url", CODEX_WS_URL, "send", "--json",
                            tid, text],
                           capture_output=True, timeout=60,
                           creationflags=CREATE_NO_WINDOW)
    except Exception as exc:
        return emit("failed", "codex-daemon", tid, f"spawn failed: {exc}")
    out = p.stdout.decode("utf-8", errors="replace").strip()
    err = p.stderr.decode("utf-8", errors="replace").strip()
    delivery = None
    try:
        j = json.loads(out)
        delivery = j.get("delivery")
    except Exception:
        pass
    if delivery == "queued_on_active_turn":
        return emit("queued", "codex-daemon", tid,
                    {"note": "queued on target's running turn", "raw": j})
    if delivery == "started_turn":
        return emit("sent", "codex-daemon", tid,
                    {"note": "daemon started a turn on the thread", "raw": j})
    if delivery:
        return emit("unknown", "codex-daemon", tid, {"delivery": delivery, "raw": j})
    combined = (out + "\n" + err).strip() or "(empty output)"
    detail = {"response": combined[:600]}
    reason = _classify_send_error(combined)
    if reason:
        detail["reason"] = reason
    if (reason == "daemon_unreachable"
            or reason == "daemon does not know this thread"
            or reason.startswith("thread locked")):
        res = _desktop_queue_if_open(tid, text)
        if res is not None:
            return res
    return emit("failed", "codex-daemon", tid, detail)


def _rollout_snapshot(paths):
    """{path: (mtime, size)}，用于判定 resume 是否真的追加了内容。"""
    snap = {}
    for path in paths:
        try:
            st = os.stat(path)
        except OSError:
            continue
        snap[path] = (st.st_mtime, st.st_size)
    return snap


def _rollout_changed(before, after):
    """出现新 rollout 文件，或任一文件 mtime/size 增长 -> 已投递。"""
    for path, sig in after.items():
        old = before.get(path)
        if old is None:
            return True
        if sig[0] > old[0] or sig[1] > old[1]:
            return True
    return False


def resume_codex(tid, text, model=None, bypass=False, reasoning_effort=None):
    """resume 模式（显式）：codex exec resume，恢复线程并跑一轮。
    判定 = 退出码 + rollout 追加（文件系统证据）；超时 -> unknown，不重发。"""
    thread, rollouts, err = _resolve_rollout(tid)
    if err:
        return emit("failed", "codex-exec-resume", tid, err)
    if not rollouts:
        return emit("failed", "codex-exec-resume", tid,
                    "thread not found in CODEX_HOME sessions")
    tid = thread
    if _desktop_thread_locked(tid):
        return queue_codex(tid, text)
    rollout = rollouts[0]
    before = _rollout_snapshot(rollouts)
    cmd = [CODEX_EXE, "exec", "--skip-git-repo-check"]  # 仅跳过目录信任检查, 不涉及审批/沙箱
    if model:
        cmd += ["-m", model]
    effort = str(reasoning_effort or "").strip()
    if effort:
        cmd += ["-c", "model_reasoning_effort=%s" % effort]
    if bypass:
        cmd += ["--dangerously-bypass-approvals-and-sandbox"]
    cmd += ["resume", tid, text]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=300,
                           env=child_env({"CODEX_THREAD_ID": tid}),
                           stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
        timed_out = False
    except subprocess.TimeoutExpired:
        timed_out = True
    except Exception as exc:
        return emit("failed", "codex-exec-resume", tid, f"spawn failed: {exc}")
    # resume 可能新建同 threadId 的 rollout 文件，重新扫描全部文件再比较
    _thread, after_files, _err = _resolve_rollout(tid)
    delivered = _rollout_changed(before, _rollout_snapshot(after_files or rollouts))
    if timed_out:
        if delivered:
            detail = {
                "visibleInDesktop": False,
                "reason": "codex_not_loaded_reopen_to_view",
                "note": "该会话未在桌面端打开；消息已写入 rollout，执行超时、结果尚未确认。重新打开该会话查看已写入内容。",
                "rollout": rollout,
            }
        else:
            detail = {"note": "timeout; no rollout change observed",
                      "rollout": rollout}
        return emit("unknown", "codex-exec-resume", tid, detail)
    out = p.stdout.decode("utf-8", errors="replace")
    err = p.stderr.decode("utf-8", errors="replace")
    combined = out + err
    if p.returncode == 0:
        return emit("sent", "codex-exec-resume", tid,
                    {"visibleInDesktop": False,
                     "reason": "codex_not_loaded_reopen_to_view",
                     "note": "该会话未在桌面端打开，需重新打开才能看到消息",
                     "tail": out.strip()[-400:] or None})
    if "thread-store conflict" in combined or "active writer" in combined:
        if _desktop_thread_locked(tid):
            return queue_codex(tid, text)
        return emit("failed", "codex-exec-resume", tid,
                    {"reason": "thread locked by desktop app (open thread); "
                               "close it in Codex app or message a different thread"})
    return emit("failed", "codex-exec-resume", tid, {"tail": combined.strip()[-500:]})


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--agy", metavar="CONVERSATION_ID")
    g.add_argument("--codex", metavar="THREAD_ID",
                   help="投递模式：仅走 daemon send --json，结构化判定，不自动改道")
    g.add_argument("--codex-resume", metavar="THREAD_ID", dest="codex_resume",
                   help="显式 resume 线程并跑一轮（触发对方模型）")
    ap.add_argument("--title", default="ACC peer message")
    ap.add_argument("--codex-model", default=None,
                    help="显式指定 codex 模型（仅 --codex-resume 生效；默认遵循 codex 配置）")
    ap.add_argument("--codex-reasoning-effort", default=None,
                    help="显式指定 codex 推理强度（仅 --codex-resume 生效；"
                         "low/medium/high/xhigh/max）")
    ap.add_argument("--bypass-sandbox", action="store_true",
                    help="显式绕过审批/沙箱（仅 --codex-resume 生效；默认关闭）")
    ap.add_argument("--stdin", action="store_true",
                    help="从标准输入读取消息正文（零转义）")
    ap.add_argument("message", nargs="?", default=None)
    args = ap.parse_args()
    if args.stdin:
        try:
            message = sys.stdin.buffer.read().decode("utf-8-sig")
        except Exception as exc:
            return emit("failed", "stdin", "", f"stdin read failed: {exc}")
        if not message.strip():
            return emit("failed", "stdin", "", "stdin message is empty")
    else:
        message = args.message
    if message is None:
        ap.error("the message argument is required (or pass --stdin)")

    if args.agy:
        st = send_agy(args.agy, message, args.title)
    elif args.codex:
        st = send_codex(args.codex, message)
    else:
        st = resume_codex(args.codex_resume, message,
                          model=args.codex_model, bypass=args.bypass_sandbox,
                          reasoning_effort=args.codex_reasoning_effort)
    sys.exit(0 if st in ("sent", "queued") else (3 if st == "unknown" else 2))


if __name__ == "__main__":
    main()
