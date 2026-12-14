# Patchbay

**把任意两个 AI 编码会话接起来。**

你有四个编码 agent 开在四个窗口里 —— Antigravity、Codex、Claude Desktop，还有这个月新出的那个。
各自有自己的上下文、自己的模型、自己的订阅。它们没法互相说话，因为没人给它们配一根线。

Patchbay 就是那根线。一个 CLI、四个动词：找到你桌面上已经跑着的会话，把消息**投进**你指定的那个
—— 在它自己的原生窗口里，带着它自己的上下文和工具。不重启、不包一层进程、不起聊天服务器、不换 UI。

```bash
hcb list                                  # 现在有哪些会话在跑
hcb send 01a216f8 "跑一遍测试，报告失败项"
hcb inbox                                 # 读自己的收件箱
hcb reply message_PNjCQHn1fRcv0Dp7 "好了，3 个失败"
```

<sub>命令名仍叫 `hcb`（Harness Communication Bridge，最初的工作名），项目名是 Patchbay。</sub>

## 为什么存在

多 agent 工具通常假设"会话归工具管"：它自己拉起 agent、套一层 PTY、或者要你去它的聊天室里说话。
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

## 怎么工作

```
                        ┌───────────────────────────────────┐
     终端 ─────────────▶│  hcb   list / send / inbox / reply │
                        └──────┬─────────────────┬──────────┘
                               │                 │
        ┌──────────────────────┘                 └──────────────────────┐
        ▼                                                               ▼
 native/native-sessions.py                                  native/native-send.py
 "谁在跑"                                                   "把字节放进正确的门"
   • Antigravity 会话库                                       • Antigravity → agentapi HTTP
   • Codex rollout 文件 + 线程存储                            • Codex       → app-server WS
   • 系统窗口（EnumWindows）+ ACC 身份绑定

 native/native-claude.py
   • Claude sessions/<pid>.json + <pid>.<hash>.key
   • Claude      → 命名管道
```

`list` 会把 harness 自己拆成三层的东西重新对齐：一个 OS 窗口、一个内部会话（Antigravity conversation /
Codex thread / Claude session）、一个消息身份（ACC participant）。`send` 直接从 id 推断平台 —— 只读
权威的本地数据源，不猜 —— 再交给真正能到达那个会话的通道。

## 设计原则

1. **不猜身份。** 每次解析都读权威本地数据（会话库、rollout 文件、会话注册表、ACC 事件日志）。
   候选不唯一时列出来，而不是挑一个。
2. **只认结构化判定。** `sent / queued / failed / unknown` 来自 JSON 回执、投递枚举和退出码，
   绝不从人类可读输出里嗅子串。这条有实际教训：`codex-sendmessage` 对 "no matching session"
   的错误退出码是 `0`。
3. **`unknown` 永不重试。** 说不清就是说不清。往别人的上下文里悄悄重发一条消息，比一条报错的命令更糟。
4. **四个动词，零基础设施。** 没有服务器、没有数据库、没有自研 daemon、没有第三方 Python 包。
   约 1100 行标准库代码。你装的东西就是你跑的东西。

## 安装

Windows 10/11，Python 3.9+。不需要 `pip install`。

```bash
git clone https://github.com/YangToCome/Patchbay.git
cd Patchbay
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

各通道的前置条件 —— 用到哪个装哪个：

- **Antigravity** —— 桌面版在运行。
- **Codex** —— 后台跑着 `codex app-server --listen ws://127.0.0.1:4599`。
- **Claude Desktop** —— Code 标签页的会话开着（管道只在会话存活期间存在）。
- **`inbox` / `reply`** —— 装了 ACC（`acc` 在 `PATH` 里），且本机已 attach 为 participant。

## 命令

| 命令 | 作用 |
|---|---|
| `hcb list` | 每会话一行：`agy <conversationId> …`、`codex <threadId> …`、`claude <sessionId> …`、`acc=<participant>`。`--json` 拿全量，`--probe` 逐会话探测可达性（慢）。 |
| `hcb send <id> "消息"` | 投递进该会话，平台按 id 推断。`--resume` 恢复 Codex 线程并跑一轮（会触发对方的模型 —— 所以刻意不做默认）。 |
| `hcb inbox [participant]` | 读 ACC 收件箱，不唤醒对端。省略 `participant` 时按当前目录解析。`--wait N` 阻塞等。 |
| `hcb reply <messageId> "消息"` | 以该消息收件人的身份回复。工作区与身份从本地 ACC 事件日志反查。 |

`send`、`inbox`、`reply` 输出 JSON：`ok`、`action`、`status`；`send` 在选定投递通道后另带
`channel`。`detail` 为说明字符串或结构化对象，分类失败时带 `detail.reason`。
`hcb list --json`（以及 `--json-out <file>`）输出发现记录：`antigravity`、`codex`、`claude`、
`accBindingsTotal`。

## 状态

以下在一台 Windows 11 机器上、对着真实的 harness 版本实测。如实记录，不美化。

| 能力 | 状态 |
|---|---|
| Antigravity 桌面会话注入 | ✅ 消息出现在原生窗口，agent 就在窗口里处理 |
| Codex 线程投递 | ✅ 对在桌面 App 里已关闭的线程 |
| Codex 投递到**正在桌面 App 打开**的线程 | ❌ `thread-store conflict` —— App 持有写锁 |
| Claude Desktop Code 会话 | ✅ 端到端，以对方回信验证 |
| 三者的会话发现 | ✅ |
| ACC 收件箱 / 回复 | ✅ |
| ZCode / DSH / OpenCode | ⚪ 不在本工具覆盖内 —— 它们原生讲 ACC，直接用 ACC |

## 已知限制

- **仅 Windows。** 窗口枚举和命名管道是 Windows API；ACC 与 Codex 两条路径可以移植，其余要重写。
- **逆向往后再升版就可能失效。** 这些都是私有协议，harness 一次更新就可能静默打断某条通道。
  升级后突然不通，先怀疑这个 —— [`docs/JOURNAL.md`](docs/JOURNAL.md) 记着每条结论是在哪个版本上测的。
- **`sent` 表示已接受，不等于已回应。** Claude 管道上，外部进程自己没有收件箱，拿不到投递回执，
  `sent` 只代表服务器收下了。
- **已关闭的会话追不回来。** Claude 的管道只在会话存活期间存在。
- **单机。** 跨机器通信不在范围内。

## 开发

只用标准库，无需 `pip install`。Python 3.9+ 可运行单测：

```bash
python -m unittest discover -s tests -v
```

仓库级规则（稳定分支、scope、合并拓扑、门禁）见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 目录

```
hcb.py                      四个动词；身份与工作区解析
native/native-sessions.py   发现：会话、线程、窗口、身份绑定
native/native-send.py       投递：agentapi / codex daemon / codex resume
native/native-claude.py     发现与投递：Claude 命名管道
tests/                      标准库单测（python -m unittest discover -s tests -v）
CONTRIBUTING.md             仓库级 Git 规则：稳定分支、scope、门禁
skill/                      给 agent 看的 skill 文本（三个长度），让模型知道怎么调
roles/                      两个角色提示词（用户侧 / 工程侧），用于契约驱动的协作
wsl/                        WSL 一键验证脚本（实验性，未在真实 WSL 上验证）
docs/JOURNAL.md             工程日志：每一轮的实测、每一次失败、每一条坑
```

## 角色：认知层

传输层只负责把消息送对地方，"该发什么"仍要有人决定。`roles/` 里随仓库带两个角色提示词：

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
- Claude Code 的 peer-messaging 管道协议注释，来自 2.1.330 随包发布的 `uds-messaging` 模块。

## 许可

MIT，见 [LICENSE](LICENSE)。

---

English README: [README.md](README.md)。
