---
name: hcb-communication
description: 跨 Harness 通信工具（HCB）使用知识。当需要发现其他 AI 助手（Antigravity/Codex 等）的会话、给指定会话发消息、读收件箱、回复消息，或需要判断发送结果状态时使用。只提供工具用法与结果解读，不负责任务规划与调度。
---

# HCB 通信四动词

通信入口是 HCB 工程目录下的 `hcb.py`（本机路径见文末"本机备注"）。
attach、凭据获取、参数构造已全部封装——**你只需提供目标与消息，不需要接触 session/generation，也不需要理解底层传输通道**。

## 0. 何时直接用 ACC 原生能力，何时用 HCB

| 场景 | 用什么 |
|---|---|
| 你自己就在 ACC 会话内（加载了 acc MCP 或可用 acc CLI），要与总线上其他 participant 通信 | **直接用 ACC 原生工具**（acc_message / acc_inbox / acc_reply 或 `acc message/inbox/reply`），不必经过 HCB |
| 要把消息送进一个**原生桌面窗口里的会话**（Antigravity 会话 / Codex 线程 / Claude Desktop Code 会话），让对方界面可见 | HCB `send`（这是 ACC 覆盖不到的缺口：桌面会话不加载 ACC MCP） |
| 要知道**桌面上正打开哪些会话、哪个在运行** | HCB `list`（ACC status 只列 participant，不列窗口/会话/运行状态） |
| 外部读某个 participant 的收件箱 / 回复 | HCB `receive` / `reply`（等价于 acc inbox/reply，只是封装了 attach 凭据） |

四动词与 ACC 原生命令的对应：`receive` = attach+inbox，`reply` = attach+reply，`send --agy/--codex` 是 ACC 之外的纯原生注入。

## 1. 发现会话（list）

```bash
python hcb.py list                      # 每会话一行摘要（推荐）
python hcb.py list --json               # 完整 JSON（含 claude.sessions）
python hcb.py list --probe              # 额外做逐会话 agentapi 可达性探测（慢）
```

输出含义：
- `agy <conversationId> <标题> status=<IDLE|RUNNING> active=<True|False> acc=<participant>`
  - Antigravity 会话。`active=True` 表示该会话标题出现在某个桌面窗口标题中（用户正看着它）。注意这是基于窗口标题的启发式判断，桌面版本更新可能失效。
- `codex <threadId> <标题> cwd=<工作目录> last=<最近活动>`
  - Codex 线程（桌面 App 与 CLI 共享）。
- `claude <sessionId> <名称> cwd=<工作目录> status=<状态>`
  - Claude Desktop Code 会话；`--json` 的 `claude.sessions` 与文本摘要来自同一数据源。
- `acc=` 后面的 participant 是该会话在 ACC 总线上的身份——**给该会话回信用这个 participant**。

默认即为快速模式；只有显式 `--probe` 才逐会话探测，`--json` 不会隐式开启慢探测。

不需要每次通信前都跑 list；只在需要找目标会话 ID / participant 时运行。

## 2. 发送消息（send）

```bash
# 推荐：平台按 id 自动判定（agy / claude / codex），消息直接出现在对方原生界面
python hcb.py send <conversationId|sessionId|pid|threadId> "消息正文"

# 显式恢复 Codex 线程并跑一轮（会触发对方模型；--resume 仅适用于 codex）
python hcb.py send <threadId> "消息正文" --resume

# 兼容的显式旗标（一般无需使用）
python hcb.py send --agy <conversationId> "消息正文" --title "标题"
python hcb.py send --claude <sessionId|pid> "消息正文"
python hcb.py send --codex <threadId> "消息正文"          # 仅 daemon 投递
python hcb.py send --codex-resume <threadId> "消息正文"   # 显式跑一轮
```

平台判定只读三端权威数据源：完整 id 精确匹配，或长度 >= 6 的唯一前缀；同名/跨端多候选时
直接 `failed` 并列出候选，不会替你挑一个。位置参数与显式旗标同时给出且不一致时也会拒绝。

默认遵循目标 Harness 自身的模型与沙箱配置，**不会**替对方选择模型或绕过审批。
`--codex-model` / `--bypass-sandbox` 仅在 `--codex-resume` 模式下生效，且必须显式传入。

### 如何理解 send 的返回结果

返回 JSON：`{ok, action, status, channel, target, detail}`

`channel` 取值：`agentapi`（Antigravity）、`codex-daemon`、`codex-exec-resume`、`claude-pipe`
（Claude Desktop Code 会话）。

| status | 含义 | 你该做什么 |
|---|---|---|
| `sent` | 已投递且有结构化回执（agentapi recipientId / daemon started_turn / resume 退出码 0） | 可以等待对方处理 |
| `queued` | 已排队（对方正在运行中，消息排队注入） | 无需动作，对方下轮会收到 |
| `failed` | 失败。`detail.reason` 给分类原因（daemon 未知线程、线程被桌面 App 锁定、同项目限制等） | 按原因处理，不要盲目重试 |
| `unknown` | 结果未知（无结构化回执且未失败；工具不会自动重试） | 可用 receive 或重新 list 核实；**不要因为 unknown 就自动重发同一消息** |

退出码：0=已投递/排队，2=失败，3=未知。

## 3. 接收与回复（receive / reply）

```bash
# 读某身份的收件箱（不会触发对方模型，纯本地读取）；inbox 与 receive 等价
python hcb.py inbox <participant> --wait 60 --cwd "<participant 会话所在工程目录>"

# 新语法：messageId 反查工作区与收件人，通常不需要 --cwd
python hcb.py reply <messageId> "回复正文"

# 旧语法仍兼容：显式给出 participant（3 个位置参数）
python hcb.py reply <participant> <messageId> "回复正文" --cwd "<工程目录>"
```

- `--cwd`：ACC 工作区按工程目录派生；省略时按 `messageId` 在本地 ACC 事件中反查所属
  `workspaceId`，再用该工作区的 `checkoutRoot` attach。目标是 `<participant 会话所在工程目录>`。
- receive 返回 `{status: "received", count: N, messages: [...]}`，每条含
  `messageId / fromParticipantId / subject / body / sentAt`。
- reply 需要 receive 结果里的 `messageId`；新旧语法的区别只看位置参数个数，不靠
  `message_` 前缀猜 participant。

**给原生桌面会话下达"回信"指令时的标准话术**（对方没有 hcb.py 使用知识，指令里要写全）：
让对方运行 `inbox <它自己的participant>` 拿到消息与 messageId，再运行
`reply <messageId> "正文" --cwd <工程目录>`。两条命令即可，无需 attach、无需解析凭据。

## 4. 各 Harness 已知原生限制（2026-11-26 实测）

1. **Antigravity agentapi 只能向同一项目的会话发消息**。跨项目报
   `PermissionDenied: source project_id ... does not match target`。发给别的项目会话前先确认对方会话 cwd 与发送方同项目。
2. **Codex 桌面 App 正打开的线程被锁定**：daemon 投递与外部 resume 都可能报
   `active writer` / `thread-store conflict`（failed，detail 有原因）。resume 成功 ≠ 实时出现在用户正打开的窗口——对方之后打开该线程才能看到。
3. **Antigravity 非项目（文件夹类）会话**走公开 API 端点，网络代理断开或地区受限时整批 turn 失败（400 User location is not supported）。项目会话走专用端点相对稳定。
4. **Antigravity 桌面会话不加载 ACC MCP**：它收消息不需要 MCP（ACC hook 自动注入下一轮）；
   让它回信用上文第 3 节的两条 hcb.py 命令即可。
5. **ZCode**：控制面可用，turn 执行曾受账号余额影响；**DSH**：配置就绪，会话级收发未验证。
6. **send 的 `sent` 只代表消息已进入对方原生会话**；处理与回复取决于对方 agent，工具不保证回复。

## 5. 边界

本 skill 只覆盖通信工具用法。任务规划、目标选择、智能路由、多代理编排不在其范围内。
历史会话检索（voyager）、专用 Harness 插件（codex_sessions / zcode-mcp / dsh-bridge）、
WSL 扩展与测试脚本属于按需组件，日常通信不需要，见 HCB README"按需组件"一节。

## 本机备注（仅当前机器有效，其他环境需替换）

- 工程目录：`hcb` 全局命令已指向它；未装全局命令时用 `python <repo>/hcb.py`（`<repo>` = 本 skill 所在工程的克隆路径）
- 本机 Codex config.toml 顶层 model 走 OpenAI 直连会 401：`send --codex-resume` 不传
  `--codex-model` 时大概率 failed（detail 会写明 401）。本机可用模型示例：`auto/glm-5.3-flash`。
- 本机 acc CLI 在 PATH 不可用时回退位置：`~/.workbuddy/binaries/node/versions/<ver>/acc.cmd`。
