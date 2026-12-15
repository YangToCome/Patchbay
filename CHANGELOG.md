# Changelog

All notable changes to Patchbay are recorded in this file. Versions follow
[Semantic Versioning](https://semver.org/). The runtime source of truth is
`hcb.py:__version__`.

## v0.1.0 — 2026-12-15

First public release. Patchbay (command `hcb`) connects already-running native
AI coding sessions: it discovers them from authoritative local stores and
delivers messages into the session you name, inside its own window and context.

### Added

- **Four-verb CLI**: `hcb list`, `hcb send`, `hcb inbox` (alias `receive`), and
  `hcb reply`, plus `hcb --version` / `-V` backed by the single runtime version
  source `hcb.py:__version__`.
- **Antigravity channel**: conversation discovery from
  `conversation_summaries.db` and message injection through the desktop
  language server's local `agentapi` HTTP endpoint.
- **Codex channel**: thread discovery from rollout files and the thread store;
  delivery through the `app-server` daemon (`codex-sendmessage send --json`)
  with structured delivery verdicts, plus explicit `--resume` through
  `codex exec resume`.
- **Claude Desktop Code channel**: session discovery from
  `~/.claude/sessions/<pid>.json` and its published auth key, then delivery
  over the per-session named pipe using newline-delimited JSON (`auth` frame
  first).
- **ACC inbox and reply**: attach, inbox reads, and replies against the shared
  ACC file store, with workspace resolution from the local ACC event log.
- **Identity resolution without guessing**: exact ids or unique prefixes of at
  least six characters across Antigravity conversations, Claude sessions, and
  Codex rollout thread ids. Duplicate names, ambiguous prefixes, and
  cross-platform collisions are refused with a candidate list.
- **Structured verdicts**: `sent` / `queued` / `failed` / `unknown` derived
  from JSON receipts, delivery enums, exit codes, and rollout file evidence;
  `unknown` is never retried automatically.
- **CLI and IPC hardening**: `--` argument isolation, timeout and `OSError`
  JSON fallbacks, `reply` two- and three-positional syntax, default fast
  discovery with opt-in `--probe`, `claude.sessions` in `hcb list --json` and
  `--json-out`, and `action` / `channel` fields on send results.
- **Win64 and WSL hardening**: explicit `ctypes.wintypes` signatures for window
  enumeration, read-only `PeekNamedPipe` liveness probing, context-managed JSON
  reads, `finally`-closed SQLite connections, and `wslpath -w` conversion plus
  RPC timeouts in the experimental WSL scripts.
- **Standard-library test suite**: 77 `unittest` cases covering identity
  resolution, CLI contracts, session discovery, documentation contracts, and
  the runtime version source.
- **Repository documentation**: `CONTRIBUTING.md`, bilingual READMEs with
  current-version metadata, and this changelog.

### Known platform limits

- Window enumeration and named pipes are Windows-only APIs.
- Harness protocols are private and version-fragile; a harness update can
  break a channel without notice.
- `sent` means the local harness accepted the message, not that the peer
  answered.
- Closed Claude sessions cannot be replayed; the named pipe exists only while
  the session is alive.
- Messaging is single-machine; cross-machine transport is out of scope.
