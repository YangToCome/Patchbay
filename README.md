# Patchbay

[![Version](https://img.shields.io/badge/version-v0.4.3-blue)](https://github.com/YangToCome/Patchbay/releases/tag/v0.4.3)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Patch any two AI coding sessions together.**

English | [简体中文](README.zh-CN.md)

## Table of contents

- [Overview](#overview)
- [Main features](#main-features)
- [Current version](#current-version)
- [Requirements](#requirements)
- [Install and run](#install-and-run)
- [Usage](#usage)
- [How it works](#how-it-works)
- [Design rules](#design-rules)
- [Configuration](#configuration)
- [Project structure](#project-structure)
- [Dependencies and development](#dependencies-and-development)
- [Core terms](#core-terms)
- [Supported harnesses and platforms](#supported-harnesses-and-platforms)
- [Versioning and compatibility](#versioning-and-compatibility)
- [Contributing](#contributing)
- [Security](#security)
- [Role prompts](#role-prompts)
- [Credits](#credits)
- [License](#license)
- [More resources](#more-resources)

## Overview

Patchbay connects the AI coding agents you already have open. It does not ask every tool to move
into another chat room: it finds the native sessions already running on your desktop and delivers
messages straight into them — inside their own window, with their own context, model and tools. One
CLI, ten harnesses, and a shared room whenever several agents need to work together.

### Why Patchbay

- **Ten major AI tools, connected** — Antigravity, Claude Desktop / Code, Codex, WorkBuddy, ZCode,
  DeepSeek Harness (DSH), MiniMax, OpenCode, StepCode and PI-Desktop. Talk 1:1 to any session, or
  bring several tools into one shared multi-agent room bus with broadcast, direct messages, reply
  threading and loop protection.
- **Native three-platform desktop console (Rust + Tauri v2)** — an Apple macOS / HIG-style room
  console with a compact chat stream and Linear / Slack / Raycast-style interactions: `Ctrl+K`
  command palette, `@` mention completion, hover reply-to / copy / only-TA actions, zero-CDN
  Markdown rendering, unread badges, a system tray and no orphan processes. Installers are
  available for Windows, macOS and Linux.
- **Full execution insight, collapsed by default** — read-only views reveal the thinking, tool
  calls, outputs and delivery receipts behind every message for all ten tools. Every detail starts
  folded and opens only when you want to look under the hood.
- **Room governance with real models and reasoning effort** — create rooms and add or remove
  members right in the window; edit roles, permission tiers and per-member models. Role presets and
  fine-grained switches (`canSend`, `canMentionAll`, `allowResume`) are enforced by the backend, not
  just painted in the UI (mute, broadcast guard, cold-wake guard). Discover real local models
  dynamically and pass the chosen reasoning effort to Codex cold wakes.
- **Minimal and secure by construction** — Python 3.9+ standard library only (zero third-party
  dependencies), zero external CDNs in the front end, all write APIs bound to loopback only, and no
  API key, credential or `opencode.db` is ever touched or leaked.

### 30-second quick start

**Option A — Desktop app (no commands to type).** Download the installer for your OS from
[GitHub Releases](https://github.com/YangToCome/Patchbay/releases/tag/v0.4.3) — Windows
`Patchbay_0.4.3_x64-setup.exe`, macOS `.dmg`, or Linux `.AppImage` / `.deb` — install it and open
Patchbay. The desktop client reuses Python 3.9+ and a local Patchbay checkout, which it locates
automatically on first launch.

1. Click `+ 新建房间` and tick the AI sessions already open on this machine.
2. Type in the bottom composer and send: use `@` to mention a member, the checkboxes to choose
   recipients, or tick `唤醒离线成员` to wake WorkBuddy, cold Codex or ZCode.
3. Open a member's `⚙️ 配置` on the right to change its role, pick a discovered real local model,
   adjust reasoning effort and set permissions.

**Option B — CLI (for humans and AI agents).**

```bash
hcb list                                                 # 1. discover running sessions
hcb send <id> "..."                                      # 2. message one session 1:1
hcb room create demo --members "claude:<id>,codex:<id>"  # 3. create a multi-agent room
hcb room send demo "..."                                 #    broadcast, or add --to <member>
hcb room ui demo                                         # 4. open the room console
python scripts/install-skills.py                         # 5. teach 11 local AI tools to use hcb
```

`hcb send` and `hcb reply` write into a live session, so they can trigger model usage on the peer
side; `hcb send --resume` explicitly runs a turn on a Codex thread or wakes an unloaded Claude
Desktop session (which plain `send` reports as `claude_session_unloaded`). `hcb list`, `hcb inbox`
and `hcb room` only read local stores.

<sub>The command is still called `hcb` (Harness Communication Bridge) — the original working name.
The project is Patchbay. Both are fine to say.</sub>

### The problem

Multi-agent tooling usually assumes the tool owns the session: it spawns the agent, wraps it in a
PTY, or asks you to join *its* chat room. That is a fine model until the agent you actually care
about is one you already have open, mid-task, holding 200k tokens of context you are not willing to
throw away.

Injecting a message into an already-open native session is a different problem. Every harness solves
it differently and none of them document it. Patchbay reverse-engineers those doors:

| Harness | Where the door is |
|---|---|
| **Antigravity** (desktop) | Local HTTP `agentapi` on the language server; CSRF token in `~/.gemini/antigravity/daemon/hub_<port>.json` |
| **Codex** | `app-server` daemon over WebSocket; `send --json` returns a structured delivery verdict |
| **Claude Desktop** (Code tab) | Per-session named pipe `\\.\pipe\LOCAL\cc-msg-*`; newline-delimited JSON, `auth` frame first |
| **Inbox / reply** | [ACC](https://github.com/automatis-tools/agents-can-communicate) — a file-backed message store shared across harnesses |
| **Room bus** | `~/.hcb/rooms/<room>/events.jsonl` — a local, append-only bus for 1:N broadcasts and N:N exchanges |

**Scope boundary.** Patchbay is a transport layer only. It does not plan tasks, choose models, wrap
or supervise agents, replace their native UI and context, or override their permission gates and
sandbox policy. It does not verify that a peer read or answered a message.

## Main features

- **Five verbs, one CLI**: `list` discovers sessions, `send` delivers into one, `inbox` reads an ACC
  inbox without waking the peer, `reply` answers a recorded message, `room` runs a shared multi-agent
  bus, and `--version` reports the runtime version.
- **Ten harnesses, one identity model**: Antigravity, Codex, Claude Desktop, WorkBuddy, DSH, ZCode,
  OpenCode, StepCode, PI-Desktop and MiniMax are discovered from their own authoritative stores
  (SQLite in read-only mode, session registries, the OpenCode CLI) — never by guessing.
- **Three native delivery channels**: Antigravity `agentapi` HTTP, Codex `app-server` daemon
  (plus explicit `--resume`), and the Claude Desktop Code named pipe (plus explicit `--resume` to
  wake an unloaded session).
- **Honest one-to-one routing for the rest**: WorkBuddy, DSH, ZCode and OpenCode wake a cold session
  only when you ask for `--resume`; StepCode needs an explicit cookie; PI-Desktop and MiniMax have
  no inbound door and report `pi_pull_only` / `minimax_pull_only` instead of faking a delivery.
  A cold-wake CLI counts as `sent` only when it exits `0` with a clean stderr — WorkBuddy exits `0`
  even when it prints `No conversation found` or `Authentication required`, and that is reported as
  `failed` (`*_cli_reported_error`) with the stderr and stdout evidence kept.
- **ACC inbox and reply**: attaches with the local ACC CLI, resolves workspaces from session records
  and the event log, and never guesses an identity.
- **Identity resolution without guessing**: exact ids or unique prefixes of at least six characters
  across all ten stores. Duplicate names, ambiguous prefixes, and cross-platform collisions return
  `failed` with a candidate list.
- **Structured verdicts**: `sent`, `queued`, `failed`, and `unknown` come from JSON receipts,
  delivery enums, exit codes, permission parity, and rollout file evidence — never from substring
  sniffing. If a Claude session would hold a message but cannot show an approval dialog,
  Patchbay returns `failed` before reading the authentication key or opening the pipe.
- **A room bus for many agents**: `hcb room` stores every message in an append-only log, fans it out
  to members that can be pushed (concurrently, at most 8 pushes at a time, so a slow cold wake never
  blocks members already online) and leaves the rest for `--wait` polling, and stops reply loops with
  a hop budget and an idempotency key.
- **Room governance in the monitor**: `hcb room ui` can create, configure and delete rooms in the
  window, pull local ten-tool sessions in or out, and configure each member's role, model,
  reasoning effort and push mode. Permission presets (`admin` / `member` / `observer`) plus fine-grained `canSend`,
  `canMentionAll` and `allowResume` switches are enforced by the backend, not just displayed; a
  configured Codex model is forwarded as `--codex-model` on explicit cold resume, and the optional
  member reasoning effort (`""` / `low` / `medium` / `high` / `xhigh` / `max`, where empty clears to
  automatic) is forwarded as `--codex-reasoning-effort <level>` (`codex exec -c
  model_reasoning_effort=<level>`). The monitor's `推理强度` picker under `模型` carries the note
  `Codex 冷唤醒实效，其余桌面工具以客户端当前设置为准`, and a non-empty value shows a `⚡ <level>`
  badge beside the model tag while saving never closes an expanded `<details>`. The monitor's
  `POST /api/rooms/<room>/send` returns at once (`status: "queued"`, `pendingFanout: true`) while a
  background daemon thread runs the parallel fan-out and writes the final receipt, which the UI
  pulls incrementally through the `receiptsRev` cursor.
- **App logos and custom avatars**: messages, member cards and `@` suggestions use offline official
  PNG icons for seven apps and built-in SVG fallbacks for other platforms. In a member's `⚙️ 配置`, upload PNG/JPEG/WebP/GIF
  up to 2 MiB; the decoded image is capped at 4096 px per side and 4 million pixels. Changes update
  existing message and member images without closing expanded details. The loopback API serves
  `GET /api/platform-icon/<platform>` and
  `POST /api/rooms/<room>/member-avatar`.
- **Dynamic local model discovery**: `GET /api/models` aggregates real model IDs per platform from
  the discovered ten-tool sessions' `model` fields plus read-only defaults from
  `~/.codex/config.toml`, `~/.codex/models_cache.json` (model slugs), the latest
  `~/.codex/sessions/**/rollout-*.jsonl` turn models, `~/.claude/settings.json` (`model` only), the
  latest 30 `~/.claude/projects/**/*.jsonl` `message.model` values (tail-read), recent
  `~/.zcode/cli/db/db.sqlite` message metadata, `~/.gemini/antigravity/antigravity_state.pbtxt`
  model fields and the latest 20 `~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl`
  `model` fields; a failing source degrades silently, synthetic/placeholder names are skipped, and no
  credential or `auth.json` file is read. Member `⚙️ 配置` renders the platform's dropdown and
  quick chips from this list (including the member's configured model), caches it in memory,
  refreshes with the catalog, and shows `未探测到该工具的本地模型，可直接手动输入` when no model is
  found for that platform.
- **Linear / Slack style room interactions**: `Ctrl+K` / `Cmd+K` (or the topbar `⌘K 命令`
  button) opens a frosted-glass command palette with fuzzy room switching and quick actions
  (`新建房间`, `拉人入群`, `管理当前房间`, `导出当前房间 Markdown`, `清空所有筛选`,
  `刷新房间与成员目录`). Messages expose a hover bar for reply (`↩ 引用回复`, forwarded as
  `replyTo` to `POST /api/rooms/<room>/send`), copy and one-click `只看 TA` sender filtering;
  the composer offers `@` mention autocomplete that auto-checks the recipient, and bodies render
  through a zero-CDN, escape-first Markdown renderer (fenced code blocks with language label and
  copy button, inline code, bold, `###` headings, lists). Left-rail rooms show red unread count
  badges from background polling (read `lastSeq` kept in memory and `localStorage`), and member
  cards clean `.m-cwd` through `cleanCwd()`.
- **Readable chat and global settings**: AI replies appear on the left and `user:ui` messages on the
  right in a blue-purple bubble. Machine-form recipient mentions display readable member names, and
  reply previews show the sender and a short excerpt; selecting one reveals and highlights its source.
  Messages over eight lines or 380 characters collapse by default and can be expanded without closing
  trace or receipt details. The topbar `⚙️ 设置` offers system/light/dark appearance, optional desktop
  notifications for new AI replies while the window is unfocused, long-message folding, and developer
  details. Settings persist in browser `localStorage`; unavailable or denied notification permission
  does not prevent chat use. No external CDN is required.
- **Optional Tauri v2 (Rust) desktop shell**: `desktop/` wraps the same local console in a native
  Tauri v2 window without touching the zero-dependency Python core. On launch it resolves the repo
  (`PATCHBAY_ROOT`, then `repoRoot` in `~/.hcb/desktop.json` recorded by `hcb room ui`, then walking
  up to `hcb.py`), allocates a free loopback port, starts
  `python hcb.py room ui --host 127.0.0.1 --port <port> --no-open` hidden (`CREATE_NO_WINDOW` on
  Windows; `PATCHBAY_PYTHON` overrides the interpreter), waits for `/api/rooms`, then navigates the
  webview to `http://127.0.0.1:<port>/`. A native tray icon offers `显示主窗口`, `重新加载` and
  `退出 Patchbay`; left-clicking restores the window, closing `X` hides it to the tray, and quitting
  kills and reaps the Python child on `RunEvent::Exit` so no orphan process remains. The window
  opens centered at 1360×860 (minimum 960×640) titled `Patchbay — 多智能体协作控制台`. Build with
  Rust 1.92+ (`cargo test` / `cargo build --release` in `desktop/src-tauri`; MSVC Build Tools on
  Windows). POSIX prefers `python3` and falls back to `python`, and home lookup accepts both
  `USERPROFILE` and `HOME`. The brand icon, multi-size `icon.ico`, NSIS header/sidebar bitmaps and
  Simplified Chinese/English installer languages are generated by the stdlib-only
  `desktop/scripts/gen-icons.py`. Cross-platform bundles are pinned by
  `tauri.windows.conf.json` (nsis/msi), `tauri.macos.conf.json` (dmg/app) and
  `tauri.linux.conf.json` (deb/appimage); `.github/workflows/release-desktop.yml` runs Python
  unittest and Rust `cargo test` on Ubuntu, macOS and Windows, builds Windows x64, macOS
  aarch64/x64 and Linux x64 bundles on `v*` tags (or `workflow_dispatch`), and uploads them to
  the GitHub Release. Future releases built from new `v*` tags will also attach
  `patchbay-<tag>-project.zip`, made from the tagged source with `git archive` and without `.git` or
  untracked build caches.
- **Self identity and reply envelope**: `hcb list --self` identifies the calling AI session;
  `hcb send` prefixes a single-line `[hcb from=... reply="hcb send ..."]` header for AI callers so
  the receiver can answer directly (plain terminals are left untouched).
- **Zero-escape input**: `hcb send` and `hcb reply` accept `--stdin` and `--message-file` for
  multi-line or heavily quoted text, and pass the body to child processes over stdin.
- **Zero infrastructure**: no server, no database, no daemon of its own, no third-party Python
  packages. The working tree contains 10,115 lines of standard-library Python across `hcb.py` and
  `native/*.py` (counted 2027-01-02 with `wc -l hcb.py native/*.py`).

## Current version

**v0.4.3** — 2027-01-02 — [Release v0.4.3](https://github.com/YangToCome/Patchbay/releases/tag/v0.4.3)

`python hcb.py --version` prints `hcb 0.4.3`. This release fixes Codex Desktop queue delivery
(`codex-queue`) when the `codex` CLI on PATH is an older build that rejects
`codex queue --thread …` (`unexpected argument '--thread'`, exit code 2): Patchbay retries the
same command with the registered OpenAI.Codex desktop CLI
(`Get-AppxPackage -Name OpenAI.Codex` → `app\resources\codex.exe`) and judges
`queued`/`sent` from that retry's structured receipt; other queue errors are never re-sent.
Prebuilt desktop bundles are attached to the GitHub Release
(`Patchbay_0.4.3_x64-setup.exe` NSIS, `Patchbay_0.4.3_x64_en-US.msi` MSI, portable
`patchbay-desktop.exe` for Windows; macOS `dmg`/`app` and Linux `deb`/`appimage` built by CI).
See [CHANGELOG.md](CHANGELOG.md) for the release history. Desktop CI is defined in
`.github/workflows/release-desktop.yml`.

## Requirements

- **Operating system**: the Python harness delivery layer targets Windows 10/11 (window
  enumeration and named pipes are Win32 APIs; the ACC and Codex paths are portable while the
  Claude pipe is Windows-only). The `hcb room ui` web console and the optional Rust desktop shell
  are tested and built on Windows, macOS and Linux in CI, with Chrome/Edge discovery on macOS and
  `google-chrome` / `chromium` / `microsoft-edge` lookup on Linux.
- **Python**: 3.9 or newer, standard library only. Nothing to `pip install`.
- **Prerequisites by channel** — install only what you use:
  - **Antigravity** — the desktop app installed and running.
  - **Codex** — `codex app-server --listen ws://127.0.0.1:4599` running in the background.
  - **Claude Desktop** — the Code tab session open (the pipe only exists while the session lives).
  - **`inbox` / `reply`** — ACC installed (`acc` on `PATH`) and this host attached as a participant.

## Install and run

Patchbay is not published to PyPI or any package manager; install it by cloning the repository.

```bash
git clone https://github.com/YangToCome/Patchbay.git
cd Patchbay
python hcb.py --version
python hcb.py --help
python hcb.py list
```

Optional — make `hcb` callable from anywhere (this is how it is meant to be used, since agents run
in project directories). Use the shim that matches your shell:

```bash
# Git Bash / WSL
mkdir -p ~/.local/bin
printf '#!/usr/bin/env sh\nexec python "%s/hcb.py" "$@"\n' "$PWD" > ~/.local/bin/hcb
chmod +x ~/.local/bin/hcb
```

```powershell
# Windows PowerShell / CMD
New-Item -ItemType Directory -Force "$env:USERPROFILE\.local\bin" | Out-Null
$shim = "$env:USERPROFILE\.local\bin\hcb.cmd"
"@echo off`r`npython `"$PWD\hcb.py`" %*" | Set-Content -Encoding ASCII $shim
```

Then add `%USERPROFILE%\.local\bin` to `PATH` (or `~/.local/bin` under Git Bash).

Quick run: `python hcb.py list` prints one line per discovered session; pick an id from that output
and run `python hcb.py send <id> "message"`. Sending into an Antigravity, Codex, or Claude session
reaches that harness and may consume model usage there.

### Upgrading

Patchbay is source-installed, so upgrading is a Git operation. Pin the latest released tag
(recommended for stable use):

```bash
git fetch --tags
git checkout v0.4.3
```

Or track `main` to pick up post-release commits:

```bash
git pull
```

There is no migration step and no on-disk state to convert; the harness stores belong to the
harnesses. Check [CHANGELOG.md](CHANGELOG.md) before moving between `0.x` versions.

### Desktop installers (Tauri v2 desktop client)

Prebuilt desktop bundles are published on the [v0.4.3 GitHub Release](https://github.com/YangToCome/Patchbay/releases/tag/v0.4.3):

| Platform | Assets |
|---|---|
| Windows | `Patchbay_0.4.3_x64-setup.exe` (NSIS installer, recommended), `Patchbay_0.4.3_x64_en-US.msi` (MSI package), `patchbay-desktop.exe` (portable executable) |
| macOS | `dmg` and `app` bundles for aarch64 and x64 (built by the release workflow) |
| Linux | `deb` and `AppImage` bundles for x64 (built by the release workflow) |

The desktop client is a native Rust shell around the local Python room console; it does not bundle
Python or the Patchbay sources. Install Python 3.9+ and keep a checkout of this repository (for
example `git clone https://github.com/YangToCome/Patchbay.git`). The shell resolves the checkout in
this order: `PATCHBAY_ROOT` (use `setx PATCHBAY_ROOT "<path-to-Patchbay>"` for an explicit override),
`repoRoot` in `~/.hcb/desktop.json` (written automatically by `hcb room ui` on startup, so an
installed client finds the checkout without an environment variable), then walking up from the
executable or current directory to `hcb.py`. Python is found as `python` on `PATH` (override with
`PATCHBAY_PYTHON`). The client starts `hcb.py room ui --no-open` on a random loopback port in the
background, opens the console once `/api/rooms` is ready, stays in the system tray when its window
is closed, and kills and reaps the Python child on exit. The NSIS installer built from this tree
ships the Patchbay brand icon, installer header and sidebar bitmaps, and Simplified Chinese and
English UI; the multi-size `.ico` and PNGs are generated by `desktop/scripts/gen-icons.py`. Windows
10 needs the WebView2 Runtime (Windows 11 ships it).

## Usage

| Command | What it does |
|---|---|
| `hcb --version` / `hcb -V` | Print `hcb <version>` from the runtime version source and exit `0`. |
| `hcb list` | One line per session: `agy <conversationId> …`, `codex <threadId> …`, `claude <sessionId> … perm=<permissionMode> inbound=<policy>`, `acc=<participant>`. `--json` prints the full discovery record, `--json-out <file>` also writes it, `--probe` adds per-session `agentapi` reachability checks (slow). `--self` prints only the calling AI session's deterministic identity (failed, exit `2`, when none can be proven). |
| `hcb send <id> "msg"` | Deliver into that session. Platform is inferred from the id (exact or unique prefix of at least six characters). `--resume` runs one turn on a Codex thread or wakes an unloaded Claude session (`--claude-resume <id>` is equivalent for Claude); this triggers the other agent's model and is deliberately *not* the default. `--from <platform:id>` / `--raw` control the reply envelope. `--stdin` or `--message-file <path>` read the body without shell quoting. Compatible explicit flags: `--agy`, `--codex`, `--codex-resume`, `--claude`. |
| `hcb inbox [participant]` | Read an ACC inbox without waking the peer. Omit `participant` to resolve it from the current directory. `--wait N` blocks up to `N` seconds; `--cwd DIR` pins the workspace directory. Alias: `receive`. |
| `hcb reply <messageId> "msg"` | Reply as the recipient of an ACC message. Workspace and identity are looked up from the local ACC event log. The legacy form `hcb reply <participant> <messageId> "msg"` remains supported; `--cwd DIR` overrides workspace lookup; `--stdin` / `--message-file` supply the body. |
| `hcb room <subcommand>` | Multi-agent room bus (alias `group`). `create <room> [--topic "..."] [--members p1:id1,...] [--max-hops 4]` creates or updates a room; `join <room> [member...]` and `leave <room> [member...]` manage members (omit the member to use your own detected identity, `--no-push` marks a pull-only member); `list [--json]` lists rooms; `info <room>` shows members and cursor progress; `send <room> [message]` broadcasts or directs a message (`--to`, `--reply-to`, `--idempotency-key`, `--no-push`, `--resume`); `inbox <room> [--member p:id] [--since N] [--wait N] [--ack]` reads increments; `history <room> [--since N] [--limit N]` replays the log; `ui [room] [--port 0] [--host 127.0.0.1] [--no-open] [--once]` (aliases `view`, `window`) starts the read-only local monitor window. |

`send`, `inbox` and `reply` print a JSON object with `ok`, `action` and `status`; `send` also
carries `channel` once a delivery channel is selected. `detail` is a message string or a structured
object, carrying `detail.reason` on classified failures and `detail.delivery` for verdict nuance.
`hcb list --json` (and `--json-out <file>`) prints the discovery record: `generatedAt`,
`antigravity`, `codex`, `claude`, `accBindingsTotal`, and `acc.openSessions`; sessions matching the
caller get `self=true`. `hcb list --self` uses the `ok` / `action` / `status` envelope instead.

| Field | Where it appears | Meaning |
|---|---|---|
| `ok` | `send`, `inbox`, `reply`, `list` | Boolean success flag; `true` for `sent`, `queued`, `received`, and the `--self` list result. |
| `action` | all JSON action results | `send`, `receive` (for `inbox`), `reply`, or `list`. |
| `status` | all JSON action results | Verdict: `sent`, `queued`, `received`, `failed`, `unknown`, or `self` for `hcb list --self`; see the status table below. |
| `channel` | `send` | Delivery channel: `agentapi`, `codex-daemon`, `codex-exec-resume`, `codex-queue`, or `claude-pipe`. |
| `target` | `send`, failed `list --self` | Resolved conversation, thread, session, or message id. |
| `detail` | `send`, `inbox`, `reply`, failed `list` | Human-readable string or structured object; carries the machine-readable fields below. |
| `detail.reason` | classified failures or holds | Examples: `daemon_unreachable`, `codex_not_loaded_reopen_to_view`, `claude_session_unloaded`, `cross_session_refused`, `claude_desktop_inbound_held_unsupported`, `cross_project_denied`, `language_server_unreachable`, `claude_inbound_held`. |
| `detail.delivery` | `send` verdict nuance | Channel-level evidence: `accepted`, `queued_on_busy_session`, `dropped_or_unapprovable`, `held_for_approval`, `held_by_policy`, `resumed_turn`, or `resume_timeout`. |
| `detail.visibleInDesktop` | cold `codex-exec-resume` sends and cold CLI `--resume` sends (ZCode, WorkBuddy, DSH, OpenCode) | `false` means Desktop display is not confirmed; reopen the thread or session to check the message. Cold CLI receipts also carry `reason=<platform>_cold_resume_reopen_to_view` and a Chinese `note`; live `codex-queue` receipts omit this cold-thread field. |
| `claude.sessions[]` | `hcb list --json` | `crossSessionInbound` is the policy from visible settings, or `null`. `inbound` includes the mode default (`accept`, `hold`, `refuse`); `entrypoint`, `kind` and `supportsHoldDialog` describe the host. |
| `self` | `hcb list --self`; matching sessions in `list --json` | Under `--self`, the identity object (`platform`, `id`, `confidence`, `source`; Claude records add `pid`, `cwd`, `name`, `permissionMode`, `hostSessionId`). In discovery records, matching entries get `self: true`. |
| `acc.openSessions` | `hcb list --json` | Open ACC identities (`participant`, `workspaceId`, `harness`, `checkoutRoot`). |
| `antigravity`, `codex`, `claude` | `hcb list --json` | Discovery blocks; `codex.daemonReachable` and `antigravity.desktopEndpoint.alive` expose channel reachability, and `self` marks the calling session. |
| `count`, `messages` | `inbox` | Number of messages returned and their `messageId`, `fromParticipantId`, `subject`, `body`, `sentAt`, `bodyBytes` fields. |
| `participant`, `workspace` | `inbox`, `reply` | ACC identity used and the workspace directory resolved for attach. |
| `inReplyTo` | `reply` | The `messageId` that was answered. |
| `candidates`, `raw` | failures / empty `inbox` | `candidates` lists ambiguous ids or missing ACC identities; `raw` preserves unstructured output when no structured result could be parsed. |
| `deliveries` | `room send` | Per-member delivery array: `member`, `delivery` (`sent`, `queued`, `failed`, `unknown`, `stored_for_pull`, `stored_pull_only`), plus optional `channel` and `detail`. |
| `seq`, `eventId` | `room send`, `room inbox`, `room history` | The room's monotonic message number and the event id that `--reply-to` refers to. |
| `hop`, `maxHops`, `callerChain` | `room send`, `room inbox` | Anti-loop budget: reply depth, the room's limit, and the chain of senders that produced the message. |
| `idempotencyKey` | `room send`, `room inbox` | Caller-supplied de-duplication key; a repeated `(from, key)` returns the existing event with `detail.deduped = true`. |
| `nextSeq` | `room inbox` | The highest sequence number returned, so a caller can resume from it. |

### Examples: self identity, envelopes and zero-escape input

```bash
# Self identity: deterministic, never guessed; exit code 2 when unprovable
hcb list --self
hcb list --self --json

# Reply envelope: AI callers get a single-line header; set or suppress it explicitly
hcb send <id> "message" --from claude:<sessionId>
hcb send <id> "message" --raw

# Zero-escape input: multi-line and quoted text over stdin or a file
hcb send <id> --stdin < message.txt
hcb send <id> --message-file message.txt
hcb reply <messageId> --stdin < reply.txt
```

**Replying.** There are two reply paths. A message delivered by `hcb send` from an AI session starts
with a one-line envelope `[hcb from=<platform>:<id> reply="hcb send <id> \"...\""]`; answer it with
`hcb send <id> "..."`. A message read from `hcb inbox` carries an ACC `messageId`; answer it with
`hcb reply <messageId> "..."`. Plain human terminals do not get an envelope.

| status | Meaning | Exit code |
|---|---|---|
| `sent` | Accepted with a structured receipt, exit code `0`, or direct Claude idle acceptance | `0` |
| `queued` | Queued behind an active turn (agentapi, Codex daemon, Codex desktop queue, or busy direct Claude session) | `0` |
| `received` | `inbox` returned messages | `0` |
| `self` | `hcb list --self` proved the calling session's identity | `0` |
| `failed` | Rejected or unreachable; see `detail` / `detail.reason` (e.g. `claude_session_unloaded`, `cross_session_refused`, `daemon_unreachable`) | `2` |
| `unknown` | Delivery is unconfirmed. Do not resend automatically: a held message may still be released. | `3` |

### Claude inbound checks

Read `inbound=` in `hcb list` before sending. `accept` allows a direct attempt; `refuse` returns
`cross_session_refused` without a write. A hold depends on the receiver:

- **`hold(no-dialog)`**: Claude Desktop has no cross-session approval dialog. HCB also treats IDE,
  SDK and non-interactive hosts as unable to prompt. It returns `failed` (exit `2`,
  `claude_desktop_inbound_held_unsupported`) without reading the key or opening the pipe.
- **`hold(terminal)`**: only the interactive terminal can show the default approval dialog.
  Without new activity, HCB returns `unknown` / `held_for_approval`. The dialog normally expires
  after 5 minutes (`dialogExpiry`); this is not the HCB observation window.
- **`hold(policy)`**: the terminal is holding messages by setting, not awaiting a click. HCB returns
  `unknown` / `held_by_policy`. Explicit holds do not expire on that timer; an effective `accept`
  releases them.

For the default `bypassPermissions` hold, switch the receiver to **Auto**. If you trust all peers,
`{"crossSessionInbound":"accept"}` in `~/.claude/settings.json` opts in for the whole user account.
Check `.claude/settings.json` and `.claude/settings.local.json` for stricter rules: they can restrict
but not grant access. Resolve explicit holds or invalid values first; `refuse` takes precedence.
See [Claude Code's inbound rules](https://code.claude.com/docs/en/settings-reference#crosssessioninbound).

In our test with Claude Desktop `20.3155.1.0` and Claude Code `2.1.358`, the user-level `accept`
setting took effect immediately in a running `bypassPermissions` session without reopening the tab.

### Rooms: multi-agent broadcasts

Room `--resume` permits cold starts per recipient. Live Claude sessions still use the pipe;
only unloaded sessions use resume. Codex tries the daemon first, then the official `codex queue`
channel when the thread is open in Codex Desktop 0.180+; `--resume` falls back only if the daemon is
unreachable or does not know the thread, and cold-wakes closed threads. A cold `codex-exec-resume`
receipt sets `detail.visibleInDesktop=false` and `detail.reason="codex_not_loaded_reopen_to_view"`;
a successful local CLI/rollout result does not confirm Desktop display, so reopen the thread to check
the message. Live `codex-queue` receipts do not carry this marker. Without `--resume`, a cold Codex
member (no daemon, no desktop lock) is recorded as `stored_for_pull`. Cold CLI `--resume` sends for
ZCode, WorkBuddy, DSH and OpenCode write into the session store and exit; their `sent` receipts
also set `detail.visibleInDesktop=false` with
`detail.reason="<platform>_cold_resume_reopen_to_view"` and a Chinese `note`, because an
already-open desktop window does not hot-refresh. Room fan-out pushes to multiple members
concurrently (at most 8 worker threads) and keeps the returned `deliveries` in member order, so
one slow cold wake no longer blocks online Antigravity or Claude members. Timeouts never trigger a
second attempt. Cold starts strip inherited session IDs. Use the recipient-specific `--from` in the
reply envelope.

A room is a directory under `~/.hcb/rooms/<room>/` with an append-only `events.jsonl`. Every message
is stored first, then fanned out: members with a live channel get it pushed, members without one
(a PI-Desktop or MiniMax session, an unmounted cold session) are recorded as `stored_for_pull` and
pick it up with `hcb room inbox <room> --wait 60 --ack`.

```bash
# create a room and let members join with their own detected identity
hcb room create demo --topic "release review" \
  --members "claude:<id>@主控,agy:<id>@审查员,pi:<id>"
hcb room join demo                 # join as the calling session (detected identity)
hcb room join demo --role 执行者   # join with an explicit collaboration role
hcb room join demo --no-push       # join as a pull-only member
hcb room role demo claude:<id> 首相 # set or change a member's role later

# broadcast to everyone, or direct one member, or answer a specific event
hcb room send demo "starting the review"
hcb room send demo "your part?" --to "pi:<id>"
hcb room send demo "answering" --reply-to evt_1a2b3c4d5e6f7890
hcb room send demo "my verdict" --role 主控

# pull side: block for new messages and advance the cursor
hcb room inbox demo --wait 60 --ack
hcb room history demo --limit 20
```

Two rules keep a room from becoming a ping-pong loop: a reply inherits its parent's hop counter
(`--reply-to` sets `hop = parent.hop + 1` and appends the sender to `callerChain`), and a message
beyond `maxHops` is refused with `detail.reason = "hop_limit_exceeded"`; and `--idempotency-key`
makes a repeated `(from, key)` return the existing event with `detail.deduped = true` instead of
pushing twice.

### Standalone room window: `hcb room ui`

`hcb room ui [room]` (aliases `view` and `window`) starts a local loopback HTTP server bound to
`127.0.0.1` on a random free port and opens a standalone Edge/Chrome `--app` window (falling back
to the default browser when neither exists). The offline page template lives in
`native/room_ui_page.html` and is loaded into `room_ui.PAGE_HTML`; it has no external assets.
The window replays the full history from `seq=1`,
polls incrementally without resetting open folds, and merges the persisted fan-out deliveries
from `~/.hcb/rooms/<room>/receipts.jsonl`. Each message has collapsed execution details for the
sender's native trace (thinking, tool calls, outputs) and collapsed delivery receipts; the
right-hand member drawer expands complete traces for all ten platforms. On windows narrower than
1080px the drawer starts collapsed as an overlay with an explicit `✕ 收起` button, and the
`--app` window opens at a comfortable 1360×860 size. Every detail and step is
collapsed by default and opens only on click. Only room-scoped member traces are served (there is
no global ad-hoc trace endpoint), unloaded Claude members are enriched read-only from
`~/.claude/projects/**/<sid>.jsonl`, and per-message trace windows are capped at a 10-minute
lookback with turn focus for large windows; time bounds are validated before being sent and an
empty window offers a one-click fallback to the member's latest 30 steps. Each message card leads
with an eye-catching role badge (for example `🎯 主控` or `⚖️ 首相（工程侧）`) and the full tool
name (`Antigravity`, `Claude Code`, `Codex`, `WorkBuddy`, …), with the session title, short id and
timing demoted to a secondary row. When a member has no explicit role, the UI derives one from the
room's first broadcast (`发起人 / 主控`), built-in `roles/huanguan` / `roles/shouxiang` protocol
markers, or its push mode (`协作成员` / `拉取成员`). The top role filter pills narrow the timeline to
one role. The left rail adds `+ 新建房间` with a filtered local ten-tool session picker; the room
header adds `⚙️ 管理房间` for Topic/maxHops and a typed-name deletion danger zone; the member drawer
adds `+ 拉人入群` and each member card shows a role badge, a permission-tier badge (`👑 主控` /
`🤝 协作` / `👁️ 只读`) and a model tag (`🧠 gpt-5.4` or `🧠 客户端默认`). Its `⚙️ 配置` drawer edits
role, model, push and the four permission switches; `保存配置` / `移出房间` update in place without
closing open folds. The loopback API adds `GET /api/catalog` (a credential-free local session
whitelist) plus `POST /api/rooms`, `/config`, `/delete` (typed `confirm`), `/members`
(`add` / `remove`) and `/member-config`; the original `/member-role` remains compatible.
`send_event` rejects silenced senders and unauthorized broadcasts, and `fan_out` refuses to
cold-wake members whose `allowResume` is off.
The bottom composer posts human messages as `user:ui` (shown as `👤 人类指挥官` / `Web 监控台`)
through the loopback-only `POST /api/rooms/<room>/send` endpoint. It validates the room, a non-empty
body capped at 32 KiB, member-only targets, role and JSON types. Its recipient area
(`#composerTargets`) is a multi-select checkbox chip group: `全体成员（广播）` is checked by
default, every joined member is listed with their role badge and full tool name, selecting a member
clears broadcast, selecting broadcast clears members, and an empty selection also means broadcast.
The author field is named `我的署名` (`默认: 人类指挥官`). Two explicit switches replace the old
save-only option: `实时推送给在线成员` (checked by default; unchecking sends `noPush=true` and shows
`仅记录到群聊，不通知任何 AI`) and `唤醒离线成员 (WorkBuddy/冷Codex)` (unchecked by default and
enabled only while live push is on). Checking wake sends `resume=true`; the backend accepts it only
with `noPush=false` and `fan_out` still refuses to cold-wake members whose `allowResume` permission
is off. Successful sends append incrementally without closing open folds. The send endpoint
answers immediately: the event is written synchronously (permission, hop and payload guards still
return 400/403 at once); with `noPush=true` the `stored_pull_only` receipt is written
synchronously, while live push returns `status: "queued"` and `pendingFanout: true` and appends a
`投递中…` receipt placeholder. A background daemon thread then runs the parallel `fan_out()` and
appends the final receipt. Each 1.5s poll carries `receiptsRev` (the number of `receipts.jsonl`
records already seen) and `GET /api/rooms/<room>` returns `receiptsUpdated` for records appended
since; the page patches only `.msg-receipts .fold-body` on existing cards and never closes an
open `<details>`. When `detail.visibleInDesktop` is `false`, the receipt hint shows `detail.note`
first (falling back to the default Chinese reopen hint), so cold-resume receipts explain why the
desktop window still shows nothing. A keyword search box
beside the role pills combines with the active role filter and matches message body, sender name or
role. A second filter row adds Agent-tool pills (`#platFilterBar`: `全部工具` plus every tool present
in the room) that stack with both the role filter and the keyword search. The console uses an Apple
macOS/HIG visual language: system gray layers with Apple System Blue (`#0a84ff` dark / `#007aff`
light), a glass `.topbar` and `.modal` (`backdrop-filter: blur(20px) saturate(180%)`, `0 24px 60px
rgba(0,0,0,0.45)` shadow, 12/16/999 px radii), an `-apple-system` / `SF Pro Text` font stack, thin
custom scrollbars and focus rings (`0 0 0 3px rgba(10,132,255,0.28)`), with blue primary buttons
for create/add/send/save. The new-room and add-member modals add a `.catalog-plat-bar` of Agent-tool
pills (`全部 (N)` plus one counted pill per tool) that narrows the catalog together with the search
box, render each session as a two-line row (checkbox, soft platform tag, full title and a
green/grey state-dot pill / cleaned cwd via `cleanCwd` plus short id) and show `已选 N 个会话` in
the footer. `导出 MD` downloads the current room (room name, topic, every message with `#seq`, role, full
tool name, time and body) as Markdown using a browser `Blob` and `URL.createObjectURL`, with no
backend write.
`--no-open` serves
without launching a window and
prints one JSON line with `status: "serving"`; `--port` and `--once` support automation.

```bash
hcb room ui live-chat              # standalone desktop window
hcb room ui live-chat --no-open    # serve only and print a JSON line
```

### Optional Tauri v2 desktop shell (`desktop/`)

The repository ships an optional native shell under `desktop/` built with **Tauri v2** (Rust). It
does not replace the Python CLI or the `hcb room ui` launcher; it reuses the exact same local web
console inside a WebView2 window and adds a system tray. The Python test suite and runtime stay
dependency-free — Rust is only needed to build or run this shell.

```bash
# Prerequisites: Rust 1.92+ (cargo); MSVC Build Tools on Windows, webkit2gtk/gtk dev packages on Linux
cd desktop/src-tauri
cargo test                         # pure-Rust unit tests: python3 fallback, desktop.json path, port, args, HTTP probe, kill+wait
cargo build --release              # produces target/release/patchbay-desktop(.exe)
target/release/patchbay-desktop    # or: cargo run
```

At startup the shell finds `hcb.py` via `PATCHBAY_ROOT`, then `repoRoot` in `~/.hcb/desktop.json`
(written by `hcb room ui`), then by walking up from the executable / current directory, binds
`127.0.0.1:0` to pick a free port, and spawns
`python hcb.py room ui --host 127.0.0.1 --port <port> --no-open` with no console window on Windows
(`CREATE_NO_WINDOW`). Once `GET /api/rooms` answers `200`, the main window (1360×860, minimum
960×640, centered, title `Patchbay — 多智能体协作控制台`) navigates to `http://127.0.0.1:<port>/`
and shows the full room console. A tray icon exposes `显示主窗口`, `重新加载`, `退出 Patchbay` and a
left click restores/focuses the window; clicking the window close button hides it to the tray while
the background bus keeps running. Choosing `退出 Patchbay` (or any `RunEvent::Exit`) kills and
`wait()`s the Python child so no orphan process is left behind. Override the interpreter with
`PATCHBAY_PYTHON`; when moving the executable away from the repo, point `PATCHBAY_ROOT` at the
directory containing `hcb.py` or run `hcb room ui` once so `~/.hcb/desktop.json` records the
checkout. Brand assets (`desktop/src-tauri/icons/`) are generated by
`python desktop/scripts/gen-icons.py` and wired into `bundle.icon` and `bundle.windows.nsis`. Cargo
build output (`desktop/src-tauri/target/`) is git-ignored.

On POSIX the shell's Python probe checks `PATH` for `python3` before falling back to `python`;
`PATCHBAY_PYTHON` still overrides both, and home lookup accepts `USERPROFILE` or `HOME`. Platform
overlays pin `bundle.targets`: `tauri.windows.conf.json` (`nsis`, `msi`), `tauri.macos.conf.json`
(`dmg`, `app`) and `tauri.linux.conf.json` (`deb`, `appimage`); run `npx --yes @tauri-apps/cli@2
build` in `desktop/` for the host platform. The `hcb room ui` launcher likewise finds Chrome/Edge
on Windows, `/Applications/Google Chrome.app` or `Microsoft Edge.app` on macOS, and
`google-chrome` / `chromium` / `microsoft-edge` on Linux, falling back to `webbrowser.open`.
`.github/workflows/release-desktop.yml` runs the Python and Rust test suites on Ubuntu, macOS and
Windows; on `v*` tags (or manual `workflow_dispatch`) the `build-desktop` matrix builds Windows
x64, macOS aarch64/x64 and Linux x64 bundles and publishes them to the GitHub Release.

## How it works

```
                        ┌────────────────────────────────────────┐
     your shell ───────▶│  hcb  list / send / inbox / reply / room│
                        └──────┬─────────────────┬───────────────┘
                               │                 │
        ┌──────────────────────┘                 └──────────────────────┐
        ▼                                                               ▼
 native/native-sessions.py                                  native/native-send.py
 "what is running"                                          "put bytes in the right door"
   • Antigravity conversation DB                              • Antigravity → agentapi HTTP
   • Codex rollout files + thread store                       • Codex       → app-server WS / desktop queue
   • OS windows (EnumWindows) + ACC identity bindings
   • native/native-harnesses.py: WorkBuddy / DSH / ZCode
     / OpenCode / StepCode / PI-Desktop / MiniMax (read-only)

 native/native-claude.py                native/room.py
   • Claude sessions/<pid>.json           • ~/.hcb/rooms/<room>/events.jsonl
   • Claude      → named pipe             • fan-out, hop budget, cursors, --wait
```

`list` resolves three layers that the harnesses keep separate: an OS window, an internal conversation
(Antigravity conversation / Codex thread / Claude session), and a messaging identity (ACC participant).
`send` resolves the platform from the id itself — it reads the authoritative local store, never a
guess — then hands off to the channel that can actually reach that session. For the seven harnesses
without a live door, the same resolution decides between a cold wake (`--resume`), a pull-only
verdict, and the room bus.

## Design rules

1. **Never guess an identity.** Every resolution reads an authoritative local data source (conversation
   DB, rollout file, session registry, ACC event log). When two candidates match, it lists them instead
   of picking one.
2. **Structured verdicts only.** `sent / queued / failed / unknown` come from JSON receipts, delivery
   enums and exit codes — never from sniffing substrings in human-readable output. This one has teeth:
   the `codex-sendmessage` CLI exits `0` on "no matching session".
3. **`unknown` never retries.** An ambiguous result stays ambiguous. Silent re-send of a message into
   someone's context is worse than a failed command.
4. **Five verbs, no infrastructure.** No server, no database, no daemon of ours, no third-party Python
   packages. The Python source you install is the code that runs.
5. **Read the stores, never the secrets.** Discovery opens every SQLite file in `mode=ro` and closes
   the connection in a `finally`; OpenCode is queried through its CLI instead of its database; no
   credential file (`*.key`, `auth.json`, tickets) is ever read. A harness that needs a secret only
   works when you hand the secret over explicitly (`HCB_STEPCODE_COOKIE`).
6. **No door, no delivery.** When a harness has no inbound channel, Patchbay says so
   (`pi_pull_only`, `minimax_pull_only`, `*_requires_resume`) and points at the room bus. It never
   fabricates a `sent`.
7. **Ask the installer where it lives.** Cold-wake CLIs are located through the Windows uninstall
   registry (`DisplayName` → `InstallLocation`), never by guessing paths or scanning the disk; when
   a tool is not installed, the channel reports `*_cli_unavailable` instead of pretending.

## Configuration

Patchbay has no configuration file. Behaviour is controlled by CLI flags and by the local stores the
harnesses publish under the user profile:

| Store | Default location |
|---|---|
| Antigravity | `~/.gemini/antigravity/` (`conversation_summaries.db`, `daemon/hub_*.json`) |
| Codex | `~/.codex/sessions/`, `~/.codex/thread-writer-locks/`, `~/.codex/queue_1.sqlite`, and the local `app-server` on `ws://127.0.0.1:4599` |
| Claude Desktop | `~/.claude/sessions/<pid>.json` and `<pid>.<hash>.key` |
| ACC | `~/AppData/Local/acc/workspaces/` |
| WorkBuddy | `~/.workbuddy/workbuddy.db`, `~/.workbuddy-ai/workbuddy.db`, `~/.workbuddy/sessions/<pid>.json` |
| DSH | `~/.dsh/storages/session_projcache.json`, `~/.dsh/sessions/**/` |
| ZCode | `~/.zcode/cli/db/db.sqlite`, `~/.zcode/v2/tasks-index.sqlite` |
| MiniMax | `~/.minimax/v2/sqlite/runtime-state.sqlite` |
| OpenCode | `opencode-cli api session.list` (the local database is never opened) |
| StepCode | `~/.stepcode/agent/index/session-search.v1.db`, `~/.stepcode/agent/sessions/**` |
| PI-Desktop | `~/.pi-desktop/pi.sqlite` |
| Room bus | `~/.hcb/rooms/<room>/` (override the root with `HCB_HOME`) |
| Installed programs | Windows uninstall registry (`HKCU`/`HKLM\...\Uninstall`) — the install directory of WorkBuddy, DSH, ZCode, OpenCode, StepCode and Node.js |

| Item | Default | Notes |
|---|---|---|
| Identity prefix minimum | 6 characters | Shorter prefixes are never matched |
| `hcb list` mode | fast | `--probe` adds per-session `agentapi` reachability checks (8 s timeout each) |
| `hcb list` process timeout | 240 s | Timeout returns `failed` JSON, exit `2` |
| `hcb inbox --wait` | 15 s | Inbox call timeout is `max(60, wait + 30)` s |
| `hcb send` process timeout | 330 s (Claude / `native-send.py`) | Timeout returns `unknown` JSON, exit `3` |
| `hcb room` hop budget | 4 (`--max-hops`) | A reply beyond the budget is refused with `hop_limit_exceeded`, exit `2` |
| `hcb room inbox --wait` poll | 0.5 s | The event log's size and mtime are polled, not the whole file |
| `hcb room` storage | `~/.hcb/rooms/<room>/` | `HCB_HOME` overrides the root; `meta.json` and cursors are written atomically; fan-out deliveries go to `receipts.jsonl` |
| Antigravity `agentapi` send timeout | 30 s | |
| Codex daemon send timeout | 60 s | |
| Codex `--resume` timeout | 300 s | Timeout returns `unknown`; rollout files are re-checked |
| Codex desktop queue settle | 2.0 s | Polls `queued_items` (`mode=ro`) and rollout growth every 0.15 s |
| Claude pipe auth settle | 0.8 s | Then read-only liveness polling every 0.1 s up to 2.5 s |
| Claude hold observation window | 1.2 s | Interactive terminal default holds only: a transition to busy or an increase in `updatedAt` counts as activity |
| Claude `--resume` timeout | 300 s | Timeout returns `unknown`; transcript `(mtime, size)` is re-checked |
| Codex discovery cap | 25 newest threads | Older threads are not listed |
| `hcb list` text caps | 15 Codex lines / 10 Claude lines | `--json` returns the full set |

The experimental `wsl/` scripts additionally read `WIN_USER`, `WSL_NODE`, `ACC_MCP_JS`,
`ACC_DATA_HOME`, `ACC_MCP_WORKSPACE`, `ACC_MCP_PARTICIPANT`, and `ACC_RPC_TIMEOUT_MS`; they are not
required for normal use.

## Project structure

```
.
├── .github/
│   └── workflows/release-desktop.yml
├── .gitattributes
├── .gitignore
├── CHANGELOG.md
├── CONTRIBUTING.md
├── LICENSE
├── README.md
├── README.zh-CN.md
├── hcb.py
├── desktop/                      # optional Tauri v2 (Rust) desktop shell
│   ├── dist/index.html           # self-contained startup splash
│   ├── package.json
│   ├── scripts/gen-icons.py      # stdlib-only brand icon / NSIS bitmap generator
│   └── src-tauri/
│       ├── Cargo.toml
│       ├── tauri.conf.json,tauri.windows.conf.json,tauri.macos.conf.json,tauri.linux.conf.json
│       ├── build.rs
│       ├── capabilities/default.json
│       ├── icons/icon.png,icon.ico,32x32.png,128x128.png,128x128@2x.png,nsis-header.bmp,nsis-sidebar.bmp
│       └── src/main.rs,lib.rs
├── docs/
│   └── JOURNAL.md
├── native/
│   ├── native-claude.py
│   ├── native-harnesses.py
│   ├── identity_env.py
│   ├── native-send.py
│   ├── native-sessions.py
│   ├── room.py
│   ├── room_ui.py
│   ├── room_ui_avatars.py
│   ├── room_ui_icons.py
│   ├── room_ui_page.html
│   └── traces.py
├── roles/
│   ├── huanguan/SKILL.md
│   └── shouxiang/SKILL.md
├── scripts/
│   └── install-skills.py
├── skill/
│   ├── SKILL.full.md
│   ├── SKILL.md
│   └── SKILL.min.md
├── tests/
│   ├── support.py
│   ├── test_claude_verdict.py
│   ├── test_cli.py
│   ├── test_codex_queue.py
│   ├── test_desktop.py
│   ├── test_docs_contract.py
│   ├── test_envelope_self_stdin.py
│   ├── test_identity.py
│   ├── test_review_hardening.py
│   ├── test_rollout_and_hub.py
│   ├── test_room.py
│   ├── test_room_ui.py
│   ├── test_sessions.py
│   ├── test_traces.py
│   ├── test_ten_harnesses.py
│   ├── test_ten_harnesses_send.py
│   └── test_version.py
└── wsl/
    ├── acc-wsl-probe.mjs
    └── wsl-setup-and-test.sh
```

Local generated artifacts are gitignored and not part of the distribution: `__pycache__/`,
`*.py[cod]`, `*.log`, and evidence snapshots such as `.inbox.txt`, `inbox-*.json`, `hist-*.json`,
`attach-*.json`, and `*-snapshot.json`.

## Dependencies and development

- **Runtime dependencies**: Python 3.9+ standard library only.
- **Development dependencies**: none beyond the standard library (`unittest`, `tempfile`,
  `unittest.mock`).
- **Working-tree test suite**: 505 cases (counted 2027-01-02 with `python -m unittest discover -s tests`).

```bash
python -m unittest discover -s tests -v
python -m py_compile hcb.py native/native-send.py native/native-claude.py native/native-sessions.py native/native-harnesses.py native/room.py native/room_ui.py native/room_ui_avatars.py native/room_ui_icons.py native/traces.py scripts/install-skills.py
git diff --check
```

Repository rules (stable branch, scopes, merge topology, gates) are in
[CONTRIBUTING.md](CONTRIBUTING.md).

## Core terms

| Term | Meaning | Where it lives |
|---|---|---|
| Harness | An AI coding app whose native session Patchbay talks to (Antigravity, Codex, Claude Desktop). | `native/` |
| Session / conversation / thread | One native conversation: Antigravity `conversationId`, Claude `sessionId`, Codex `threadId`. | `native/native-sessions.py`, `native/native-claude.py` |
| Channel | The transport used for one delivery: `agentapi`, `codex-daemon`, `codex-queue`, `codex-exec-resume`, `claude-pipe`. | `native/native-send.py`, `native/native-claude.py` |
| ACC / participant | agents-can-communicate, the shared file-backed message store; a participant is an identity on that bus. | `hcb.py`, `acc` CLI |
| Reply envelope | Single-line `[hcb from=<platform>:<id> reply="hcb send <id> \"...\""]` header added to AI-session sends so the receiver can answer directly. | `hcb.py` (`_with_envelope`) |
| Self identity | Deterministic `(platform, id)` match of the calling process's environment against local registries; never guessed. | `hcb.py` (`detect_self`) |
| Verdict | Structured delivery result: `sent`, `queued`, `received`, `failed`, or `unknown`. | `hcb.py`, `native/*` |
| Rollout / transcript | The harness's on-disk session log used as evidence (Codex `rollout-*.jsonl`, Claude `<sessionId>.jsonl`). | `native/native-send.py`, `native/native-claude.py` |
| Room | A shared multi-agent bus directory `~/.hcb/rooms/<name>/` holding members, an append-only event log and per-member cursors. | `native/room.py` |
| Hop / `callerChain` | The anti-loop budget of a room: reply depth, the room limit, and the chain of senders behind one message. | `native/room.py` |
| Pull-only member | A member with no inbound door (PI-Desktop, MiniMax) that receives room messages by polling `hcb room inbox --wait`. | `native/native-harnesses.py` |

## Supported harnesses and platforms

Measured on one Windows 11 machine against real harness builds. Honest rather than aspirational.

| Platform | Use | Channel | Role | Support level | Tested prerequisites |
|---|---|---|---|---|---|
| **Antigravity Desktop** | Discover conversations and inject into the live desktop session | Local HTTP `agentapi` on the language server; hub metadata in `~/.gemini/antigravity/daemon/hub_<port>.json` | Native desktop harness | ✅ Messages appear in the native window and the agent handles them there | Desktop app running with a live hub (PID and port checked); same-project rule applies to sends originating inside Antigravity (`cross_project_denied`) |
| **Codex Desktop / CLI** | Discover threads and deliver a message or run one explicit turn | `app-server` WebSocket daemon on `ws://127.0.0.1:4599` (`codex-daemon`); official `codex queue` for a thread open in Codex Desktop 0.180+ (`codex-queue`); explicit `--resume` through `codex exec resume` (`codex-exec-resume`) | Native harness, desktop + CLI | ✅ Delivery to threads closed in the desktop app; ✅ live delivery to a thread open in Codex Desktop 0.180+ via `codex-queue` (`sent` when consumed, `queued` while the current turn is busy); ❌ cold threads without daemon stay `daemon_unreachable` unless `--resume` | Daemon running for plain `send`; Codex CLI 0.180+ for `codex queue`; `codex` CLI and rollout files present for `--resume` |
| **Claude Desktop (Code tab)** | Discover Code-tab sessions, deliver over the per-session pipe, or wake an unloaded session | Per-session named pipe `\\.\pipe\LOCAL\cc-msg-*` (`claude-pipe`); explicit `--resume` through `claude -p --resume` | Native desktop harness | ✅ End-to-end verified by the peer's reply; permission-aware verdicts; unloaded tabs fail with `claude_session_unloaded` until `--resume` | Direct send needs a live pipe and `inbound=accept`. `hold(no-dialog)` fails before authentication; there is no Desktop approval button |
| **ACC bus** | Read an inbox without waking a peer and reply to recorded messages | Shared file-backed ACC store through the local `acc` CLI | Cross-harness message bus | ✅ Inbox and reply verified | `acc` on `PATH`; this host attached as a participant (workspace resolved from local session records and events) |
| **WorkBuddy** | Discover sessions from `workbuddy.db`; cold-wake one on request | `node <runner> -p --resume <id> --output-format json -- <prompt>` (only with `--resume`; body as the positional argument after `--`, session cwd and both `CODEBUDDY_CONFIG_DIR` / `WORKBUDDY_CONFIG_DIR` set; an exit-0 run that does not grow the session `.jsonl` returns `failed` (`workbuddy_resume_no_session_growth`)). `<runner>` is the WorkBuddy/WorkBuddyAI bundled `codebuddy-lite-wb.mjs` or global npm `@tencent-ai/codebuddy-code/dist/codebuddy-lite-wb.mjs` whose `product.json` auth file (`%LOCALAPPDATA%\CodeBuddyExtension\Data\Public\auth\<product>.info`, metadata checked only) is freshest; missing matching auth fails before spawn (`workbuddy_cli_unauthenticated`) with a Chinese hint naming node, runner, product, auth file/dir and config dir | External harness | ✅ Discovery verified; 🟡 cold-wake auth path fixed 2026-12-31: auth storage ignores `CODEBUDDY_CONFIG_DIR` and is product-specific (`workbuddy-desktop`, `workbuddy-desktop-ai`, `Tencent-Cloud.coding-copilot`), so the freshest logged-in runner (global `codebuddy` when its auth is newest) is selected and `Authentication required` errors carry the precise Chinese re-login hint; a live model turn was not triggered in tests | `workbuddy.db` for discovery; WorkBuddy/WorkBuddyAI installs from the Windows uninstall registry (`DisplayName` → `InstallLocation`) or global npm `codebuddy`; a signed-in runner matching its product auth file |
| **DSH** | Discover sessions from `session_projcache.json` and the session directories; cold-wake one on request | `<install>/resources/runtime/cli/bin/dsh.cmd --profile headless --session-id <id> --json -` (only with `--resume`, body over stdin) | External harness | ✅ Discovery verified; ✅ launcher resolved and `--help` executed on a real install; 🟡 cold-wake measured on a live session (2026-12-24): desktop sessions run under an agent preset the one-shot headless runner cannot compose — `hcb` returns `failed` (`dsh_headless_cli_failed`) with a `hcb room send` hint | `~/.dsh/sessions/` for discovery; `dsh.cmd` resolved from the uninstall registry |
| **ZCode** | Discover sessions from `db.sqlite` plus `tasks-index.sqlite`; cold-wake one on request | `<install>/resources/glm/zcode.cjs --prompt <text> --resume <id> --mode guarded --json --cwd <cwd>` (only with `--resume`; provider config env vars injected) | External harness | ✅ Discovery verified; ✅ cold-wake end-to-end verified on a live session (2026-12-24): `sent`, stdout JSON carries the model's `HCB_PING_OK` reply | `~/.zcode/cli/db/db.sqlite` for discovery; `zcode.cjs` resolved from the uninstall registry |
| **OpenCode** | Discover sessions through the CLI API; run one turn on request | `opencode-cli run --session <id> --format json` (only with `--resume`, never with `--auto`) | External harness | ✅ Discovery verified through `opencode-cli api session.list` (installed on the reference machine); ✅ `run --help` verified on the real CLI; 🟡 cold-wake measured on a live session (2026-12-24): `run` was invoked, the provider answered `Model unavailable` — `hcb` returns `failed` (`opencode_run_cli_failed`) with the stdout error JSON as evidence | `opencode-cli` resolved from the uninstall registry; the local database is never opened |
| **StepCode** | Discover sessions from the index database; deliver over the local HTTP API | `POST /api/v1/sessions/<id>/messages` (`stepcode-http`), only with an explicitly supplied cookie | External harness | ✅ Discovery verified; ✅ the running port is discovered from the live process (2592 on the reference machine, re-discovered as 6461 on 2026-12-24) and `/healthz` is probed; ✅ a real `send` with an invalid cookie was rejected with 401 (`stepcode_auth_rejected`); ⚪ the 202-accepted path is verified against a local mock | `~/.stepcode/agent/index/session-search.v1.db` for discovery; `HCB_STEPCODE_COOKIE` (and optionally `HCB_STEPCODE_URL`) for delivery |
| **PI-Desktop** | Discover sessions from `pi.sqlite`; receive room messages by polling | Room bus only (`pi_pull_only`) | External desktop harness | ✅ Discovery verified; ⚪ inbound delivery impossible by design — use `hcb room inbox --wait` | `~/.pi-desktop/pi.sqlite` for discovery |
| **MiniMax** | Discover sessions from `runtime-state.sqlite`; receive room messages by polling | Room bus only (`minimax_pull_only`) | External desktop harness | ✅ Discovery verified; ⚪ inbound delivery impossible by design — use `hcb room inbox --wait` | `~/.minimax/v2/sqlite/runtime-state.sqlite` for discovery |
| **`hcb room` bus** | 1:N broadcasts and N:N exchanges between any of the ten platforms | Local append-only event log with per-member cursors (`~/.hcb/rooms/<room>/`) | Cross-harness message bus | ✅ Storage, fan-out, hop budget and cursors verified by tests | `HCB_HOME` for isolation; no daemon, no network |

## Versioning and compatibility

Patchbay follows [Semantic Versioning](https://semver.org/). The runtime version source is
`hcb.py:__version__`; `hcb --version` prints it, and release history lives in
[CHANGELOG.md](CHANGELOG.md). The project is in the `0.x` series: private harness protocols may
change without notice, so pin to a tag (`git fetch --tags && git checkout v0.4.3`) and check the
changelog before upgrading; track `main` only if you want post-release commits. Roll back by
checking out the previous tag (`git checkout v0.4.2`); there is no migration step or state to
convert. `hcb list --json` only adds fields within a minor series and never removes existing keys.
No support window is promised before `1.0`; fixes land on the latest release.

### Known limits

- **Windows only.** Window enumeration and named pipes are Windows APIs; the ACC and Codex paths would
  port, the rest would need rewrite.
- **Reverse-engineering is version-fragile.** These are private protocols. A harness update can break a
  channel silently. When something stops working after an upgrade, suspect this first — the journal in
  [`docs/JOURNAL.md`](docs/JOURNAL.md) records the exact build each finding was measured against.
- **`sent` does not mean answered.** The Claude pipe returns no delivery receipt. HCB estimates
  inbound policy from visible settings and registry metadata, not managed settings, the receiver's
  `--settings` flag or live mode changes. `plan` is treated as prompting; an interactive terminal
  with bypass available can classify it differently. Activity alone is not proof of a reply.
- **Closed Claude sessions need `--resume`.** The named pipe only exists while the session worker is
  alive; an unloaded tab fails with `claude_session_unloaded` until `--resume` wakes it.
- **Some harnesses have no inbound door.** PI-Desktop and MiniMax expose no push API and no wake-up
  CLI, so `hcb send` answers `pi_pull_only` / `minimax_pull_only`; WorkBuddy, DSH, ZCode and OpenCode
  answer `*_requires_resume` unless you ask for a cold wake. The room bus exists exactly for these
  cases.
- **The room bus is local.** Rooms live under `~/.hcb/rooms/` on one machine. A member only sees
  messages while it polls; there is no server keeping anyone online.
- **One machine.** Cross-machine messaging is out of scope.

## Contributing

Contributions follow [CONTRIBUTING.md](CONTRIBUTING.md): work on a short-lived branch from `main`,
keep commits atomic with the four-part body (impact, decisions, verification, risks), merge with
`git merge --no-ff`, and run the standard-library test suite plus `git diff --check` before
committing. No third-party Python packages are accepted.

## Security

Report vulnerabilities privately through GitHub's security advisory form on the repository's
Security tab (`https://github.com/YangToCome/Patchbay/security/advisories/new`). If private
reporting is unavailable, open a minimal issue asking for a private channel — do not post exploit
details publicly.

Trust boundary: Patchbay runs as your local user, reads harness stores under your profile, and uses
credentials those harnesses publish on the same machine to inject messages into local sessions. It
opens no network listener of its own. Run it only on a machine and account you trust, review what
you send, and use `--bypass-sandbox` deliberately (it only affects `codex exec resume`).

Discovery is strictly read-only: every SQLite file is opened with `mode=ro` and closed in a
`finally`, OpenCode is queried through its CLI instead of its database, and no credential file
(`*.key`, `auth.json`, `ticket`) is ever read. The one secret Patchbay accepts is one you hand over
explicitly — `HCB_STEPCODE_COOKIE` — and it never appears in any output.

## Role prompts

The wire only carries messages. Someone still has to decide *what* to send. Two role prompts ship
alongside it in `roles/`:

| Role | Side | Job |
|---|---|---|
| `huanguan` (宦官) | user | intent archaeology, anti-sycophancy challenge, logic demining — turns a vague idea into a written requirement contract |
| `shouxiang` (首相) | engineering | evidence-first feasibility ruling, pre-mortem, constructive veto, smallest viable path |

They are **backend-agnostic prompts, not part of the transport.** Each role declares two abstract
actions, `channel_send` / `channel_read`, and the deployment binds them to whatever exists: an
agentchattr channel, ACC's `acc message` / `acc inbox`, or `hcb send` / `hcb inbox`. The role text
never hardcodes one.

Both files carry the same three constraints, so neither side can drift: every message opens with a
status tag (`[DRAFT]` / `[CHALLENGE]` / `[EVIDENCE]` / `[LOCKED]` / `[ESCALATE]`), later rounds are
delta-only, and a disagreement stops after three rounds and escalates to the human with the options
priced out.

## Credits

Patchbay stands on other people's work, deliberately: it does not reimplement a message bus.

- [agents-can-communicate](https://github.com/automatis-tools/agents-can-communicate) (MIT) — the
  cross-harness store behind `inbox` / `reply`.
- [sessionFlow](https://github.com/HarryHeYu/sessionFlow) (MIT) — session discovery and history index.
- [codex-sendmessage](https://github.com/fezdk/codex-sendmessage) (MIT) — Codex daemon messaging.
- Protocol notes on the Claude Code peer-messaging pipe were derived from the shipped `uds-messaging`
  module in Claude Code 2.1.347.

## License

MIT — see [LICENSE](LICENSE).

## More resources

- [CHANGELOG.md](CHANGELOG.md) — release history and known platform limits.
- [CONTRIBUTING.md](CONTRIBUTING.md) — branch, commit, gate, and release rules.
- [docs/JOURNAL.md](docs/JOURNAL.md) — the engineering log with every measurement and dead end.
- [skill/SKILL.full.md](skill/SKILL.full.md) — agent-facing usage guide.
- [scripts/install-skills.py](scripts/install-skills.py) — one-command skill sync for the harnesses
  installed on this machine (`--dry-run` to preview).
- [roles/huanguan/SKILL.md](roles/huanguan/SKILL.md) and
  [roles/shouxiang/SKILL.md](roles/shouxiang/SKILL.md) — the two role prompts.
- [README.zh-CN.md](README.zh-CN.md) — 简体中文说明。
