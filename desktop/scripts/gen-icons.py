#!/usr/bin/env python3
"""Generate the Patchbay brand icon set and NSIS installer artwork.

Pure Python standard library only (``zlib`` + ``struct``); no Pillow, no
external assets. The output is deterministic: running the script twice, or
running ``--out <tmp>`` against the committed files, yields identical bytes.

Artwork: an Apple-style rounded squircle with a blue -> purple gradient and a
white patchbay matrix mark (four socket nodes wired to a hub ring).

Assets written:
  icon.ico, icon.png (256), 32x32.png, 128x128.png, 128x128@2x.png
  nsis-header.bmp (150x57, 24-bit), nsis-sidebar.bmp (164x314, 24-bit)
"""

import argparse
import os
import struct
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(os.path.dirname(HERE), "src-tauri", "icons")

MASTER_SIZE = 512
ICO_SIZES = (16, 32, 48, 64, 128, 256)

# Icon geometry in normalized [-1, 1] coordinates (origin at the centre).
SQUIRCLE_RADIUS = 0.94
SQUIRCLE_CORNER = 0.42
LINE_HALF_WIDTH = 0.028
HUB_OUTER = 0.145
HUB_INNER = 0.062
SOCKETS = (
    (-0.46, -0.30, 0.095),
    (-0.46, 0.30, 0.095),
    (0.46, -0.30, 0.095),
    (0.46, 0.30, 0.095),
)
SEGMENTS = tuple(
    (ax, ay, 0.0 - ax, 0.0 - ay, (0.0 - ax) ** 2 + (0.0 - ay) ** 2)
    for ax, ay, _r in SOCKETS
)


def _clamp(value, low=0.0, high=1.0):
    if value < low:
        return low
    if value > high:
        return high
    return value


def _gradient(u, v):
    """Blue -> indigo -> purple diagonal gradient with an Apple-like sheen."""
    t = _clamp((u + v + 2.0) / 4.0)
    if t < 0.5:
        k = t * 2.0
        r = 18.0 + (96.0 - 18.0) * k
        g = 134.0 + (104.0 - 134.0) * k
        b = 255.0 - 2.0 * k
    else:
        k = (t - 0.5) * 2.0
        r = 96.0 + (182.0 - 96.0) * k
        g = 104.0 + (88.0 - 104.0) * k
        b = 253.0 + (246.0 - 253.0) * k
    # Soft highlight in the upper-left, like lit glass.
    hx = u + 0.34
    hy = v + 0.44
    hd = (hx * hx + hy * hy) ** 0.5
    if hd < 1.25:
        a = 0.22 * (1.0 - hd / 1.25) ** 2
        r += (255.0 - r) * a
        g += (255.0 - g) * a
        b += (255.0 - b) * a
    # Gentle bottom-right depth falloff.
    if v > 0.30:
        a = 0.12 * _clamp((v - 0.30) / 0.65)
        r *= 1.0 - a
        g *= 1.0 - a
        b *= 1.0 - a
    return r, g, b


def _signed_squircle(u, v):
    flat = SQUIRCLE_RADIUS - SQUIRCLE_CORNER
    qx = abs(u) - flat
    qy = abs(v) - flat
    if qx > 0.0 and qy > 0.0:
        return (qx * qx + qy * qy) ** 0.5 - SQUIRCLE_CORNER
    return (qx if qx > qy else qy) - SQUIRCLE_CORNER


def _mark_coverage(u, v):
    """Returns white-mark coverage (0 or 1) at normalized u, v."""
    dx = u
    dy = v
    center_d2 = dx * dx + dy * dy
    if center_d2 < HUB_INNER * HUB_INNER:
        return 0.0
    if center_d2 <= HUB_OUTER * HUB_OUTER:
        return 1.0
    for cx, cy, radius in SOCKETS:
        sx = u - cx
        sy = v - cy
        if sx * sx + sy * sy <= radius * radius:
            return 1.0
    limit = LINE_HALF_WIDTH * LINE_HALF_WIDTH
    for ax, ay, vx, vy, length2 in SEGMENTS:
        wx = u - ax
        wy = v - ay
        tt = (wx * vx + wy * vy) / length2
        if tt < 0.0:
            tt = 0.0
        elif tt > 1.0:
            tt = 1.0
        px = wx - vx * tt
        py = wy - vy * tt
        if px * px + py * py <= limit:
            return 1.0
    return 0.0


def render_master():
    """Renders the 512x512 RGBA master icon."""
    size = MASTER_SIZE
    out = bytearray(size * size * 4)
    offset = 0
    for y in range(size):
        v = (y + 0.5) / size * 2.0 - 1.0
        for x in range(size):
            u = (x + 0.5) / size * 2.0 - 1.0
            edge = _signed_squircle(u, v)
            if edge > 0.0:
                offset += 4
                continue
            r, g, b = _gradient(u, v)
            if edge > -0.035:
                a = 0.16 * (1.0 + edge / 0.035)
                r += (255.0 - r) * a
                g += (255.0 - g) * a
                b += (255.0 - b) * a
            if _mark_coverage(u, v):
                r += (255.0 - r) * 0.97
                g += (255.0 - g) * 0.97
                b += (255.0 - b) * 0.97
            out[offset] = int(_clamp(r, 0.0, 255.0) + 0.5)
            out[offset + 1] = int(_clamp(g, 0.0, 255.0) + 0.5)
            out[offset + 2] = int(_clamp(b, 0.0, 255.0) + 0.5)
            out[offset + 3] = 255
            offset += 4
    return out


def _resample_weights(src_len, dst_len):
    scale = float(src_len) / float(dst_len)
    table = []
    for index in range(dst_len):
        start = index * scale
        end = (index + 1) * scale
        taps = []
        pos = int(start)
        while pos < src_len and pos < end:
            overlap = min(end, pos + 1.0) - max(start, float(pos))
            if overlap > 0.0:
                taps.append((pos, overlap / scale))
            pos += 1
        table.append(taps)
    return table


def _resize_rgba(src_size, rgba, dst_size):
    """Separable area-average downsample (RGBA, premultiplied not needed: opaque)."""
    weights = _resample_weights(src_size, dst_size)
    # Horizontal pass: src_size rows -> dst_size columns.
    tmp = [0.0] * (src_size * dst_size * 4)
    for y in range(src_size):
        src_row = y * src_size * 4
        dst_row = y * dst_size * 4
        for x, taps in enumerate(weights):
            r = g = b = a = 0.0
            for sx, weight in taps:
                base = src_row + sx * 4
                r += rgba[base] * weight
                g += rgba[base + 1] * weight
                b += rgba[base + 2] * weight
                a += rgba[base + 3] * weight
            out = dst_row + x * 4
            tmp[out] = r
            tmp[out + 1] = g
            tmp[out + 2] = b
            tmp[out + 3] = a
    # Vertical pass: dst_size rows.
    result = bytearray(dst_size * dst_size * 4)
    for y, taps in enumerate(weights):
        for x in range(dst_size):
            r = g = b = a = 0.0
            for sy, weight in taps:
                base = (sy * dst_size + x) * 4
                r += tmp[base] * weight
                g += tmp[base + 1] * weight
                b += tmp[base + 2] * weight
                a += tmp[base + 3] * weight
            out = (y * dst_size + x) * 4
            result[out] = int(_clamp(r, 0.0, 255.0) + 0.5)
            result[out + 1] = int(_clamp(g, 0.0, 255.0) + 0.5)
            result[out + 2] = int(_clamp(b, 0.0, 255.0) + 0.5)
            result[out + 3] = int(_clamp(a, 0.0, 255.0) + 0.5)
    return bytes(result)


def build_icon(master, size):
    """Builds one icon size (RGBA bytes) from the rendered master."""
    if size == MASTER_SIZE:
        return bytes(master)
    return _resize_rgba(MASTER_SIZE, master, size)


def encode_png(width, height, rgba):
    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def encode_ico(images):
    """images: iterable of (size, rgba). Returns a PNG-compressed multi-size ICO."""
    items = sorted(images, key=lambda pair: pair[0])
    header = struct.pack("<HHH", 0, 1, len(items))
    offset = 6 + 16 * len(items)
    entries = bytearray()
    blobs = bytearray()
    for size, rgba in items:
        png = encode_png(size, size, rgba)
        dim = 0 if size >= 256 else size
        entries.extend(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32,
                                   len(png), offset))
        blobs.extend(png)
        offset += len(png)
    return bytes(header) + bytes(entries) + bytes(blobs)


def encode_bmp(width, height, rgb):
    """Encodes top-down RGB bytes as a bottom-up 24-bit BMP."""
    row_size = ((width * 3 + 3) // 4) * 4
    image = bytearray()
    for y in range(height - 1, -1, -1):
        row = rgb[y * width * 3:(y + 1) * width * 3]
        line = bytearray(row_size)
        for x in range(width):
            line[x * 3] = row[x * 3 + 2]
            line[x * 3 + 1] = row[x * 3 + 1]
            line[x * 3 + 2] = row[x * 3]
        image.extend(line)
    file_size = 14 + 40 + len(image)
    file_header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0,
                       len(image), 2835, 2835, 0, 0)
    return bytes(file_header) + info + bytes(image)


# 5x7 bitmap font for the installer wordmark.
FONT = {
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    " ": ("00000",) * 7,
}


def _panel_gradient(width, height, x, y, vertical_bias):
    u = (x + 0.5) / width
    v = (y + 0.5) / height
    t = _clamp(vertical_bias * v + (1.0 - vertical_bias) * u)
    if t < 0.5:
        k = t * 2.0
        r = 16.0 + (94.0 - 16.0) * k
        g = 132.0 + (102.0 - 132.0) * k
        b = 255.0
    else:
        k = (t - 0.5) * 2.0
        r = 94.0 + (176.0 - 94.0) * k
        g = 102.0 + (86.0 - 102.0) * k
        b = 253.0 - 6.0 * k
    hx = u - 0.12
    hy = v - 0.04
    hd = (hx * hx + hy * hy) ** 0.5
    if hd < 0.75:
        a = 0.20 * (1.0 - hd / 0.75) ** 2
        r += (255.0 - r) * a
        g += (255.0 - g) * a
        b += (255.0 - b) * a
    # Faint diagonal sheen bands.
    band = ((x + y) % 96) / 96.0
    if band < 0.08:
        a = 0.05 * (1.0 - band / 0.08)
        r += (255.0 - r) * a
        g += (255.0 - g) * a
        b += (255.0 - b) * a
    return r, g, b


def _blend_pixel(canvas, width, height, x, y, alpha, white=True):
    if x < 0 or y < 0 or x >= width or y >= height or alpha <= 0.0:
        return
    idx = (y * width + x) * 3
    if white:
        canvas[idx] = int(canvas[idx] + (255.0 - canvas[idx]) * alpha + 0.5)
        canvas[idx + 1] = int(canvas[idx + 1] + (255.0 - canvas[idx + 1]) * alpha + 0.5)
        canvas[idx + 2] = int(canvas[idx + 2] + (255.0 - canvas[idx + 2]) * alpha + 0.5)
    else:
        canvas[idx] = int(canvas[idx] * (1.0 - alpha) + 0.5)
        canvas[idx + 1] = int(canvas[idx + 1] * (1.0 - alpha) + 0.5)
        canvas[idx + 2] = int(canvas[idx + 2] * (1.0 - alpha) + 0.5)


def _paint_mark(canvas, width, height, cx, cy, half, alpha=0.96):
    x0 = max(0, int(cx - half * 0.60) - 1)
    x1 = min(width, int(cx + half * 0.60) + 2)
    y0 = max(0, int(cy - half * 0.60) - 1)
    y1 = min(height, int(cy + half * 0.60) + 2)
    for y in range(y0, y1):
        v = (y + 0.5 - cy) / half
        for x in range(x0, x1):
            u = (x + 0.5 - cx) / half
            if _mark_coverage(u, v):
                _blend_pixel(canvas, width, height, x, y, alpha, white=True)


def _paint_text(canvas, width, height, text, x0, y0, scale, alpha=0.96):
    advance = 6 * scale
    for shadow in (True, False):
        cursor = x0
        for ch in text:
            glyph = FONT.get(ch, FONT[" "])
            for row, bits in enumerate(glyph):
                for col, bit in enumerate(bits):
                    if bit != "1":
                        continue
                    px = cursor + col * scale + (scale if shadow else 0)
                    py = y0 + row * scale + (scale if shadow else 0)
                    for dy in range(scale):
                        for dx in range(scale):
                            if shadow:
                                _blend_pixel(canvas, width, height, px + dx, py + dy,
                                             0.22, white=False)
                            else:
                                _blend_pixel(canvas, width, height, px + dx, py + dy,
                                             alpha, white=True)
            cursor += advance


def _downsample_2x_rgb(hi, width, height):
    out = bytearray(width * height * 3)
    for y in range(height):
        row0 = (y * 2) * (width * 2) * 3
        row1 = (y * 2 + 1) * (width * 2) * 3
        for x in range(width):
            base0 = row0 + x * 6
            base1 = row1 + x * 6
            idx = (y * width + x) * 3
            for channel in range(3):
                total = (hi[base0 + channel] + hi[base0 + 3 + channel]
                         + hi[base1 + channel] + hi[base1 + 3 + channel])
                out[idx + channel] = (total + 2) // 4
    return bytes(out)


def _render_panel_hi(width, height, vertical_bias):
    w2, h2 = width * 2, height * 2
    canvas = bytearray(w2 * h2 * 3)
    for y in range(h2):
        for x in range(w2):
            r, g, b = _panel_gradient(w2, h2, x, y, vertical_bias)
            idx = (y * w2 + x) * 3
            canvas[idx] = int(_clamp(r, 0.0, 255.0) + 0.5)
            canvas[idx + 1] = int(_clamp(g, 0.0, 255.0) + 0.5)
            canvas[idx + 2] = int(_clamp(b, 0.0, 255.0) + 0.5)
    return canvas, w2, h2


def render_nsis_header():
    """150x57 NSIS MUI header image: brand mark + PATCHBAY wordmark."""
    width, height = 150, 57
    canvas, w2, h2 = _render_panel_hi(width, height, 0.35)
    _paint_mark(canvas, w2, h2, 62.0, 57.0, 44.0)
    _paint_text(canvas, w2, h2, "PATCHBAY", 104, 43, 4)
    return _downsample_2x_rgb(canvas, width, height)


def render_nsis_sidebar():
    """164x314 NSIS MUI welcome/finish sidebar: mark + stacked wordmark."""
    width, height = 164, 314
    canvas, w2, h2 = _render_panel_hi(width, height, 0.82)
    _paint_mark(canvas, w2, h2, 164.0, 198.0, 132.0)
    _paint_text(canvas, w2, h2, "PATCHBAY", 23, 382, 6)
    # Divider rule.
    for y in range(458, 462):
        for x in range(90, 238):
            _blend_pixel(canvas, w2, h2, x, y, 0.35, white=True)
    _paint_text(canvas, w2, h2, "DESKTOP", 82, 492, 4, alpha=0.88)
    # Three subtle status dots near the bottom.
    for cx in (140, 164, 188):
        for y in range(566, 578):
            for x in range(cx - 6, cx + 6):
                dx = x + 0.5 - cx
                dy = y + 0.5 - 572.0
                if dx * dx + dy * dy <= 36.0:
                    _blend_pixel(canvas, w2, h2, x, y, 0.45, white=True)
    return _downsample_2x_rgb(canvas, width, height)


def write_assets(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    master = render_master()
    built = {}
    for size in sorted(set(ICO_SIZES) | {MASTER_SIZE}):
        built[size] = build_icon(master, size)
    files = {
        "icon.png": encode_png(256, 256, built[256]),
        "32x32.png": encode_png(32, 32, built[32]),
        "128x128.png": encode_png(128, 128, built[128]),
        "128x128@2x.png": encode_png(256, 256, built[256]),
        "icon.ico": encode_ico([(size, built[size]) for size in ICO_SIZES]),
        "nsis-header.bmp": encode_bmp(150, 57, render_nsis_header()),
        "nsis-sidebar.bmp": encode_bmp(164, 314, render_nsis_sidebar()),
    }
    written = []
    for name, data in files.items():
        path = os.path.join(out_dir, name)
        with open(path, "wb") as handle:
            handle.write(data)
        written.append((name, len(data)))
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help="output directory (default: desktop/src-tauri/icons)")
    args = parser.parse_args(argv)
    written = write_assets(args.out)
    for name, size in written:
        print("%-20s %8d bytes" % (name, size))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
