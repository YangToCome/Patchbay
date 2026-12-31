---
name: hcb-communication
description: 跨 Harness 通信入口。当需要发现其他 AI 会话（Antigravity/Codex/Claude Desktop/WorkBuddy/DSH/ZCode/OpenCode/StepCode/PI-Desktop/MiniMax）、给它们发消息、读收件箱、回复消息，或在多智能体房间里互聊时使用。用法通过 `hcb --help` 获取。
---

跨 Harness 通信（向 Antigravity/Codex/Claude 原生会话发消息、收取与回复）：运行 `hcb --help` 查看全部用法与参数。日常命令：`hcb list`（发现会话，覆盖十款工具；`--self` 确定性识别当前会话自身身份）、`hcb send <id> "消息"`（平台自动判定；支持 `--stdin`/`--message-file` 免转义输入，AI 会话默认前置 `[hcb from=... reply="hcb send ..."]` 回邮信封，`--raw` 可关闭）、`hcb inbox [participant]`（收取，身份可自动解析）、`hcb reply <messageId> "回复"`（回复 ACC 消息，身份与工作区自动定位）、`hcb room <子命令>`（多智能体房间：`create/join/role/leave/list/info/send/inbox/history`，支持 `--members "platform:id@角色"`、`join --role`、`send --role` 与 `room role <room> <member> <role>`；`hcb room send <room> "消息"` 广播或定向，`hcb room inbox <room> --wait 60 --ack` 拉取增量；`hcb room ui [room]` 或别名 `view`/`window` 启动独立群聊监控台窗口，以角色徽章加工具全称展示消息、支持角色筛选、窗口内新建/管理/删除房间与 `+ 拉人入群`、成员卡 `⚙️ 配置`（角色/模型/推送/权限，含后端真实权限守卫）、关键词叠加搜索、底部人类发言框（`user:ui`，`#composerTargets` 已加入成员复选框多选/全体广播，实时推送默认开启，可显式勾选唤醒离线成员且受 allowResume 权限约束）与 `导出 MD`，`--no-open` 只起本机回环服务）。回信：直投消息按信封里的 `hcb send <senderId>` 回复，ACC 消息按 `hcb reply <messageId>` 回复，房间消息按信封里的 `hcb room send <room> --from <member_key> --reply-to <eventId> "..."` 回复。结果 status：`sent`/`queued`=成功；`failed` 看 detail.reason 不要盲目重试；`unknown` 结果未知，不要自动重发。

Claude：先看 `hcb list` 的 `inbound=`。Claude Desktop、IDE、非交互宿主没有跨会话审批框，`hold(no-dialog)` 会在写管道前返回 `failed(claude_desktop_inbound_held_unsupported)`。`bypassPermissions` 默认暂挂时，建议目标用户切到 `Auto`；若信任所有来源，可由用户在 `~/.claude/settings.json` 设 `{"crossSessionInbound":"accept"}`。项目配置只能收紧，显式 `hold` 须先解除。仅交互终端的默认挂起可能返回 `unknown(held_for_approval)`（默认 5 分钟过期）；终端显式挂起为 `unknown(held_by_policy)`，不按该期限过期，等待策略允许，不要重发。

没有入站门的目标会诚实失败：WorkBuddy/DSH/ZCode/OpenCode 返回 `*_requires_resume`（加 `--resume` 冷唤醒），PI-Desktop/MiniMax 返回 `pi_pull_only`/`minimax_pull_only`（改用 `hcb room` 协同），StepCode 需要显式的 `HCB_STEPCODE_COOKIE`。

Codex 桌面实时通道：正开在 Codex Desktop（0.180+）的线程自动经官方 `codex queue` 投递（`channel=codex-queue`，消费成功判 `sent`、当前回合忙判 `queued`），无需 `--resume` 或 4599 daemon；`hcb list` 里这类线程显示 `status=openInDesktop`。后台未打开的冷线程仍返回 `daemon_unreachable`（房间扇出记为 `stored_for_pull`），显式 `--resume` 可冷唤醒。冷 `codex-exec-resume` 回执带 `visibleInDesktop=false` 和 `reason=codex_not_loaded_reopen_to_view`：rollout/CLI 成功不代表桌面端已显示，需重新打开线程检查；`room ui` 会把提示显示在折叠回执中，实时 `codex-queue` 不带该标记。
