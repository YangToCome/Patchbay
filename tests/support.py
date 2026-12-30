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

# 自身份环境变量（hcb.py::_SELF_ENV_PRIORITY 链上的全部变量 + Claude 别名）。
# 单测必须把这些清干净：它们由宿主 harness 注入，会让 detect_self()
# 在别的平台上"认出自己"，导致与宿主环境相关的偶发失败。
SELF_ENV_VARS = (
    "DSH_SESSION_ID",
    "ZCODE_SESSION_ID",
    "CODEBUDDY_SESSION_ID",
    "PI_SESSION_ID",
    "OPENCODE_SESSION_ID",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_SESSION_ID",
    "CLAUDE_PID",
    "ANTIGRAVITY_CONVERSATION_ID",
    "CODEX_THREAD_ID",
)


def clean_env(**extra):
    """返回去掉全部自身份环境变量的环境副本（单测隔离用）。"""
    env = {key: value for key, value in os.environ.items()
           if key not in SELF_ENV_VARS}
    env.update(extra)
    return env

_MODULES = {
    "hcb": ("hcb_under_test", "hcb.py"),
    "sessions": ("native_sessions_under_test", "native/native-sessions.py"),
    "send": ("native_send_under_test", "native/native-send.py"),
    "claude": ("native_claude_under_test", "native/native-claude.py"),
    "harnesses": ("native_harnesses_under_test",
                  "native/native-harnesses.py"),
    "room": ("native_room_under_test", "native/room.py"),
    "traces": ("native_traces_under_test", "native/traces.py"),
    "room_ui": ("native_room_ui_under_test", "native/room_ui.py"),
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
