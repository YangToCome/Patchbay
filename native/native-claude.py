# -*- coding: utf-8 -*-
"""
native-claude.py -- Claude Code 会话管道投递（Claude Desktop 内置 Code 会话）

协议（实测于 Claude Code 2.1.347 + 本机 Claude Desktop Code 会话）：
- 会话运行时在 `~/.claude/sessions/<pid>.json` 注册收件箱：
  {sessionId, cwd, name, status, hostSessionId, messagingSocketPath(命名管道), ...}
- 同目录 `<pid>.<hash>.key` 发布鉴权帧 token: {peerToken, ...}
- 管道帧 = 换行分隔 JSON：
  auth 帧  {"type":"auth","token":"<peerToken>"}   必须首帧
  user 帧  {"type":"user","message":{"content":"..."},"session_id":"<cliSessionId>"}
           session_id 可选（给出时必须匹配，否则被丢弃）
- 宿主会话记录：`%LOCALAPPDATA%\\Claude-3p\\claude-code-sessions\\**\\<hostSessionId>.json`
  {sessionId, cliSessionId, permissionMode, ...}，permissionMode 决定入站策略。

投递前预判（外部管道客户端不声明权限类）：
- refuse 或无审批框宿主上的 hold -> failed，鉴权前返回。
- 终端默认暂挂（如 bypassPermissions）才可能弹框；显式 hold 要等策略放行。
- 用户级 accept 可覆盖权限模式默认值；项目配置只能收紧策略。
- 直投模式（auto/acceptEdits 等）：目标原本 busy -> queued，原本 idle -> sent；
  写入后连接被服务器关闭 -> failed。

四状态严格保持 sent / queued / failed / unknown；细节写入 detail。

未挂载会话：Claude Desktop 空闲后会卸载后台标签页 worker（sessions/<pid>.json 消失，
但 projects/**/<sessionId>.jsonl 仍在）。此时普通 send 返回
failed + reason=claude_session_unloaded，提示显式 --resume；--resume 走
`claude -p --resume <sessionId> <message>` 唤醒一轮，以转录文件 (mtime, size)
增长作为结构化证据判定 sent / unknown / failed。

用法:
  python native-claude.py <sessionId|pid> "消息"
  python native-claude.py --resume <sessionId> "消息"
  python native-claude.py --list            # 列运行中的 Claude 会话（JSON）
"""
import argparse, glob, json, os, shutil, subprocess, sys, time

import runpy

# Also loaded by path from native-sessions.py; do not depend on the caller's sys.path.
child_env = runpy.run_path(os.path.join(os.path.dirname(__file__), "identity_env.py"))["child_env"]


HOME = os.path.expanduser("~")
USER_SETTINGS_PATH = os.path.join(HOME, ".claude", "settings.json")
SESSIONS_DIR = os.path.join(HOME, ".claude", "sessions")
PROJECTS_DIR = os.path.join(HOME, ".claude", "projects")
LOCALAPPDATA = os.environ.get("LOCALAPPDATA") or os.path.join(
    HOME, "AppData", "Local")
HOST_SESSIONS_DIR = os.path.join(LOCALAPPDATA, "Claude-3p",
                                 "claude-code-sessions")
CLAUDE_3P_DIR = os.path.join(LOCALAPPDATA, "Claude-3p", "claude-code")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DIRECT_MODES = ("auto", "acceptEdits", "default", "manual", "plan", "dontAsk")


def _find_claude_exe():
    """claude 可执行文件发现：PATH 优先，其次本地 Claude-3p 最新副本。"""
    exe = shutil.which("claude")
    if exe:
        return exe
    candidates = glob.glob(os.path.join(CLAUDE_3P_DIR, "**", "claude.exe"),
                           recursive=True)
    existing = [c for c in candidates if os.path.isfile(c)]
    if existing:
        return max(existing, key=os.path.getmtime)
    return "claude"


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def _host_record(session_id, host_session_id=None):
    """hostSessionId -> local_*.json 记录（校验 cliSessionId == sessionId）。"""
    candidates = []
    if host_session_id:
        candidates.extend(glob.glob(os.path.join(
            HOST_SESSIONS_DIR, "**", host_session_id + ".json"),
            recursive=True))
    if not candidates:
        candidates = glob.glob(os.path.join(HOST_SESSIONS_DIR, "**",
                                            "local_*.json"), recursive=True)
    for path in candidates:
        record = _read_json(path)
        if not isinstance(record, dict):
            continue
        if session_id and record.get("cliSessionId") != session_id:
            continue
        return record
    return None


def _cross_session_inbound(cwd):
    """仅预判可见文件的策略；目标的托管策略和 --settings 不可观测。

    https://code.claude.com/docs/en/settings-reference#crosssessioninbound
    项目两级均只能收紧用户策略或模式默认值，不是普通的同名键覆盖。
    """
    sources = [(USER_SETTINGS_PATH, True)]
    if cwd:
        sources.extend((os.path.join(cwd, ".claude", name), False)
                       for name in ("settings.json", "settings.local.json"))
    policy = None
    for path, trusted in sources:
        record = _read_json(path)
        if not isinstance(record, dict) or "crossSessionInbound" not in record:
            continue
        value = record["crossSessionInbound"]
        if value == "refuse":
            return "refuse"
        if value != "accept":  # hold 或无法识别的值；仍需检查其他来源的 refuse
            policy = "hold"
        elif trusted:
            policy = "accept"
    return policy


def _effective_inbound_policy(session):
    """已合并的设置优先；未设置时按无权限类声明的发送方预判。"""
    policy = session.get("crossSessionInbound")
    if policy is not None:
        return policy if policy in ("accept", "refuse") else "hold"
    mode = session.get("permissionMode")
    # bypassPermissions 和未知非空模式从严；保留旧注册记录缺少模式时的行为。
    return "accept" if not mode or mode in DIRECT_MODES else "hold"


def _supports_hold_dialog(session):
    """仅交互终端支持默认暂挂的审批框；Desktop 也可能登记为 interactive。"""
    return (not session.get("hostSessionId")
            and str(session.get("entrypoint") or "").lower() in ("cli", "")
            and str(session.get("kind") or "").lower() in ("interactive", ""))


def find_sessions():
    """运行中会话及可观测的入站策略（按 updatedAt 新→旧；只枚举密钥路径）。"""
    out = []
    for f in glob.glob(os.path.join(SESSIONS_DIR, "*.json")):
        base = os.path.basename(f)[:-5]  # "<pid>"
        if not base.isdigit():
            continue
        d = _read_json(f)
        if not isinstance(d, dict):
            continue
        sock = d.get("messagingSocketPath")
        if not sock:
            continue
        keys = glob.glob(os.path.join(SESSIONS_DIR, base + ".*.key"))
        sid = d.get("sessionId")
        host = _host_record(sid, d.get("hostSessionId"))
        # 纯 CLI 没有 Desktop 宿主记录，可能只在进程注册表中发布权限模式。
        mode = (host or {}).get("permissionMode", d.get("permissionMode"))
        session = {"pid": int(base),
                   "sessionId": sid,
                   "name": d.get("name"),
                   "cwd": d.get("cwd"),
                   "status": d.get("status"),
                   "tempo": d.get("tempo"),
                   "entrypoint": d.get("entrypoint"),
                   "kind": d.get("kind"),
                   "hostSessionId": d.get("hostSessionId"),
                   "permissionMode": mode,
                   "crossSessionInbound": _cross_session_inbound(d.get("cwd")),
                   "socket": sock,
                   "keyFile": keys[0] if keys else None,
                   "updatedAt": d.get("updatedAt")}
        session["inbound"] = _effective_inbound_policy(session)
        session["supportsHoldDialog"] = _supports_hold_dialog(session)
        out.append(session)
    out.sort(key=lambda s: -(s.get("updatedAt") or 0))
    return out


def _transcripts(session_id):
    """sessionId -> 对话转录文件列表（未挂载会话仍存在）。"""
    if not session_id:
        return []
    return glob.glob(os.path.join(PROJECTS_DIR, "**", session_id + ".jsonl"),
                     recursive=True)


def find_matches(target):
    """全部命中会话，按解析优先级：pid/完整 sessionId -> 唯一前缀 -> name。

    运行中注册表未命中时，回退按转录文件匹配未挂载会话（unloaded=True）；
    同名会话必须全部收集，由调用方在 len(matches) > 1 时判歧义。
    """
    sessions = find_sessions()
    exact = [s for s in sessions
             if target == str(s["pid"]) or target == s.get("sessionId")]
    if exact:
        return exact
    if target and len(target) >= 6:
        prefixed = [s for s in sessions
                    if (s.get("sessionId") or "").startswith(target)]
        if prefixed:
            return prefixed
    named = [s for s in sessions if target and s.get("name") == target]
    if named:
        return named
    unloaded = _unloaded_matches(target)
    return unloaded


def _unloaded_matches(target):
    """按转录文件名匹配已卸载会话（sessionId 完整或 >= 6 位唯一前缀）。"""
    if not target:
        return []
    found = {}
    for path in glob.glob(os.path.join(PROJECTS_DIR, "**", "*.jsonl"),
                          recursive=True):
        sid = os.path.basename(path)[:-6]
        if not sid:
            continue
        if sid == target or (len(target) >= 6 and sid.startswith(target)):
            found[sid] = path
    return [{"pid": None, "sessionId": sid, "name": None,
             "cwd": None, "status": "unloaded", "socket": None,
             "keyFile": None, "permissionMode": None,
             "crossSessionInbound": None, "hostSessionId": None,
             "transcript": path, "unloaded": True}
            for sid, path in sorted(found.items())]


def _resolve(target):
    """sessionId / pid / 唯一前缀 / 唯一同名 -> 会话记录；有歧义返回 None。"""
    matches = find_matches(target)
    return matches[0] if len(matches) == 1 else None


def _pipe_alive(pipe):
    """只读探活：Win32 PeekNamedPipe 不向 NDJSON 协议流写任何字节。
    返回 (alive, detail)。仅把已知断开错误判为失败，其余错误不臆断。"""
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes
    except ImportError as exc:
        return True, "liveness probe unavailable: %s" % exc
    try:
        handle = msvcrt.get_osfhandle(pipe.fileno())
    except (OSError, ValueError) as exc:
        return False, "cannot get pipe handle: %s" % exc
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        peek = kernel32.PeekNamedPipe
        peek.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                         ctypes.POINTER(wintypes.DWORD),
                         ctypes.POINTER(wintypes.DWORD),
                         ctypes.POINTER(wintypes.DWORD)]
        peek.restype = wintypes.BOOL
        avail = wintypes.DWORD(0)
        left = wintypes.DWORD(0)
        ok = peek(wintypes.HANDLE(handle), None, 0, ctypes.byref(avail),
                  ctypes.byref(left), None)
        if ok:
            return True, None
        err = ctypes.get_last_error()
    except OSError as exc:
        return False, "PeekNamedPipe failed: %s" % exc
    # 109 ERROR_BROKEN_PIPE / 232 ERROR_NO_DATA / 233 ERROR_PIPE_NOT_CONNECTED
    if err in (109, 232, 233):
        return False, "pipe closed by server (win32 error %d)" % err
    return True, "PeekNamedPipe error %d treated as alive" % err


def _registry_status(pid, session_id):
    """读取目标注册表当前 status 与 updatedAt（观察窗内判断是否开始处理）。"""
    record = _read_json(os.path.join(SESSIONS_DIR, "%s.json" % pid))
    if not isinstance(record, dict):
        return None, None
    if session_id and record.get("sessionId") not in (None, session_id):
        return None, None
    return record.get("status"), record.get("updatedAt")


def _settle(pid, session_id, before_status, before_updated, window=1.2):
    """短观察窗内检查目标是否“新进入 busy”或 updatedAt 增长。

    目标发送前就已 busy 且 updatedAt 未变化，不足以证明开始处理本条消息。
    """
    deadline = time.time() + window
    while True:
        status, updated = _registry_status(pid, session_id)
        became_busy = status == "busy" and before_status != "busy"
        grew = (updated or 0) > (before_updated or 0)
        if became_busy or grew:
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.15)


def _open_pipe(path):
    """打开命名管道（独立函数，便于测试注入替身）。"""
    return open(path, "r+b", buffering=0)


def send(target, message, timeout=20):
    """投递消息 -> (status, detail)。status: sent/queued/failed/unknown。

    detail 为 None 或结构化 dict（向后兼容旧调用方的字符串判断）。
    """
    s = _resolve(target)
    if not s:
        live = find_sessions()
        hint = "; live: " + ", ".join(
            str(x["pid"]) + "/" + str(x.get("name") or x.get("sessionId"))[:28]
            for x in live[:5]) if live else "none live"
        return "failed", {"reason": "claude_session_not_found",
                          "note": f"claude session not found: {target}{hint}"}
    if s.get("unloaded"):
        return "failed", {
            "reason": "claude_session_unloaded",
            "sessionId": s.get("sessionId"),
            "note": "session worker is not running (Claude Desktop unloads "
                    "idle tabs); run: hcb send %s \"...\" --resume"
                    % s.get("sessionId")}

    perm = s.get("permissionMode")
    inbound = _effective_inbound_policy(s)
    if inbound == "refuse":
        return "failed", {
            "reason": "cross_session_refused",
            "permissionMode": perm,
            "note": "target settings set crossSessionInbound=refuse; "
                    "the session will not accept cross-session messages"}
    if inbound == "hold" and not _supports_hold_dialog(s):
        if s.get("crossSessionInbound") == "hold":
            advice = ("Check crossSessionInbound in user, .claude/settings.json "
                      "and .claude/settings.local.json settings. Fix invalid values "
                      "or remove explicit holds first; switching to Auto alone "
                      "cannot override them.")
        else:
            advice = ("Default holds expire after 5 minutes unless dialogExpiry "
                      "is changed. Prefer switching the target to Auto.")
        return "failed", {
            "reason": "claude_desktop_inbound_held_unsupported",
            "delivery": "dropped_or_unapprovable",
            "permissionMode": perm,
            "entrypoint": s.get("entrypoint"),
            "note": ("Not sent: Claude Desktop, IDE and non-interactive hosts "
                     "have no cross-session approval dialog. " + advice +
                     ' Only for trusted peers, set {"crossSessionInbound": "accept"} '
                     "in ~/.claude/settings.json (user-wide); project settings "
                     "can only restrict delivery.")}
    if not s.get("keyFile"):
        return "failed", (f"no auth key published for pid {s['pid']} "
                          "(session may be shutting down)")
    token_record = _read_json(s["keyFile"])
    token = (token_record or {}).get("peerToken")
    if not token:
        return "failed", "key file missing peerToken"

    frame = json.dumps({"type": "user",
                        "message": {"content": message},
                        "session_id": s.get("sessionId")},
                       ensure_ascii=False) + "\n"
    try:
        pipe = _open_pipe(s["socket"])
    except OSError as exc:
        # FileNotFoundError / PermissionError / ERROR_PIPE_BUSY 全部覆盖
        return "failed", f"pipe open failed (session dead or busy?): {exc}"

    before_status = s.get("status")
    before_updated = s.get("updatedAt")
    try:
        try:
            pipe.write((json.dumps({"type": "auth", "token": token},
                                   ensure_ascii=False) + "\n").encode("utf-8"))
        except OSError as exc:
            return "failed", f"auth frame write rejected: {exc}"
        time.sleep(0.8)  # 服务器校验 auth；失败会关闭连接
        try:
            pipe.write(frame.encode("utf-8"))
        except OSError as exc:
            return "failed", f"connection closed before user frame: {exc}"
        # 短间隔只读轮询：不写空帧污染 NDJSON 流，仍能发现服务器断连
        deadline = time.time() + min(timeout, 2.5)
        while True:
            alive, why = _pipe_alive(pipe)
            if not alive:
                return "failed", ("connection closed after user frame (%s; "
                                  "session_id mismatch or auth revoked)" % why)
            if time.time() >= deadline:
                break
            time.sleep(0.1)

        if inbound == "hold":
            # 显式 hold 不会弹框或按 dialogExpiry 过期，别把无关活动当作放行。
            if s.get("crossSessionInbound") == "hold":
                return "unknown", {
                    "delivery": "held_by_policy",
                    "reason": "claude_inbound_held",
                    "permissionMode": perm,
                    "note": "An explicit or invalid inbound setting holds messages "
                            "without an approval dialog. Check the target settings; "
                            "an effective accept releases held messages. Do not resend."}
            if _settle(s["pid"], s.get("sessionId"), before_status,
                       before_updated):
                return "sent", {"delivery": "accepted", "permissionMode": perm}
            return "unknown", {
                "delivery": "held_for_approval",
                "reason": "claude_inbound_held",
                "permissionMode": perm,
                "note": "Only the interactive Claude Code terminal can show the "
                        "approval dialog. Unanswered messages are dropped at "
                        "dialogExpiry (default: 5 minutes). Do not resend."}
        if before_status == "busy":
            return "queued", {"delivery": "queued_on_busy_session",
                              "permissionMode": perm}
        return "sent", {"delivery": "accepted", "permissionMode": perm}
    finally:
        try:
            pipe.close()
        except Exception:
            pass


def _transcript_snapshot(paths):
    snap = {}
    for path in paths:
        try:
            st = os.stat(path)
        except OSError:
            continue
        snap[path] = (st.st_mtime, st.st_size)
    return snap


def _transcript_grew(before, after):
    for path, sig in after.items():
        old = before.get(path)
        if old is None or sig[0] > old[0] or sig[1] > old[1]:
            return True
    return False


def _is_live(session_id):
    """注册表中是否存在该 sessionId 的活会话（不要求 socket 字段）。"""
    for f in glob.glob(os.path.join(SESSIONS_DIR, "*.json")):
        base = os.path.basename(f)[:-5]
        if not base.isdigit():
            continue
        record = _read_json(f)
        if isinstance(record, dict) and record.get("sessionId") == session_id:
            return base
    return None


def _transcript_cwd(transcripts, max_lines=50):
    """扫描转录前若干行 JSON，取首个字符串 cwd 字段。"""
    for path in transcripts:
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                for _ in range(max_lines):
                    line = fh.readline()
                    if not line:
                        break
                    try:
                        record = json.loads(line)
                    except Exception:
                        continue
                    cwd = record.get("cwd") if isinstance(record, dict) else None
                    if isinstance(cwd, str) and cwd.strip():
                        return cwd
        except OSError:
            continue
    return None


def _session_cwd(session_id, transcripts):
    """会话所属项目目录：host 记录优先，转录回退；非真实目录返回 None。"""
    host = _host_record(session_id)
    cwd = (host or {}).get("cwd")
    if not (isinstance(cwd, str) and os.path.isdir(cwd)):
        cwd = _transcript_cwd(transcripts)
    if isinstance(cwd, str) and os.path.isdir(cwd):
        return cwd
    return None


def resume_session(target, message, timeout=300):
    """显式唤醒已卸载会话：claude -p --resume <sessionId>（正文经 stdin）。

    先解析 target（完整 id / >= 6 位唯一前缀），多候选判歧义；
    确认会话未在运行注册表中（防并发写冲突），再以转录文件
    (mtime, size) 增长作为结构化投递证据。
    """
    matches = find_matches(target)
    if not matches:
        return "failed", {
            "reason": "claude_session_not_found",
            "note": "no running session or transcript matches %r" % (target,)}
    if len(matches) > 1:
        return "failed", {
            "reason": "claude_session_ambiguous",
            "candidates": sorted(m.get("sessionId") for m in matches),
            "note": "target %r matched %d sessions; pass the full sessionId"
                    % (target, len(matches))}
    session_id = matches[0].get("sessionId") or target
    live_pid = _is_live(session_id)
    if live_pid:
        return "failed", {
            "reason": "claude_session_already_live",
            "sessionId": session_id,
            "pid": int(live_pid),
            "note": "session is already running; use a normal send instead "
                    "of --resume"}
    transcripts = _transcripts(session_id)
    if not transcripts:
        return "failed", {
            "reason": "claude_session_not_found",
            "sessionId": session_id,
            "note": "no transcript found for sessionId %s under projects dir"
                    % session_id}
    before = _transcript_snapshot(transcripts)
    cwd = _session_cwd(session_id, transcripts)
    cmd = [_find_claude_exe(), "-p", "--resume", session_id]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout,
                           input=message.encode("utf-8"), env=child_env(),
                           cwd=cwd,
                           creationflags=CREATE_NO_WINDOW)
        timed_out = False
    except subprocess.TimeoutExpired:
        timed_out = True
        p = None
    except OSError as exc:
        return "failed", {"reason": "claude_resume_failed",
                          "sessionId": session_id,
                          "note": "claude CLI spawn failed: %s" % exc}

    after = _transcript_snapshot(_transcripts(session_id) or transcripts)
    grew = _transcript_grew(before, after)
    if timed_out:
        return ("unknown", {"delivery": "resume_timeout",
                            "sessionId": session_id,
                            "note": "claude --resume timed out; transcript "
                                    "changed=%s" % grew})
    out = (p.stdout or b"").decode("utf-8", errors="replace").strip()
    err = (p.stderr or b"").decode("utf-8", errors="replace").strip()
    if p.returncode == 0:
        return "sent", {"delivery": "resumed_turn",
                        "sessionId": session_id,
                        "transcriptGrew": grew,
                        "tail": out[-400:] or None}
    return "failed", {"reason": "claude_resume_failed",
                      "sessionId": session_id,
                      "exitCode": p.returncode,
                      "tail": (out or err)[-500:] or None}


def _read_stdin_message():
    """--stdin：读取 UTF-8（去 BOM）正文；空输入抛 ValueError。"""
    text = sys.stdin.buffer.read().decode("utf-8-sig")
    if not text.strip():
        raise ValueError("stdin message is empty")
    return text


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Deliver a message into a running Claude session's pipe.")
    ap.add_argument("--list", action="store_true",
                    help="list running Claude sessions as JSON")
    ap.add_argument("--resume", action="store_true",
                    help="wake an unloaded session via claude -p --resume")
    ap.add_argument("--stdin", action="store_true",
                    help="read the message body from standard input")
    ap.add_argument("target", nargs="?",
                    help="sessionId, pid, unique prefix or unique name")
    ap.add_argument("message", nargs="?")
    args = ap.parse_args(argv)
    if args.list:
        print(json.dumps(find_sessions(), ensure_ascii=False, indent=1))
        return 0
    if args.target is None:
        print(__doc__)
        return 2
    if args.stdin:
        try:
            message = _read_stdin_message()
        except ValueError as exc:
            print(json.dumps({"ok": False, "action": "send",
                              "status": "failed", "channel": "claude-pipe",
                              "platform": "claude", "target": args.target,
                              "detail": str(exc)}, ensure_ascii=False))
            return 2
    else:
        message = args.message
    if message is None:
        print(__doc__)
        return 2
    if args.resume:
        status, detail = resume_session(args.target, message)
        resolved = detail.get("sessionId") if isinstance(detail, dict) else None
        target = resolved or args.target
    else:
        status, detail = send(args.target, message)
        target = args.target
    print(json.dumps({"ok": status in ("sent", "queued"), "action": "send",
                      "status": status, "channel": "claude-pipe",
                      "platform": "claude", "target": target,
                      "detail": detail}, ensure_ascii=False))
    if status in ("sent", "queued"):
        return 0
    return 3 if status == "unknown" else 2


if __name__ == "__main__":
    sys.exit(main())
