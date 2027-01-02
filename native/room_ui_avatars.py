# -*- coding: utf-8 -*-
"""Room member avatar validation, storage, and loopback HTTP routes."""
import base64
import binascii
import hashlib
import os
import re
import struct
import tempfile
import time
import zlib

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


MAX_AVATAR_DIMENSION = 4096
MAX_AVATAR_PIXELS = 4 * 1024 * 1024
PNG_SIGNATURE = bytes.fromhex("89504e470d0a1a0a")


def _invalid_image():
    raise ValueError("invalid_avatar_image")


def _check_dimensions(width, height):
    if (width < 1 or height < 1 or width > MAX_AVATAR_DIMENSION
            or height > MAX_AVATAR_DIMENSION
            or width * height > MAX_AVATAR_PIXELS):
        _invalid_image()
    return width, height


def _validate_png(raw):
    if not raw.startswith(PNG_SIGNATURE):
        _invalid_image()
    offset = len(PNG_SIGNATURE)
    chunk_index = 0
    width = height = color_type = bit_depth = interlace = None
    compressed = bytearray()
    seen_palette = False
    seen_idat = False
    idat_closed = False
    seen_iend = False
    while offset < len(raw):
        if offset + 12 > len(raw):
            _invalid_image()
        size = int.from_bytes(raw[offset:offset + 4], "big")
        end = offset + 12 + size
        if end > len(raw):
            _invalid_image()
        kind = raw[offset + 4:offset + 8]
        data = raw[offset + 8:offset + 8 + size]
        checksum = int.from_bytes(raw[offset + 8 + size:end], "big")
        if zlib.crc32(kind + data) & 0xffffffff != checksum:
            _invalid_image()
        if chunk_index == 0 and kind != b"IHDR":
            _invalid_image()
        if kind == b"IHDR":
            if chunk_index != 0 or size != 13:
                _invalid_image()
            width, height, bit_depth, color_type, compression, filt, interlace = (
                struct.unpack(">IIBBBBB", data))
            _check_dimensions(width, height)
            channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
            allowed_depths = {
                0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8),
                4: (8, 16), 6: (8, 16),
            }
            if (channels is None or bit_depth not in allowed_depths[color_type]
                    or compression != 0 or filt != 0 or interlace not in (0, 1)):
                _invalid_image()
        elif kind == b"PLTE":
            if (seen_palette or seen_idat or size < 3 or size > 768
                    or size % 3):
                _invalid_image()
            seen_palette = True
        elif kind == b"IDAT":
            if idat_closed:
                _invalid_image()
            seen_idat = True
            compressed.extend(data)
        elif kind == b"IEND":
            if size != 0 or not seen_idat or end != len(raw):
                _invalid_image()
            seen_iend = True
            offset = end
            break
        else:
            if seen_idat:
                idat_closed = True
            if kind[0] & 0x20 == 0:
                _invalid_image()
        offset = end
        chunk_index += 1
    if not seen_iend or width is None or color_type == 3 and not seen_palette:
        _invalid_image()

    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    bits_per_pixel = channels * bit_depth
    passes = ((0, 0, 1, 1),) if interlace == 0 else (
        (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
        (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
    expected = 0
    rows = []
    for x0, y0, dx, dy in passes:
        pass_width = max(0, (width - x0 + dx - 1) // dx)
        pass_height = max(0, (height - y0 + dy - 1) // dy)
        if not pass_width or not pass_height:
            continue
        row_size = (pass_width * bits_per_pixel + 7) // 8
        rows.extend([row_size + 1] * pass_height)
        expected += (row_size + 1) * pass_height
    try:
        decoder = zlib.decompressobj()
        decoded = decoder.decompress(bytes(compressed), expected + 1)
    except zlib.error:
        _invalid_image()
    if (len(decoded) != expected or decoder.unconsumed_tail or not decoder.eof
            or decoder.unused_data):
        _invalid_image()
    offset = 0
    for row_size in rows:
        if decoded[offset] > 4:
            _invalid_image()
        offset += row_size
    return width, height


def _validate_jpeg(raw):
    if len(raw) < 4 or raw[:2] != bytes.fromhex("ffd8"):
        _invalid_image()
    offset = 2
    dimensions = None
    saw_scan = False
    while offset < len(raw):
        if raw[offset] != 0xff:
            _invalid_image()
        marker_start = offset
        while offset < len(raw) and raw[offset] == 0xff:
            offset += 1
        if offset >= len(raw):
            _invalid_image()
        marker = raw[offset]
        offset += 1
        if marker == 0xd9:
            if dimensions is None or not saw_scan or offset != len(raw):
                _invalid_image()
            return dimensions
        if marker == 0x00 or marker == 0xd8:
            _invalid_image()
        if marker in range(0xd0, 0xd8) or marker == 0x01:
            continue
        if offset + 2 > len(raw):
            _invalid_image()
        size = int.from_bytes(raw[offset:offset + 2], "big")
        if size < 2 or offset + size > len(raw):
            _invalid_image()
        data_start = offset + 2
        end = offset + size
        data = raw[data_start:end]
        if marker in (0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7,
                      0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf):
            if len(data) < 6:
                _invalid_image()
            height = int.from_bytes(data[1:3], "big")
            width = int.from_bytes(data[3:5], "big")
            components = data[5]
            if len(data) != 6 + 3 * components:
                _invalid_image()
            dimensions = _check_dimensions(width, height)
        if marker == 0xda:
            if dimensions is None or len(data) < 4:
                _invalid_image()
            scan = end
            cursor = scan
            while cursor < len(raw):
                if raw[cursor] != 0xff:
                    cursor += 1
                    continue
                marker_pos = cursor
                while cursor < len(raw) and raw[cursor] == 0xff:
                    cursor += 1
                if cursor >= len(raw):
                    _invalid_image()
                next_marker = raw[cursor]
                if next_marker == 0x00 or 0xd0 <= next_marker <= 0xd7:
                    cursor += 1
                    continue
                if marker_pos == scan:
                    _invalid_image()
                saw_scan = True
                offset = marker_pos
                break
            else:
                _invalid_image()
            continue
        offset = end
    _invalid_image()


def _read_gif_subblocks(raw, offset):
    total = 0
    while offset < len(raw):
        size = raw[offset]
        offset += 1
        if size == 0:
            return offset, total
        if offset + size > len(raw):
            _invalid_image()
        total += size
        offset += size
    _invalid_image()


def _validate_gif(raw):
    if len(raw) < 14 or raw[:6] not in (b"GIF87a", b"GIF89a"):
        _invalid_image()
    width, height = struct.unpack("<HH", raw[6:10])
    _check_dimensions(width, height)
    packed = raw[10]
    offset = 13
    has_global_palette = bool(packed & 0x80)
    if has_global_palette:
        offset += 3 * (1 << ((packed & 7) + 1))
    if offset > len(raw):
        _invalid_image()
    frames = 0
    while offset < len(raw):
        marker = raw[offset]
        offset += 1
        if marker == 0x3b:
            if frames < 1 or offset != len(raw):
                _invalid_image()
            return width, height
        if marker == 0x21:
            if offset >= len(raw):
                _invalid_image()
            offset, _ = _read_gif_subblocks(raw, offset + 1)
            continue
        if marker != 0x2c or offset + 9 > len(raw):
            _invalid_image()
        left, top, frame_width, frame_height, image_packed = struct.unpack(
            "<HHHHB", raw[offset:offset + 9])
        offset += 9
        if (frame_width < 1 or frame_height < 1
                or left + frame_width > width or top + frame_height > height):
            _invalid_image()
        _check_dimensions(frame_width, frame_height)
        has_local_palette = bool(image_packed & 0x80)
        if has_local_palette:
            offset += 3 * (1 << ((image_packed & 7) + 1))
        if offset + 1 > len(raw) or not (2 <= raw[offset] <= 8):
            _invalid_image()
        offset, image_data_size = _read_gif_subblocks(raw, offset + 1)
        if not image_data_size or not (has_global_palette or has_local_palette):
            _invalid_image()
        frames += 1
    _invalid_image()


def _validate_webp(raw):
    if (len(raw) < 20 or raw[:4] != b"RIFF" or raw[8:12] != b"WEBP"
            or int.from_bytes(raw[4:8], "little") != len(raw) - 8):
        _invalid_image()
    offset = 12
    dimensions = None
    has_image = False
    while offset < len(raw):
        if offset + 8 > len(raw):
            _invalid_image()
        kind = raw[offset:offset + 4]
        size = int.from_bytes(raw[offset + 4:offset + 8], "little")
        start = offset + 8
        end = start + size
        padded_end = end + (size & 1)
        if end > len(raw) or padded_end > len(raw):
            _invalid_image()
        data = raw[start:end]
        if kind == b"VP8X":
            if len(data) != 10:
                _invalid_image()
            width = 1 + int.from_bytes(data[4:7], "little")
            height = 1 + int.from_bytes(data[7:10], "little")
            dimensions = _check_dimensions(width, height)
        elif kind == b"VP8L":
            if len(data) < 6 or data[0] != 0x2f:
                _invalid_image()
            packed = int.from_bytes(data[1:5], "little")
            dimensions = _check_dimensions(
                1 + (packed & 0x3fff), 1 + ((packed >> 14) & 0x3fff))
            has_image = True
        elif kind == b"VP8 ":
            if len(data) < 10 or data[3:6] != bytes.fromhex("9d012a"):
                _invalid_image()
            width = int.from_bytes(data[6:8], "little") & 0x3fff
            height = int.from_bytes(data[8:10], "little") & 0x3fff
            dimensions = _check_dimensions(width, height)
            has_image = True
        elif kind == b"ANMF":
            if len(data) < 24:
                _invalid_image()
            has_image = True
        offset = padded_end
    if offset != len(raw) or dimensions is None or not has_image:
        _invalid_image()
    return dimensions


def _validate_image(mime, raw):
    if mime == "image/png":
        return _validate_png(raw)
    if mime == "image/jpeg":
        return _validate_jpeg(raw)
    if mime == "image/webp":
        return _validate_webp(raw)
    if mime == "image/gif":
        return _validate_gif(raw)
    _invalid_image()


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
    _validate_image(mime, raw)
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
    if not mime:
        return None
    try:
        _validate_image(mime, raw)
    except ValueError:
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
