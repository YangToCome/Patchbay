# Changelog

All notable changes to Patchbay are recorded in this file. Versions follow
[Semantic Versioning](https://semver.org/). The runtime source of truth is
`hcb.py:__version__`.

## [0.5.0] - 2027-01-02

The room monitor, application avatars, cross-platform discovery and source archive release.

### Added

- **Official platform icons**: seven applications use packaged offline PNG icons; other platforms
  and missing files or files without a PNG signature retain the existing SVG fallback.

- **Readable room chat and global settings**: the monitor uses the Patchbay double-ring mark and
  system/light/dark themes, with left-aligned AI replies and right-aligned gradient `user:ui` bubbles.
  Long messages collapse by default; recipient identifiers display as readable names and replies show
  a clickable sender/excerpt preview. The topbar settings persist appearance, optional desktop reply
  notifications, folding and developer details in browser `localStorage`. Loading history does not
  generate notifications, and updating settings preserves expanded trace and receipt details.
- **Offline application logos and custom room-member avatars**: `native/room_ui_icons.py` provides
  SVG fallback marks for the ten harnesses, `user` and `unknown`; `GET /api/platform-icon/<platform>`
  serves packaged PNGs where available and otherwise SVG without external assets. `native/room_ui_avatars.py` adds
  `POST /api/rooms/<room>/member-avatar` (local-origin, valid-room and room-member guarded) for PNG,
  JPEG, WebP and GIF uploads up to 2 MiB, from a data URL or strict base64 + MIME. The browser must
  decode each image before upload; the server checks image structure and caps dimensions at 4096 px
  per side and 4 million pixels, with full PNG chunk, CRC and decompression checks. Images are
  atomically written under the room's own `avatars/` child using a safe
  member-derived filename, and `GET /api/rooms/<room>/avatars/<filename>` serves only whitelisted
  image filenames after path and content checks. `native/room.py::set_member_config()` persists a
  validated local `avatar` URL; `reset: true` clears it and restores the platform logo. Member and
  event enrichment returns `avatarUrl`. The monitor renders platform/custom images in messages, member
  cards, mention suggestions and a 44px config preview, falls back to the platform initial if an
  image fails, and lets members upload or restore their default logo without closing expanded traces.
- **Release project archive**: future tag-triggered desktop releases attach `patchbay-<tag>-project.zip`,
  generated from the tagged source with `git archive`; it contains tracked project files without
  `.git` or untracked local build caches.

### Fixed

- **Cross-platform harness discovery**: POSIX PID checks use `os.kill(pid, 0)` and distinguish a
  missing process, permission denial and other errors; Windows uninstall `DisplayIcon` and
  `UninstallString` values use Windows path rules on every host platform.

## [0.4.3] - 2027-01-02

The Codex desktop queue compatibility release: room fan-out and `hcb send` now reach Codex Desktop
threads even when the `codex` CLI on PATH is an older build that rejects `codex queue --thread`.

### Fixed

- **Codex desktop queue CLI fallback**: `native/native-send.py` adds `_desktop_queue_exe()`, which on
  Windows resolves the registered OpenAI.Codex desktop package through Windows PowerShell
  (`Get-AppxPackage -Name OpenAI.Codex` → `<InstallLocation>\app\resources\codex.exe`, 8 s
  timeout, `CREATE_NO_WINDOW`). When the `codex` CLI on PATH exits with code `2` and prints
  `unexpected argument '--thread'`, `queue_codex()` retries the same
  `queue --thread <id> --message <text>` command with that desktop CLI (only when it differs from
  the first binary) and judges `queued`/`sent` from the retry's structured receipt. Every other
  failure is returned unchanged and never re-sent. `tests/test_codex_queue.py` adds two cases: the
  old-CLI parse rejection falls back to the desktop CLI, and other queue errors do not trigger a
  retry.

## [0.4.2] - 2027-01-02

The real-model discovery, cross-platform desktop and reasoning-effort release: the room monitor
gains dynamic local model discovery (`GET /api/models`) and per-member reasoning effort with Codex
cold-wake passthrough (`--codex-reasoning-effort`), the Tauri v2 desktop shell builds on Windows,
macOS and Linux with a GitHub Actions three-platform release pipeline, and WorkBuddy/CodeBuddy
cold-wake runner authentication is selected automatically.

### Added

- **Member reasoning effort config & Codex cold-wake passthrough**: `native/room.py` adds
  `VALID_REASONING_EFFORTS = ("", "low", "medium", "high", "xhigh", "max")`; `set_member_config()`
  accepts optional `reasoning_effort`, validates the whitelist, treats `""` as clearing the default,
  and persists `reasoningEffort` in `meta.json`. `/api/rooms/<room>/members` enrichment returns
  `reasoningEffort` (`""` when unset), and `POST /api/rooms/<room>/member-config` accepts optional
  string `reasoningEffort` (invalid values return `400 invalid_reasoning_effort`). `native-send.py`
  adds `resume_codex(..., reasoning_effort=None)` and CLI `--codex-reasoning-effort`, passing
  `-c model_reasoning_effort=<level>` to `codex exec resume` only when non-empty; `hcb.py` forwards
  the member value on `--codex-resume` fallback and the CLI flag to `native-send.py`. The monitor's
  member `⚙️ 配置` adds a `推理强度` picker under `模型` with `自动` / `低 (low)` / `中 (medium)` /
  `高 (high)` / `超高 (xhigh)` / `极限 (max)` and the note
  `Codex 冷唤醒实效，其余桌面工具以客户端当前设置为准`; non-empty values show a `⚡ <level>` badge
  beside the model tag, and saving updates cards in place without closing an expanded `<details>`.
- **Dynamic local model discovery**: `GET /api/models` aggregates real model IDs by platform from
  the discovered ten-tool sessions' `model` fields plus read-only defaults from
  `~/.codex/config.toml` (`model = "..."` lines), `~/.claude/settings.json` (top-level `model`
  only) and recent `~/.zcode/cli/db/db.sqlite` message metadata; any failing source degrades
  silently and no credential or `auth.json` file is read. Member `⚙️ 配置` renders
  `.model-preset-select` and quick chips from this per-platform list (including the member's
  configured model), caches it in memory, refreshes with the catalog, and shows
  `未探测到该工具的本地模型，可直接手动输入` when a platform has no discovered models.
  Discovery was later expanded to read `~/.codex/models_cache.json` slugs, the latest
  `~/.codex/sessions/**/rollout-*.jsonl` turn models, the latest 30
  `~/.claude/projects/**/*.jsonl` `message.model` values (bounded tail reads), Antigravity
  `antigravity_state.pbtxt` model fields and the latest 20
  `~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl` `model` fields;
  `<synthetic>` and `MODEL_PLACEHOLDER_*` names are filtered.
- **Cross-platform desktop shell & CI**: the Rust shell now compiles on Windows, macOS and Linux
  (`#[cfg(windows)]` only around `CREATE_NO_WINDOW`; POSIX prefers `python3` then `python`; home
  lookup accepts `USERPROFILE` and `HOME`). `tauri.windows.conf.json`, `tauri.macos.conf.json` and
  `tauri.linux.conf.json` pin `nsis`/`msi`, `dmg`/`app` and `deb`/`appimage` bundles.
  `_find_app_browser` supports macOS `/Applications/Google Chrome.app` and `Microsoft Edge.app`
  plus Linux `google-chrome` / `chromium` / `microsoft-edge`, falling back to `webbrowser.open`.
- **GitHub Actions release pipeline**: `.github/workflows/release-desktop.yml` runs Python
  `unittest` and Rust `cargo test` on `ubuntu-latest`, `macos-latest` and `windows-latest`; the
  `build-desktop` matrix builds Windows x64, macOS aarch64/x64 and Linux x64 bundles and uploads
  them to the GitHub Release on `v*` tag pushes (also supports `workflow_dispatch`).

### Fixed

- **WorkBuddy / CodeBuddy cold-wake runner authentication**: CodeBuddy CLI auth files are stored
  under `%LOCALAPPDATA%\CodeBuddyExtension\Data\Public\auth\<product>.info` independently of
  `CODEBUDDY_CONFIG_DIR`, and each runner's `product.json` selects a different product id
  (`workbuddy-desktop`, `workbuddy-desktop-ai`,
  `Tencent-Cloud.coding-copilot`). `hcb` now picks the WorkBuddy/WorkBuddyAI or global npm
  `codebuddy` runner whose matching auth file is freshest (metadata-only `stat`, never opened),
  resolves the newest session root including `~/.codebuddy`, sets both `CODEBUDDY_CONFIG_DIR` and
  `WORKBUDDY_CONFIG_DIR`, fails before spawning with a precise Chinese hint (node, runner,
  product, auth file/dir, config dir) when the matching login is missing, and attaches the same
  hint to CLI `Authentication required` errors. Missing-runner hints also name WorkBuddy desktop,
  global `codebuddy` and Node.js requirements.

## [0.4.1] - 2026-12-31

The compact chat and branded desktop installer release: a Slack / Discord-style compact message
stream and minimalist room-header member strip in `hcb room ui`, Apple-style Patchbay brand icons
with Simplified Chinese / English NSIS and MSI installer visuals, and automatic
`~/.hcb/desktop.json` repository discovery for installed desktop clients.

### Added

- **Compact chat stream** in `hcb room ui`: each message renders a 32px avatar on the left with a
  single-line combined header on the right (role badge, full tool name, lightweight
  `#seq · HH:MM:SS`); the redundant `.msg-tools` / `复制正文` row is gone; `▶ 执行详情` and
  `▶ 投递回执` are compact side-by-side 22px pills that expand to full width; `user:ui` messages
  use a soft blue background. The `.msg-trace`, `.msg-receipts`, `.role-badge`, `.msg-avatar`,
  `.msg-head` and `.msg-meta` DOM contracts are preserved.
- **Minimal room-header member strip**: `.member-strip` wraps (`flex-wrap: wrap; overflow: visible`)
  with no horizontal scrollbar; each member pill is a single 22px layer with a 7px status dot
  (online green / busy orange / offline gray), platform-colored short name (`Antigravity`, `Claude`,
  `Codex`, `WorkBuddy`, `ZCode`, ...) and muted role text (`· 主控` / `· 协作` / custom role)
  instead of nested `.role-badge` / `.badge` blocks. Full session title and ID live in the `title`
  tooltip; clicking a pill opens the right panel, scrolls to and highlights the matching member card.
- **Apple-style Patchbay brand identity**: the stdlib-only `desktop/scripts/gen-icons.py` generates a
  blue-to-purple gradient rounded-square matrix-node icon as multi-size `icon.ico`
  (16/32/48/64/128/256), `icon.png`, `32x32.png`, `128x128.png`, `128x128@2x.png`, plus 24-bit
  `nsis-header.bmp` (150×57) and `nsis-sidebar.bmp` (164×314). `tauri.conf.json` wires
  `bundle.icon` and `bundle.windows.nsis` (`installerIcon`, `headerImage`, `sidebarImage`,
  `languages: ["SimpChinese", "English"]`) for unified branded NSIS / MSI visuals.
- **Desktop repository auto-discovery**: `hcb room ui` records the checkout root in
  `~/.hcb/desktop.json` (`repoRoot`, path only, merging other keys atomically); the desktop client
  resolves `PATCHBAY_ROOT` → `desktop.json` `repoRoot` → upward `hcb.py` probe, so installed builds
  find the checkout without environment variables. An invalid `desktop.json` value is ignored while
  an explicit invalid `PATCHBAY_ROOT` still errors.

### Changed

- Hop tags (`hop N/M`, hidden on the first hop) and the `#seq · HH:MM:SS` timestamp share the
  single-line message meta row; trace and receipt summaries read `▶ 执行详情` and `▶ 投递回执`.
- `desktop/src-tauri` adds `serde_json` plus the `read_desktop_repo_root` /
  `write_desktop_repo_root` / `remember_repo_root` helpers and 3 pure-Rust unit tests (11 total).
- **Windows installer**: the Tauri v2 bundler produces the branded NSIS installer
  `Patchbay_0.4.1_x64-setup.exe`, the MSI package `Patchbay_0.4.1_x64_en-US.msi` and the portable
  `patchbay-desktop.exe`, attached to GitHub Release `v0.4.1` as assets; binaries stay out of Git.

## [0.4.0] - 2026-12-31

The native desktop and interaction release: a Linear / Slack / Raycast-style room UI upgrade
(global `Ctrl+K` command palette, `@` mention autocomplete, hover reply-to / copy / only-TA
actions, zero-CDN Markdown rendering, unread badges and cleaned working directories) plus the
first **Tauri v2 + Rust native desktop client** for Windows with a system tray, a supervised
background service (spawn, `/api/rooms` readiness probe, `kill()` + `wait()` cleanup) and a
Windows installer published as a GitHub Release asset.

### Added

- `hcb room ui` command palette: the topbar gains a `⌘K 命令` button and `Ctrl+K` / `Cmd+K`
  anywhere opens a centered frosted-glass palette with fuzzy search, `↑`/`↓` plus `Enter`
  execution, and `Esc` or backdrop click to close. It switches to any room
  (`切换房间: <room>`) and runs six actions: `新建房间`, `拉人入群`, `管理当前房间`,
  `导出当前房间 Markdown`, `清空所有筛选`, `刷新房间与成员目录`.
- Slack / Discord style message hover bar (`.msg-hover-bar`): `↩ 引用回复` shows a
  `正在回复 #seq（发件人）` strip above the composer (with cancel) and sends `replyTo`;
  `📋 复制` copies the message body; `🔍 只看 TA` one-click filters the timeline by that
  sender with a clearable chip.
- Composer `@` mention autocomplete (`#mentionPopup`): typing `@` lists current room members
  with avatar, role badge and full tool name; `↑`/`↓` and `Enter`/`Tab` select, inserting
  `@<tool name> ` into the body and auto-checking the matching recipient checkbox.
- Zero-CDN `renderMarkdown(text)`: escapes input first, then renders fenced code blocks
  (language label + one-click copy), inline code, bold `**text**`, `###` headings and
  ordered/unordered lists; HTML/script payloads stay escaped text.
- Left rail unread badges: background polling records each room's read `lastSeq` in memory
  and `localStorage`; non-current rooms with new messages show a red count badge (for
  example `2`) on `.room-item`, cleared when the room is entered.
- `POST /api/rooms/<room>/send` accepts an optional `replyTo` event id (string; empty means
  none), forwards it to `room_mod.send_event(..., reply_to=...)`, echoes it in
  `detail.replyTo`, and returns `invalid_reply_to` for bad types or unknown parent events.

### Changed

- Right-hand member card `.m-cwd` passes `m.cwd` through `cleanCwd()` on both initial
  render and live updates, removing raw `["file:///..."]` noise.
- Message bodies render through `renderMarkdown()` instead of the previous inline code
  replacement.

### Native desktop client (Tauri v2 + Rust)

- New optional `desktop/` Tauri v2 + Rust desktop shell (`patchbay-desktop.exe`) that wraps the
  local room console in a native WebView2 window without changing the zero-dependency Python core.
  On launch it resolves the repository via `PATCHBAY_ROOT` or by walking up to `hcb.py`, allocates
  a free loopback port, spawns `python hcb.py room ui --host 127.0.0.1 --port <port> --no-open`
  hidden (`CREATE_NO_WINDOW` on Windows; `PATCHBAY_PYTHON` overrides the interpreter), polls
  `/api/rooms`, and navigates the main window to `http://127.0.0.1:<port>/`.
- Native system tray (`TrayIconBuilder`) with `显示主窗口`, `重新加载` and `退出 Patchbay`; left
  click restores and focuses the window; closing the window with `X` hides it to the tray while the
  background bus keeps running; tray quit and `RunEvent::Exit` call `kill()` + `wait()` on the
  Python child so no orphan process is left behind. The window opens centered at 1360×860 (minimum
  960×640) with the title `Patchbay — 多智能体协作控制台`.
- `desktop/src-tauri` ships `Cargo.toml` (tauri 2 + tray-icon + image-png), `tauri.conf.json`,
  `build.rs`, `capabilities/default.json`, `src/main.rs`, `src/lib.rs` with pure-Rust unit tests
  (`cargo test`: repo-root detection, port allocation, server args, loopback HTTP probe,
  kill+wait), minimal built-in PNG/ICO icons, a self-contained startup splash
  `desktop/dist/index.html` and a minimal `desktop/package.json`.
- `tests/test_desktop.py` adds 9 stdlib-only contract tests for the scaffold, config identity,
  Rust safety contracts, icons and `.gitignore`; `.gitignore` now excludes
  `desktop/src-tauri/target/`, `desktop/src-tauri/gen/` and `desktop/node_modules/`.
- **Windows installer**: the Tauri v2 bundler produces the NSIS installer
  `Patchbay_0.4.0_x64-setup.exe` and the MSI package `Patchbay_0.4.0_x64_en-US.msi` alongside the
  portable `patchbay-desktop.exe`. All three are attached to GitHub Release `v0.4.0` as assets;
  binaries stay out of Git (only the sources and `Cargo.lock` are tracked).

## v0.3.5 — 2026-12-31

The room governance and console polish release: in-window room creation, management and deletion,
local ten-tool session catalog pull-in/removal, member model and permission governance with real
backend guards, the multi-select composer with explicit offline wake, parallel fan-out with
instant monitor send, cold-resume desktop visibility hints, the WorkBuddy prompt-argument race and
session-growth guard fix, and the Apple macOS/HIG console redesign with Agent-tool filter pills.

### Added

- Room governance and management in `hcb room ui`: the left rail now has `+ 新建房间`
  (room name, Topic, maxHops and a filtered local ten-tool session picker), the room header has
  `⚙️ 管理房间` (edit Topic/maxHops and a typed-name danger zone for deletion), and the member
  drawer has `+ 拉人入群` plus per-member `⚙️ 配置` (role, model, push and permission toggles with
  `保存配置` / `移出房间`). All operations update in place without closing expanded `<details>`.
- Backend room governance in `native/room.py`: atomic `update_room`, whitelist-only
  `delete_room`, `set_member_config` (`role` / `model` / `push` / `permissions`), backward-
  compatible `DEFAULT_PERMISSIONS` with `admin` / `member` / `observer` presets, and real guards
  in `send_event` (`member_send_forbidden`, `member_broadcast_forbidden`) and `fan_out`
  (`allowResume` cold-wake control). Codex `--codex-resume` now forwards a configured member
  `model` as `--codex-model`.
- Loopback room APIs: `GET /api/catalog` (read-only ten-tool session whitelist without any
  credential fields), `POST /api/rooms`, `POST /api/rooms/<room>/config`,
  `POST /api/rooms/<room>/delete` (requires `confirm == room`), `POST /api/rooms/<room>/members`
  (`add` / `remove`) and `POST /api/rooms/<room>/member-config`, with the existing
  `/member-role` endpoint retained for compatibility. Every write endpoint requires the local
  loopback Origin/Host check and the standard `MAX_POST_BYTES` limit.

### Changed

- Room UI composer: the single recipient `<select>` is replaced by the multi-select checkbox chip
  group `#composerTargets` (`全体成员（广播）` by default, every joined member showing role badge
  and full tool name; selecting members clears broadcast and selecting broadcast clears members,
  with an empty selection also meaning broadcast). The role box is renamed `我的署名`
  (`默认: 人类指挥官`). The old save-only checkbox becomes two explicit switches: `实时推送给在线成员`
  (default checked; unchecked sends `noPush=true` and shows `仅记录到群聊，不通知任何 AI`) and
  `唤醒离线成员 (WorkBuddy/冷Codex)` (default unchecked, enabled only during live push). The loopback
  `POST /api/rooms/<room>/send` accepts boolean `resume` only when `noPush=false`, forwards it to
  `send_event` with the `allowResume` guard intact, and legacy room members without `permissions`
  are backfilled with `DEFAULT_PERMISSIONS` on read so they are not cold-woken by default.
- Room fan-out and monitor send responsiveness: `fan_out()` now pushes to multiple real targets
  concurrently through a bounded `ThreadPoolExecutor` (at most 8 workers) while preserving the
  `targets` order and isolating per-member exceptions, so a slow cold wake no longer blocks online
  members. `send_event(..., async_fanout=True)` keeps persistence, permission and hop validation
  synchronous but hands the fan-out to a daemon thread; `POST /api/rooms/<room>/send` returns
  `status: "queued"` with `pendingFanout: true` immediately for live push (and writes
  `stored_pull_only` receipts synchronously for `noPush=true`). `GET /api/rooms/<room>` adds a
  `receiptsRev` cursor and `receiptsUpdated` records; the monitor page shows a `投递中…` receipt
  placeholder and patches `.msg-receipts .fold-body` in place without closing open `<details>`.
- Room console Apple macOS/HIG redesign and Agent-tool filtering: `native/room_ui_page.html` now uses
  system gray layers with Apple System Blue (`#0a84ff` dark / `#007aff` light), glass `.topbar`
  and `.modal` (`backdrop-filter: blur(20px) saturate(180%)`, `0 24px 60px rgba(0,0,0,0.45)`
  shadow, 12/16/999 px radii), an `-apple-system` / `SF Pro Text` font stack, thin custom
  scrollbars, focus rings and blue `primary` buttons. The new-room and add-member modals add a
  `.catalog-plat-bar` of Agent-tool pills (`全部 (N)` plus counted tool pills) combined with the
  search box, a two-line session row (soft platform tag, full title, state-dot pill / cleaned cwd
  via the new `cleanCwd` helper plus short id) and an `已选 N 个会话` footer counter; the timeline
  filter area adds `#platFilterBar` Agent-tool pills that stack with the role filter and keyword
  search. All existing DOM ids/classes and backend APIs stay unchanged.

### Fixed

- Cold CLI `--resume` receipts for ZCode, WorkBuddy, DSH and OpenCode now set
  `detail.visibleInDesktop=false`, `detail.reason="<platform>_cold_resume_reopen_to_view"` and a
  Chinese `detail.note`, because these CLIs write into the session store and exit without
  hot-refreshing an open desktop window; the room UI receipt hint shows `detail.note` first when
  `visibleInDesktop` is `false`.
- WorkBuddy cold wake (`--resume`) no longer reports a false-positive `sent`: the lite CLI reads
  stdin with a 500 ms first-byte timeout, so a slow start left `hasPrompt=false` and the CLI only
  replayed the old session history as a JSON array before exiting 0. `send_workbuddy` now passes
  the body as the positional argument after `--` (`-p --resume <id> --output-format json -- <body>`,
  stdin closed), snapshots the target session `.jsonl` size/mtime before and after the call, and
  returns `failed` with `reason: "workbuddy_resume_no_session_growth"` when exit code 0 produced no
  session growth.

## v0.3.0 — 2026-12-30

The room and harness expansion release: ten-harness routing and identity isolation, the Codex
Desktop live `codex queue` channel, the standalone `hcb room ui` monitor with ten-tool folded
traces, room roles and live role editing, honest cold Codex desktop visibility receipts, and the
monitor composer, keyword search, Markdown export and static template split.

### Added

- Room member roles and high-legibility UI identity: `hcb room create --members
  "agy:<id>@主控,..."` sugar, `hcb room join --role`, `hcb room send --role` (records the event
  role and syncs default-role members without overwriting custom roles), and `hcb room role <room>
  <member> <role>` (atomic `meta.json` update). The room UI API now enriches every member and
  event with `role`, `displayRole` and the full `platformLabel` (`Antigravity`, `Claude Code`,
  `Codex`, `WorkBuddy`, `DeepSeek Harness (DSH)`, …), inferring roles from explicit values, the
  built-in `roles/huanguan` / `roles/shouxiang` protocol markers, or room topology (`发起人 /
  主控`, `协作成员`, `拉取成员`). Message cards lead with a prominent role badge and full tool
  name, add top role filter pills, translate trace step kinds into Chinese labels, and let each
  member card edit its role through the loopback-only `POST /api/rooms/<room>/member-role`
  endpoint with live badge refresh that never closes open folds.
- Standalone room monitor window `hcb room ui [room]` (aliases `view`, `window`): starts a local
  loopback HTTP server bound to `127.0.0.1` on a random free port and opens an Edge/Chrome
  `--app` window (falling back to the default browser). The offline page template lives in
  `native/room_ui_page.html` and is loaded into `room_ui.PAGE_HTML`; it has no external assets,
  replays the full room history from `seq=1`, polls incrementally without resetting open folds,
  and merges persisted fan-out deliveries from `~/.hcb/rooms/<room>/receipts.jsonl` (`room send`
  now appends receipts there). Every message carries collapsed execution details and delivery
  receipts; the right-hand member drawer shows collapsed full traces extracted read-only from all
  ten platform stores (`native/traces.py`, SQLite `mode=ro`, OpenCode through
  `opencode-cli session export`). The bottom composer posts human messages as `user:ui`
  (`👤 人类指挥官` / `Web 监控台`) through loopback-only `POST /api/rooms/<room>/send`
  (non-empty body up to 32 KiB, member-only targets, default `noPush=true`, always
  `resume=False`), appends incrementally without closing open folds, combines keyword search with
  role filters, and exports the current room to Markdown via browser `Blob` and
  `URL.createObjectURL` with no backend write. Use `--no-open` to serve only and print a
  `status: "serving"` JSON line; `--port` and `--once` support automation.
- Codex 0.180+ desktop live queue channel `codex-queue`: threads held open in Codex
  Desktop (active `thread-writer-locks/<tid>.lock`) are delivered through the official
  `codex queue` command without a daemon or `--resume`, both for `hcb send` and
  `hcb room send`. The verdict is `sent` once the desktop consumes the item (or the
  rollout grows) and `queued` while it still sits in `queued_items`. Cold threads never
  enter the offline queue: they keep `daemon_unreachable` (room fan-out without
  `--resume` records `stored_for_pull`), and `--resume` cold-wakes them. `hcb list`
  marks open threads as `status=openInDesktop`.

### Fixed

- Hardened `hcb room ui` after live review: OpenCode trace export resolves the CLI through the
  Windows uninstall registry (with explicit overrides and `PATH` first) instead of hardcoding
  `opencode-cli`; the global `/api/trace` route is removed so only room members' traces can be
  read; per-message trace windows are capped at a 10-minute lookback and focus the latest turn
  when more than 40 steps match; unloaded Claude members are enriched read-only from
  `~/.claude/projects/**/<sid>.jsonl` and marked `unloaded`; member card updates refresh message
  sender names, remove departed members without rebuilding other cards, and legacy `unknown`
  senders show a no-trace note instead of requesting an invalid member.
- Fixed real-browser room UI regressions: the first message from a member no longer turns its
  trace window into `NaN`/`undefined` (all time bounds are integer-validated before building the
  request, and empty windows offer a one-click "latest 30 steps" fallback); at viewports up to
  1080px the member drawer now starts collapsed as an overlay with a `✕ 收起` button, and the
  `--app` window launches at 1360×860.
- Room `--resume` keeps live Claude sessions on the pipe and tries the Codex daemon before
  cold-starting an unreachable or unrecognized thread. Ambiguous outcomes are not retried.
- Cold Codex `exec resume` receipts now set `visibleInDesktop: false` and
  `reason=codex_not_loaded_reopen_to_view`; `hcb send`, `room send`, and the room UI expose a
  readable reopen hint. Live `codex-queue` receipts remain unchanged.
- Cold starts strip parent session IDs. Room reply commands identify the recipient with
  `--from`, and `room send` accepts flags between the room name and the message.

## v0.2.1 — 2026-12-28

Claude cross-session inbound gate patch: deliveries are preflighted before any
pipe open or key access, `hold` on a host that cannot show an approval dialog is
reported as `claude_desktop_inbound_held_unsupported` (exit `2`), and
`crossSessionInbound` follows the official precedence. Both READMEs, all three
skill cards and `hcb list` explain the new inbound verdicts.

### Fixed

- Claude sends now fail before key access or pipe open when the receiving host
  cannot show an approval dialog and its inbound policy is `hold`. The reason
  is `claude_desktop_inbound_held_unsupported` (exit `2`); room messages stay
  in the log even when the live push fails.
- Honor a user-level `crossSessionInbound: "accept"` over the default for
  `bypassPermissions`. Project and local settings can only restrict delivery;
  `refuse` wins, and invalid values hold. `manual` and `dontAsk` are direct
  by default. An interactive CLI's default hold (`held_for_approval`) differs
  from a settings hold (`held_by_policy`), which has no approval deadline.
- `hcb list` shows `inbound=` alongside `perm=`. The JSON session records add
  `kind`, `inbound`, and `supportsHoldDialog`. Both READMEs and all three skill
  cards explain where approval is possible.

## v0.2.0 — 2026-12-24

Ten-harness coverage (WorkBuddy, DSH, ZCode, OpenCode, StepCode, PI-Desktop
and MiniMax join Antigravity, Codex and Claude Desktop), the `hcb room`
multi-agent bus, registry-based cold-wake discovery, one-command skill sync
and the live-session audit fixes from 2026-12-24.

### Added

- **Ten-harness discovery**: `hcb list` now also reports WorkBuddy, DSH, ZCode,
  MiniMax, OpenCode, StepCode and PI-Desktop sessions. Every store is read
  read-only (`mode=ro`, closed in a `finally`), OpenCode is queried through
  `opencode-cli api session.list` instead of its database, and no credential
  file is ever read. A missing store degrades to an empty list instead of
  breaking the whole listing.
- **Deterministic self identity for the new harnesses**: `hcb list --self`
  resolves `DSH_SESSION_ID`, `ZCODE_SESSION_ID`, `CODEBUDDY_SESSION_ID`,
  `PI_SESSION_ID` and `OPENCODE_SESSION_ID` against the authoritative
  registries, with ZCode and WorkBuddy winning over their Claude-compatible
  aliases. An id that cannot be proven returns `failed`, never a guess.
- **Cross-platform target resolution**: `hcb send <id>` matches across all ten
  platforms by exact id or unique prefix of at least six characters; a prefix
  that collides across platforms is refused with the full candidate list.
- **One-to-one routing for the seven new harnesses**: explicit platform flags
  `--workbuddy`, `--dsh`, `--zcode`, `--opencode`, `--stepcode`, `--pi`
  (alias `--pi-desktop`) and `--minimax` (aliases `--minmax`, `--minmaxcode`).
  WorkBuddy, DSH, ZCode and OpenCode wake a cold session only with `--resume`;
  StepCode needs an explicitly supplied `HCB_STEPCODE_COOKIE`; PI-Desktop and
  MiniMax answer `pi_pull_only` / `minimax_pull_only` and point at the room
  bus. ZCode is forced into `--mode guarded` unless `--bypass-sandbox` is given,
  and OpenCode is never invoked with `--auto`.
- **`hcb room` bus (alias `hcb group`)**: `create`, `join`, `leave`, `list`,
  `info`, `send`, `inbox` and `history` over an append-only event log under
  `~/.hcb/rooms/<room>/` (`HCB_HOME` overrides the root). Messages are stored
  before they are fanned out, push-capable members are delivered to in real
  time, the rest are recorded as `stored_for_pull` and picked up with
  `hcb room inbox --wait N --ack`. A reply inherits its parent's hop counter,
  a message beyond `maxHops` is refused with `hop_limit_exceeded`, and
  `--idempotency-key` de-duplicates repeats.
- **`scripts/install-skills.py`**: one command syncs the `hcb-communication`
  skill into the skill directories of the harnesses actually installed on this
  machine (`--dry-run` and `--json` supported); it never creates directories
  for tools that are not installed.
- **Skill cards updated** for the ten platforms and the room bus.
- **Test suite**: 296 cases (counted 2026-12-24 with
  `python -m unittest discover -s tests -v`), including live-session
  regression tests for the cold-wake fixes below.

### Fixed

- **`--resume` combines with an explicit platform flag**: `hcb send --zcode <id>
  "..." --resume` used to fail in argparse ("not allowed with argument")
  because `--resume` sat inside the mutually exclusive group. It is now an
  ordinary modifier and routes to the cold wake.
- **Cold-wake verdicts follow the CLI's real behaviour (live-session audit,
  2026-12-24)**:
  - a CLI that exits `0` but writes to stderr is `failed`
    (`*_cli_reported_error`), not `sent` — WorkBuddy exits `0` after printing
    `No conversation found` or `Authentication required`;
  - failed verdicts keep the stdout excerpt as evidence (OpenCode writes its
    model error JSON to stdout);
  - ZCode receives the prompt as `--prompt <text>` in argv (`-p` is ambiguous
    there) and runs with `ZCODE_BUILTIN_PROVIDER_CONFIG_FILE` /
    `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` injected when the files exist;
  - WorkBuddy cold wake runs in the session's cwd with `CODEBUDDY_CONFIG_DIR`
    pointing at the data root that holds `projects/**/<sid>.jsonl`, and an
    authentication error adds a sign-in hint;
  - DSH adds a `hcb room send` hint when the session runs under an agent
    preset the one-shot headless runner cannot compose.
- **Explicit platform flags accept a message**: `hcb send --claude <id> "msg"`
  used to fail with "missing message" because the single positional argument
  was parsed as the target. A single positional next to an explicit target
  flag is now the message; two positionals keep the old target-then-message
  order, and a conflicting target is still refused.
- **Cold-wake executables come from the uninstall registry**: WorkBuddy, DSH,
  ZCode, OpenCode, StepCode and Node.js are located through
  `HKCU/HKLM\...\Uninstall` (`DisplayName` → `InstallLocation`, falling back to
  the `DisplayIcon` / `UninstallString` path) instead of `shutil.which` or a
  filesystem glob. On the reference machine this resolves the real
  `codebuddy-lite-wb.mjs`, `dsh.cmd`, `zcode.cjs` and `opencode-cli.exe`; a
  tool that is not installed reports `*_cli_unavailable`.
- **StepCode speaks the real protocol**: the message body uses the `text`
  field (the server expects `text`, not `message`), and the service port is
  discovered from the running `StepCode.exe` process (tasklist + netstat) and
  confirmed with `/healthz`, because the port is dynamic — 2592 on the
  reference machine, not the 3077 default.
- **DSH runs its real launcher**: `.cmd` launchers are executed through
  `cmd.exe /c`; `dsh.cmd --help` was verified against the installed
  `DeepSeek Harness` build.
- **OpenCode flags verified against the real CLI**: `opencode-cli run --help`
  confirms `--session`, `--format json` and that the prompt may also arrive on
  stdin; `--auto` is still never passed.
- **Hermetic self-identity tests**: the fixtures now clear every session
  environment variable from `hcb._SELF_ENV_PRIORITY` (plus the Claude
  aliases), so the suite no longer depends on the harness that happens to run
  it.

### Known limits

- Discovery for the seven new harnesses is verified against synthetic stores
  and this machine's real stores (all ten platforms returned sessions on
  2026-12-24, including OpenCode once its CLI was installed).
- Cold-wake was measured against live sessions on 2026-12-24: ZCode is `sent`
  end-to-end; WorkBuddy needs a signed-in lite CLI (`Authentication required`);
  DSH desktop sessions run under an agent preset the one-shot runner cannot
  compose; OpenCode `run` is invoked correctly but the provider answered
  `Model unavailable`. The last three report honest `failed` verdicts with
  evidence.
- The room bus is local to one machine and has no daemon: a member sees a
  message only while it polls.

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
