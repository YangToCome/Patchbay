# Patchbay

**Patch any two AI coding sessions together.**

You have four coding agents open in four windows — Antigravity, Codex, Claude Desktop, and whatever
shipped this month. Each has its own context, its own model, its own subscription. None of them can
talk to the other, because none of them shipped a wire.

Patchbay is the wire. One CLI, four verbs. It finds the agent sessions already running on your
desktop and delivers your message *into* the one you name — inside its native window, with its own
context and tools. No restart, no wrapper process, no chat server, no second UI.

```bash
hcb list                                  # what is running right now
hcb send 01a216f8 "run the tests, report failures"
hcb inbox                                 # read your own inbox
hcb reply message_PNjCQHn1fRcv0Dp7 "done, 3 failures"
```

<sub>The command is still called `hcb` (Harness Communication Bridge) — the original working name.
The project is Patchbay. Both are fine to say.</sub>

## The problem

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

## How it works

```
                        ┌───────────────────────────────────┐
     your shell ───────▶│  hcb   list / send / inbox / reply│
                        └──────┬─────────────────┬──────────┘
                               │                 │
        ┌──────────────────────┘                 └──────────────────────┐
        ▼                                                               ▼
 native/native-sessions.py                                  native/native-send.py
 "what is running"                                          "put bytes in the right door"
   • Antigravity conversation DB                              • Antigravity → agentapi HTTP
   • Codex rollout files + thread store                       • Codex       → app-server WS
   • OS windows (EnumWindows) + ACC identity bindings

 native/native-claude.py
   • Claude sessions/<pid>.json + <pid>.<hash>.key
   • Claude      → named pipe
```

`list` resolves three layers that the harnesses keep separate: an OS window, an internal conversation
(Antigravity conversation / Codex thread / Claude session), and a messaging identity (ACC participant).
`send` resolves the platform from the id itself — it reads the authoritative local store, never a
guess — then hands off to the channel that can actually reach that session.

## Design rules

1. **Never guess an identity.** Every resolution reads an authoritative local data source (conversation
   DB, rollout file, session registry, ACC event log). When two candidates match, it lists them instead
   of picking one.
2. **Structured verdicts only.** `sent / queued / failed / unknown` come from JSON receipts, delivery
   enums and exit codes — never from sniffing substrings in human-readable output. This one has teeth:
   the `codex-sendmessage` CLI exits `0` on "no matching session".
3. **`unknown` never retries.** An ambiguous result stays ambiguous. Silent re-send of a message into
   someone's context is worse than a failed command.
4. **Four verbs, no infrastructure.** No server, no database, no daemon of ours, no third-party Python
   packages. ~1,100 lines of stdlib Python. The thing you install is the thing that runs.

## Install

Windows 10/11, Python 3.9+. Nothing to `pip install`.

```bash
git clone https://github.com/YangToCome/Patchbay.git
cd Patchbay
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

Prerequisites by channel — install only what you use:

- **Antigravity** — the desktop app installed and running.
- **Codex** — `codex app-server --listen ws://127.0.0.1:4599` running in the background.
- **Claude Desktop** — the Code tab session open (the pipe only exists while the session lives).
- **`inbox` / `reply`** — ACC installed (`acc` on `PATH`) and this host attached as a participant.

## Commands

| Command | What it does |
|---|---|
| `hcb list` | One line per session: `agy <conversationId> …`, `codex <threadId> …`, `claude <sessionId> …`, `acc=<participant>`. `--json` for the full record, `--probe` to test reachability per session (slow). |
| `hcb send <id> "msg"` | Deliver into that session. Platform is inferred from the id. `--resume` resumes a Codex thread and runs one turn (this triggers the other agent's model — it is deliberately *not* the default). |
| `hcb inbox [participant]` | Read an ACC inbox without waking the peer. Omit `participant` to resolve it from the current directory. `--wait N` to block. |
| `hcb reply <messageId> "msg"` | Reply as the recipient of that message. Workspace and identity are looked up from the local ACC event log. |

`send`, `inbox` and `reply` print a JSON object with `ok`, `action` and `status`; `send` also
carries `channel` once a delivery channel is selected. `detail` is a message string or a structured
object, carrying `detail.reason` on classified failures. `hcb list --json` (and
`--json-out <file>`) prints the discovery record: `antigravity`, `codex`, `claude`, and
`accBindingsTotal`.

## Status

Measured on one Windows 11 machine, against real harness builds. Honest rather than aspirational.

| Capability | State |
|---|---|
| Antigravity desktop session injection | ✅ messages appear in the native window, agent handles them there |
| Codex thread delivery | ✅ to threads closed in the desktop app |
| Codex thread delivery to a thread **open** in the desktop app | ❌ `thread-store conflict` — the app holds the writer lock |
| Claude Desktop Code session | ✅ end-to-end, verified by the peer's reply |
| Session discovery across all three | ✅ |
| ACC inbox / reply | ✅ |
| ZCode / DSH / OpenCode | ⚪ not covered here — they speak ACC natively, use that |

## Known limits

- **Windows only.** Window enumeration and named pipes are Windows APIs; the ACC and Codex paths would
  port, the rest would need rewrite.
- **Reverse-engineering is version-fragile.** These are private protocols. A harness update can break a
  channel silently. When something stops working after an upgrade, suspect this first — the journal in
  [`docs/JOURNAL.md`](docs/JOURNAL.md) records the exact build each finding was measured against.
- **`sent` means accepted, not answered.** For the Claude pipe an external process has no inbox of its
  own, so no delivery receipt comes back. `sent` = the server took it.
- **Closed sessions cannot be replayed.** The Claude pipe only exists while the session is alive.
- **One machine.** Cross-machine messaging is out of scope.

## Development

Standard library only — there is nothing to `pip install`. The suite runs on Python 3.9+:

```bash
python -m unittest discover -s tests -v
```

Repository rules (stable branch, scopes, merge topology, gates) are in
[CONTRIBUTING.md](CONTRIBUTING.md).

## Layout

```
hcb.py                  the four verbs; identity and workspace resolution
native/native-sessions.py   discovery: conversations, threads, sessions, windows, bindings
native/native-send.py       delivery: agentapi / codex daemon / codex resume
native/native-claude.py     discovery + delivery: Claude named pipe
tests/                  stdlib unittest suite (python -m unittest discover -s tests -v)
CONTRIBUTING.md         repo-level git rules: stable branch, scopes, gates
skill/                  agent-facing skill text (three sizes) so a model knows how to call it
roles/                  two role prompts (user side / engineering side) for contract-driven work
wsl/                    one-shot WSL verification scripts (experimental, unverified on real WSL)
docs/JOURNAL.md         the engineering log: every round, every measurement, every dead end
```

## Roles: the cognitive layer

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
  module in Claude Code 2.1.330.

## License

MIT — see [LICENSE](LICENSE).

---

中文说明见 [README.zh-CN.md](README.zh-CN.md)。
