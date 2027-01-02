---
name: hcb-communication
description: 跨 Harness 通信工具（HCB）使用知识。当需要发现其他 AI 助手（Antigravity/Codex/Claude Desktop/WorkBuddy/DSH/ZCode/OpenCode/StepCode/PI-Desktop/MiniMax 等）的会话、给指定会话发消息、读收件箱、回复消息，在多智能体房间里互聊，或需要判断发送结果状态时使用。只提供工具用法与结果解读，不负责任务规划与调度。
---

# HCB 通信五动词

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
| 要让**多个没有直投门的工具**（PI-Desktop、MiniMax、StepCode 等）互聊 | HCB `room`（房间总线：落盘 + 扇出 + 增量拉取 + 防环） |

五动词与 ACC 原生命令的对应：`receive` = attach+inbox，`reply` = attach+reply，`send`（`--agy` / `--claude` / `--codex` / `--workbuddy` / `--dsh` / `--zcode` / `--opencode` / `--stepcode` / `--pi` / `--minimax` 等）是 ACC 之外的纯原生注入，`room` 是本地房间总线。

## 1. 发现会话（list）

```bash
python hcb.py list                      # 每会话一行摘要（推荐）
python hcb.py list --json               # 完整 JSON（含 claude.sessions、acc.openSessions、harnesses）
python hcb.py list --self               # 只输出当前会话自身身份（确定性）
python hcb.py list --self --json        # 同上，显式 JSON
python hcb.py list --probe              # 额外做逐会话 agentapi 可达性探测（慢）
```

输出含义：
- `agy <conversationId> <标题> status=<IDLE|RUNNING> active=<True|False> acc=<participant>`
  - Antigravity 会话。`active=True` 表示该会话标题出现在某个桌面窗口标题中（用户正看着它）。注意这是基于窗口标题的启发式判断，桌面版本更新可能失效。
- `codex <threadId> <标题> cwd=<工作目录> last=<最近活动>`
  - Codex 线程（桌面 App 与 CLI 共享）；`--json` 的 `codex.daemonReachable` 表示 4599 是否可达。
- `claude <sessionId> <名称> cwd=<工作目录> status=<状态> perm=<permissionMode> inbound=<策略>`
  - `accept` 可直投；`refuse` 拒绝；`hold(no-dialog)` 发送前拦截；`hold(terminal)` 等待终端审批；`hold(policy)` 等待策略放行。
  - `--json` 的 `claude.sessions` 给出 `permissionMode`、文件策略 `crossSessionInbound`、预判 `inbound` 和宿主能力 `supportsHoldDialog`。
- `[self]` 标记：该会话与当前进程确定性识别的自身身份一致。
- `workbuddy` / `dsh` / `zcode` / `minimax` / `opencode` / `stepcode` / `pi` 各一行
  - 新接入的七款外部工具会话（WorkBuddy、DSH、ZCode、MiniMax、OpenCode、StepCode、PI-Desktop）；
    `--json` 里在 `harnesses.<platform>` 块中，字段含 `id`、`title`、`cwd`、`status`、`lastActivity`、
    `source`、`live`（是否有实时通道）、`cold`（是否可冷唤醒）、`capabilities` 与 `confidence`。
    发现过程严格只读：SQLite 一律 `mode=ro` 打开并在 `finally` 关闭，OpenCode 只走
    `opencode-cli api session.list`，任何凭据文件都不读。
- `acc=` 后面的 participant 是该会话在 ACC 总线上的身份——**给该会话回信用这个 participant**。

默认即为快速模式；只有显式 `--probe` 才逐会话探测，`--json` 不会隐式开启慢探测。
`list --self` 的环境变量 ID 必须命中本地权威注册表（Claude 注册表 / Antigravity 会话库 / Codex rollout /
WorkBuddy / DSH / ZCode / OpenCode / PI-Desktop 各自的注册表），否则返回 `ok=false, action="list",
status="failed"`（退出码 `2`），绝不猜测。优先级上 `ZCODE_SESSION_ID` 与 `CODEBUDDY_SESSION_ID`
必须排在 `CLAUDE_CODE_SESSION_ID` 之前 —— 这两款工具会设置与 Claude 同名的别名变量。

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
python hcb.py send --codex <threadId> "消息正文"          # daemon 投递；桌面打开的线程自动走 codex queue
python hcb.py send --codex-resume <threadId> "消息正文"   # 显式跑一轮；桌面打开的线程自动转 codex queue

# 新接入七款工具的显式旗标（别名：--pi-desktop / --minmax / --minmaxcode）
python hcb.py send --workbuddy <sessionId> "消息正文" --resume   # 冷唤醒
python hcb.py send --dsh <sessionId> "消息正文" --resume         # 冷唤醒
python hcb.py send --zcode <sessionId> "消息正文" --resume       # 冷唤醒（默认 guarded 模式）
python hcb.py send --opencode <sessionId> "消息正文" --resume    # 跑一轮（绝不加 --auto）
python hcb.py send --stepcode <sessionId> "消息正文"             # 需要 HCB_STEPCODE_COOKIE
python hcb.py send --pi <sessionId> "消息正文"                  # 仅房间总线可达
python hcb.py send --minimax <sessionId> "消息正文"              # 仅房间总线可达
```

平台判定只读十端权威数据源：完整 id 精确匹配，或长度 >= 6 的唯一前缀；同名/跨端多候选时
直接 `failed` 并列出候选，不会替你挑一个。位置参数与显式旗标同时给出且不一致时也会拒绝。
显式旗标旁只给一个位置参数时，该参数按正文处理（目标由旗标给出）。

**回邮信封**：当显式给出 `--from`，或当前进程能通过 `list --self` 同源逻辑确定性识别出自身 AI 会话，
且未传 `--raw` 时，正文首行会前置单行信封：
`[hcb from=<platform>:<sender_id> reply="hcb send <sender_id> \"...\""]` + `\n` + 正文。
普通人工终端（无 `--from` 且无法确定性识别）直接投递原始正文，不会注入 `from=unknown` 噪音头。

默认遵循目标 Harness 自身的模型、推理强度与沙箱配置，**不会**替对方选择模型或绕过审批。
`--codex-model` / `--codex-reasoning-effort` / `--bypass-sandbox` 仅在 `--codex-resume` 模式下生效，且必须显式传入。

### 如何理解 send 的返回结果

返回 JSON：`{ok, action, status, channel, target, detail}`

`channel` 取值：`agentapi`（Antigravity）、`codex-daemon`、`codex-queue`（桌面打开的 Codex 线程）、`codex-exec-resume`、`claude-pipe`
（Claude Desktop Code 会话）、`workbuddy-resume`、`dsh-headless`、`zcode-resume`、`opencode-run`、
`stepcode-http`、`pi-pull`、`minimax-pull`。

| status | 含义 | 你该做什么 |
|---|---|---|
| `sent` | 有结构化回执（agentapi recipientId / daemon started_turn / codex-queue 已被桌面消费 / resume 退出码 0），或 Claude 直投模式空闲时接受（`detail.delivery=accepted`） | 可以等待对方处理 |
| `queued` | 已排队（agentapi/Codex 对方正在运行；`codex-queue` 仍在 `queued_items` 等当前回合结束；或 Claude 直投模式目标原为 busy，`detail.delivery=queued_on_busy_session`） | 无需动作，对方下轮会收到 |
| `failed` | 失败。`detail.reason` 给分类原因（`daemon_unreachable`、`cross_session_refused`、`claude_session_unloaded`、`claude_session_already_live`、同项目限制、线程被锁等） | 按原因处理，不要盲目重试 |
| `unknown` | 没有确认送达。交互式 Claude CLI 的 `detail.reason=claude_inbound_held` 分两类：默认暂挂 `held_for_approval`、设置暂挂 `held_by_policy` | 前者请目标用户查看终端提示；后者检查生效策略。**不要自动重发** |

退出码：0=`sent|queued`，2=`failed`，3=`unknown`。

### 新接入七款工具的 1:1 裁决

没有直投门时，工具会诚实失败并给出下一步，绝不伪造 `sent`：

| detail.reason | 含义 | 你该做什么 |
|---|---|---|
| `workbuddy_requires_resume` / `dsh_requires_resume` / `zcode_requires_resume` / `opencode_requires_resume` | 该工具只有冷唤醒通道 | 加 `--resume` 重试一次（会触发对方模型） |
| `pi_pull_only` / `minimax_pull_only` | 该工具没有任何入站门 | 改用 `hcb room`（见第 4 节） |
| `stepcode_auth_required` | 缺少显式凭据 | 由用户导出 `HCB_STEPCODE_COOKIE`（可选 `HCB_STEPCODE_URL`）后重试 |
| `stepcode_auth_rejected` | 凭据被拒 | 换有效凭据，不要盲目重试 |
| `*_cli_unavailable` | 冷唤醒所需的可执行文件不在 PATH | 装好对应 CLI（node / dsh / opencode-cli）再试 |

安全边界：ZCode 冷唤醒强制 `--mode guarded`，只有显式 `--bypass-sandbox` 才传 `yolo`；
OpenCode 冷唤醒是 `opencode-cli run --session <id> --format json`，绝不加 `--auto`；
正文一律走 stdin，不进命令行。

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

## 4. 房间总线（room）

当对方没有入站门（PI-Desktop、MiniMax、StepCode），或者要一次通知多个会话时，用房间：

```bash
python hcb.py room create demo --topic "主题" --members "claude:<id>@主控,pi:<id>"  # 建房间（@角色可省略）
python hcb.py room join demo                       # 以自身检测身份加入
python hcb.py room join demo --role 审查员         # 加入并指定协作角色
python hcb.py room join demo --no-push             # 纯拉取成员（只收不推）
python hcb.py room role demo claude:<id> 首相      # 设定/修改成员角色（原子写 meta.json）
python hcb.py room list --json                     # 房间清单
python hcb.py room info demo                       # 成员 + 游标进度
python hcb.py room send demo "消息正文"            # 广播给全体（自动排除发送者自己）
python hcb.py room send demo "消息正文" --role 主控 # 记录本次发言角色并同步默认角色成员
python hcb.py room send demo "消息正文" --to "pi:<id>"          # 定向发送
python hcb.py room send demo "回复正文" --reply-to evt_xxxx    # 回复（hop+1）
python hcb.py room send demo "消息正文" --idempotency-key k1    # 幂等键
python hcb.py room inbox demo --member "claude:<id>" --wait 60 --ack  # 拉取增量并推进游标
python hcb.py room history demo --limit 20          # 回看历史
python hcb.py room ui demo                          # 独立群聊监控台窗口（别名 view / window）
python hcb.py room ui demo --no-open                # 只起本机回环服务并输出 serving JSON
```

要点：
- **先落盘再扇出**：消息一定写进 `~/.hcb/rooms/demo/events.jsonl`（`HCB_HOME` 可改根目录），
  推送失败也不会丢消息。
- **两种投递结果**：`deliveries[]` 里逐成员给 `delivery`：`sent`（实时推送成功）、`stored_for_pull`
  （没有实时通道，等对方 `--wait` 拉取）、`stored_pull_only`（`--no-push` 或纯拉取成员）、
  `failed` / `unknown`。顶层 `status` 至少一个 `sent` 才是 `sent`，否则 `queued`。
- **防回环**：`--reply-to` 让新消息继承父事件的 `hop = 父事件.hop + 1`，并把发送者追加进
  `callerChain`；超过房间的 `maxHops`（默认 4，`--max-hops` 可调）直接拒绝，
  `detail.reason="hop_limit_exceeded"`，退出码 `2`，不落盘。
- **幂等**：相同 `(from, idempotencyKey)` 再次提交只返回既有事件（`detail.deduped=true`），不二次推送。
- **游标**：`inbox` 默认只读；`--ack` 才推进 `lastAckSeq`。定向消息只有收件人可见，
  广播与 `@自己` 的消息全员可见。
- **回信**：房间消息的信封形如
  `[hcb room=demo seq=3 from=claude:<id> hop=1/4 reply="hcb room send demo --from codex:<id> --reply-to evt_xxxx \"...\""]`，
  按它回即可保持链路。
- **角色与房间治理**：`room create --members "<platform>:<id>@<角色>"`、`join --role`、`send --role` 与
  `room role` 写入 `meta.json` 成员角色；重入成员未传角色时保留既有角色。`room ui` 支持窗口内
  `+ 新建房间`（本机十工具会话勾选）、`⚙️ 管理房间`（Topic/maxHops 与输入房间名二次确认删除）和
  `+ 拉人入群`；成员卡 `⚙️ 配置` 可改角色、模型、推理强度、推送与权限（推理强度白名单
  `""`/`low`/`medium`/`high`/`xhigh`/`max`，空串恢复自动；卡片模型标签旁显示 `⚡ <level>` 徽章，
  保存配置不关闭已展开的 `<details>`）。后端 `send_event` 对 `canSend=false`
  的成员返回 `member_send_forbidden`，对 `canMentionAll=false` 的全员广播返回
  `member_broadcast_forbidden`；`fan_out` 不会把 `allowResume=false` 的成员放入冷唤醒路径。
  `admin`/`member`/`observer` 是权限预设，`permissions` 仍可细粒度覆盖。对应回环 API 为
  `GET /api/catalog`、`POST /api/rooms`、`/config`、`/delete`、`/members`、`/member-config`，旧
  `/member-role` 保持兼容。Codex 冷唤醒会透传成员配置的 `--codex-model` 与 `reasoningEffort`
  （`--codex-reasoning-effort` → `-c model_reasoning_effort=<level>`，空值不传）。`room ui` 仍以角色徽章加
  工具全称展示每条消息，顶部可按角色、按 Agent 工具（`#platFilterBar`）筛选并与关键词搜索三重叠加；
  `+ 新建房间` / `+ 拉人入群` 弹窗目录带 `.catalog-plat-bar` 工具胶囊（`全部 (N)` + 各工具计数，与搜索
  叠加）和双行会话项（平台标签、完整标题、绿/灰状态点胶囊、`cleanCwd` 清洗后的目录与短 ID），底部
  显示 `已选 N 个会话`；监控台为 Apple macOS/HIG 视觉（毛玻璃顶栏/弹窗、系统灰层次 + 系统蓝主按钮）。底部发言框以 `user:ui` 发送（显示
  “👤 人类指挥官 / Web 监控台”），收件人区域 `#composerTargets` 是已加入成员的复选框芯片组
  （默认勾选 `全体成员（广播）`，成员项显示角色徽章与工具全称，可多选定向），`我的署名` 默认为
  “人类指挥官”。`实时推送给在线成员` 默认勾选（取消则 `noPush=true`，仅记录到群聊不通知任何 AI）；
  `唤醒离线成员 (WorkBuddy/冷Codex)` 默认不勾选且仅在实时推送时可用，勾选后发送 `resume=true`，
  但后端仅在 `noPush=false` 时接受，并仍按成员 `allowResume` 权限决定是否真正冷唤醒。发送成功增量
  追加不关闭折叠框；顶栏 `导出 MD` 纯前端导出当前房间。`fan_out` 对多个真实推送目标并发执行（最多 8 路，
  慢速冷唤醒不阻塞在线成员）；`room ui` 的 `POST /api/rooms/<room>/send` 实时推送立即返回 `status=queued`
  （`pendingFanout=true`），后台守护线程完成后写入回执，前端按 `receiptsRev` 游标只局部刷新
  `.msg-receipts .fold-body`，不关闭已展开折叠框。ZCode / WorkBuddy / DSH / OpenCode 的冷 `--resume`
  成功回执带 `visibleInDesktop=false`、`reason=<platform>_cold_resume_reopen_to_view` 与中文 `note`，
  `receiptHint` 优先显示该 `note`。交互升级：顶栏 `⌘K 命令` 或全局 `Ctrl+K`/`Cmd+K` 打开毛玻璃命令面板
  （模糊搜索切换房间 + 新建房间/拉人入群/管理当前房间/导出当前房间 Markdown/清空所有筛选/刷新房间与成员目录，
  `↑↓`+`Enter` 执行，`Esc`/遮罩关闭）；消息悬停操作条 `.msg-hover-bar` 提供 `↩ 引用回复`（输入框上方显示
  `正在回复 发件人` 可取消提示条（开发者模式显示消息序号），发送时透传 `replyTo`，后端 `send_event(reply_to=...)`，非法或未知父事件
  返回 `invalid_reply_to`）、`📋 复制` 与 `🔍 只看 TA`（按发件人筛选并可清除）；输入框 `@` 触发 `#mentionPopup`
  提及补全（头像/角色徽章/完整工具名，`↑↓` 与 `Enter`/`Tab` 选择，插入 `@<工具名> ` 并自动勾选对应收件人）；
  消息正文由零 CDN、先转义后渲染的 `renderMarkdown` 输出（fenced 代码块带语言标签与复制按钮、行内代码、加粗、
  `###` 标题、有序/无序列表）；左侧房间列表由 3 秒轮询计算未读红点数字（已读 `lastSeq` 存内存与 `localStorage`，
  进入房间清零），成员卡 `.m-cwd` 经 `cleanCwd()` 清洗。AI 回复靠左，`user:ui` 使用靠右蓝紫渐变气泡；
  机器格式 `@` 显示可读成员名，引用条展示发送者和摘要并跳转原消息。超过 8 行或 380 字符的消息默认折叠，
  切换不关闭已展开的执行详情和投递回执。顶栏 `⚙️ 设置` 将系统/浅色/深色主题、窗口未聚焦时的新 AI 回复
  桌面通知、长消息折叠和开发者细节保存到浏览器本地；消息序号、hop 和会话 ID 默认隐藏。
  成员卡片、消息和 `@` 提及列表优先使用七款应用的离线官方 PNG，其余使用 SVG 兜底；成员可在 `⚙️ 配置` 上传 PNG/JPEG/WebP/GIF（≤2 MiB；解码后最长边 ≤4096 px、总像素 ≤400 万）或恢复默认，历史头像即时更新且不关闭已展开的 `<details>`。模型配置不再写死预设：`GET /api/models` 只读聚合十工具会话 `model`、
  `~/.codex/config.toml`、`~/.codex/models_cache.json` slug、最近 Codex rollout 的 turn 模型、
  `~/.claude/settings.json`（仅 `model`）、最近 30 个 Claude 项目会话尾部 `message.model`、
  `~/.zcode/cli/db/db.sqlite` 最近模型、Antigravity `antigravity_state.pbtxt` 模型字段与最近 brain
  `transcript.jsonl` 的 `model`（过滤 `<synthetic>`/`MODEL_PLACEHOLDER_*`），按 `m.platform` 动态渲染
  `.model-preset-select` 与快捷胶囊（含已配置 `m.model`，带缓存并随刷新目录刷新；无模型时提示
  「未探测到该工具的本地模型，可直接手动输入」）。成员 `⚙️ 配置` 的模型下方另有「推理强度」下拉
  （自动 / 低 (low) / 中 (medium) / 高 (high) / 超高 (xhigh) / 极限 (max)），固定提示
  「Codex 冷唤醒实效，其余桌面工具以客户端当前设置为准」，仅 Codex 冷唤醒透传；保存配置就地更新卡片。原生桌面客户端（v0.4.3）：
  `desktop/` 是 Tauri v2（Rust）Windows/macOS/Linux 三端外壳，100% 复用本机监控台，不改变 Python CLI 零依赖。
  启动时按 `PATCHBAY_ROOT`、
  `~/.hcb/desktop.json` 的 `repoRoot`（`hcb room ui` 启动时写入）、exe/cwd 向上探测 `hcb.py` 的优先级
  定位仓库，绑定 `127.0.0.1:0` 取随机空闲端口（Windows 用 `CREATE_NO_WINDOW`；POSIX 优先 `python3` 回退
  `python`，home 兼容 `USERPROFILE`/`HOME`）拉起 `python hcb.py room ui --host 127.0.0.1 --port <port> --no-open`
  （`PATCHBAY_PYTHON` 可覆盖），轮询
  `GET /api/rooms` 返回 200 后把主窗口（1360×860、最小 960×640、居中、标题 `Patchbay — 多智能体协作控制台`）
  导航到 `http://127.0.0.1:<port>/`；系统托盘 `显示主窗口`/`重新加载`/`退出 Patchbay`，左键单击恢复聚焦，
  `CloseRequested` 时 `prevent_close()` + `hide()` 隐藏到托盘，托盘退出与 `RunEvent::Exit` 均
  `child.kill()` + `child.wait()` 回收子进程。品牌图标/NSIS 页眉与侧栏位图由纯标准库脚本
  `desktop/scripts/gen-icons.py` 生成（多尺寸 `icon.ico`、`icon.png`、`32x32.png`、`128x128.png`、
  `128x128@2x.png`、`nsis-header.bmp`、`nsis-sidebar.bmp`），`tauri.conf.json` 配置 NSIS `installerIcon`/
  `headerImage`/`sidebarImage` 与 `SimpChinese`/`English` 双语。平台覆盖 `tauri.windows.conf.json`（nsis/msi）、
  `tauri.macos.conf.json`（dmg/app）、`tauri.linux.conf.json`（deb/appimage）；`.github/workflows/release-desktop.yml`
  在三端跑 Python unittest + cargo test，并在 `v*` 标签或 `workflow_dispatch` 构建上传三端安装包。
  构建：Rust 1.92+ 与 MSVC Build Tools（Windows），在 `desktop/` 运行 `npx @tauri-apps/cli@2 build`（或
  `cargo build --release` 便携版）。v0.4.3 GitHub
  Release 附件：`Patchbay_0.4.3_x64-setup.exe`（NSIS 安装包，推荐）、`Patchbay_0.4.3_x64_en-US.msi`（MSI）、
  `patchbay-desktop.exe`（便携版），以及 GitHub Actions 三端构建的 macOS `dmg`/`app`（aarch64、x64）与
  Linux `deb`/`AppImage`（x64）；目标机需 Python 3.9+ 与仓库源码，exe 在仓库外时用 `PATCHBAY_ROOT` 指向
  含 `hcb.py` 的目录，或先运行一次 `hcb room ui` 让 `~/.hcb/desktop.json` 记录仓库路径。构建产物
  `desktop/src-tauri/target/` 不入库。

## 5. 各 Harness 已知原生限制（Claude 入站策略于 2026-12-28 复核）

1. **Antigravity agentapi 只能向同一项目的会话发消息**。跨项目报
   `PermissionDenied: source project_id ... does not match target`（`detail.reason="cross_project_denied"`）。发给别的项目会话前先确认对方会话 cwd 与发送方同项目；hub 选择会校验 PID 存活与端口监听，全部失效时报 `language_server_unreachable`。
2. **Codex 桌面实时收件门（0.180+）**：正开在 Codex Desktop 的线程持有 `thread-writer-locks/<tid>.lock` 活跃锁，`hcb list` 标记 `status=openInDesktop`。此时普通 `send` 与 `--resume` 都自动走官方 `codex queue`（`channel=codex-queue`），消息秒级送入桌面窗口并触发回复；`detail.delivery=accepted_by_desktop` 判 `sent`，仍在 `queued_items` 中排队判 `queued`，CLI 失败返回 `codex_queue_failed`。后台未打开的冷线程绝不塞离线队列：daemon 不可达时返回 `detail.reason="daemon_unreachable"`（先启动 `codex app-server --listen ws://127.0.0.1:4599`，或显式 `--resume` 冷唤醒；房间无 `--resume` 扇出记为 `stored_for_pull`）。冷 `codex-exec-resume` 回执带 `detail.visibleInDesktop=false` 和 `detail.reason="codex_not_loaded_reopen_to_view"`；本地 rollout/CLI 结果不证明桌面端已显示，需重新打开线程检查。`hcb room ui` 会将其显示为折叠回执提示，实时 `codex-queue` 回执不带该字段。ZCode / WorkBuddy / DSH / OpenCode 的冷 `--resume` 成功回执同样带 `visibleInDesktop=false`、`reason=<platform>_cold_resume_reopen_to_view` 与中文 `note`（写盘会话不会自动热刷新桌面窗口，需重新点开）。
3. **Antigravity 非项目（文件夹类）会话**走公开 API 端点，网络代理断开或地区受限时整批 turn 失败（400 User location is not supported）。项目会话走专用端点相对稳定。
4. **Antigravity 桌面会话不加载 ACC MCP**：它收消息不需要 MCP（ACC hook 自动注入下一轮）；
   让它回信用上文第 3 节的标准话术即可。
5. **ZCode**：冷唤醒（`--resume`）已在真机活会话上端到端通过（`--prompt <正文> --mode guarded`，
   返回 `sent` 与模型回复）；**DSH**：桌面会话运行在 `standard` agent preset 下，单次 headless
   runner 无法组合该 preset（`failed(dsh_headless_cli_failed)`），需要互聊时走 `hcb room`。
   两者在 Patchbay 侧都只提供冷唤醒（`--resume`）。
6. **Claude 入站策略**：`refuse` 直接返回 `failed(cross_session_refused)`。Claude Desktop、IDE 和非交互宿主没有跨会话审批框；若 `inbound=hold(no-dialog)`，HCB 在读密钥和打开管道前返回 `failed(claude_desktop_inbound_held_unsupported)`。房间推送失败不影响已存事件，成员可用 `hcb room inbox` 拉取。
   - 外部发送方不声明权限类。`bypassPermissions` 默认暂挂时，优先请目标用户切换为 `Auto`。只有信任所有可联系该用户的会话时，才考虑由用户在 `~/.claude/settings.json` 设置 `{"crossSessionInbound":"accept"}`。不要替用户改权限。
   - 项目 `.claude/settings.json` 与 `.claude/settings.local.json` 只能收紧策略。显式 `hold` 须先解除；`always-deliver` 等未知值按暂挂处理。HCB 无法看到托管策略或目标启动参数。
   - 仅交互终端的默认暂挂会提示审批，`dialogExpiry` 默认 5 分钟；无新活动时为 `unknown(held_for_approval)`。终端显式 `hold` 为 `unknown(held_by_policy)`，不按该期限过期，生效策略变为 `accept` 才释放。**不要自动重发**。
7. **Claude 未挂载会话**：Claude Desktop 空闲后会卸载后台标签页 worker（注册表消失、管道关闭、转录仍在）。普通 `hcb send` 返回 `failed(claude_session_unloaded)`，用 `--resume`（或 `--claude-resume`）走 `claude -p --resume <sessionId>` 显式唤醒。
8. **WorkBuddy / DSH / ZCode / OpenCode 只有冷唤醒通道**：普通 `send` 一律 `failed(*_requires_resume)`，
   不会替你把对方叫醒。WorkBuddy 冷唤醒需要 lite CLI 已登录（未登录时 CLI 退出码仍为 0，`hcb` 如实判
   `failed(workbuddy_resume_cli_reported_error)`）；退出码 0 但目标会话 `.jsonl` 没有任何增长时同样不算送达，
   返回 `failed(workbuddy_resume_no_session_growth)`；OpenCode 的模型可用性取决于 provider 配置。
9. **PI-Desktop 与 MiniMax 没有任何入站门**：普通 `send` 与 `--resume` 都是 `failed(pi_pull_only)` /
   `failed(minimax_pull_only)`，只能靠房间总线（`hcb room send` + `hcb room inbox --wait`）互聊。
10. **StepCode 需要显式凭据**：只认调用环境里的 `HCB_STEPCODE_COOKIE`（可选 `HCB_STEPCODE_URL`）；
    绝不读取任何授权文件。缺 Cookie 时 `failed(stepcode_auth_required)`，被拒时 `failed(stepcode_auth_rejected)`。
11. **send 的 `sent` 只代表消息已被对方通道接受**（或 Claude 直投模式空闲时接受）；处理与回复取决于对方 agent，工具不保证回复。

## 6. 边界

本 skill 只覆盖通信工具用法。任务规划、目标选择、智能路由、多代理编排不在其范围内。
历史会话检索（voyager）、专用 Harness 插件（codex_sessions / zcode-mcp / dsh-bridge）、
WSL 扩展与测试脚本属于按需组件，日常通信不需要，见 README 的“更多资料”（More resources）一节。

技能分发：`python scripts/install-skills.py --dry-run` 先看会写哪些目录（只向本机已安装的工具分发），
去掉 `--dry-run` 即安装。

## 本机备注（仅当前机器有效，其他环境需替换）

- 工程目录：`hcb` 全局命令已指向它；未装全局命令时用 `python <repo>/hcb.py`（`<repo>` = 本 skill 所在工程的克隆路径）
- 本机 Codex config.toml 顶层 model 走 OpenAI 直连会 401：`send --codex-resume` 不传
  `--codex-model` 时大概率 failed（detail 会写明 401）。本机可用模型示例：`auto/glm-5.3-flash`。
- 本机 acc CLI 在 PATH 不可用时回退位置：`~/.workbuddy/binaries/node/versions/<ver>/acc.cmd`。
