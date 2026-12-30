# -*- coding: utf-8 -*-
"""traces.py -- 十款 AI 工具的只读执行轨迹提取器。

把各平台本地会话记录标准化为统一的步骤列表（user / assistant / thinking /
tool_call / tool_result / error / system），供 `hcb room ui` 的成员执行透视
面板使用。

安全红线：
- 纯 Python 标准库，零第三方依赖；
- 只读：SQLite 一律 `mode=ro`，OpenCode 只走官方 CLI `session export`；
- 绝不读取任何凭据/密钥文件；绝不触碰机器人私有数据库；
- 所有会话 id 经过白名单校验，杜绝路径穿越；
- 大文件从尾部按块读取，单步正文超出上限时保留头尾并标注截断。
"""
import glob
import gzip
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
import urllib.parse

HOME = os.path.expanduser("~")

AGY_ROOT = os.path.join(HOME, ".gemini", "antigravity", "brain")
CLAUDE_ROOT = os.path.join(HOME, ".claude", "projects")
CODEX_ROOT = os.path.join(HOME, ".codex", "sessions")
WORKBUDDY_ROOTS = (
    os.path.join(HOME, ".workbuddy", "projects"),
    os.path.join(HOME, ".workbuddy-ai", "projects"),
)
ZCODE_DB = os.path.join(HOME, ".zcode", "cli", "db", "db.sqlite")
DSH_ROOT = os.path.join(HOME, ".dsh", "sessions")
MINIMAX_DB = os.path.join(HOME, ".minimax", "v2", "sqlite",
                          "runtime-state.sqlite")
STEPCODE_ROOT = os.path.join(HOME, ".stepcode", "agent", "sessions")
PI_DB = os.path.join(HOME, ".pi-desktop", "pi.sqlite")
OPENCODE_CLI = "opencode-cli"

MAX_CONTENT_CHARS = 16000
DEFAULT_LIMIT = 120
TAIL_BYTES = 8 * 1024 * 1024
OPENCODE_CACHE_TTL = 3.0

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_OPENCODE_CACHE = {}


class TraceError(Exception):
    """轨迹读取错误（非法 id / 不支持的平台）。"""


def _valid_id(sid):
    return (isinstance(sid, str) and bool(_ID_RE.match(sid))
            and ".." not in sid)


def _ts_ms(value):
    """把 epoch 秒/毫秒或 ISO 字符串换算成毫秒时间戳。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        val = float(value)
        if val <= 0:
            return None
        if val < 100000000000:  # 秒级
            val *= 1000.0
        return int(val)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.isdigit():
            return _ts_ms(int(text))
        try:
            cleaned = text.replace("Z", "+00:00")
            import datetime
            dt = datetime.datetime.fromisoformat(cleaned)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return int(dt.timestamp() * 1000)
        except Exception:
            return None
    return None


def _ms_to_iso(ms):
    if ms is None:
        return None
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ms / 1000.0))
    except Exception:
        return None


def _truncate(text, limit=MAX_CONTENT_CHARS):
    text = "" if text is None else str(text)
    if len(text) <= limit:
        return text
    head = int(limit * 0.62)
    tail = limit - head
    omitted = len(text) - head - tail
    marker = "\n[...已截断 %d 字符，共 %d 字符]\n" % (omitted, len(text))
    return text[:head] + marker + text[-tail:] if tail > 0 else text[:head]


def _flatten_text(value):
    """把字符串 / 内容块列表 / dict 压成可读正文。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                if item.get("type") in ("text", "input_text", "output_text",
                                        "reasoning_text", "thinking"):
                    parts.append(str(item.get("text") or item.get("thinking")
                                      or ""))
                elif "text" in item:
                    parts.append(str(item.get("text") or ""))
                elif "content" in item:
                    parts.append(_flatten_text(item.get("content")))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False))
            else:
                parts.append(str(item))
        return "\n".join(p for p in parts if p)
    if isinstance(value, dict):
        if "text" in value:
            return str(value.get("text") or "")
        if "content" in value:
            return _flatten_text(value.get("content"))
        return json.dumps(value, ensure_ascii=False, indent=1)
    return str(value)


def _parse_json_maybe(text):
    if isinstance(text, (dict, list)):
        return text
    if not isinstance(text, str):
        return None
    raw = text.strip()
    if not raw or raw[0] not in "{[":
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def _pretty_args(value):
    if isinstance(value, str):
        parsed = _parse_json_maybe(value)
        if parsed is not None:
            return json.dumps(parsed, ensure_ascii=False, indent=1)
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=1)
    return "" if value is None else str(value)


def _short(text, size=110):
    text = " ".join(str(text or "").split())
    return text if len(text) <= size else text[:size - 1] + "…"


def _strip_quotes(text):
    text = str(text or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


def _summarize_input(name, arguments):
    data = arguments
    if isinstance(arguments, str):
        parsed = _parse_json_maybe(arguments)
        if parsed is not None:
            data = parsed
        else:
            return _short(arguments)
    if isinstance(data, dict):
        for key in ("command", "CommandLine", "cmd", "file_path", "path",
                    "pattern", "query", "url", "skill", "focus", "text",
                    "prompt", "description", "input"):
            if data.get(key):
                val = data.get(key)
                if isinstance(val, list):
                    val = " ".join(str(x) for x in val)
                return _short(_strip_quotes(val))
        for val in data.values():
            if isinstance(val, (str, int, float)) and str(val).strip():
                return _short(_strip_quotes(val))
    elif isinstance(data, list):
        return _short(" ".join(str(x) for x in data))
    return _short(name or "")


def _tool_title(name, arguments):
    summary = _summarize_input(name, arguments)
    name = name or "tool"
    return "%s: %s" % (name, summary) if summary else str(name)


class _Builder(object):
    def __init__(self):
        self.steps = []

    def add(self, kind, title, content="", ts_ms=None, status=None, meta=None):
        entry = {
            "index": len(self.steps) + 1,
            "kind": kind,
            "title": title or kind,
            "content": _truncate(content),
            "ts": _ms_to_iso(ts_ms),
            "tsMs": ts_ms,
            "status": status,
            "meta": dict(meta or {}),
        }
        self.steps.append(entry)
        return entry


def _tail_text(path, max_bytes=TAIL_BYTES):
    """从文件尾部读取（最多 max_bytes），丢弃首行残片。"""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        if size > max_bytes:
            fh.seek(size - max_bytes)
            data = fh.read()
            nl = data.find(b"\n")
            if nl >= 0:
                data = data[nl + 1:]
        else:
            data = fh.read()
    return data.decode("utf-8", errors="replace")


def _iter_jsonl_tail(path, max_bytes=TAIL_BYTES):
    text = _tail_text(path, max_bytes=max_bytes)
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


def _find_under(roots, sid, filename, extra_suffixes=()):
    """在若干根目录下查找精确文件名的会话文件。"""
    if isinstance(roots, str):
        roots = (roots,)
    names = (filename,) + tuple(filename + s for s in extra_suffixes)
    found = []
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                if name in names:
                    found.append(os.path.join(dirpath, name))
    return found


# ------------------------------------------------------------------ agy

def _parse_agy(sid):
    b = _Builder()
    path = os.path.join(AGY_ROOT, sid, ".system_generated", "logs",
                        "transcript.jsonl")
    if not os.path.isfile(path):
        return b, "agy:transcript.jsonl"
    for obj in _iter_jsonl_tail(path):
        otype = obj.get("type")
        ts = _ts_ms(obj.get("created_at"))
        if otype == "USER_INPUT":
            b.add("user", "用户输入", _flatten_text(obj.get("content")),
                  ts)
        elif otype == "PLANNER_RESPONSE":
            model = obj.get("model")
            meta = {"model": model} if model else {}
            thinking = obj.get("thinking")
            if thinking:
                b.add("thinking", "思考（%s）" % (model or "模型"),
                      _flatten_text(thinking), ts, meta=meta)
            for call in obj.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                name = call.get("name") or "tool"
                args = call.get("args") or call.get("arguments") or {}
                b.add("tool_call", _tool_title(name, args), _pretty_args(args),
                      ts, status="ok", meta=dict(meta, tool=name))
            text = obj.get("content") or obj.get("response")
            if text:
                b.add("assistant", "助手回复（%s）" % (model or "模型"),
                      _flatten_text(text), ts, meta=meta)
            if obj.get("error"):
                b.add("error", "模型错误", _flatten_text(obj.get("error")),
                      ts, status="error",
                      meta={"errorCode": obj.get("error_code")})
        elif otype == "GENERIC":
            content = obj.get("content") or ""
            b.add("tool_result", "工具输出", _flatten_text(content), ts,
                  status="ok" if obj.get("status") != "ERROR" else "error")
        elif otype == "ERROR_MESSAGE":
            b.add("error", "错误",
                  _flatten_text(obj.get("error") or obj.get("content")),
                  ts, status="error")
        # SYSTEM_MESSAGE / CHECKPOINT / 其他内部心跳噪音直接忽略
    return b, "agy:transcript.jsonl"


# ------------------------------------------------------------------ claude

def _parse_claude(sid):
    b = _Builder()
    files = _find_under(CLAUDE_ROOT, sid, sid + ".jsonl")
    if not files:
        return b, "claude:jsonl"
    # 同一 sessionId 取最近修改的文件
    path = max(files, key=lambda p: os.path.getmtime(p))
    for obj in _iter_jsonl_tail(path):
        otype = obj.get("type")
        ts = _ts_ms(obj.get("timestamp"))
        if otype not in ("user", "assistant"):
            continue
        msg = obj.get("message") or {}
        model = msg.get("model")
        content = msg.get("content")
        if otype == "user":
            if isinstance(content, str):
                if content.strip():
                    b.add("user", "用户输入", content, ts)
                continue
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "tool_result":
                    is_error = bool(block.get("is_error"))
                    b.add("tool_result",
                          "工具结果%s" % ("（错误）" if is_error else ""),
                          _flatten_text(block.get("content")), ts,
                          status="error" if is_error else "ok",
                          meta={"tool_use_id": block.get("tool_use_id"),
                                "isError": is_error})
                elif btype == "text":
                    text = block.get("text") or ""
                    if text.strip():
                        b.add("user", "用户输入", text, ts)
        else:
            if isinstance(content, str):
                if content.strip():
                    b.add("assistant", "助手回复", content, ts,
                          meta={"model": model} if model else {})
                continue
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                meta = {"model": model} if model else {}
                if btype == "thinking":
                    b.add("thinking", "思考", block.get("thinking") or "",
                          ts, meta=meta)
                elif btype == "redacted_thinking":
                    b.add("thinking", "思考（已脱敏）",
                          "[该思考块被平台标记为 redacted_thinking]",
                          ts, meta=meta)
                elif btype == "tool_use":
                    name = block.get("name") or "tool"
                    inp = block.get("input") or {}
                    b.add("tool_call", _tool_title(name, inp),
                          _pretty_args(inp), ts, status="ok",
                          meta=dict(meta, tool=name,
                                    callId=block.get("id")))
                elif btype == "text":
                    text = block.get("text") or ""
                    if text.strip():
                        b.add("assistant",
                              "助手回复（%s）" % model if model else "助手回复",
                              text, ts, meta=meta)
    return b, "claude:jsonl"


# ------------------------------------------------------------------ workbuddy (WorkBuddy)

def _parse_workbuddy(sid):
    b = _Builder()
    files = _find_under(WORKBUDDY_ROOTS, sid, sid + ".jsonl")
    if not files:
        return b, "workbuddy:jsonl"
    path = max(files, key=lambda p: os.path.getmtime(p))
    for obj in _iter_jsonl_tail(path):
        otype = obj.get("type")
        ts = _ts_ms(obj.get("timestamp"))
        if otype == "reasoning":
            text = _flatten_text(obj.get("content")) or _flatten_text(
                obj.get("rawContent"))
            if text.strip():
                meta = {}
                provider = obj.get("providerData")
                if isinstance(provider, dict) and provider.get("model"):
                    meta["model"] = provider.get("model")
                b.add("thinking", "思考", text, ts, meta=meta)
        elif otype == "function_call":
            name = obj.get("name") or "tool"
            args = obj.get("arguments") or obj.get("input") or {}
            b.add("tool_call", _tool_title(name, args), _pretty_args(args),
                  ts, status="ok",
                  meta={"tool": name, "callId": obj.get("callId")})
        elif otype == "function_call_result":
            name = obj.get("name") or "tool"
            raw_status = str(obj.get("status") or "")
            is_err = raw_status.lower() in ("error", "failed", "failure")
            b.add("tool_result",
                  "工具结果：%s%s" % (name, "（错误）" if is_err else ""),
                  _flatten_text(obj.get("output")), ts,
                  status="error" if is_err else "ok",
                  meta={"tool": name, "callId": obj.get("callId"),
                        "rawStatus": raw_status})
        elif otype == "message":
            role = (obj.get("role") or "").lower()
            if role not in ("user", "assistant"):
                continue
            text = _flatten_text(obj.get("content"))
            if not text.strip():
                continue
            if role == "user":
                b.add("user", "用户输入", text, ts)
            else:
                b.add("assistant", "助手回复", text, ts)
    return b, "workbuddy:jsonl"


# ------------------------------------------------------------------ codex

def _codex_files(sid):
    files = []
    if not os.path.isdir(CODEX_ROOT):
        return files
    for dirpath, _dirs, names in os.walk(CODEX_ROOT):
        for name in names:
            if sid not in name:
                continue
            if name.endswith((".jsonl", ".jsonl.zst", ".jsonl.gz")):
                files.append(os.path.join(dirpath, name))
    files.sort(key=lambda p: (os.path.getmtime(p), p))
    return files


def _iter_codex_file(path, max_bytes=TAIL_BYTES):
    if path.endswith(".gz"):
        try:
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(obj, dict):
                        yield obj
        except Exception:
            return
        return
    if path.endswith(".zst"):
        zstd = shutil.which("zstd")
        if not zstd:
            return
        try:
            proc = subprocess.run([zstd, "-dc", path], capture_output=True,
                                  timeout=60)
        except Exception:
            return
        text = proc.stdout.decode("utf-8", errors="replace")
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
        return
    for obj in _iter_jsonl_tail(path, max_bytes=max_bytes):
        yield obj


def _parse_codex(sid):
    b = _Builder()
    files = _codex_files(sid)
    if not files:
        return b, "codex:rollout"
    hidden = "[Codex 原生加密推理步骤 (encrypted reasoning)]"
    for path in files:
        for obj in _iter_codex_file(path):
            if obj.get("type") != "response_item":
                continue
            payload = obj.get("payload") or {}
            if not isinstance(payload, dict):
                continue
            ptype = payload.get("type")
            ts = _ts_ms(obj.get("timestamp"))
            if ptype == "message":
                role = (payload.get("role") or "").lower()
                if role not in ("user", "assistant"):
                    continue
                text = _flatten_text(payload.get("content"))
                if not text.strip():
                    continue
                if role == "user":
                    b.add("user", "用户输入", text, ts)
                else:
                    b.add("assistant", "助手回复", text, ts)
            elif ptype == "reasoning":
                summary = _flatten_text(payload.get("summary"))
                if summary.strip():
                    b.add("thinking", "思考", summary, ts,
                          meta={"encrypted": bool(
                              payload.get("encrypted_content"))})
                elif payload.get("encrypted_content"):
                    b.add("thinking", "思考（原生加密）", hidden, ts,
                          meta={"encrypted": True})
            elif ptype in ("function_call", "custom_tool_call"):
                name = payload.get("name") or "tool"
                raw = payload.get("arguments")
                if raw is None:
                    raw = payload.get("input")
                content = _pretty_args(raw)
                if ptype == "custom_tool_call" and isinstance(raw, str):
                    match = re.search(r'cmd\s*:\s*("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\')',
                                      raw)
                    if match:
                        summary = "exec: " + _short(
                            _strip_quotes(match.group(1)))
                    else:
                        summary = _tool_title(name, raw)
                else:
                    summary = _tool_title(name, raw)
                b.add("tool_call", summary, content, ts,
                      status=payload.get("status") or "ok",
                      meta={"tool": name, "callId": payload.get("call_id")})
            elif ptype == "local_shell_call":
                action = payload.get("action") or {}
                cmd = action.get("command") if isinstance(action, dict) else action
                b.add("tool_call", _tool_title("shell", {"command": cmd}),
                      _pretty_args(action), ts, status="ok",
                      meta={"tool": "shell",
                            "callId": payload.get("call_id")})
            elif ptype in ("function_call_output", "custom_tool_call_output"):
                output = _flatten_text(payload.get("output"))
                b.add("tool_result", "工具输出", output, ts,
                      status="ok", meta={"callId": payload.get("call_id")})
    return b, "codex:rollout"


# ------------------------------------------------------------------ zcode

def _connect_ro(path):
    if not os.path.isfile(path):
        return None
    uri = "file:" + urllib.parse.quote(path.replace("\\", "/"), safe="/:")
    return sqlite3.connect(uri + "?mode=ro", uri=True)


def _parse_zcode(sid):
    b = _Builder()
    con = _connect_ro(ZCODE_DB)
    if con is None:
        return b, "zcode:sqlite"
    try:
        cur = con.cursor()
        rows = cur.execute(
            "SELECT p.data, m.data, p.time_created FROM part p "
            "LEFT JOIN message m ON p.message_id = m.id "
            "WHERE p.session_id = ? OR m.session_id = ? "
            "ORDER BY p.time_created ASC, p.sequence ASC, p.id ASC",
            (sid, sid)).fetchall()
    except Exception:
        rows = []
    finally:
        try:
            con.close()
        except Exception:
            pass
    for part_raw, msg_raw, created in rows:
        try:
            part = json.loads(part_raw) if isinstance(part_raw, str) else part_raw
        except Exception:
            continue
        if not isinstance(part, dict):
            continue
        role = None
        msg = _parse_json_maybe(msg_raw)
        if isinstance(msg, dict):
            role = (msg.get("role") or "").lower()
        ptype = part.get("type")
        ts = _ts_ms(part.get("time_created")) or _ts_ms(created)
        if isinstance(part.get("time"), dict):
            ts = _ts_ms(part["time"].get("start")) or ts
        if ptype == "reasoning":
            text = _flatten_text(part.get("text") or part.get("content"))
            if text.strip():
                b.add("thinking", "思考", text, ts)
        elif ptype == "text":
            text = _flatten_text(part.get("text"))
            if not text.strip():
                continue
            if role == "user":
                b.add("user", "用户输入", text, ts)
            else:
                b.add("assistant", "助手回复", text, ts)
        elif ptype in ("tool", "tool-invocation", "tool_call", "tool-call"):
            name = (part.get("tool") or part.get("name")
                    or part.get("toolName") or "tool")
            state = part.get("state") or part
            if not isinstance(state, dict):
                state = {}
            inp = state.get("input")
            if inp is None:
                inp = part.get("args") or part.get("arguments") or {}
            status_raw = state.get("status") or part.get("status")
            status = ("error"
                      if str(status_raw).lower() in ("error", "failed")
                      else ("running" if str(status_raw).lower() == "pending"
                            else "ok"))
            call_id = part.get("callID") or part.get("callId") or part.get("id")
            b.add("tool_call", _tool_title(name, inp), _pretty_args(inp), ts,
                  status=status, meta={"tool": name, "callId": call_id})
            output = state.get("output")
            if output is None:
                output = part.get("output")
            if output not in (None, ""):
                out_text = _flatten_text(output)
                b.add("tool_result",
                      "工具输出：%s%s" % (name,
                                    "（错误）" if status == "error" else ""),
                      out_text, ts, status=status,
                      meta={"tool": name, "callId": call_id})
        elif ptype in ("tool_result", "tool-result"):
            name = part.get("name") or part.get("tool") or "tool"
            raw_status = str(part.get("status") or "")
            is_err = raw_status.lower() in ("error", "failed")
            b.add("tool_result", "工具输出：%s" % name,
                  _flatten_text(part.get("output") or part.get("content")),
                  ts, status="error" if is_err else "ok",
                  meta={"tool": name, "callId": part.get("callId")})
    return b, "zcode:sqlite"


# ------------------------------------------------------------------ dsh

def _dsh_files(sid):
    files = []
    if not os.path.isdir(DSH_ROOT):
        return files
    for dirpath, dirs, names in os.walk(DSH_ROOT):
        if sid not in os.path.basename(dirpath) and sid not in dirpath:
            continue
        for name in names:
            if name.startswith("session.") and (
                    name.endswith(".jsonl") or name.endswith(".jsonl.zstd")
                    or name.endswith(".zstd")):
                files.append(os.path.join(dirpath, name))
    files.sort(key=lambda p: (os.path.getmtime(p), p))
    return files


def _dsh_lines(path):
    if path.endswith(".zstd"):
        zstd = shutil.which("zstd")
        if not zstd:
            raise TraceError("需系统 zstd 解压查看完整轨迹")
        proc = subprocess.run([zstd, "-dc", path], capture_output=True,
                              timeout=60)
        if proc.returncode != 0:
            raise TraceError("需系统 zstd 解压查看完整轨迹（解压失败）")
        return proc.stdout.decode("utf-8", errors="replace").splitlines()
    return _tail_text(path).splitlines()


def _parse_dsh(sid):
    b = _Builder()
    files = _dsh_files(sid)
    if not files:
        return b, "dsh:jsonl"
    seen_calls = set()
    for path in files:
        try:
            lines = _dsh_lines(path)
        except TraceError as exc:
            b.add("error", "无法解压 DSH 会话轨迹", str(exc), None,
                  status="error")
            continue
        except Exception as exc:
            b.add("error", "DSH 轨迹读取失败", str(exc), None, status="error")
            continue
        for line in lines:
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
            data = obj.get("data") or {}
            ts = _ts_ms(obj.get("time"))
            if otype == "user/message":
                content = data.get("content")
                if content is None:
                    content = (data.get("message") or {}).get("content")
                text = _flatten_text(content)
                if text.strip():
                    b.add("user", "用户输入", text, ts)
            elif otype == "assistant/message":
                msg = data.get("message") or {}
                blocks = msg.get("content")
                if not isinstance(blocks, list):
                    blocks = [{"type": "text", "text": _flatten_text(blocks)}]
                for block in blocks:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "text":
                        text = block.get("text") or ""
                        if text.strip():
                            b.add("assistant", "助手回复", text, ts)
                    elif btype in ("thinking", "reasoning"):
                        text = _flatten_text(
                            block.get("thinking") or block.get("text")
                            or block.get("reasoning"))
                        if text.strip():
                            b.add("thinking", "思考", text, ts)
                    elif btype in ("tool-call", "tool_call", "toolCall"):
                        call_id = block.get("id") or block.get("callId")
                        if call_id and call_id in seen_calls:
                            continue
                        if call_id:
                            seen_calls.add(call_id)
                        name = block.get("name") or "tool"
                        args = block.get("arguments")
                        if args is None:
                            args = block.get("input") or {}
                        b.add("tool_call", _tool_title(name, args),
                              _pretty_args(args), ts, status="ok",
                              meta={"tool": name, "callId": call_id})
            elif otype == "tool/call":
                call_id = data.get("callId") or data.get("call_id")
                if call_id and call_id in seen_calls:
                    continue
                if call_id:
                    seen_calls.add(call_id)
                name = data.get("name") or "tool"
                args = data.get("arguments") or data.get("input") or {}
                b.add("tool_call", _tool_title(name, args), _pretty_args(args),
                      ts, status="ok", meta={"tool": name, "callId": call_id})
            elif otype == "tool/result":
                msg = data.get("message") or {}
                is_error = bool(msg.get("isError") or data.get("isError"))
                tool = (msg.get("source") or {}).get("kind")
                b.add("tool_result",
                      "工具输出%s" % ("（错误）" if is_error else ""),
                      _flatten_text(msg.get("content")), ts,
                      status="error" if is_error else "ok",
                      meta={"tool": tool,
                            "callId": msg.get("toolCallId")})
            elif otype == "turn/end":
                reason = data.get("reason") or {}
                if isinstance(reason, dict) and reason.get("error"):
                    b.add("error", "回合错误",
                          _flatten_text(reason.get("error")), ts,
                          status="error")
            elif otype == "assistant/attempt":
                for item in data.get("stream") or []:
                    chunk = item.get("chunk") if isinstance(item, dict) else None
                    if not isinstance(chunk, dict):
                        continue
                    ctype = chunk.get("type") or ""
                    if ctype in ("reasoning-delta", "thinking-delta",
                                 "reasoning"):
                        text = chunk.get("delta") or chunk.get("text") or ""
                        if text:
                            b.add("thinking", "思考", text, ts)
    return b, "dsh:jsonl"


# ------------------------------------------------------------------ minimax

def _parse_minimax(sid):
    b = _Builder()
    con = _connect_ro(MINIMAX_DB)
    if con is None:
        return b, "minimax:sqlite"
    try:
        cur = con.cursor()
        rows = cur.execute(
            "SELECT data_json FROM local_runtime_message_rows "
            "WHERE session_id = ? ORDER BY id ASC", (sid,)).fetchall()
    except Exception:
        rows = []
    finally:
        try:
            con.close()
        except Exception:
            pass
    for (raw,) in rows:
        data = _parse_json_maybe(raw)
        if not isinstance(data, dict):
            continue
        role = (data.get("role") or "").lower()
        ts = _ts_ms(data.get("timestamp"))
        thinking = data.get("thinking_content")
        if thinking:
            b.add("thinking", "思考", _flatten_text(thinking), ts)
        content = data.get("msg_content")
        if content:
            text = _flatten_text(content)
            if role == "user":
                b.add("user", "用户输入", text, ts)
            elif role == "assistant":
                b.add("assistant", "助手回复", text, ts)
        calls = data.get("tool_calls") or []
        if isinstance(calls, dict):
            calls = [calls]
        for call in calls:
            if not isinstance(call, dict):
                continue
            name = call.get("tool_name") or call.get("name") or "tool"
            args = call.get("tool_call_args")
            if args is None:
                args = call.get("arguments") or call.get("input") or {}
            call_id = call.get("tool_call_id") or call.get("id")
            status_num = call.get("tool_call_status")
            status = "ok" if status_num in (2, "2", None) else "running"
            b.add("tool_call", _tool_title(name, args), _pretty_args(args),
                  ts, status=status,
                  meta={"tool": name, "callId": call_id})
            result_raw = call.get("tool_call_result_data")
            if result_raw is not None:
                result = _parse_json_maybe(result_raw)
                if isinstance(result, dict):
                    text = _flatten_text(result.get("content"))
                    execution = result.get("details") or {}
                    execution = (execution.get("execution")
                                 if isinstance(execution, dict) else {})
                    exec_status = str((execution or {}).get("status")
                                      or "").lower()
                    is_err = exec_status in ("failed", "error",
                                             "exit_nonzero")
                    if not text:
                        text = json.dumps(result, ensure_ascii=False,
                                          indent=1)
                else:
                    text = _flatten_text(result_raw)
                    is_err = False
                b.add("tool_result",
                      "工具输出：%s%s" % (name, "（错误）" if is_err else ""),
                      text, ts, status="error" if is_err else "ok",
                      meta={"tool": name, "callId": call_id})
        if role == "tool" or data.get("tool_result"):
            raw_result = data.get("tool_result") or content
            if raw_result is not None:
                b.add("tool_result", "工具输出",
                      _flatten_text(raw_result), ts, status="ok")
    return b, "minimax:sqlite"


# ------------------------------------------------------------------ opencode

_NATIVE_HARNESSES = None


def _load_native_harnesses():
    """延迟加载同目录 native-harnesses.py（复用其注册表发现逻辑）。"""
    global _NATIVE_HARNESSES
    if _NATIVE_HARNESSES is None:
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "native-harnesses.py")
        spec = importlib.util.spec_from_file_location(
            "native_harnesses_for_traces", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _NATIVE_HARNESSES = mod
    return _NATIVE_HARNESSES


def _opencode_registry_cli():
    try:
        harnesses = _load_native_harnesses()
        exe = harnesses._opencode_cli()
    except Exception:
        return None
    return exe if isinstance(exe, str) and exe else None


def _find_opencode_cli():
    """解析 OpenCode CLI：显式 mock 覆盖 / which 命中优先，其次问注册表。"""
    cli = OPENCODE_CLI
    if cli and cli != "opencode-cli":
        return cli
    if cli and os.path.isfile(cli):
        return cli
    try:
        found = shutil.which(cli or "opencode-cli")
    except Exception:
        found = None
    if found:
        return found
    registry = _opencode_registry_cli()
    if registry:
        return registry
    return cli or "opencode-cli"


def _opencode_export(sid):
    now = time.time()
    cached = _OPENCODE_CACHE.get(sid)
    if cached and now - cached[0] < OPENCODE_CACHE_TTL:
        return cached[1], cached[2]
    exe = _find_opencode_cli()
    try:
        proc = subprocess.run(
            [exe, "session", "export", sid],
            capture_output=True, timeout=20)
    except FileNotFoundError:
        return None, "OpenCode CLI (opencode-cli) 不可用"
    except Exception as exc:
        return None, "OpenCode CLI 调用失败：%s" % exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        return None, "OpenCode 导出失败：%s" % (err[:200] or "exit %s"
                                                % proc.returncode)
    text = proc.stdout.decode("utf-8", errors="replace")
    parsed = _parse_json_maybe(text)
    if parsed is None:
        return None, "OpenCode 导出内容不是合法 JSON"
    _OPENCODE_CACHE[sid] = (now, parsed, None)
    return parsed, None


def _parse_opencode(sid):
    b = _Builder()
    data, error = _opencode_export(sid)
    if error:
        b.add("error", "OpenCode 轨迹不可用", error, None, status="error")
        return b, "opencode:cli-export"
    messages = None
    if isinstance(data, dict):
        messages = data.get("messages")
        if messages is None and isinstance(data.get("data"), dict):
            messages = data["data"].get("messages")
        if messages is None and isinstance(data.get("session"), dict):
            messages = data["session"].get("messages")
    elif isinstance(data, list):
        messages = data
    if not isinstance(messages, list):
        messages = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        info = msg.get("info") if isinstance(msg.get("info"), dict) else {}
        role = (msg.get("role") or msg.get("type") or info.get("role")
                or "").lower()
        ts = _ts_ms(msg.get("timestamp") or msg.get("time")
                    or info.get("time"))
        if ts is None and isinstance(info.get("time"), dict):
            ts = _ts_ms(info["time"].get("created"))
        parts = msg.get("parts") or msg.get("content")
        if isinstance(parts, str):
            parts = [{"type": "text", "text": parts}]
        if not isinstance(parts, list):
            parts = []
        metadata = msg.get("metadata") or info.get("metadata") or {}
        if not parts:
            for key in ("text", "displayText"):
                val = msg.get(key) or (metadata.get(key)
                                       if isinstance(metadata, dict) else None)
                if val:
                    parts.append({"type": "text", "text": val})
            if not parts and isinstance(metadata, dict):
                disp = metadata.get("displayText")
                if disp:
                    parts.append({"type": "text", "text": disp})
        for part in parts:
            if isinstance(part, str):
                part = {"type": "text", "text": part}
            if not isinstance(part, dict):
                continue
            ptype = part.get("type")
            if ptype == "text":
                text = part.get("text") or ""
                if not text.strip():
                    continue
                if role == "user":
                    b.add("user", "用户输入", text, ts)
                else:
                    b.add("assistant", "助手回复", text, ts)
            elif ptype in ("thinking", "reasoning"):
                text = _flatten_text(part.get("thinking") or part.get("text")
                                     or part.get("reasoning"))
                if text.strip():
                    b.add("thinking", "思考", text, ts)
            elif ptype in ("tool", "tool-invocation", "tool_call",
                           "tool-call"):
                state = part.get("state") if isinstance(
                    part.get("state"), dict) else part
                name = (part.get("tool") or part.get("name")
                        or part.get("toolName") or "tool")
                inp = state.get("input")
                if inp is None:
                    inp = part.get("args") or part.get("arguments") or {}
                status_raw = str(state.get("status") or "").lower()
                status = ("error" if status_raw in ("error", "failed")
                          else ("running" if status_raw == "pending" else "ok"))
                call_id = part.get("callID") or part.get("callId")
                b.add("tool_call", _tool_title(name, inp), _pretty_args(inp),
                      ts, status=status, meta={"tool": name,
                                               "callId": call_id})
                out = state.get("output")
                if out not in (None, ""):
                    b.add("tool_result", "工具输出：%s" % name,
                          _flatten_text(out), ts, status=status,
                          meta={"tool": name, "callId": call_id})
            elif ptype in ("tool_result", "tool-result"):
                name = part.get("tool") or part.get("name") or "tool"
                is_err = str(part.get("status") or "").lower() in (
                    "error", "failed")
                b.add("tool_result", "工具输出：%s" % name,
                      _flatten_text(part.get("output")
                                    or part.get("content")), ts,
                      status="error" if is_err else "ok",
                      meta={"tool": name, "callId": part.get("toolCallId")})
        for call in (msg.get("tool_calls") or msg.get("toolCalls") or []):
            if not isinstance(call, dict):
                continue
            name = (call.get("name") or call.get("tool_name")
                    or (call.get("function") or {}).get("name") or "tool")
            args = (call.get("arguments") or call.get("input")
                    or (call.get("function") or {}).get("arguments") or {})
            b.add("tool_call", _tool_title(name, args), _pretty_args(args),
                  ts, status="ok",
                  meta={"tool": name, "callId": call.get("id")})
    return b, "opencode:cli-export"


# ------------------------------------------------------------------ stepcode

def _stepcode_files(sid):
    files = []
    if not os.path.isdir(STEPCODE_ROOT):
        return files
    for dirpath, _dirs, names in os.walk(STEPCODE_ROOT):
        for name in names:
            if sid in name and name.endswith(".jsonl"):
                files.append(os.path.join(dirpath, name))
    files.sort(key=lambda p: (os.path.getmtime(p), p))
    return files


def _parse_stepcode(sid):
    b = _Builder()
    files = _stepcode_files(sid)
    if not files:
        return b, "stepcode:jsonl"
    for path in files:
        for obj in _iter_jsonl_tail(path):
            if obj.get("type") != "message":
                continue
            msg = obj.get("message") or {}
            role = (msg.get("role") or "").lower()
            ts = _ts_ms(msg.get("timestamp")) or _ts_ms(obj.get("timestamp"))
            content = msg.get("content")
            if isinstance(content, str):
                content = [{"type": "text", "text": content}]
            if not isinstance(content, list):
                continue
            for block in content:
                if isinstance(block, str):
                    block = {"type": "text", "text": block}
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text":
                    text = block.get("text") or ""
                    if not text.strip():
                        continue
                    if role == "user":
                        b.add("user", "用户输入", text, ts)
                    else:
                        b.add("assistant", "助手回复", text, ts)
                elif btype in ("thinking", "reasoning"):
                    text = _flatten_text(block.get("thinking")
                                         or block.get("text")
                                         or block.get("reasoning"))
                    if text.strip():
                        b.add("thinking", "思考", text, ts)
                elif btype in ("toolCall", "tool_use", "tool_call",
                               "tool-call"):
                    name = block.get("name") or block.get("tool") or "tool"
                    args = block.get("arguments")
                    if args is None:
                        args = block.get("input") or {}
                    b.add("tool_call", _tool_title(name, args),
                          _pretty_args(args), ts, status="ok",
                          meta={"tool": name,
                                "callId": block.get("id")
                                or block.get("tool_use_id")})
                elif btype in ("toolResult", "tool_result", "tool-result"):
                    is_err = bool(block.get("is_error")
                                  or block.get("isError"))
                    name = block.get("name") or block.get("tool") or "tool"
                    b.add("tool_result",
                          "工具结果：%s%s" % (name,
                                         "（错误）" if is_err else ""),
                          _flatten_text(block.get("content")
                                        or block.get("output")
                                        or block.get("text")), ts,
                          status="error" if is_err else "ok",
                          meta={"tool": name,
                                "callId": block.get("tool_use_id")
                                or block.get("tool_call_id")})
    return b, "stepcode:jsonl"


# ------------------------------------------------------------------ pi

def _parse_pi(sid):
    b = _Builder()
    con = _connect_ro(PI_DB)
    if con is None:
        return b, "pi:sqlite"
    try:
        cur = con.cursor()
        rows = cur.execute(
            "SELECT seq, role, tool_name, is_error, text, created_at "
            "FROM messages WHERE session_id = ? ORDER BY seq ASC, mid ASC",
            (sid,)).fetchall()
    except Exception:
        rows = []
    finally:
        try:
            con.close()
        except Exception:
            pass
    for _seq, role, tool_name, is_error, text, created in rows:
        role = (role or "").lower()
        ts = _ts_ms(created)
        body = _flatten_text(text) if text is not None else ""
        if role == "user":
            if body.strip():
                b.add("user", "用户输入", body, ts)
        elif role == "assistant":
            if body.strip():
                b.add("assistant", "助手回复", body, ts)
        elif role == "tool":
            name = tool_name or "tool"
            is_err = bool(is_error)
            if body.strip():
                b.add("tool_result",
                      "工具输出：%s%s" % (name, "（错误）" if is_err else ""),
                      body, ts, status="error" if is_err else "ok",
                      meta={"tool": name, "isError": is_err})
            else:
                b.add("tool_call", "%s 调用" % name,
                      "（PI-Desktop 仅保存工具名与状态，未保存参数正文）",
                      ts, status="error" if is_err else "ok",
                      meta={"tool": name, "isError": is_err})
        elif role == "system" and body.strip():
            b.add("system", "系统消息", body, ts)
    return b, "pi:sqlite"


_PARSERS = {
    "agy": _parse_agy,
    "claude": _parse_claude,
    "workbuddy": _parse_workbuddy,
    "codex": _parse_codex,
    "zcode": _parse_zcode,
    "dsh": _parse_dsh,
    "minimax": _parse_minimax,
    "opencode": _parse_opencode,
    "stepcode": _parse_stepcode,
    "pi": _parse_pi,
}

SUPPORTED_PLATFORMS = tuple(sorted(name for name in _PARSERS))


def read_member_trace(platform, sid, limit=DEFAULT_LIMIT, around_ts=None,
                      since_ts=None, until_ts=None):
    """只读提取某成员（platform, sid）最近 limit 步执行轨迹。

    返回 dict：{ok, platform, id, steps, totalSteps, returnedSteps,
    truncated, source, elapsedMs, error?}。since_ts / until_ts / around_ts
    为可选毫秒时间窗：提供时只保留时间窗内的步骤，再取最近 limit 步。
    """
    started = time.time()
    platform = (platform or "").strip().lower()
    sid = (sid or "").strip()
    if platform not in _PARSERS:
        return {"ok": False, "platform": platform, "id": sid, "steps": [],
                "totalSteps": 0, "returnedSteps": 0, "truncated": False,
                "source": None, "elapsedMs": 0,
                "error": "unsupported platform %r" % (platform,)}
    if not _valid_id(sid):
        return {"ok": False, "platform": platform, "id": sid, "steps": [],
                "totalSteps": 0, "returnedSteps": 0, "truncated": False,
                "source": None, "elapsedMs": 0,
                "error": "invalid session id"}
    try:
        limit = int(limit)
    except Exception:
        limit = DEFAULT_LIMIT
    if limit <= 0:
        limit = DEFAULT_LIMIT
    limit = min(limit, 600)
    try:
        builder, source = _PARSERS[platform](sid)
        steps = builder.steps
    except Exception as exc:
        return {"ok": False, "platform": platform, "id": sid, "steps": [],
                "totalSteps": 0, "returnedSteps": 0, "truncated": False,
                "source": None, "elapsedMs": int(
                    (time.time() - started) * 1000),
                "error": "%s trace failed: %s" % (platform, exc)}
    if since_ts is not None or until_ts is not None:
        low = int(since_ts) if since_ts is not None else None
        high = int(until_ts) if until_ts is not None else None
        filtered = []
        for step in steps:
            ts_ms = step.get("tsMs")
            if ts_ms is None:
                continue
            if low is not None and ts_ms < low:
                continue
            if high is not None and ts_ms > high:
                continue
            filtered.append(step)
        steps = filtered
    total = len(steps)
    truncated = total > limit
    if truncated:
        steps = steps[-limit:]
    returned = []
    for idx, step in enumerate(steps, 1):
        item = dict(step)
        item["index"] = idx
        returned.append(item)
    elapsed = int((time.time() - started) * 1000)
    return {
        "ok": True,
        "platform": platform,
        "id": sid,
        "steps": returned,
        "totalSteps": total,
        "returnedSteps": len(returned),
        "truncated": truncated,
        "source": source,
        "elapsedMs": elapsed,
        "aroundTs": around_ts,
    }
