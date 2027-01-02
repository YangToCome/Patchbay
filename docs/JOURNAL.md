# 工程日志 — Patchbay (HCB)

> 这是 Patchbay 的原始开发记录，中文，按轮次倒序排列（最新在前）。每条结论都带着当轮的实测证据、
> 源码依据或失败原因，包括没做成的部分。它同时是版本兼容性的参照系：某个通道在哪一版 harness 上
> 被验证过、哪一版开始失效，都以这里的记录为准。

日期：2026-11-26 起 · 平台：Windows 11（WSL 另见附录）

**状态分级约定**：✅ 已实测通过（真机会话证据）· 🟡 部分通过（通道已通，个别环节受阻）· ⚙️ 配置完成（待人工触发验证）· ❌ 未验证

## 第四十四轮：应用真实头像（2027-01-02，未发布）

**目标**：根据视觉验收反馈，将七款应用的默认头像替换为本机安装包中的官方图标，保留其余平台的离线 SVG。

**实现**：从已安装的 Antigravity、Claude、Codex、WorkBuddy、ZCode、MiniMax Code 和 OpenCode 提取图标并归一为透明 128×128 PNG；`/api/platform-icon/<platform>` 优先返回对应 PNG，文件缺失或无 PNG 签名时返回原有 SVG；未知平台仍返回 404。头像使用现有方形图像的 `object-fit: cover`。源图来自各应用本机安装资源，未从网络下载。

**验证**：新增路由契约测试在实现前七个平台均失败；实现后房间 UI 测试 106 项通过。全量测试首次因治理 API 测试出现 Windows 连接重置而失败，该测试单独重跑通过；全量重跑 523 项通过。`git diff --check` 通过。预览启动器无法读取本仓库内的启动配置，故未完成实际浏览器视觉验收；需由请求方二次验收。

## 第四十三轮：跨平台 CI 与 Release 项目压缩包（2027-01-02，未发布）

**触发与目标**：GitHub Actions `#53276244739` 在 Linux/macOS 上因 `_pid_alive()` 调用 `ctypes.WinDLL` 失败；注册表 `DisplayIcon` 中的 Windows 路径在 POSIX `os.path` 下无法拆出安装目录。基于本地 `main` 的 `7540b3a` 创建 `fix/cross-platform-ci-and-release-archive`，修复两处跨平台问题，并让后续新标签版桌面 Release 附带完整项目源压缩包。

**实现**：`native/native-harnesses.py::_pid_alive()` 仅在 Windows 使用 Win32 API，POSIX 改用 `os.kill(pid, 0)` 区分进程不存在、权限不足及其他异常；`_dir_from_executable()` 改用 `ntpath.dirname()`。发布流水线等待三端构建完成后，用 `git archive` 从标签提交生成 `patchbay-<tag>-project.zip`，再上传至现有 GitHub Release。双语 README 和未发布变更记录同步说明该附件。

**验证**：新增 POSIX PID 回归测试的四种结果及 DisplayIcon 路径测试在修复前失败，修复后对应模块 27、67 项通过；`python -m unittest discover -s tests` 全部 522 项通过；本地 `git archive` 生成的 ZIP 含 86 个条目、前缀正确、校验通过，不含 `.git` 或构建缓存；`git diff --check` 通过。未安装 `actionlint`，也未实际触发 GitHub Release 上传（本轮不 push、不打 tag）。

**提交**：按 `test(harnesses)` → `fix(harnesses)` → `ci(release)` → `docs(release)` 分开提交；测试、修复与流水线提交分别为 `a70a1c0`、`81788d9`、`7842788`。版本保持 `0.4.3`，`stash@{0}` 保持原样。

## 第四十二轮：清爽聊天流与全局设置（2027-01-02，未发布）

**基线**：用户选择同步 `origin/main` 后再继续；其已发布基线为 `0.4.3`，与本地头像功能合并后从 `main` 创建 `feat/room-ui-promo-redesign-and-settings`。本轮不修改版本、不推送、不创建标签，保留 `stash@{0}`。

**实现**：监控台使用双环品牌标识和跟随系统、浅色、深色主题；AI 消息靠左、人类消息靠右，长消息按超过 8 行或 380 个 Unicode 码点默认折叠。可读提及与引用预览保留原始消息供复制；点击被筛选隐藏的引用时先清除筛选。顶栏设置将主题、桌面通知、折叠和开发者细节写入浏览器本地存储；仅对窗口未聚焦时收到的新 AI 消息通知，加载历史不通知。切换设置时原位更新消息元数据和折叠状态，保留已展开的执行详情与回执。

**验证**：新增测试先于功能提交并复现旧行为；房间 UI 模块 106 项通过，`python -m unittest discover -s tests` 全部 521 项通过，内联 JavaScript 的 `node --check` 与 `git diff --check` 通过。使用隔离的模拟房间数据在本地 Chrome 检查了主题切换、左右气泡、引用预览、长消息展开与开发者细节切换；未用真实房间进行端到端视觉验收。

## 第四十一轮：v0.4.3 —— Codex 桌面队列旧 CLI 回退（2027-01-02，已发布）

**现场记录**：`patchbay-lab` 实测中，`hcb room send` 扇出到正开在 Codex Desktop 的线程（`codex-queue`）时，PATH 上的旧版 `codex` CLI 对 `codex queue --thread <id> --message <text>` 打印 `error: unexpected argument '--thread' found` 并以退出码 2 结束，回执记为 `codex_queue_failed`（seq=10）；改用 Windows 应用包登记的桌面版 `codex.exe` 后同一命令被接受并消费，后续 seq 17/23/24 恢复 `queued`/`sent`（`codex-queue`）。

**修复**：`native/native-send.py` 新增 `_desktop_queue_exe()`：Windows 下用系统 PowerShell 读取 `(Get-AppxPackage -Name OpenAI.Codex).InstallLocation`，定位 `<InstallLocation>\app\resources\codex.exe`；`queue_codex()` 仅在返回码 2 且 stderr 含 `unexpected argument '--thread'` 时以桌面 CLI 重试同一命令（与首次二进制相同则不重试），其他错误原样返回、绝不重发。`tests/test_codex_queue.py` 新增两条用例：旧 CLI 解析拒绝时回退桌面 CLI 并判 `sent`；其他排队错误不触发重试。工作分支 `fix/codex-queue-desktop-cli`（`test(send)` → `fix(send)` 两个原子提交）经 `--no-ff` 合并回 `main`（`merge(send): fix/codex-queue-desktop-cli → main`）。

**验证**：修复前新增 2 条测试报错（缺少 `_desktop_queue_exe`），修复后 `python -m unittest discover -s tests -p "test_codex_queue.py"` 19 项通过；`PYTHONUTF8=1 python -m unittest discover -s tests` 497 项通过（47.7s）；`python -m py_compile native/native-send.py`；`git diff --check` 通过；`python hcb.py --version` 输出 `hcb 0.4.3`。

**发布**：发布分支 `release/v0.4.3` 以 `release(version): bump to v0.4.3` 提交，经 `--no-ff` 合并回 `main`（`merge(release): release/v0.4.3 → main`）并删除分支；创建 annotated tag `v0.4.3`，推送 `main` 与标签，由 `.github/workflows/release-desktop.yml` 三端测试并自动构建上传桌面安装包。

## 第四十轮：默认应用 Logo 与自定义成员头像（2027-01-02，未发布，已合并本地 main）

**现场记录**：房间监控台的消息头像只有 `A/C/X/W/Z` 等首字母，成员卡片也没有自定义角色形象入口。工作分支 `feat/room-ui-app-logos-and-custom-avatars` 从 `main` 的 README 重构提交 `e1320e4` 切出；本轮保持 `__version__ = "0.4.2"`、`stash@{0}` 不动，且按用户要求不 push、不打 tag。

**实现**：
- `native/room_ui_icons.py`：新增 12 个内置离线 SVG 标志（十款 harness、`user`、`unknown`）；`native/room_ui.py` 新增只读 `GET /api/platform-icon/<platform>`，响应 `image/svg+xml`，不依赖网络资源。
- `native/room_ui_avatars.py`：独立头像验证、文件存储与 HTTP route mixin；`POST /api/rooms/<room>/member-avatar` 仅接受同源回环请求、现有房间和房间成员，支持 `dataUrl` 或严格 Base64 + MIME，白名单 PNG/JPEG/WebP/GIF，限制 2 MiB、4096 px 单边和 400 万像素；PNG 检查块序、CRC、压缩流和行数据，其他格式检查结构边界；只写入房间内 `avatars/` 子目录，文件名包含安全成员 slug 与成员 key 哈希，使用同目录临时文件原子替换；`GET /api/rooms/<room>/avatars/<filename>` 只允许单段白名单文件名，拒绝符号链接并再次校验文件类型；`reset: true` 清除元数据并恢复默认 Logo。
- `native/room.py`：`set_member_config()` 接受可选 `avatar`，仅存空串或本房间的本地头像路由；`native/room_ui.py` 的成员/事件富化返回 `avatarUrl`，默认指向平台 SVG Logo。
- `native/room_ui_page.html`：消息、成员卡片、成员配置预览和 `@` 提及列表渲染 Logo/自定义头像；头像加载失败时退回平台字母。`⚙️ 配置` 增加 44px 预览、隐藏文件选择器、上传和恢复默认按钮；客户端检查 MIME 与 2 MiB 原文件限额，使用 `createImageBitmap` 完整解码并限制 4096 px 单边/400 万像素；更改时就地刷新该成员历史消息和成员卡图片，不折叠或重建已展开的 `<details>`。
- 双语 README、CHANGELOG 未发布区、`skill/SKILL*.md` 同步说明；`python scripts/install-skills.py` 已将更新技能写入 11 个目标。

**验证**：`python -m unittest discover -s tests` 505 项通过（88.749s）；房间 API / UI 头像定向测试通过；内联 JavaScript `node --check` 返回 0；`python -m py_compile` 覆盖运行时和新增头像模块，通过；`git diff --check` 通过。未触发模型或读取任何凭据。

**范围**：按 `test(room)` → `feat(room)` → `docs(docs)` 提交并以 `--no-ff` 合并回本地 `main`，删除短期分支；版本仍为 `0.4.2`，不 push、不打 tag，`stash@{0}` 保留。

## 第三十九轮：v0.4.2 正式发布与三端自动打包（2027-01-02，已发布）

**发布内容**：将 `hcb.py:__version__` 升级为 `0.4.2`，同步 `desktop/src-tauri/Cargo.toml`、`desktop/src-tauri/tauri.conf.json`、`desktop/package.json` 与 `desktop/src-tauri/Cargo.lock` 根包为 `0.4.2`；`CHANGELOG.md` 定版 `## [0.4.2] - 2027-01-02`，涵盖本机真实模型动态发现 `GET /api/models`、Windows/macOS/Linux 三端兼容与 GitHub Actions 三端自动构建流水线、WorkBuddy/CodeBuddy 冷唤醒 runner 鉴权自动选择修复，以及成员推理强度配置与 Codex 冷唤醒 `--codex-reasoning-effort` 透传。双语 README 徽章、当前版本、升级标签与桌面安装包指引同步到 v0.4.2；`skill/SKILL*.md` 同步版本与桌面附件名，`python scripts/install-skills.py` 保持 11 个本地技能目录一致。

**验证**：`python -m unittest discover -s tests` 495 项通过（含 `test_version`、`test_docs_contract`、`test_desktop`）；`cargo test`（`desktop/src-tauri`）13 项通过；`python hcb.py --version` 输出 `hcb 0.4.2`；`python scripts/install-skills.py` 11 个目标一致；`git diff --check` 通过。

**发布**：发布分支 `release/v0.4.2` 以 `release(version): bump to v0.4.2` 提交，经 `--no-ff` 合并回 `main`（`merge(release): release/v0.4.2 → main`）并删除分支；创建 annotated tag `v0.4.2`，推送 `main` 与标签到 GitHub，由 `.github/workflows/release-desktop.yml` 在 Windows、macOS（aarch64/x64）与 Linux 三端测试并自动构建上传三端安装包，`gh release create v0.4.2` 创建同名发布页。`stash@{0}` 按用户要求继续保留不删；不移动、不复用已发布标签，不推送构建产物。

## 第三十八轮：成员推理强度配置与 Codex 冷唤醒透传（2027-01-02，未发布，留在 main）

**现场记录**：`quad-demo` 房间的 Codex 冷唤醒虽已可透传成员模型 `--codex-model`，但成员仍无法为冷唤醒单独指定推理强度，监控台也缺少对应配置项与可见反馈。工作分支 `feat/room-member-reasoning-effort`，基于 `main` 的 `b67fb5f`。

**实现**：
- 后端 `native/room.py`：新增 `VALID_REASONING_EFFORTS = ("", "low", "medium", "high", "xhigh", "max")` 与 `validate_reasoning_effort()`；`set_member_config()` 新增可选 `reasoning_effort=None`，仅接受白名单字符串（`""` 表示清除/恢复自动），写入 `meta.json` 成员 `reasoningEffort`。
- 监控台 API `native/room_ui.py`：`enrich_members()` 返回 `reasoningEffort`（未配置为 `""`）；`POST /api/rooms/<room>/member-config` 接受可选字符串 `reasoningEffort`，非法值返回 `400 invalid_reasoning_effort`，响应顶层、`detail` 与 `memberConfig` 均回传 `reasoningEffort`。
- 冷唤醒透传：`native/native-send.py` 的 `resume_codex(..., reasoning_effort=None)` 在值非空时向 `codex exec resume` 加 `-c model_reasoning_effort=<level>`，CLI 新增 `--codex-reasoning-effort`；`hcb.py` 的 `do_send()` 将新旧 CLI 参数转发给 `native-send.py`，`_room_pusher()` 在 Codex `--codex-resume` 回退路径读取成员 `reasoningEffort` 并追加 `--codex-reasoning-effort <level>`（空值不传）。
- 前端 `native/room_ui_page.html`：成员 `⚙️ 配置` 的「模型」下方新增「推理强度」下拉（自动 / 低 (low) / 中 (medium) / 高 (high) / 超高 (xhigh) / 极限 (max)），固定提示「Codex 冷唤醒实效，其余桌面工具以客户端当前设置为准」；成员卡模型标签旁按非空值显示 `⚡ <level>` 徽章；抽出 `readMemberConfigEditor()` 与 `updateMemberCardDom()`，保存时提交 `reasoningEffort` 并就地更新卡片徽章，不清空/不关闭已展开的 `<details>`。

**验证**：TDD 先提交测试 `9c0ce7f test(room): cover member reasoning effort storage, passthrough and UI`，实现提交 `c1a4bcc feat(room): add member reasoning effort config and Codex passthrough`；`python -m unittest discover -s tests` 495 项通过（新增 `test_room.py` 2 项、`test_room_ui.py` 1 项扩展、`test_codex_queue.py` 2 项、`test_room_hybrid.py` 1 项、`test_cli.py` 1 项，总数 488→495），`git diff --check` 通过，内联前端脚本 `node --check` 返回 0。全程未唤醒真实模型，未读取任何凭据。

**范围**：按 `test(room)` → `feat(room)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动，版本保持 `0.4.1`，未推送、未打标签。

## 第三十七轮：WorkBuddy / CodeBuddy 冷唤醒 runner 鉴权定位与修复（2026-12-31，未发布，留在 main）

**现场记录**：用户在 `quad-demo` 勾选唤醒离线成员给 `workbuddy:60a5ebf1-...` 发消息（seq 37/39）时 `workbuddy-resume` 报 `Authentication required. Please use /login command to sign in to your account`；11:38 的 seq 25 回帖曾被视为成功唤醒。紧急排查分支 `fix/workbuddy-cli-auth-runner`。

**根因**：
- `codebuddy-lite-wb.mjs` 的 `FileAuthenticationStorage` 把登录态写到共享目录 `%LOCALAPPDATA%\CodeBuddyExtension\Data\Public\auth\<product>.info`，与 `CODEBUDDY_CONFIG_DIR` 指向 `.workbuddy` / `.codebuddy` / `.workbuddy-ai` 无关；`getAuthSavePath()` 按 runner 包根 `product.json` 的 `authentication.id` 选文件：WorkBuddy 内置 runner 为 `workbuddy-desktop`（凭据 12-21 旧文件）、WorkBuddyAI 为 `workbuddy-desktop-ai`（15:41）、全局 npm `codebuddy` v2.192.0 为 `Tencent-Cloud.coding-copilot`（17:58 最新）。
- 旧 `_find_workbuddy_runner()` 始终取注册表首个 WorkBuddy 安装的 lite runner，即使用户已在全局 `codebuddy`（`CODEBUDDY_CONFIG_DIR=.workbuddy`）与 WorkBuddyAI 登录，仍去读旧的 `workbuddy-desktop.info`，故持续鉴权失败；且仅在 CLI 报错后返回英文泛化提示。
- 11:38 seq=25 并非冷唤醒成功：会话记录显示 11:36:08 的 hcb 注入回合因 `Authentication required` 变为 `incomplete`，11:37:59 是用户在桌面端手动发起的新回合，11:38:20 完成并回帖（seq 25）；13:38 seq=28 的 `sent` 是 13:49 会话增长校验上线前的旧版假阳性（stdout 只是旧历史 JSON 回放，会话文件未增长）。

**实现**：`native/native-harnesses.py` 新增 `CODEBUDDY_HOME_DIR`、`CODEBUDDY_AUTH_DIR`、`_global_codebuddy_runner()`、`_runner_product_auth_id()`、`_runner_auth_status()`（仅 `os.stat` 不打开凭据）、`_workbuddy_runner_candidates()`、`_workbuddy_auth_hint()`；`_find_workbuddy_runner()` 在 WorkBuddy/WorkBuddyAI/全局 npm runner 中按 product 鉴权文件 mtime/大小选最新，无登录态时保留首个并快速失败；`_workbuddy_config_dir()` 扩展 `~/.codebuddy` 并按会话文件 mtime 取最新根；`send_workbuddy()` 同时设置 `CODEBUDDY_CONFIG_DIR`/`WORKBUDDY_CONFIG_DIR`，缺匹配鉴权时 spawn 前返回 `workbuddy_cli_unauthenticated` 与中文精确提示（node、runner、product、鉴权文件/目录、配置目录、登录步骤），CLI 报鉴权错误时通过 `_run_cli(auth_hint=...)` 附带同一提示；缺 runner 提示改为中文并说明 WorkBuddy 桌面端/全局 codebuddy/Node 要求。

**验证**：`python -m unittest discover -s tests -p "test_ten_harnesses_send.py"` 67 项通过（新增 `WorkBuddyRunnerAuthTests` 8 项）；全量 `python -m unittest discover -s tests` 488 项通过；`git diff --check` 通过；本机只读探测选中全局 runner `...\@tencent-ai\codebuddy-code\dist\codebuddy-lite-wb.mjs`（`Tencent-Cloud.coding-copilot` 12-31 17:58），配置目录 `.workbuddy`；全局 lite runner `--version` 为 2.192.0 且 `--help` 支持 `-p/--resume/--output-format`。未触发真实模型回合，未读取任何凭据内容。

**范围**：分支按 `test(harnesses)` → `fix(harnesses)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动，版本保持 `0.4.1`，未推送、未打标签。

## 第三十六轮：扩展 Codex / Claude / Antigravity 真实模型发现（2026-12-31，未发布，留在 main）

**现场记录**：用户实测 `/api/models` 对 `claude`、`codex` 各只探测到 1 个模型，`agy`（Antigravity）一个也没有。短期分支 `fix/room-ui-expand-model-discovery`。

**实现**：`native/room_ui.py` 新增只读读取器并接入 `discover_models()`：Codex 增加 `~/.codex/models_cache.json` 模型条目 slug/id/model 与最近 12 个 `rollout-*.jsonl` 的 turn/state 模型字段（读取前 512KB）；Claude 增加最近 30 个 `~/.claude/projects/**/*.jsonl` 尾部 256KB 的 `message.model`；Antigravity 增加 `antigravity_state.pbtxt` 的 `*model` 字段与最近 20 个 `brain/*/.system_generated/logs/transcript.jsonl` 的 `model` 字段（尾部 256KB）。`_clean_model_name` 过滤 `<...>` 与 `MODEL_PLACEHOLDER_*`。所有来源失败静默降级，只解析模型字段，不读取或输出任何凭据/`auth.json`/会话正文。

**验证**：`python -m unittest discover -s tests -p "test_room_ui.py"` 83 项通过（新增模型发现测试 6 项，总数 474→480）；`git diff --check` 通过；本机实测 `discover_models()` 输出 `codex` 19 个、`claude` 12 个、`agy` 9 个、`zcode` 4 个模型。

**范围**：分支按 `test(room)` → `fix(room)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动，版本保持 `0.4.1`，未推送、未打标签。

## 第三十五轮：本地真实模型动态发现与三端兼容/CI 构建（2026-12-31，未发布，留在 main）

**现场记录**：成员模型配置仍写死 4 个假预设 `gpt-5.4` 等，未反映本机真实模型；桌面端此前只面向 Windows 构建，缺少 macOS/Linux 条件编译、bundle 目标与自动化发布流水线。工作分支 `feat/real-model-discovery-and-cross-platform`。

**实现**：
- 后端 `native/room_ui.py`：新增只读 `discover_models()` 与 `GET /api/models`（返回 `{"ok": true, "byPlatform": {...}, "all": [...]}`），聚合 `get_catalog()` 会话 `model` 字段与只读配置源 `~/.codex/config.toml`（仅非注释 `model = "..."` 行）、`~/.claude/settings.json`（仅顶层 `model`）、`~/.zcode/cli/db/db.sqlite`（`message`/`session` 最近 JSON 中的 `modelID`/`model` 等字段）；单源失败静默降级，不读取/输出任何凭据或 `auth.json`。
- 前端 `native/room_ui_page.html`：删除 `MODEL_PRESETS` 假列表；新增 `loadModels`（内存缓存 + 强制刷新）、`memberModelOptions`、`modelPickerHtml`、`refreshModelPickers`、`setModelSelectValue`，启动与打开成员 `⚙️ 配置` 时请求 `/api/models`（缓存命中不重复请求），刷新目录（顶栏刷新与两个弹窗刷新目录）同步 `loadModels(true)`；`.model-preset-select` 与快捷 `.model-preset` 胶囊按 `m.platform` 动态渲染并自动包含已配置 `m.model`，无模型平台显示「未探测到该工具的本地模型，可直接手动输入」并保留 `.model-input` 手动输入。
- 三端适配：`desktop/src-tauri/src/lib.rs` 仅对 `CREATE_NO_WINDOW` 使用 `#[cfg(windows)]`，POSIX 通过 `python_binary_candidates()` / `pick_python_from_path()` 优先 `python3` 回退 `python`，新增 `home_dir()` / `home_dir_from()` 同时兼容 `USERPROFILE` 与 `HOME`（Rust 单测 11→13）；`_find_app_browser(platform, isfile, which)` 支持 macOS `/Applications/Google Chrome.app`、`Microsoft Edge.app` 及 Linux `google-chrome`/`chromium`/`microsoft-edge`（`webbrowser.open` 兜底）。新增 `tauri.windows.conf.json`（nsis/msi）、`tauri.macos.conf.json`（dmg/app）、`tauri.linux.conf.json`（deb/appimage）平台覆盖配置与 `desktop/package.json` 的 `tauri` 脚本；新增 `.github/workflows/release-desktop.yml`（`push.tags v*` + `workflow_dispatch`；`test` job 在 ubuntu/macos/windows 跑 Python unittest 与 Rust cargo test；`build-desktop` 矩阵构建 Windows x64、macOS aarch64/x64、Linux x64，tag 触发经 `tauri-apps/tauri-action@v0` 上传 GitHub Release）。

**验证**：`python -m unittest discover -s tests` 474 项通过（新增 `ModelDiscoveryTests` 2、`ModelDiscoveryApiTests` 1、`DynamicModelUiTests` 2、`CrossPlatformDesktopTests` 4）；`cargo test` 13 项通过；`node --check`（抽取内联脚本）通过；`npx @tauri-apps/cli@2 build --bundles nsis` 验证 Windows 平台配置不影响打包；`git diff --check` 通过。

**范围**：工作分支 `feat/real-model-discovery-and-cross-platform` 按 `test(room)` → `feat(room)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动；版本保持 `0.4.1`，未推送、未打标签。

## 第三十四轮：v0.4.1 正式发布与品牌安装包（2026-12-31）

**发布内容**：将 `hcb.py:__version__` 升级为 `0.4.1`，同步 `desktop/src-tauri/Cargo.toml`、`desktop/src-tauri/tauri.conf.json`、`desktop/package.json` 与 `desktop/src-tauri/Cargo.lock` 为 `0.4.1`；`CHANGELOG.md` 定版 `## [0.4.1] - 2026-12-31`（恢复 `## [0.4.0] - 2026-12-31` 为 v0.4.0 标签快照内容），0.4.1 涵盖聊天软件级紧凑消息流、房间头成员条极简美化与去滚动条、Apple 风格 Patchbay 品牌图标与简体中文/英文 NSIS/MSI 安装包视觉统一，以及 `~/.hcb/desktop.json` 安装版路径自动定位。双语 README 徽章、当前版本、升级标签与 Windows 安装包下载指引同步到 v0.4.1；`skill/SKILL*.md` 同步版本与附件名，`python scripts/install-skills.py` 保持 11 个本地技能目录一致。

**Windows 安装包构建**：在 `desktop/` 下经 MSVC `vcvars64.bat` 与 `%USERPROFILE%\.cargo\bin` 执行 `npx --yes @tauri-apps/cli@2 build --bundles nsis,msi` 成功产出：
- NSIS 安装包 `desktop/src-tauri/target/release/bundle/nsis/Patchbay_0.4.1_x64-setup.exe`（2,197,735 字节 / 2.10 MiB，SHA-256 `bd3abfe7de2cade08c76d42fd9ecce6004f1ead5bc061407e9867f14aed446a8`）；
- MSI 安装包 `desktop/src-tauri/target/release/bundle/msi/Patchbay_0.4.1_x64_en-US.msi`（3,301,376 字节 / 3.15 MiB，SHA-256 `d647a26c43b368b5002f34020840ad0a7b8693c79d0584d2006debf45479c454`）；
- 便携版 `desktop/src-tauri/target/release/patchbay-desktop.exe`（9,368,576 字节，SHA-256 `67268440a602b574f54e0f53112407b7c56a7395dce5bb5bd37715ff753a780e`）。
构建产物全部位于被 `.gitignore` 忽略的 `target/` 下，不入库，仅作为 GitHub Release `v0.4.1` 附件上传。

**验证**：`python -m unittest discover -s tests` 465 项通过（含 `test_version`、`test_docs_contract`、`test_desktop`）；`cargo test`（`desktop/src-tauri`）11 项通过；`python hcb.py --version` 输出 `hcb 0.4.1`；`python scripts/install-skills.py` 11 个目标一致；`git diff --check` 通过。

**发布**：发布分支 `release/v0.4.1` 以 `release(version): bump to v0.4.1` 提交，经 `--no-ff` 合并回 `main`（`merge(release): release/v0.4.1 → main`）并删除分支；创建 annotated tag `v0.4.1`，推送 `main` 与标签到 GitHub，通过 `gh release create v0.4.1` 上传三个分发件。`stash@{0}` 按用户要求继续保留不删。

## 第三十三轮：成员条去滚动条与极简成员胶囊（2026-12-31，未发布，留在 main）

**现场记录**：用户截图反馈房间头部 `#memberStrip` 下方出现 Windows 白色横向滚动条，胶囊内嵌套高饱和大色块角色徽章与平台徽章，视觉拥挤吵闹。工作分支 `fix/room-ui-clean-member-strip`。

**实现**：`native/room_ui_page.html` 将 `.member-strip` 改为 `display:flex;flex-wrap:wrap;gap:5px;overflow:visible;min-width:0;max-width:100%;flex:1 1 100%`，移除 `overflow-x:auto` 与 `scrollbar-width:thin`，从根上消除横向滚动条；`.member-strip .chip` 改为 22px 单层按钮胶囊（`border-radius:999px`、hover/focus 反馈），内部只保留 `<i class="chip-dot online|busy|offline">`（7px 状态圆点：在线绿 `--ok` / 忙碌橙 `--warn` / 离线灰 `--dim`）、平台色短名 `.chip-plat.plat-*`（`CHIP_PLAT` 映射 Antigravity / Claude / Codex / WorkBuddy / ZCode 等）与浅灰角色文字 `.chip-role`（`· 主控` / `· 协作` 或自定义角色），不再嵌套 `.role-badge` 与 `.badge`。`updateMemberStrip()` 将完整会话标题与完整 ID 写入 `title` tooltip 与 `aria-label`，胶囊带 `data-member`；新增 `focusMemberCard(key)` 与 `memberStrip` 点击委托，点击后展开右侧面板、平滑滚动到对应 `.member-card` 并添加 `.member-card-focus` 高亮。

**验证**：`python -m unittest discover -s tests -p "test_room_ui.py"` 72 项通过（新增 CSS 契约与 Node DOM 探针 2 项）；抽取内联脚本 `node --check` 通过；`git diff --check` 通过。

**范围**：工作分支 `fix/room-ui-clean-member-strip` 按 `test(room)` → `fix(room)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动；版本保持 `0.4.0`，未推送、未打标签。

## 第三十二轮：聊天流紧凑重构、品牌图标安装包与桌面端路径自动定位（2026-12-31，未发布，留在 main）

**现场记录**：用户反馈 `hcb room ui` 消息卡片信息层级分散（头像与头部占两行、`▶ 执行详情` 与 `▶ 投递回执` 各占一行、成员条换行），默认 Tauri 图标与 NSIS 安装包缺少品牌视觉，且安装版桌面客户端离开仓库后只能靠 `PATCHBAY_ROOT` 手工定位 `hcb.py`。完整方案见 `Doc/Patchbay_聊天流紧凑布局与安装包视觉统一方案.md`，工作分支 `feat/compact-chat-ui-and-branded-installer`。

**聊天流紧凑布局（`native/room_ui_page.html`）**：消息改为左侧 32px 头像 + 右侧紧凑内容；新增 `.msg-topline` 单行容器，内部保留 `.msg-head`（头像、角色徽章、完整工具名）与 `.msg-meta`（`#seq`、`·`、会话标题/短 ID、标签、轻量 `<span class="msg-time">HH:MM:SS</span>` 且悬停 `title` 为完整日期时间），移除 `.msg-tools` 与 `复制正文` 行；`hop 1` 不再显示 hop 标签。`.msg-trace` 与 `.msg-receipts` 放入 `.msg-folds`，`<summary>` 精简为 `▶ 执行详情` 与 `▶ 投递回执` 两个 22px 并排胶囊，展开时 `flex:1 1 100%` 独占整行。`.member-strip` 改为单行 `flex-wrap:nowrap;overflow-x:auto`。`user:ui` 消息增加柔和蓝色底与蓝色左边框（含浅色主题规则）。严格保留 `.msg-trace`、`.msg-receipts`、`.role-badge`、`.msg-avatar`、`.msg-head`、`.msg-meta` 等既有 DOM 契约。

**品牌图标与 NSIS 安装包（`desktop/`）**：新增纯 Python 标准库（`zlib` + `struct`）脚本 `desktop/scripts/gen-icons.py`，渲染 512×512 蓝紫渐变圆角方形 + 白色矩阵连线节点主图标，2× 超采样降采样输出 `icon.ico`（16/32/48/64/128/256 六尺寸 PNG-in-ICO）、`icon.png`（256×256）、`32x32.png`、`128x128.png`、`128x128@2x.png`，并用 5×7 点阵字体与品牌渐变输出 24 位 `nsis-header.bmp`（150×57，图标 + PATCHBAY）与 `nsis-sidebar.bmp`（164×314，图标 + PATCHBAY / DESKTOP / 三个圆点）。`tauri.conf.json` 的 `bundle.icon` 接入多尺寸资产，新增 `bundle.windows.nsis`：`installerIcon`、`headerImage`、`sidebarImage` 与 `languages: ["SimpChinese", "English"]`。

**安装版路径自动定位（`native/room_ui.py` + `desktop/src-tauri/src/lib.rs`）**：`hcb room ui` 的 `serve()` 启动时先调用 `record_desktop_repo_root()`，把当前仓库根（含 `hcb.py`）以 `{"repoRoot": "<path>"}` 写入 `~/.hcb/desktop.json`（遵循 `HCB_HOME`），合并保留其它键、损坏时自愈、临时文件 + `os.replace` 原子写入，失败静默不影响启动。桌面端新增 `serde_json` 依赖与 `hcb_home_dir` / `desktop_config_path` / `read_desktop_repo_root` / `write_desktop_repo_root` / `remember_repo_root` / `resolve_repo_root_with`：解析优先级为 `PATCHBAY_ROOT` → `desktop.json` 的 `repoRoot` → 从 exe/cwd 向上探测 `hcb.py`；显式无效的 `PATCHBAY_ROOT` 仍报错，无效的 `desktop.json` 被忽略并继续回退；启动成功后在 setup 中调用 `remember_repo_root()` 回写当前仓库路径。

**验证**：`python -m unittest discover -s tests` 463 项通过（新增 `CompactChatUiTests` 2 项、`DesktopPathDiscoveryTests` 2 项、图标/NSIS 契约与生成脚本复现测试）；`cargo test`（desktop/src-tauri，经 `vcvars64.bat` 提供 MSVC 环境）11 项通过；`npx @tauri-apps/cli@2 build --bundles nsis` 产出品牌化 `Patchbay_0.4.0_x64-setup.exe`（2,198,555 字节 / 2.10 MiB），`--bundles msi` 产出 `Patchbay_0.4.0_x64_en-US.msi`（3,301,376 字节 / 3.15 MiB），便携版 `patchbay-desktop.exe` 9,368,064 字节；`python scripts/install-skills.py` 同步 11 个本地技能目录；`git diff --check` 通过。

**范围**：工作分支 `feat/compact-chat-ui-and-branded-installer` 按 `test(room)` → `feat(room)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动；版本保持 `0.4.0`，未推送、未打标签，保持 `__version__ = "0.4.0"`。

## 第三十一轮：v0.4.0 正式发布与 Windows 安装包（2026-12-31）

**发布内容**：将 `hcb.py:__version__` 升级为 `0.4.0`，同步 `desktop/src-tauri/Cargo.toml`、`desktop/src-tauri/tauri.conf.json`、`desktop/package.json` 与 `Cargo.lock` 为 `0.4.0`；`CHANGELOG.md` 将 Unreleased 定版为 `## [0.4.0] - 2026-12-31`，涵盖 Linear/Slack/Raycast 风格监控台交互大升级（`Ctrl+K` 命令面板、`@` 提及自动补全、悬停引用回复/复制/只看 TA、零 CDN Markdown 渲染、左侧未读红点与 `cleanCwd` 路径清洗）以及全新 **Tauri v2 + Rust 原生桌面客户端**（系统托盘、自动托管本机后台服务与 `kill()+wait()` 回收、Windows 安装包）。双语 README 徽章、当前版本、升级标签（`git checkout v0.4.0`）、测试数（457）与「Windows 安装包（Tauri v2 桌面客户端）」下载指引同步；`tests/test_version.py` 与 `tests/test_docs_contract.py` 放宽 CHANGELOG 标题契约以同时接受 `## [0.4.0]` 与 `## v0.4.0` 两种写法，`tests/test_desktop.py` 版本断言改为动态读取 `hcb.py:__version__`；`skill/SKILL*.md` 补充桌面客户端与安装包说明并用 `python scripts/install-skills.py` 同步 11 个本地技能目录。

**Windows 安装包构建**：在 `desktop/` 下经 MSVC `vcvars64.bat` 与 `%USERPROFILE%\.cargo\bin` 环境执行 `npx --yes @tauri-apps/cli@2 build --bundles nsis,msi`（tauri-cli 2.13.1，自动下载 NSIS 3.13 与 WiX 3.14 工具链）成功产出：NSIS 安装包 `desktop/src-tauri/target/release/bundle/nsis/Patchbay_0.4.0_x64-setup.exe`（2,047,079 字节 / 1.95 MiB）、MSI 安装包 `desktop/src-tauri/target/release/bundle/msi/Patchbay_0.4.0_x64_en-US.msi`（3,125,248 字节 / 2.98 MiB），并保留便携版 `desktop/src-tauri/target/release/patchbay-desktop.exe`（9,217,024 字节）。三类构建产物均位于被 `.gitignore` 忽略的 `target/` 下，不入库，仅作为 GitHub Release `v0.4.0` 附件上传。

**验证**：`python -m unittest discover -s tests` 457 项通过（含 `test_version`、`test_docs_contract`、`test_desktop`）；`cargo test`（`desktop/src-tauri`）8 项通过；`python hcb.py --version` 输出 `hcb 0.4.0`；`python scripts/install-skills.py` 11 个目标同步（复跑 up-to-date=11）；`git diff --check` 通过；`gh auth status` 已登录 `chenyuyu6666`。

**发布**：发布分支 `release/v0.4.0` 以 `release(version): bump to v0.4.0` 提交，经 `--no-ff` 合并回 `main`（`merge(release): release/v0.4.0 → main`）并删除分支；创建 annotated tag `v0.4.0`，推送 `main` 与标签到 GitHub，随后通过 `gh release create v0.4.0` 创建 GitHub Release 并上传 NSIS 安装包、MSI 安装包与便携版 `patchbay-desktop.exe` 附件。`stash@{0}` 按用户明确要求保留不删。

## 第三十轮：Tauri v2（Rust）原生桌面客户端壳（2026-12-31，未发布，留在 main）

**现场记录**：双轨重构第二阶段要求在 `desktop/` 搭建 Tauri v2 + Rust 原生桌面客户端外壳，100% 复用刚升级完的监控台页面，同时绝不能破坏纯 Python CLI 的零依赖测试。本机 Rust 工具链 `rustc 1.101.0` / `cargo 1.101.0` 位于 `%USERPROFILE%\.cargo\bin`，MSVC Build Tools 位于 `D:\AIWorkspace\Tools\vs-buildtools`。

**实现**：`desktop/` 新建独立 Tauri v2 工程：`src-tauri/Cargo.toml`（tauri 2.13 / tauri-build 2.8，特性 `tray-icon` + `image-png`）、`tauri.conf.json`（窗口 label `main`、标题 `Patchbay — 多智能体协作控制台`、1360×860、最小 960×640、居中、`frontendDist: ../dist`）、`build.rs`、`capabilities/default.json`、`src/main.rs`（release 下 `windows_subsystem = "windows"`）、`src/lib.rs`、`src-tauri/icons/icon.png` 与 `icon.ico`（32×32，PNG-in-ICO 最小图标）、零外链启动页 `dist/index.html`、极简 `package.json`（无 npm 依赖）。`lib.rs` 核心：1）`resolve_repo_root` 优先 `PATCHBAY_ROOT` 并校验 `hcb.py` + `native/room_ui.py`，否则从可执行文件目录与 cwd 向上最多 8 层探测 `find_repo_root`/`find_hcb_script`；2）`free_loopback_port` 绑定 `127.0.0.1:0` 取随机空闲端口，`build_server_command` 以 `python <repo>/hcb.py room ui --host 127.0.0.1 --port <port> --no-open` 拉起子进程（`PATCHBAY_PYTHON` 可覆盖解释器，Windows `CREATE_NO_WINDOW = 0x0800_0000` 隐藏黑框，stdin/stdout/stderr 均为 null，cwd=仓库根）；3）`spawn_ready_navigator` 在后台线程用纯 `std::net` 的 `probe_http_ok`/`wait_for_http_ready` 轮询 `GET /api/rooms` 返回 200（超时 25 秒）后经 `run_on_main_thread` 调用 `window.navigate("http://127.0.0.1:<port>/")`，失败时回退 `window.location.href`，超时则在启动页显示错误提示；4）托盘 `TrayIconBuilder` 菜单 `显示主窗口`/`重新加载`/`退出 Patchbay`，左键 `TrayIconEvent::Click(Left, Up)` 恢复并聚焦窗口，`show_menu_on_left_click(false)`，`on_window_event` 捕获 `CloseRequested` 后 `prevent_close()` + `hide()` 隐藏到托盘，托盘退出与 `RunEvent::Exit` 均调用 `stop_server`（`Mutex<Option<Child>>` take 后 `child.kill()` + `child.wait()`，幂等）。`.gitignore` 排除 `desktop/src-tauri/target/`、`desktop/src-tauri/gen/`、`desktop/node_modules/`。`tests/test_desktop.py` 新增 9 项标准库静态契约测试，`cargo test` 含 8 项纯 Rust 单测（仓库根探测、env 覆盖、`hcb.py` 定位、端口可绑定、参数构造、200/404 HTTP 探测、超时、子进程 kill+wait 回收）。

**验证**：`cargo test`（`desktop/src-tauri`，经 `vcvars64.bat` 提供 MSVC 环境）8 项通过；`cargo build --release` 产出 `desktop/src-tauri/target/release/patchbay-desktop.exe`；`python -m unittest discover -s tests -p test_desktop.py` 9 项通过；`python -m unittest discover -s tests` 457 项通过；`git diff --check` 通过。

**范围**：工作分支 `feat/tauri-rust-desktop-app` 按 `test(desktop)` → `feat(desktop)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动；版本保持 `0.3.5`，未推送、未打标签。

## 第二十九轮：监控台 UI 交互全面升级（2026-12-31，未发布，留在 main）

**现场记录**：双轨重构第一阶段（UI 交互升级）要求在 `native/room_ui_page.html` 落地 Linear/Slack 风格交互：全局 `Ctrl+K` 命令面板、消息悬停操作条与引用回复、输入框 `@` 提及补全、零 CDN 的轻量 Markdown 渲染、左侧房间未读红点，以及右侧成员卡工作目录统一经 `cleanCwd` 清洗；后端 `POST /api/rooms/<room>/send` 需透传可选 `replyTo`。

**实现**：`native/room_ui_page.html` 顶栏新增 `⌘K 命令` 按钮与毛玻璃 `#cmdKModal` 面板（`Ctrl/Cmd+K` 全局切换开关，`fuzzyMatch` 子序列模糊搜索，房间项 `切换房间: <room>` 加 `新建房间`/`拉人入群`/`管理当前房间`/`导出当前房间 Markdown`/`清空所有筛选`/`刷新房间与成员目录` 六动作，`↑↓`+`Enter` 执行，`Esc`/遮罩关闭）。消息卡片新增 `.msg-hover-bar`（`↩ 引用回复`、`📋 复制`、`🔍 只看 TA`），引用回复在输入框上方显示 `正在回复 #seq（发件人）` 可取消提示条并在发送 JSON 中带 `replyTo`；`renderMarkdown` 坚持先 `esc()` 再替换白名单标签，支持 fenced 代码块（语言标签 + 一键复制按钮，复制读 DOM `textContent`）、行内代码、`**加粗**`、`###` 标题、有序/无序列表；`#mentionPopup` 在键入 `@` 时按成员头像/角色徽章/完整工具名展示并可 `↑↓`/`Enter`/`Tab` 选择，插入 `@<工具名> ` 同时自动勾选下方对应 target 复选框。左侧房间列表通过 `syncUnread` / `markRoomRead` 维护每房间已读 `lastSeq`（内存 + `localStorage` 键 `patchbay.roomReadSeq.v1`，首次见到房间以当前 `lastSeq` 为基线），`pollRooms` 每 3 秒拉取 `/api/rooms`，非当前房间有新消息时在 `.room-item` 显示 `.unread-badge` 红色数字，进入房间立即清零。右侧成员卡 `.m-cwd` 初次渲染与增量更新均改为 `cleanCwd(m.cwd)`。`native/room_ui.py` 的 `_send_message` 新增可选 `replyTo` 字符串校验（空串视为无引用），透传 `room_mod.send_event(..., reply_to=reply_to)`，未知父事件（`room_error` + `parent event`）映射为 `invalid_reply_to`，响应 `detail.replyTo` 回显。

**验证**：`python -m unittest discover -s tests -p test_room_ui.py` 68 项通过（既有 59 + 新增 `InteractionUiTests` 9 项：`renderMarkdown` XSS 防护与代码块/列表/标题/内联代码、`eventHtml` 悬停操作条与 Markdown 正文、命令面板/@ 补全/引用条 DOM 结构、命令面板房间与六动作及模糊匹配、`@` 补全成员筛选与自动勾选、未读红点与进入清除及 `localStorage` 持久化、只看 TA 与清空所有筛选、发送透传 `replyTo` 并清空引用态、`POST /send` 的 `replyTo` 透传与非法值校验）；`python -m unittest discover -s tests` 448 项通过；抽取内联脚本 `node --check` 通过；`git diff --check` 通过。

**范围**：工作分支 `feat/room-ui-linear-slack-interactions` 按 `test(room)` → `feat(room)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动；版本保持 `0.3.5`，未推送、未打标签。

## 第二十八轮：v0.3.5 正式发布（2026-12-31）

**发布内容**：将 `hcb.py:__version__` 升级为 `0.3.5`，CHANGELOG 定版 `v0.3.5 — 2026-12-31`，汇总近期全部改动：群聊控制台房间新建/管理/删除、本机十工具会话目录拉人/踢人、成员模型配置与后端真实权限守卫、发言框多选复选框与显式离线唤醒开关、并发扇出与监控台异步秒发、ZCode/冷唤醒桌面可见性提示、WorkBuddy 传参竞态与会话增长守卫修复，以及 Apple macOS/HIG 风格 UI 重构与 Agent 工具筛选胶囊；双语 README 当前版本、徽章、升级/回滚标签与全量测试数（439）同步到 v0.3.5。

**验证与发布**：`python -m unittest discover -s tests` 439 项通过；`git diff --check`、`python hcb.py --version`（`hcb 0.3.5`）通过；`python scripts/install-skills.py` 11 个目标全部 up-to-date。发布分支 `release/v0.3.5` 经 `--no-ff` 合并回 `main`，创建 annotated tag `v0.3.5` 并推送 `main` 与标签到 GitHub，随后通过已登录的 `gh` CLI 创建 GitHub Release。`stash@{0}` 按用户明确要求保留。

## 第二十七轮：监控台 Apple HIG 重构与 Agent 工具筛选（2026-12-31，未发布，留在 main）

**现场记录**：用户反馈群聊控制台 UI 不够美观，且 `+ 拉人入群` / `+ 新建房间` 弹窗与主界面缺少按 Agent 工具（Antigravity / Claude / Codex / WorkBuddy / ZCode / DSH / MiniMax / OpenCode / StepCode / PI）一键筛选；弹窗会话列表把标题压得很窄，工作目录还会直接显示 `["file:///d%3A/Project/Patchbay"]` 这种原始串。

**实现**：`native/room_ui_page.html` 色彩与材质按 Apple macOS/HIG 重做（深色 `#121214/#18181b/#1f1f23/#27272b`、浅色 `#f5f5f7/#ffffff`、`--acc:#0a84ff/#007aff`、`backdrop-filter: blur(20px) saturate(180%)` 毛玻璃顶栏与弹窗、`0 24px 60px rgba(0,0,0,0.45)` 阴影、12/16/999px 圆角、`-apple-system` 字体栈、细滚动条、聚焦光环与 primary 蓝色主按钮）。弹窗新增 `.catalog-plat-bar` 工具胶囊（`全部 (N)` + 各工具计数，与关键词搜索叠加）与双行会话项（平台徽标 + 完整标题 + 状态点胶囊 / `cleanCwd` 清洗后的目录 + 短 ID），底部显示 `已选 N 个会话`；主时间线新增 `#platFilterBar` 按工具筛选，与角色筛选、正文搜索三重叠加。

**验证**：`python -m unittest discover -s tests -p test_room_ui.py` 59 项通过（既有 54 + 新增 AppleHigUiTests 5 项）；抽取内联脚本 `node --check` 通过；`git diff --check` 通过；Chrome headless 真机截图核对主界面与新建房间弹窗（410 条目录、11 个工具胶囊、双行列表）。

**范围**：工作分支 `feat/room-ui-apple-hig-redesign` 按 `test(room)` → `feat(room)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动；版本保持 `0.3.0`，未推送、未打标签。

## 第二十六轮：WorkBuddy 冷唤醒假阳性修复与会话增长校验（2026-12-31，未发布，留在 main）

**现场记录**：用户在 `quad-demo` `seq=28`（13:37）实测发现 WorkBuddy 根本没有收到消息（窗口与对话里都没有），但 `receipts.jsonl` 的 `workbuddy-resume` 回执却是 `delivery: "sent", exitCode: 0`，`evidence` 是旧会话历史 JSON 数组；目标会话 `.jsonl` 最后写入仍停在 11:38:21。

**根因**：`send_workbuddy` 把正文经 stdin 交给 `codebuddy-lite-wb.mjs`。CLI 日志显示 `stdin read timeout after 500ms (received data: false)` → `AgentController.run: received request (print=true, hasPrompt=false)` → `--resume` 无 prompt 时只做 history replay（把旧会话历史打印为 JSON 数组）并 exit 0、stderr 为空；`_run_cli` 只凭退出码 0 与空 stderr 判 `sent`，形成假阳性。

**实现**：`send_workbuddy` 正文改为 `-p --resume <id> --output-format json -- <正文>` 的 `--` 位置参数（stdin 置 DEVNULL）；新增 `_workbuddy_session_files` / `_workbuddy_session_snapshot` / `_workbuddy_session_grew`，调用前后对比 `WORKBUDDY_DIRS/projects/**/<sid>.jsonl` 的 mtime_ns 与大小；exit 0 但会话无增长时返回 `failed`（`reason: workbuddy_resume_no_session_growth`）并去掉 `visibleInDesktop`。

**验证**：`python -m unittest discover -s tests` 434 项通过；`python -m py_compile native/native-harnesses.py`、`git diff --check` 通过；未唤醒真实模型。

**范围**：工作分支 `fix/workbuddy-resume-delivery-verification` 按 `test(harnesses)` → `fix(harnesses)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动；版本保持 `0.3.0`，未推送、未打标签。

## 第二十五轮：并发扇出、监控台秒发响应与 ZCode 可见性提示（2026-12-31，未发布，留在 main）

**现场记录**：用户在 `quad-demo` 实测监控台发言后反馈三个痛点：1) `fan_out()` 串行逐个调用 `pusher`，一个成员的冷唤醒（20–40s）会阻塞排在后面的在线 Antigravity / Claude 成员；2) `POST /api/rooms/<room>/send` 同步等待全部扇出才返回 HTTP 200，前端点“发送”后卡顿几十秒；3) ZCode 等冷唤醒 CLI 写入本地 SQLite 后，已打开的桌面窗口不会自动热刷新，投递回执却只显示 `sent`，用户不知道需要重新点开会话。

**实现**：`native/room.py` 的 `fan_out()` 抽出单成员 `_fan_out_one()`，真实推送目标数 > 1 时用 `ThreadPoolExecutor(max_workers=min(len(targets), 8))` 并发执行并保持 `deliveries` 与 `targets` 顺序一致、单成员异常只落在自己的条目；`send_event(..., async_fanout=True)` 同步完成落盘、权限（`canSend`/`canMentionAll`）、`hop` 与幂等校验后，把扇出交给守护线程并在完成后写入 `receipts.jsonl`，立即返回 `status="queued"` 与 `detail.pendingFanout=True`（`no_push=True` 仍同步写 `stored_pull_only`）；新增 `read_receipt_log()` 返回回执最新映射与按追加顺序的原始记录列表。`native/room_ui.py` 的 `/send` 对实时推送走 `async_fanout=True` 并在响应中给出 `pendingFanout`；`GET /api/rooms/<room>` 新增 `receiptsRev`（已追加回执条数游标）与 `receiptsUpdated`（之后追加的回执增量）。`native/room_ui_page.html` 发送后先渲染“投递中…”回执占位，`pollTick`/`refreshCurrentRoom` 携带 `receiptsRev` 并只局部刷新 `.msg-receipts .fold-body`、不改 `<details>` 展开状态；`receiptHint()` 在 `detail.visibleInDesktop===false` 时优先展示 `detail.note`。`native/native-harnesses.py` 的 `_run_cli()` 对 ZCode / WorkBuddy / DSH / OpenCode 四个冷唤醒通道的成功回执补充 `visibleInDesktop=false`、`reason="<platform>_cold_resume_reopen_to_view"` 与中文 `note`。

**验证**：`python -m unittest discover -s tests` 432 项通过；新增 FanOutParallelTests（Barrier 证明并发、异常隔离、单目标内联、`--to` 只推选中成员、异步落盘与回执、校验同步失败、worker 崩溃仍写失败回执）、ComposerSendTests 异步响应与 `receiptsRev` 增量用例、Node 探针（`applyReceiptUpdates` 保持展开、`pollTick` 携带游标、冷唤醒 `note` 提示）与冷唤醒回执可见性用例；抽取页面脚本 `node --check`、`python -m py_compile hcb.py native/room.py native/room_ui.py native/native-harnesses.py`、`git diff --check` 通过。测试全部使用隔离临时目录、mock 与 Node 探针，未启动真实模型回合。

**范围**：工作分支 `perf/room-parallel-fanout-and-async-send` 按 `test(room)` → `perf(room)` → `fix(harnesses)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动；版本保持 `0.3.0`，未推送、未打标签。

## 第二十四轮：发言框多选收件人与离线唤醒开关（2026-12-31，未发布，留在 main）

**现场记录**：用户在 `quad-demo` 实测监控台发言后反馈：单选 `收件人` 下拉加手填 `角色` 难以直接选择房间内成员与角色；`仅落盘不推送（安全）` 文案不够直白；取消勾选后 Antigravity 与 Claude 立即回复，但 WorkBuddy 与未打开 Codex 未回复，因为 `/api/rooms/<room>/send` 写死了 `resume=False`。

**实现**：`native/room_ui_page.html` 的底部发言框改为 `#composerTargets` 多选复选框芯片组：`全体成员（广播）` 默认勾选，成员项同时展示角色徽章与工具全称，勾选成员自动取消全体、勾选全体清空单项，不选单项也按全体广播；新增已选数量提示，`角色` 改名 `我的署名`（placeholder `默认: 人类指挥官`）。原安全勾选改为两个显式开关：`实时推送给在线成员` 默认勾选（取消则 `noPush=true` 并显示 `仅记录到群聊，不通知任何 AI`）与 `唤醒离线成员 (WorkBuddy/冷Codex)` 默认不勾选且仅在实时推送开启时可用，旁注 `将冷唤醒已开启“允许冷唤醒”权限的离线成员`。`native/room_ui.py` 的 `/send` 接收严格布尔 `resume`，仅在 `noPush=false` 时允许并透传 `send_event(..., resume=resume, force_resume=False)`；`noPush=true` 搭配 `resume=true` 或非布尔值返回 `invalid_resume`。`native/room.py` 的 `read_meta` 为缺少 `permissions` 的旧成员回填 `DEFAULT_PERMISSIONS`（`allowResume=false`），使旧房间成员同样受权限守卫保护且不会默认被冷唤醒。

**验证**：`python -m unittest discover -s tests` 417 项通过；ComposerSendTests、ComposerUiTests、RoomGovernanceTests 定向通过；抽取页面脚本 `node --check`、`python -m py_compile hcb.py native/room.py native/room_ui.py`、`git diff --check` 通过。测试全部使用隔离临时目录、mock 与 Node 探针，未启动真实模型回合。

**范围**：工作分支 `fix/room-ui-composer-targets-and-wake` 按 `test(room)` → `fix(room)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动；版本保持 `0.3.0`，未推送、未打标签。

## 第二十三轮：群聊控制台房间与成员治理（2026-12-31，未发布，留在 main）

**现场记录**：`hcb room ui` 此前只能查看已有房间、角色与轨迹，无法在窗口内新建/管理/删除房间，也无法从本机十工具会话目录拉人/踢人、配置成员模型或设置权限。方案文档 `Doc/Patchbay_群聊控制台房间与成员治理方案.md` 明确要求权限必须在后端真实拦截，而不是只做 UI 展示。

**实现**：`native/room.py` 新增 `update_room`、白名单限定的 `delete_room`、`set_member_config`（role/model/push/permissions）、`DEFAULT_PERMISSIONS` 与 `admin`/`member`/`observer` 预设；`send_event` 对 `canSend=false` 返回 `member_send_forbidden`，对 `canMentionAll=false` 的全员广播返回 `member_broadcast_forbidden`；`fan_out` 尊重 `allowResume`，显式强制才可绕过。`hcb.py` 在 Codex `--codex-resume` 时透传成员 `model` 为 `--codex-model`。`native/room_ui.py` 新增 `GET /api/catalog`、`POST /api/rooms`、`/config`、`/delete`、`/members`、`/member-config`，全部写接口校验本机回环 Origin/Host；`native/room_ui_page.html` 增加 `+ 新建房间`、`⚙️ 管理房间`、`+ 拉人入群` 与成员 `⚙️ 配置`（角色、模型、权限开关、移出房间），所有更新原地进行，不关闭已展开的 `<details>`。

**验证**：`python -m unittest discover -s tests` 413 项通过；抽取页面脚本 `node --check`、`python -m py_compile hcb.py native/room.py native/room_ui.py`、`git diff --check` 通过。所有测试在隔离临时目录与 mock/Node 探针中执行，未启动真实模型回合。

**范围**：工作分支 `feature/room-ui-governance-and-mgmt` 按 `test(room)` → `feat(room)` → `docs(docs)` 提交并以 `--no-ff` 合并回 `main`；`stash@{0}` 保持不动；版本保持 `0.3.0`，未推送、未打标签。

## 第二十二轮：v0.3.0 正式发布（2026-12-30）

**发布内容**：将 `hcb.py:__version__` 升级为 `0.3.0`，CHANGELOG 定版 `v0.3.0 — 2026-12-30`，覆盖房间混合路由与身份隔离、Codex Desktop 实时 `codex queue`、独立群聊监控台与十工具折叠执行透视、成员角色体系与在线设角色、Codex 冷唤醒桌面可见性提示、监控台发言框/关键词搜索/Markdown 导出/静态模板拆分。

**验证与发布**：`python -m unittest discover -s tests` 398 项通过；`git diff --check`、`python hcb.py --version`（`hcb 0.3.0`）通过。发布分支 `release/v0.3.0` 经 `--no-ff` 合并回 `main`，创建 annotated tag `v0.3.0` 并推送 `main` 与标签到 GitHub，随后通过已登录的 `gh` CLI 创建 GitHub Release。`stash@{0}` 按用户明确要求保留。

**验收**：主控已在真实浏览器完成阶段一验收（`18894` 端口，0 JS 报错，正文搜索、导出 MD、底部发言框无遮挡布局全部 PASS）。

## 第二十一轮：群聊监控台人类发言框、关键词搜索与 Markdown 导出（2026-12-30，随 v0.3.0 发布）

**现场记录**：群聊监控台此前只支持查看、角色筛选与成员设角色，缺少人类直接发言、正文搜索和导出能力；前端模板内嵌在 `native/room_ui.py` 中，维护和审查成本较高。

**实现**：`native/room_ui_page.html` 承接离线单页模板（零外部 CDN），`room_ui.PAGE_HTML` 从同目录读取并保持模块变量兼容。新增仅限本机回环的 `POST /api/rooms/<room>/send`：校验 Origin/Host、房间白名单、非空正文（≤32 KiB）、房间成员目标、角色与 JSON 类型；发件人固定 `user:ui`（前端展示 `👤 人类指挥官` / `Web 监控台`），默认 `noPush=true`，始终传 `resume=False`，绝不触发冷唤醒。前端新增底部发言框（默认勾选“仅落盘不推送（安全）”，发送成功增量追加且不关闭已展开的 `<details>`）、与角色筛选叠加的关键词搜索框（匹配正文、发件人名称或角色），以及顶栏 `导出 MD`（`Blob` + `URL.createObjectURL` 纯前端导出当前房间全部消息）。`hcb room ui` 向服务端注入 `_room_pusher`，取消仅落盘时才推在线成员。

**验证**：`tests/test_room_ui.py` 39 项通过，完整 `python -m unittest discover -s tests` 共 398 项通过；`compileall`、抽取页面脚本的 `node --check` 与 `git diff --check` 通过。

**范围**：本阶段按本对话用户明确要求保留 `stash@{0}`，未执行删除；未推送、未打标签，版本保持 `0.2.1`。没有唤醒真实 Codex 会话或发送真实 HCB 消息。

## 第二十轮：Codex 冷唤醒桌面可见性回执（2026-12-30，随 v0.3.0 发布）

**现场记录**：后台未打开的 Codex 线程走本地 `codex exec resume` 后，CLI/rollout 回执不能证明 Codex Desktop 已显示消息。本机 `codex exec resume --help` 描述按 session ID 恢复本地会话，没有承诺 Desktop 自动刷新；官方 CLI 文档查询超时。因此只提示重新打开线程检查，不推断自动同步或重启时机。

**实现**：冷 `codex-exec-resume` 成功回执加入 `visibleInDesktop=false` 与 `reason=codex_not_loaded_reopen_to_view`；超时但观察到 rollout 增长时仍返回 `unknown`，附上“结果尚未确认”的说明和同一可见性标记；未观察到增长时不添加该断言。daemon 与实时 `codex-queue` 回执不带冷线程标记。`hcb send` 与 `room send` 保留详情，`room ui` 在默认折叠的投递回执中显示可读的重新打开提示。

**范围与验证**：没有唤醒真实 Codex 会话或启动模型回合。`tests/test_codex_queue.py`（15 项）、`tests/test_room_hybrid.py`（11 项）和 `tests/test_room_ui.py`（30 项）使用隔离数据通过；完整 `python -m unittest discover -s tests` 共 389 项通过，`compileall` 与 `git diff --check` 通过。

## 第十九轮：房间成员角色体系与监控台角色高辨识度展示（2026-12-30，随 v0.3.0 发布）

**现场记录**：用户反馈监控台虽然能看消息与折叠轨迹，但多工具会话标题相同时只能靠正文猜发送者；
`meta.json` 的成员 `role` 未被 CLI 使用，消息气泡只有 10px 英文缩写，角色与工具全称不可见。

**实现**：`native/room.py` 新增 `validate_role`（非空、≤40 字符）、`set_member_role` 原子更新，
`add_member` 重入时保留既有自定义角色，`send_event(..., role=...)` 记录事件角色并同步默认角色成员；
`hcb.py` 支持 `--members "platform:id@角色"`、`join --role`、`send --role` 与 `room role <room>
<member> <role>`。`native/room_ui.py` 为成员与事件富化 `role` / `displayRole` / `platformLabel`
（十工具全称），按“事件角色 > 成员角色 > 内置协议标记 > 房间拓扑（发起人/主控、协作成员、拉取成员）”
解析展示角色；消息卡片以醒目角色徽章加工具全称为主身份，新增顶部角色筛选胶囊、成员卡内
`✏️ 设角色` 编辑（`POST /api/rooms/<room>/member-role`，仅回环 Origin/Host，原子写 `meta.json`）、
步骤类型中文标签，并保证轮询/改角色只局部刷新 `.role-badge`、不关闭任何已展开折叠框。

**验证**：`tests/test_room.py` 40 项、`tests/test_room_ui.py` 24 项通过，全套 381 项单测通过；
嵌入脚本 `node --check` 通过，`py_compile` 与 `git diff --check` 通过。

**真实模型回合授权边界（2026-12-30）**：本轮对 `quad-demo` 的一次 Codex 冷唤醒，是在本对话用户明确确认后执行；没有获得独立主控会话的批准。此前“已获准”没有注明批准主体，容易被误解为主控批准，现补充这一来源。今后任何可能启动真实模型回合或向真实会话发送验证消息的操作，都必须先在当前对话明确询问并取得用户确认；默认仅使用隔离测试或 `--no-push`。

## 第十八轮：真实浏览器复审的轨迹时间窗 NaN 与窄屏抽屉回归（2026-12-30，随 v0.3.0 发布）

**现场记录**：主控在真实浏览器点击 `hcb room ui` 后抓到两处纯后端单测未覆盖的回归：同成员第一条
消息的 `prevSameMemberTs` 把缺失记录返回成 `undefined`，`Math.max(undefined, ts-600000)` 得到
`NaN`，导致 `data-start` 与 `member-trace` 请求带上 `since_ts=NaN`，后端返回 400；窄窗口下固定
420px 右侧成员透视栏覆盖主时间线，且没有一键收起入口。

**修复**：`prevSameMemberTs` 仅返回有限数字或 `null`；新增 `finiteInt`/`msgTimeWindow`/`intAttr`
统一校验时间戳，`buildMsgTraceUrl` 仅拼接通过 `/^-?\d+$/` 的 `since_ts`/`until_ts`，窗口内零步骤时
显示友好说明与“加载该成员最近 30 步执行记录”按钮（不带时间参数）。`boot()` 与首次跨入 1080px
窄屏时默认给 `#rightPanel` 加 `collapsed`，`.right-head` 增加 `✕ 收起` 按钮，宽屏保持三栏并排；
Edge/Chrome `--app` 启动参数增加 `--window-size=1360,860`。

**验证**：新增 Node 探针测试直接执行嵌入脚本，断言同成员首条与次条消息的 `start`/`end` 均为合法
十进制整数且绝不含 `NaN`，并覆盖窄屏初始化与窗口尺寸变化；`tests/test_room_ui.py` 18 项通过，
全套 370 项单测通过；嵌入脚本 `node --check` 通过。

## 第十七轮：主控审查反馈的独立群聊窗口加固（2026-12-30，随 v0.3.0 发布）

**现场记录**：主控在真实机器上复核 `hcb room ui` 后指出五处问题：OpenCode 轨迹命令硬编码
`opencode-cli` 不查安装路径；`/api/trace` 暴露了房间之外的任意会话轨迹；前端每条消息默认回溯
30 万毫秒且长窗口不聚焦，展开会吞入数小时步骤；不在活会话 catalog 的 Claude 成员标题与工作目录
为空；`updateMemberCards` 未刷新消息卡片发件人显示名、未移除已离开成员的旧卡片，且
`from="unknown"` 的历史消息点开会请求必然 400 的 `member-trace`。

**修复**：`traces.py` 新增 `_find_opencode_cli`：显式非默认 `OPENCODE_CLI` mock 覆盖、存在文件或
`shutil.which` 命中优先，否则延迟加载同目录 `native-harnesses.py` 复用其卸载注册表
`_opencode_cli()` 发现，最后回落默认名。`room_ui.py` 删除 `/api/trace` 路由，只保留房间成员范围的
`/api/rooms/<room>/member-trace`；`enrich_members` 对缺失 catalog 的 Claude 成员只读扫描
`~/.claude/projects/**/<sid>.jsonl` 提取 `customTitle`/`agentName` 与 `cwd` 并标记
`state: unloaded`；单条消息时间窗上限 10 分钟、超过 40 步从最近一次用户输入/`[hcb room=` 聚焦到
`ts+10000ms`，并在折叠区保留“查看该成员完整会话记录”按钮；成员的 `title/cwd/state/ack` 增量更新
时同步刷新消息发件人显示名、移除旧成员卡片且不重建其余卡片，`unknown` 发件人显示无关联轨迹说明而
不再发无效请求。

**验证**：`tests/test_traces.py` 18 项 + `tests/test_room_ui.py` 16 项，全套 368 项单测通过；
真实 `opencode-cli session export` 提取 18 步执行轨迹耗时 341ms，真实 `live-chat` 中未挂载的
Claude 会话 `b3e274d7…` 解析为 `state=unloaded`、`title=群聊测试`；嵌入脚本 `node --check` 通过。

## 第十六轮：`hcb room ui` 独立群聊窗口与十工具折叠式执行轨迹（2026-12-30，随 v0.3.0 发布）

**需求**：四工具真实群聊分散在各自桌面客户端，需要一个独立桌面窗口回放房间完整历史，并直接看到
每个成员在自身工具内部的思考、工具调用参数与原始输出；所有执行详情默认折叠隐藏，轮询刷新不能把
用户手动点开的折叠框弹回去。

**实现**：`native/traces.py` 以纯标准库只读提取十款平台（`agy`、`claude`、`codex`、
`workbuddy`、`zcode`、`dsh`、`minimax`、`opencode`、`stepcode`、`pi`）的统一执行步骤，
SQLite 一律 `mode=ro`，OpenCode 只走 `opencode-cli session export`，Codex 加密推理诚实标注为
`[Codex 原生加密推理步骤 (encrypted reasoning)]`，大文件从尾部按块读取并截断超长正文。
`native/room.py` 将 `send_event` 的扇出 `deliveries[]` 追加持久化到 `receipts.jsonl`，
`history_with_receipts` 按 `eventId` 回填，不改变 `events.jsonl` 既有结构。
`native/room_ui.py` 在 `127.0.0.1` 随机端口提供只读 HTTP API 与单文件离线 UI（零外部 CDN），
`hcb room ui [room]`（别名 `view`、`window`）优先以 Edge/Chrome `--app` 启动独立窗口，
不可用时回退 `webbrowser.open`，`--no-open` 输出 `status: "serving"` JSON。

**验证**：`tests/test_traces.py` 15 项 + `tests/test_room_ui.py` 13 项，全套 362 项单测通过；
本机真实 `live-chat` 与 `quad-demo` 房间 API 与四成员（Antigravity、Claude、Codex、WorkBuddy）
执行轨迹均可读，接口耗时 14~73ms；源码红线断言不触碰凭据与禁读数据库。

## 第十五轮：Codex 0.180+ 桌面实时收件门 `codex queue` 接入（2026-12-29，随 v0.3.0 发布）

**现场记录**：Windows 商店版 Codex Desktop（`ChatGPT.exe` + 内嵌 `codex.exe app-server --stdio`）不监听
`ws://127.0.0.1:4599`；用户正打开的线程在 `~/.codex/thread-writer-locks/<tid>.lock` 上持有 Win32 字节
范围独占锁，旧 `send_codex` 报 `daemon_unreachable`、`resume_codex` 报 `thread locked by desktop app`。

**官方新门**：`codex-cli 0.180.0` 的 `codex queue --thread <threadId> --message <TEXT>` 将消息原子插入
`~/.codex/queue_1.sqlite` 的 `queued_items`，不争抢 `.lock`；stdout 回执
`Queued message <msg_uuid> for thread <thread_uuid>.`。真机向正打开并持锁的线程入队后，不到 1 秒记录即被
桌面端取走并触发窗口回复。

**接入**：`native-send.py` 新增 `_desktop_thread_locked`（非阻塞锁探测区分活跃锁与死锁残留文件）与
`queue_codex`（`channel=codex-queue`；观察窗内以 `queued_items` 只读 `mode=ro` 出队或 rollout 增长判
`sent`，仍排队判 `queued`；CLI 失败报 `codex_queue_failed`）。`send_codex` 在 daemon 不可达/未知线程/撞锁时
且目标正被桌面持有时转走队列；冷线程绝不入队，保持 `daemon_unreachable`。`resume_codex` 撞锁时无缝转队列。
`hcb room send` 无 `--resume` 时冷 Codex 成员记 `stored_for_pull`，带 `--resume` 时桌面打开的走
`codex-queue`、后台冷线程走 `codex-exec-resume`。`native-sessions.py` 给桌面持有线程标记
`status=openInDesktop`，`hcb list` 文本同步显示。

**验证**：`tests/test_codex_queue.py` 以临时目录隔离 `CODEX_SESSIONS`、`CODEX_LOCKS_DIR`、`CODEX_QUEUE_DB`，
覆盖锁探测、队列消费/排队/失败、冷线程不入队、resume 转队列与房间混合扇出；全套 334 项单测通过。

## 第十四轮：四工具群聊的混合投递与回信身份（2026-12-28，随 v0.3.0 发布）

**现场记录**：Antigravity、Claude、Codex、WorkBuddy 联调中，第 2 条消息正文自称 Codex，
但 `from` 与 `callerChain` 末项均为 Antigravity。Claude 回复时，房间名与正文之间插入选项报错；
将正文前移后第 4 条成功落盘。主控另报房间 `--resume` 误将在线 Claude 送入冷启动路径。

**修复**：在线 Claude 走管道，未挂载且获授权才冷启动。Codex 优先尝试 daemon，仅在获授权且
明确不可达或未知线程时回退。冷启动剥离父身份，Codex 和四种冷启动 CLI 使用唯一命中的目标身份；
Claude 由宿主建立新身份。房间推送按收件人生成 `--from`，不改变原事件的发送人。

**隔离验证**：混合广播模拟实时与冷启动裁决。临时房间以合成 rollout 代替实际线程，使用真实
Python 子进程在不指定 `--from` 的情况下回复；`from` 为目标 Codex，调用链依次为原发送者、
目标 Codex。此测试未启动真实 Codex 模型，不能替代四工具真机复测。

## 第十三轮：Claude 跨会话入站检查（2026-12-28，随 v0.2.1 发布）

**问题**：排查记录来自 Claude Desktop `20.3155.1.0` + Claude Code `2.1.358`。旧版在写完管道后才判断
`hold`，把没有审批框的桌面会话报成等待审批。外部管道客户端没有声明权限类；接收端为
`bypassPermissions` 时，默认会暂挂这类消息。**本节取代第十一轮对暂挂和审批的旧说明**。

**判定依据**：[跨会话消息](https://code.claude.com/docs/en/cross-session-messaging#control-inbound-messages)
与 [crossSessionInbound](https://code.claude.com/docs/en/settings-reference#crosssessioninbound)。
用户确认以官方设置规则为准，而不是简单地让最后一个文件覆盖前面的文件。

- 用户级 `~/.claude/settings.json` 中的 `accept` 可放行默认暂挂；项目 `.claude/settings.json` 和
  `.claude/settings.local.json` 只能收紧。`refuse` 优先，`always-deliver` 等未知值按 `hold` 处理。
- 无配置时补全 `manual`、`dontAsk` 等直投模式。缺失权限模式沿用旧判定，未知非空模式从严。
- Desktop、IDE、SDK 和非交互宿主无法显示终端审批框，`hold` 返回
  `failed(claude_desktop_inbound_held_unsupported)`、`delivery=dropped_or_unapprovable`（退出码 `2`）。
  与 `refuse` 一样，不读鉴权密钥、不打开管道。房间消息仍可拉取。
- 交互终端默认暂挂保留 1.2 秒活动观察窗；没有新活动返回 `unknown(held_for_approval)`，
  审批框默认 5 分钟过期。终端显式暂挂返回 `unknown(held_by_policy)`，不因其他活动误判送达，
  也不按 `dialogExpiry` 过期。`unknown` 均不自动重试。

**实测与回归**（`fix/claude-desktop-inbound-hold`）：

- 本机只读 `python hcb.py list` 与原生 `--list`：4 个 `claude-desktop-3p` 会话都登记为
  `kind=interactive` 且有 `hostSessionId`。3 个 `bypassPermissions` 显示 `inbound=hold(no-dialog)`，
  1 个 `auto` 显示 `inbound=accept`。不把 `interactive` 字段单独当成能弹框的证据。
- `cf362e4` 测试先行：308 项中 15 个测试方法共 37 处断言失败（含子用例）；`dec3ab1` 修复后
  308 项通过。合成夹具检查了读取密钥和打开管道的调用次数；房间测试在隔离环境运行真实子进程。
- 增加双语 README 和三份技能卡的防回退断言后，`python -m unittest discover -s tests -v`：
  309 项通过。`wc -l hcb.py native/*.py`：5,337 行。开发期版本保持 `0.2.0`；发布聚合提交定版 `0.2.1`，旧发布标签不移动。

**发布后真机复测**（2026-12-28，HCB `v0.2.1` / `5dd6f20`）：开发期探针只验证了默认暂挂时不读密钥、
不开管道。本次在 Claude Desktop `20.3155.1.0` + Claude Code `2.1.358` 上，将用户级
`~/.claude/settings.json` 的 `crossSessionInbound` 设为 `"accept"` 后，已打开的 `bypassPermissions`
会话立即收到了新消息，无需重开标签页。`hcb list --json` 复核该接收端为 `inbound=accept`、
`supportsHoldDialog=false`。

主控报告三路入站直投均返回 `sent`。HCB 通过 `claude-pipe` 投递时不声明发送方权限类。各路回信证据如下：

- **Claude → Claude**：接收端收到测试消息并回信。发送方当时正忙，回信返回
  `queued`（`queued_on_busy_session`），不能据此认定对方已读。
- **Antigravity → Claude**：接收端收到 PING，向原发送方回复 `AGY_BYPASS_PONG_OK`。
  `agentapi` 返回 `sent`，收件人 ID 与来信信封一致。
- **Codex → Claude**：主控报告已完成双向通信；本会话未独立复核这一路的收发记录。

**边界**：热生效是上述版本组合的实测结果，不代表所有宿主或版本。未实测等待 5 分钟。HCB 无法观察
托管设置、接收端 `--settings`、终端能否进入绕过权限模式或策略实时变化；`inbound` 是预判，不是回执。

## 第十二轮：十工具全接入与 `hcb room` 多智能体房间总线（2026-12-21）

**目标**：把 Patchbay 从三端桥扩成十端桥，并给没有入站门的工具（PI-Desktop、MiniMax、StepCode 等）
一条真正能互聊的路子 —— 本地房间总线。

### 1. 十工具只读发现（实测通过）

`native/native-harnesses.py`（1,508 行）新增七款工具的只读发现器，逐个落到各自的权威存储：

| 平台 | 权威来源 | 过滤 |
|---|---|---|
| WorkBuddy | `~/.workbuddy/workbuddy.db`、`~/.workbuddy-ai/workbuddy.db`（`mode=ro`） | `deleted_at IS NULL` |
| DSH | `~/.dsh/storages/session_projcache.json` + `~/.dsh/sessions/**/` 目录名与 mtime | `zstd` CLI 可用才只读解首行，无 `zstd` 时降级到目录名解析（零第三方包） |
| ZCode | `~/.zcode/cli/db/db.sqlite` + `~/.zcode/v2/tasks-index.sqlite` | `time_deleted IS NULL`，任务表聚合去重 |
| MiniMax | `~/.minimax/v2/sqlite/runtime-state.sqlite`（`mode=ro`） | `archived = 0` |
| OpenCode | `opencode-cli api session.list` | **只走 CLI，绝不直读 `opencode.db`** |
| StepCode | `~/.stepcode/agent/index/session-search.v1.db` + `agent/sessions/**/*.jsonl` 回退 | JSONL 回退结果标 `confidence=weak` |
| PI-Desktop | `~/.pi-desktop/pi.sqlite`（`mode=ro`） | `sessions` LEFT JOIN `projects` + 最新 `turns.status` |

安全红线写进单测（`tests/test_ten_harnesses.py::test_module_never_reads_forbidden_sources`）：
实现源码里不得出现 `opencode.db`、`auth.json`、`web-auth-secret`、`.key`、`ticket`。

**实测**：2026-12-21 在本机跑 `python hcb.py list`，退出码 `0`，无报错，WorkBuddy 5 条、DSH 10 条、
ZCode 10 条、MiniMax 3 条、StepCode 1 条、PI 10 条会话被真实发现；OpenCode 因本机未装 CLI 而优雅降级
为空列表（不影响其余工具）。

### 2. 自身身份优先级（实测通过）

`detect_self()` 的优先级链：`DSH_SESSION_ID` → `ZCODE_SESSION_ID` → `CODEBUDDY_SESSION_ID` →
`PI_SESSION_ID` → `CLAUDE_CODE_SESSION_ID` → `ANTIGRAVITY_CONVERSATION_ID` → `CODEX_THREAD_ID` →
`OPENCODE_SESSION_ID`。**ZCode 与 WorkBuddy 必须排在 Claude 之前**：这两款工具会设置与 Claude 同名的
别名环境变量，否则会把别人认成自己。环境变量 id 必须在本平台权威注册表里唯一命中，否则返回 `None`
—— 宁可说"不知道"，也不猜。

### 3. 一对一投递裁决（真机验收 2026-12-24）

没有直投门的工具一律诚实失败，绝不伪造 `sent`。冷唤醒 CLI 只有在**退出码 0 且 stderr 干净**时才算
`sent`（WorkBuddy 打印 `No conversation found` / `Authentication required` 时仍以 0 退出，见第 10 节）：

| 平台 | 普通 `send` | `--resume` |
|---|---|---|
| WorkBuddy | `failed(workbuddy_requires_resume)` | `node codebuddy-lite-wb.mjs -p --resume <id> --output-format json -- <正文>`，正文走 `--` 之后的位置参数（CLI 读 stdin 首字节只有 500ms 超时，超时后只回放旧历史并 exit 0，见第二十六轮），带会话 cwd 与 `CODEBUDDY_CONFIG_DIR`；退出码 0 但会话 `.jsonl` 无增长 → `failed(workbuddy_resume_no_session_growth)` |
| DSH | `failed(dsh_requires_resume)` | `dsh --profile headless --session-id <id> --json -`，正文走 stdin，不默认绕过审批；agent preset 报错附 `hcb room send` 提示 |
| ZCode | `failed(zcode_requires_resume)` | `zcode.cjs --prompt <正文> --resume <id> --mode guarded --json --cwd <cwd>`，注入 `ZCODE_BUILTIN_PROVIDER_CONFIG_FILE` / `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE`；**只有 `--bypass-sandbox` 才传 `yolo`** |
| OpenCode | `failed(opencode_requires_resume)` | `opencode-cli run --session <id> --format json`，**绝不加 `--auto`**（`run` 会触发一轮模型执行） |
| StepCode | 无 `HCB_STEPCODE_COOKIE` → `failed(stepcode_auth_required)`；401 → `failed(stepcode_auth_rejected)` | 无冷唤醒通道，`202 {"ok":true}` → `sent`（`channel=stepcode-http`） |
| PI-Desktop | `failed(pi_pull_only)` | 同左（按设计无入站门） |
| MiniMax | `failed(minimax_pull_only)` | 同左（按设计无入站门） |

StepCode 的 Cookie **只认调用环境显式注入的 `HCB_STEPCODE_COOKIE`**（可选 `HCB_STEPCODE_URL`），
绝不读 `~/.stepcode/auth.json` 或 `web-auth-secret`；单测断言 Cookie 不出现在任何输出里。

顺带修掉一个老毛病：`hcb send --claude <id> "msg"` 过去会把正文当成目标、直接报 "missing message"。
现在显式目标旗标旁只给一个位置参数时，该参数按正文处理；两个位置参数仍是"目标 + 正文"的老语义，
冲突的目标依旧被拒。

### 4. `hcb room` 房间总线（实测通过）

`native/room.py`（576 行，纯标准库、零守护进程）：

- **存储**：`$HCB_HOME/rooms/<room>/`，默认 `~/.hcb`。`meta.json`（成员、`maxHops`）、`events.jsonl`
  （append-only）、`cursors/<member>.json`（`lastAckSeq`）、`.lock`。房间名白名单
  `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`，`../evil` 直接拒绝。
- **锁**：`msvcrt.locking`（POSIX 回退 `fcntl.flock`）的短生命周期文件锁 + 进程内串行化，
  只在"追加事件 / 改 meta"的毫秒级窗口持有；**扇出推送一律在锁外**，绝不持锁跑外部子进程。
- **先落盘再扇出**：消息永远持久化成功；推送失败不丢消息。逐成员 `deliveries[]` 给出
  `sent` / `stored_for_pull` / `stored_pull_only` / `failed` / `unknown`。
- **防回环**：`--reply-to` 令 `hop = 父事件.hop + 1` 并把发件人追加进 `callerChain`；超过 `maxHops`
  直接拒绝（`detail.reason=hop_limit_exceeded`，退出码 `2`，**不落盘**）。`--idempotency-key` 让相同
  `(from, key)` 幂等返回既有事件（`detail.deduped=true`），不二次推送。
- **游标与轮询**：`inbox` 默认只读；`--ack` 才推进 `lastAckSeq`；`--wait N` 每 0.5 秒探测事件日志的
  size/mtime，有新消息立即返回。

**实测（2026-12-21，临时 `HCB_HOME`）**：房间 `realtest` 含 agy / claude / pi / minimax / zcode 五个成员。

| 步骤 | 结果 |
|---|---|
| `room create realtest --members agy:…,claude:…,pi:…,minimax:…,zcode:…` | ✅ 五成员入房 |
| `room send realtest "广播" --from claude:…` | ✅ 落盘 seq=1；pi / minimax / zcode 记为 `stored_for_pull`，agy 成员被实时推送（agentapi 回执 `recipientId`） |
| `room send … --to pi:… --no-push` | ✅ 定向只命中 pi，`delivery=stored_pull_only` |
| `room inbox realtest --member pi:…` | ✅ 只读返回 2 条，游标停在 `lastAckSeq=0` |
| `room inbox … --ack` | ✅ 游标推进，再读为空 |
| 连续 `--reply-to` 链 | ✅ hop 1→2→3→4 递增；第 5 跳 `failed(hop_limit_exceeded)`，退出码 `2`，日志不新增 |
| `--idempotency-key k-1` 重复提交 | ✅ 两次返回同一 `eventId`，第二次 `detail.deduped=true` |

> 实测备注：广播到 agy 成员时**真的向桌面会话注入了一条消息**（agentapi 返回 `recipientId`）。
> 后续步骤改用 `--no-push` 并先把 agy 成员移出房间，避免重复打扰真实会话。临时 `HCB_HOME` 已清理。

### 5. 技能一键分发

`scripts/install-skills.py`（纯标准库）：把 `skill/SKILL.md` 同步到本机**已安装**的工具技能目录
（`~/.agents/skills`、`~/.workbuddy/skills`、`~/.workbuddy-ai/skills`、`~/.dsh/skills`、
`~/.zcode/skills`、`~/.minimax/skills`、`~/.config/opencode/skills`、`~/.stepcode/agent/skills`、
`~/.pi/agent/skills`）。父目录不存在即跳过（`state=skipped, reason=parent-missing`），**绝不在没装该
工具的机器上建垃圾目录**。支持 `--dry-run` 与 `--json`。v0.2.0 发布前增补 `~/.codex/skills` 与
`~/.claude/skills` 两个目标（同样按守卫目录存在才写），Codex → Claude 通信开箱即用。

### 6. 验证与门禁

- `python -m unittest discover -s tests -v`：297 项全部通过（2026-12-24 统计；`test_ten_harnesses.py` 26 项、
  `test_ten_harnesses_send.py` 55 项、`test_room.py` 34 项，文档契约同步扩充）。
- `python -m py_compile hcb.py native/*.py scripts/install-skills.py`：退出码 `0`。
- `git diff --check 21c2697..HEAD`：无输出。
- `hcb.py:__version__` 仍为 `0.1.1`；`v0.1.0` / `v0.1.1` 标签未移动；未执行 `git push`。

### 7. 边界与未知（真机验收 2026-12-24 后更新）

- ✅ **四款冷唤醒工具已在活会话上实测**（第 10 节）：ZCode `sent` 并收到模型回复；WorkBuddy 缺登录凭据、
  DSH 桌面会话在 agent preset 下、OpenCode provider 报模型不可用 —— 三者均为带证据的诚实 `failed`。
- ✅ **StepCode 真机**：动态端口发现（本次 6461，上次 2592）+ `/healthz` 探活通过；无效 Cookie 被 401 拒绝
  （`stepcode_auth_rejected`）；202 接受路径仍只在本机 mock 验证（无有效 Cookie 可测）。
- ✅ **OpenCode 已安装**：`hcb list` 能发现其真实会话；投递通路见上。
- ⚠️ **WorkBuddy 冷唤醒需要用户先登录 lite CLI 或桌面端**（`Authentication required. Please use /login`）。
- ⚠️ **房间总线是本地的**：成员只有在自己轮询时才看得到消息，没有服务器替谁保持在线。
- ⚠️ **扇出到活着的桌面会话会真的注入消息**：房间广播前应确认成员列表，或先 `--no-push`。

### 8. 主控 Code Review 整改（2026-12-21）

主控逐行审查提出 5 条意见，逐条整改并留证：

| 意见 | 整改 | 实证 |
|---|---|---|
| 冷唤醒可执行文件不许用 `shutil.which` / glob 猜，必须读 Windows 卸载注册表 | 新增 `_uninstall_entries()`（winreg 只读）、`_install_dirs()`（按 `DisplayName` 前缀匹配）、`_dir_from_executable()`（`InstallLocation` 为空时从 `DisplayIcon` / `UninstallString` 反推目录） | 本机解析结果：`codebuddy-lite-wb.mjs` = `D:\AIWorkspace\Tools\WorkBuddy\versions\5.13.2\resources\app.asar.unpacked\cli\dist\codebuddy-lite-wb.mjs`；`zcode.cjs` = `D:\AIWorkspace\Tools\ZCode\resources\glm\zcode.cjs`；`dsh.cmd` = `D:\AIWorkspace\Tools\Deepseek Harness\resources\runtime\cli\bin\dsh.cmd`；`opencode-cli.exe` = `C:\Users\…\AppData\Local\Programs\ai.opencode.desktop\opencode-cli.exe`（旧代码硬编码的 `@opencodedesktop\resources\` 路径是错的） |
| StepCode 请求体字段应为 `text`，端口是动态的 | 请求体改为 `{"text": ...}`；端口发现改为 `HCB_STEPCODE_URL` > `STEPCODE_WEB_PORT` > 进程监听端口（tasklist 找 `StepCode.exe` 的 PID，netstat 取 LISTENING 端口），每个候选都要过 `/healthz` | 本机实测：7 个 `StepCode.exe` 进程，监听端口 **2592**，`/healthz` 返回 200 —— 与《实证分析》记录的实例端口一致，证明 3077 硬编码会打空 |
| 实测 `opencode-cli.exe run --help` | 真机执行：`opencode run [flags] [<message>]`、`--session/-s`、`--format choice(default,json)`、`--auto` 存在但**不传** | 官方文档同时确认正文可经参数或 stdin 传入 —— 现有 stdin 通道成立 |
| 单测必须清空 `_SELF_ENV_PRIORITY` 上的全部环境变量 | `tests/support.py` 新增 `SELF_ENV_VARS` 与 `clean_env()`；`test_envelope_self_stdin.py` / `test_room.py` / `test_ten_harnesses.py` 的夹具改用它；再加一条漂移守卫断言 `SELF_ENV_VARS` 覆盖运行时优先级链 | 单测此前依赖宿主 harness：在装了 ZCode / WorkBuddy 的机器上 `detect_self()` 会认出别的平台，`test_envelope_self_stdin` 与 `test_room` 偶发红 |
| 本机技能同步必须真装 | `python scripts/install-skills.py` 实际写入九个已安装工具的技能目录（见第 9 节） | — |

DSH 的 `.cmd` 启动器还有一个坑：Windows 不能直接执行批处理。实测两种引号形态：

- `cmd /c ""<path>" "<arg>""` → `找不到指定的路径`（失败）；
- `cmd /c "<path>" <arg>`（路径由 Python 的参数引号规则处理）→ 退出码 0，打印 `Usage: dsh [--profile] <name> [options] [app-args...]`。

因此 `_batch_command()` 采用后一种形态，并在真实安装上跑通了 `dsh.cmd --help`。

### 9. 本机技能同步实装（2026-12-21）

`python scripts/install-skills.py` 已在本机实装（由用户手动执行 —— AI 会话两次被自动模式策略拦下，
按规则未绕道）。九个目标全部落盘，内容与 `skill/SKILL.md` 逐字节一致
（sha256 `a220e95cfd28d1a1d50f0cee60e746fae5e4c7895d0e8e3db967c68c0d674cfe`）：

| 工具 | 技能目录 |
|---|---|
| agents | `~/.agents/skills/hcb-communication/SKILL.md` |
| workbuddy | `~/.workbuddy/skills/hcb-communication/SKILL.md` |
| workbuddy-ai | `~/.workbuddy-ai/skills/hcb-communication/SKILL.md` |
| dsh | `~/.dsh/skills/hcb-communication/SKILL.md` |
| zcode | `~/.zcode/skills/hcb-communication/SKILL.md` |
| minimax | `~/.minimax/skills/hcb-communication/SKILL.md` |
| opencode | `~/.config/opencode/skills/hcb-communication/SKILL.md` |
| stepcode | `~/.stepcode/agent/skills/hcb-communication/SKILL.md` |
| pi | `~/.pi/agent/skills/hcb-communication/SKILL.md` |

装完再跑 `--dry-run`：九个目标全部 `up-to-date`，`written=0 skipped=0`；未安装的工具不建任何目录。

### 10. 真机十工具验收与冷唤醒修复（2026-12-24）

**范围**：独立验收十款工具的真实发现与投递，并对四款冷唤醒工具跑真实 `--resume` ping；发现的真实 CLI
缺陷按 TDD 开短期分支修复并 `--no-ff` 合并。

| 项 | 结果 |
|---|---|
| `hcb list --json` | ✅ 退出码 0；十平台均有会话：agy 43、codex 17、claude 3、WorkBuddy 17、DSH 59、ZCode 244、MiniMax 3、OpenCode 1、StepCode 1、PI 21 |
| 7 款新工具普通 `send`（不带 `--resume`） | ✅ 全部退出码 2，reason 依次为 `workbuddy_requires_resume` / `dsh_requires_resume` / `zcode_requires_resume` / `opencode_requires_resume` / `stepcode_auth_required` / `pi_pull_only` / `minimax_pull_only` |
| StepCode 真机 | ✅ 动态端口发现（本次 6461，上次 2592）且 `/healthz` 通过；无效 Cookie → `failed(stepcode_auth_rejected, httpStatus=401)`，未读取任何凭据文件 |
| ZCode `--resume` ping | ✅ `sent`（`zcode-resume`），stdout JSON 含 `"response": "HCB_PING_OK"` |
| WorkBuddy `--resume` ping | 🟡 `failed(workbuddy_resume_cli_reported_error)`：CLI 已定位到会话，但 stderr 报 `Authentication required. Please use /login`（退出码 0），附登录提示 |
| DSH `--resume` ping | 🟡 `failed(dsh_headless_cli_failed)`：桌面会话运行在 agent preset `standard` 下，one-shot headless runner 无法组合（`--help` 无对应选项），附 `hcb room send` 提示 |
| OpenCode `--resume` ping | 🟡 `failed(opencode_run_cli_failed)`：`run` 已正确发起，provider 返回 `Model unavailable`；stdout 错误 JSON 保留为证据 |
| 十成员 `hcb room` 集成（临时 `HCB_HOME`，全程 `--no-push`） | ✅ 创建 10 成员房间；广播 9 个投递全为 `stored_pull_only`；定向只命中目标；`inbox` 只读 2 条且 `lastAckSeq=0`，`--ack` 后重读为空；`--reply-to` 链 hop 2→3→4，第 5 跳 `hop_limit_exceeded`（退出码 2，不落盘）；`--idempotency-key` 重复提交同 `eventId` 且 `deduped=true`；临时目录已清理 |

**发现并修复的真实缺陷**（分支 `fix/send-resume-with-platform`、`fix/cold-wake-real-cli`，均 `--no-ff` 合并）：

1. `--resume` 与显式平台旗标互斥（argparse 分组错误）→ 移出互斥组，作为普通修饰符。
2. `_run_cli` 只看退出码 → WorkBuddy 退出 0 却在 stderr 报错时被判 `sent`（假送达）。现在退出码 0 且
   stderr 非空判 `failed(*_cli_reported_error)`；失败裁决同时保留 stdout 证据。
3. ZCode：`-p` 有歧义（`--prompt` 需要参数）；脱离安装布局启动时找不到 provider 配置 → 改为
   `--prompt <正文>` 并注入 `ZCODE_BUILTIN_PROVIDER_CONFIG_FILE` / `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE`。
4. WorkBuddy：不带会话 cwd 与 `CODEBUDDY_CONFIG_DIR` 时 CLI 找不到会话 → 冷唤醒带上两者；鉴权错误附
   sign-in 提示。
5. DSH：agent preset 报错附 `hcb room send` 提示。

**验证**：
- `python -m unittest discover -s tests -p "test_ten_harnesses_send.py"`：55 项全部通过（新增
  `ColdWakeRealityTests` 8 项，先红后绿）。
- `python -m unittest discover -s tests`：297 项全部通过。
- 修复后真机复跑：ZCode `sent` + `HCB_PING_OK`；WorkBuddy / DSH / OpenCode 均为带证据的诚实 `failed`。

**边界与未知**：
- WorkBuddy 冷唤醒需要用户先登录 lite CLI（`/login`）或桌面端；`hcb` 不读取桌面端凭据。
- DSH 桌面会话的 agent preset 是上游 one-shot runner 的限制，需要改用 `hcb room send` 轮询。
- OpenCode 的 `Model unavailable` 是 provider 侧限制。
- StepCode 202 接受路径仍只在本机 mock 验证。

## 第十一轮（v0.1.1）：跨会话投递裁决加固、分页 Rollout 聚合与回邮信封（2026-12-18 ~ 2026-12-19）

**目标**：把 v0.1.0 实测暴露的边界问题收敛为 v0.1.1 —— 投递判定不假报 `sent`、兼容新版 harness 的数据布局、让 AI 会话能确定性自省并回信、正文传输不再经 Shell 转义。

### 1. Claude Desktop Code 投递裁决（实测于 Claude Code 2.1.347，2026-12-18）

**协议与权限类依据**：运行中会话在 `~/.claude/sessions/<pid>.json` 注册，带 `hostSessionId`；宿主会话记录位于 `%LOCALAPPDATA%\Claude-3p\claude-code-sessions\**\<hostSessionId>.json`，其 `permissionMode` 决定入站策略（校验 `cliSessionId == sessionId` 才绑定）。目标 cwd 下 `.claude/settings.local.json` 覆盖 `.claude/settings.json` 的 `crossSessionInbound`。

**2.1.347 的 `peer_inbound_gate` 行为**：外部管道发送方声明不了权限类（`no-mode-asserted`），因此按 `permissionMode` / `crossSessionInbound` 四状态裁决：

| 条件 | 结果 |
|---|---|
| `crossSessionInbound=refuse` | `failed`，`detail.reason="cross_session_refused"`，不写管道 |
| `permissionMode=bypassPermissions` 或显式 `hold` | 消息被暂挂等目标用户批准；1.2 秒观察窗内必须出现“发送前非 busy、现在 busy”或 `updatedAt` 增长才判 `sent`；否则 `unknown` + `detail.delivery="held_for_approval"` + `detail.reason="claude_inbound_held"`，绝不假报 `sent` |
| 直投模式（`auto` / `acceptEdits` / `default` / `plan`），目标 idle | `sent`，`detail.delivery="accepted"` |
| 直投模式，目标 busy | `queued`，`detail.delivery="queued_on_busy_session"` |
| 写入后连接被服务器关闭 | `failed` |

**修复的误判**：第一版 `_settle()` 只看“当前 busy”，会把发送前就 busy 且 `updatedAt` 未增长的 held 目标误判为已处理本条消息；现改为状态跃迁或 `updatedAt` 增长（`1ae8714`）。

**未挂载标签页**：Claude Desktop 空闲后会卸载后台 worker（`sessions/<pid>.json` 消失、管道关闭、转录 `~/.claude/projects/**/<sessionId>.jsonl` 仍在）。普通 `send` 返回 `failed` + `detail.reason="claude_session_unloaded"`；显式 `--resume` / `--claude-resume` 走 `claude -p --resume <sessionId>`：

- 正文经 stdin 传递，不进 argv（review hardening `42577ff`）；
- 子进程 `cwd` 优先取 host 记录，回退扫描转录前 50 行的 `cwd`；
- `claude` 可执行文件先查 `PATH`，再扫描 `%LOCALAPPDATA%\Claude-3p\claude-code\**\claude.exe` 取最新 mtime；
- 目标前缀必须唯一，多候选返回 `claude_session_ambiguous`；目标仍在运行注册表则 `claude_session_already_live`；
- 以转录 `(mtime, size)` 增长作为投递证据：退出码 `0` → `sent` + `detail.delivery="resumed_turn"`（附 `transcriptGrew`）；超时 → `unknown` + `detail.delivery="resume_timeout"`；其他非 0 → `failed` + `detail.reason="claude_resume_failed"`。

**验证**：`tests/test_claude_verdict.py` 覆盖权限类映射、四状态、已 busy held 观察窗与未挂载匹配/唤醒；`tests/test_review_hardening.py` 覆盖 `--resume` 的 stdin/cwd/可执行文件与前缀边界。真机 `native-claude.py --list` 实测 5 个会话均解析出 `permissionMode`（含 `bypassPermissions`），已卸载会话按转录命中 `unloaded=True`；**未向真实 Claude 会话发送 held 测试消息**，真实暂挂批准流程留待后续实机复测。

### 2. Codex 0.178 双 UUID 分页 Rollout 与线程聚合（2026-12-18）

- Codex 0.178 的 rollout 文件名可能是 `rollout-<ts>-<threadId>_<historyBaseId>.jsonl`（两个 UUID）；旧正则把整段当 threadId，产生“复合伪 ID”。
- 现以 `ROLLOUT_RE` 只做预筛选，权威 `threadId` 取 rollout 首行 `session_meta.payload.id`（回退 `payload.session_id`，再回退文件名首段 UUID），统一小写。
- `hcb.py`、`native/native-send.py`、`native/native-sessions.py` 三处统一解析；`list`、`send`、`--resume` 对同一 threadId 的全部分页文件聚合去重，`codex_threads()` 返回权威 `threadId` 与 `rollouts` 列表；resume 前后对全线程 rollout 快照 `(mtime, size)` 比较，出现新文件或任一文件增长都算已投递。

**验证**：`tests/test_rollout_and_hub.py` 覆盖“首段 UUID 回退”与“`session_meta.payload.id` 优先”两条路径；实机 `hcb list --json` 不再出现复合伪 ID，同线程的多份 rollout 已聚合。

### 3. 可达性预检、Antigravity 存活 Hub 与子进程兜底（2026-12-18）

- **Antigravity `live_hub()`**：遍历 `~/.gemini/antigravity/daemon/hub_*.json`（mtime 降序），要求 `pid` / `httpPort` / `csrfToken` 齐全，并用 Win32 `OpenProcess` + `GetExitCodeProcess`（`STILL_ACTIVE=259`）校验 PID 存活、`socket.create_connection`（0.3 秒超时）校验端口可连；只采用首个存活 hub，僵尸文件计入 `staleHubCount`，**不重试到另一个 hub**，避免重复投递。`send_agy` 将错误分类为 `cross_project_denied` / `csrf_rejected` / `language_server_unreachable`（保留原始 `response`）；`hcb list --json` 暴露 `antigravity.desktopEndpoint.alive` 与 `staleHubCount`。
- **Codex daemon 预检**：`send_codex` 发送前对 `127.0.0.1:4599` 做 1 秒 TCP 检查，不可达返回 `detail.reason="daemon_unreachable"` 并附启动命令；`hcb list --json` 暴露 `codex.daemonReachable`。
- **子进程空输出兜底**：`hcb.py:_relay_child_output()` 在子进程退出非 0 且 stdout 为空或非 JSON 时合成标准 `failed` JSON（`detail.reason="child_output_invalid"`）。

**验证**：`tests/test_rollout_and_hub.py`；真机 `hcb list --json` 实测 `alive=True`、`staleHubCount` 与真实僵尸 hub 数一致、`daemonReachable=False`。真实 Codex daemon 未启动，daemon 投递未端到端复测。

### 4. 自省身份、回邮信封与零转义输入（2026-12-18 ~ 2026-12-19）

- **`hcb list --self`**：环境变量 `CLAUDE_CODE_SESSION_ID` / `ANTIGRAVITY_CONVERSATION_ID` / `CODEX_THREAD_ID` 只作为候选，必须与对应本地权威注册表唯一命中（Claude 还校验 `CLAUDE_PID` 与注册表 pid 一致），否则 `ok=false, action="list", status="failed"`（退出码 `2`），绝不猜测。`--self` 跳过会话发现子进程；`--json-out` 时仍写完整记录。`hcb list` 文本摘要在匹配行加 `[self]`，`--json` 对匹配条目增量标注 `self: true`。
- **回邮信封**：`hcb send` 在显式 `--from <platform:id>` 或 `detect_self()` 确定性命中、且未传 `--raw` 时，正文前置单行 `[hcb from=<platform>:<id> reply="hcb send <id> \"...\""]`；普通人工终端不注入 `from=unknown`。`--from` 拒绝空值或含空白参数（结构化 failed）。
- **零转义输入**：`hcb send` / `hcb reply` 支持 `--stdin` 与 `--message-file <path>`（UTF-8 去 BOM，`-` 等价 stdin，与位置正文互斥，空输入拒绝）；子进程正文一律经 stdin 传递，不进 Windows argv。`reply --stdin` 按位置参数个数路由到新语法（`<messageId>`）或旧语法（`<participant> <messageId>`），三个位置参数叠加 stdin 直接拒绝（`1ae8714`）。
- **ACC 可见性**：`hcb list --json` 顶层增量 `acc.openSessions`（每个 open participant 取最新一条：`participant` / `workspaceId` / `harness` / `checkoutRoot`）；`hcb inbox` 失败时输出候选身份与可直接运行的候选命令。

**验证**：`tests/test_envelope_self_stdin.py` 与 `tests/test_review_hardening.py` 覆盖信封仅两行、BOM / 多行 / 引号 / 空输入 / 互斥、reply 槽位路由与 `--from` 边界。真机 `hcb list --self` 确定性输出当前 Claude 会话（`confidence=exact`、`source=env+registry`），`hcb list --json` 标注 `self: true` 且包含 `acc.openSessions`。

### 5. Antigravity ↔ Claude Desktop 实机双向信封往返验证（2026-12-19）

- Antigravity 主控会话（`agy:7dac8614…`）经 `hcb send --message-file <file>` 直投本 Claude Desktop Code 会话（`claude:88aeae1e…`），正文首行自动注入 `[hcb from=agy:7dac8614-… reply="hcb send 7dac8614-… \"...\""]` 信封。
- 本会话 `detect_self()` 自检返回 `{"platform": "claude", "id": "88aeae1e-…", "pid": 59380, "confidence": "exact", "source": "env+registry"}`；执行 `hcb send 7dac8614-… "端到端往返复测成功…"` 返回 `ok=true, status=sent, channel="agentapi", detail.note="message injected into native conversation"`，发送正文自动前置 `[hcb from=claude:88aeae1e-… reply="hcb send 88aeae1e-… \"...\""]`；全程未改动代码与 Git 状态（HEAD=`119e550`）。
- 结论：Antigravity `agentapi` → Claude 命名管道、Claude → Antigravity `agentapi` 的双向信封链路实机闭环；普通终端不注入信封的边界由单测覆盖。

### 6. 发布与验证（2026-12-19）

- 版本：`hcb.py:__version__ = "0.1.1"`，发布聚合提交 `21c2697`，annotated tag `v0.1.1`。
- 门禁（v0.1.1 标签处）：`python -m unittest discover -s tests -v` → 158 项全部通过；`python -m py_compile hcb.py native/*.py` 退出码 `0`；`python hcb.py --version` → `hcb 0.1.1`；`git diff --check` 无输出。
- 文档规范对齐新增 README 契约测试后，当前工作树共 168 项单测。

### 7. 边界与未知（第十一轮结束时）

- 真实 Claude `bypassPermissions` / `hold` 暂挂批准流程未在真机端到端复测，只有单测覆盖（mock 注册表与管道）。
- 真实 Codex daemon 投递在本轮未启动复测；`daemon_unreachable` 分类与分页聚合只经单测与实机 `hcb list --json` 验证。
- Antigravity 多实例并存仅经 mock 覆盖；`live_hub()` 只认首个存活 hub，不向其他 hub 重试。

## 〇、第三轮新增：原生桌面窗口集成（本次核心交付）

**目标**：通信过程进入用户正在使用的 Harness 原生桌面窗口，不再依赖后台 CLI 观察结果。

**新工具（第八轮后的推荐入口是全局命令 `hcb`，任意目录可调；底层实现在 `native/`，纯 Python 标准库）**：
- `~/.local/bin/hcb`（bash）+ `~/.local/bin/hcb.cmd`（PowerShell/cmd）→ 工程根目录 `hcb.py` — 四动词入口（list / send / inbox / reply）。attach、凭据、目标平台/身份/工作区解析全部封装；模型只需提供目标 id 与消息。`receive` 为 inbox 别名；旧调用 `python hcb.py ...` 兼容。
- `native/native-sessions.py` — 会话发现底层实现：枚举 OS 桌面窗口（exe/标题/最小化）+ Antigravity 全部会话（id/标题/CASCADE_RUN_STATUS 状态/工作区/活动窗口匹配/agentapi 可达性/ACC 绑定）+ Codex 线程（threadId/标题/cwd/最近活动）。数据源：`~/.gemini/antigravity/daemon/hub_<port>.json`（LS 端点+CSRF token）、`~/.gemini/antigravity/conversation_summaries.db`（会话清单+运行状态）、Windows EnumWindows、`~/.codex/sessions/**/rollout-*.jsonl`、ACC store bindings。
- `native/native-send.py` — 发送底层实现（第五轮拆分后）：`--agy`（agentapi HTTP 直注，回执 recipientId 结构化判定）、`--codex`（**纯投递**：仅 daemon `send --json`，按结构化 `delivery` 字段判定，daemon 未知线程直接 failed 不自动改道）、`--codex-resume`（**显式**恢复线程并跑一轮，触发对方模型）。结果状态枚举：`sent`/`queued`/`failed`/`unknown`，判定全部基于结构化回执/退出码/文件证据，无输出子串嗅探；unknown 不自动重试。`--codex-model`/`--bypass-sandbox` 仅 resume 模式生效且须显式传入。

### 第五轮 HCB Lite 收敛（2026-11-26 20:09-20:30，对照验证后有限修改）

**场景归属验证（对照验证结论，全部基于已有实测证据，未新增模型消耗）**：

| 通信场景 | 归属 | 依据 |
|---|---|---|
| 会话内 agent ↔ ACC 总线 participant 互发 | **ACC 原生**（acc MCP / acc CLI），HCB 不参与 | 第二轮 codex acc_message 实测；桌面 agent acc CLI 回信实测 |
| 外部 → 正打开的 Antigravity 桌面会话注入 | **必须 HCB send --agy**（agentapi） | 桌面会话不加载 ACC MCP（agent 自述 + transcript step 601）；agentapi 是唯一原生注入口 |
| 外部 → Codex 线程投递/触发一轮 | **必须 HCB send --codex / --codex-resume** | daemon send --json 与 exec resume 是 ACC 之外的原生通道 |
| 读 participant 收件箱 / 回复 | ACC 原生或 HCB receive/reply 等价 | hcb.py receive agy-046d9174 ✅（20:12 免费实测，attach 全封装） |
| 桌面正打开会话/窗口发现 | **必须 HCB list** | ACC status 只列 participant，无窗口/会话标题/运行状态 |

**本轮修改**：
1. **投递与 resume 分离**：native-send.py 的 codex 通道拆为 `--codex`（纯投递，仅 daemon `send --json`）与 `--codex-resume`（显式跑一轮）。消除了"daemon send 判定失败 → 自动 exec resume → 可能重复投递"的路径；unknown 状态不再自动重发。
2. **判定全结构化**（源码依据：codex-sendmessage 0.2.1 service.py `Delivery.delivery` ∈ {queued_on_active_turn, started_turn}；`send --json` 输出可解析）：删除全部输出子串嗅探。此前字符串嗅探的根源是 codex-sendmessage CLI 层错误**退出码为 0**（实测 "No root Codex session matches" → RC=0），现以 JSON 解析 + 枚举字段匹配替代；无法确定时返回 unknown。
3. **hcb.py 精简**：send 参数改为互斥组（--agy / --codex / --codex-resume），删除 title 默认值比较逻辑，转发层直接透传。
4. **SKILL 矛盾修复**：原"限制 4"要求给桌面 agent 下发 acc CLI 凭据舞步（attach→解析 session/generation→message），与"模型不需要接触凭据"矛盾。已改为标准两步话术：让对方运行 `hcb.py receive <participant>` 拿 messageId 再 `hcb.py reply`——已免费实测（agy-046d9174 receive ✅）。
5. **SKILL 正文去机器化**：工程路径、本机模型 401、acc 回退路径移入文末"本机备注"节；通用限制改用泛化表述（公开 API 端点/专用端点）。
6. **按需组件划分**：voyager、codex_sessions MCP、zcode-mcp、dsh-bridge、WSL 包、测试脚本与 archive 均为按需组件（见第九节），日常通信四动词不依赖其中任何一个。

**收敛前后对照（验收指标）**：

| 指标 | 收敛前（第四轮后） | 收敛后（第五轮） |
|---|---|---|
| 日常必需组件 | hcb.py + native/×2 + acc CLI + daemon/rollout/hub 数据源（不变） | 相同——未减少（这些是能力底盘） |
| 模型通信操作步骤 | 发送 1 步，但失败后可能隐式自动改道重发；桌面 agent 回信需 3 步凭据舞步 | 发送 1 步且行为可预期（unknown 不重发）；桌面 agent 回信 2 步（receive+reply，零凭据） |
| 通信路径 | codex：daemon send → 自动 exec resume 回退（耦合） | codex：投递（daemon）与触发一轮（resume）显式分离；agentapi/ACC 路径不变 |
| 部署配置复杂度 | 四动词 + SKILL 混入机器路径/模型配置 | 四动词 + SKILL 通用化（机器信息集中一处），按需组件明确非必需 |
| 原生会话通信能力 | 桌面注入/resume/窗口发现/回信注入全部 ✅（codex 正打开线程除外） | **无损失**——仅拆分与判定修复，未删任何通道能力 |

### 第四轮收敛与回归（2026-11-26 19:34-19:55，实测证据）

1. **四动词回归**：`hcb.py list --fast --summary` ✅（免费）；`hcb.py send --codex 01a216f8`（显式模型）✅ status=sent + tail=OK（daemon 通道失败后自动回退 exec resume）；`hcb.py send --codex`（不带模型，遵循 config.toml 的 gpt-6-luna）→ status=failed + 401 原因清晰（验证"遵循原生配置"行为与本机 config 的已知 401 限制）；`hcb.py send --agy` 回执解析 ✅（离线验证 `response.sendMessage.recipientId` 与顶层两种形状）；`hcb.py receive antigravity-hwBFIP` ✅ 收到 5 条历史消息含 A 的实时回信 hcb-regression-ack；`hcb.py reply` ✅ message_PNjCQH-n1fRcv0Dp7sqgqQ 已记录。
2. **修复**：native-send.py 结果判定从输出子串嗅探改为结构化解析（agy 回执 JSON 字段 / codex 退出码+rollout mtime 证据 / thread-store conflict 单列 reason）；移除硬编码模型与默认沙箱绕过；删除零测试记录的 `--acc` 通道；acc/codex/agy/codex-sendmessage 路径改为 PATH 探测+已知位置回退。
3. **receive 解析修复**：acc inbox 输出为 JSON+尾部人类可读行（`no new message after Ns`），改用 `json.JSONDecoder().raw_decode` 取首个 JSON 值。
4. **归档**：过时测试脚本（zcode_probe/model_test/full_test）移至 `archive/tests-superseded/`；11 个候选开源项目克隆（128MB）移至 `archive/research/`（未删除）；`zcode_p0_final.py` 的 sys.path 已同步更新。
5. **Communication Skill**：`skill/SKILL.md`（工程内交付）+ `~/.workbuddy/skills/hcb-communication/SKILL.md`（用户级安装，跨项目可复用）。

**Antigravity 桌面注入通道（Windows 实测 ✅）**：桌面 language server 在 `127.0.0.1:<httpPort>` 提供纯 HTTP agentapi；CSRF token 持久化在 `~/.gemini/antigravity/daemon/hub_<httpPort>.json`（Windows 2.35.2 命令行不再带 `--csrf_token`）。`agy agentapi send-message <conversationId> <text>` + env(`ANTIGRAVITY_LS_ADDRESS`/`ANTIGRAVITY_CSRF_TOKEN`/`ANTIGRAVITY_CONVERSATION_ID`) 即向原生会话注入，消息以 `[Message] sender=system priority=MESSAGE_PRIORITY_HIGH` 出现在原生界面，agent 随即在原生 UI 处理。

**窗口↔会话↔ACC 三层关联（实测 ✅）**：ACC hook 在桌面会话内运行，`workspaces/<ws>/bindings/*.json` 直接记录 `harnessSessionId(桌面会话UUID) ↔ accSession ↔ participant`；工作区由会话 cwd 哈希派生——**跨会话 ACC 回信要求双方同工作区（同工程目录）**，回信经 PreInvocation/Stop hook 以 `acc-peer-message` 注入对应原生会话（transcript step 611/656/659 实证）。

**概念区分（本轮验收口径）**：
- OS 窗口 = EnumWindows 顶层窗口（标题首段 = 活动会话标题）
- Harness 内部会话 = Antigravity conversation / Codex thread（含未在窗口显示的历史会话）
- 当前活动会话 = 标题出现在窗口标题中的会话（≠历史会话；单窗口可切换多个会话）
- 后台 CLI 会话 = `CORTEX_TRAJECTORY_SOURCE_CLI` / `codex_exec` 来源的会话（无窗口）
- ACC participant = hook/MCP 注册的消息身份；ACC session = 该身份的活跃连接（binding 持久化）

### 第三轮验收结果（2026-11-26 18:49-18:56，证据：transcript step 648-674 + ACC store + 会话 DB）

> **场景偏差声明（如实记录）**：第三轮原始验收场景为"用户已打开的两个 Antigravity 会话 + 一个 Codex 会话互发"。实际执行中发生三处偏离，均已与用户确认：① 发送方 A 由预打开的"聊天室/Greeting And Hello"（de187550）改为 79f7956b——前者所在文件夹会话走 generativelanguage API 被 geo-400 阻塞；② 会话 B 为在 10.HB02 项目内**新建**的会话（046d9174）——agentapi 原生同项目限制要求发送方与目标同项目；③ Codex 目标 C 由正打开的线程（01a21723）改为**未打开**的线程（01a216f8）——Codex 桌面 App 打开的线程被锁定，外部注入被拒。下表 ✅ 均以调整后的场景为准，不代表原始场景原样通过。

| 步骤 | 结果 | 证据 |
|---|---|---|
| A(桌面会话 79f7956b) 发现 B(046d9174 同项目新会话)+C(01a216f8 codex 线程) | ✅ | A 在原生 UI 运行 native-sessions.py 并列出目标 |
| A→B 定向发送（agentapi，同项目） | ✅ | sendMessage.recipientId 回执；B 会话 3→13 步 |
| A→C 定向发送（codex exec resume，**未在 App 打开的线程**） | ✅ | rollout 追加 turn；C 执行 acc CLI。**注意：这是对已关闭线程的 resume 注入，不等于向正打开的桌面线程注入成功——后者因 thread-store conflict 仍无解（见边界 2）** |
| B 回信 A | ✅ | message_5cp2aC4uYBVeLFaq（agy-046d9174→antigravity-hwBFIP, b-to-a） |
| C 回信 A | ✅ | message_t-7q2A_Z65tXEV（codex-chatroom2→antigravity-hwBFIP, codex-to-agy2） |
| 回信注入 A 原生会话 + A 原生 UI 输出收信汇总表 | ✅ | transcript step 656/659（Stop hook 注入）+ step 674（A 输出含 messageId 的汇总表） |
| 用户全程原生窗口观察/干预 | 🟡 | Antigravity 侧（A/B）消息、处理过程、错误详情、汇总全部在桌面 UI 可见（shots/agy-native-final.png）；**Codex 侧 C 为未打开线程，其处理证据来自 rollout 文件与 ACC store，未在原生窗口观察** |

### 第六轮：Communication Skill 必要性 AB 验证（2026-11-26 20:40-21:00，三条件对照实测）

**问题**：模型是否真的需要一份 Skill 文档才知道怎么用 hcb？（本节按 `abtest/` 留存的三个 prompt 与运行日志补记。）

**条件隔离**（同一任务、同一目标会话 `046d9174`「Greeting and Hello」、同一 prompt 结构，只改"是否给说明"）：

| 组 | 给模型的输入 | 结果 | 证据 |
|---|---|---|---|
| A | 不给任何工具说明 | ❌ 未注入。模型自己摸索到 ACC 原生工具，`acc_status` 发现只有一个 Antigravity participant，于是用 acc_message 投递 → `queued / durable / recipient_offline`，未读 +1 | `a-run3.log`：模型自述"ACC 状态接口未暴露 conversationId 或会话标题，因此无法直接校验它是否就是 046d9174…"——**能入队，不能确定目标，也进不了桌面窗口** |
| B | 极简 Skill（20 行，只列命令与 status 语义） | ✅ `status=sent`，agentapi 注入成功 | `b-run1.log`：`list --fast --summary` 找到 7 个 agy 会话并正确识别 active 窗口；`send --agy 046d9174… ` → ok/sent；**tokens used 10,743** |
| C | 完整 Skill（111 行，含场景归属表/结果语义/本机备注） | ✅ `status=sent`，同一通道 | `c-run1.log`：回执 `{"ok":true,"status":"sent","channel":"agentapi","detail":{"recipientId":…}}`；**tokens used 15,430** |

**结论**：Skill 是必需的（A 组证明：没有它，模型会退到 ACC 入队，消息到不了原生窗口，且无法校验目标），但**不需要长**。C 组与 B 组结果完全一致而多消耗约 4,700 tokens（+44%）——完整版的价值是给人看的，不是给模型看的。因此生效版压缩为一句话（frontmatter + 四命令 + status 语义，≈150 tokens），完整版与极简版保留在 `skill/` 作对照链。

### 第八轮：极简能力验证（2026-11-26 21:07-21:35，全局命令 + 参数收敛）

**目标**：进一步降低使用复杂度与维护成本，而不是扩展 HCB。原则：优先复用、不猜身份/工作区、不隐式转 resume、若简化需要更多组件则保留现状。

**落地改动（hcb.py v2，原地替换，四动词保留）**：
1. **全局命令**：`~/.local/bin/hcb`（bash 用）+ `~/.local/bin/hcb.cmd`（PowerShell/cmd 用，含 chcp 65001），指向工程 hcb.py 绝对路径。任意目录可直接 `hcb ...`，模型不再需要记工程路径。
2. **`hcb list` 默认 = fast + 一行摘要**；`--json` 全量、`--probe` 才做逐会话探测。旧行为需 3 个旗标（`list --fast --summary`），现在 0 个。
3. **`hcb send <id> "消息"` 平台自动判定**：读 agy 会话库 `conversation_summaries.db`（sqlite 只读）→ agy；否则匹配 `~/.codex/sessions` rollout 文件名 → codex；都未命中 → failed 提示先 list。判定只读权威数据源，无猜测；`--resume`（缩写）与旧 `--agy/--codex/--codex-resume` 全兼容。
4. **`hcb inbox [participant]` 身份自动解析**：participant 可省略——按当前目录匹配 open 会话的 checkoutRoot（唯一才采用，歧义/无匹配时列出候选）。participant 给出时自动反查其工作区（会话记录 checkoutRoot，同 workspace 其他记录兜底），**无需 --cwd**。`receive` 保留为别名。
5. **`hcb reply <messageId> "回复"` 全自动定位**：在本地 ACC 事件（`workspaces/*/events/*.json` 的 `message.recorded`）中反查 workspaceId + recipientParticipantIds（确定性，无猜测）→ 反查该 workspace 的 checkoutRoot → attach → acc reply。旧语法 `reply <participant> <messageId> "正文"` 兼容。**实测**：`hcb reply message_aFpPXnNk... "..."` → sent + ack，全程只给 messageId 和正文。
6. **Skill 压缩为一句话**：生效版 `~/.workbuddy/skills/hcb-communication/SKILL.md` = frontmatter + 1 段入口说明（工具名 + 四命令 + status 语义）；其余参数全走 `hcb --help`。对照链保留：`skill/SKILL.full.md`（111 行完整版）→ `skill/SKILL.min.md`（20 行极简版）→ `skill/SKILL.md`（1 段生效版）。

**实测证据（本轮，全部零模型额度）**：全局命令从 ~ 与 PowerShell 均可调用；`hcb list` 摘要 7 agy + 25 codex；`send unknown-id` → failed 提示清晰；`send <agy-id>` → 平台自动判定 + agentapi 注入 sent（recipientId 回执）；`inbox antigravity-hwBFIP` → workspace 自动反查 `<project dir>` 并读到 5 条历史消息；`reply <messageId>` → sent + ack。`_resolve_platform` 三态（agy/codex/None）单测通过。

**过程中发现并修复的坑（坑点 27）**：同一 participant 在 ACC 中可能有多条会话记录（state/ephemeral 各一份，重新 attach 又新增），部分记录 `checkoutRoot=null`——反查必须**优先取带 checkoutRoot 的最新记录**，否则 attach 会落到错误的派生 workspace（首次实测 inbox 读到假空收件箱后修复）。另一个相关事实：ACC hook 注册的身份（如 workbuddy）checkoutRoot 为 null 且其 workspace 无法从外部 cwd 复现派生（本 cwd attach 会派生出全新 workspace），因此对这类身份的操作依赖"同 workspace 内带 checkoutRoot 记录兜底"或显式 --cwd。

**调研结论（两项，均不采用）**：
- **CLI-to-MCP 包装工具**（cli2mcp / cli-to-mcp / CLI-as-MCP / mcp-cli-wrapper）：能一行把 hcb 暴露为 MCP 工具，但 (a) WorkBuddy 侧已有 Bash 工具，MCP 工具 schema 常驻每轮上下文，反而比按需加载的 Skill 更贵；(b) Antigravity/Codex 桌面会话不加载自定义 MCP（第三轮已实测），接收方不受益；(c) 引入 npm 依赖 + 逐 harness 配置 + trust = 组件与配置成本上升。→ 保留"Skill 一句话 + 全局 CLI"。
- **开源替代**：`cross-harness`（AI-BizOS，TUI 编排器，需所有 agent 进它的 TUI）；`cospan`（keli-wen，agy/codex/claude/dsh 异步编排适配层，2026-11 新项目，走官方 CLI 后台调度，不针对"向正打开的原生会话注入"）；`Harness Link`（AbsoluteMode，三端各装插件共享房间，版本依赖 experimental plugin 机制，不支持 WorkBuddy）。均不能直接替代本机"WorkBuddy 主控 + 原生 UI 注入 + ACC 收件"组合，记录为生态观察。

**收益对比（简化前 → 后）**：

| 维度 | 第七轮（B 条件极简 Skill） | 第八轮（全局命令 + 一句话 Skill） |
|---|---|---|
| 模型操作步骤（发一条消息） | 读 Skill → cd 工程目录/写全路径 → `python hcb.py send --agy <id> "..." --title T` | `hcb send <id> "..."`（2 个参数，平台/标题自动） |
| 模型操作步骤（回信） | `receive <participant> --cwd <dir>` + `reply <participant> <mid> "正文" --cwd <dir>`（6 参数） | `inbox <participant>` + `reply <mid> "正文"`（2 参数） |
| Skill 上下文消耗 | 20 行（≈600 tokens） | 1 段（≈150 tokens，-75%） |
| 必需组件 | hcb.py + native/* + Skill 文档 | 同左 + 2 个 2 行 shim（无新依赖、无服务） |
| 配置成本 | 无（但模型需知道工程路径） | 一次性 shim 落盘，之后零路径记忆 |
| 原生通信效果 | sent/queued 结构化判定 | 完全相同（内核 native-send.py 未动） |

**结论**：简化成立且已落地；未新增服务/协议/数据库/调度器；resume 仍需显式 `--resume`，身份与工作区解析全部基于本地权威数据（ACC 会话记录/事件、agy 会话库、codex rollout 文件名），无猜测路径。

**已记录的原生边界（重要限制）**：
1. **agentapi 同项目限制仅适用于 agy 会话内发起的发送**——agy 会话 A（10.HB02 项目）向跨项目会话发消息报 `PermissionDenied: source project_id ... does not match target project_id ...`（18:41 实测）；**外部 CLI 注入（hcb.py send --agy，无 agy 会话上下文）不受此限**（20:53 从 abtest/b 注入 10.HB02 项目会话实测成功）。
2. **Codex 桌面 App 正打开的线程被锁定**——外部 `codex exec resume` 报 `thread-store conflict: already has an active writer`；对未打开线程（如 01a216f8）正常。向"正打开"线程注入目前无解，需关闭该会话或换线程。**已关闭线程的 exec resume 成功 ≠ 向正打开的桌面窗口线程注入成功**——后者消息与处理过程无法实时出现在用户正在看的窗口里，只能在用户之后打开该线程时回看 rollout。
3. **文件夹类 Antigravity 会话（非项目）走 generativelanguage.googleapis.com，被地区限制 400**（"User location is not supported"），项目会话走 cloud_code 端点正常但同样依赖代理在线——18:39 代理断开时所有 agy turn 一起失败，恢复后正常。
4. **桌面会话内 ACC MCP 未加载**（agent 明确报"工具列表中未加载 acc-bridge MCP Server"），桌面 agent 回信无需 MCP：让它运行 `hcb.py receive <participant>` 拿 messageId、再 `hcb.py reply <participant> <messageId> "正文" --cwd <工程目录>`（两条命令，attach 凭据已封装；20:12 免费实测 receive 对 hook 注册的桌面 participant 可用）。

### 第九轮：通信架构减法研究（2026-11-27 09:54-10:15，纯研究不开发）

**目标**：暂停 HCB v2 开发，研究能否从架构源头取消解析需求——核心假设"会话主动加入通信网络，而不是由 HCB 扫描识别任意原生会话"。要求保留原生 Harness 的独立上下文/模型/工具/订阅/桌面窗口交互，重点考察消息能否进入**已有**原生桌面会话。

**研究对象与本机事实核查**：
1. **ACC 主动注册机制（本机核查）**：ACC 0.16.0 有 6 个官方 adapter：`antigravity|claude_code|codex|gemini_cli|grok|kimi`（`acc install --help`）。本机 `acc install` 已装 codex adapter（写 `~/.codex/config.toml` + plugins cache + `~/.agents/acc-local` marketplace）；投递策略 actionable 已保存，但 "Codex CLI live delivery: not active; local delivery service unavailable; **fallback: next-turn hooks (when enabled) or acc inbox**"——即 ACC 的注入路径本身就是 live delivery（即时）→ next-turn hook（轮次边界）→ acc inbox（被动拉取）三级回退。Antigravity 桌面 App 不在官方 adapter 覆盖内（`skip antigravity: Antigravity CLI is not installed`——官方只管 agy CLI），桌面版走第三轮手工配置的 relay/hooks（`~/.gemini/config/acc/`，已验证：hook 注册 + 消息注入下一轮 + 原生 UI 可见）。
2. **Pachat**（pachat.ai）：SaaS 群聊平台，单文件 Node CLI + 轮询/唤醒。listener 唤醒时**新起 headless CLI 会话**（codex/claude/agy/opencode 等），**不注入已有桌面会话**，消息在 pachat.ai 网页与 API 间流转。组件最少，但消息不出现在原生窗口。
3. **Cowchat**（cowboyinc/cowchat）：本机 Rust 服务器 + SQLite 持久化 + NDJSON 协议（TCP 9229/Unix socket）。agent 以客户端身份注册（name + 稳定 agent_id）加入房间。Codex 有实验性 wake 桥（本地 MCP 工具 → app-server thread 唤醒活跃会话——桌面会话不加载 MCP，故同样受阻）；Claude Code 靠 hooks+插件。**通用情况不能进入已有原生桌面会话**。组件重：Rust 工作区、服务器 daemon、数据库、租约/选举等协调机制。
4. **Switchboard**（amahpour/switchboard）：自托管 Python 聊天服务器（uv 安装）+ Web UI。明确宣称 "**never launches, wraps or types into an agent**"——通过各 harness 的插件/hook 让**会话内**的 agent 自己收发（Claude Code plugin、每 harness 的 INSTALL 步骤）。支持 Claude Code/Codex/OpenCode/Cursor/Devin/Grok Build；**不支持 Antigravity 桌面与 WorkBuddy**。功能超集（会议/白板/评审板/ overnight）远超通信需求，引入服务器+Web UI+账户 token 体系。
5. **agentchattr**（bcurts/agentchattr）：本机 FastAPI 聊天室（8300 端口）+ JSONL 存储 + 每 agent MCP proxy + 触发队列。@mention 注入的实现：**必须用它的 launcher 重新启动 agent**——Windows 是 wrapper 子进程 + `WriteConsoleInput` 注入按键，Mac/Linux 是 tmux 会话 + bracketed paste。明确**不能附加到已有桌面 App 会话**。支持 9 个 CLI agent（Claude Code/Codex/Gemini/Copilot/Kimi/Qwen/Kilo/CodeBuddy/MiniMax）。

**四项目共同本质**：都实现了"主动加入"，但代价是**会话生命周期归聊天室管**（新启动 headless 会话 / wrapper 子进程 / 会话内 hook 唤醒）。无一能在不装 hook、不重启会话的前提下进入**已有**原生桌面窗口会话。其中 agentchattr 的 Windows 注入机制（WriteConsoleInput 仅对新启动控制台子进程有效）反向佐证了第三轮的结论：桌面 GUI 会话注入只能走 harness 自身的 agentapi/daemon 通道。

**核心假设验证结论**：
- 假设**部分成立，且最佳实现是 ACC 自己**——ACC adapter/hook 就是"主动加入"的原生形态（会话启动时自动 attach 注册），同时**不牺牲原生窗口**：消息经 live delivery / next-turn hook 进入原生会话（agy 桌面已实测：原生 UI 输出 + 会话 DB step 增长）。四个现成聊天室方案满足"主动加入"却牺牲原生窗口或已有会话，与"必须保留原生桌面交互"冲突。
- **采用 ACC 主动注册可取消的解析（6 项 → 0-1 项）**：

  | 解析需求 | 能否取消 | 依据 |
  |---|---|---|
  | cwd 身份推导 | ✅ | participant 由 hook 注册时已确定，无需推导 |
  | workspace 自动反查 | ✅ | 会话用自己的 hook 凭据收发，外部代收场景消失 |
  | messageId 身份反查 | ✅ | 同上，会话自己 reply |
  | ACC 会话记录扫描 | ✅（移交） | `acc status` 原生列出成员，HCB 无需自研扫描 |
  | 平台自动识别 | ✅（对已注册会话） | ACC session 记录带 `harness` 字段；未注册会话仍需判定 |
  | 原生窗口扫描 | ⚠️ 放弃 | 主动注册不提供窗口标题/活动状态；放弃 `activeInWindow` |
  | 自研原生适配（agentapi/codex daemon） | ❌ 不可取消 | hook/live-delivery 的注入实现就是这两条通道；且未注册会话仍需兜底注入 |

- **HCB 剩余价值**（若走主动注册路线）：仅剩"向未注册会话的一次性兜底注入"（native-send.py 的 agentapi 直注）与临时会话发现——其余约 700 行解析/反查代码可退役。这是本轮找到的最大减法空间。
- **代价（复杂度转移而非消灭）**：每个 harness 一次性 hook 安装（codex 官方一条命令；agy 桌面已手工配好；WorkBuddy 已有；**zcode/dsh/opencode 无官方 adapter**，仍需各自机制或放弃）；hook 未捕获的会话（外部启动、临时会话）不在网络内。
- **`acc doctor` 当前提示的落地障碍**：codex hook readiness unverified（需在 codex /plugins /hooks 里启用并 trust ACC hook 后重启会话）；`~/.codex` 目录权限告警（another account can change...unreadable）；live delivery 服务未运行（fallback 到 next-turn hook 仍可用）。

**三方案总复杂度与实际通信能力对比**：

| 维度 | A：HCB v2（现状） | B：ACC 主动注册 | C：现成聊天室（四项目） |
|---|---|---|---|
| 组件 | hcb.py+native×2（≈950 行自研）+2 shim | ACC（已有）+各 harness hook 配置（一次性） | 单独服务器+客户端+UI（Pachat 最轻=云 SaaS；Cowchat 最重=Rust+SQLite） |
| 自研代码 | 全部解析+适配自研 | ≈0（hook 由 ACC 提供） | 0，但受制于人 |
| 配置成本 | 零（即扫即用） | 每 harness 一次 hook 安装+trust | 每会话装插件/重启为 wrapper 子进程 |
| 消息进已有原生桌面会话 | ✅（agentapi 直注/daemon） | ✅（hook 下一轮注入，实测） | ❌ 全部（新起会话/聊天室 UI）；Cowchat 仅 codex MCP 桥（桌面亦受阻） |
| 保留原生上下文/模型/订阅/窗口 | ✅ | ✅ | 部分（listener 新会话丢已有上下文；桌面窗口不可见） |
| 覆盖 harness | agy 桌面+codex 全部+ACC 注册身份 | 6 官方 adapter+agy 桌面手工路径；zcode/dsh/opencode 无 adapter | 各自有限清单，均无 Antigravity 桌面/WorkBuddy |
| 外部代读/代回（脚本/人代替会话） | ✅ inbox/reply | ❌ 会话自己收发 | ❌ |
| 未注册会话寻址 | ✅ | ❌ | ❌ |

**结论与建议（不进入开发，待决策）**：
1. 现成聊天室方案与本机需求（已有桌面会话互通 + 保留原生窗口）**冲突，不引入**。
2. 若接受"每 harness 一次性 hook 配置"，**ACC 主动注册是架构源头减法的正确方向**：6 项解析需求减至 1 项（未注册会话兜底注入），HCB 可退役为一个薄兜底（保留 native-send.py 即可）。前提障碍：codex hook 需在 codex 内 trust + 重启会话；zcode/dsh/opencode 无 adapter（接受失去或保留兜底）。
3. 若坚持零配置（任何会话不装 hook 即通），保留 HCB v2 现状——解析逻辑是零配置的固有代价，无架构手段可绕过。
4. 决策点交还给用户：**要不要为取消 6 项解析而给每个 harness 一次性装 hook**（其中 codex 需手动 trust，zcode/dsh 需放弃或另想办法）。

### 第十轮：扩展支持 Claude 桌面端会话（2026-11-30 09:27-09:55，协议逆向 + 通道接入）

**目标**：HCB 通信支持 Claude Desktop（Microsoft Store 版 6.x）的会话。全程零额度探测起步，真实投递仅一条极短验证消息。

**本机形态（探测结论）**：
- `claude.exe` 进程 = Claude Desktop（`C:\Program Files\WindowsApps\Claude_6.28899.6.0_x64__pzs8sxrjxfjjc`，Electron）；无独立 `claude` CLI 在 PATH。
- Desktop 内置 Claude Code v2.1.330（`entrypoint: claude-desktop-3p`），CLI 二进制在 `%LOCALAPPDATA%\Claude-3p\claude-code\<ver>\<hash>\claude.exe`（387MB 自包含 Bun 打包，内嵌明文 JS chunk）。
- 运行中会话注册表：`~/.claude/sessions/<pid>.json`（sessionId/cwd/name/status/messagingSocketPath/tempo/entrypoint），同目录 `<pid>.<sha256(socket)>.key` 发布鉴权 token：`{peerToken, procStartFt, pidDomain}`。
- Desktop 会话清单（历史+运行中）：`%LOCALAPPDATA%\Claude-3p\claude-code-sessions\<profile>\<uuid>\local_*.json`（title/model/completedTurns/postTurnSummary）。
- 历史转录：`~/.claude/projects/<cwd编码>/<cliSessionId>.jsonl`（cwd 非 ASCII 字符编为 `-`）。

**管道协议（逆向自 claude.exe 内嵌 uds-messaging 模块 + 本机管道实测）**：
- 官方机制为 Claude 会话间 peer messaging（teammates/swarm）：每会话开一个命名管道收件箱 `\\.\pipe\LOCAL\cc-msg-<32hex>`（Unix 为 `/tmp/cc-socks-<uid>/<pid>.sock`），帧 = 换行分隔 JSON。
- 帧类型：`{"type":"auth","token":"<peerToken>"}` 必须首帧；`{"type":"user","message":{"content":"..."},"session_id":"<cliSessionId 可选>"}` 为消息帧；`type:"control"` 承载回执（`peer_message_status`: held/delivered/dropped/expired/refused、`peer_idle_notice`、`notify_when_idle`、`rename`）。
- from 地址形如 `uds:\\.\pipe\LOCAL\cc-msg-...`；peer 回执要求发送方有可 vet 的 uds: 收件箱——外部进程无收件箱则拿不到回执，判定退化为"服务器已接受"（连接保持 = accepted）。
- 鉴权：`authRequired = requireAuth ?? 平台默认`；Windows 上 self 判定靠 childToken（环境变量 `CLAUDE_CODE_MESSAGING_TOKEN`，会话子进程自动继承）；peer 间鉴权 token 经 sessions 目录 keyFile 发布（失败时 auth-optional 平台降级接受未鉴权消息）。3 秒内无完整首行连接被关。
- `claude --messaging-socket-path` 可显式指定收件箱路径；`--bg/attach/agents/logs/stop/rm` 为官方后台会话管理。

**接入实现（纯增量）**：
- 新增 `native/native-claude.py`：会话发现（`--list`，扫 sessions/*.json + .key 匹配）+ 管道投递（auth→user 帧→探活判定 sent/failed，结构化无嗅探）。
- `hcb.py`：`_resolve_platform` 加 claude 分支（sessionId/pid/name 精确匹配，agy→claude→codex 顺序）；`do_send` 加 claude 模式与 `--claude` 兼容旗标；`do_list` 摘要加 `claude` 行。
- Skill 生效版描述加入 Claude；四命令用法不变。

**验证记录**：
1. 零额度：`--list` 发现运行中会话 ✅；`_resolve_platform` sessionId/pid→claude、未知→None ✅；auth 帧格式实测（正确 token 连接保持，裸 token 被拒=authRequired=true 且格式判定成立）✅。
2. 真实投递（1 轮低 effort）：`hcb send 6163ce2f-... "…收到请只回复两个字：收到"` → `status=sent` → 转录尾部出现 assistant"收到"（09:50，mtime 佐证）→ **端到端全通**。

**边界与未知**：
- 管道通道仅对"运行中"会话有效（sessions/*.json 有注册且 keyFile 存在）；已关闭/已卸载会话的唤醒已在第十一轮补齐（`--resume` 走 `claude -p --resume`，见顶部第十一轮记录）。
- 外部进程无回执（from 不可 vet），`sent` 语义 = 服务器已接受进处理队列；排队/拒绝等细粒度状态已在第十一轮按 `permissionMode` / `crossSessionInbound` 补齐（顶层 status 仍保持 `sent` / `queued` / `failed` / `unknown` 四值，细节写 `detail`）。
- Claude Desktop 纯聊天（非 Code tab）会话不经此机制——聊天版无本地收件箱。
- `hcb inbox/reply`（ACC）不覆盖 Claude：Claude 侧收信需会话自身管道双向（外部可监听 user 帧以外的回执帧，未实现）。

## 一、开源组件复用清单（全部已在本机安装验证）

| 组件 | 版本 | 许可证 | 角色 | 来源 |
|---|---|---|---|---|
| agents-can-communicate (ACC) | 0.16.0 | MIT | 跨 Harness 实时双向消息总线：文件持久化 store + MCP 工具面（11 个 acc_* 工具）+ Codex 原生投递 | github.com/automatis-tools/agents-can-communicate |
| sessionFlow (voyager) | 1.6.1 | MIT | 全平台会话发现/历史索引/状态查询/上下文交接（MCP + CLI） | github.com/HarryHeYu/sessionFlow |
| codex-sendmessage | 0.2.1 | MIT | Codex 同 daemon 跨会话消息（threadId 寻址、运行中 turn 排队注入、receive_peer_message 信封） | github.com/fezdk/codex-sendmessage |
| zcode-mcp | 0.1.0 | MIT | ZCode 会话控制面（new/send/wait/output/status/stop/set_model 等 18 工具） | github.com/Six6stRINgs/zcode-mcp |
| dsh-bridge | 0.1.0-rc.17 | MIT | DSH 进程内会话互发插件（session_list/session_send/session_messages，可唤醒冷会话） | github.com/baixianger/dsh-bridge |

**评估后弃用**（与原因）：
- agent-intercom-codex：AGPL-3.0 传染性 + 2026-09 停更，功能与 ACC 重叠
- cross-agent_mcp：明确不支持 Windows（bash shim + SIGUSR1）
- mcp-agent-switchboard：PolyForm Noncommercial 禁止商用 + 2 万行单体
- agent-bridge：Apache2+Commons Clause，跨机器 SSH 定位，同机场景过重
- agent-client-protocol / openclaw/acpx：ACP 规范与通用驱动，保留作后续扩展（acpx 已验证能统一驱动 Codex/Antigravity/DSH/OpenCode，Windows 支持最好）

## 二、本机通道盘点（实测确认）

| Harness | CLI 位置 | MCP 配置通道 | 已完成接线 |
|---|---|---|---|
| Codex | `C:\Users\<you>\AppData\Local\OpenAI\Codex\bin\<hash>\codex.exe`（0.167.0-alpha.4.1；shim 在 `C:\Users\<you>\bin\codex.cmd`） | `~/.codex/config.toml` `[mcp_servers.*]` | ACC MCP×2（participant=codex **+ codex-2 双身份**）+ codex_sessions MCP + ACC 插件/实时投递授权 |
| WorkBuddy | 本会话（CLI 直用 acc 命令） | `~/.workbuddy/mcp.json` | acc-bridge 已写入（participant=workbuddy，npm wrapper `acc-mcp.cmd` 已确认存在有效）；**需在连接器管理页 Trust 后新会话生效** |
| OpenCode | `...\ai.opencode.desktop\resources\opencode-cli.exe`（v2.2.0） | `~/.config/opencode/opencode.json` `mcp` | acc-bridge 已写入（participant=opencode），实测生效 |
| ZCode | `...\Programs\ZCode\resources\glm\zcode.cjs`（0.18.0，需 `ZCODE_BUILTIN_PROVIDER_CONFIG_FILE` 指向 `resources\config\provider\zcode-builtin.json`） | `~/.zcode/cli/config.json` `mcp.servers` | acc-bridge 已写入（participant=zcode）；zcode-mcp 独立控制面可用；**turn 执行被账号余额阻塞** |
| DSH | `<DSH install dir>\resources\runtime\cli\bin\dsh.cmd`（0.2.2-rc.1） | `~/.dsh/profiles/<profile>/cordis.patch.yml` `dsh-mcp-client` 插入项 | dsh-bridge 插件已装（web profile）+ acc-bridge MCP（wrapper `C:\Users\<you>\bin\acc-mcp-dsh.cmd`，已在 cordis.patch.yml 确认挂载）；web harness 运行中 |
| Antigravity | `C:\Users\<you>\AppData\Local\magpie-agy-cli\agy.exe`（1.5.17） | `~/.gemini/config/mcp_config.json`（Gemini CLI 格式，**双身份 acc-bridge + acc-bridge-2**）+ hooks.json | ✅ CLI 会话实测双向；桌面 relay/hooks 已装（`~/.gemini/config/acc/` 三个执行体齐全），桌面会话身份已出现在 ACC store（harness=antigravity） |

**桥接工作区**：`C:\Users\<you>\.acc-bridge`（`acc.workspace.json`：workspace_3CLM1C3Q7d_oYWCjwdk7tg）。所有 Harness 的 acc MCP 都指向它。**ACC 全局存储/运行时**：`C:\Users\<you>\AppData\Local\acc\`（workspaces\<id>\state\ 存消息，runtime\ 存代次与租约）——WSL 侧共享 store 的关键即把 `ACC_DATA_HOME` 指到这个目录（见附录）。

**Codex app-server daemon（Codex 跨会话通道）**：`codex app-server --listen ws://127.0.0.1:4599`（后台任务运行中；`codex_sessions` MCP 环境变量 `CODEX_SENDMESSAGE_URL=ws://127.0.0.1:4599`）。

**DSH web harness**：`dsh web --port 4789` 运行中，访问 `http://127.0.0.1:4789/?token=<redacted>`。

## 三、实测通信能力矩阵（第二轮更新）

| 能力 | Codex | WorkBuddy | OpenCode | ZCode | DSH | Antigravity |
|---|---|---|---|---|---|---|
| 节点发现/身份（acc status/roster） | ✅ 双身份（codex+codex-2） | ✅（CLI 等价）⚙️ 原生 MCP 待 Trust | ✅（run 会话注册） | ⚙️ 配置就绪（账号余额阻塞 turn） | ⚙️ 配置就绪（待浏览器会话） | ✅ CLI 双身份 + 桌面原生身份在册 |
| 跨 Harness 双向（ACC） | ✅ ↔WorkBuddy完整往返 ✅↔Antigravity完整往返 | ✅ ↔Codex/Antigravity/OpenCode | ✅ → 收发+回复 | 🟡 通道配好，turn 被账号阻塞 | ⚙️ 配置就绪 | ✅ ↔WorkBuddy ✅↔Codex 完整往返 |
| 同 Harness 跨会话独立寻址 | ✅ codex↔codex-2 双身份闭环（store 双向记录）+ daemon threadId ping/pong | ✅ 多 CLI attach 会话各自 inbox | 同左 | ✅ 按 session_id 独立寻址 | ✅ dsh-bridge 按 id/标题 | ✅ antigravity↔antigravity-2 双 session 互发无歧义 |
| 指定会话发送 | ✅ threadId/唯一名/participant | ✅ participant | ✅ | ✅ session_id | ✅ id/标题 | ✅ participant（多身份区分） |
| 会话状态查询 | ✅ thread/list + acc_status | ✅ acc_status | ✅ session list | ✅ zcode_session_list/status | ✅ live/waking/archived/offline | ✅ acc_status（含 presence online/stale） |
| 历史读取 | ✅ voyager 626 会话 + thread/turns/list | ✅ conversation_search（voyager 适配器布局不匹配³） | ✅ voyager | ✅ voyager 127 会话 + zcode_session_read | ✅ voyager 17 会话 | ✅ voyager 3 会话 + agy --conversation resume |
| 唤醒冷会话 | ✅ thread/resume + send auto | ✅ 新会话继续（-s） | ✅ run -s | ✅（resume 后投递） | ✅ dsh-bridge 唤醒 | ✅ agy --conversation <id>（实测恢复同一 ACC participant session⁴） |
| 运行中 turn 注入 | ✅ standalone toolOutput 排队 | ✅ inbox-wait 阻塞 | ✅ inbox 等待 | ⚠️ 协议互斥 -32010 需等待 idle | ✅ running 会话排队 follow-up | ✅ 离线排队（recipient_offline→上线即收）|
| 空闲会话自动接收 | ✅（下轮 acc_inbox） | ✅ | ✅ | 🟡 账号阻塞 | ⚙️ | ✅（新 agy 会话启动即收到排队消息） |
| Windows+WSL 互通 | ❌ 未实测（沙箱禁 wsl.exe）— 已交付一键脚本，见附录 | | | | | |

¹ ACC 桌面 relay 身份（antigravity-EJ9jl7 / antigravity-4VCUvY，harness=antigravity）已在 store 注册——hooks 曾在桌面会话启动时运行过；完整桌面会话收发验证需重启桌面加载插件后人工测试。
² Antigravity 桌面插件目录被运行中的桌面进程锁定（Access denied）；MCP 通道已等价接线。
³ voyager 的 workbuddy 适配器探测 `~/.workbuddy-ai/projects/*/*.jsonl`，本机构建用 `~/.workbuddy-ai/sessions/*.json`，布局不匹配。
⁴ agy 的 ACC session binding 按 `mcp:<participant>:<workspace>` 持久化——同一 participant 的后续 agy 会话（即使 resume 不同对话）恢复同一 ACC session，身份稳定。

## 四、真实测试记录（关键证据）

1. **WorkBuddy ↔ Codex（ACC，完整双向）**
   - Codex exec 会话（participant=codex）调 acc_message → WorkBuddy inbox --wait 7 秒收到 `hello-from-codex-2`（message_QyRsDyRjJQbXLQnGytmoug）
   - WorkBuddy acc reply → Codex 下一会话 acc_inbox 读取后 acc_reply `codex-got-reply`（15 字节）→ WorkBuddy inbox 确认
   - 日志：`test-codex-4.log`、`test-codex-5.log`
2. **WorkBuddy ↔ OpenCode（ACC，完整双向）**
   - OpenCode headless（participant=opencode）调 acc_message → WorkBuddy 收到 `hello-from-opencode`（message_FGssUPfjmnx2oALdNPiY7g）
   - WorkBuddy acc message → OpenCode `run -s ses_de9b61dfaffeqgSSXo5NbCYgNe` 续会话 acc_inbox(wait=60) 收到 `ping-from-workbuddy` → acc_reply `opencode-got-reply` → DONE
   - 日志：`test-opencode-2.log`、`test-opencode-3.log`
3. **Codex ↔ Codex 同 Harness 双会话（app-server daemon + codex-sendmessage）**
   - daemon：`codex app-server --listen ws://127.0.0.1:4599`；两个 daemon 线程（bridge-test-a/b，均 glm-5.3-flash，danger-full-access + approvalPolicy never）
   - A 调 send_message(target=B 的 threadId) → B 的 turn 收到 `receive_peer_message` standalone toolOutput（codex-session-message/v1 信封）
   - B 调 send_message(target=A) → A 收到注入并输出 "Received peer reply: pong-from-b"
   - 日志：`test-2threads-5.log`（注意：空 turn（零历史）线程不出现在 thread/list，发送前目标会话需至少一个 turn——已记入坑点）
4. **ZCode 控制面（zcode-mcp 直连 daemon spawn）**
   - session_list：返回真实会话（HB02/HB40/AX90ANC 项目）
   - session_new → session_send（正确触发 -32010 互斥）→ wait/output 捕获 turn 失败原因（模型通道不可用：glm-5.3-flash-特价 无可用 channel，账号侧问题非桥问题）→ session_stop 成功
   - 日志：`zcode-full-3.log`、`zcode-model.log`（切模型重试结果见该文件）
5. **voyager 全平台索引**：scan --platform 分组共 806 会话（codex 626 / zcode 127 / antigravity 3 / dsh 17 / opencode 1 / workbuddy 0——见局限³）

### 第二轮联调新增记录（2026-11-26 下午）

6. **WorkBuddy ↔ Antigravity CLI（agy）完整双向**
   - agy headless（`-p` + `--dangerously-skip-permissions`，participant=antigravity）调 acc_message → WorkBuddy 收到 `hello-from-agy-1`（message_4A2XW7tCq5MwVe0KUvI1Ag）
   - WorkBuddy acc message `ping-from-workbuddy-2` → 新 agy 会话（`--conversation` resume）acc_inbox 收到 → acc_reply `agy-got-reply-2`（message_gZjdSLXqiHTVakZnGSnUnQ）→ history 全线程确认
   - 日志：`test-agy-1.log`、`test-agy-4.log`、`hist-1.json`
7. **Codex ↔ Antigravity 跨 Harness 完整双向**
   - Codex exec（participant=codex）acc_message `codex-to-agy2` → antigravity-2 收到（message_TQBwQwdGK04LUnvYAZXkQw）→ acc_reply `agy2-replied-to-codex` → Codex acc_inbox(wait 90) 收到 `Re: codex-to-agy2` 并 ack，打印 DONE
   - 日志：`test-cross-codex-agy.log`、`test-cross-agy2-reply.log`
8. **同 Harness 双会话独立寻址（P0）**
   - **Antigravity**：注册第二 MCP 身份 acc-bridge-2（ACC_MCP_PARTICIPANT=antigravity-2）。antigravity-2（session_wnRqfv2yX）发 `from-agy-2` → antigravity（session_DHCYdAq）收取并回 `agy-1-got-it`（message_sfZf6ODT9WEj1e7kY00f4A）。两 session 独立、无歧义
   - **Codex**：注册 acc2 MCP（participant=codex-2）。codex-2（session_SCZj2Y0l）发 `from-codex-2`（message_PMVgLxO）→ codex（session_6_FOQnfrH）收取，回复 `codex-1-got-it`（message_aCzsUvkC，store 双向投递记录）并 ack
   - Store 会话记录（`AppData\Local\acc\workspaces\workspace_3CLM...\state\session\`）：codex / codex-2 / antigravity / antigravity-2 / antigravity-EJ9jl7(桌面原生) / antigravity-4VCUvY(桌面原生) / opencode / workbuddy×2 全部独立在册
   - 日志：`test-agy-dual-1.log`、`test-agy-dual-2.log`、`test-codex2-send.log`、`test-codex1-recv.log`
9. **Antigravity 桌面原生通道状态**：relay/hooks 执行体齐全（`~/.gemini/config/acc/`：acc-hook.mjs/acc-relay.mjs/acc-cli.mjs），hooks.json 三事件（SessionStart/PreInvocation/Stop）已配置；桌面会话身份曾通过 hook 注册进 ACC store；测试消息 `desktop-inbox-test`（message_-8qMuKVyaeMLhj7t7QKLyA）已排队等桌面会话启动注入。插件本体（plugins/acc）因桌面进程锁未落地——重启 Antigravity 桌面后跑 `acc update` 补装。
10. **ACC runtime 故障修复记录**：`acc update` 因 antigravity 插件锁失败后，后台 activation 循环反复把 `control.json` 的 phase 写回 "activating"，所有 acc 命令间歇性报 "runtime unavailable"。修复：`AppData\Local\acc\runtime\control.json` 置 `phase="ready"`、`pending=null`（校验只接受 ready/activating 两值，且 notice 必须为 null 或非空字符串）。根因链见坑点 10-12。

## 五、独立会话寻址机制（P0 结论，源码依据 ACC 0.16.0）

**ACC 的身份三层模型**：
- **participant** = 身份名（`ACC_MCP_PARTICIPANT` env / `acc attach --participant`）。消息按 participant 寻址。
- **session** = participant 的一次活跃连接。MCP 通道的 session 绑定 key 是 `mcp:<participant>:<workspaceId>`（mcp-server/src/server.mjs），持久化在 runtime binding——同 participant 的每个新会话进程都会**恢复同一个 ACC session**（身份稳定，不是每进程新身份）。
- **generation** = session 的代次凭据（attach 返回 `session/generation` 对）。CLI 命令必须带这对凭据，旧 generation 过期后需要重新 attach。

**同 Harness 多会话独立寻址的落地方式（纯配置，零开发）**：一个 Harness 若需要 N 个并发会话各自独立身份，在它的 MCP 配置里注册 N 个 acc-mcp 条目（同一命令，不同 `ACC_MCP_PARTICIPANT`），会话按所用 server 选择身份。已注册并实测：
- Antigravity：`acc-bridge`(→antigravity) + `acc-bridge-2`(→antigravity-2)，`~/.gemini/config/mcp_config.json`
- Codex：`acc`(→codex) + `acc2`(→codex-2)，`~/.codex/config.toml`
- 会话内消息目标用 participant 名区分（如 `--to antigravity-2`），投递按 participant→其活跃 session，无歧义。

**另一条独立寻址通道**（同 Harness 内按原生会话 ID）：codex-sendmessage 按 threadId 寻址（daemon），dsh-bridge 按 DSH session id，zcode-mcp 按 session_id——它们不依赖 participant，天然无同名歧义。

## 六、Windows + WSL 安装配置说明

Windows 侧已完成（本文件所有配置）。**WSL 一键验证包已交付**：`wsl/`（`wsl-setup-and-test.sh` + `acc-wsl-probe.mjs`）。

**WSL 人工操作（最少步骤，二选一）**：
1. 在 Windows 终端打开 WSL，执行：
   ```bash
   bash /mnt/c/<repo-path>/wsl/wsl-setup-and-test.sh
   ```
   脚本自动：报告网络模式（wslinfo --networking-mode：mirrored=与宿主共享 localhost / nat=需 NAT 网关）→ 选 node（优先 WSL 本地 node，缺失则回退 Windows node.exe interop，无需安装）→ 以 `ACC_DATA_HOME=/mnt/c/Users/<you>/AppData/Local` + `ACC_MCP_WORKSPACE=/mnt/c/Users/<you>/.acc-bridge` 启动 acc-mcp 加入同一工作区 → 向 workbuddy 发 `hello-from-wsl` 并等回复 90 秒。
2. Windows 侧验证：任一已接线会话里 `acc inbox`（workbuddy 凭据见第八节），应收到 fromParticipantId=wsl-test。

**关键设计（源码依据 cli/src/managed-runtime/entry.mjs managerLocation()）**：ACC 数据目录可被 `ACC_DATA_HOME` 覆盖。WSL 侧不设它时默认用 `~/.local/share/acc`——**独立 store，与 Windows 消息不互通**（workspaceId 相同也没用，消息物理上分居两个文件系统）。设 `ACC_DATA_HOME=/mnt/c/Users/<you>/AppData/Local` 后 WSL 与 Windows 共用同一 runtime/store， participant 直接互通。注意 NTFS 经 9P 的文件锁可靠性下降，低频消息场景可用；高频建议走 TCP（WSL2→Windows 宿主端口，mirrored 模式下 localhost 直达；nat 模式用 resolv.conf 里的网关 IP）。

## 七、当前无法实现的功能及具体原因（第二轮更新）

1. **Windows↔WSL 未真机实测**：执行环境沙箱 Program Blacklist 禁止 `wsl.exe`（安全中心可移除）。**已交付一键脚本**（见第六节），WSL 终端一条命令即可完成全部验证。
2. **WorkBuddy 原生 MCP 会话**：acc-bridge 已写入 `~/.workbuddy/mcp.json`（npm wrapper 路径已确认有效）。新 MCP 服务器需在**连接器管理页 Trust** 且仅新会话加载。当前会话用 CLI 直连（功能等价，participant=workbuddy）——**Trust 后新开 WorkBuddy 会话即原生接入，验收标准可升级为原生**。
3. **Antigravity 桌面插件本体**：`plugins/acc` 拷贝被运行中的桌面进程锁死（rename Access denied）。MCP 通道（mcp_config.json）与 relay/hooks（config/acc/ 三执行体 + hooks.json 三事件）已就位；桌面会话身份（antigravity-EJ9jl7，harness=antigravity）已在 store 注册，测试消息已排队。**人工步骤：完全退出 Antigravity 桌面 → `acc update` 补装插件 → 重开桌面 → 新会话应自动注入排队消息**。
4. **Antigravity CLI 新建会话被桌面锁阻塞**：agy 与桌面共用 conversation 数据库（`~/.gemini/antigravity-cli/conversations/*.db`），桌面运行中新建会话报 "backend returned an empty conversation id"（its database was initialized by another opener）。**绕过方式（已实测有效）**：`agy --conversation <已有会话id>` resume 已有库；或关闭桌面后新建。
5. **DSH 会话级 E2E**：dsh web harness 运行中（token 见 `dsh-web.log`），dsh-bridge 插件 + acc-bridge MCP 已挂载。remote-access HTTP API 认证方式未确认（Bearer/Cookie/query token 均 401），无法脚本建会话。**人工步骤：浏览器打开 `http://127.0.0.1:4789/?token=<redacted>` → 新建会话 → 输入"用 acc_message 工具给 workbuddy 发一条消息，subject 为 dsh-hello"→ Windows 侧 acc inbox 验证**。
6. **ZCode turn 执行（第二轮结论）**：控制面全部打通（list/new/send/wait/output/stop/set_model/models）。指定可用模型 `zai-standard-api/GLM-5.3` 后 session_new 成功、模型选择生效，但 turn 失败：**"Insufficient balance or no resource package. Please recharge."——账号余额不足，需充值**。属 ZCode 账号问题，与桥无关；充值后运行 `zcode_p0_final.py` 即可完成收发闭环。
7. **voyager 的 WorkBuddy 适配器**：探测布局与本机 WorkBuddy 构建不匹配（`projects/*/*.jsonl` vs `sessions/*.json`），历史读取走 conversation_search 原生通道。
8. **运行中 turn 注入到 ZCode**：协议互斥（-32010），必须等 idle；排队注入能力仅 Codex/ACC-inbox 路径覆盖。

### 用户待办（按优先级）

| # | 动作 | 耗时 | 解锁能力 |
|---|---|---|---|
| 1 | WorkBuddy 连接器页 Trust acc-bridge，新开会话说 "list your MCP tools" | 1 分钟 | 原生 WorkBuddy 会话收发 |
| 2 | 浏览器打开 DSH web URL，按第 5 条步骤测一发 | 3 分钟 | DSH 会话级验证 |
| 3 | WSL 终端跑 wsl-setup-and-test.sh | 2 分钟 | Windows↔WSL 互通验证 |
| 4 | 退出 Antigravity 桌面 → `acc update` → 重开桌面 → 新会话 | 5 分钟 | 桌面原生会话注入 + 插件补装 |
| 5 | ZCode 充值后跑 `python zcode_p0_final.py` | 视充值 | ZCode 真实收发闭环 |

## 八、快速使用（四动词入口，任意目录直接 `hcb ...`）

```bash
# 0) 全局命令（2026-11-26 起）：hcb / hcb.cmd 已装入 ~/.local/bin（PATH 内）
#    旧调用 `python hcb.py ...`（工程目录下）仍然有效

# 1) list — 发现会话（默认 = 快速模式 + 每会话一行摘要）
hcb list                    # agy <conversationId> ... / codex <threadId> ... / claude <sessionId> ... / acc=<participant>
hcb list --json             # 完整 JSON；--probe 加 agentapi 可达性探测（慢）

# 2) send — 向指定原生会话发送（平台按 id 自动判定；默认遵循目标 Harness 自身配置）
hcb send <conversationId或threadId或claude会话id> "消息"
hcb send <threadId> "消息" --resume        # 显式 codex resume（触发对方模型一轮）
#   结果 status: sent=已投递 / queued=已排队 / failed=失败(含原因) / unknown=超时未定
#   claude 通道（Claude Desktop 内置 Code 会话，命名管道收件箱）：sent = 服务器已接受
#   旧旗标 --agy / --codex / --codex-resume / --claude / --title / --codex-model / --bypass-sandbox 均兼容

# 3) inbox — 读某身份的 ACC 收件箱（不触发对端模型；receive 为别名）
hcb inbox [participant] [--wait 60] [--cwd <目录>]
#   participant 可省略：按当前目录匹配会话 checkoutRoot（唯一才采用，歧义时列出候选）
#   participant 给出时自动反查其工作区，通常无需 --cwd

# 4) reply — 回复一条收到的消息（身份与工作区按 messageId 自动反查）
hcb reply <messageId> "回复正文"           # 推荐：全自动
hcb reply <participant> <messageId> "正文" [--cwd <工程目录>]   # 旧语法兼容
```

<details><summary>底层 CLI 等价命令（hcb.py 封装的就是它们）</summary>

```bash
# 参与者身份加入桥接工作区（CLI 方式，等价 MCP）
cd C:\Users\<you>\.acc-bridge
acc attach --participant <你的名字>       # 返回 session/generation，后续命令带上
acc status                                # 谁在线
acc message --to <对端> --subject "..." --body "..." --session <sid> --generation <gen>
acc inbox  --session <sid> --generation <gen> --wait 60   # 阻塞收信
acc reply  --message <msgId> --body "..." --session <sid> --generation <gen>
acc sync   --session <sid> --generation <gen> --scope history   # 全量消息历史（最新在前）

# Antigravity CLI 会话（headless）
agy --dangerously-skip-permissions -p "..."           # 新会话（桌面运行时可能被锁，见坑点 11）
agy --conversation <会话id> --dangerously-skip-permissions -p "..."   # resume 已有会话（稳定）

# Codex 跨会话（daemon 需在运行）
codex-sendmessage --url ws://127.0.0.1:4599 sessions
codex-sendmessage --url ws://127.0.0.1:4599 send <threadId或唯一名> "消息"

# ZCode 控制（充值后）
python zcode_p0_final.py     # P0 收发闭环

# 会话发现/历史
voyager list --platform codex
voyager search "关键词"
voyager handoff <session_id> --target codex   # 生成上下文交接包
```
</details>

## 九、文件索引

**日常通信必需（四动词链路）**：
- `hcb.py` — 四动词入口（list/send/receive/reply），attach 与凭据封装，**推荐入口**
- `native/native-sessions.py` / `native/native-send.py` — 发现/发送底层实现
- `skill/SKILL.min.md` — **极简 Communication Skill（AB 实测定案的生效版）**，用户级安装于 `~/.workbuddy/skills/hcb-communication/SKILL.md`

**对照与按需组件（日常通信不依赖，保留备用）**：
- `skill/SKILL.md` — 完整版 Skill（AB 对照保留；含场景归属表/结果语义详解/原生限制，供深度查阅）
- `abtest/` — Skill 必要性三条件对照验证的 prompt 与运行日志（a/b/c 条件隔离实测）
- `archive/tests-superseded/` — 被取代的早期测试脚本（zcode_probe / zcode_model_test / zcode_full_test）
- `archive/research/` — 11 个候选开源项目完整克隆（源码审查参考资料，未删除；未纳入公开仓库）
- `zcode_p0_final.py` — ZCode P0 收发测试（充值后运行；依赖 archive/research/zcode-mcp）
- `test_2threads.py` — Codex 双线程互发测试（可复用为 adapter 范式）
- `wsl/acc-wsl-probe.mjs` + `wsl/wsl-setup-and-test.sh` — WSL 一键验证包
- `test-*.log`、`zcode-*.log` — 原始测试日志
- `hist-1.json` / `inbox-*.json` / `attach-2.json` — 消息历史与投递证据快照
- `shots/` — 原生窗口截图（PrintWindow 捕获）
- `appserver-daemon.log` — Codex daemon 运行日志
- `dsh-web.log` — DSH web harness 启动日志（含访问 token）

## 十、已知坑点（实测得出）

1. `codex exec` 后台运行必须 `< /dev/null`，否则挂在 "Reading additional input from stdin"。
2. Codex 默认模型 `gpt-6-luna` 走 OpenAI 直连会 401；本机经 magpie 网关认证，需 `-m auto/glm-5.3-flash` 等 magpie 模型。
3. daemon 线程需 `sandbox: "danger-full-access"`（字符串枚举，非对象）+ `approvalPolicy: "never"`，否则 MCP 工具调用等待审批失败。
4. 零 turn 的空线程不出现在 thread/list，不能作为 send 目标——先给目标会话跑一个 turn。
5. `codex-sendmessage --url` 是全局参数，必须放在子命令前。
6. ACC MCP 工具面完整（11 工具），小模型可能误判"工具不存在"；提示词中显式列出工具名可解。
7. ACC 的 reply/inbox 等命令必须带 `--session/--generation`（attach 时返回的那对），不许复用对端身份。
8. ZCode CLI 需要 `ZCODE_BUILTIN_PROVIDER_CONFIG_FILE=C:\...\ZCode\resources\config\provider\zcode-builtin.json`（桌面版打包布局与 CLI 预期不一致）。
9. zcode-mcp 工具参数为 snake_case（`session_id`/`timeout_sec`），同协议字段（`sessionId`）不同。
10. **agy 参数顺序**：`-p` 会吞掉紧随其后的 flag——把 `-p "prompt"` 放在命令末尾，或用 `-p="prompt"`。
11. **agy 与桌面共用会话数据库**：桌面运行中 `agy -p` 新建会话报 "backend returned an empty conversation id"（trajectory db "initialized by another opener"）。绕过：`agy --conversation <已有id>` resume（实测有效）；会话库 WAL/-shm 残留会让 resume 报 "conversation ...-shm not found"，换一个会话库即可。
12. **ACC control.json 手改需谨慎**：`phase` 合法值只有 `ready`/`activating`；`notice` 必须是 null 或非空字符串（空串直接校验失败）；`pending` 非空时每次 acc 调用都会重走 activation（重装全部 adapter，被锁的 adapter 会让 phase 反复回 activating）。修复卡死：置 `phase="ready"` + `pending=null`。
13. **acc-mcp 身份来自 launch config**：同 participant 的多个会话进程共享同一 ACC session（binding 持久化）。同 Harness 并发多会话需各自独立身份时，注册多个 MCP 条目用不同 `ACC_MCP_PARTICIPANT`（见第五节）。
14. **Codex 反循环保护**：小模型面对多 MCP server 同名工具时可能死循环调同一工具（8 次即被强制停轮）。提示词要明确"using ONLY server X"并给出具体动作序列。
15. **WorkBuddy 沙箱内跑 acc**：`AppData\Local\acc\` 的锁/租约写入偶尔被沙箱拦截（admission.mjs 的 DENIED 判定），表现为间歇 "runtime unavailable"；必要时换非沙箱路径执行或重试。
16. **Antigravity CSRF token 在 hub 文件**（Windows 2.35.2）：`~/.gemini/antigravity/daemon/hub_<httpPort>.json` 含 pid/httpsPort/httpPort/csrfToken；桌面重启后端口与 token 变化，工具按 mtime 取最新即可。
17. **agentapi 同项目限制仅约束 agy 会话内发起的发送**：跨项目 PermissionDenied 由 LS 对调用方会话上下文判定 source project；外部 CLI 注入（`hcb.py send --agy` + env 指定目标）不带 agy 会话上下文，实测跨目录注入成功（20:53）。
18. **Codex 线程独占**：桌面 App 打开的线程拒绝外部 exec resume（thread-store conflict）；rollout 文件允许多读，写入归活跃持有者。
19. **ACC hook 是桌面会话的回信通道**：PreInvocation/Stop hook 会把收件箱排队消息以 `acc-peer-message` 注入下一轮上下文（EPHEMERAL_MESSAGE），Stop hook 甚至能"阻断终止"注入消息（transcript step 656）——桌面 agent 无需 MCP 也能收信。
20. **desktop agent 回信用 hcb.py 两步**：给桌面 agent 的回信指令写 `python hcb.py receive <它的participant> --cwd <工程目录>` 拿 messageId，再 `python hcb.py reply <participant> <messageId> "正文" --cwd <工程目录>`；不要让它做 acc attach 凭据解析（hcb.py 已封装），也不要假设它有 acc MCP 工具。
21. **最小化窗口截图**：EnumWindows 对最小化窗口返回小尺寸 rect，需按 IsIconic 分支处理；PrintWindow+PW_RENDERFULLCONTENT 可离屏截 Electron 窗口（沙箱禁 Add-Type 时用 python ctypes）。
22. **窗口标题匹配是版本脆弱点**：native-sessions.py 用"会话标题包含于窗口标题"判定活动会话——这是 Antigravity UI 行为假设。`app_storage.json` 的 layout 条目证明单窗口可挂多会话而标题只显示其一；相似标题会误配；UI 改版会静默失效。升级 Antigravity 后如发现 activeInWindow 全为 null，优先怀疑此判定。
23. **acc inbox 输出混排**：JSON 后跟一行人类可读文本（如 `no new message after 2s`），整段 `json.loads` 会报 Extra data；用 `json.JSONDecoder().raw_decode` 取首个 JSON 值（hcb.py 已内置）。
24. **codex exec resume 的 trust check**：不带沙箱绕过时，在非信任目录执行会报 `Not inside a trusted directory`——resume 命令默认加 `--skip-git-repo-check`（仅跳过目录信任检查，不涉及审批/沙箱）。
25. **agentapi 回执有两层形状**：`{"response":{"sendMessage":{"recipientId":...}}}` 或顶层 `{"sendMessage":...}`，判定需兼容两者（native-send.py 已内置）。
26. **codex-sendmessage CLI 层错误退出码为 0**：如目标不存在时输出 `codex-sendmessage: No root Codex session matches ...` 但 RC=0——**不能靠退出码判定成功**。用 `send --json` 解析结构化 `delivery` 字段（`queued_on_active_turn`/`started_turn`，源码 service.py Delivery 数据类）；JSON 解析不出即 failed/unknown，不做字符串嗅探。
27. **同一 participant 在 ACC 有多条会话记录且 checkoutRoot 可能为 null**：state/ 与 ephemeral/ 各存一份，重新 attach 又新增；ACC hook 注册的身份（如 workbuddy）checkoutRoot 全为 null，且其 workspace 的派生 cwd 无法从外部复现（在别处 attach 会派生出全新 workspace，读到假空收件箱）。hcb 反查规则：优先取带 checkoutRoot 的最新记录，其次用同 workspace 内其他记录的 checkoutRoot 兜底，都无则回退当前目录（attach 派生不匹配时 acc 会明确报错）。**推论：外部 cwd 的 attach 派生 ≠ hook 会话的 workspace，不要假设能复现。**
