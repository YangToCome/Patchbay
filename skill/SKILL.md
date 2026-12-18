---
name: hcb-communication
description: 跨 Harness 通信入口。当需要发现其他 AI 会话（Antigravity/Codex/Claude Desktop 桌面会话）、给它们发消息、读收件箱或回复消息时使用。用法通过 `hcb --help` 获取。
---

跨 Harness 通信（向 Antigravity/Codex/Claude 原生会话发消息、收取与回复）：运行 `hcb --help` 查看全部用法与参数。日常四命令：`hcb list`（发现会话；`--self` 确定性识别当前会话自身身份）、`hcb send <id> "消息"`（平台自动判定；支持 `--stdin`/`--message-file` 免转义输入，AI 会话默认前置 `[hcb from=... reply="hcb send ..."]` 回邮信封，`--raw` 可关闭）、`hcb inbox [participant]`（收取，身份可自动解析）、`hcb reply <messageId> "回复"`（回复 ACC 消息，身份与工作区自动定位）。回信：直投消息按信封里的 `hcb send <senderId>` 回复，ACC 消息按 `hcb reply <messageId>` 回复。结果 status：`sent`/`queued`=成功；`failed` 看 detail.reason 不要盲目重试；`unknown` 结果未知，不要自动重发（Claude `bypassPermissions`/`hold` 目标返回 `unknown` + `detail.delivery=held_for_approval`，需对方用户批准）。
