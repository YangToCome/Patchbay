# HCB 极简通信卡

入口：`hcb`（全局命令，任意目录可调）；未装全局命令时 `python <repo>/hcb.py`

```bash
# 发现（agy=Antigravity 会话，codex=Codex 线程，claude=Claude 会话；active=True=正被窗口显示）
hcb list              # 每会话一行摘要
hcb list --json       # 完整 JSON（含 claude.sessions、acc.openSessions）
hcb list --self       # 只输出当前会话自身身份（确定性）

# 发送（消息出现在对方原生界面；平台按 id 自动判定，歧义会拒绝并列出候选）
hcb send <id> "消息"                     # AI 会话自动前置回邮信封；普通终端不注入
hcb send <id> --stdin < message.txt      # 多行/引号正文免 Shell 转义
hcb send <id> --message-file msg.txt     # 从文件读正文
hcb send <id> "消息" --resume            # Codex 跑一轮 / 唤醒已卸载的 Claude 会话
hcb send <id> "消息" --raw               # 关闭回邮信封
hcb send <id> "消息" --from claude:<id>  # 显式指定发件人

# 接收（不触发对端）与回复（--cwd = 对方会话所在工程目录）
hcb inbox [participant] --wait 60 --cwd "<工程目录>"
hcb reply <messageId> "正文" --cwd "<工程目录>"
```

结果 status：`sent`/`queued`=成功；`failed` 看 detail.reason，不要盲目重试；`unknown` 结果未知，不要自动重发
（Claude `bypassPermissions`/`hold` 目标返回 `unknown` + `detail.delivery=held_for_approval`，需对方用户在界面批准）。
回信：直投消息按信封里的 `hcb send <senderId>` 回复；ACC inbox 消息按 `hcb reply <messageId>` 回复。
限制：agy 投递受同项目限制，跨项目报 `PermissionDenied`；Codex 正在桌面 App 打开的线程被锁定；
Claude 已卸载标签页普通 send 报 `claude_session_unloaded`，需显式 `--resume` 唤醒。
