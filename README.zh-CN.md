# Patchbay

[![Version](https://img.shields.io/badge/version-v0.4.3-blue)](https://github.com/YangToCome/Patchbay/releases/tag/v0.4.3)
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

Patchbay 把你桌面上已经开着的 AI 编码工具连成一张网。它不要求任何工具搬进另一个聊天室，而是直接
找到正在运行的原生会话，把消息投进它自己的窗口 —— 保留原有上下文、模型与工具。一个 CLI、十款工具，
需要多人协作时再加一个共享房间。

### 核心特点（Why Patchbay）

- **十大主流 AI 工具互联** —— 原生支持 Antigravity、Claude Desktop / Code、Codex、WorkBuddy、ZCode、
  DeepSeek Harness (DSH)、MiniMax、OpenCode、StepCode 与 PI-Desktop。既能 1:1 直连任意会话，也能把
  多个工具拉进同一个多智能体群聊总线：广播、定向、引用回复与防环保护一应俱全。
- **原生三端桌面控制台（Rust + Tauri v2）** —— Apple macOS / HIG 风格房间监控台，紧凑聊天流搭配
  Linear / Slack / Raycast 式交互：`Ctrl+K` 命令面板、`@` 提及补全、悬停引用回复 / 复制 / 只看 TA、
  零 CDN Markdown 渲染、未读红点、系统托盘与零孤儿进程；提供 Windows、macOS、Linux 三端安装包。
- **全过程执行透视（默认折叠）** —— 只读展开任意一条消息背后发件工具的思考、工具调用、输出结果与
  投递回执，覆盖十款工具；所有详情默认收起，想看细节时再点开。
- **房间治理与真实模型 / 推理强度配置** —— 窗口内直接建群、拉人 / 踢人，设置角色徽章、权限档位与每位
  成员的模型。`canSend`、`canMentionAll`、`allowResume` 等开关与权限预设由后端真实拦截，而非界面摆设
  （禁言、防广播、冷唤醒守卫）；动态发现本机真实模型，并把所选推理强度透传给 Codex 冷唤醒。
- **极简与安全红线** —— Python 3.9+ 纯标准库、零第三方依赖；前端零外部 CDN；所有写接口仅限本机回环；
  绝不触碰或泄漏任何 API Key、凭据或 `opencode.db`。

### 30 秒快速上手

**方式一：图形化桌面客户端（零命令）。** 从
[GitHub Releases](https://github.com/YangToCome/Patchbay/releases/tag/v0.4.3) 下载对应系统安装包 ——
Windows `Patchbay_0.4.3_x64-setup.exe`、macOS `.dmg`、Linux `.AppImage` / `.deb` —— 安装并打开
Patchbay。桌面客户端复用本机 Python 3.9+ 与一份 Patchbay 源码检出，首次启动会自动定位。

1. 点击 `+ 新建房间`，勾选本机已打开的 AI 会话。
2. 在底部输入框直接打字发送：支持 `@` 点名成员、复选框多选收件人，勾选 `唤醒离线成员` 可叫醒
   WorkBuddy、冷 Codex 或 ZCode。
3. 点右侧成员 `⚙️ 配置`，修改角色、选择探测到的本机真实模型、调整推理强度与权限。

**方式二：命令行（CLI / AI 自主调用）。**

```bash
hcb list                                                 # 1. 发现本机正在运行的会话
hcb send <id> "..."                                      # 2. 1:1 直连某个会话
hcb room create demo --members "claude:<id>,codex:<id>"  # 3. 创建多智能体房间
hcb room send demo "..."                                 #    广播，或加 --to <member> 定向
hcb room ui demo                                         # 4. 打开独立房间控制台
python scripts/install-skills.py                         # 5. 一键让本机 11 个 AI 工具学会用 hcb
```

`hcb send` 与 `hcb reply` 会写入正在运行的会话，可能触发对端模型用量；`hcb send --resume` 会显式让
Codex 线程跑一轮，或唤醒已卸载的 Claude Desktop 会话（普通 `send` 会返回
`claude_session_unloaded`）。`hcb list`、`hcb inbox` 与 `hcb room` 只读取本地存储。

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
| **房间总线** | `~/.hcb/rooms/<room>/events.jsonl` —— 本地追加写日志，承载 1:N 广播与 N:N 互聊 |

**边界声明。** Patchbay 只是传输层：不负责规划任务、选择模型、包装或监管 agent，不替代它们的
原生界面与上下文，也不替代它们的权限门与沙箱策略；它同样不保证对端已经阅读或回复了消息。

## 主要功能

- **五个动词、一个 CLI**：`list` 发现会话，`send` 投递进指定会话，`inbox` 读取 ACC 收件箱且不唤醒
  对端，`reply` 回复已记录的消息，`room` 承载多智能体共享总线，`--version` 输出版本号。
- **十款工具、一套身份模型**：Antigravity、Codex、Claude Desktop、WorkBuddy、DSH、ZCode、
  OpenCode、StepCode、PI-Desktop 与 MiniMax 各自从权威存储发现（SQLite 只读、会话注册表、
  OpenCode CLI），绝不靠猜。
- **三条原生投递通道**：Antigravity `agentapi` HTTP、Codex `app-server` daemon（含显式 `--resume`）、
  Claude Desktop Code 命名管道（含显式 `--resume` 唤醒已卸载会话）。
- **其余工具给出诚实的 1:1 裁决**：WorkBuddy、DSH、ZCode、OpenCode 只在你显式 `--resume` 时才冷唤醒；
  StepCode 需要显式 Cookie；PI-Desktop 与 MiniMax 没有入站门，返回 `pi_pull_only` /
  `minimax_pull_only`，绝不假装送达。冷唤醒 CLI 只有在退出码为 `0` 且 stderr 干净时才算 `sent` ——
  WorkBuddy 打印 `No conversation found` 或 `Authentication required` 时仍以 `0` 退出，`hcb` 如实返回
  `failed`（`*_cli_reported_error`）并保留 stderr / stdout 证据。
- **ACC 收件箱与回复**：通过本机 ACC CLI attach，依据会话记录与事件日志解析工作区，不猜身份。
- **不猜身份的目标解析**：在十款工具的权威数据源之间，仅接受完整 ID 或至少 6 位的唯一前缀；
  同名、歧义前缀与跨平台碰撞一律返回 `failed` 并列出候选。
- **只认结构化判定**：`sent`、`queued`、`failed`、`unknown` 来自 JSON 回执、投递枚举、退出码、
  权限门与 rollout 文件证据，绝不从人类可读输出里嗅子串。若 Claude 目标会暂挂消息却无法显示审批框，
  Patchbay 在读取鉴权密钥、打开管道之前就返回 `failed`。
- **多智能体房间总线**：`hcb room` 把每条消息写进追加写日志，向有实时通道的成员并发扇出（最多 8 路，
  慢速冷唤醒不再阻塞已在线的成员），其余成员用 `--wait` 拉取；跳数预算与幂等键杜绝回环与重复推送。
- **监控台房间治理**：`hcb room ui` 可在窗口内新建、配置与删除房间，从本机十工具目录拉人/踢人，并为
  每个成员配置角色、模型、推理强度与推送方式。`admin` / `member` / `observer` 权限预设与 `canSend`、
  `canMentionAll`、`allowResume` 细粒度开关都由后端真实拦截，而非只做界面展示；Codex 成员配置的模型
  会在显式冷唤醒时透传为 `--codex-model`，可选的推理强度（`""` / `low` / `medium` / `high` / `xhigh`
  / `max`，空串恢复自动）则透传为 `--codex-reasoning-effort <level>`（`codex exec -c
  model_reasoning_effort=<level>`）。监控台在成员 `模型` 下方提供 `推理强度` 下拉并注明
  「Codex 冷唤醒实效，其余桌面工具以客户端当前设置为准」；配置非空时成员卡模型标签旁显示
  `⚡ <level>` 徽章，保存配置不关闭已展开的 `<details>`。监控台的 `POST /api/rooms/<room>/send` 立即返回
  （`status: "queued"`、`pendingFanout: true`），后台守护线程执行并发扇出并写入最终回执，前端按
  `receiptsRev` 游标增量刷新。
- **应用 Logo 与自定义成员头像**：消息、成员卡片和 `@` 提及列表默认使用 12 个内置离线 SVG 标志
  （十款工具、人工发言、未知来源）。在成员 `⚙️ 配置` 中可上传 PNG/JPEG/WebP/GIF（最大 2 MiB；
  解码后最长边不超过 4096 px、总像素不超过 400 万），或一键恢复该工具默认 Logo；更换后即时刷新历史消息
  和成员卡头像，不关闭已展开的执行详情。
  回环 API 提供 `GET /api/platform-icon/<platform>` 与 `POST /api/rooms/<room>/member-avatar`。
- **本地真实模型动态发现**：只读接口 `GET /api/models` 按平台聚合十工具会话的 `model` 字段，并补充
  `~/.codex/config.toml`、`~/.codex/models_cache.json`（模型 slug）、最近
  `~/.codex/sessions/**/rollout-*.jsonl` 的 turn 模型、`~/.claude/settings.json`（仅 `model` 字段）、
  最近 30 个 `~/.claude/projects/**/*.jsonl` 尾部 `message.model`、`~/.zcode/cli/db/db.sqlite`
  最近消息元数据、`~/.gemini/antigravity/antigravity_state.pbtxt` 模型字段与最近 20 个
  `~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl` 的 `model` 字段；任一来源
  失败静默降级，过滤合成/占位符名称，绝不读取/输出凭据或 `auth.json`。成员 `⚙️ 配置`
  的下拉框和快捷模型胶囊按该成员平台动态渲染（自动包含已配置的 `m.model`），带本地缓存并随刷新目录同步
  刷新；平台暂无模型时提示「未探测到该工具的本地模型，可直接手动输入」并保留手动输入。
- **Linear / Slack 风格交互**：`Ctrl+K` / `Cmd+K`（或顶栏 `⌘K 命令` 按钮）打开毛玻璃命令面板，支持
  模糊搜索房间并快速切换，以及六个快捷动作（`新建房间`、`拉人入群`、`管理当前房间`、
  `导出当前房间 Markdown`、`清空所有筛选`、`刷新房间与成员目录`）。消息卡片悬停出现操作条：`↩ 引用回复`
  （输入框上方显示回复提示条，发送时透传 `replyTo` 到 `POST /api/rooms/<room>/send`）、`📋 复制` 与
  `🔍 只看 TA` 一键按发件人筛选；输入框支持 `@` 提及补全（列出成员头像/角色徽章/完整工具名，选中后
  自动勾选对应收件人）；消息正文由零 CDN、先转义后渲染的 Markdown 渲染器输出（fenced 代码块带语言标签
  与一键复制、行内代码、加粗、`###` 标题、有序/无序列表）。左侧房间列表显示后台轮询计算的未读红点数字
  （已读 `lastSeq` 存内存与 `localStorage`，进入房间即清零），成员卡 `.m-cwd` 统一经 `cleanCwd()` 清洗。
- **清爽聊天流与全局设置**：AI 回复靠左，`user:ui` 消息以蓝紫渐变气泡靠右；机器格式的定向提及显示
  可读成员名，引用条显示发送者与正文摘要，点击可显示并高亮原消息。超过 8 行或 380 个字符的消息默认
  折叠，可单独展开且不关闭执行详情或投递回执。顶栏 `⚙️ 设置` 提供跟随系统/浅色/深色主题、窗口未聚焦时
  的新 AI 回复桌面通知、长消息折叠及开发者细节开关；设置保存在浏览器 `localStorage`，通知不可用或被
  拒绝时聊天仍可使用。页面不依赖外部 CDN。
- **可选 Tauri v2 (Rust) 原生桌面壳**：`desktop/` 用 Tauri v2 原生窗口包装同一个本机控制台，不触碰
  零依赖的 Python 核心。启动时按 `PATCHBAY_ROOT`、`~/.hcb/desktop.json` 的 `repoRoot`（由 `hcb room ui`
  启动时记录）、向上探测 `hcb.py` 的优先级定位仓库，随机分配回环空闲端口，
  以隐藏窗口方式（Windows 使用 `CREATE_NO_WINDOW`，可用 `PATCHBAY_PYTHON` 覆盖解释器）拉起
  `python hcb.py room ui --host 127.0.0.1 --port <port> --no-open`，等待 `/api/rooms` 就绪后把主 Webview
  导航到 `http://127.0.0.1:<port>/`。原生系统托盘提供 `显示主窗口`、`重新加载`、`退出 Patchbay`，
  左键单击托盘恢复聚焦窗口，点击窗口关闭按钮隐藏到托盘继续后台服务，托盘「退出」经 `RunEvent::Exit`
  主动 `kill()` + `wait()` 回收 Python 子进程，杜绝孤儿进程。窗口默认居中 1360×860（最小 960×640），
  标题 `Patchbay — 多智能体协作控制台`。构建需要 Rust 1.92+（在 `desktop/src-tauri` 下运行
  `cargo test` / `cargo build --release`；Windows 需 MSVC Build Tools）。POSIX 优先探测 `python3`
  再回退 `python`，home 目录同时兼容 `USERPROFILE` 与 `HOME`。品牌图标、多尺寸 `icon.ico`、NSIS
  页眉/侧栏位图与简体中文/英文安装语言由纯标准库脚本 `desktop/scripts/gen-icons.py` 生成；三端
  bundle 目标由 `tauri.windows.conf.json`（nsis/msi）、`tauri.macos.conf.json`（dmg/app）与
  `tauri.linux.conf.json`（deb/appimage）固定，`.github/workflows/release-desktop.yml` 在
  Ubuntu/macOS/Windows 跑 Python unittest 与 Rust `cargo test`，并在 `v*` 标签或手动触发时构建
  Windows x64、macOS aarch64/x64、Linux x64 安装包并上传 GitHub Release。
- **自身身份与回邮信封**：`hcb list --self` 确定性识别当前 AI 会话；`hcb send` 为 AI 会话前置单行
  `[hcb from=... reply="hcb send ..."]` 信封，收信方可直接回信（普通终端不注入）。
- **零转义输入**：`hcb send` 与 `hcb reply` 支持 `--stdin` 与 `--message-file`，子进程正文经
  stdin 传递，规避 Windows 引号、换行与命令行长度限制。
- **零基础设施**：没有服务器、没有数据库、没有自研 daemon、没有第三方 Python 包。`hcb.py` 与
  `native/*.py` 在当前工作树合计 10,115 行标准库 Python（2027-01-02 以 `wc -l hcb.py native/*.py` 统计）。

## 当前版本

**v0.4.3** —— 2027-01-02 —— [Release v0.4.3](https://github.com/YangToCome/Patchbay/releases/tag/v0.4.3)

`python hcb.py --version` 输出 `hcb 0.4.3`。本版本修复 PATH 上的 `codex` CLI 较旧时 Codex Desktop
队列投递（`codex-queue`）失败的问题：当 `codex queue --thread …` 被解析器拒绝
（`unexpected argument '--thread'`，退出码 2）时，Patchbay 自动改用 Windows 应用包登记的桌面版 CLI
（`Get-AppxPackage -Name OpenAI.Codex` → `app\resources\codex.exe`）重试同一命令，并以该次重试的
结构化回执判定 `queued`/`sent`；其他排队错误绝不重发。桌面端预编译包随 GitHub Release 发布（Windows：
`Patchbay_0.4.3_x64-setup.exe` NSIS、`Patchbay_0.4.3_x64_en-US.msi` MSI、便携版
`patchbay-desktop.exe`；macOS `dmg`/`app` 与 Linux `deb`/`appimage` 由 CI 构建）。完整版本历史见
[CHANGELOG.md](CHANGELOG.md)。桌面 CI 流水线见 `.github/workflows/release-desktop.yml`。

## 运行环境

- **操作系统**：Python 侧各 harness 投递层面向 Windows 10/11（窗口枚举与命名管道是 Win32 API；ACC
  与 Codex 路径可移植，Claude 命名管道仅支持 Windows）。`hcb room ui` 网页控制台与可选 Rust 桌面壳在
  CI 中于 Windows、macOS、Linux 三端测试与构建；macOS 支持 `/Applications` 下 Chrome/Edge，Linux 探测
  `google-chrome` / `chromium` / `microsoft-edge`，找不到时回退 `webbrowser.open`。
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
git checkout v0.4.3
```

或者跟踪 `main` 获取发布后的提交：

```bash
git pull
```

没有迁移步骤，也没有需要转换的落盘状态；那些存储属于各 harness。跨 `0.x` 版本升级前请先查阅
[CHANGELOG.md](CHANGELOG.md)。

### 桌面安装包（Tauri v2 桌面客户端）

预编译桌面安装包发布在 [v0.4.3 GitHub Release](https://github.com/YangToCome/Patchbay/releases/tag/v0.4.3)：

| 平台 | 附件 |
|---|---|
| Windows | `Patchbay_0.4.3_x64-setup.exe`（NSIS 安装包，推荐）、`Patchbay_0.4.3_x64_en-US.msi`（MSI 安装包）、`patchbay-desktop.exe`（便携版） |
| macOS | aarch64 与 x64 的 `dmg` / `app` 安装包（由发布流水线构建） |
| Linux | x64 的 `deb` / `AppImage` 安装包（由发布流水线构建） |

桌面客户端是基于 Rust 的原生外壳，复用本机 Python 群聊监控台，不内置 Python 与仓库源码。
请先安装 Python 3.9+ 并保留一份本仓库检出（如 `git clone https://github.com/YangToCome/Patchbay.git`）。
外壳按以下顺序定位仓库：`PATCHBAY_ROOT`（可用 `setx PATCHBAY_ROOT "<仓库路径>"` 显式覆盖）、
`~/.hcb/desktop.json` 中的 `repoRoot`（`hcb room ui` 启动时自动写入，安装版无需环境变量即可找到仓库）、
从可执行文件或当前目录向上探测 `hcb.py`。默认从 `PATH` 查找 `python`（可用 `PATCHBAY_PYTHON` 覆盖）。
客户端会在后台以随机回环端口启动 `hcb.py room ui --no-open`，待 `/api/rooms` 就绪后打开监控台；
关闭窗口只隐藏到系统托盘，退出时 `kill()` 并 `wait()` 回收 Python 子进程。以当前源码构建的 NSIS
安装包带有 Patchbay 品牌图标、安装页眉与侧栏位图，并提供简体中文/英文安装界面；多尺寸 `.ico` 与
PNG 图标由 `desktop/scripts/gen-icons.py` 生成。Windows 10 需安装 WebView2 Runtime（Windows 11 已内置）。

## 使用说明

| 命令 | 作用 |
|---|---|
| `hcb --version` / `hcb -V` | 输出 `hcb <版本号>` 并以退出码 `0` 结束，版本来自运行时单一来源。 |
| `hcb list` | 每会话一行：`agy <conversationId> …`、`codex <threadId> …`、`claude <sessionId> … perm=<permissionMode> inbound=<策略>`、`acc=<participant>`。`--json` 输出完整发现记录，`--json-out <file>` 同时写入文件，`--probe` 追加逐会话 `agentapi` 可达性探测（慢）。`--self` 只输出当前 AI 会话的确定性身份（无法证明时 failed，退出码 `2`）。 |
| `hcb send <id> "消息"` | 投递进该会话，平台按 ID 自动推断（完整 ID 或至少 6 位的唯一前缀）。`--resume` 对 Codex 线程跑一轮，或唤醒已卸载的 Claude 会话（Claude 亦可用 `--claude-resume <id>`）；会触发对方模型，刻意不做默认。`--from <platform:id>` / `--raw` 控制回邮信封。`--stdin` 或 `--message-file <path>` 免 Shell 转义读入正文。兼容显式旗标：`--agy`、`--codex`、`--codex-resume`、`--claude`。 |
| `hcb inbox [participant]` | 读 ACC 收件箱，不唤醒对端。省略 `participant` 时按当前目录解析；`--wait N` 最多阻塞 `N` 秒；`--cwd DIR` 指定工作区目录。别名：`receive`。 |
| `hcb reply <messageId> "消息"` | 以该消息收件人的身份回复 ACC 消息。工作区与身份从本地 ACC 事件日志反查。旧语法 `hcb reply <participant> <messageId> "消息"` 仍兼容；`--cwd DIR` 可覆盖工作区反查；`--stdin` / `--message-file` 提供正文。 |
| `hcb room <子命令>` | 多智能体房间总线（别名 `group`）。`create <room> [--topic "..."] [--members p1:id1,...] [--max-hops 4]` 创建或更新房间；`join <room> [member...]` 与 `leave <room> [member...]` 管理成员（省略成员则用自身检测身份，`--no-push` 标记为纯拉取成员）；`list [--json]` 列出房间；`info <room>` 展示成员与游标进度；`send <room> [message]` 广播或定向发送（`--to`、`--reply-to`、`--idempotency-key`、`--no-push`、`--resume`）；`inbox <room> [--member p:id] [--since N] [--wait N] [--ack]` 读增量；`history <room> [--since N] [--limit N]` 回看日志；`ui [room] [--port 0] [--host 127.0.0.1] [--no-open] [--once]`（别名 `view`、`window`）启动只读本地监控窗口。 |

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
| `channel` | `send` | 投递通道：`agentapi`、`codex-daemon`、`codex-exec-resume`、`codex-queue` 或 `claude-pipe`。 |
| `target` | `send`、失败的 `list --self` | 解析后的会话、线程、会话 ID 或消息 ID。 |
| `detail` | `send`、`inbox`、`reply`、失败的 `list` | 人类可读字符串或结构化对象；机器可读字段见下方各行。 |
| `detail.reason` | 失败或暂挂原因 | 例如 `daemon_unreachable`、`codex_not_loaded_reopen_to_view`、`claude_session_unloaded`、`cross_session_refused`、`claude_desktop_inbound_held_unsupported`、`cross_project_denied`、`language_server_unreachable`、`claude_inbound_held`。 |
| `detail.delivery` | `send` 判定细节 | 通道级证据：`accepted`、`queued_on_busy_session`、`dropped_or_unapprovable`、`held_for_approval`、`held_by_policy`、`resumed_turn` 或 `resume_timeout`。 |
| `detail.visibleInDesktop` | 冷 `codex-exec-resume` 发送与冷 CLI `--resume` 发送（ZCode、WorkBuddy、DSH、OpenCode） | `false` 表示未确认桌面端已显示；重新打开线程或会话检查消息。冷 CLI 回执还带 `reason=<platform>_cold_resume_reopen_to_view` 与中文 `note`；实时 `codex-queue` 回执不带此冷线程字段。 |
| `claude.sessions[]` | `hcb list --json` | `crossSessionInbound` 为可见配置合成的策略或 `null`；`inbound` 包含模式默认值（`accept`、`hold`、`refuse`）；`entrypoint`、`kind`、`supportsHoldDialog` 描述宿主。 |
| `self` | `hcb list --self`；`list --json` 中匹配的会话 | `--self` 下为身份对象（`platform`、`id`、`confidence`、`source`；Claude 记录另含 `pid`、`cwd`、`name`、`permissionMode`、`hostSessionId`）。发现记录中匹配条目带 `self: true`。 |
| `acc.openSessions` | `hcb list --json` | 处于 open 状态的 ACC 身份（`participant`、`workspaceId`、`harness`、`checkoutRoot`）。 |
| `antigravity`、`codex`、`claude` | `hcb list --json` | 发现记录分块；`codex.daemonReachable` 与 `antigravity.desktopEndpoint.alive` 暴露通道可达性，`self` 标记调用者自身会话。 |
| `count`、`messages` | `inbox` | 返回消息数量及其 `messageId`、`fromParticipantId`、`subject`、`body`、`sentAt`、`bodyBytes` 字段。 |
| `participant`、`workspace` | `inbox`、`reply` | 使用的 ACC 身份与 attach 解析出的工作区目录。 |
| `inReplyTo` | `reply` | 被回复的 `messageId`。 |
| `candidates`、`raw` | 失败 / 空 `inbox` | `candidates` 列出歧义 ID 或缺失的 ACC 身份；`raw` 在无法解析结构化结果时保留原始输出。 |
| `deliveries` | `room send` | 逐成员投递明细数组：`member`、`delivery`（`sent`、`queued`、`failed`、`unknown`、`stored_for_pull`、`stored_pull_only`），另含可选的 `channel` 与 `detail`。 |
| `seq`、`eventId` | `room send`、`room inbox`、`room history` | 房间内单调递增的消息序号，以及 `--reply-to` 引用的事件 ID。 |
| `hop`、`maxHops`、`callerChain` | `room send`、`room inbox` | 防环预算：回复跳数、房间上限，以及产生该消息的发件人链路。 |
| `idempotencyKey` | `room send`、`room inbox` | 调用方给出的去重键；相同 `(from, key)` 再次提交只返回既有事件，并带 `detail.deduped = true`。 |
| `nextSeq` | `room inbox` | 本次返回的最大序号，便于调用方继续增量拉取。 |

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
| `queued` | 排在正在运行的回合之后（agentapi、Codex daemon、Codex 桌面队列或忙碌的 Claude 直投会话） | `0` |
| `received` | `inbox` 返回了消息 | `0` |
| `self` | `hcb list --self` 已证明当前调用会话的身份 | `0` |
| `failed` | 被拒绝或不可达，原因见 `detail` / `detail.reason`（如 `claude_session_unloaded`、`cross_session_refused`、`daemon_unreachable`） | `2` |
| `unknown` | 尚未确认送达。暂挂的消息以后仍可能放行，不要自动重发。 | `3` |

### Claude 入站检查

发送前先看 `hcb list` 的 `inbound=`。`accept` 允许尝试直投；`refuse` 直接返回
`cross_session_refused`，不写管道。暂挂时要区分接收端：

- **`hold(no-dialog)`**：Claude Desktop 没有跨会话审批框。HCB 也将 IDE、SDK 和非交互宿主视为
  无法弹框，直接返回 `failed`（退出码 `2`、`claude_desktop_inbound_held_unsupported`），
  不读取密钥，不打开管道。
- **`hold(terminal)`**：仅交互式终端能显示默认暂挂的审批框。没有新活动时，HCB 返回
  `unknown` / `held_for_approval`。审批框通常在 5 分钟后过期（`dialogExpiry`），与 HCB 的观察窗不同。
- **`hold(policy)`**：终端按设置暂挂，不等待点击。HCB 返回 `unknown` / `held_by_policy`。
  显式暂挂不按上述时限过期，生效策略变为 `accept` 才会放行。

若因 `bypassPermissions` 默认暂挂，优先把接收会话切换为 **Auto**。只有信任所有来源时，才考虑
在 `~/.claude/settings.json` 设置 `{"crossSessionInbound":"accept"}`，这会影响整个用户账户。
检查项目 `.claude/settings.json` 和 `.claude/settings.local.json` 中的限制：这两处只能收紧策略，
不能授权。显式暂挂或非法值须先处理，`refuse` 优先。详见
[Claude Code 入站规则](https://code.claude.com/docs/en/settings-reference#crosssessioninbound)。

在 Claude Desktop `20.3155.1.0` 与 Claude Code `2.1.358` 的实测中，用户级 `accept` 设置对运行中的
`bypassPermissions` 会话立即生效，无需重开标签页。

### 房间：多智能体广播

房间 `--resume` 按成员授权冷启动。在线 Claude 仍走管道，只有未挂载会话才冷启动。Codex 优先走
守护进程，随后对正开在 Codex Desktop 0.180+ 的线程走官方 `codex queue`；仅在守护进程不可达或
不认识该线程时才回退，并冷唤醒已关闭线程。冷 `codex-exec-resume` 回执标记
`detail.visibleInDesktop=false` 与 `detail.reason="codex_not_loaded_reopen_to_view"`；本地 CLI/rollout
成功不代表桌面端已显示，需重新打开线程检查消息。实时 `codex-queue` 回执不带该标记。不带 `--resume` 时，
后台冷 Codex 成员（无守护进程、无桌面锁）记为 `stored_for_pull`。ZCode、WorkBuddy、DSH、OpenCode 的冷 CLI
`--resume` 把消息写入会话存储后进程即退出，已打开的桌面窗口不会自动热刷新；它们的 `sent` 回执同样带
`detail.visibleInDesktop=false`、`detail.reason="<platform>_cold_resume_reopen_to_view"` 与中文 `note`。
房间扇出在有多个真实推送目标时并发执行（最多 8 路线程），`deliveries` 顺序与成员顺序一致，单个慢速冷唤醒
不再阻塞在线的 Antigravity 或 Claude 成员。超时不重发。冷启动会清除继承的会话身份。
回复时请使用推送信封中为收件人生成的 `--from`。

一个房间就是 `~/.hcb/rooms/<room>/` 下的目录，里面有一条追加写的 `events.jsonl`。消息先落盘、再扇出：
有实时通道的成员被直接推送；没有通道的成员（PI-Desktop、MiniMax 会话、未挂载的冷会话）记为
`stored_for_pull`，用 `hcb room inbox <room> --wait 60 --ack` 拉取。

```bash
# 建房间，并让成员用自身检测到的身份加入
hcb room create demo --topic "发布评审" \
  --members "claude:<id>@主控,agy:<id>@审查员,pi:<id>"
hcb room join demo                 # 以当前调用会话身份加入（检测身份）
hcb room join demo --role 执行者   # 加入时显式指定协作角色
hcb room join demo --no-push       # 以纯拉取成员身份加入
hcb room role demo claude:<id> 首相 # 随时设定/修改成员角色

# 广播给全体，或定向某成员，或回复某条事件
hcb room send demo "开始评审"
hcb room send demo "你那块呢？" --to "pi:<id>"
hcb room send demo "答复" --reply-to evt_1a2b3c4d5e6f7890
hcb room send demo "我的结论" --role 主控

# 拉取侧：阻塞等待新消息并推进游标
hcb room inbox demo --wait 60 --ack
hcb room history demo --limit 20
```

两条规则让房间不至于变成乒乓回环：回复继承父事件的跳数（`--reply-to` 令 `hop = 父事件.hop + 1`
并把发件人追加进 `callerChain`），超过 `maxHops` 的消息以 `detail.reason = "hop_limit_exceeded"`
被拒绝；`--idempotency-key` 让相同 `(from, key)` 的重复提交只返回既有事件并带
`detail.deduped = true`，不会二次推送。

### 独立群聊窗口：`hcb room ui`

`hcb room ui [room]`（别名 `view`、`window`）在 `127.0.0.1` 随机空闲端口启动本机回环 HTTP 服务，
并弹出 Edge/Chrome `--app` 独立窗口（两者都不存在时回退默认浏览器）。离线单页模板拆在
`native/room_ui_page.html` 并由 `room_ui.PAGE_HTML` 读取，零外部资源；窗口从 `seq=1` 完整回放历史，
增量轮询且不重置已展开的折叠框，并按 `~/.hcb/rooms/<room>/receipts.jsonl` 合并持久化的投递回执。
每条消息自带默认折叠的发件成员执行详情（思考、工具调用、输出结果）与投递回执；右侧成员抽屉可展开
十款平台的完整执行轨迹。窗口宽度不超过 1080px 时抽屉默认收起为浮层，并提供直观的 `✕ 收起` 按钮；
`--app` 独立窗口默认以 1360×860 的舒适尺寸打开。所有详情与子步骤默认折叠，仅手动点击展开。轨迹接口
只暴露房间成员范围
（没有全局任意会话轨迹端点）；不在活会话列表里的 Claude 成员会只读扫描
`~/.claude/projects/**/<sid>.jsonl` 补全标题与工作目录；单条消息的轨迹窗口最多回溯 10 分钟，
窗口过大时自动聚焦本轮对话；时间参数发送前会做数值校验，时间窗内零步骤时提供“一键加载最近 30 步”
兜底。每条消息卡片顶部以醒目的角色徽章（如 `🎯 主控`、`⚖️ 首相（工程侧）`）加工具全称
（`Antigravity`、`Claude Code`、`Codex`、`WorkBuddy` 等）为主身份，会话标题、短 ID 与时间退居次要行；
成员未显式设角色时，按房间首条广播（`发起人 / 主控`）、内置 `roles/huanguan` / `roles/shouxiang`
协议标记或推送模式（`协作成员` / `拉取成员`）自动推断。消息流顶部提供按角色筛选的快捷胶囊。左侧新增
`+ 新建房间`（房间名、Topic、maxHops 与本机十工具会话勾选，支持筛选/刷新）；房间头部新增
`⚙️ 管理房间`（修改 Topic/maxHops，危险区需输入房间名二次确认删除）；右侧新增 `+ 拉人入群`，每张成员卡
展示角色徽章、权限档位徽章（`👑 主控` / `🤝 协作` / `👁️ 只读`）与模型标签（`🧠 gpt-5.4` 或
`🧠 客户端默认`）。成员卡 `⚙️ 配置` 面板可改角色、模型、推送与四项权限开关，`保存配置` / `移出房间`
均原地更新且不关闭已展开的折叠框。回环 API 新增 `GET /api/catalog`（不含凭据的本机会话白名单）以及
`POST /api/rooms`、`/config`、`/delete`（需输入房间名 `confirm`）、`/members`（`add`/`remove`）与
`/member-config`，旧 `/member-role` 保持兼容；`send_event` 会拦截禁言成员的发言与未授权全员广播，
`fan_out` 不会冷唤醒 `allowResume=false` 的成员。底部发言框以 `user:ui`（显示为 `👤 人类指挥官` / `Web 监控台`）
调用仅限回环的 `POST /api/rooms/<room>/send`，校验房间、非空且不超过 32 KiB 的正文、房间成员目标、
角色与 JSON 类型。收件人区域（`#composerTargets`）是可视化复选框芯片组：`全体成员（广播）` 默认勾选，
其后列出所有已加入成员的复选框并同时显示角色徽章与工具全称；勾选任意成员会自动取消全体，勾选全体会
清空单项，不选任何项也按全体广播处理。署名字段改名为 `我的署名`（`默认: 人类指挥官`）。原来易误解的
“仅落盘不推送”改为两个显式开关：`实时推送给在线成员`（默认勾选，取消后 `noPush=true` 并显示灰字
`仅记录到群聊，不通知任何 AI`）与 `唤醒离线成员 (WorkBuddy/冷Codex)`（默认不勾选，仅在实时推送开启时
可用）；勾选唤醒会发送 `resume=true`，后端仅在 `noPush=false` 时接受，`fan_out` 仍只冷唤醒已开启
`allowResume` 权限的成员。发送成功只增量追加新消息，不关闭已展开的折叠框。`POST /api/rooms/<room>/send`
会立即响应：事件同步落盘（权限、hop 与参数校验失败仍同步返回 400/403）；`noPush=true` 时同步写入
`stored_pull_only` 回执，实时推送则返回 `status: "queued"` 与 `pendingFanout: true`，并先追加“投递中…”
回执占位。后台守护线程随后执行并发 `fan_out()` 并追加最终回执；每 1.5 秒的轮询携带 `receiptsRev`
（已看到的 `receipts.jsonl` 记录条数），`GET /api/rooms/<room>` 只返回之后追加的 `receiptsUpdated`，
页面仅局部刷新已有卡片的 `.msg-receipts .fold-body`，绝不关闭已展开的 `<details>`。当
`detail.visibleInDesktop` 为 `false` 时，回执提示优先显示 `detail.note`（无 `note` 时回退默认中文重新
打开提示），冷唤醒回执因此能直接说明桌面窗口为何尚未刷新。角色胶囊旁的
关键词搜索框与角色筛选叠加，匹配正文、发件人名称或角色；筛选区第二行新增按 Agent 工具筛选的
`#platFilterBar`（`全部工具` + 房间内出现的各工具），与角色筛选、关键词搜索三重叠加。监控台采用
Apple macOS/HIG 视觉语言：深/浅色系统灰层次与 Apple System Blue（深色 `#0a84ff` / 浅色 `#007aff`），
`.topbar` 与 `.modal` 毛玻璃（`backdrop-filter: blur(20px) saturate(180%)`、`0 24px 60px rgba(0,0,0,0.45)`
阴影、12/16/999 px 圆角），`-apple-system` / `SF Pro Text` 字体栈、细滚动条与聚焦光环
（`0 0 0 3px rgba(10,132,255,0.28)`），创建/加入/发送/保存为主色蓝按钮。新建房间与拉人入群弹窗在
搜索框下新增 `.catalog-plat-bar` 平台筛选胶囊（`全部 (N)` + 各工具计数），与搜索框叠加筛选目录；
会话项改为双行排版（复选框、柔和平台标签、完整标题与绿/灰状态点胶囊 / `cleanCwd` 清洗后的目录与
短 ID），底部显示 `已选 N 个会话`。顶栏 `导出 MD` 用浏览器 `Blob` 与
`URL.createObjectURL` 将当前房间（房间名、Topic、所有消息的 `#seq`、角色、工具全称、时间、正文）
纯前端导出为 Markdown，零后端写盘。
`--no-open` 只启动服务并输出一行 `status: "serving"` 的 JSON；
`--port` 与 `--once` 便于自动化。

```bash
hcb room ui live-chat              # 独立桌面窗口
hcb room ui live-chat --no-open    # 只启动服务并输出一行 JSON
```

### 可选 Tauri v2 原生桌面壳（`desktop/`）

仓库在 `desktop/` 下提供一个可选的 **Tauri v2**（Rust）原生外壳。它不替代 Python CLI 或
`hcb room ui` 启动器，而是把同一个本机网页控制台装进 WebView2 窗口并补充系统托盘；Python 测试与
运行时仍保持零第三方依赖，只有构建或运行该外壳才需要 Rust 工具链。

```bash
# 前置：Rust 1.92+（cargo）；Windows 另需 MSVC Build Tools，Linux 需 webkit2gtk/gtk 开发包
cd desktop/src-tauri
cargo test                         # 纯 Rust 单测：python3 回退、desktop.json 路径解析、端口分配、参数构造、HTTP 探测、kill+wait 回收
cargo build --release              # 产出 target/release/patchbay-desktop(.exe)
target/release/patchbay-desktop    # 或直接 cargo run
```

启动时外壳按 `PATCHBAY_ROOT`、`~/.hcb/desktop.json` 的 `repoRoot`（由 `hcb room ui` 写入）、从可执行
文件/当前目录向上探测 `hcb.py` 的顺序定位仓库，绑定 `127.0.0.1:0` 取得空闲端口，并以无控制台窗口方式
（Windows `CREATE_NO_WINDOW`）拉起
`python hcb.py room ui --host 127.0.0.1 --port <port> --no-open`。`GET /api/rooms` 返回 `200` 后，
主窗口（居中 1360×860，最小 960×640，标题 `Patchbay — 多智能体协作控制台`）导航到
`http://127.0.0.1:<port>/` 并展示完整监控台。系统托盘菜单包含 `显示主窗口`、`重新加载`、`退出 Patchbay`，
左键单击托盘恢复并聚焦窗口；点击窗口关闭按钮只隐藏到托盘，后台总线继续运行；选择 `退出 Patchbay`
（或任何 `RunEvent::Exit`）会 `kill()` 并 `wait()` 回收 Python 子进程，不留孤儿进程。可用
`PATCHBAY_PYTHON` 覆盖 Python 解释器；把 exe 移出仓库时用 `PATCHBAY_ROOT` 指向含 `hcb.py` 的目录，
或运行一次 `hcb room ui` 让 `~/.hcb/desktop.json` 记录仓库路径。品牌资产位于 `desktop/src-tauri/icons/`，
由 `python desktop/scripts/gen-icons.py` 生成并接入 `bundle.icon` 与 `bundle.windows.nsis`。
`desktop/src-tauri/target/` 构建缓存已在 `.gitignore` 中排除。

POSIX 下外壳按 `PATH` 优先探测 `python3` 再回退 `python`，`PATCHBAY_PYTHON` 始终优先；home 目录同时
兼容 `USERPROFILE` 与 `HOME`。平台覆盖配置固定 `bundle.targets`：`tauri.windows.conf.json`
（`nsis`/`msi`）、`tauri.macos.conf.json`（`dmg`/`app`）与 `tauri.linux.conf.json`
（`deb`/`appimage`），在 `desktop/` 运行 `npx --yes @tauri-apps/cli@2 build` 即可构建当前平台安装包。
`hcb room ui` 启动器同样在 Windows 查找 Edge/Chrome、macOS 查找 `/Applications/Google Chrome.app`
或 `Microsoft Edge.app`、Linux 查找 `google-chrome` / `chromium` / `microsoft-edge`，找不到时回退
`webbrowser.open`。`.github/workflows/release-desktop.yml` 在 Ubuntu、macOS、Windows 三端运行 Python
与 Rust 测试；`v*` 标签或手动 `workflow_dispatch` 触发 `build-desktop` 矩阵构建 Windows x64、macOS
aarch64/x64 与 Linux x64 安装包，并在标签触发时自动上传 GitHub Release。后续新推送的 `v*` 标签版
Release 还会附带 `patchbay-<tag>-project.zip`，由 `git archive` 从标签源码生成，不含 `.git` 与未跟踪构建缓存。

## 怎么工作

```
                        ┌────────────────────────────────────────┐
     终端 ─────────────▶│  hcb  list / send / inbox / reply / room│
                        └──────┬─────────────────┬───────────────┘
                               │                 │
        ┌──────────────────────┘                 └──────────────────────┐
        ▼                                                               ▼
 native/native-sessions.py                                  native/native-send.py
 “谁在跑”                                                   “把字节放进正确的门”
   • Antigravity 会话库                                       • Antigravity → agentapi HTTP
   • Codex rollout 文件 + 线程存储                            • Codex       → app-server WS / 桌面队列
   • 系统窗口（EnumWindows）+ ACC 身份绑定
   • native/native-harnesses.py：WorkBuddy / DSH / ZCode
     / OpenCode / StepCode / PI-Desktop / MiniMax（只读）

 native/native-claude.py                native/room.py
   • Claude sessions/<pid>.json           • ~/.hcb/rooms/<room>/events.jsonl
   • Claude      → 命名管道               • 扇出、跳数预算、游标、--wait
```

`list` 会把 harness 自己拆成三层的东西重新对齐：一个 OS 窗口、一个内部会话（Antigravity conversation /
Codex thread / Claude session）、一个消息身份（ACC participant）。`send` 直接从 ID 推断平台 —— 只读
权威的本地数据源，不猜 —— 再交给真正能到达那个会话的通道。对没有实时门的七款工具，同一套解析负责
在“冷唤醒（`--resume`）”“只拉取裁决”与“房间总线”之间做出选择。

## 设计原则

1. **不猜身份。** 每次解析都读权威本地数据（会话库、rollout 文件、会话注册表、ACC 事件日志）。
   候选不唯一时列出来，而不是挑一个。
2. **只认结构化判定。** `sent / queued / failed / unknown` 来自 JSON 回执、投递枚举和退出码，
   绝不从人类可读输出里嗅子串。这条有实际教训：`codex-sendmessage` 对 “no matching session”
   的错误退出码是 `0`。
3. **`unknown` 永不重试。** 说不清就是说不清。往别人的上下文里悄悄重发一条消息，比一条报错的命令更糟。
4. **五个动词，零基础设施。** 没有服务器、没有数据库、没有自研 daemon、没有第三方 Python 包。
   安装的 Python 源码就是运行的代码。
5. **只读存储，不碰密钥。** 发现阶段的 SQLite 一律 `mode=ro` 打开并在 `finally` 关闭；OpenCode 只经
   CLI 查询而不碰它的数据库；任何凭据文件（`*.key`、`auth.json`、票据）一律不读。需要密钥的 harness
   只在你显式交付时才工作（`HCB_STEPCODE_COOKIE`）。
6. **没有门就不投递。** 没有入站通道时，Patchbay 直说（`pi_pull_only`、`minimax_pull_only`、
   `*_requires_resume`）并指向房间总线，绝不伪造 `sent`。
7. **安装位置问注册表。** 冷唤醒 CLI 一律经 Windows 卸载注册表定位（`DisplayName` →
   `InstallLocation`），不猜路径、不扫全盘；工具没装时诚实返回 `*_cli_unavailable`，不装样子。

## 配置

Patchbay 没有配置文件；行为由 CLI 参数与各 harness 在用户目录下发布的本地存储决定：

| 存储 | 默认位置 |
|---|---|
| Antigravity | `~/.gemini/antigravity/`（`conversation_summaries.db`、`daemon/hub_*.json`） |
| Codex | `~/.codex/sessions/`、`~/.codex/thread-writer-locks/`、`~/.codex/queue_1.sqlite` 与本机 `ws://127.0.0.1:4599` 上的 `app-server` |
| Claude Desktop | `~/.claude/sessions/<pid>.json` 与 `<pid>.<hash>.key` |
| ACC | `~/AppData/Local/acc/workspaces/` |
| WorkBuddy | `~/.workbuddy/workbuddy.db`、`~/.workbuddy-ai/workbuddy.db`、`~/.workbuddy/sessions/<pid>.json` |
| DSH | `~/.dsh/storages/session_projcache.json`、`~/.dsh/sessions/**/` |
| ZCode | `~/.zcode/cli/db/db.sqlite`、`~/.zcode/v2/tasks-index.sqlite` |
| MiniMax | `~/.minimax/v2/sqlite/runtime-state.sqlite` |
| OpenCode | `opencode-cli api session.list`（绝不打开它的本地数据库） |
| StepCode | `~/.stepcode/agent/index/session-search.v1.db`、`~/.stepcode/agent/sessions/**` |
| PI-Desktop | `~/.pi-desktop/pi.sqlite` |
| 房间总线 | `~/.hcb/rooms/<room>/`（`HCB_HOME` 可覆盖根目录） |
| 已安装程序 | Windows 卸载注册表（`HKCU`/`HKLM\...\Uninstall`）—— WorkBuddy、DSH、ZCode、OpenCode、StepCode 与 Node.js 的安装目录 |

| 项 | 默认值 | 说明 |
|---|---|---|
| 身份前缀最小长度 | 6 个字符 | 更短的前缀一律不匹配 |
| `hcb list` 模式 | 快速 | `--probe` 追加逐会话 `agentapi` 可达性探测（每个 8 秒超时） |
| `hcb list` 子进程超时 | 240 秒 | 超时返回 `failed` JSON，退出码 `2` |
| `hcb inbox --wait` | 15 秒 | 收件箱调用超时为 `max(60, wait + 30)` 秒 |
| `hcb send` 子进程超时 | 330 秒（Claude / `native-send.py`） | 超时返回 `unknown` JSON，退出码 `3` |
| `hcb room` 跳数预算 | 4（`--max-hops`） | 超出预算的回复以 `hop_limit_exceeded` 拒绝，退出码 `2` |
| `hcb room inbox --wait` 轮询 | 0.5 秒 | 只探测事件日志的大小与 mtime，不整文件重读 |
| `hcb room` 存储 | `~/.hcb/rooms/<room>/` | `HCB_HOME` 覆盖根目录；`meta.json` 与游标原子写入；扇出回执另存 `receipts.jsonl` |
| Antigravity `agentapi` 投递超时 | 30 秒 | |
| Codex daemon 投递超时 | 60 秒 | |
| Codex `--resume` 超时 | 300 秒 | 超时返回 `unknown`，并重新检查 rollout 文件 |
| Codex 桌面队列观察窗 | 2.0 秒 | 每 0.15 秒以 `mode=ro` 查询 `queued_items` 并检查 rollout 增长 |
| Claude 管道鉴权等待 | 0.8 秒 | 之后每 0.1 秒只读探活一次，最多 2.5 秒 |
| Claude 暂挂观察窗 | 1.2 秒 | 仅限交互终端默认暂挂：新进入 busy 或 `updatedAt` 增长才算有活动 |
| Claude `--resume` 超时 | 300 秒 | 超时返回 `unknown`，并重新检查转录文件 `(mtime, size)` |
| Codex 发现上限 | 最新 25 个线程 | 更早的线程不会列出 |
| `hcb list` 文本行数上限 | Codex 15 行 / Claude 10 行 | `--json` 返回全量 |

实验性的 `wsl/` 脚本还会读取 `WIN_USER`、`WSL_NODE`、`ACC_MCP_JS`、`ACC_DATA_HOME`、
`ACC_MCP_WORKSPACE`、`ACC_MCP_PARTICIPANT` 与 `ACC_RPC_TIMEOUT_MS`，日常使用不需要设置。

## 项目结构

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
├── desktop/                      # 可选 Tauri v2（Rust）原生桌面壳
│   ├── dist/index.html           # 零外链启动页
│   ├── package.json
│   ├── scripts/gen-icons.py      # 纯标准库品牌图标 / NSIS 位图生成脚本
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

本地生成物已被 `.gitignore` 忽略，不属于分发包：`__pycache__/`、`*.py[cod]`、`*.log`，以及
`.inbox.txt`、`inbox-*.json`、`hist-*.json`、`attach-*.json`、`*-snapshot.json` 等证据快照。

## 依赖与开发

- **运行时依赖**：仅 Python 3.9+ 标准库。
- **开发依赖**：无额外依赖，测试仅用标准库 `unittest`、`tempfile`、`unittest.mock`。
- **工作树单测规模**：505 项（2027-01-02 以 `python -m unittest discover -s tests` 统计）。

```bash
python -m unittest discover -s tests -v
python -m py_compile hcb.py native/native-send.py native/native-claude.py native/native-sessions.py native/native-harnesses.py native/room.py native/room_ui.py native/room_ui_avatars.py native/room_ui_icons.py native/traces.py scripts/install-skills.py
git diff --check
```

仓库级规则（稳定分支、scope、合并拓扑、门禁）见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 核心术语

| 术语 | 含义 | 对应源码 |
|---|---|---|
| Harness | 与 Patchbay 对话的 AI 编码应用及其原生会话（Antigravity、Codex、Claude Desktop）。 | `native/` |
| 会话 / conversation / thread | 一个原生会话：Antigravity `conversationId`、Claude `sessionId`、Codex `threadId`。 | `native/native-sessions.py`、`native/native-claude.py` |
| 通道（Channel） | 单次投递使用的传输方式：`agentapi`、`codex-daemon`、`codex-queue`、`codex-exec-resume`、`claude-pipe`。 | `native/native-send.py`、`native/native-claude.py` |
| ACC / participant | agents-can-communicate，跨 harness 的共享文件型消息存储；participant 是总线上的消息身份。 | `hcb.py`、`acc` CLI |
| 回邮信封 | 为 AI 会话发送前置的单行 `[hcb from=<platform>:<id> reply="hcb send <id> \"...\""]` 头，收信方可直接回信。 | `hcb.py`（`_with_envelope`） |
| 自身身份（Self identity） | 将当前进程环境变量与本地权威注册表交叉校验得到的确定性 `(platform, id)`，不猜测。 | `hcb.py`（`detect_self`） |
| 判定（Verdict） | 结构化投递结果：`sent`、`queued`、`received`、`failed` 或 `unknown`。 | `hcb.py`、`native/*` |
| Rollout / 转录 | 作为投递证据的 harness 本地会话日志（Codex `rollout-*.jsonl`、Claude `<sessionId>.jsonl`）。 | `native/native-send.py`、`native/native-claude.py` |
| 房间（Room） | 多智能体共享总线目录 `~/.hcb/rooms/<name>/`，含成员、追加写事件日志与逐成员游标。 | `native/room.py` |
| 跳数 / `callerChain` | 房间的防环预算：回复深度、房间上限，以及一条消息背后的发件人链路。 | `native/room.py` |
| 纯拉取成员 | 没有入站门（PI-Desktop、MiniMax）的房间成员，靠 `hcb room inbox --wait` 轮询取消息。 | `native/native-harnesses.py` |

## 支持的应用与平台

以下在一台 Windows 11 机器上、对着真实的 harness 版本实测。如实记录，不美化。

| 平台 | 用途 | 接入通道 | 角色 | 当前支持级别 | 实测前置条件 |
|---|---|---|---|---|---|
| **Antigravity Desktop** | 发现会话并向运行中的桌面会话注入消息 | 语言服务器上的本地 HTTP `agentapi`；hub 元数据在 `~/.gemini/antigravity/daemon/hub_<port>.json` | 原生桌面 harness | ✅ 消息出现在原生窗口，agent 就在窗口里处理 | 桌面版运行中且有存活 hub（校验 PID 与端口）；在 Antigravity 会话内发起的跨项目发送受同项目规则约束（`cross_project_denied`） |
| **Codex Desktop / CLI** | 发现线程并投递消息，或显式跑一轮 | `ws://127.0.0.1:4599` 上的 `app-server` WebSocket daemon（`codex-daemon`）；正开在 Codex Desktop 0.180+ 的线程走官方 `codex queue`（`codex-queue`）；显式 `--resume` 走 `codex exec resume`（`codex-exec-resume`） | 原生 harness，桌面 + CLI | ✅ 对在桌面 App 里已关闭的线程；✅ 对正开在 Codex Desktop 0.180+ 的线程经 `codex-queue` 实时送达（被消费判 `sent`，当前回合忙判 `queued`）；❌ 无 daemon 且未在桌面打开的冷线程保持 `daemon_unreachable`，除非显式 `--resume` | 普通 `send` 需 daemon 运行；`codex queue` 需 Codex CLI 0.180+；`--resume` 需 `codex` CLI 与 rollout 文件存在 |
| **Claude Desktop（Code 标签页）** | 发现 Code 标签页会话、经每会话管道投递，或唤醒已卸载会话 | 每会话命名管道 `\\.\pipe\LOCAL\cc-msg-*`（`claude-pipe`）；显式 `--resume` 走 `claude -p --resume` | 原生桌面 harness | ✅ 端到端，以对方回信验证；权限感知判定；已卸载标签页返回 `claude_session_unloaded`，需 `--resume` | 直投需管道存活且 `inbound=accept`。`hold(no-dialog)` 在鉴权前失败，桌面端没有跨会话批准按钮 |
| **ACC 总线** | 读收件箱（不唤醒对端）并回复已记录消息 | 经本机 `acc` CLI 访问共享文件型 ACC 存储 | 跨 harness 消息总线 | ✅ 收件箱与回复均已实测 | `acc` 在 `PATH` 里；本机已 attach 为 participant（工作区由本地会话记录与事件解析） |
| **WorkBuddy** | 从 `workbuddy.db` 发现会话；按需冷唤醒 | `node <runner> -p --resume <id> --output-format json -- <正文>`（仅 `--resume`；正文走 `--` 之后的位置参数，带上会话 cwd 与 `CODEBUDDY_CONFIG_DIR` / `WORKBUDDY_CONFIG_DIR`；退出码 0 但会话 `.jsonl` 无增长时返回 `failed`（`workbuddy_resume_no_session_growth`））。`<runner>` 从 WorkBuddy/WorkBuddyAI 内置 `codebuddy-lite-wb.mjs` 与全局 npm `@tencent-ai/codebuddy-code/dist/codebuddy-lite-wb.mjs` 中，按各自 `product.json` 对应鉴权文件（`%LOCALAPPDATA%\CodeBuddyExtension\Data\Public\auth\<product>.info`，仅 stat 元数据）最新者选择；缺少匹配登录时在 spawn 前返回 `failed`（`workbuddy_cli_unauthenticated`），并给出含 node、runner、product、鉴权文件/目录与配置目录的中文提示 | 外部 harness | ✅ 发现已实测；🟡 冷唤醒鉴权路径于 2026-12-31 修复：鉴权存储与 `CODEBUDDY_CONFIG_DIR` 无关且按 product 分开（`workbuddy-desktop`、`workbuddy-desktop-ai`、`Tencent-Cloud.coding-copilot`），现按最新登录态选择 runner（全局 `codebuddy` 登录最新时优先用它），`Authentication required` 错误附带精确中文重登录提示；测试未触发真实模型回合 | 发现需 `workbuddy.db`；安装目录取自 Windows 卸载注册表（`DisplayName` → `InstallLocation`）或全局 npm `codebuddy`；需与 runner 的 product 匹配的已登录鉴权文件 |
| **DSH** | 从 `session_projcache.json` 与会话目录发现会话；按需冷唤醒 | `<安装目录>/resources/runtime/cli/bin/dsh.cmd --profile headless --session-id <id> --json -`（仅 `--resume`，正文走 stdin） | 外部 harness | ✅ 发现已实测；✅ 启动器已从注册表定位并在真实安装上跑通 `--help`；🟡 冷唤醒已在活会话上实测（2026-12-24）：桌面会话运行在 one-shot headless runner 无法组合的 agent preset 下 —— `hcb` 返回 `failed`（`dsh_headless_cli_failed`）并提示改用 `hcb room send` | 发现需 `~/.dsh/sessions/`；`dsh.cmd` 由卸载注册表定位 |
| **ZCode** | 从 `db.sqlite` 与 `tasks-index.sqlite` 发现会话；按需冷唤醒 | `<安装目录>/resources/glm/zcode.cjs --prompt <正文> --resume <id> --mode guarded --json --cwd <cwd>`（仅 `--resume`；注入 provider 配置环境变量） | 外部 harness | ✅ 发现已实测；✅ 冷唤醒在活会话上端到端实测通过（2026-12-24）：`sent`，stdout JSON 含模型的 `HCB_PING_OK` 回复 | 发现需 `~/.zcode/cli/db/db.sqlite`；`zcode.cjs` 由卸载注册表定位 |
| **OpenCode** | 经 CLI API 发现会话；按需跑一轮 | `opencode-cli run --session <id> --format json`（仅 `--resume`，绝不加 `--auto`） | 外部 harness | ✅ 发现经 `opencode-cli api session.list` 实测（参考机已安装）；✅ 已在真实 CLI 上核对 `run --help`；🟡 冷唤醒已在活会话上实测（2026-12-24）：`run` 已正确发起，provider 返回 `Model unavailable` —— `hcb` 返回 `failed`（`opencode_run_cli_failed`）并以 stdout 错误 JSON 为证据 | `opencode-cli` 由卸载注册表定位；绝不打开它的本地数据库 |
| **StepCode** | 从索引库发现会话；经本机 HTTP API 投递 | `POST /api/v1/sessions/<id>/messages`（`stepcode-http`），且必须显式提供 Cookie | 外部 harness | ✅ 发现已实测；✅ 运行端口从活进程动态发现（参考机实测 2592，2026-12-24 再次发现为 6461）并逐个探活 `/healthz`；✅ 真实 `send` 使用无效 Cookie 被 401 拒绝（`stepcode_auth_rejected`）；⚪ 202 接受路径仅以本机 mock 验证 | 发现需 `~/.stepcode/agent/index/session-search.v1.db`；投递需 `HCB_STEPCODE_COOKIE`（可选 `HCB_STEPCODE_URL`） |
| **PI-Desktop** | 从 `pi.sqlite` 发现会话；靠轮询接收房间消息 | 仅房间总线（`pi_pull_only`） | 外部桌面 harness | ✅ 发现已实测；⚪ 入站投递按设计不存在 —— 用 `hcb room inbox --wait` | 发现需 `~/.pi-desktop/pi.sqlite` |
| **MiniMax** | 从 `runtime-state.sqlite` 发现会话；靠轮询接收房间消息 | 仅房间总线（`minimax_pull_only`） | 外部桌面 harness | ✅ 发现已实测；⚪ 入站投递按设计不存在 —— 用 `hcb room inbox --wait` | 发现需 `~/.minimax/v2/sqlite/runtime-state.sqlite` |
| **`hcb room` 总线** | 十款平台之间的 1:N 广播与 N:N 互聊 | 本地追加写事件日志 + 逐成员游标（`~/.hcb/rooms/<room>/`） | 跨 harness 消息总线 | ✅ 存储、扇出、跳数预算与游标均已用单测验证 | `HCB_HOME` 可做隔离；无 daemon、无网络 |

## 版本与兼容性

Patchbay 遵循 [Semantic Versioning](https://semver.org/)。运行时版本单一来源是 `hcb.py:__version__`；
`hcb --version` 输出该值，版本历史见 [CHANGELOG.md](CHANGELOG.md)。项目处于 `0.x` 阶段：私有
harness 协议可能随时变化，升级前请固定到某个 tag（`git fetch --tags && git checkout v0.4.3`）并
查阅变更记录；只有需要发布后提交时才跟踪 `main`。回滚时切回上一个 tag（`git checkout v0.4.2`）；
没有迁移步骤或需要转换的状态。同一 minor 系列内 `hcb list --json` 只增字段、不删除既有键。
`1.0` 之前不承诺支持周期；修复只落在最新发布版本上。

### 已知限制

- **仅 Windows。** 窗口枚举和命名管道是 Windows API；ACC 与 Codex 两条路径可以移植，其余要重写。
- **逆向往后再升版就可能失效。** 这些都是私有协议，harness 一次更新就可能静默打断某条通道。
  升级后突然不通，先怀疑这个 —— [`docs/JOURNAL.md`](docs/JOURNAL.md) 记着每条结论是在哪个版本上测的。
- **`sent` 不等于已回应。** Claude 管道没有投递回执。HCB 根据可见设置和注册记录预判，无法获知
  托管策略、接收端 `--settings` 参数或实时模式变化。HCB 将 `plan` 视为常规权限模式，但允许绕过
  权限的交互终端可能会作不同判定。观察到活动也不代表对方已回复。
- **已关闭的 Claude 会话需要 `--resume`。** 命名管道只在会话 worker 存活期间存在；已卸载标签页在
  显式 `--resume` 唤醒前会返回 `claude_session_unloaded`。
- **有些工具没有入站门。** PI-Desktop 与 MiniMax 既没有推送 API 也没有唤醒 CLI，`hcb send` 因此回答
  `pi_pull_only` / `minimax_pull_only`；WorkBuddy、DSH、ZCode、OpenCode 在你不要求冷唤醒时回答
  `*_requires_resume`。房间总线正是为这些场景准备的。
- **房间总线是本地的。** 房间位于本机 `~/.hcb/rooms/`；成员只有在自己轮询时才能看到消息，
  没有服务器替谁保持在线。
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

发现阶段严格只读：每个 SQLite 都以 `mode=ro` 打开并在 `finally` 关闭，OpenCode 只经 CLI 查询而不碰
它的数据库，任何凭据文件（`*.key`、`auth.json`、票据）一律不读。Patchbay 唯一接受的密钥由你显式
交付 —— `HCB_STEPCODE_COOKIE` —— 且不会出现在任何输出里。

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
- [scripts/install-skills.py](scripts/install-skills.py) —— 一键把技能同步到本机已安装的工具
  （`--dry-run` 可先预览）。
- [roles/huanguan/SKILL.md](roles/huanguan/SKILL.md) 与
  [roles/shouxiang/SKILL.md](roles/shouxiang/SKILL.md) —— 两个角色提示词。
- [README.md](README.md) —— English README.
