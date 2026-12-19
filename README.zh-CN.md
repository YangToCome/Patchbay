# Patchbay

[![Version](https://img.shields.io/badge/version-v0.1.1-blue)](https://github.com/YangToCome/Patchbay/releases/tag/v0.1.1)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**把任意两个 AI 编码会话接起来。**

简体中文 | [English](README.md)

## 目录

- [项目简介](#项目简介)
- [主要功能](#主要功能)
- [当前版本](#当前版本)
- [运行环境](#运行环境)
- [安装与运行](#安装与运行)
- [使用说明](#使用说明)
- [怎么工作](#怎么工作)
- [设计原则](#设计原则)
- [配置](#配置)
- [项目结构](#项目结构)
- [依赖与开发](#依赖与开发)
- [核心术语](#核心术语)
- [支持的应用与平台](#支持的应用与平台)
- [版本与兼容性](#版本与兼容性)
- [贡献指南](#贡献指南)
- [安全](#安全)
- [角色提示词](#角色提示词)
- [致谢](#致谢)
- [许可](#许可)
- [更多资料](#更多资料)

## 项目简介

你有四个编码 agent 开在四个窗口里 —— Antigravity、Codex、Claude Desktop，还有这个月新出的那个。
各自有自己的上下文、自己的模型、自己的订阅。它们没法互相说话，因为没人给它们配一根线。

Patchbay 就是那根线。一个 CLI、四个动词：找到你桌面上已经跑着的会话，把消息**投进**你指定的那个
—— 在它自己的原生窗口里，带着它自己的上下文和工具。不重启、不包一层进程、不起聊天服务器、不换 UI。

```bash
hcb --version                             # 输出版本号
hcb list                                  # 现在有哪些会话在跑（只读本地数据）
hcb list --self                           # 当前调用者 AI 会话的确定性身份
hcb send 01a216f8 "跑一遍测试，报告失败项"
hcb send 01a216f8 --stdin < message.txt   # 多行正文，免 Shell 转义
hcb inbox                                 # 读自己的收件箱
hcb reply message_PNjCQHn1fRcv0Dp7 "好了，3 个失败"
```

`hcb send` 与 `hcb reply` 会写入正在运行的会话，可能触发对端模型用量；`hcb send --resume` 会显式让
Codex 线程跑一轮，或唤醒已卸载的 Claude Desktop 会话（普通 `send` 会返回
`claude_session_unloaded`）。`hcb list` 与 `hcb inbox` 只读取本地存储。

<sub>命令名仍叫 `hcb`（Harness Communication Bridge，最初的工作名），项目名是 Patchbay。</sub>

### 为什么存在

多 agent 工具通常假设“会话归工具管”：它自己拉起 agent、套一层 PTY、或者要你去它的聊天室里说话。
这在一种情况下很好用 —— 但你真正在意的那个 agent，往往是你已经开着的、正干到一半的、攒了 20 万
token 上下文不肯丢的那个。

往**已经打开的原生会话**里注入消息，是另一个问题。每个 harness 解法不同，而且都没写文档。
Patchbay 做的就是把这些门一扇扇逆向出来：

| Harness | 门在哪 |
|---|---|
| **Antigravity**（桌面） | 语言服务器上的本地 HTTP `agentapi`；CSRF token 在 `~/.gemini/antigravity/daemon/hub_<port>.json` |
| **Codex** | `app-server` daemon 的 WebSocket；`send --json` 返回结构化的投递判定 |
| **Claude Desktop**（Code 标签页） | 每会话一个命名管道 `\\.\pipe\LOCAL\cc-msg-*`；换行分隔 JSON，首帧必须是 `auth` |
| **inbox / reply** | [ACC](https://github.com/automatis-tools/agents-can-communicate) —— 跨 harness 的文件型消息存储 |

**边界声明。** Patchbay 只是传输层：不负责规划任务、选择模型、包装或监管 agent，不替代它们的
原生界面与上下文，也不替代它们的权限门与沙箱策略；它同样不保证对端已经阅读或回复了消息。

## 主要功能

- **四个动词、一个 CLI**：`list` 发现会话，`send` 投递进指定会话，`inbox` 读取 ACC 收件箱且不唤醒
  对端，`reply` 回复已记录的消息，`--version` 输出版本号。
- **三条原生投递通道**：Antigravity `agentapi` HTTP、Codex `app-server` daemon（含显式 `--resume`）、
  Claude Desktop Code 命名管道（含显式 `--resume` 唤醒已卸载会话）。
- **ACC 收件箱与回复**：通过本机 ACC CLI attach，依据会话记录与事件日志解析工作区，不猜身份。
- **不猜身份的目标解析**：在 Antigravity 会话库、Claude 会话注册表与 Codex rollout 文件之间，仅接受
  完整 ID 或至少 6 位的唯一前缀；同名、歧义前缀与跨平台碰撞一律返回 `failed` 并列出候选。
- **只认结构化判定**：`sent`、`queued`、`failed`、`unknown` 来自 JSON 回执、投递枚举、退出码、
  权限门与 rollout 文件证据，绝不从人类可读输出里嗅子串。Claude 目标处于 `bypassPermissions` 或
  `hold` 模式时返回 `unknown` 且 `detail.delivery = "held_for_approval"`，不再假报 `sent`。
- **自身身份与回邮信封**：`hcb list --self` 确定性识别当前 AI 会话；`hcb send` 为 AI 会话前置单行
  `[hcb from=... reply="hcb send ..."]` 信封，收信方可直接回信（普通终端不注入）。
- **零转义输入**：`hcb send` 与 `hcb reply` 支持 `--stdin` 与 `--message-file`，子进程正文经
  stdin 传递，规避 Windows 引号、换行与命令行长度限制。
- **零基础设施**：没有服务器、没有数据库、没有自研 daemon、没有第三方 Python 包。`hcb.py` 与
  `native/*.py` 合计 2,550 行标准库 Python（2026-12-19 以 `wc -l hcb.py native/*.py` 统计）。

## 当前版本

**v0.1.1** —— 2026-12-19 —— [Release v0.1.1](https://github.com/YangToCome/Patchbay/releases/tag/v0.1.1)

2026-12-19 发布验收：发布标签上 `python -m unittest discover -s tests -v` 158 项全部通过；当前工作树
以同一命令运行 168 项（2026-12-19 统计）。`python hcb.py --version` 输出 `hcb 0.1.1`；
`git diff --check` 无输出。完整版本历史见 [CHANGELOG.md](CHANGELOG.md)。项目未配置 CI。

## 运行环境

- **操作系统**：Windows 10/11。窗口枚举与命名管道是 Win32 API；ACC 与 Codex 路径可移植，Claude
  命名管道仅支持 Windows。
- **Python**：3.9 及以上，只用标准库，不需要 `pip install`。
- **各通道的前置条件** —— 用到哪个装哪个：
  - **Antigravity** —— 桌面版已安装并在运行。
  - **Codex** —— 后台运行着 `codex app-server --listen ws://127.0.0.1:4599`。
  - **Claude Desktop** —— Code 标签页的会话开着（管道只在会话存活期间存在）。
  - **`inbox` / `reply`** —— 已安装 ACC（`acc` 在 `PATH` 里），且本机已 attach 为 participant。

## 安装与运行

Patchbay 未发布到 PyPI 或任何包管理器；请通过克隆仓库安装。

```bash
git clone https://github.com/YangToCome/Patchbay.git
cd Patchbay
python hcb.py --version
python hcb.py --help
python hcb.py list
```

可选 —— 让 `hcb` 在任意目录可用（本来就是这么设计的，因为 agent 都跑在工程目录里）。
按所用 shell 选择一种 shim：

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

然后把 `%USERPROFILE%\.local\bin` 加进 `PATH`（Git Bash 下为 `~/.local/bin`）。

快速运行：`python hcb.py list` 每个会话输出一行摘要；从输出里选一个 ID，再运行
`python hcb.py send <id> "消息"`。投递到 Antigravity、Codex 或 Claude 会话会到达对应 harness，
并可能在那里产生模型用量。

### 升级

Patchbay 是源码安装，升级就是一次 Git 操作。固定到最新已发布标签（稳定使用推荐）：

```bash
git fetch --tags
git checkout v0.1.1
```

或者跟踪 `main` 获取发布后的提交：

```bash
git pull
```

没有迁移步骤，也没有需要转换的落盘状态；那些存储属于各 harness。跨 `0.x` 版本升级前请先查阅
[CHANGELOG.md](CHANGELOG.md)。

## 使用说明

| 命令 | 作用 |
|---|---|
| `hcb --version` / `hcb -V` | 输出 `hcb <版本号>` 并以退出码 `0` 结束，版本来自运行时单一来源。 |
| `hcb list` | 每会话一行：`agy <conversationId> …`、`codex <threadId> …`、`claude <sessionId> … perm=<permissionMode>`、`acc=<participant>`。`--json` 输出完整发现记录，`--json-out <file>` 同时写入文件，`--probe` 追加逐会话 `agentapi` 可达性探测（慢）。`--self` 只输出当前 AI 会话的确定性身份（无法证明时 failed，退出码 `2`）。 |
| `hcb send <id> "消息"` | 投递进该会话，平台按 ID 自动推断（完整 ID 或至少 6 位的唯一前缀）。`--resume` 对 Codex 线程跑一轮，或唤醒已卸载的 Claude 会话（Claude 亦可用 `--claude-resume <id>`）；会触发对方模型，刻意不做默认。`--from <platform:id>` / `--raw` 控制回邮信封。`--stdin` 或 `--message-file <path>` 免 Shell 转义读入正文。兼容显式旗标：`--agy`、`--codex`、`--codex-resume`、`--claude`。 |
| `hcb inbox [participant]` | 读 ACC 收件箱，不唤醒对端。省略 `participant` 时按当前目录解析；`--wait N` 最多阻塞 `N` 秒；`--cwd DIR` 指定工作区目录。别名：`receive`。 |
| `hcb reply <messageId> "消息"` | 以该消息收件人的身份回复 ACC 消息。工作区与身份从本地 ACC 事件日志反查。旧语法 `hcb reply <participant> <messageId> "消息"` 仍兼容；`--cwd DIR` 可覆盖工作区反查；`--stdin` / `--message-file` 提供正文。 |

`send`、`inbox`、`reply` 输出 JSON：`ok`、`action`、`status`；`send` 在选定投递通道后另带
`channel`。`detail` 为说明字符串或结构化对象，分类失败时带 `detail.reason`，投递细节见
`detail.delivery`。`hcb list --json`（以及 `--json-out <file>`）输出发现记录：`generatedAt`、
`antigravity`、`codex`、`claude`、`accBindingsTotal` 与 `acc.openSessions`；与当前调用者匹配的
会话带 `self=true`。`hcb list --self` 则使用 `ok` / `action` / `status` 外层结构。

| 字段 | 出现场景 | 说明 |
|---|---|---|
| `ok` | `send`、`inbox`、`reply`、`list` | 布尔成功标记；`sent`、`queued`、`received` 与 `--self` 列表结果为 `true`。 |
| `action` | 所有 JSON 动作结果 | `send`、`receive`（对应 `inbox`）、`reply` 或 `list`。 |
| `status` | 所有 JSON 动作结果 | 判定：`sent`、`queued`、`received`、`failed`、`unknown`，或 `hcb list --self` 的 `self`；见下方状态表。 |
| `channel` | `send` | 投递通道：`agentapi`、`codex-daemon`、`codex-exec-resume` 或 `claude-pipe`。 |
| `target` | `send`、失败的 `list --self` | 解析后的会话、线程、会话 ID 或消息 ID。 |
| `detail` | `send`、`inbox`、`reply`、失败的 `list` | 人类可读字符串或结构化对象；机器可读字段见下方各行。 |
| `detail.reason` | 分类失败 | 失败类别，如 `daemon_unreachable`、`claude_session_unloaded`、`cross_session_refused`、`cross_project_denied`、`language_server_unreachable`、`claude_inbound_held`。 |
| `detail.delivery` | `send` 判定细节 | 通道级证据：`accepted`、`queued_on_busy_session`、`held_for_approval`、`resumed_turn` 或 `resume_timeout`。 |
| `self` | `hcb list --self`；`list --json` 中匹配的会话 | `--self` 下为身份对象（`platform`、`id`、`confidence`、`source`；Claude 记录另含 `pid`、`cwd`、`name`、`permissionMode`、`hostSessionId`）。发现记录中匹配条目带 `self: true`。 |
| `acc.openSessions` | `hcb list --json` | 处于 open 状态的 ACC 身份（`participant`、`workspaceId`、`harness`、`checkoutRoot`）。 |
| `antigravity`、`codex`、`claude` | `hcb list --json` | 发现记录分块；`codex.daemonReachable` 与 `antigravity.desktopEndpoint.alive` 暴露通道可达性，`self` 标记调用者自身会话。 |
| `count`、`messages` | `inbox` | 返回消息数量及其 `messageId`、`fromParticipantId`、`subject`、`body`、`sentAt`、`bodyBytes` 字段。 |
| `participant`、`workspace` | `inbox`、`reply` | 使用的 ACC 身份与 attach 解析出的工作区目录。 |
| `inReplyTo` | `reply` | 被回复的 `messageId`。 |
| `candidates`、`raw` | 失败 / 空 `inbox` | `candidates` 列出歧义 ID 或缺失的 ACC 身份；`raw` 在无法解析结构化结果时保留原始输出。 |

### 示例：自省身份、回邮信封与免转义输入

```bash
# 自省身份：确定性、不猜测；无法证明时退出码 2
hcb list --self
hcb list --self --json

# 回邮信封：AI 会话默认自动前置单行头；可显式指定或关闭
hcb send <id> "消息" --from claude:<sessionId>
hcb send <id> "消息" --raw

# 免转义输入：多行与含引号正文经 stdin 或文件传入
hcb send <id> --stdin < message.txt
hcb send <id> --message-file message.txt
hcb reply <messageId> --stdin < reply.txt
```

**回信方式。** 有两条路径：由 AI 会话经 `hcb send` 直投的消息以单行信封开头
`[hcb from=<platform>:<id> reply="hcb send <id> \"...\""]`，用 `hcb send <id> "..."` 回复；
从 `hcb inbox` 读取的 ACC 消息带 `messageId`，用 `hcb reply <messageId> "..."` 回复。普通人工
终端不会注入信封。

| status | 含义 | 退出码 |
|---|---|---|
| `sent` | 有结构化回执、退出码 `0`，或 Claude 直投模式空闲时接受 | `0` |
| `queued` | 排在正在运行的回合之后（agentapi、Codex daemon 或忙碌的 Claude 直投会话） | `0` |
| `received` | `inbox` 返回了消息 | `0` |
| `self` | `hcb list --self` 已证明当前调用会话的身份 | `0` |
| `failed` | 被拒绝或不可达，原因见 `detail` / `detail.reason`（如 `claude_session_unloaded`、`cross_session_refused`、`daemon_unreachable`） | `2` |
| `unknown` | 没有结构化回执且未失败，不会自动重试。Claude `bypassPermissions` / `hold` 目标在用户批准前返回 `detail.delivery = "held_for_approval"` | `3` |

## 怎么工作

```
                        ┌───────────────────────────────────┐
     终端 ─────────────▶│  hcb   list / send / inbox / reply │
                        └──────┬─────────────────┬──────────┘
                               │                 │
        ┌──────────────────────┘                 └──────────────────────┐
        ▼                                                               ▼
 native/native-sessions.py                                  native/native-send.py
 “谁在跑”                                                   “把字节放进正确的门”
   • Antigravity 会话库                                       • Antigravity → agentapi HTTP
   • Codex rollout 文件 + 线程存储                            • Codex       → app-server WS
   • 系统窗口（EnumWindows）+ ACC 身份绑定

 native/native-claude.py
   • Claude sessions/<pid>.json + <pid>.<hash>.key
   • Claude      → 命名管道
```

`list` 会把 harness 自己拆成三层的东西重新对齐：一个 OS 窗口、一个内部会话（Antigravity conversation /
Codex thread / Claude session）、一个消息身份（ACC participant）。`send` 直接从 ID 推断平台 —— 只读
权威的本地数据源，不猜 —— 再交给真正能到达那个会话的通道。

## 设计原则

1. **不猜身份。** 每次解析都读权威本地数据（会话库、rollout 文件、会话注册表、ACC 事件日志）。
   候选不唯一时列出来，而不是挑一个。
2. **只认结构化判定。** `sent / queued / failed / unknown` 来自 JSON 回执、投递枚举和退出码，
   绝不从人类可读输出里嗅子串。这条有实际教训：`codex-sendmessage` 对 “no matching session”
   的错误退出码是 `0`。
3. **`unknown` 永不重试。** 说不清就是说不清。往别人的上下文里悄悄重发一条消息，比一条报错的命令更糟。
4. **四个动词，零基础设施。** 没有服务器、没有数据库、没有自研 daemon、没有第三方 Python 包。
   `hcb.py` 与 `native/*.py` 合计 2,550 行标准库代码。你装的东西就是你跑的东西。

## 配置

Patchbay 没有配置文件；行为由 CLI 参数与各 harness 在用户目录下发布的本地存储决定：

| 存储 | 默认位置 |
|---|---|
| Antigravity | `~/.gemini/antigravity/`（`conversation_summaries.db`、`daemon/hub_*.json`） |
| Codex | `~/.codex/sessions/` 与本机 `ws://127.0.0.1:4599` 上的 `app-server` |
| Claude Desktop | `~/.claude/sessions/<pid>.json` 与 `<pid>.<hash>.key` |
| ACC | `~/AppData/Local/acc/workspaces/` |

| 项 | 默认值 | 说明 |
|---|---|---|
| 身份前缀最小长度 | 6 个字符 | 更短的前缀一律不匹配 |
| `hcb list` 模式 | 快速 | `--probe` 追加逐会话 `agentapi` 可达性探测（每个 8 秒超时） |
| `hcb list` 子进程超时 | 240 秒 | 超时返回 `failed` JSON，退出码 `2` |
| `hcb inbox --wait` | 15 秒 | 收件箱调用超时为 `max(60, wait + 30)` 秒 |
| `hcb send` 子进程超时 | 330 秒（Claude / `native-send.py`） | 超时返回 `unknown` JSON，退出码 `3` |
| Antigravity `agentapi` 投递超时 | 30 秒 | |
| Codex daemon 投递超时 | 60 秒 | |
| Codex `--resume` 超时 | 300 秒 | 超时返回 `unknown`，并重新检查 rollout 文件 |
| Claude 管道鉴权等待 | 0.8 秒 | 之后每 0.1 秒只读探活一次，最多 2.5 秒 |
| Claude 暂挂观察窗 | 1.2 秒 | `bypassPermissions` / `hold` 目标必须出现 busy 或 `updatedAt` 增长才判 `sent` |
| Claude `--resume` 超时 | 300 秒 | 超时返回 `unknown`，并重新检查转录文件 `(mtime, size)` |
| Codex 发现上限 | 最新 25 个线程 | 更早的线程不会列出 |
| `hcb list` 文本行数上限 | Codex 15 行 / Claude 10 行 | `--json` 返回全量 |

实验性的 `wsl/` 脚本还会读取 `WIN_USER`、`WSL_NODE`、`ACC_MCP_JS`、`ACC_DATA_HOME`、
`ACC_MCP_WORKSPACE`、`ACC_MCP_PARTICIPANT` 与 `ACC_RPC_TIMEOUT_MS`，日常使用不需要设置。

## 项目结构

```
.
├── .gitattributes
├── .gitignore
├── CHANGELOG.md
├── CONTRIBUTING.md
├── LICENSE
├── README.md
├── README.zh-CN.md
├── hcb.py
├── docs/
│   └── JOURNAL.md
├── native/
│   ├── native-claude.py
│   ├── native-send.py
│   └── native-sessions.py
├── roles/
│   ├── huanguan/SKILL.md
│   └── shouxiang/SKILL.md
├── skill/
│   ├── SKILL.full.md
│   ├── SKILL.md
│   └── SKILL.min.md
├── tests/
│   ├── support.py
│   ├── test_claude_verdict.py
│   ├── test_cli.py
│   ├── test_docs_contract.py
│   ├── test_envelope_self_stdin.py
│   ├── test_identity.py
│   ├── test_review_hardening.py
│   ├── test_rollout_and_hub.py
│   ├── test_sessions.py
│   └── test_version.py
└── wsl/
    ├── acc-wsl-probe.mjs
    └── wsl-setup-and-test.sh
```

本地生成物已被 `.gitignore` 忽略，不属于分发包：`__pycache__/`、`*.py[cod]`、`*.log`，以及
`.inbox.txt`、`inbox-*.json`、`hist-*.json`、`attach-*.json`、`*-snapshot.json` 等证据快照。

## 依赖与开发

- **运行时依赖**：仅 Python 3.9+ 标准库。
- **开发依赖**：无额外依赖，测试仅用标准库 `unittest`、`tempfile`、`unittest.mock`。
- **单测规模**：168 项（2026-12-19 以 `python -m unittest discover -s tests -v` 统计）。

```bash
python -m unittest discover -s tests -v
python -m py_compile hcb.py native/native-send.py native/native-claude.py native/native-sessions.py
git diff --check
```

仓库级规则（稳定分支、scope、合并拓扑、门禁）见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 核心术语

| 术语 | 含义 | 对应源码 |
|---|---|---|
| Harness | 与 Patchbay 对话的 AI 编码应用及其原生会话（Antigravity、Codex、Claude Desktop）。 | `native/` |
| 会话 / conversation / thread | 一个原生会话：Antigravity `conversationId`、Claude `sessionId`、Codex `threadId`。 | `native/native-sessions.py`、`native/native-claude.py` |
| 通道（Channel） | 单次投递使用的传输方式：`agentapi`、`codex-daemon`、`codex-exec-resume`、`claude-pipe`。 | `native/native-send.py`、`native/native-claude.py` |
| ACC / participant | agents-can-communicate，跨 harness 的共享文件型消息存储；participant 是总线上的消息身份。 | `hcb.py`、`acc` CLI |
| 回邮信封 | 为 AI 会话发送前置的单行 `[hcb from=<platform>:<id> reply="hcb send <id> \"...\""]` 头，收信方可直接回信。 | `hcb.py`（`_with_envelope`） |
| 自身身份（Self identity） | 将当前进程环境变量与本地权威注册表交叉校验得到的确定性 `(platform, id)`，不猜测。 | `hcb.py`（`detect_self`） |
| 判定（Verdict） | 结构化投递结果：`sent`、`queued`、`received`、`failed` 或 `unknown`。 | `hcb.py`、`native/*` |
| Rollout / 转录 | 作为投递证据的 harness 本地会话日志（Codex `rollout-*.jsonl`、Claude `<sessionId>.jsonl`）。 | `native/native-send.py`、`native/native-claude.py` |

## 支持的应用与平台

以下在一台 Windows 11 机器上、对着真实的 harness 版本实测。如实记录，不美化。

| 平台 | 用途 | 接入通道 | 角色 | 当前支持级别 | 实测前置条件 |
|---|---|---|---|---|---|
| **Antigravity Desktop** | 发现会话并向运行中的桌面会话注入消息 | 语言服务器上的本地 HTTP `agentapi`；hub 元数据在 `~/.gemini/antigravity/daemon/hub_<port>.json` | 原生桌面 harness | ✅ 消息出现在原生窗口，agent 就在窗口里处理 | 桌面版运行中且有存活 hub（校验 PID 与端口）；在 Antigravity 会话内发起的跨项目发送受同项目规则约束（`cross_project_denied`） |
| **Codex Desktop / CLI** | 发现线程并投递消息，或显式跑一轮 | `ws://127.0.0.1:4599` 上的 `app-server` WebSocket daemon（`codex-daemon`）；显式 `--resume` 走 `codex exec resume`（`codex-exec-resume`） | 原生 harness，桌面 + CLI | ✅ 对在桌面 App 里已关闭的线程；❌ 对正在桌面 App 打开的线程（`thread-store conflict`，App 持有写锁） | 普通 `send` 需 daemon 运行；`--resume` 需 `codex` CLI 与 rollout 文件存在 |
| **Claude Desktop（Code 标签页）** | 发现 Code 标签页会话、经每会话管道投递，或唤醒已卸载会话 | 每会话命名管道 `\\.\pipe\LOCAL\cc-msg-*`（`claude-pipe`）；显式 `--resume` 走 `claude -p --resume` | 原生桌面 harness | ✅ 端到端，以对方回信验证；权限感知判定；已卸载标签页返回 `claude_session_unloaded`，需 `--resume` | 直投需 Code 标签页会话开着且管道存在；`crossSessionInbound` 不为 `refuse`；`bypassPermissions` / `hold` 目标返回 `unknown` 与 `detail.delivery = "held_for_approval"`，等待用户批准 |
| **ACC 总线** | 读收件箱（不唤醒对端）并回复已记录消息 | 经本机 `acc` CLI 访问共享文件型 ACC 存储 | 跨 harness 消息总线 | ✅ 收件箱与回复均已实测 | `acc` 在 `PATH` 里；本机已 attach 为 participant（工作区由本地会话记录与事件解析） |
| **ZCode / DSH / OpenCode** | 在共享总线上跨 harness 通信 | ACC 原生 | 外部 harness，不由 Patchbay 直接驱动 | ⚪ 不在本工具覆盖内 —— 它们原生讲 ACC，直接用 ACC | 按各 harness 自身的 ACC 配置接入 |

## 版本与兼容性

Patchbay 遵循 [Semantic Versioning](https://semver.org/)。运行时版本单一来源是 `hcb.py:__version__`；
`hcb --version` 输出该值，版本历史见 [CHANGELOG.md](CHANGELOG.md)。项目处于 `0.x` 阶段：私有
harness 协议可能随时变化，升级前请固定到某个 tag（`git fetch --tags && git checkout v0.1.1`）并
查阅变更记录；只有需要发布后提交时才跟踪 `main`。回滚时切回上一个 tag（`git checkout v0.1.0`）；
没有迁移步骤或需要转换的状态。同一 minor 系列内 `hcb list --json` 只增字段、不删除既有键。
`1.0` 之前不承诺支持周期；修复只落在最新发布版本上。

### 已知限制

- **仅 Windows。** 窗口枚举和命名管道是 Windows API；ACC 与 Codex 两条路径可以移植，其余要重写。
- **逆向往后再升版就可能失效。** 这些都是私有协议，harness 一次更新就可能静默打断某条通道。
  升级后突然不通，先怀疑这个 —— [`docs/JOURNAL.md`](docs/JOURNAL.md) 记着每条结论是在哪个版本上测的。
- **`sent` 表示已接受，不等于已回应。** Claude 管道上，外部进程自己没有收件箱，拿不到投递回执，
  `sent` 只代表服务器收下了。目标处于 `bypassPermissions` 或 `hold` 模式时，外部消息会被暂挂等待用户
  批准，此时返回 `unknown` 且 `detail.delivery = "held_for_approval"`，绝不报 `sent`。
- **已关闭的 Claude 会话需要 `--resume`。** 命名管道只在会话 worker 存活期间存在；已卸载标签页在
  显式 `--resume` 唤醒前会返回 `claude_session_unloaded`。
- **单机。** 跨机器通信不在范围内。

## 贡献指南

贡献流程见 [CONTRIBUTING.md](CONTRIBUTING.md)：从 `main` 创建短期分支，提交保持原子并附四段正文
（影响范围、关键决策、验证、风险与后续），通过 `git merge --no-ff` 合并；提交前运行标准库单测与
`git diff --check`。不接受任何第三方 Python 包。

## 安全

请通过仓库 Security 页面的 GitHub 私密安全公告表单报告漏洞
（`https://github.com/YangToCome/Patchbay/security/advisories/new`）。若私密报告不可用，请开一个
最小化的 issue 请求私下联系，不要在公开 issue 中贴出利用细节。

信任边界：Patchbay 以当前本地用户身份运行，读取用户目录下的 harness 存储，并使用这些 harness 在
同一台机器上发布的凭据向本地会话注入消息；它自身不监听任何网络端口。请只在可信机器与账户上运行，
发送前审阅消息内容，并谨慎使用 `--bypass-sandbox`（它只影响 `codex exec resume`）。

## 角色提示词

传输层只负责把消息送对地方，“该发什么”仍要有人决定。`roles/` 里随仓库带两个角色提示词：

| 角色 | 立场 | 职责 |
|---|---|---|
| `huanguan`（宦官） | 用户侧 | 意图考古、反谄媚质询、逻辑排雷 —— 把模糊想法淬炼成白纸黑字的需求契约 |
| `shouxiang`（首相） | 工程侧 | 实证优先的可行性裁决、事前验尸、建设性否决、最小落地路径 |

它们是**与后端解耦的提示词，不属于传输层**。每个角色只声明两个抽象动作 `channel_send` /
`channel_read`，部署时再绑定到实际存在的通道：agentchattr 的频道、ACC 的 `acc message` /
`acc inbox`，或者 `hcb send` / `hcb inbox`。角色文本里不写死任何一种。

两边共用同一套铁律，防止任何一方单方面漂移：每条消息必须以状态标签开头（`[DRAFT]` /
`[CHALLENGE]` / `[EVIDENCE]` / `[LOCKED]` / `[ESCALATE]`），后续回合只做增量同步，同一议题拉扯三轮
仍不收敛就停火，把选项的收益与代价列清后交给人类拍板。

## 致谢

Patchbay 刻意站在别人的工作上，不重造消息总线：

- [agents-can-communicate](https://github.com/automatis-tools/agents-can-communicate)（MIT）——
  `inbox` / `reply` 背后的跨 harness 存储。
- [sessionFlow](https://github.com/HarryHeYu/sessionFlow)（MIT）—— 会话发现与历史索引。
- [codex-sendmessage](https://github.com/fezdk/codex-sendmessage)（MIT）—— Codex daemon 消息。
- Claude Code 的 peer-messaging 管道协议注释，来自 2.1.347 随包发布的 `uds-messaging` 模块。

## 许可

MIT，见 [LICENSE](LICENSE)。

## 更多资料

- [CHANGELOG.md](CHANGELOG.md) —— 版本历史与已知平台限制。
- [CONTRIBUTING.md](CONTRIBUTING.md) —— 分支、提交、门禁与发布规则。
- [docs/JOURNAL.md](docs/JOURNAL.md) —— 工程日志，记录每次实测与走过的弯路。
- [skill/SKILL.full.md](skill/SKILL.full.md) —— 给 agent 的完整使用说明。
- [roles/huanguan/SKILL.md](roles/huanguan/SKILL.md) 与
  [roles/shouxiang/SKILL.md](roles/shouxiang/SKILL.md) —— 两个角色提示词。
- [README.md](README.md) —— English README.
