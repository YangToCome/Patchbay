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
import argparse, glob, json, os, re, shutil, subprocess, sys

HOME = os.path.expanduser("~")
AGY_DAEMON = os.path.join(HOME, ".gemini", "antigravity", "daemon")
CODEX_SESSIONS = os.path.join(HOME, ".codex", "sessions")
CODEX_WS_URL = "ws://127.0.0.1:4599"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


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


def newest_hub():
    """桌面 LS 端点：hub_<httpPort>.json（pid/端口/CSRF token），按 mtime 取最新。"""
    hubs = glob.glob(os.path.join(AGY_DAEMON, "hub_*.json"))
    if not hubs:
        return None
    try:
        with open(max(hubs, key=os.path.getmtime), encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def send_agy(conv, text, title):
    hub = newest_hub()
    if not hub:
        return emit("failed", "agentapi", conv, "no antigravity desktop language server (hub file missing)")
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
                    {"recipientId": receipt, "httpPort": hub.get("httpPort"),
                     "note": "message injected into native conversation"})
    if p.returncode == 0:
        # 未失败但拿不到结构化回执 -> unknown，不猜
        return emit("unknown", "agentapi", conv,
                    {"response": (out.strip() or err.strip())[:400]})
    return emit("failed", "agentapi", conv,
                {"response": (out.strip() or err.strip())[:400]})


ROLLOUT_RE = re.compile(
    r"^rollout-.+?-([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\.jsonl$")


def _scan_rollouts():
    """threadId -> [rollout 路径]。严格按文件名 UUID 尾段提取，
    不做无边界子串匹配。"""
    out = {}
    if not os.path.isdir(CODEX_SESSIONS):
        return out
    for dirpath, _dirs, names in os.walk(CODEX_SESSIONS):
        for n in names:
            m = ROLLOUT_RE.match(n)
            if m:
                out.setdefault(m.group(1).lower(), []).append(
                    os.path.join(dirpath, n))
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
    if "no root codex session" in low:
        return "daemon does not know this thread; use --codex-resume to run a turn explicitly"
    if "active writer" in low or "cannot be resumed" in low:
        return "thread locked by another codex runtime (open in desktop app); close it there first"
    if "is active" in low and "start" in low:
        return "target turn is active; retry later or use daemon default mode=auto"
    return None


def send_codex(tid, text):
    """投递模式：仅走 daemon（codex-sendmessage send --json）。
    判定只认结构化 delivery 字段（queued_on_active_turn / started_turn）。
    daemon 未知线程 -> failed（提示显式 --codex-resume），不自动改道。"""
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


def resume_codex(tid, text, model=None, bypass=False):
    """resume 模式（显式）：codex exec resume，恢复线程并跑一轮。
    判定 = 退出码 + rollout 追加（文件系统证据）；超时 -> unknown，不重发。"""
    thread, rollouts, err = _resolve_rollout(tid)
    if err:
        return emit("failed", "codex-exec-resume", tid, err)
    if not rollouts:
        return emit("failed", "codex-exec-resume", tid,
                    "thread not found in CODEX_HOME sessions")
    tid = thread
    rollout = rollouts[0]
    before = _rollout_snapshot(rollouts)
    cmd = [CODEX_EXE, "exec", "--skip-git-repo-check"]  # 仅跳过目录信任检查, 不涉及审批/沙箱
    if model:
        cmd += ["-m", model]
    if bypass:
        cmd += ["--dangerously-bypass-approvals-and-sandbox"]
    cmd += ["resume", tid, text]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=300,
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
        note = ("timeout; message appended to rollout (turn may still be running)"
                if delivered else "timeout; no rollout change observed")
        return emit("unknown", "codex-exec-resume", tid, {"note": note, "rollout": rollout})
    out = p.stdout.decode("utf-8", errors="replace")
    err = p.stderr.decode("utf-8", errors="replace")
    combined = out + err
    if p.returncode == 0:
        return emit("sent", "codex-exec-resume", tid,
                    {"note": "message appended to rollout; turn finished",
                     "tail": out.strip()[-400:] or None})
    if "thread-store conflict" in combined or "active writer" in combined:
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
    ap.add_argument("--bypass-sandbox", action="store_true",
                    help="显式绕过审批/沙箱（仅 --codex-resume 生效；默认关闭）")
    ap.add_argument("message")
    args = ap.parse_args()

    if args.agy:
        st = send_agy(args.agy, args.message, args.title)
    elif args.codex:
        st = send_codex(args.codex, args.message)
    else:
        st = resume_codex(args.codex_resume, args.message,
                          model=args.codex_model, bypass=args.bypass_sandbox)
    sys.exit(0 if st in ("sent", "queued") else (3 if st == "unknown" else 2))


if __name__ == "__main__":
    main()
