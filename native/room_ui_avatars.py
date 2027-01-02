# -*- coding: utf-8 -*-
"""Room member avatar validation, storage, and loopback HTTP routes."""
import base64
import binascii
import hashlib
import os
import re
import tempfile
import time

MAX_AVATAR_BYTES = 2 * 1024 * 1024
MAX_AVATAR_REQUEST_BYTES = ((MAX_AVATAR_BYTES + 2) // 3) * 4 + 4096
AVATAR_MIME_EXT = {
    "image/png": "png", "image/jpeg": "jpg",
    "image/webp": "webp", "image/gif": "gif",
}
AVATAR_EXT_MIME = {ext: mime for mime, ext in AVATAR_MIME_EXT.items()}
AVATAR_FILENAME_RE = re.compile(
    r"^[A-Za-z0-9_-]{1,128}[.](?:png|jpg|webp|gif)$")


class AvatarConflict(Exception):
    """A path exists but is not the current member's owned avatar file."""


def _has_image_magic(mime, raw):
    return {
        "image/png": raw.startswith(bytes.fromhex("89504e470d0a1a0a")),
        "image/jpeg": raw.startswith(bytes.fromhex("ffd8ff")),
        "image/webp": (len(raw) >= 12 and raw[:4] == b"RIFF"
                       and raw[8:12] == b"WEBP"),
        "image/gif": raw.startswith((b"GIF87a", b"GIF89a")),
    }.get(mime, False)


def decode_avatar_upload(data):
    """Accept a data URL or MIME + strict base64; verify type, size and magic."""
    data_url = data.get("dataUrl")
    encoded = data.get("base64")
    explicit_mime = data.get("mime")
    if data_url is not None:
        if not isinstance(data_url, str) or len(data_url) > MAX_AVATAR_REQUEST_BYTES:
            raise ValueError("invalid_avatar_data_url")
        header, sep, encoded = data_url.partition(",")
        if not sep or not header.startswith("data:") or not header.endswith(";base64"):
            raise ValueError("invalid_avatar_data_url")
        mime = header[5:-7].lower()
        if explicit_mime is not None and explicit_mime != mime:
            raise ValueError("avatar_mime_mismatch")
        if data.get("base64") is not None:
            raise ValueError("invalid_avatar_payload")
    else:
        mime = explicit_mime
    if not isinstance(mime, str) or mime not in AVATAR_MIME_EXT:
        raise ValueError("invalid_avatar_mime")
    if not isinstance(encoded, str) or not encoded:
        raise ValueError("invalid_avatar_payload")
    if len(encoded) > ((MAX_AVATAR_BYTES + 2) // 3) * 4 + 8:
        raise ValueError("avatar_too_large")
    try:
        raw = base64.b64decode(encoded.encode("ascii"), validate=True)
    except (UnicodeEncodeError, binascii.Error, ValueError):
        raise ValueError("invalid_avatar_base64")
    if len(raw) > MAX_AVATAR_BYTES:
        raise ValueError("avatar_too_large")
    if not _has_image_magic(mime, raw):
        raise ValueError("avatar_magic_mismatch")
    return raw, mime, AVATAR_MIME_EXT[mime]


def avatar_directory(room_mod, room, create=False):
    """Resolve only the avatars child of a direct, non-symlink room directory."""
    room_path = room_mod.room_dir(room)
    rooms_root = os.path.realpath(room_mod.rooms_root())
    if os.path.islink(room_path):
        raise ValueError("unsafe_avatar_path")
    room_path = os.path.realpath(room_path)
    if (os.path.dirname(room_path) != rooms_root
            or os.path.basename(room_path) != room):
        raise ValueError("unsafe_avatar_path")
    if not os.path.isdir(room_path):
        return None
    avatar_dir = os.path.join(room_path, "avatars")
    if os.path.lexists(avatar_dir) and os.path.islink(avatar_dir):
        raise ValueError("unsafe_avatar_path")
    if create:
        os.makedirs(avatar_dir, exist_ok=True)
    elif not os.path.isdir(avatar_dir):
        return None
    resolved = os.path.realpath(avatar_dir)
    if os.path.dirname(resolved) != room_path or os.path.basename(resolved) != "avatars":
        raise ValueError("unsafe_avatar_path")
    return resolved


def avatar_file_path(room_mod, room, filename):
    if not isinstance(filename, str) or not AVATAR_FILENAME_RE.fullmatch(filename):
        raise ValueError("invalid_avatar_filename")
    directory = avatar_directory(room_mod, room, create=False)
    if directory is None:
        return None
    path = os.path.join(directory, filename)
    if os.path.islink(path):
        raise ValueError("unsafe_avatar_path")
    if os.path.dirname(os.path.realpath(path)) != directory:
        raise ValueError("unsafe_avatar_path")
    return path if os.path.isfile(path) else None


def avatar_filename_from_url(room_mod, room, avatar):
    try:
        valid = room_mod.validate_avatar(avatar, room_name=room)
    except Exception:
        return None
    if not isinstance(valid, str) or not valid:
        return None
    return valid.split("?v=", 1)[0].rsplit("/", 1)[-1]


def remove_unreferenced_avatar(room_mod, room, avatar, meta):
    """Delete only a valid room avatar URL that was read from member metadata."""
    filename = avatar_filename_from_url(room_mod, room, avatar)
    if not filename:
        return
    for member in meta.get("members") or []:
        other = avatar_filename_from_url(room_mod, room, member.get("avatar"))
        if other == filename:
            return
    try:
        path = avatar_file_path(room_mod, room, filename)
        if path:
            os.remove(path)
    except (OSError, ValueError):
        pass


def save_avatar_file(room_mod, room, member, raw, ext, old_avatar):
    directory = avatar_directory(room_mod, room, create=True)
    slug = room_mod.safe_member_key(member)[:80].strip("_") or "member"
    identity = hashlib.sha256(member.encode("utf-8")).hexdigest()[:16]
    filename = "%s-%s.%s" % (slug, identity, ext)
    target = os.path.join(directory, filename)
    old_filename = avatar_filename_from_url(room_mod, room, old_avatar)
    if os.path.lexists(target) and (os.path.islink(target) or old_filename != filename):
        raise AvatarConflict("avatar_file_conflict")
    temp_path = None
    try:
        fd, temp_path = tempfile.mkstemp(
            prefix=".avatar-", suffix=".tmp", dir=directory)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        expected_dir = os.path.join(
            os.path.realpath(room_mod.room_dir(room)), "avatars")
        if os.path.islink(directory) or os.path.realpath(directory) != expected_dir:
            raise OSError("avatar directory changed")
        if os.path.islink(target) or (os.path.exists(target) and old_filename != filename):
            raise AvatarConflict("avatar_file_conflict")
        os.replace(temp_path, target)
        temp_path = None
        return filename
    finally:
        if temp_path:
            try:
                os.remove(temp_path)
            except OSError:
                pass


def read_avatar(room_mod, room, filename):
    path = avatar_file_path(room_mod, room, filename)
    if path is None:
        return None
    with open(path, "rb") as fh:
        raw = fh.read(MAX_AVATAR_BYTES + 1)
    if len(raw) > MAX_AVATAR_BYTES:
        return None
    ext = filename.rsplit(".", 1)[1]
    mime = AVATAR_EXT_MIME.get(ext)
    if not mime or not _has_image_magic(mime, raw):
        return None
    return mime, raw


class AvatarRoutesMixin:
    """Route methods used by RoomUIHandler; host supplies room and JSON helpers."""

    def _member_avatar(self, room):
        if self._forbidden_origin():
            return
        room_mod = self._avatar_room_module()
        try:
            room_mod.validate_room_name(room)
        except Exception:
            return self._send_json(400, {
                "ok": False, "error": "invalid_room_name"})
        meta = room_mod.read_meta(room)
        if meta is None:
            return self._send_json(404, {
                "ok": False, "error": "room_not_found", "room": room})
        data = self._read_json_body(max_bytes=MAX_AVATAR_REQUEST_BYTES)
        member = data.get("member")
        if not isinstance(member, str) or not member.strip():
            return self._send_json(400, {
                "ok": False, "error": "invalid_member"})
        member = member.strip()
        entry = next((item for item in meta.get("members") or []
                      if (item.get("key") or room_mod.member_key(
                          item.get("platform"), item.get("id"))) == member),
                     None)
        if entry is None:
            return self._send_json(403, {
                "ok": False, "error": "member_not_in_room",
                "room": room, "member": member})
        old_avatar = entry.get("avatar") or ""
        if "reset" in data:
            if data.get("reset") is not True:
                return self._send_json(400, {
                    "ok": False, "error": "invalid_avatar_reset"})
            try:
                room_mod.set_member_config(room, member, avatar="")
            except room_mod.RoomError:
                return self._send_json(400, {
                    "ok": False, "error": "invalid_avatar_config"})
            updated = room_mod.read_meta(room) or {}
            remove_unreferenced_avatar(room_mod, room, old_avatar, updated)
            platform = entry.get("platform") or member.split(":", 1)[0]
            return self._send_json(200, {
                "ok": True, "action": "room", "status": "updated",
                "room": room, "member": member, "avatar": "",
                "avatarUrl": self._avatar_default_url(platform)})
        try:
            raw, _, ext = decode_avatar_upload(data)
        except ValueError as exc:
            return self._send_json(400, {
                "ok": False, "error": str(exc)})
        try:
            filename = save_avatar_file(
                room_mod, room, member, raw, ext, old_avatar)
        except AvatarConflict:
            return self._send_json(409, {
                "ok": False, "error": "avatar_file_conflict"})
        except (OSError, ValueError):
            return self._send_json(500, {
                "ok": False, "error": "avatar_write_failed"})
        avatar = "/api/rooms/%s/avatars/%s?v=%d" % (
            room, filename, int(time.time() * 1000))
        try:
            room_mod.set_member_config(room, member, avatar=avatar)
        except room_mod.RoomError:
            return self._send_json(500, {
                "ok": False, "error": "avatar_write_failed"})
        updated = room_mod.read_meta(room) or {}
        if avatar_filename_from_url(room_mod, room, old_avatar) != filename:
            remove_unreferenced_avatar(room_mod, room, old_avatar, updated)
        return self._send_json(200, {
            "ok": True, "action": "room", "status": "updated",
            "room": room, "member": member,
            "avatar": avatar, "avatarUrl": avatar})

    def _member_avatar_file(self, room, filename):
        room_mod = self._avatar_room_module()
        try:
            room_mod.validate_room_name(room)
            result = read_avatar(room_mod, room, filename)
        except ValueError:
            return self._send_json(400, {
                "ok": False, "error": "invalid_avatar_filename"})
        except Exception:
            return self._send_json(400, {
                "ok": False, "error": "invalid_room_name"})
        if result is None:
            return self._send_json(404, {
                "ok": False, "error": "avatar_not_found"})
        mime, raw = result
        return self._send_bytes(200, raw, mime)
