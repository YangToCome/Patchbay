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
import glob, json, os, sys, time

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
            d = json.load(open(f, encoding="utf-8"))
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
        token = json.load(open(s["keyFile"], encoding="utf-8")).get("peerToken")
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
    except FileNotFoundError:
        return "failed", f"pipe not found (session dead?): {s['socket']}"
    except PermissionError as exc:
        return "failed", f"pipe open denied: {exc}"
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
        time.sleep(min(timeout, 2.5))
        try:
            pipe.write(b"\n")  # 探活：服务器关连接则此写失败
            alive = True
        except OSError:
            alive = False
        if not alive:
            return "failed", ("connection closed after user frame "
                              "(session_id mismatch or auth revoked)")
        return "sent", None
    finally:
        try:
            pipe.close()
        except Exception:
            pass


def main():
    args = sys.argv[1:]
    if args and args[0] == "--list":
        print(json.dumps(find_sessions(), ensure_ascii=False, indent=1))
        return 0
    if len(args) < 2:
        print(__doc__)
        return 2
    status, detail = send(args[0], args[1])
    print(json.dumps({"ok": status == "sent", "action": "send", "status": status,
                      "platform": "claude", "target": args[0],
                      "detail": detail}, ensure_ascii=False))
    return 0 if status == "sent" else 2


if __name__ == "__main__":
    sys.exit(main())
