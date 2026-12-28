"""Host identity precedence and isolated cold-start environments."""
import os

SELF_ENV_PRIORITY = (
    ("dsh", "DSH_SESSION_ID"),
    ("zcode", "ZCODE_SESSION_ID"),
    ("workbuddy", "CODEBUDDY_SESSION_ID"),
    ("pi", "PI_SESSION_ID"),
    ("claude", "CLAUDE_CODE_SESSION_ID"),
    ("agy", "ANTIGRAVITY_CONVERSATION_ID"),
    ("codex", "CODEX_THREAD_ID"),
    ("opencode", "OPENCODE_SESSION_ID"),
)

_ID_KEYS = {key for _, key in SELF_ENV_PRIORITY} | {'CLAUDE_SESSION_ID', 'CLAUDE_PID'}


def child_env(extra=None):
    env = {k: v for k, v in os.environ.items() if k not in _ID_KEYS}
    if extra:
        env.update(extra)
    return env
