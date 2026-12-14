# -*- coding: utf-8 -*-
"""
native-claude.py -- Claude Code 会话管道投递（Claude Desktop 内置 Code 会话）

协议（逆向自 Claude Code 2.1.330 官方 uds-messaging 模块 + 本机实测）：
- 会话运行时在 `~/.claude/sessions/<pid>.json` 注册收件箱：
  {sessionId, cwd, name, status, messagingSocketPath(命名管道), ...}
- 同目录 `<pid>.<hash>.key` 发布鉴权帧 token: {peerToken, procStartFt, pidDomain}
- 管道帧 = 换行分隔 JSON：
  auth 帧  {"type":"auth","token":"<peerToken>"}   必须首帧
  user 帧  {"type":"user","message":{"content":"..."},"session_id":"<cliSessionId>"}
           session_id 可选（给出时必须匹配，否则被丢弃）
- 判定（结构化，无输出嗅探）：
  连接建立+auth 帧写入后连接保持 = 鉴权通过；
  user 帧写入后探活写入成功 = 帧已被接受 -> sent；
  任何写失败/连接被服务器关闭 = failed（附原因）。
  外部进程无自身收件箱地址，服务器不回 peer_message_status 回执，
  因此 status=sent 表示"服务器已接受进处理队列"，非端到端回执。

用法:
  python native-claude.py <sessionId|pid> "消息"
  python native-claude.py --list            # 列运行中的 Claude 会话（JSON）
"""
import argparse, glob, json, os, sys, time

HOME = os.path.expanduser("~")
SESSIONS_DIR = os.path.join(HOME, ".claude", "sessions")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def find_sessions():
    """全部运行中 Claude 会话 -> [{pid, sessionId, name, cwd, status, tempo,
    entrypoint, socket, keyFile, updatedAt}]（按 updatedAt 新->旧）。"""
    out = []
    for f in glob.glob(os.path.join(SESSIONS_DIR, "*.json")):
        base = os.path.basename(f)[:-5]  # "<pid>"
        if not base.isdigit():
            continue
        try:
            with open(f, encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            continue
        sock = d.get("messagingSocketPath")
        if not sock:
            continue
        keys = glob.glob(os.path.join(SESSIONS_DIR, base + ".*.key"))
        out.append({"pid": int(base),
                    "sessionId": d.get("sessionId"),
                    "name": d.get("name"),
                    "cwd": d.get("cwd"),
                    "status": d.get("status"),
                    "tempo": d.get("tempo"),
                    "entrypoint": d.get("entrypoint"),
                    "socket": sock,
                    "keyFile": keys[0] if keys else None,
                    "updatedAt": d.get("updatedAt")})
    out.sort(key=lambda s: -(s.get("updatedAt") or 0))
    return out


def find_matches(target):
    """全部命中会话，按解析优先级：pid/完整 sessionId -> 唯一前缀 -> name。

    同名会话必须全部收集，由调用方在 len(matches) > 1 时判歧义；
    这里绝不返回“列表第一条”。"""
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
    return [s for s in sessions if target and s.get("name") == target]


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


def send(target, message, timeout=20):
    """投递消息 -> (status, detail)。status: sent/failed/unknown。"""
    s = _resolve(target)
    if not s:
        live = find_sessions()
        hint = "; live: " + ", ".join(
            str(x["pid"]) + "/" + str(x.get("name") or x.get("sessionId"))[:28]
            for x in live[:5]) if live else "none live"
        return "failed", f"claude session not found: {target}{hint}"
    if not s.get("keyFile"):
        return "failed", (f"no auth key published for pid {s['pid']} "
                          "(session may be shutting down)")
    try:
        with open(s["keyFile"], encoding="utf-8") as fh:
            token = json.load(fh).get("peerToken")
    except Exception as exc:
        return "failed", f"key file unreadable: {exc}"
    if not token:
        return "failed", "key file missing peerToken"

    frame = json.dumps({"type": "user",
                        "message": {"content": message},
                        "session_id": s.get("sessionId")},
                       ensure_ascii=False) + "\n"
    try:
        pipe = open(s["socket"], "r+b", buffering=0)
    except OSError as exc:
        # FileNotFoundError / PermissionError / ERROR_PIPE_BUSY 全部覆盖
        return "failed", f"pipe open failed (session dead or busy?): {exc}"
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
        return "sent", None
    finally:
        try:
            pipe.close()
        except Exception:
            pass


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Deliver a message into a running Claude session's pipe.")
    ap.add_argument("--list", action="store_true",
                    help="list running Claude sessions as JSON")
    ap.add_argument("target", nargs="?",
                    help="sessionId, pid, unique prefix or unique name")
    ap.add_argument("message", nargs="?")
    args = ap.parse_args(argv)
    if args.list:
        print(json.dumps(find_sessions(), ensure_ascii=False, indent=1))
        return 0
    if args.target is None or args.message is None:
        print(__doc__)
        return 2
    status, detail = send(args.target, args.message)
    print(json.dumps({"ok": status == "sent", "action": "send",
                      "status": status, "channel": "claude-pipe",
                      "platform": "claude", "target": args.target,
                      "detail": detail}, ensure_ascii=False))
    return 0 if status == "sent" else 2


if __name__ == "__main__":
    sys.exit(main())
