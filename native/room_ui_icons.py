# -*- coding: utf-8 -*-
"""Self-contained, offline platform icons used by the room UI avatars."""

import os


_ICON_ASSET_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "assets", "platform-icons")
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _icon(background, artwork):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" '
        'role="img" focusable="false">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="%s"/><stop offset="1" '
        'stop-color="%s"/></linearGradient></defs>'
        '<rect x="1" y="1" width="62" height="62" rx="19" '
        'fill="url(#g)"/><path d="M8 48c11 8 35 11 48-1" fill="none" '
        'stroke="#fff" stroke-opacity=".12" stroke-width="2"/>'
        '%s</svg>' % (background[0], background[1], artwork)
    )


PLATFORM_ICONS = {
    "agy": _icon(("#4361ee", "#7828c8"),
        '<circle cx="32" cy="32" r="19" fill="none" stroke="#c8c7ff" '
        'stroke-width="2.3" stroke-dasharray="72 18" transform="rotate(-32 32 32)"/>'
        '<circle cx="32" cy="32" r="12" fill="none" stroke="#fff" '
        'stroke-opacity=".72" stroke-width="1.7" stroke-dasharray="32 12" '
        'transform="rotate(28 32 32)"/><path d="m42 13 2.1 5.8L50 21l-5.9 2.1L42 29l-2.1-5.9L34 21l5.9-2.2z" '
        'fill="#fff"/><circle cx="21" cy="40" r="3" fill="#8df4ff"/>'),
    "claude": _icon(("#d96b36", "#f2a24b"),
        '<path d="M32 10c2.1 9.5 4.4 13 12 14-7.6 1.6-10 4.2-12 14-2-9.8-4.4-12.4-12-14 7.6-1 9.9-4.5 12-14Z" fill="#fff5e9"/>'
        '<path d="M47 27c1.2 5.2 2.5 7.1 6.8 8-4.3.9-5.6 2.8-6.8 8-1.2-5.2-2.5-7.1-6.8-8 4.3-.9 5.6-2.8 6.8-8Z" fill="#ffe0ba"/>'
        '<circle cx="17" cy="43" r="3" fill="#fff" opacity=".9"/>'),
    "codex": _icon(("#087f5b", "#22a879"),
        '<g fill="none" stroke="#effff7" stroke-width="3.1" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M32 13 40 18.5 40 28 32 33 24 28 24 18.5Z"/>'
        '<path d="M32 31 40 36.5 40 46 32 51 24 46 24 36.5Z"/>'
        '<path d="M18 22 26 27.5 26 37 18 42 10 37 10 27.5Z" opacity=".78"/>'
        '<path d="M46 22 54 27.5 54 37 46 42 38 37 38 27.5Z" opacity=".78"/></g>'
        '<circle cx="32" cy="32" r="4" fill="#b8ffdc"/>'),
    "workbuddy": _icon(("#5b36b8", "#925ce8"),
        '<circle cx="25" cy="32" r="12" fill="none" stroke="#fff" stroke-width="4"/>'
        '<circle cx="39" cy="32" r="12" fill="none" stroke="#d5c5ff" stroke-width="4"/>'
        '<path d="M24 32h16" stroke="#fff" stroke-width="3" stroke-linecap="round"/>'
        '<circle cx="25" cy="32" r="3" fill="#c7f4ff"/><circle cx="39" cy="32" r="3" fill="#fff"/>'),
    "zcode": _icon(("#087f8c", "#21b5be"),
        '<path d="M17 19h31v7L27 40h21v7H16v-7l21-14H17z" fill="#e9ffff"/>'
        '<path d="m43 12-4 10h6l-7 13 2-10h-6z" fill="#a4fff0"/>'),
    "dsh": _icon(("#9a4b05", "#e48927"),
        '<path d="M12 36c4-8 10-12 18-12h13l7 6-4 10H22c-3 0-5 3-8 3-3 0-5-3-2-7Z" fill="#fff2d6"/>'
        '<path d="M31 24 36 15l5 9M43 27l5-7 5 10" fill="none" stroke="#fff2d6" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>'
        '<circle cx="42" cy="30" r="1.7" fill="#8b4007"/>'
        '<path d="M13 48c5-3 9-3 14 0s9 3 14 0 8-3 12 0" fill="none" stroke="#ffc56c" stroke-width="2.6" stroke-linecap="round"/>'),
    "minimax": _icon(("#a91e69", "#ec4ca7"),
        '<path d="M13 43 22 27l8 10 8-18 13 24" fill="none" stroke="#fff1fb" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M13 49h38" stroke="#ffb9df" stroke-opacity=".8" stroke-width="2.5" stroke-linecap="round"/>'
        '<circle cx="38" cy="19" r="3" fill="#fff"/>'),
    "opencode": _icon(("#236342", "#4f9b62"),
        '<path d="m27 20-13 12 13 12M37 20l13 12-13 12" fill="none" stroke="#efffea" stroke-width="4.5" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M29 46h13" stroke="#a9f28b" stroke-width="3" stroke-linecap="round"/>'),
    "stepcode": _icon(("#6741b8", "#a063e8"),
        '<path d="M15 45h11V34h11V23h12" fill="none" stroke="#fff" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>'
        '<circle cx="15" cy="45" r="3" fill="#d9c5ff"/><circle cx="26" cy="34" r="3" fill="#d9c5ff"/><circle cx="37" cy="23" r="3" fill="#d9c5ff"/>'),
    "pi": _icon(("#075f80", "#14a4ba"),
        '<path d="M16 23h33M25 23l-2 22M41 23l-2 22M38 45h8" fill="none" stroke="#e9fbff" stroke-width="4.2" stroke-linecap="round" stroke-linejoin="round"/>'
        '<circle cx="16" cy="23" r="3" fill="#93f3ff"/>'),
    "user": _icon(("#9a6a05", "#d9a92e"),
        '<circle cx="32" cy="24" r="9" fill="#fff6d7"/>'
        '<path d="M15 49c1.4-10 7.4-15 17-15s15.6 5 17 15" fill="#fff6d7"/>'
        '<path d="M21 50h22" stroke="#ffe48b" stroke-width="3" stroke-linecap="round"/>'),
    "unknown": _icon(("#475569", "#64748b"),
        '<path d="M24 24c.8-6.2 5.3-9.7 11.1-9.7 6.3 0 10.8 3.8 10.8 9.1 0 4.5-2.1 6.8-6.9 9.8-3.5 2.2-4.7 4.1-4.7 7.7" fill="none" stroke="#fff" stroke-width="4.5" stroke-linecap="round"/>'
        '<circle cx="34" cy="49" r="2.8" fill="#fff"/>'),
}


def platform_icon_asset(platform):
    """Return (bytes, content type) for a known platform icon.

    Packaged PNGs take precedence. Missing files or invalid PNG signatures
    use the built-in SVG fallback so every known platform remains offline-capable.
    """
    svg = PLATFORM_ICONS.get(platform)
    if svg is None:
        return None
    path = os.path.join(_ICON_ASSET_DIR, platform + ".png")
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        data = b""
    if data.startswith(_PNG_MAGIC):
        return data, "image/png"
    return svg.encode("utf-8"), "image/svg+xml; charset=utf-8"


def platform_icon_svg(platform):
    """Return the built-in SVG for a known platform, or None."""
    return PLATFORM_ICONS.get(platform)
