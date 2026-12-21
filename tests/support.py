# -*- coding: utf-8 -*-
"""Shared helpers for the standard-library unittest suite.

Every test loads a fresh copy of the module under test so module-level
paths can be pointed at a temporary directory with ``mock.patch.object``.
No test touches the real ``~/.gemini``, ``~/.claude``, ``~/.codex``,
``~/.workbuddy``, ``~/.dsh``, ``~/.zcode``, ``~/.minimax``, ``~/.stepcode``,
``~/.pi-desktop`` stores or ``AppData/Local/acc``.
"""
import importlib.util
import os

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_MODULES = {
    "hcb": ("hcb_under_test", "hcb.py"),
    "sessions": ("native_sessions_under_test", "native/native-sessions.py"),
    "send": ("native_send_under_test", "native/native-send.py"),
    "claude": ("native_claude_under_test", "native/native-claude.py"),
    "harnesses": ("native_harnesses_under_test",
                  "native/native-harnesses.py"),
    "room": ("native_room_under_test", "native/room.py"),
}


def load(name):
    """Load a repository module by logical name."""
    mod_name, relpath = _MODULES[name]
    path = os.path.join(REPO_ROOT, relpath)
    spec = importlib.util.spec_from_file_location(mod_name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
