# -*- coding: utf-8 -*-
"""
hcb.py -- HCB 通信入口：list / send / inbox / reply

设计原则: 全局命令（任意目录可调）、目标自动定位（不猜：只读权威数据源判定）、
机械操作（attach/凭据/参数）全部封装，模型只需目标与消息。

用法:
  hcb --version       输出版本号并退出（-V 等价；版本单一来源 hcb.__version__）
  hcb list
      每会话一行摘要（Antigravity 会话 + Codex 线程 + Claude 运行会话 + ACC 身份绑定）
  hcb list --json     完整 JSON
  hcb list --probe    加 agentapi 逐会话可达性探测（较慢）

  hcb send <id> "消息"
      向指定会话投递；平台按 id 自动判定
      （agy 库 -> claude 运行会话注册表 -> codex rollout 文件），
      判定只读权威数据源，不做猜测。
  hcb send <id> "消息" --resume
      显式恢复 codex 线程并跑一轮（触发对方模型；与普通投递分离）
  旧参数仍兼容: --agy <id> / --codex <id> / --codex-resume <id> / --claude <id>
  claude 通道: Claude Desktop 内置 Code 会话的命名管道收件箱
  （协议与实现见 native/native-claude.py 头注释）。

  hcb inbox [participant] [--wait N] [--cwd DIR]
      读该身份的 ACC 收件箱（不触发对端）。
      省略 participant 时按当前目录匹配会话 checkoutRoot（唯一才采用，
      否则列出候选）。participant 给出时自动反查其工作区，通常无需 --cwd。

  hcb reply <messageId> "回复正文"
      以该消息收件人身份回复。messageId 在本地 ACC 事件中反查所属工作区
      与收件人身份（确定性，无猜测）。旧语法
      `reply <participant> <messageId> "正文"` 仍兼容。

结果 JSON 顶层: {ok, action, status, ...}
  status: sent / queued / received / failed / unknown（语义见 native-send.py）
"""
import argparse, glob, json, os, re, shutil, sqlite3, subprocess, sys

# 运行时版本单一来源（§2.5：日常开发保持 -dev，仅发布聚合提交定版）
__version__ = "0.5.0"

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
ACC_WORKSPACES = os.path.join(HOME, "AppData", "Local", "acc", "workspaces")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def _acc_exe():
    """acc CLI 路径：PATH 探测优先，回退 node versions 下最新 acc.cmd。"""
    exe = shutil.which("acc")
    if exe:
        return exe
    cands = glob.glob(os.path.join(HOME, ".workbuddy", "binaries", "node",
                                   "versions", "*", "acc.cmd"))
    return max(cands, key=os.path.getmtime) if cands else "acc"


ACC_EXE = _acc_exe()

AGY_DIR = os.path.join(HOME, ".gemini", "antigravity")
AGY_DB = os.path.join(AGY_DIR, "conversation_summaries.db")
CODEX_SESSIONS = os.path.join(HOME, ".codex", "sessions")
ROLLOUT_RE = re.compile(
    r"^rollout-.+?-([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
    r"(?:_[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})?\.jsonl$")
UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def out(action, status, ok=None, **extra):
    print(json.dumps({"ok": (status in ("sent", "queued", "received"))
                      if ok is None else ok,
                      "action": action, "status": status, **extra},
                     ensure_ascii=False))
    return status


def _acc(args, cwd=None, timeout=60):
    return subprocess.run([ACC_EXE] + args, cwd=cwd, capture_output=True,
                          timeout=timeout, creationflags=CREATE_NO_WINDOW)


def _attach(participant, cwd):
    """attach 并解析凭据。返回 ((session, generation), None) 或 (None, 错误)。"""
    try:
        p = _acc(["attach", "--participant", participant], cwd=cwd)
    except subprocess.TimeoutExpired:
        return None, "attach timed out"
    except OSError as exc:
        return None, f"attach spawn failed: {exc}"
    text = p.stdout.decode("utf-8", errors="replace")
    if p.returncode != 0:
        return None, ("attach failed: " + (text.strip()
                      or p.stderr.decode("utf-8", errors="replace").strip())[:300])
    s = re.search(r"session_[A-Za-z0-9_-]+", text)
    g = re.search(r"generation_[A-Za-z0-9_-]+", text)
    if not (s and g):
        return None, f"attach output missing credentials: {text.strip()[:300]}"
    return (s.group(0), g.group(0)), None


# ---------------------------------------------------------------- 会话记录扫描

def _norm(p):
    p = os.path.normcase(os.path.normpath(p))
    return p.replace("/", "\\")


def scan_acc_sessions():
    """全部 ACC 会话记录 -> [{participant, workspaceId, checkoutRoot, harness,
    state, mtime}]。state/ 嵌套 record 与 ephemeral/ 平铺两种格式都解析。"""
    recs = []
    for wsdir in glob.glob(os.path.join(ACC_WORKSPACES, "workspace_*")):
        wsid = os.path.basename(wsdir)
        for sub in ("state", "ephemeral"):
            for f in glob.glob(os.path.join(wsdir, sub, "session", "*.json")):
                try:
                    with open(f, encoding="utf-8") as fh:
                        d = json.load(fh)
                except Exception:
                    continue
                if isinstance(d.get("record"), dict):
                    d = d["record"]
                pid = d.get("participantId")
                if not pid:
                    continue
                recs.append({"participant": pid, "workspaceId": wsid,
                             "checkoutRoot": d.get("checkoutRoot"),
                             "harness": d.get("harness"), "state": d.get("state"),
                             "mtime": os.path.getmtime(f)})
    return recs


def _attach_cwd(participant=None, workspace_id=None):
    """attach 所需 cwd：ACC 按 cwd 哈希派生 workspace，故必须用与目标
    workspace 一致的目录。解析链（确定性）：
    1) 目标 workspace 内任一会话记录的 checkoutRoot（消息反查场景）
    2) participant 自身记录的 checkoutRoot（inbox 场景）
    3) 回退当前目录（派生不匹配时 acc 会报错，detail 可见，不猜）
    """
    recs = scan_acc_sessions()
    if workspace_id:
        same = [r for r in recs if r["workspaceId"] == workspace_id]
        pool = [r for r in same if r["checkoutRoot"]]
        if pool:
            return max(pool, key=lambda r: r["mtime"])["checkoutRoot"]
        return os.getcwd()
    if participant:
        own = [r for r in recs if r["participant"] == participant]
        pool = [r for r in own if r["checkoutRoot"]]
        if pool:
            return max(pool, key=lambda r: r["mtime"])["checkoutRoot"]
        if own:  # 自身无 root -> 同 workspace 其他会话兜底
            wid = max(own, key=lambda r: r["mtime"])["workspaceId"]
            peer = [r for r in recs
                    if r["workspaceId"] == wid and r["checkoutRoot"]]
            if peer:
                return max(peer, key=lambda r: r["mtime"])["checkoutRoot"]
    return os.getcwd()


def _resolve_own_participant(cwd):
    """按 cwd 匹配 open 会话的 checkoutRoot。唯一 -> participant；否则 None。"""
    cwd_n = _norm(cwd)
    cand = []
    for r in scan_acc_sessions():
        if r["state"] != "open" or not r["checkoutRoot"]:
            continue
        root_n = _norm(r["checkoutRoot"])
        # 盘符根（D:\）normpath 后仍带尾部反斜杠，拼接前先去掉避免双反斜杠
        if cwd_n == root_n or cwd_n.startswith(root_n.rstrip("\\") + "\\"):
            cand.append(r)
    uniq = {r["participant"]: r for r in cand}
    return list(uniq.values()) if len(uniq) == 1 else None


def _lookup_message(message_id):
    """在本地 ACC 事件中反查 messageId -> {workspaceId, recipients} 或 None。
    只匹配 type=message.recorded 的结构化字段，不做输出嗅探。"""
    for wsdir in glob.glob(os.path.join(ACC_WORKSPACES, "workspace_*")):
        for ev in glob.glob(os.path.join(wsdir, "events", "*.json")):
            try:
                with open(ev, encoding="utf-8") as fh:
                    d = json.load(fh)
            except Exception:
                continue
            if (d.get("type") == "message.recorded"
                    and (d.get("payload") or {}).get("messageId") == message_id):
                return {"workspaceId": os.path.basename(wsdir),
                        "recipients": (d.get("payload") or {}
                                       ).get("recipientParticipantIds") or []}
    return None


# ---------------------------------------------------------------- 四动词

def do_list(args):
    self_only = bool(getattr(args, "self_only", False))
    me = detect_self()
    if self_only and not me:
        print(json.dumps(
            {"ok": False, "action": "list", "status": "failed",
             "detail": "could not determine this session's own identity; "
                       "not inside a recognized AI session (no matching "
                       "CLAUDE_CODE_SESSION_ID / ANTIGRAVITY_CONVERSATION_ID "
                       "/ CODEX_THREAD_ID in local registries)"},
            ensure_ascii=False))
        return 2
    if self_only and not args.json_out:
        # 自身身份已由 detect_self() 确定性得到，无需再枚举桌面会话
        print(json.dumps({"ok": True, "action": "list", "status": "self",
                          "self": me}, ensure_ascii=False))
        return 0
    cmd = [sys.executable, os.path.join(HERE, "native", "native-sessions.py")]
    if not args.probe:
        cmd.append("--fast")  # 默认快速；仅显式 --probe 才逐会话探测
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=240,
                           creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        print(json.dumps({"ok": False, "action": "list", "status": "failed",
                          "detail": "session discovery timed out"},
                         ensure_ascii=False))
        return 2
    except OSError as exc:
        print(json.dumps({"ok": False, "action": "list", "status": "failed",
                          "detail": f"session discovery spawn failed: {exc}"},
                         ensure_ascii=False))
        return 2
    text = p.stdout.decode("utf-8", errors="replace")
    try:
        record = json.loads(text)
    except Exception:
        record = None
    if isinstance(record, dict):
        record = _mark_self(record, me)
        record["acc"] = {"openSessions": acc_summary()}
        if args.json_out:
            with open(args.json_out, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(record, ensure_ascii=False, indent=1))
    if self_only:
        print(json.dumps({"ok": True, "action": "list", "status": "self",
                          "self": me}, ensure_ascii=False))
        return 0
    if not args.json and isinstance(record, dict):
        try:
            d = record
            lines = []
            for s in d["antigravity"]["sessions"]:
                if s.get("_error") or not s.get("conversationId"):
                    continue
                lines.append("agy     %s%s  %s  status=%s active=%s acc=%s" % (
                    s["conversationId"], " [self]" if s.get("self") else "",
                    str(s.get("title") or "")[:38],
                    str(s.get("status") or "").replace("CASCADE_RUN_STATUS_", ""),
                    bool(s.get("activeInWindow")),
                    (s.get("acc") or {}).get("participant")))
            for t in d["codex"]["sessions"][:15]:
                lines.append("codex   %s%s  %s  status=%s cwd=%s last=%s acc=%s" % (
                    t["threadId"], " [self]" if t.get("self") else "",
                    str(t.get("title") or "")[:38],
                    str(t.get("status") or ""),
                    str(t.get("cwd") or "")[:46],
                    str(t.get("lastActivity") or "")[:19],
                    (t.get("acc") or {}).get("participant")))
            # 与 --json / --json-out 共用 native-sessions.py 的同一份数据
            for c in (d.get("claude") or {}).get("sessions", [])[:10]:
                inbound = c.get("inbound", "-")
                if inbound == "hold":
                    if not c.get("supportsHoldDialog"):
                        inbound += "(no-dialog)"
                    elif c.get("crossSessionInbound") == "hold":
                        inbound += "(policy)"
                    else:
                        inbound += "(terminal)"
                lines.append("claude  %s%s  %s  cwd=%s status=%s "
                             "perm=%s inbound=%s" % (
                    c.get("sessionId") or c.get("pid"),
                    " [self]" if c.get("self") else "",
                    str(c.get("name") or "")[:38],
                    str(c.get("cwd") or "")[:46],
                    str(c.get("status") or ""),
                    c.get("permissionMode") or "-", inbound))
            # 新增 7 款工具（十工具接入）：只读发现，单行一条
            harnesses = d.get("harnesses") or {}
            for platform in ("workbuddy", "dsh", "zcode", "minimax",
                             "opencode", "stepcode", "pi"):
                for s in (harnesses.get(platform) or [])[:10]:
                    lines.append("%-8s %s%s  %s  cwd=%s last=%s" % (
                        platform,
                        s.get("id"),
                        " [self]" if s.get("self") else "",
                        str(s.get("title") or "")[:38],
                        str(s.get("cwd") or "")[:46],
                        str(s.get("lastActivity") or "")))
            print("\n".join(lines) if lines else "(no sessions)")
            return 0
        except Exception:
            pass
    if args.json and isinstance(record, dict):
        print(json.dumps(record, ensure_ascii=False, indent=1))
        return 0 if p.returncode == 0 else 2
    print(text)
    return 0 if p.returncode == 0 else 2


def _load_native_claude():
    """加载 native-claude.py 模块（连字符目录名不能直接 import）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "native_claude", os.path.join(HERE, "native", "native-claude.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_native_harnesses():
    """加载 native-harnesses.py 模块（十工具新增 7 款只读发现层）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "native_harnesses", os.path.join(HERE, "native", "native-harnesses.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _agy_matches(tid):
    """conversation_id 精确匹配；否则长度 >= 6 的唯一前缀（LIKE 已转义）。"""
    if not tid or not os.path.exists(AGY_DB):
        return []
    con = None
    try:
        con = sqlite3.connect(f"file:{AGY_DB}?mode=ro", uri=True)
        rows = con.execute(
            "SELECT conversation_id FROM conversation_summaries "
            "WHERE conversation_id = ? LIMIT 50", (tid,)).fetchall()
        if rows:
            return [r[0] for r in rows]
        if len(tid) < 6:
            return []
        esc = tid.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        rows = con.execute(
            "SELECT conversation_id FROM conversation_summaries "
            "WHERE conversation_id LIKE ? ESCAPE '\\' LIMIT 50",
            (esc + "%",)).fetchall()
        return [r[0] for r in rows]
    except Exception:
        return []
    finally:
        if con is not None:
            con.close()


def _read_session_meta_id(path):
    """rollout 首行 session_meta.payload.id/session_id 是权威 threadId。"""
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            first = fh.readline()
        d = json.loads(first)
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

    Codex 0.178 起文件名可能是
    ``rollout-<ts>-<uuid1>_<historyBaseUuid>.jsonl``（分页历史）。
    优先取首行 session_meta 的 id/session_id，回退取文件名首段 UUID。
    """
    name = os.path.basename(path)
    m = ROLLOUT_RE.match(name)
    if not m:
        return None
    meta_id = _read_session_meta_id(path)
    return meta_id or m.group(1).lower()


def _codex_rollouts():
    """threadId -> [rollout 路径]。同一线程的单/双 UUID 文件归并到一起。"""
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


def _codex_matches(tid):
    """完整 threadId 或长度 >= 6 的前缀；同 threadId 多 rollout 收敛为一个。"""
    if not tid:
        return []
    rollouts = _codex_rollouts()
    low = tid.lower()
    if low in rollouts:
        return [low]
    if len(tid) < 6:
        return []
    return sorted(t for t in rollouts if t.startswith(low))


def _claude_matches(tid):
    try:
        return _load_native_claude().find_matches(tid)
    except Exception:
        return []


# 十工具平台标识（既有三端 + 新增 7 款）
PLATFORMS = ("agy", "claude", "codex", "workbuddy", "dsh", "zcode",
             "minimax", "opencode", "stepcode", "pi")

# 新增 7 款外部智能体：1-to-1 投递裁决在 native-harnesses 中实现
HARNESS_PLATFORMS = ("workbuddy", "dsh", "zcode", "minimax", "opencode",
                     "stepcode", "pi")


def _harness_matches(platform, tid):
    """新增 7 款工具内的 id 匹配（只读权威源；缺库或异常返回空）。"""
    try:
        mod = _load_native_harnesses()
    except Exception:
        return []
    matcher = getattr(mod, "match_" + platform, None)
    if matcher is None:
        return []
    try:
        return matcher(tid) or []
    except Exception:
        return []


def _extra_matches(tid):
    """跨新增 7 款工具匹配目标 -> [{platform, id}]（跨工具同前缀也全部返回）。"""
    try:
        mod = _load_native_harnesses()
    except Exception:
        return []
    try:
        return mod.match_extra_target(tid) or []
    except Exception:
        return []


def _candidate_rows(cands):
    rows = []
    for platform in ("agy", "claude", "codex"):
        for c in cands.get(platform, []):
            if platform == "claude":
                rows.append({"platform": "claude",
                             "id": c.get("sessionId") or str(c.get("pid")),
                             "pid": c.get("pid"), "name": c.get("name"),
                             "cwd": c.get("cwd"),
                             "unloaded": bool(c.get("unloaded"))})
            else:
                rows.append({"platform": platform, "id": c})
    return rows


def _extra_candidate_rows(matches):
    """新增 7 款工具的候选行（platform + id）。"""
    rows = []
    for m in matches or []:
        if isinstance(m, dict) and m.get("platform") and m.get("id"):
            rows.append({"platform": m["platform"], "id": m["id"]})
    return rows


def _describe_candidates(rows):
    lines = []
    for r in rows:
        if r["platform"] == "claude":
            lines.append("  claude %s pid=%s name=%s cwd=%s" % (
                r["id"], r.get("pid"), r.get("name") or "-",
                r.get("cwd") or "-"))
        else:
            lines.append("  %-9s %s" % (r["platform"], r["id"]))
    return "\n".join(lines)


def resolve_target(tid):
    """把 id 解析为十端权威数据源中的唯一目标。

    返回 {ok: True, platform, id} 或 {ok: False, detail, candidates}。
    跨平台同时命中、或单平台多会话命中，一律拒绝投递并列出候选。"""
    cands = {}
    for platform, matches in (
            ("agy", _agy_matches(tid)),
            ("claude", _claude_matches(tid)),
            ("codex", _codex_matches(tid))):
        if matches:
            cands[platform] = matches
    rows = _candidate_rows(cands)
    rows.extend(_extra_candidate_rows(_extra_matches(tid)))
    if len(rows) > 1:
        return {"ok": False, "status": "failed",
                "detail": "ambiguous id %r matched multiple targets:\n%s"
                          % (tid, _describe_candidates(rows)),
                "candidates": rows}
    if len(rows) == 1:
        result = {"ok": True, "platform": rows[0]["platform"],
                  "id": rows[0]["id"]}
        if rows[0].get("unloaded"):
            result["unloaded"] = True
        return result
    return {"ok": False, "status": "failed",
            "detail": "unknown id %r; run 'hcb list' to get a valid "
                      "conversationId / sessionId / threadId" % (tid,)}


def _resolve_platform(tid):
    """兼容包装：id -> 'agy' | 'claude' | 'codex' | None。"""
    res = resolve_target(tid)
    return res.get("platform") if res.get("ok") else None


def _send_fail(detail, tid=None, status="failed", **extra):
    payload = {"ok": False, "action": "send", "status": status}
    if tid is not None:
        payload["target"] = tid
    payload["detail"] = detail
    payload.update(extra)
    print(json.dumps(payload, ensure_ascii=False))
    return 3 if status == "unknown" else 2


def _ambiguity(tid, platform, matches):
    rows = _candidate_rows({platform: matches})
    return ("ambiguous id %r matched multiple targets:\n%s"
            % (tid, _describe_candidates(rows))), rows


def _harness_canonical(platform, tid):
    """平台内唯一命中时返回规范 id，否则 None（绝不猜测）。"""
    try:
        mod = _load_native_harnesses()
    except Exception:
        return None
    try:
        return mod.canonical_id(platform, tid)
    except Exception:
        return None


def _send_harness(platform, tid, body, resume=False, bypass_sandbox=False):
    """新增 7 款工具的 1-to-1 投递路由（真实裁决在 native-harnesses）。"""
    try:
        mod = _load_native_harnesses()
    except Exception as exc:
        return _send_fail({"reason": "harness_module_unavailable",
                            "error": str(exc)}, tid)
    try:
        verdict = mod.send_extra_harness(platform, tid, body,
                                         resume=resume,
                                         bypass_sandbox=bypass_sandbox)
    except Exception as exc:
        return _send_fail({"reason": "harness_send_failed",
                            "error": str(exc)}, tid)
    status = verdict.get("status") or "failed"
    channel = verdict.get("channel")
    detail = dict(verdict.get("detail") or {})
    detail.setdefault("platform", platform)
    if channel:
        detail.setdefault("delivery", channel)
    print(json.dumps({"ok": status in ("sent", "queued"), "action": "send",
                      "status": status, "target": tid, "channel": channel,
                      "detail": detail}, ensure_ascii=False))
    return {"sent": 0, "queued": 0, "failed": 2, "unknown": 3}.get(status, 2)


def _relay_child_output(p, tid):
    """转发子进程 JSON；空输出或非 JSON 时兜底合成标准 failed JSON。"""
    text = p.stdout.decode("utf-8", errors="replace").strip()
    err = p.stderr.decode("utf-8", errors="replace").strip()
    parsed = None
    if text:
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = None
    if isinstance(parsed, dict):
        print(text)
        if err:
            print(err, file=sys.stderr)
        return p.returncode
    detail = {"reason": "child_output_invalid",
              "childExit": p.returncode,
              "stdout": text[:400] or None,
              "stderr": err[:400] or None}
    print(json.dumps({"ok": False, "action": "send", "status": "failed",
                      "target": tid, "detail": detail}, ensure_ascii=False))
    if err and not text:
        print(err, file=sys.stderr)
    return p.returncode if p.returncode not in (0,) else 2


def do_send(args):
    try:
        body = _resolve_message(getattr(args, "message", None),
                                bool(getattr(args, "stdin", False)),
                                getattr(args, "message_file", None))
    except ValueError as exc:
        return _send_fail(str(exc), getattr(args, "target", None))
    except OSError as exc:
        return _send_fail("message input unreadable: %s" % exc,
                          getattr(args, "target", None))
    try:
        sender = _parse_from(getattr(args, "from_", None)) or detect_self()
    except ValueError as exc:
        return _send_fail(str(exc), getattr(args, "target", None))
    body = _with_envelope(body, sender, bool(getattr(args, "raw", False)))

    claude_resume = getattr(args, "claude_resume", None)
    explicit = None
    explicit_val = None
    for name, val in (("agy", args.agy), ("codex", args.codex),
                      ("codex-resume", args.codex_resume),
                      ("claude", args.claude),
                      ("claude-resume", claude_resume),
                      ("workbuddy", getattr(args, "workbuddy", None)),
                      ("dsh", getattr(args, "dsh", None)),
                      ("zcode", getattr(args, "zcode", None)),
                      ("opencode", getattr(args, "opencode", None)),
                      ("stepcode", getattr(args, "stepcode", None)),
                      ("pi", getattr(args, "pi", None)),
                      ("minimax", getattr(args, "minimax", None))):
        if val:
            explicit, explicit_val = name, val
            break
    if explicit_val and args.target and args.target != explicit_val:
        return _send_fail(
            "conflicting target %r and explicit --%s %r; pass only one"
            % (args.target, explicit, explicit_val), args.target)
    tid = explicit_val or args.target
    if not tid:
        return _send_fail("missing target id; run 'hcb list' first")

    resume_claude = False
    target_unloaded = False
    mode = None
    if explicit in ("claude", "claude-resume"):
        mode = "claude"
        matches = _claude_matches(tid)
        if len(matches) > 1:
            detail, rows = _ambiguity(tid, "claude", matches)
            return _send_fail(detail, tid, candidates=rows)
        if matches:
            tid = matches[0].get("sessionId") or str(matches[0]["pid"])
            target_unloaded = bool(matches[0].get("unloaded"))
        if explicit == "claude-resume" or args.resume:
            resume_claude = True
    elif explicit:
        mode = explicit
        if mode in HARNESS_PLATFORMS:
            tid = _harness_canonical(mode, tid) or tid
        else:
            matcher = {"agy": _agy_matches, "codex": _codex_matches,
                       "codex-resume": _codex_matches}[mode]
            matches = matcher(tid)
            if len(matches) > 1:
                platform = "agy" if mode == "agy" else "codex"
                detail, rows = _ambiguity(tid, platform, matches)
                return _send_fail(detail, tid, candidates=rows)
            if matches:
                tid = matches[0]
    elif args.resume:
        res = resolve_target(tid)
        if not res["ok"]:
            return _send_fail(res["detail"], tid,
                              candidates=res.get("candidates", []))
        if res["platform"] == "claude":
            tid = res["id"]
            target_unloaded = bool(res.get("unloaded"))
            resume_claude = True
        elif res["platform"] in HARNESS_PLATFORMS:
            tid = res["id"]
            mode = res["platform"]
        elif res["platform"] != "codex":
            return _send_fail("--resume only applies to codex threads, "
                              "Claude sessions or the seven external "
                              "harnesses", tid)
        else:
            tid = res["id"]
            mode = "codex-resume"
    else:
        res = resolve_target(tid)
        if not res["ok"]:
            return _send_fail(res["detail"], tid,
                              candidates=res.get("candidates", []))
        tid = res["id"]
        mode = res["platform"]
        target_unloaded = bool(res.get("unloaded"))

    if mode in HARNESS_PLATFORMS:
        return _send_harness(mode, tid, body,
                             resume=bool(getattr(args, "resume", False)),
                             bypass_sandbox=bool(
                                 getattr(args, "bypass_sandbox", False)))

    if mode == "claude" or resume_claude:
        if not resume_claude and target_unloaded:
            return _send_fail(
                {"reason": "claude_session_unloaded",
                 "sessionId": tid,
                 "note": "session worker is not running (Claude Desktop "
                         "unloads idle tabs); wake it with: hcb send %s "
                         "\"...\" --resume" % tid}, tid)
        cmd = [sys.executable, os.path.join(HERE, "native", "native-claude.py")]
        if resume_claude:
            cmd += ["--resume"]
        cmd += ["--stdin", "--", tid]
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=330,
                               input=body.encode("utf-8"),
                               creationflags=CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired:
            return _send_fail("claude channel timed out; result unknown",
                              tid, status="unknown")
        except OSError as exc:
            return _send_fail(f"claude channel spawn failed: {exc}", tid)
        return _relay_child_output(p, tid)
    cmd = [sys.executable, os.path.join(HERE, "native", "native-send.py")]
    cmd += ["--agy" if mode == "agy" else
            ("--codex-resume" if mode == "codex-resume" else "--codex"), tid]
    cmd += ["--title", args.title]
    if args.codex_model:
        cmd += ["--codex-model", args.codex_model]
    effort = getattr(args, "codex_reasoning_effort", None)
    if effort:
        cmd += ["--codex-reasoning-effort", effort]
    if args.bypass_sandbox:
        cmd += ["--bypass-sandbox"]
    # 以 --stdin 传正文：规避 Windows 命令行长度与特殊字符转义
    cmd += ["--stdin", "--"]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=330,
                           input=body.encode("utf-8"),
                           creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return _send_fail("native-send timed out; result unknown", tid,
                          status="unknown")
    except OSError as exc:
        return _send_fail(f"native-send spawn failed: {exc}", tid)
    return _relay_child_output(p, tid)


def _inbox_candidates(cwd):
    """列出 open 会话身份（供歧义时报错输出）；同一 participant 保留
    最新一条 open 记录，避免旧记录覆盖新工作区。"""
    uniq = {}
    for r in scan_acc_sessions():
        if r["state"] != "open":
            continue
        cur = uniq.get(r["participant"])
        if cur is None or r["mtime"] > cur["mtime"]:
            uniq[r["participant"]] = r
    return [uniq[k] for k in sorted(uniq)]


def acc_summary():
    """open ACC 会话摘要（每个 participant 取最新一条），只增字段。"""
    rows = []
    for r in _inbox_candidates(None):
        rows.append({"participant": r["participant"],
                     "workspaceId": r["workspaceId"],
                     "harness": r.get("harness"),
                     "checkoutRoot": r.get("checkoutRoot")})
    return rows


# ------------------------------------------------------- 自省 / 信封 / 消息输入

# 自身份环境变量优先级（原生变量优先，避免 Claude 兼容别名截获）：
# DSH -> ZCode -> WorkBuddy -> PI -> Claude -> Antigravity -> Codex -> OpenCode
from native.identity_env import SELF_ENV_PRIORITY as _SELF_ENV_PRIORITY

# 新增 7 款工具的平台 -> 权威库校验入口（native-harnesses 侧实现）
_HARNESS_PLATFORMS = ("dsh", "zcode", "workbuddy", "pi", "opencode")


def _self_candidates():
    """按优先级返回存在的环境变量候选 [(platform, id), ...]。"""
    out = []
    for platform, env_name in _SELF_ENV_PRIORITY:
        value = os.environ.get(env_name)
        if value:
            out.append((platform, value))
    return out


def _self_from_env():
    """兼容包装：最高优先级的环境变量候选 -> (platform, id)。"""
    candidates = _self_candidates()
    return candidates[0] if candidates else (None, None)


def _harness_self(platform, sid):
    """新增平台自身份校验：唯一命中返回规范 id，否则 None。"""
    try:
        mod = _load_native_harnesses()
    except Exception:
        return None
    resolver = getattr(mod, "resolve_self", None)
    if resolver is None:
        return None
    try:
        return resolver(platform, sid)
    except Exception:
        return None


def detect_self():
    """确定性识别当前进程所属 AI 会话；无法确定返回 None（绝不猜测）。

    环境变量只作候选：每个候选必须在对应平台的权威本地数据源中唯一命中，
    否则继续下一个候选；全部候选都不成立时返回 None。
    """
    for platform, sid in _self_candidates():
        if platform == "claude":
            info = _detect_claude_self(sid)
        elif platform == "agy":
            matches = _agy_matches(sid)
            info = {"platform": "agy", "id": matches[0]} if len(matches) == 1 \
                else None
        elif platform == "codex":
            matches = _codex_matches(sid)
            info = {"platform": "codex", "id": matches[0]} \
                if len(matches) == 1 else None
        else:
            resolved = _harness_self(platform, sid)
            info = {"platform": platform, "id": resolved} if resolved else None
        if info:
            info = dict(info)
            info.setdefault("confidence", "exact")
            info.setdefault("source", "env+registry")
            return info
    return None


def _detect_claude_self(sid):
    """Claude 自身份：运行注册表中唯一活会话命中（可选 pid 校验）。"""
    try:
        matches = _load_native_claude().find_matches(sid)
    except Exception:
        return None
    live = [m for m in matches if not m.get("unloaded")]
    if len(live) != 1:
        return None
    session = live[0]
    pid = os.environ.get("CLAUDE_PID")
    if pid and str(session.get("pid")) != str(pid):
        return None
    return {"platform": "claude", "id": session.get("sessionId"),
            "pid": session.get("pid"), "cwd": session.get("cwd"),
            "name": session.get("name"),
            "permissionMode": session.get("permissionMode"),
            "hostSessionId": session.get("hostSessionId"),
            "confidence": "exact", "source": "env+registry"}


def _mark_self(data, me):
    """在 list --json 结果中给匹配当前会话的条目增量标注 self=True。"""
    if not me:
        return data
    for platform_key, block in (("antigravity", data.get("antigravity")),
                                ("codex", data.get("codex")),
                                ("claude", data.get("claude"))):
        if not isinstance(block, dict):
            continue
        for session in block.get("sessions") or []:
            if not isinstance(session, dict):
                continue
            sid = session.get("sessionId") or session.get("conversationId") \
                or session.get("threadId")
            if sid == me.get("id"):
                session["self"] = True
    harnesses = data.get("harnesses")
    if isinstance(harnesses, dict):
        for sessions in harnesses.values():
            for session in sessions or []:
                if isinstance(session, dict) \
                        and session.get("id") == me.get("id"):
                    session["self"] = True
    return data


def _parse_from(value):
    """--from <platform:id> 或 <id> -> {platform, id}；非法输入抛 ValueError。"""
    if value is None:
        return None
    raw = value.strip()
    if not raw:
        raise ValueError("--from requires a non-empty sender id")
    if ":" in raw:
        platform, _, sid = raw.partition(":")
        platform, sid = platform.strip(), sid.strip()
    else:
        platform, sid = None, raw
    if not sid:
        raise ValueError("--from requires a non-empty sender id "
                         "(got %r)" % value)
    for part in (platform, sid):
        if part and any(ch.isspace() for ch in part):
            raise ValueError("--from must not contain whitespace: %r"
                             % value)
    return {"platform": platform or None, "id": sid}


def _with_envelope(message, me, raw=False):
    """AI 会话调用时前置单行回邮信封；人类终端保持原始正文。"""
    if raw or not me or not me.get("id"):
        return message
    platform = me.get("platform")
    sender = "%s:%s" % (platform, me["id"]) if platform else me["id"]
    header = '[hcb from=%s reply="hcb send %s \\"...\\""]' % (sender, me["id"])
    return header + "\n" + message


def _resolve_message(positional, use_stdin=False, message_file=None):
    """位置参数 / --stdin / --message-file 三选一，返回去 BOM 的正文。

    --message-file - 等价于 --stdin；空输入或互斥冲突抛 ValueError。
    """
    given = sum([1 if positional is not None else 0,
                 1 if use_stdin else 0,
                 1 if message_file else 0])
    if given == 0:
        raise ValueError("missing message; pass text, --stdin or "
                         "--message-file")
    if given > 1:
        raise ValueError("pass only one of: message text, --stdin, "
                         "--message-file")
    if positional is not None:
        if not positional.strip():
            raise ValueError("message is empty")
        return positional
    if message_file and message_file != "-":
        with open(message_file, "rb") as fh:
            raw = fh.read()
    else:
        raw = sys.stdin.buffer.read()
    text = raw.decode("utf-8-sig")
    if not text.strip():
        raise ValueError("message is empty")
    return text


def do_receive(participant, wait, cwd):
    if participant is None:
        cwd = cwd or os.getcwd()
        single = _resolve_own_participant(cwd)
        if single:
            participant = single[0]["participant"]
        else:
            lines = ["no unique ACC identity for cwd %s; pass a participant "
                     "from 'hcb list'. open candidates:" % cwd]
            candidates = _inbox_candidates(cwd)
            for r in candidates:
                lines.append("  %-24s harness=%-12s root=%s" % (
                    r["participant"], r.get("harness") or "-",
                    str(r.get("checkoutRoot") or "-")[:60]))
                lines.append("    try: hcb inbox %s --cwd \"%s\"" % (
                    r["participant"], r.get("checkoutRoot") or "<project dir>"))
            rows = [{"participant": r["participant"],
                     "harness": r.get("harness"),
                     "checkoutRoot": r.get("checkoutRoot")}
                    for r in candidates]
            out("receive", "failed", ok=False,
                detail="\n".join(lines), candidates=rows)
            return 2
    if cwd is None:
        # participant -> 工作区反查（会话记录的 checkoutRoot），无需模型给 --cwd
        cwd = _attach_cwd(participant=participant)
    cred, err = _attach(participant, cwd)
    if err:
        out("receive", "failed", ok=False, detail=err, participant=participant)
        return 2
    sess, gen = cred
    try:
        p = _acc(["inbox", "--session", sess, "--generation", gen,
                  "--wait", str(wait)],
                 cwd=cwd, timeout=max(60, wait + 30))
    except Exception as exc:
        out("receive", "failed", ok=False, detail=f"inbox spawn failed: {exc}",
            participant=participant)
        return 2
    text = p.stdout.decode("utf-8", errors="replace")
    if p.returncode != 0:
        out("receive", "failed", ok=False, detail=text.strip()[:400],
            participant=participant)
        return 2
    msgs = []
    parsed = None
    # inbox 输出 = JSON + 尾部人类可读行；raw_decode 取首个完整 JSON 值
    try:
        parsed, _end = json.JSONDecoder().raw_decode(text)
    except Exception:
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = None
    if isinstance(parsed, dict) or isinstance(parsed, list):
        items = parsed.get("items") if isinstance(parsed, dict) else parsed
        for m in (items or []):
            mm = m.get("message", m) if isinstance(m, dict) else {}
            msgs.append({k: mm.get(k) for k in
                         ("messageId", "fromParticipantId", "subject", "body",
                          "sentAt", "bodyBytes") if mm.get(k) is not None})
    out("receive", "received", count=len(msgs), messages=msgs,
        participant=participant, workspace=str(cwd) if cwd else None,
        raw=None if msgs else text.strip()[:600])
    return 0


def _parse_reply_args(first, second, third):
    """位置参数个数决定语法，不靠 message_ 前缀猜测：
    3 个 -> 旧语法 <participant> <messageId> <body>；
    2 个 -> 新语法 <messageId> <body>。"""
    if third is not None:
        return {"participant": first, "message_id": second, "body": third}
    return {"participant": None, "message_id": first, "body": second}


def do_reply(first, second, third, cwd):
    """新语法: reply <messageId> <body>；旧语法: reply <participant> <messageId> <body>。
    messageId 反查 = 本地 ACC 事件中的 message.recorded（确定性）。"""
    parsed = _parse_reply_args(first, second, third)
    participant = parsed["participant"]
    message_id = parsed["message_id"]
    body = parsed["body"]
    if not message_id or not body:
        out("reply", "failed", ok=False,
            detail="usage: hcb reply <messageId> \"回复\"  |  "
                   "reply <participant> <messageId> \"回复\"")
        return 2
    hit = None
    if participant is None:
        hit = _lookup_message(message_id)
        if not hit:
            out("reply", "failed", ok=False, target=message_id,
                detail="messageId not found in local ACC events; "
                       "pass participant explicitly")
            return 2
        rcpts = hit["recipients"]
        if len(rcpts) == 1:
            participant = rcpts[0]
        else:
            out("reply", "failed", ok=False, target=message_id,
                detail="ambiguous recipients %s; pass participant explicitly"
                       % rcpts, workspaceId=hit["workspaceId"])
            return 2
    if cwd is None:
        # 新旧语法一致：优先消息所在 workspace 的 checkoutRoot
        # （attach 派生必须与之一致）
        if hit is None:
            hit = _lookup_message(message_id)
        cwd = _attach_cwd(participant=participant,
                          workspace_id=(hit or {}).get("workspaceId"))
    cred, err = _attach(participant, cwd)
    if err:
        out("reply", "failed", ok=False, detail=err, participant=participant)
        return 2
    sess, gen = cred
    try:
        p = _acc(["reply", "--message", message_id, "--body", body,
                  "--session", sess, "--generation", gen],
                 cwd=cwd)
    except Exception as exc:
        out("reply", "failed", ok=False, detail=f"reply spawn failed: {exc}")
        return 2
    text = p.stdout.decode("utf-8", errors="replace")
    if p.returncode != 0:
        out("reply", "failed", ok=False,
            detail=(text.strip() or p.stderr.decode("utf-8", errors="replace").strip())[:400])
        return 2
    out("reply", "sent", detail=text.strip()[:400] or None,
        participant=participant, inReplyTo=message_id)
    return 0


# ---------------------------------------------------------------- 房间总线

def _load_native_room():
    """加载 native/room.py 模块（连字符目录名不能直接 import）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "native_room", os.path.join(HERE, "native", "room.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_native_room_ui():
    """加载 native/room_ui.py 模块（独立群聊窗口服务）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "native_room_ui", os.path.join(HERE, "native", "room_ui.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _room_fail(reason, **detail):
    payload = {"ok": False, "action": "room", "status": "failed",
               "detail": dict(reason=reason, **detail)}
    print(json.dumps(payload, ensure_ascii=False))
    return 2


def _room_ok(status, **extra):
    payload = {"ok": status != "failed", "action": "room", "status": status}
    payload.update(extra)
    print(json.dumps(payload, ensure_ascii=False))
    return 0


def _room_resolve_member(value):
    """'<platform>:<id>[ @<role> ]' 或裸 '<id>' -> {key, platform, id[, role]}。"""
    raw = (value or "").strip()
    if not raw:
        raise ValueError("empty member id")
    role = None
    if "@" in raw:
        base, _, role_part = raw.rpartition("@")
        base = base.strip()
        role_part = role_part.strip()
        if not base:
            raise ValueError("member %r has no id" % (value,))
        if not role_part:
            raise ValueError("member %r has an empty role" % (value,))
        if len(role_part) > 40:
            raise ValueError("role too long (max 40 chars)")
        raw = base
        role = role_part
    if ":" in raw:
        platform, _, sid = raw.partition(":")
        platform, sid = platform.strip(), sid.strip()
        if not sid:
            raise ValueError("member %r has no id" % (value,))
        spec = {"key": "%s:%s" % (platform, sid), "platform": platform,
                "id": sid}
        if role:
            spec["role"] = role
        return spec
    res = resolve_target(raw)
    if res.get("ok"):
        spec = {"key": "%s:%s" % (res["platform"], res["id"]),
                "platform": res["platform"], "id": res["id"]}
    else:
        spec = {"key": raw, "platform": None, "id": raw}
    if role:
        spec["role"] = role
    return spec


def _room_members(values):
    """成员列表：逗号分隔或多个位置参数。"""
    out = []
    for value in values or []:
        for part in str(value).split(","):
            part = part.strip()
            if part:
                out.append(_room_resolve_member(part))
    return out


def _room_self_member():
    me = detect_self()
    if not me or not me.get("id"):
        return None
    platform = me.get("platform")
    return {"key": "%s:%s" % (platform, me["id"]) if platform else me["id"],
            "platform": platform, "id": me["id"]}


def _harness_verdict(platform, sid, body, resume=False):
    """调用 native-harnesses 的投递裁决（失败时给出结构化原因）。"""
    try:
        mod = _load_native_harnesses()
    except Exception as exc:
        return {"status": "failed", "channel": platform,
                "detail": {"reason": "harness_module_unavailable",
                           "error": str(exc)}}
    try:
        return mod.send_extra_harness(platform, sid, body, resume=resume)
    except Exception as exc:
        return {"status": "failed", "channel": platform,
                "detail": {"reason": "harness_send_failed", "error": str(exc)}}


def _delivery_from_verdict(verdict):
    status = verdict.get("status") or "failed"
    delivery = {"sent": "sent", "queued": "queued", "failed": "failed",
                "unknown": "unknown"}.get(status, "failed")
    entry = {"delivery": delivery, "channel": verdict.get("channel")}
    if verdict.get("detail"):
        entry["detail"] = verdict["detail"]
    return entry


def _room_run_child(cmd, body, timeout=120):
    """跑一次既有投递通道并解析其裁决 JSON（agy / claude / codex）。"""
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout,
                           input=(body or "").encode("utf-8"),
                           creationflags=CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return {"status": "unknown", "channel": None,
                "detail": {"reason": "room_push_timeout"}}
    except OSError as exc:
        return {"status": "failed", "channel": None,
                "detail": {"reason": "room_push_spawn_failed",
                           "error": str(exc)}}
    text = p.stdout.decode("utf-8", errors="replace").strip()
    try:
        payload = json.loads(text)
    except Exception:
        payload = None
    if isinstance(payload, dict):
        return {"status": payload.get("status") or "failed",
                "channel": payload.get("channel"),
                "detail": payload.get("detail")}
    return {"status": "failed", "channel": None,
            "detail": {"reason": "room_push_invalid_output"}}


def _room_pusher(member, payload):
    """扇出回调：优先实时通道，只有显式授权才允许冷启动。

    返回 {"delivery": "sent"|"queued"|"failed"|"unknown"|"stored_for_pull",
          "channel": ..., "detail": {...}}。
    """
    platform = member.get("platform")
    sid = member.get("id")
    body = payload.get("body") or ""
    resume = bool(payload.get("resume"))
    if not platform or not sid:
        return {"delivery": "stored_for_pull"}
    if platform in ("pi", "minimax"):
        return {"delivery": "stored_for_pull",
                "detail": {"reason": "%s_pull_only" % platform}}
    if platform in ("workbuddy", "dsh", "zcode", "opencode"):
        if not resume:
            return {"delivery": "stored_for_pull",
                    "detail": {"reason": "%s_requires_resume" % platform}}
        return _delivery_from_verdict(
            _harness_verdict(platform, sid, body, resume=True))
    if platform == "stepcode":
        return _delivery_from_verdict(_harness_verdict(platform, sid, body))
    if platform == "claude":
        matches = _claude_matches(sid)
        unloaded = bool(matches and matches[0].get("unloaded"))
        if unloaded and not resume:
            return {"delivery": "stored_for_pull",
                    "detail": {"reason": "claude_session_unloaded"}}
        cmd = [sys.executable, os.path.join(HERE, "native", "native-claude.py")]
        if unloaded and resume:
            cmd.append("--resume")
        cmd += ["--stdin", "--", sid]
        return _delivery_from_verdict(_room_run_child(cmd, body))
    if platform == "agy":
        cmd = [sys.executable, os.path.join(HERE, "native", "native-send.py"),
               "--agy", sid, "--stdin"]
        return _delivery_from_verdict(_room_run_child(cmd, body))
    if platform == "codex":
        cmd = [sys.executable, os.path.join(HERE, "native", "native-send.py"),
               "--codex", sid, "--stdin"]
        result = _room_run_child(cmd, body)
        detail = result.get("detail")
        if (not resume and result.get("status") == "failed"
                and isinstance(detail, dict)
                and detail.get("reason") == "daemon_unreachable"):
            return {"delivery": "stored_for_pull",
                    "channel": result.get("channel"), "detail": detail}
        if (resume and result.get("status") == "failed" and isinstance(detail, dict)
                and detail.get("reason") in ("daemon_unreachable", "no root codex session",
                                             "daemon does not know this thread")):
            resume_cmd = cmd[:2] + ["--codex-resume", sid, "--stdin"]
            model = str(member.get("model") or "").strip()
            if model:
                resume_cmd += ["--codex-model", model]
            effort = str(member.get("reasoningEffort") or "").strip()
            if effort:
                resume_cmd += ["--codex-reasoning-effort", effort]
            result = _room_run_child(resume_cmd, body, timeout=330)
        return _delivery_from_verdict(result)
    return {"delivery": "stored_for_pull",
            "detail": {"reason": "no_live_channel", "platform": platform}}


def do_room(args):
    """第五动词 hcb room（别名 group）：多智能体房间总线。"""
    try:
        room_mod = _load_native_room()
    except Exception as exc:
        return _room_fail("room_module_unavailable", error=str(exc))
    cmd = getattr(args, "room_cmd", None)
    room_name = getattr(args, "room", None)
    if room_name is not None:
        try:
            room_mod.validate_room_name(room_name)
        except room_mod.RoomError as exc:
            return _room_fail("invalid_room_name", error=str(exc))
    try:
        if cmd == "create":
            return _room_create(room_mod, args)
        if cmd == "join":
            return _room_join(room_mod, args)
        if cmd == "role":
            return _room_role(room_mod, args)
        if cmd == "leave":
            return _room_leave(room_mod, args)
        if cmd == "list":
            return _room_list(room_mod, args)
        if cmd == "info":
            return _room_info(room_mod, args)
        if cmd == "send":
            return _room_send(room_mod, args)
        if cmd == "inbox":
            return _room_inbox(room_mod, args)
        if cmd == "history":
            return _room_history(room_mod, args)
        if cmd in ("ui", "view", "window"):
            return _room_ui(room_mod, args)
    except room_mod.RoomError as exc:
        return _room_fail("room_error", error=str(exc))
    except ValueError as exc:
        return _room_fail("invalid_argument", error=str(exc))
    return _room_fail("unknown_room_command", command=cmd)


def _room_create(room_mod, args):
    members = _room_members([args.members] if args.members else [])
    meta = room_mod.create_room(args.room, topic=args.topic, members=members,
                                max_hops=args.max_hops)
    return _room_ok("created", room=meta["room"], topic=meta.get("topic"),
                    maxHops=meta.get("maxHops"),
                    members=[m.get("key") for m in meta.get("members") or []],
                    detail={"created": bool(meta.get("created"))})


def _room_join(room_mod, args):
    members = _room_members(args.member)
    if not members:
        me = _room_self_member()
        if not me:
            return _room_fail("self_identity_unknown",
                              hint="pass an explicit member id, e.g. "
                                   "'hcb room join demo claude:<id>'")
        members = [me]
    role = getattr(args, "role", None)
    if role is not None:
        role = room_mod.validate_role(role)
        for member in members:
            member["role"] = role
    meta = room_mod.join_room(args.room, members, push=not args.no_push)
    return _room_ok("joined", room=meta["room"],
                    members=[m.get("key") for m in meta.get("members") or []],
                    detail={"joined": [m.get("key") for m in members],
                            "push": not args.no_push})


def _room_role(room_mod, args):
    spec = _room_resolve_member(args.member)
    member = room_mod.set_member_role(args.room, spec["key"], args.role)
    meta = room_mod.read_meta(args.room) or {}
    return _room_ok("updated", room=args.room, member=spec["key"],
                    role=member.get("role"),
                    members=[m.get("key") for m in meta.get("members") or []],
                    detail={"role": member.get("role"),
                            "member": spec["key"]})


def _room_leave(room_mod, args):
    members = _room_members(args.member)
    if not members:
        me = _room_self_member()
        if not me:
            return _room_fail("self_identity_unknown",
                              hint="pass an explicit member id")
        members = [me]
    res = room_mod.leave_room(args.room, members)
    meta = res["meta"]
    return _room_ok("left", room=meta["room"],
                    members=[m.get("key") for m in meta.get("members") or []],
                    detail={"removed": res["removed"],
                            "left": [m.get("key") for m in members]})


def _room_list(room_mod, args):
    rooms = room_mod.list_rooms()
    if args.json:
        return _room_ok("received", rooms=rooms,
                        detail={"count": len(rooms)})
    lines = ["%-20s %-8s %-8s %s" % ("room", "members", "seq", "topic")]
    for item in rooms:
        lines.append("%-20s %-8d %-8d %s"
                     % (item["room"], item["members"], item["lastSeq"],
                        item.get("topic") or ""))
    print("\n".join(lines))
    return 0


def _room_info(room_mod, args):
    info = room_mod.room_info(args.room)
    meta = info["meta"]
    return _room_ok("received", room=meta["room"], topic=meta.get("topic"),
                    maxHops=meta.get("maxHops"),
                    members=meta.get("members") or [],
                    cursors=info["cursors"], lastSeq=info["lastSeq"],
                    detail={"members": len(meta.get("members") or [])})


def _room_send(room_mod, args):
    try:
        body = _resolve_message(getattr(args, "message", None),
                                bool(getattr(args, "stdin", False)),
                                getattr(args, "message_file", None))
    except ValueError as exc:
        return _room_fail("invalid_message", error=str(exc))
    except OSError as exc:
        return _room_fail("message_unreadable", error=str(exc))
    try:
        sender = _parse_from(getattr(args, "from_", None))
    except ValueError as exc:
        return _room_fail("invalid_sender", error=str(exc))
    if sender:
        sender_key = ("%s:%s" % (sender["platform"], sender["id"])
                      if sender["platform"] else sender["id"])
    else:
        me = _room_self_member()
        sender_key = me["key"] if me else "unknown"
    targets = []
    if args.to:
        for value in str(args.to).split(","):
            value = value.strip()
            if value:
                targets.append(_room_resolve_member(value)["key"])
    verdict = room_mod.send_event(args.room, body, sender=sender_key,
                                  to=targets or None,
                                  reply_to=args.reply_to,
                                  idempotency_key=args.idempotency_key,
                                  no_push=args.no_push, resume=args.resume,
                                  pusher=_room_pusher,
                                  role=getattr(args, "role", None),
                                  force_resume=bool(args.resume))
    print(json.dumps(verdict, ensure_ascii=False))
    return {"sent": 0, "queued": 0, "failed": 2, "unknown": 3}.get(
        verdict.get("status"), 2)


def _room_inbox(room_mod, args):
    key = None
    sid = None
    if args.member:
        spec = _room_resolve_member(args.member)
        key, sid = spec["key"], spec["id"]
    else:
        me = _room_self_member()
        if me:
            key, sid = me["key"], me["id"]
    if args.since is None and not key:
        return _room_fail("member_required",
                          hint="pass --member <platform:id> or --since <seq>")
    events, next_seq, cursor = room_mod.inbox_events(
        args.room, key=key, sid=sid, since=args.since, limit=args.limit,
        wait=args.wait, ack=args.ack)
    return _room_ok("received", room=args.room, member=key, messages=events,
                    nextSeq=next_seq, acked=bool(args.ack),
                    detail={"count": len(events), "lastAckSeq": cursor})


def _room_history(room_mod, args):
    events = room_mod.history(args.room, since=args.since, limit=args.limit)
    return _room_ok("received", room=args.room, messages=events,
                    detail={"count": len(events)})


def _room_ui(room_mod, args):
    """启动独立群聊监控台窗口（本机回环 HTTP 服务 + Edge/Chrome app 窗口）。"""
    try:
        ui_mod = _load_native_room_ui()
    except Exception as exc:
        return _room_fail("room_ui_module_unavailable", error=str(exc))
    room_name = getattr(args, "room", None)
    if room_name is not None:
        if room_mod.read_meta(room_name) is None:
            return _room_fail("room_not_found", room=room_name)
    if args.port and not (0 <= int(args.port) <= 65535):
        return _room_fail("invalid_port", port=args.port)
    try:
        ui_mod.serve(room=room_name, host=getattr(args, "host", None)
                     or ui_mod.DEFAULT_HOST, port=int(args.port or 0),
                     open_window=not bool(getattr(args, "no_open", False)),
                     once=bool(getattr(args, "once", False)),
                     pusher=_room_pusher)
    except OSError as exc:
        return _room_fail("room_ui_serve_failed", error=str(exc))
    except KeyboardInterrupt:
        pass
    return 0


class _ExplicitTarget(argparse.Action):
    """记录显式目标旗标（--claude / --zcode / --workbuddy ...）。"""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        setattr(namespace, "_explicit_target", self.dest)


class _HcbParser(argparse.ArgumentParser):
    """支持「显式平台旗标 + 单个位置参数」的 CLI。

    `hcb send --zcode <id> "正文"` 里的位置参数是正文而不是目标——目标已由
    旗标给出；给出两个位置参数时仍是「目标 + 正文」的老语义。"""

    def parse_known_args(self, args=None, namespace=None):
        ns, extras = super().parse_known_args(args, namespace)
        # argparse may leave the optional body after intervening flags unconsumed.
        if (getattr(ns, "_room_send_parser", False) and ns.message is None
                and len(extras) == 1 and not extras[0].startswith("-")):
            ns.message = extras.pop()
        if (getattr(ns, "_explicit_target", None)
                and getattr(ns, "target", None) is not None
                and getattr(ns, "message", None) is None):
            ns.message = ns.target
            ns.target = None
        return ns, extras


def build_parser():
    """构造 CLI 解析器（供 main() 与单测共用）。"""
    ap = _HcbParser(
        prog="hcb", description="HCB 通信: list / send / inbox / reply（"
        "目标自动定位，机械操作已封装）")
    ap.add_argument("-V", "--version", action="version",
                    version="%(prog)s " + __version__,
                    help="输出版本号并退出")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="发现桌面窗口与会话（每行一个）")
    p_list.add_argument("--json", action="store_true", help="输出完整 JSON")
    p_list.add_argument("--probe", action="store_true",
                        help="加 agentapi 逐会话可达性探测（较慢）")
    p_list.add_argument("--fast", action="store_true")  # 兼容旧调用，默认已 fast
    p_list.add_argument("--summary", action="store_true")  # 兼容旧调用，默认摘要
    p_list.add_argument("--json-out", default=None)
    p_list.add_argument("--self", action="store_true", dest="self_only",
                        help="只输出当前会话自身身份（确定性，不猜测）")

    p_send = sub.add_parser("send", help="向指定会话投递（平台按 id 自动判定）")
    p_send.add_argument("target", nargs="?", default=None,
                        help="conversationId 或 threadId（来自 hcb list）")
    g = p_send.add_mutually_exclusive_group()
    g.add_argument("--agy", metavar="CONVERSATION_ID",
                   action=_ExplicitTarget)
    g.add_argument("--codex", metavar="THREAD_ID", action=_ExplicitTarget)
    g.add_argument("--codex-resume", metavar="THREAD_ID", dest="codex_resume",
                   action=_ExplicitTarget)
    g.add_argument("--claude", "--claudecode", metavar="SESSION_ID_OR_PID",
                   dest="claude", action=_ExplicitTarget,
                   help="显式走 Claude 管道通道（一般无需给出，id 自动判定）")
    g.add_argument("--claude-resume", metavar="SESSION_ID", dest="claude_resume",
                   action=_ExplicitTarget,
                   help="唤醒已卸载的 Claude 会话（claude -p --resume 跑一轮）")
    g.add_argument("--workbuddy", metavar="SESSION_ID",
                   action=_ExplicitTarget,
                   help="显式走 WorkBuddy 通道（普通投递需配合 --resume）")
    g.add_argument("--dsh", metavar="SESSION_ID", action=_ExplicitTarget,
                   help="显式走 DSH 通道（普通投递需配合 --resume）")
    g.add_argument("--zcode", metavar="SESSION_ID", action=_ExplicitTarget,
                   help="显式走 ZCode 通道（普通投递需配合 --resume）")
    g.add_argument("--opencode", metavar="SESSION_ID", action=_ExplicitTarget,
                   help="显式走 OpenCode 通道（普通投递需配合 --resume）")
    g.add_argument("--stepcode", metavar="SESSION_ID", action=_ExplicitTarget,
                   help="显式走 StepCode 通道（需显式提供 HCB_STEPCODE_COOKIE）")
    g.add_argument("--pi", "--pi-desktop", metavar="SESSION_ID", dest="pi",
                   action=_ExplicitTarget,
                   help="显式指向 PI-Desktop 会话（仅房间总线可达）")
    g.add_argument("--minimax", "--minmax", "--minmaxcode", metavar="SESSION_ID",
                   dest="minimax", action=_ExplicitTarget,
                   help="显式指向 MiniMax 会话（仅房间总线可达）")
    # --resume 是修饰符而非互斥目标：必须能与任意平台旗标组合
    # （文档写法 `hcb send --zcode <id> "..." --resume`）
    p_send.add_argument("--resume", action="store_true",
                        help="对 target 显式执行冷唤醒（codex / claude / "
                             "七款外部 harness）")
    p_send.add_argument("--title", default="ACC peer message")
    p_send.add_argument("--codex-model", default=None)
    p_send.add_argument("--codex-reasoning-effort", default=None,
                        help="Codex 冷唤醒推理强度（low/medium/high/xhigh/max）")
    p_send.add_argument("--bypass-sandbox", action="store_true")
    p_send.add_argument("--from", dest="from_", default=None,
                        help="回邮信封发件人 <platform:id> 或 <id>")
    p_send.add_argument("--raw", action="store_true",
                        help="不注入回邮信封，投递原始正文")
    p_send.add_argument("--stdin", action="store_true",
                        help="从标准输入读取正文（零转义）")
    p_send.add_argument("--message-file", default=None, metavar="PATH",
                        help="从文件读取正文（- 等价 --stdin）")
    p_send.add_argument("message", nargs="?", default=None)

    p_recv = sub.add_parser("inbox", aliases=["receive"],
                            help="读某身份的 ACC 收件箱（不触发对端）")
    p_recv.add_argument("participant", nargs="?", default=None)
    p_recv.add_argument("--wait", type=int, default=15)
    p_recv.add_argument("--cwd", default=None)

    p_reply = sub.add_parser("reply", help="回复一条已收到的消息（身份自动反查）")
    p_reply.add_argument("first", help="messageId（新语法）或 participant（旧语法）")
    p_reply.add_argument("second", nargs="?", default=None)
    p_reply.add_argument("third", nargs="?", default=None)
    p_reply.add_argument("--cwd", default=None)
    p_reply.add_argument("--stdin", action="store_true",
                         help="从标准输入读取回复正文（零转义）")
    p_reply.add_argument("--message-file", default=None, metavar="PATH",
                         help="从文件读取回复正文（- 等价 --stdin）")

    p_room = sub.add_parser("room", aliases=["group"],
                             help="多智能体房间总线（1:N 广播与 N:N 互聊）")
    rsub = p_room.add_subparsers(dest="room_cmd", required=True)

    p_rc = rsub.add_parser("create", help="创建房间（已存在则更新）")
    p_rc.add_argument("room")
    p_rc.add_argument("--topic", default=None)
    p_rc.add_argument("--members", default=None,
                      help="成员：<platform>:<id>[@角色] 或裸 <id>，逗号分隔")
    p_rc.add_argument("--max-hops", type=int, default=4, dest="max_hops")

    p_rj = rsub.add_parser("join", help="加入房间（省略成员则用自身身份）")
    p_rj.add_argument("room")
    p_rj.add_argument("member", nargs="*")
    p_rj.add_argument("--role", default=None,
                      help="为本次加入的成员设置角色名（如 主控/审查员）")
    p_rj.add_argument("--no-push", action="store_true", dest="no_push",
                      help="纯拉取成员：不接受实时推送")

    p_rr = rsub.add_parser("role", help="设定/修改房间成员的角色名")
    p_rr.add_argument("room")
    p_rr.add_argument("member")
    p_rr.add_argument("role")

    p_rl = rsub.add_parser("leave", help="退出房间")
    p_rl.add_argument("room")
    p_rl.add_argument("member", nargs="*")

    p_rls = rsub.add_parser("list", help="列出所有房间")
    p_rls.add_argument("--json", action="store_true")

    p_ri = rsub.add_parser("info", help="房间成员与游标进度")
    p_ri.add_argument("room")

    p_rs = rsub.add_parser("send", help="向房间广播或定向发送")
    p_rs.set_defaults(_room_send_parser=True)
    p_rs.add_argument("room")
    p_rs.add_argument("message", nargs="?", default=None)
    p_rs.add_argument("--stdin", action="store_true",
                      help="从标准输入读取正文（零转义）")
    p_rs.add_argument("--message-file", default=None, metavar="PATH",
                      help="从文件读取正文（- 等价 --stdin）")
    p_rs.add_argument("--from", dest="from_", default=None,
                      help="发件人 <platform:id> 或 <id>")
    p_rs.add_argument("--to", default=None, help="定向收件人，逗号分隔")
    p_rs.add_argument("--role", default=None,
                      help="本次发言的角色名（写入事件并同步默认角色成员）")
    p_rs.add_argument("--reply-to", dest="reply_to", default=None,
                      help="回复的事件 id（自动递增 hop 并追加 callerChain）")
    p_rs.add_argument("--idempotency-key", dest="idempotency_key",
                      default=None, help="幂等键：重复提交只落一条事件")
    p_rs.add_argument("--no-push", action="store_true", dest="no_push",
                      help="只落盘不推送（全体记为 stored_pull_only）")
    p_rs.add_argument("--resume", action="store_true",
                      help="允许对冷会话执行 resume 唤醒")

    p_rin = rsub.add_parser("inbox", help="读取房间增量消息")
    p_rin.add_argument("room")
    p_rin.add_argument("--member", default=None, help="<platform:id>")
    p_rin.add_argument("--since", type=int, default=None)
    p_rin.add_argument("--limit", type=int, default=50)
    p_rin.add_argument("--wait", type=int, default=0,
                       help="长轮询等待新消息的秒数")
    p_rin.add_argument("--ack", action="store_true",
                       help="读取后推进该成员的 lastAckSeq 游标")

    p_rh = rsub.add_parser("history", help="房间历史回看")
    p_rh.add_argument("room")
    p_rh.add_argument("--since", type=int, default=0)
    p_rh.add_argument("--limit", type=int, default=20)

    p_rui = rsub.add_parser("ui", aliases=["view", "window"],
                             help="启动独立群聊监控台桌面窗口")
    p_rui.add_argument("room", nargs="?", default=None)
    p_rui.add_argument("--port", type=int, default=0,
                       help="监听端口（0=随机空闲端口）")
    p_rui.add_argument("--host", default="127.0.0.1",
                       help="监听地址（默认仅本机回环 127.0.0.1）")
    p_rui.add_argument("--no-open", action="store_true", dest="no_open",
                       help="只启动本地 HTTP 服务，不弹出窗口")
    p_rui.add_argument("--once", action="store_true",
                       help="处理一次请求后退出（自动化测试用）")
    return ap


def main():
    args = build_parser().parse_args()
    if args.cmd == "list":
        sys.exit(do_list(args))
    elif args.cmd == "send":
        sys.exit(do_send(args))
    elif args.cmd in ("inbox", "receive"):
        sys.exit(do_receive(args.participant, args.wait, args.cwd))
    elif args.cmd in ("room", "group"):
        sys.exit(do_room(args))
    elif args.cmd == "reply":
        if args.stdin or args.message_file:
            try:
                body = _resolve_message(None, bool(args.stdin),
                                        args.message_file)
            except (ValueError, OSError) as exc:
                out("reply", "failed", ok=False, detail=str(exc))
                sys.exit(2)
            if args.third is not None:
                out("reply", "failed", ok=False,
                    detail="cannot combine three positional arguments with "
                           "--stdin/--message-file")
                sys.exit(2)
            if args.second is None:
                args.second = body      # 新语法: reply <messageId> --stdin
            else:
                args.third = body       # 旧语法: reply <participant> <mid> --stdin
        sys.exit(do_reply(args.first, args.second, args.third, args.cwd))


if __name__ == "__main__":
    main()
