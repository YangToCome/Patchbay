# -*- coding: utf-8 -*-
"""
room.py -- hcb room 多智能体房间总线（存储 / 锁 / 单调 seq / 防环 / 游标）

纯标准库、零守护进程：
- 存储：$HCB_HOME/rooms/<room>/{meta.json, events.jsonl, cursors/, .lock}
- 事件日志 append-only，seq 单调递增；meta / cursor 一律「同目录临时文件 +
  os.replace」原子更新
- 防死循环：hop / callerChain / maxHops + idempotencyKey 幂等去重
- 游标：--ack 推进 lastAckSeq；--wait 轮询增量（Pull 工具的实时对话入口）
- 扇出：事件先落盘（永远持久化成功），再在锁外推送；绝不在持锁期间跑
  外部子进程

安全红线：只读写自己的房间目录，绝不触碰任何智能体的私有数据库或凭据。
"""
import contextlib
import json
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor

HOME = os.path.expanduser("~")

# 房间名白名单：防路径穿越（../evil、绝对路径、盘符等一律拒绝）
ROOM_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SCHEMA = 1
DEFAULT_MAX_HOPS = 4
DEFAULT_LIMIT = 50
HISTORY_LIMIT = 20
POLL_INTERVAL = 0.5
ROLE_MAX_LEN = 40
MODEL_MAX_LEN = 80
TOPIC_MAX_LEN = 500
MIN_MAX_HOPS = 1
MAX_MAX_HOPS = 1000

PERMISSION_PRESETS = {
    "admin": {"accessLevel": "admin", "canSend": True,
              "canMentionAll": True, "allowResume": True},
    "member": {"accessLevel": "member", "canSend": True,
               "canMentionAll": True, "allowResume": False},
    "observer": {"accessLevel": "observer", "canSend": False,
                 "canMentionAll": False, "allowResume": False},
}
DEFAULT_PERMISSIONS = dict(PERMISSION_PRESETS["member"])
PERMISSION_BOOL_KEYS = ("canSend", "canMentionAll", "allowResume")
VALID_REASONING_EFFORTS = ("", "low", "medium", "high", "xhigh", "max")

# 进程内串行化（跨进程由 .lock 文件锁兜底）：保证 seq 严格连续
_WRITE_LOCK = threading.RLock()


class RoomError(Exception):
    """房间相关错误（房间不存在 / 名字非法）。"""


class HopLimitExceeded(Exception):
    """超过 maxHops：事件不落盘，直接拒绝。"""

    def __init__(self, hop, max_hops):
        super().__init__("hop limit exceeded")
        self.hop = hop
        self.max_hops = max_hops


class DuplicateEvent(Exception):
    """幂等键命中已有事件：复用它，不再二次推送。"""

    def __init__(self, event):
        super().__init__("duplicate event")
        self.event = event


class MemberPermissionDenied(Exception):
    """成员权限守卫拒绝落盘（禁言 / 禁止全员广播）。"""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())


def hcb_home():
    """房间根目录（HCB_HOME 可覆盖 ~/.hcb）。"""
    return os.environ.get("HCB_HOME") or os.path.join(HOME, ".hcb")


def rooms_root():
    return os.path.join(hcb_home(), "rooms")


def validate_room_name(name):
    if not isinstance(name, str) or not ROOM_NAME_RE.match(name):
        raise RoomError(
            "invalid room name %r (allowed: letters, digits, dot, dash, "
            "underscore; 1-64 chars; must not start with a separator)"
            % (name,))
    return name


def room_dir(name):
    return os.path.join(rooms_root(), validate_room_name(name))


def safe_member_key(key):
    """<platform>:<id> -> 文件安全名（禁止路径穿越）。"""
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", str(key))
    return cleaned or "_"


def member_key(platform, sid):
    return "%s:%s" % (platform, sid) if platform else str(sid)


def validate_role(role):
    """角色名：非空字符串，去首尾空白，最长 40 字符。"""
    text = str(role if role is not None else "").strip()
    if not text:
        raise RoomError("role must be a non-empty string")
    if len(text) > ROLE_MAX_LEN:
        raise RoomError("role too long (max %d chars)" % ROLE_MAX_LEN)
    return text


def clean_role(role):
    """可选角色：None/空白 -> None；非空时按 validate_role 校验。"""
    if role is None:
        return None
    text = str(role).strip()
    if not text:
        return None
    return validate_role(text)


def validate_model(model):
    """成员模型偏好：None 表示不改；空串表示清空；否则 1..80 可打印字符。"""
    if model is None:
        return None
    if not isinstance(model, str):
        raise RoomError("model must be a string")
    text = model.strip()
    if len(text) > MODEL_MAX_LEN:
        raise RoomError("model too long (max %d chars)" % MODEL_MAX_LEN)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise RoomError("model contains control characters")
    return text


def validate_reasoning_effort(value):
    """成员推理强度：None 表示不改；空串清空；否则必须在白名单内。"""
    if value is None:
        return None
    if not isinstance(value, str):
        raise RoomError("reasoningEffort must be a string")
    if value not in VALID_REASONING_EFFORTS:
        raise RoomError("reasoningEffort must be one of: %s" % ", ".join(
            repr(item) for item in VALID_REASONING_EFFORTS))
    return value


def validate_avatar(value, room_name=None):
    """Only store an empty value or this room's local avatar route."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise RoomError("avatar must be a string")
    if value == "":
        return ""
    if len(value) > 256 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise RoomError("invalid avatar url")
    prefix = "/api/rooms/"
    if not value.startswith(prefix):
        raise RoomError("invalid avatar url")
    room_part, sep, rest = value[len(prefix):].partition("/avatars/")
    if not sep or not room_part or (room_name is not None and room_part != room_name):
        raise RoomError("invalid avatar url")
    filename, sep, version = rest.partition("?v=")
    if (not sep or not version.isdigit() or len(version) > 20
            or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,128}[.](png|jpg|webp|gif)", filename)):
        raise RoomError("invalid avatar url")
    return value


def validate_topic(topic):
    if topic is None:
        return None
    if not isinstance(topic, str):
        raise RoomError("topic must be a string")
    if len(topic) > TOPIC_MAX_LEN:
        raise RoomError("topic too long (max %d chars)" % TOPIC_MAX_LEN)
    return topic


def validate_max_hops(value):
    if value is None:
        return None
    if isinstance(value, bool):
        raise RoomError("maxHops must be an integer")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
    else:
        raise RoomError("maxHops must be an integer")
    if number < MIN_MAX_HOPS or number > MAX_MAX_HOPS:
        raise RoomError("maxHops must be between %d and %d"
                        % (MIN_MAX_HOPS, MAX_MAX_HOPS))
    return number


def normalize_permissions(raw, base=None):
    """校验并补全权限结构；accessLevel 预设可被显式布尔开关覆盖。"""
    out = dict(DEFAULT_PERMISSIONS)
    if isinstance(base, dict):
        level = base.get("accessLevel")
        if isinstance(level, str) and level.strip().lower() in PERMISSION_PRESETS:
            out = dict(PERMISSION_PRESETS[level.strip().lower()])
        for key in PERMISSION_BOOL_KEYS:
            if isinstance(base.get(key), bool):
                out[key] = base[key]
    if raw is None:
        return out
    if not isinstance(raw, dict):
        raise RoomError("permissions must be an object")
    if "accessLevel" in raw:
        level = raw.get("accessLevel")
        if not isinstance(level, str):
            raise RoomError("accessLevel must be a string")
        level = level.strip().lower()
        if level not in PERMISSION_PRESETS:
            raise RoomError("invalid accessLevel %r" % (raw.get("accessLevel"),))
        out = dict(PERMISSION_PRESETS[level])
    for key in PERMISSION_BOOL_KEYS:
        if key in raw:
            if not isinstance(raw[key], bool):
                raise RoomError("permissions.%s must be a boolean" % key)
            out[key] = raw[key]
    return out


def member_permissions(member):
    """读取成员权限（向后兼容缺失 permissions 的旧数据）。"""
    raw = member.get("permissions") if isinstance(member, dict) else None
    return normalize_permissions(raw if isinstance(raw, dict) else None)


# ------------------------------------------------------------------ 文件锁

@contextlib.contextmanager
def room_lock(name):
    """短生命周期文件锁：msvcrt.locking（POSIX 回退 fcntl.flock）。

    只在「追加 events.jsonl / 修改 meta.json」的毫秒级窗口持有；
    任何外部进程调用都必须发生在锁外。
    """
    directory = room_dir(name)
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, ".lock")
    handle = open(path, "a+b")
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        except OSError:
            pass  # 锁不可用时降级为无锁，绝不因此丢掉投递
        yield handle
    finally:
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()


# ------------------------------------------------------------------ meta

def default_meta(name):
    return {"schema": SCHEMA, "room": name, "topic": "",
            "createdAt": now_iso(), "updatedAt": now_iso(),
            "maxHops": DEFAULT_MAX_HOPS, "members": []}


def read_meta(name):
    path = os.path.join(room_dir(name), "meta.json")
    try:
        with open(path, encoding="utf-8") as fh:
            meta = json.load(fh)
    except FileNotFoundError:
        return None
    except Exception:
        return None
    if not isinstance(meta, dict):
        return None
    meta.setdefault("members", [])
    meta.setdefault("maxHops", DEFAULT_MAX_HOPS)
    for member in meta.get("members") or []:
        if not isinstance(member, dict):
            continue
        if not isinstance(member.get("permissions"), dict):
            member["permissions"] = dict(DEFAULT_PERMISSIONS)
        if "model" not in member:
            member["model"] = ""
    return meta


def write_meta(name, meta):
    directory = room_dir(name)
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "meta.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def add_member(meta, platform, sid, push=True, role=None, model=None,
               permissions=None):
    """幂等加入成员（按 key 去重）。

    role 为 None/空白时：新成员落默认 "member"，已存在成员保留既有自定义
    角色，绝不被重入冲掉。model / permissions 仅在显式传入时覆盖。
    """
    key = member_key(platform, sid)
    members = meta.setdefault("members", [])
    cleaned = clean_role(role)
    if cleaned and cleaned.lower() in ROLE_RESET_ALIASES:
        cleaned = "member"
    model_value = validate_model(model) if model is not None else None
    perms_value = (normalize_permissions(permissions)
                   if permissions is not None else None)
    for m in members:
        if m.get("key") == key:
            m["push"] = bool(push)
            m["platform"] = platform
            m["id"] = sid
            if cleaned:
                m["role"] = cleaned
            elif not m.get("role"):
                m["role"] = "member"
            if model_value is not None:
                m["model"] = model_value
            if perms_value is not None:
                m["permissions"] = dict(perms_value)
            return m
    entry = {"key": key, "platform": platform, "id": sid,
             "role": cleaned or "member",
             "model": model_value or "",
             "push": bool(push),
             "permissions": dict(perms_value or DEFAULT_PERMISSIONS),
             "joinedAt": now_iso()}
    members.append(entry)
    return entry


ROLE_RESET_ALIASES = ("member", "auto", "default")


def set_member_role(name, key, role):
    """原子更新 room meta.json 中指定成员的 role 字段，返回更新后的成员。

    role 为 "member" / "auto" / "default"（忽略大小写）时恢复默认推断角色。
    """
    return set_member_config(name, key, role=role)


def set_member_config(name, key, role=None, model=None, push=None,
                      permissions=None, reasoning_effort=None, avatar=None):
    """原子更新成员的 role / model / reasoningEffort / avatar / push / permissions。

    参数为 None 表示保持原值；model 为空串时清空回自动探测；
    reasoning_effort 为空串时清空恢复默认/自动；avatar 为空串时恢复平台 Logo。
    """
    validate_room_name(name)
    cleaned_role = None
    if role is not None:
        cleaned_role = validate_role(role)
        if cleaned_role.lower() in ROLE_RESET_ALIASES:
            cleaned_role = "member"
    model_value = validate_model(model) if model is not None else None
    effort_value = (validate_reasoning_effort(reasoning_effort)
                    if reasoning_effort is not None else None)
    avatar_value = (validate_avatar(avatar, room_name=name)
                    if avatar is not None else None)
    if push is not None and not isinstance(push, bool):
        raise RoomError("push must be a boolean")
    with _WRITE_LOCK:
        with room_lock(name):
            meta = read_meta(name)
            if meta is None:
                raise RoomError("room %r does not exist" % (name,))
            target = None
            for m in meta.get("members") or []:
                if m.get("key") == key:
                    target = m
                    break
            if target is None:
                raise RoomError("member %r is not in room %r"
                                % (key, name))
            if cleaned_role is not None:
                target["role"] = cleaned_role
            if model_value is not None:
                target["model"] = model_value
            if effort_value is not None:
                target["reasoningEffort"] = effort_value
            if avatar_value is not None:
                target["avatar"] = avatar_value
            if push is not None:
                target["push"] = push
            if permissions is not None:
                target["permissions"] = normalize_permissions(
                    permissions, base=target.get("permissions"))
            meta["updatedAt"] = now_iso()
            write_meta(name, meta)
            return target


def update_room(name, topic=None, max_hops=None):
    """原子更新房间 topic / maxHops，返回更新后的 meta。"""
    validate_room_name(name)
    topic_value = validate_topic(topic)
    hops_value = validate_max_hops(max_hops)
    with _WRITE_LOCK:
        with room_lock(name):
            meta = read_meta(name)
            if meta is None:
                raise RoomError("room %r does not exist" % (name,))
            if topic_value is not None:
                meta["topic"] = topic_value
            if hops_value is not None:
                meta["maxHops"] = hops_value
            meta["updatedAt"] = now_iso()
            write_meta(name, meta)
            return meta


def delete_room(name):
    """删除一个合法命名的房间目录（严格白名单，仅限 rooms_root 直系子目录）。"""
    validate_room_name(name)
    root = rooms_root()
    directory = room_dir(name)
    if os.path.dirname(directory) != root:
        raise RoomError("refusing to delete outside rooms root: %r" % (name,))
    with _WRITE_LOCK:
        if not os.path.isdir(directory) or os.path.islink(directory):
            raise RoomError("room %r does not exist" % (name,))
        shutil.rmtree(directory)
    return {"room": name, "deleted": True}


def remove_member(meta, key):
    members = meta.setdefault("members", [])
    before = len(members)
    meta["members"] = [m for m in members if m.get("key") != key]
    return before - len(meta["members"])


# ------------------------------------------------------------------ 事件

def events_path(name):
    return os.path.join(room_dir(name), "events.jsonl")


def receipts_path(name):
    return os.path.join(room_dir(name), "receipts.jsonl")


def append_receipt(name, seq, event_id, deliveries, ts=None):
    """把一次扇出的投递回执持久化到 receipts.jsonl（不改动 events.jsonl）。"""
    record = {"seq": seq, "eventId": event_id, "ts": ts or now_iso(),
              "deliveries": deliveries or []}
    path = receipts_path(name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _WRITE_LOCK:
        with room_lock(name):
            with open(path, "a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
    return record


def read_receipt_log(name):
    """回执日志：返回 (按 eventId 的最新回执, 按追加顺序的原始记录列表)。

    原始记录列表的序号（从 0 起）充当回执版本游标：前端轮询带上上次
    看到的总条数，只取之后追加的记录，避免依赖毫秒时间戳比较。
    """
    path = receipts_path(name)
    records = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if isinstance(rec, dict) and rec.get("eventId"):
                    records.append(rec)
    except FileNotFoundError:
        return {}, []
    except Exception:
        pass
    latest = {}
    for rec in records:
        latest[rec["eventId"]] = rec
    return latest, records


def read_receipts(name):
    """按 eventId 索引 receipts.jsonl；同一事件后写覆盖先写。"""
    return read_receipt_log(name)[0]


def history_with_receipts(name, since=0, limit=None):
    """事件历史 + 按 eventId 关联合并的 deliveries 投递回执。"""
    validate_room_name(name)
    events = [e for e in read_events(name)
              if int(e.get("seq") or 0) > int(since)]
    receipts = read_receipts(name)
    merged = []
    for event in events:
        item = dict(event)
        rec = receipts.get(event.get("eventId"))
        item["deliveries"] = list(rec.get("deliveries") or []) if rec else []
        if rec:
            item["receiptTs"] = rec.get("ts")
        merged.append(item)
    if limit and limit > 0:
        merged = merged[-int(limit):]
    return merged


def read_events(name):
    path = events_path(name)
    events = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except Exception:
                    continue
    except FileNotFoundError:
        return []
    except Exception:
        return []
    return events


def append_event_line(name, event):
    path = events_path(name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def last_seq(events):
    return max([int(e.get("seq") or 0) for e in events] or [0])


def find_event(events, event_id):
    for event in events:
        if event.get("eventId") == event_id:
            return event
    return None


def append_event(name, builder):
    """在锁内分配 seq 并落盘。

    builder(seq, meta, events) -> event dict；抛 HopLimitExceeded /
    DuplicateEvent 时不写任何东西。
    """
    with _WRITE_LOCK:
        with room_lock(name):
            meta = read_meta(name) or default_meta(name)
            events = read_events(name)
            seq = last_seq(events) + 1
            event = builder(seq, meta, events)
            append_event_line(name, event)
            meta["updatedAt"] = event.get("ts") or now_iso()
            write_meta(name, meta)
            return event


# ------------------------------------------------------------------ 游标

def cursor_path(name, key):
    return os.path.join(room_dir(name), "cursors",
                        safe_member_key(key) + ".json")


def read_cursor(name, key):
    try:
        with open(cursor_path(name, key), encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return {"member": key, "lastAckSeq": 0}
    if not isinstance(data, dict):
        return {"member": key, "lastAckSeq": 0}
    data.setdefault("member", key)
    data.setdefault("lastAckSeq", 0)
    return data


def write_cursor(name, key, last_ack_seq):
    path = cursor_path(name, key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"member": key, "lastAckSeq": int(last_ack_seq),
                   "updatedAt": now_iso()}, fh, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


# ------------------------------------------------------------------ 房间管理

def create_room(name, topic=None, members=None, max_hops=None):
    """创建（幂等：已存在则更新 topic / 成员 / maxHops）。"""
    validate_room_name(name)
    topic_value = validate_topic(topic)
    hops_value = validate_max_hops(max_hops)
    with _WRITE_LOCK:
        with room_lock(name):
            meta = read_meta(name)
            created = meta is None
            if meta is None:
                meta = default_meta(name)
            if topic_value is not None:
                meta["topic"] = topic_value
            if hops_value is not None:
                meta["maxHops"] = hops_value
            for member in (members or []):
                add_member(meta, member.get("platform"),
                           member.get("id"),
                           push=member.get("push", True),
                           role=member.get("role"),
                           model=member.get("model"),
                           permissions=member.get("permissions"))
            meta["updatedAt"] = now_iso()
            write_meta(name, meta)
    meta["created"] = created
    return meta


def join_room(name, members, push=True):
    validate_room_name(name)
    with _WRITE_LOCK:
        with room_lock(name):
            meta = read_meta(name) or default_meta(name)
            for member in members or []:
                add_member(meta, member.get("platform"), member.get("id"),
                           push=member.get("push", push),
                           role=member.get("role"),
                           model=member.get("model"),
                           permissions=member.get("permissions"))
            meta["updatedAt"] = now_iso()
            write_meta(name, meta)
            return meta


def leave_room(name, members):
    validate_room_name(name)
    with _WRITE_LOCK:
        with room_lock(name):
            meta = read_meta(name) or default_meta(name)
            removed = 0
            for member in members or []:
                removed += remove_member(meta, member.get("key"))
            meta["updatedAt"] = now_iso()
            write_meta(name, meta)
            return {"removed": removed, "meta": meta}


def list_rooms():
    root = rooms_root()
    if not os.path.isdir(root):
        return []
    out = []
    for name in sorted(os.listdir(root)):
        if not os.path.isdir(os.path.join(root, name)):
            continue
        try:
            meta = read_meta(name) or default_meta(name)
        except RoomError:
            continue
        out.append({
            "room": name,
            "topic": meta.get("topic", ""),
            "members": len(meta.get("members") or []),
            "maxHops": meta.get("maxHops", DEFAULT_MAX_HOPS),
            "lastSeq": last_seq(read_events(name)),
            "createdAt": meta.get("createdAt"),
            "updatedAt": meta.get("updatedAt"),
        })
    return out


def room_info(name):
    validate_room_name(name)
    meta = read_meta(name)
    if meta is None:
        raise RoomError("room %r does not exist" % (name,))
    cursors = []
    for member in meta.get("members") or []:
        cursor = read_cursor(name, member.get("key"))
        cursors.append({"member": member.get("key"),
                        "lastAckSeq": int(cursor.get("lastAckSeq") or 0)})
    return {"meta": meta, "lastSeq": last_seq(read_events(name)),
            "cursors": cursors}


def history(name, since=0, limit=HISTORY_LIMIT):
    validate_room_name(name)
    events = [e for e in read_events(name)
              if int(e.get("seq") or 0) > int(since)]
    if limit and limit > 0:
        events = events[-limit:]
    return events


# ------------------------------------------------------------------ 发消息

def build_envelope(name, event, recipient_key=None):
    """推送正文前的单行房间信封。"""
    sender = ""
    if recipient_key and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.:-]*", recipient_key):
        sender = "--from %s " % recipient_key
    return ('[hcb room=%s seq=%s from=%s hop=%s/%s reply="hcb room send %s '
            '%s--reply-to %s \\"...\\""]'
            % (name, event.get("seq"), event.get("from"),
               event.get("hop"), event.get("maxHops"), name, sender,
               event.get("eventId")))


def is_visible(event, key, sid=None):
    """成员可见性：全员广播可见；定向消息只有收件人可见；@自己 可见。"""
    targets = event.get("to")
    if not targets:
        return True
    if key and key in targets:
        return True
    body = event.get("body") or ""
    if sid and ("@" + str(sid)) in body:
        return True
    if key and ("@" + str(key)) in body:
        return True
    return False


def select_targets(meta, sender_key, to=None):
    """扇出目标：全体成员减去发送者；--to 时只取指定成员。"""
    members = [m for m in (meta.get("members") or [])
               if m.get("key") != sender_key]
    if to:
        wanted = set(to)
        members = [m for m in members if m.get("key") in wanted]
    return members


def send_event(name, body, sender=None, to=None, reply_to=None,
               idempotency_key=None, no_push=False, resume=False,
               pusher=None, role=None, force_resume=None,
               async_fanout=False):
    """房间发消息：落盘 + 扇出。

    async_fanout=True 且非 no_push 时：落盘与权限/hop 校验仍同步完成，
    扇出改由后台守护线程执行并异步写入回执，调用方立即得到 status=queued
    与 detail.pendingFanout=True（deliveries 为空，稍后从回执读取）。

    -> verdict dict：{"ok", "action": "room", "status", "room", "seq",
                      "eventId", "deliveries", "detail"}
    """
    try:
        validate_room_name(name)
    except RoomError as exc:
        return {"ok": False, "action": "room", "status": "failed",
                "room": name, "detail": {"reason": "invalid_room_name",
                                         "error": str(exc)}}
    sender = sender or "unknown"
    targets = list(to or [])
    max_hops = DEFAULT_MAX_HOPS

    def _builder(seq, meta, events):
        nonlocal max_hops
        max_hops = int(meta.get("maxHops") or DEFAULT_MAX_HOPS)
        sender_member = None
        for m in meta.get("members") or []:
            member_key_value = m.get("key") or member_key(
                m.get("platform"), m.get("id"))
            if member_key_value == sender:
                sender_member = m
                break
        if sender_member is not None:
            perms = member_permissions(sender_member)
            if perms.get("canSend") is False:
                raise MemberPermissionDenied("member_send_forbidden")
            if not targets and perms.get("canMentionAll") is False:
                raise MemberPermissionDenied("member_broadcast_forbidden")
        parent = None
        if reply_to:
            parent = find_event(events, reply_to)
            if parent is None:
                raise RoomError("parent event %r not found" % (reply_to,))
        if idempotency_key:
            for event in events:
                if (event.get("idempotencyKey") == idempotency_key
                        and event.get("from") == sender):
                    raise DuplicateEvent(event)
        hop = int(parent.get("hop") or 0) + 1 if parent else 1
        if hop > max_hops:
            raise HopLimitExceeded(hop, max_hops)
        chain = list(parent.get("callerChain") or []) if parent else []
        chain = chain + [sender]
        requested_role = clean_role(role)
        event_role = None
        if requested_role:
            event_role = requested_role
            if sender_member is not None:
                current = str(sender_member.get("role") or "").strip()
                if current in ("", "member"):
                    sender_member["role"] = requested_role
        elif sender_member is not None:
            current = str(sender_member.get("role") or "").strip()
            if current and current != "member":
                event_role = current
        event = {
            "seq": seq,
            "eventId": "evt_%s" % os.urandom(8).hex(),
            "room": name,
            "kind": "message",
            "from": sender,
            "to": targets or None,
            "replyTo": reply_to or None,
            "hop": hop,
            "maxHops": max_hops,
            "callerChain": chain,
            "idempotencyKey": idempotency_key or None,
            "ts": now_iso(),
            "body": body or "",
        }
        if event_role:
            event["role"] = event_role
        return event

    try:
        event = append_event(name, _builder)
    except MemberPermissionDenied as exc:
        return {"ok": False, "action": "room", "status": "failed",
                "room": name, "detail": {"reason": exc.reason}}
    except HopLimitExceeded as exc:
        return {"ok": False, "action": "room", "status": "failed",
                "room": name, "detail": {"reason": "hop_limit_exceeded",
                                         "hop": exc.hop,
                                         "maxHops": exc.max_hops}}
    except DuplicateEvent as exc:
        return {"ok": True, "action": "room", "status": "queued",
                "room": name, "seq": exc.event.get("seq"),
                "eventId": exc.event.get("eventId"), "deliveries": [],
                "detail": {"deduped": True,
                           "idempotencyKey": idempotency_key,
                           "seq": exc.event.get("seq")}}
    except RoomError as exc:
        return {"ok": False, "action": "room", "status": "failed",
                "room": name, "detail": {"reason": "room_error",
                                         "error": str(exc)}}
    except OSError as exc:
        return {"ok": False, "action": "room", "status": "failed",
                "room": name, "detail": {"reason": "room_write_failed",
                                         "error": str(exc)}}

    meta = read_meta(name) or default_meta(name)
    fan_targets = select_targets(meta, sender, to)
    # send_event 的显式 resume=True 视为显式强制；只有显式 force_resume=False
    # 或直接调用 fan_out 时才按成员 allowResume 权限收敛。
    effective_force = bool(resume) if force_resume is None else bool(force_resume)
    detail = {"hop": event["hop"], "maxHops": event["maxHops"],
              "callerChain": event["callerChain"],
              "members": len(fan_targets)}

    def _run_fanout():
        return fan_out(name, event, fan_targets, no_push=no_push,
                       resume=resume, pusher=pusher,
                       force_resume=effective_force)

    def _save_receipt(deliveries, ts):
        try:
            append_receipt(name, event["seq"], event["eventId"], deliveries,
                           ts=ts)
        except OSError:
            pass  # 回执落盘是审计增强，不能反过来破坏已完成的投递

    if async_fanout and not no_push:
        # 事件已落盘、权限与 hop 校验已通过；慢速冷唤醒留给后台线程，
        # 调用方立即返回 queued，最终回执在扇出完成后写入 receipts.jsonl。
        def _worker():
            try:
                deliveries = _run_fanout()
            except Exception as exc:
                deliveries = [
                    {"member": m.get("key"), "delivery": "failed",
                     "detail": {"reason": "room_fanout_exception",
                                "error": str(exc)}}
                    for m in fan_targets]
            _save_receipt(deliveries, None)

        threading.Thread(target=_worker, daemon=True,
                         name="room-fanout-%s" % name).start()
        detail["pendingFanout"] = True
        return {"ok": True, "action": "room", "status": "queued",
                "room": name, "seq": event["seq"],
                "eventId": event["eventId"], "deliveries": [],
                "detail": detail}

    deliveries = _run_fanout()
    _save_receipt(deliveries, event.get("ts"))
    realtime = [d for d in deliveries if d.get("delivery") == "sent"]
    status = "sent" if realtime else "queued"
    return {"ok": True, "action": "room", "status": status, "room": name,
            "seq": event["seq"], "eventId": event["eventId"],
            "deliveries": deliveries, "detail": detail}


def _fan_out_one(name, event, member, no_push=False, resume=False,
                 pusher=None, force_resume=False):
    """单个成员的扇出结果条目（异常只落在自己的条目里）。"""
    key = member.get("key")
    if no_push or not member.get("push", True):
        return {"member": key, "delivery": "stored_pull_only"}
    member_resume = bool(resume)
    if member_resume and not force_resume:
        raw_perms = member.get("permissions")
        if isinstance(raw_perms, dict):
            member_resume = bool(normalize_permissions(
                None, base=raw_perms).get("allowResume"))
    result = None
    if pusher is not None:
        try:
            push_body = build_envelope(name, event, key)
            if event.get("body"):
                push_body += "\n" + event["body"]
            result = pusher(member, {"body": push_body, "event": event,
                                     "room": name,
                                     "resume": member_resume})
        except Exception as exc:
            result = {"delivery": "failed",
                      "detail": {"reason": "room_push_exception",
                                 "error": str(exc)}}
    if not isinstance(result, dict) or not result.get("delivery"):
        result = {"delivery": "stored_for_pull"}
    entry = {"member": key}
    entry.update(result)
    return entry


def fan_out(name, event, targets, no_push=False, resume=False, pusher=None,
            force_resume=False):
    """扇出推送：锁外执行，绝不在持锁期间调用外部通道。

    需要真实调用 pusher 的目标超过 1 个时用线程池并发扇出（最多 8 路），
    慢速冷唤醒不再阻塞排在后面的在线成员；返回的 deliveries 顺序与
    targets 严格一致，单个成员的异常绝不影响其他成员。
    resume=True 时按成员权限 allowResume 收敛；显式 force_resume=True
    可绕过权限（仅限受信任调用方）。缺少 permissions 的旧数据按兼容放行。
    """
    members = list(targets)
    push_count = sum(1 for m in members
                     if pusher is not None and not no_push
                     and m.get("push", True))
    if push_count > 1:
        # 只有 1 个真实推送目标（其余是 pull-only）时没有并发收益，直接串行。
        with ThreadPoolExecutor(max_workers=min(len(members), 8),
                                thread_name_prefix="room-fanout") as pool:
            return list(pool.map(
                lambda m: _fan_out_one(name, event, m, no_push, resume,
                                       pusher, force_resume), members))
    return [_fan_out_one(name, event, m, no_push, resume, pusher,
                         force_resume) for m in members]


# ------------------------------------------------------------------ 收消息

def inbox_events(name, key=None, sid=None, since=None, limit=DEFAULT_LIMIT,
                 wait=0, ack=False, poll=POLL_INTERVAL):
    """读取增量消息。

    -> (events, next_seq, cursor_seq)
    """
    validate_room_name(name)
    meta = read_meta(name)
    if meta is None:
        raise RoomError("room %r does not exist" % (name,))
    if since is None and not key:
        raise RoomError("inbox needs --member or --since")
    cursor_seq = int(since) if since is not None else int(
        read_cursor(name, key).get("lastAckSeq") or 0)
    deadline = time.time() + max(0, int(wait or 0))
    selected = []
    while True:
        events = read_events(name)
        selected = [e for e in events
                    if int(e.get("seq") or 0) > cursor_seq
                    and is_visible(e, key, sid)]
        if selected or time.time() >= deadline:
            break
        time.sleep(max(0.05, min(poll, deadline - time.time())))
    if limit and limit > 0 and len(selected) > limit:
        selected = selected[-limit:]
    next_seq = max([int(e.get("seq") or 0) for e in selected] or [cursor_seq])
    if ack and key:
        write_cursor(name, key, max(next_seq, cursor_seq))
    return selected, next_seq, cursor_seq
