# Changelog

All notable changes to Patchbay are recorded in this file. Versions follow
[Semantic Versioning](https://semver.org/). The runtime source of truth is
`hcb.py:__version__`.

## v0.1.1 — 2026-12-19

Cross-session message delivery hardening, permission-aware Claude verdicts,
paginated Codex rollout support, deterministic self-identity, automatic reply
envelopes, and zero-escape `--stdin` / `--message-file` input.

### Fixed

- **Codex paginated rollouts**: files named
  `rollout-<ts>-<threadId>_<historyBaseId>.jsonl` (Codex 0.178) now resolve to
  the authoritative `threadId` from `session_meta.payload.id` (falling back to
  the first UUID in the filename). `list`, `send`, and `--resume` aggregate
  every rollout file of a thread and no longer emit composite pseudo-ids.
- **Codex daemon reachability**: `hcb list --json` exposes
  `codex.daemonReachable`; `send_codex` pre-checks `127.0.0.1:4599` and returns
  `detail.reason = "daemon_unreachable"` with the start command.
- **Antigravity hub liveness**: hub selection validates PID liveness and port
  reachability, exposes `alive` / `staleHubCount`, and classifies `send_agy`
  failures (`cross_project_denied`, `csrf_rejected`,
  `language_server_unreachable`).
- **Child output fallback**: `hcb send` synthesizes standard `failed` JSON when
  a child exits non-zero with empty or non-JSON stdout.
- **Claude delivery verdicts**: `permissionMode` and `crossSessionInbound` are
  resolved through `hostSessionId`. `bypassPermissions` / `hold` targets never
  report `sent` without activity evidence — they return `unknown` with
  `detail.delivery = "held_for_approval"` and `detail.reason =
  "claude_inbound_held"`. `refuse` fails before writing; direct modes return
  `queued` for busy targets and `sent` for idle ones.
- **Reply stdin routing**: `hcb reply --stdin` / `--message-file` routes the body to
  the correct positional slot for both new and legacy syntax and rejects three
  positionals combined with stdin.
- **Held observation window**: a `bypassPermissions` / `hold` target that was
  already busy before the send and shows no `updatedAt` growth stays `unknown`
  with `held_for_approval` instead of a false `sent`.
- **Unloaded Claude sessions**: when a session is absent from the running
  registry but its transcript remains, normal `send` fails with
  `detail.reason = "claude_session_unloaded"`; explicit `--resume` /
  `--claude-resume` wakes it via `claude -p --resume <sessionId>`.
- **Review hardening**: `--resume` passes the message over stdin (never argv),
  derives the child `cwd` from the host record with transcript fallback, and
  resolves `claude` from `PATH` before scanning `%LOCALAPPDATA%`; session-id
  prefixes resolve uniquely or are refused as ambiguous; `hcb list --json-out`
  writes the same JSON as stdout in text mode too, and `--self` skips the
  discovery subprocess; `hcb send --from` rejects empty or whitespace values
  with a structured failure.

### Added

- **`hcb list --self`**: deterministic self-identification by cross-checking
  environment variables against the authoritative registries; `list` marks the
  matching session with `self=true`.
- **Reply envelope**: `hcb send` accepts `--from` and `--raw`. AI sessions get
  a single-line `[hcb from=<platform>:<id> reply="hcb send <id> \"...\""]`
  header; plain human terminals are unchanged.
- **Zero-escape input**: `hcb send` and `hcb reply` accept `--stdin` and
  `--message-file` (UTF-8, BOM stripped); child messages are passed over stdin.
- **ACC visibility**: `hcb list --json` exposes `acc.openSessions`; `hcb inbox`
  failures include runnable candidate commands.
- **Tests**: 158 standard-library `unittest` cases (up from 77).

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
