# HCB 极简通信卡

入口：`hcb`（全局命令，任意目录可调）；未装全局命令时 `python <repo>/hcb.py`

```bash
# 发现（agy=Antigravity 会话，codex=Codex 线程，claude=Claude 会话；active=True=正被窗口显示）
hcb list              # 每会话一行摘要
hcb list --json       # 完整 JSON（含 claude.sessions）

# 发送（消息出现在对方原生界面；平台按 id 自动判定，歧义会拒绝并列出候选）
hcb send <id> "消息"

# 接收（不触发对端）与回复（--cwd = 对方会话所在工程目录）
hcb inbox [participant] --wait 60 --cwd "<工程目录>"
hcb reply <messageId> "正文" --cwd "<工程目录>"
```

结果 status：`sent`/`queued`=成功；`failed` 看 detail.reason，不要盲目重试；`unknown` 结果未知，不要自动重发。
限制：agy 投递受同项目限制，跨项目报 `PermissionDenied`；Codex 正在桌面 App 打开的线程被锁定。
