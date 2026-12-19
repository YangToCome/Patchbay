---
name: hcb-communication
description: 跨 Harness 通信工具（HCB）使用知识。当需要发现其他 AI 助手（Antigravity/Codex/Claude Desktop 等）的会话、给指定会话发消息、读收件箱、回复消息，或需要判断发送结果状态时使用。只提供工具用法与结果解读，不负责任务规划与调度。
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
| 要知道**自己当前是哪个 AI 会话** | HCB `list --self`（环境变量 + 权威注册表交叉校验，确定性输出；无法确定则 failed，不猜） |
| 外部读某个 participant 的收件箱 / 回复 | HCB `receive` / `reply`（等价于 acc inbox/reply，只是封装了 attach 凭据） |

四动词与 ACC 原生命令的对应：`receive` = attach+inbox，`reply` = attach+reply，`send`（`--agy` / `--claude` / `--codex` 等）是 ACC 之外的纯原生注入。

## 1. 发现会话（list）

```bash
python hcb.py list                      # 每会话一行摘要（推荐）
python hcb.py list --json               # 完整 JSON（含 claude.sessions、acc.openSessions）
python hcb.py list --self               # 只输出当前会话自身身份（确定性）
python hcb.py list --self --json        # 同上，显式 JSON
python hcb.py list --probe              # 额外做逐会话 agentapi 可达性探测（慢）
```

输出含义：
- `agy <conversationId> <标题> status=<IDLE|RUNNING> active=<True|False> acc=<participant>`
  - Antigravity 会话。`active=True` 表示该会话标题出现在某个桌面窗口标题中（用户正看着它）。注意这是基于窗口标题的启发式判断，桌面版本更新可能失效。
- `codex <threadId> <标题> cwd=<工作目录> last=<最近活动>`
  - Codex 线程（桌面 App 与 CLI 共享）；`--json` 的 `codex.daemonReachable` 表示 4599 是否可达。
- `claude <sessionId> <名称> cwd=<工作目录> status=<状态> perm=<permissionMode>`
  - Claude Desktop Code 会话；`--json` 的 `claude.sessions` 与文本摘要来自同一数据源，含 `permissionMode` / `crossSessionInbound`。
- `[self]` 标记：该会话与当前进程确定性识别的自身身份一致。
- `acc=` 后面的 participant 是该会话在 ACC 总线上的身份——**给该会话回信用这个 participant**。

默认即为快速模式；只有显式 `--probe` 才逐会话探测，`--json` 不会隐式开启慢探测。
`list --self` 的环境变量 ID 必须命中本地权威注册表（Claude 注册表 / Antigravity 会话库 / Codex rollout），否则返回 `ok=false, action="list", status="failed"`（退出码 `2`），绝不猜测。

不需要每次通信前都跑 list；只在需要找目标会话 ID / participant 时运行。

## 2. 发送消息（send）

```bash
# 推荐：平台按 id 自动判定（agy / claude / codex），消息直接出现在对方原生界面
python hcb.py send <conversationId|sessionId|pid|threadId> "消息正文"

# 多行/引号/长文本：零转义输入（与位置 message 互斥）
python hcb.py send <id> --stdin < message.txt
python hcb.py send <id> --message-file message.txt

# 显式恢复：Codex 线程跑一轮；或唤醒已卸载的 Claude 会话
python hcb.py send <threadId> "消息正文" --resume
python hcb.py send <sessionId> "消息正文" --resume
python hcb.py send --claude-resume <sessionId> "消息正文"

# 回邮信封控制（AI 会话默认自动注入；普通终端默认不注入）
python hcb.py send <id> "消息正文" --from claude:<sessionId>
python hcb.py send <id> "消息正文" --raw

# 兼容的显式旗标（一般无需使用）
python hcb.py send --agy <conversationId> "消息正文" --title "标题"
python hcb.py send --claude <sessionId|pid> "消息正文"
python hcb.py send --codex <threadId> "消息正文"          # 仅 daemon 投递
python hcb.py send --codex-resume <threadId> "消息正文"   # 显式跑一轮
```

平台判定只读三端权威数据源：完整 id 精确匹配，或长度 >= 6 的唯一前缀；同名/跨端多候选时
直接 `failed` 并列出候选，不会替你挑一个。位置参数与显式旗标同时给出且不一致时也会拒绝。

**回邮信封**：当显式给出 `--from`，或当前进程能通过 `list --self` 同源逻辑确定性识别出自身 AI 会话，
且未传 `--raw` 时，正文首行会前置单行信封：
`[hcb from=<platform>:<sender_id> reply="hcb send <sender_id> \"...\""]` + `\n` + 正文。
普通人工终端（无 `--from` 且无法确定性识别）直接投递原始正文，不会注入 `from=unknown` 噪音头。

默认遵循目标 Harness 自身的模型与沙箱配置，**不会**替对方选择模型或绕过审批。
`--codex-model` / `--bypass-sandbox` 仅在 `--codex-resume` 模式下生效，且必须显式传入。

### 如何理解 send 的返回结果

返回 JSON：`{ok, action, status, channel, target, detail}`

`channel` 取值：`agentapi`（Antigravity）、`codex-daemon`、`codex-exec-resume`、`claude-pipe`
（Claude Desktop Code 会话）。

| status | 含义 | 你该做什么 |
|---|---|---|
| `sent` | 有结构化回执（agentapi recipientId / daemon started_turn / resume 退出码 0），或 Claude 直投模式空闲时接受（`detail.delivery=accepted`） | 可以等待对方处理 |
| `queued` | 已排队（agentapi/Codex 对方正在运行；或 Claude 直投模式目标原为 busy，`detail.delivery=queued_on_busy_session`） | 无需动作，对方下轮会收到 |
| `failed` | 失败。`detail.reason` 给分类原因（`daemon_unreachable`、`cross_session_refused`、`claude_session_unloaded`、`claude_session_already_live`、同项目限制、线程被锁等） | 按原因处理，不要盲目重试 |
| `unknown` | 结果未知（无结构化回执且未失败；工具不会自动重试）。Claude `bypassPermissions`/`hold` 目标会返回 `detail.delivery="held_for_approval"`、`detail.reason="claude_inbound_held"`，消息等待目标用户批准 | 可用 receive 或重新 list 核实；**不要因为 unknown 就自动重发同一消息**；`held_for_approval` 需对方在 Claude Desktop 界面批准或切到 Auto 模式 |

退出码：0=`sent|queued`，2=`failed`，3=`unknown`。

## 3. 接收与回复（receive / reply）

```bash
# 读某身份的收件箱（不会触发对方模型，纯本地读取）；inbox 与 receive 等价
python hcb.py inbox <participant> --wait 60 --cwd "<participant 会话所在工程目录>"

# 新语法：messageId 反查工作区与收件人，通常不需要 --cwd
python hcb.py reply <messageId> "回复正文"
python hcb.py reply <messageId> --stdin < reply.txt      # 多行正文免转义

# 旧语法仍兼容：显式给出 participant（3 个位置参数）
python hcb.py reply <participant> <messageId> "回复正文" --cwd "<工程目录>"
```

- `--cwd`：ACC 工作区按工程目录派生；省略时按 `messageId` 在本地 ACC 事件中反查所属
  `workspaceId`，再用该工作区的 `checkoutRoot` attach。目标是 `<participant 会话所在工程目录>`。
- receive 返回 `{status: "received", count: N, messages: [...]}`，每条含
  `messageId / fromParticipantId / subject / body / sentAt`。
- reply 需要 receive 结果里的 `messageId`；新旧语法的区别只看位置参数个数，不靠
  `message_` 前缀猜 participant。
- **两条回信路径不要混**：
  1. 收到经 `hcb send` 直投的消息（正文以 `[hcb from=<platform>:<id> reply="hcb send <id> \"...\""]` 开头）：
     直接 `hcb send <sender_id> "回复正文"`；这不是 ACC 消息，没有 `messageId`，不要用 `reply`。
  2. 收到经 `hcb inbox` 读取的 ACC 消息：用返回的 `messageId` 执行 `hcb reply <messageId> "正文"`。

**给原生桌面会话下达"回信"指令时的标准话术**（对方没有 hcb.py 使用知识，指令里要写全）：
- 若你刚用 `hcb send` 直投给对方：让对方按信封里的 sender_id 运行
  `hcb send <sender_id> "正文"` 即可（无需 attach、无需解析凭据）。
- 若走 ACC：让对方运行 `inbox <它自己的participant>` 拿到消息与 messageId，再运行
  `reply <messageId> "正文" --cwd <工程目录>`。

## 4. 各 Harness 已知原生限制（2026-12-19 复核）

1. **Antigravity agentapi 只能向同一项目的会话发消息**。跨项目报
   `PermissionDenied: source project_id ... does not match target`（`detail.reason="cross_project_denied"`）。发给别的项目会话前先确认对方会话 cwd 与发送方同项目；hub 选择会校验 PID 存活与端口监听，全部失效时报 `language_server_unreachable`。
2. **Codex 桌面 App 正打开的线程被锁定**：daemon 投递与外部 resume 都可能报
   `active writer` / `thread-store conflict`（failed，detail 有原因）。resume 成功 ≠ 实时出现在用户正打开的窗口——对方之后打开该线程才能看到。daemon 未启动时返回 `detail.reason="daemon_unreachable"`，先启动 `codex app-server --listen ws://127.0.0.1:4599`。
3. **Antigravity 非项目（文件夹类）会话**走公开 API 端点，网络代理断开或地区受限时整批 turn 失败（400 User location is not supported）。项目会话走专用端点相对稳定。
4. **Antigravity 桌面会话不加载 ACC MCP**：它收消息不需要 MCP（ACC hook 自动注入下一轮）；
   让它回信用上文第 3 节的标准话术即可。
5. **ZCode**：控制面可用，turn 执行曾受账号余额影响；**DSH**：配置就绪，会话级收发未验证。
6. **Claude 权限门**：目标处于 `bypassPermissions`（或 settings 显式 `crossSessionInbound=hold`）时，外部管道发送方无法声明权限类（`no-mode-asserted`），消息会被暂挂等待目标用户在 Claude Desktop 批准；此时返回 `unknown` + `detail.delivery="held_for_approval"`，**不要重发**。`crossSessionInbound=refuse` 会直接 `failed(cross_session_refused)`。
7. **Claude 未挂载会话**：Claude Desktop 空闲后会卸载后台标签页 worker（注册表消失、管道关闭、转录仍在）。普通 `hcb send` 返回 `failed(claude_session_unloaded)`，用 `--resume`（或 `--claude-resume`）走 `claude -p --resume <sessionId>` 显式唤醒。
8. **send 的 `sent` 只代表消息已被对方通道接受**（或 Claude 直投模式空闲时接受）；处理与回复取决于对方 agent，工具不保证回复。

## 5. 边界

本 skill 只覆盖通信工具用法。任务规划、目标选择、智能路由、多代理编排不在其范围内。
历史会话检索（voyager）、专用 Harness 插件（codex_sessions / zcode-mcp / dsh-bridge）、
WSL 扩展与测试脚本属于按需组件，日常通信不需要，见 README 的“更多资料”（More resources）一节。

## 本机备注（仅当前机器有效，其他环境需替换）

- 工程目录：`hcb` 全局命令已指向它；未装全局命令时用 `python <repo>/hcb.py`（`<repo>` = 本 skill 所在工程的克隆路径）
- 本机 Codex config.toml 顶层 model 走 OpenAI 直连会 401：`send --codex-resume` 不传
  `--codex-model` 时大概率 failed（detail 会写明 401）。本机可用模型示例：`auto/glm-5.3-flash`。
- 本机 acc CLI 在 PATH 不可用时回退位置：`~/.workbuddy/binaries/node/versions/<ver>/acc.cmd`。
