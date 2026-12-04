# HCB 极简通信卡

入口：`hcb`（全局命令，任意目录可调）；未装全局命令时 `python <repo>/hcb.py`

```bash
# 发现（agy=Antigravity 会话，codex=Codex 线程；active=True=正被窗口显示）
python hcb.py list --fast --summary

# 发送（消息出现在对方原生界面）
python hcb.py send --agy <conversationId> "消息" --title "标题"
python hcb.py send --codex <threadId> "消息"          # 投递
python hcb.py send --codex-resume <threadId> "消息"   # 显式触发一轮

# 接收（不触发对端）与回复（--cwd = 对方会话所在工程目录）
python hcb.py receive <participant> --wait 60 --cwd "<工程目录>"
python hcb.py reply <participant> <messageId> "正文" --cwd "<工程目录>"
```

结果 status：`sent`/`queued`=成功；`failed` 看 detail.reason，不要盲目重试；`unknown` 结果未知，不要自动重发。
限制：agy 会话之间互发受同项目限制；**外部 CLI 注入（hcb.py send --agy）实测不受此限**；Codex 正在桌面 App 打开的线程被锁定。
