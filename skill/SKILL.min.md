# HCB 极简通信卡

入口：`hcb`（全局命令，任意目录可调）；未装全局命令时 `python <repo>/hcb.py`

```bash
# 发现（agy=Antigravity 会话，codex=Codex 线程，claude=Claude 会话；active=True=正被窗口显示）
hcb list              # 每会话一行摘要
hcb list --json       # 完整 JSON（含 claude.sessions、acc.openSessions、harnesses）
hcb list --self       # 只输出当前会话自身身份（确定性）

# 发送（消息出现在对方原生界面；平台按 id 自动判定，歧义会拒绝并列出候选）
hcb send <id> "消息"                     # AI 会话自动前置回邮信封；普通终端不注入
hcb send <id> --stdin < message.txt      # 多行/引号正文免 Shell 转义
hcb send <id> --message-file msg.txt     # 从文件读正文
hcb send <id> "消息" --resume            # Codex 跑一轮 / 唤醒已卸载的 Claude 会话 / 冷唤醒 WorkBuddy、DSH、ZCode、OpenCode
hcb send <id> "消息" --raw               # 关闭回邮信封
hcb send <id> "消息" --from claude:<id>  # 显式指定发件人
hcb send --workbuddy|--dsh|--zcode|--opencode|--stepcode|--pi|--minimax <id> "消息"  # 显式指定平台

# 接收（不触发对端）与回复（--cwd = 对方会话所在工程目录）
hcb inbox [participant] --wait 60 --cwd "<工程目录>"
hcb reply <messageId> "正文" --cwd "<工程目录>"

# 房间（多智能体互聊：广播、定向、增量拉取、防环）
hcb room create demo --members "claude:<id>@主控,pi:<id>"   # 建房间（已存在则更新，@角色可省略）
hcb room join demo --role 审查员                      # 加入并指定协作角色（--no-push 为纯拉取）
hcb room role demo claude:<id> 首相                   # 设定/修改成员角色
hcb room send demo "消息" --to "pi:<id>"              # 广播或定向发送
hcb room send demo "消息" --role 主控                 # 记录本次发言角色
hcb room send demo "回复" --reply-to evt_xxxxxxxxxxxx  # 回复：自动 hop+1 并追加 callerChain
hcb room inbox demo --wait 60 --ack                   # 阻塞等新消息并推进游标
hcb room ui demo --no-open                           # 独立群聊窗口（别名 view/window）；Apple HIG 视觉；角色徽章、角色/关键词/Agent 工具筛选、弹窗工具胶囊与双行会话列表（cleanCwd 清洗目录）、窗口内新建/管理/删除房间、拉人/踢人、成员模型与权限配置、底部人类发言框（成员复选框多选/全体广播、实时推送默认开启、可显式唤醒离线成员）、导出 MD；交互：Ctrl+K 命令面板、悬停引用回复/复制/只看 TA、@ 提及补全、Markdown 渲染、未读红点
```
room ui 的网页发送固定为 `user:ui`（显示“👤 人类指挥官 / Web 监控台”）。收件人是已加入成员的复选框芯片组（默认全体广播），`我的署名` 默认为人类指挥官；`实时推送给在线成员` 默认勾选（取消则 `noPush=true`，仅记录不通知），`唤醒离线成员 (WorkBuddy/冷Codex)` 默认不勾选且仅在实时推送时可用，勾选后发送 `resume=true`。后端仅在 `noPush=false` 时接受 `resume=true`，且仍只冷唤醒 `allowResume=true` 的成员。
room ui 的房间治理：`GET /api/catalog` 只读列出本机十工具会话；`POST /api/rooms`、`/config`、`/delete`（需 `confirm` 等于房间名）、`/members`（`add`/`remove`）、`/member-config` 均校验本机回环来源。权限由后端真实生效：`canSend=false` 拒绝发言（`member_send_forbidden`），`canMentionAll=false` 拒绝全员广播（`member_broadcast_forbidden`），`allowResume=false` 的成员不会被自动冷唤醒；`admin`/`member`/`observer` 为快捷预设。
并发扇出与秒发：`fan_out` 对多个真实推送目标并发（最多 8 路，顺序不变、异常互不影响）；room ui 的 `POST /api/rooms/<room>/send` 实时推送立即返回 `queued`（`pendingFanout=true`），后台守护线程完成后写回执，前端按 `receiptsRev` 游标只局部刷新 `.msg-receipts .fold-body`、不关闭已展开折叠框。
room ui 交互升级：`⌘K 命令`/`Ctrl+K`/`Cmd+K` 打开模糊搜索命令面板（切换房间 + 6 个快捷动作，`↑↓`+`Enter` 执行，`Esc`/遮罩关闭）；消息悬停 `.msg-hover-bar` 提供 `↩ 引用回复`（提示条 `正在回复 发件人`（开发者模式显示序号），发送透传 `replyTo`；`POST /send` 接受可选字符串 `replyTo`，空串视为无引用，非法类型或未知父事件返回 `invalid_reply_to`）、`📋 复制`、`🔍 只看 TA`；输入框 `@` 弹出 `#mentionPopup`（头像/角色徽章/完整工具名，`↑↓`/`Enter`/`Tab` 选择，插入 `@<工具名> ` 并自动勾选对应收件人）；正文用零 CDN `renderMarkdown`（先转义再渲染 fenced 代码块含语言标签与复制按钮、行内代码、`**加粗**`、`###` 标题、有序/无序列表）；左侧房间未读红点由 3 秒轮询计算（已读 `lastSeq` 存内存与 `localStorage`，进入清零）；成员卡 `.m-cwd` 经 `cleanCwd()` 清洗。
room ui 清爽聊天流：AI 回复靠左、`user:ui` 蓝紫渐变气泡靠右，机器 `@` 显示成员名，引用条展示发送者与摘要并可跳转；超过 8 行或 380 字符默认折叠，不关闭已展开 `<details>`。顶栏 `⚙️ 设置` 将系统/浅色/深色主题、未聚焦时 AI 回复通知、长消息折叠与开发者细节保存到浏览器本地；默认隐藏消息序号和会话 ID。消息/成员卡/@ 提及优先使用七款应用的离线官方 PNG，其余使用 SVG 兜底，成员可上传 PNG/JPEG/WebP/GIF（≤2 MiB；浏览器解码后单边 ≤4096 px、总像素 ≤400 万）或恢复默认。
模型配置：`GET /api/models` 只读聚合会话 `model`、`~/.codex/config.toml`、`~/.codex/models_cache.json`、最近 Codex rollout、`~/.claude/settings.json`、最近 30 个 Claude 项目会话尾部 `message.model`、`~/.zcode/cli/db/db.sqlite`、Antigravity `antigravity_state.pbtxt` 与最近 brain `transcript.jsonl` 的 `model`（过滤 `<synthetic>`/`MODEL_PLACEHOLDER_*`），按 `m.platform` 动态渲染 `.model-preset-select` 与快捷胶囊（含已配置 `m.model`，缓存并随刷新目录刷新，无模型提示「未探测到该工具的本地模型，可直接手动输入」）。成员 `⚙️ 配置` 的模型下方提供「推理强度」下拉（自动/低/中/高/超高/极限，白名单 `""`/`low`/`medium`/`high`/`xhigh`/`max`，提示「Codex 冷唤醒实效，其余桌面工具以客户端当前设置为准」），仅 Codex 冷唤醒透传 `--codex-reasoning-effort` → `-c model_reasoning_effort=<level>`；卡片模型标签旁显示 `⚡ <level>` 徽章，保存配置不关闭已展开的 `<details>`。
桌面客户端（v0.4.3）：`desktop/` 是 Tauri v2 + Rust 原生 Windows/macOS/Linux 三端外壳，复用同一本机监控台（不改变 Python 零依赖）。启动时按 `PATCHBAY_ROOT`、`~/.hcb/desktop.json` 的 `repoRoot`（`hcb room ui` 启动时写入）或向上探测 `hcb.py` 定位仓库，随机空闲回环端口（Windows 无窗 `CREATE_NO_WINDOW`；POSIX 优先 `python3` 回退 `python`，home 兼容 `USERPROFILE`/`HOME`）拉起 `python hcb.py room ui --host 127.0.0.1 --port <port> --no-open`（`PATCHBAY_PYTHON` 可覆盖解释器），`/api/rooms` 返回 200 后导航主窗口；系统托盘含 `显示主窗口`/`重新加载`/`退出 Patchbay`，左键恢复聚焦，关窗隐藏到托盘，托盘退出与 `RunEvent::Exit` 都 `kill()+wait()` 回收 Python 子进程。GitHub Release 附件：`Patchbay_0.4.3_x64-setup.exe`（NSIS 推荐）、`Patchbay_0.4.3_x64_en-US.msi`（MSI）、`patchbay-desktop.exe`（便携版），以及 GitHub Actions 三端构建的 macOS `dmg`/`app`（aarch64、x64）与 Linux `deb`/`AppImage`（x64）；使用需 Python 3.9+ 与仓库源码，exe 在仓库外时设 `PATCHBAY_ROOT` 或先运行 `hcb room ui` 写入 `~/.hcb/desktop.json`。品牌图标（多尺寸 ico/png）与 NSIS 页眉/侧栏位图由 `desktop/scripts/gen-icons.py` 生成，安装包配置 `SimpChinese`/`English` 双语；平台覆盖 `tauri.windows.conf.json`（nsis/msi）、`tauri.macos.conf.json`（dmg/app）、`tauri.linux.conf.json`（deb/appimage），`.github/workflows/release-desktop.yml` 三端测试并在 `v*` 标签构建上传。

结果 status：`sent`/`queued`=成功；`failed` 看 detail.reason，不要盲目重试；`unknown` 结果未知，不要自动重发。
Claude：`hcb list` 显示 `inbound=hold(no-dialog)` 时，Desktop / IDE / 非交互宿主无审批框，
发送前返回 `failed(claude_desktop_inbound_held_unsupported)`。`bypassPermissions` 默认挂起可请目标用户切到 `Auto`；
仅信任所有来源时才考虑在 `~/.claude/settings.json` 设 `{"crossSessionInbound":"accept"}`。项目只能收紧，显式 `hold` 须先解除。
仅交互终端默认挂起才有 `unknown(held_for_approval)`（默认 5 分钟过期）；终端显式挂起为 `unknown(held_by_policy)`，等策略允许，不按该期限过期。
回信：直投消息按信封里的 `hcb send <senderId>` 回复；ACC inbox 消息按 `hcb reply <messageId>` 回复；
房间消息按信封里的 `hcb room send <room> --from <member_key> --reply-to <eventId> "..."` 回复。
限制：agy 投递受同项目限制，跨项目报 `PermissionDenied`；Codex 正开在 Codex Desktop（0.180+）的线程自动经
`codex queue` 实时投递（`channel=codex-queue`，`sent`/`queued`，`hcb list` 显示 `status=openInDesktop`），
后台冷线程仍报 `daemon_unreachable`（房间无 `--resume` 记 `stored_for_pull`）；冷 `codex-exec-resume` 回执带
`visibleInDesktop=false`（rollout 写入不代表桌面已显示，需重新打开线程）；`room ui` 会显示中文提示，实时 `codex-queue` 不带该标记；ZCode/WorkBuddy/DSH/OpenCode 冷 `--resume` 成功回执同样带 `visibleInDesktop=false`、`reason=<platform>_cold_resume_reopen_to_view` 与中文 `note`（需重新点开会话查看）；
Claude 已卸载标签页普通 send 报 `claude_session_unloaded`，需显式 `--resume` 唤醒；
WorkBuddy/DSH/ZCode/OpenCode 普通 send 报 `*_requires_resume`，需显式 `--resume`；WorkBuddy `--resume` 退出码 0 但会话 `.jsonl` 无增长报 `workbuddy_resume_no_session_growth`，不算送达；
PI-Desktop/MiniMax 无入站门，报 `pi_pull_only`/`minimax_pull_only`，改用 `hcb room`；StepCode 需显式 `HCB_STEPCODE_COOKIE`。
房间规则：跳数超过 `maxHops` 报 `hop_limit_exceeded`（不落盘）；`--idempotency-key` 重复提交只落一条事件。
