# 贡献指南（Patchbay）

本文件是仓库级细则。按《开发、Git 提交与维护更新规范 v1.4》第 1 章“仓库级细则优先于通用默认值”执行；冲突时以本文件为准，但不得放宽该规范 §2 基本原则与 §13 禁止项。

## 稳定分支与工作分支

- 稳定分支：`main`。
- 禁止直接在 `main` 上开发。每个变更先从最新 `main` 创建短期分支：
  - `feature/<name>`、`fix/<name>`、`refactor/<name>`、`docs/<name>`、`test/<name>`、`chore/<name>`。
- 分支完成后切回 `main`，保留合并提交：

  ```text
  git merge --no-ff -m "merge(<scope>): <branch> → main"
  ```

  不使用 squash、rebase 或 fast-forward 抹平分支拓扑。
- 合并后在 `main` 重跑门禁，通过后删除已合并分支（`git branch -d <branch>`）。

## Scope 白名单

提交标题的 `scope` 只允许：`core`、`cli`、`sessions`、`send`、`claude`、`harnesses`、`room`、`wsl`、`test`、`docs`。

新增 scope 前先更新本文件，避免同一模块出现两种叫法。

## 提交信息

标题：`<type>(<scope>): <简短变更说明>`，单行不超过 72 字符、不带句号。

- `type`：`feat`、`fix`、`docs`、`test`、`refactor`、`chore`、`perf`、`build`、`ci`、`revert`、`merge`。
- 涉及逻辑、协议、兼容性或测试基线的提交（含 `merge(...)`）正文必须包含四段：

  ```text
  影响范围：
  - <模块、CLI 入口或用户场景>

  关键决策：
  - <为何采用当前实现>
  - <兼容性与边界处理>

  验证：
  - python -m unittest discover -s tests -v
  - git diff --check
  - <实际用例数与结果>

  风险与后续：
  - <已知限制或后续任务>
  ```

- 缺陷修复先提交能复现问题的测试（`test(<scope>)`），再提交修复（`fix(<scope>)`）。

## 门禁命令

提交与合并前后至少执行：

```text
python -m unittest discover -s tests -v
git diff --check
```

补充验证按变更范围追加（`python -m py_compile`、`bash -n`、`node --check`、`python hcb.py --help` 等），并在提交正文记录实际命令与结果。

## 零第三方依赖

运行时与测试均只使用 Python 3.9+ 标准库（测试限 `unittest`、`tempfile`、`unittest.mock`）。不引入任何第三方 Python 包，也不把上游快照纳入门禁。

## 文件与提交边界

- 不提交秘密、令牌、凭据、生产数据、构建产物、临时缓存或机器专属绝对路径。
- 仓库内路径一律使用 `~`、环境变量或运行时探测动态拼接。
- 保留用户已有的未提交改动；不覆盖、不删除与任务无关的文件。

## 远端边界

日常开发与合并只在本地完成。`git push`、打版本标签与发布必须由维护者明确授权；已发布的提交、合并节点与标签不移动、不复用、不删除。

## 版本与发布

- **版本单一来源**：`hcb.py:__version__`（SemVer：`MAJOR.MINOR.PATCH`，预发布可带 `-dev` 等后缀）。版本号只在发布聚合提交中按规范 §2.5 更新；日常开发提交保持当前已发布版本号不变，不提前写入下一版本号。
- **变更记录文件**：`CHANGELOG.md`，只记录已发布版本，最新版本置于最上方。
- **发布聚合提交**：在 `main` 上单独创建，标题为 `vX.Y.Z <发布说明>`（规范 §5.1 唯一例外，不使用 `type(scope)`，单行不超过 72 字符、无句号），正文包含“影响范围 / 关键决策 / 验证 / 风险与后续”四段；只同步版本号、`CHANGELOG.md`、README、贡献规范与发布资料，不混入功能或测试代码实现。
- **标签**：发布聚合提交之后创建同名 annotated tag `vX.Y.Z`，直接指向该发布提交，tag message 与发布聚合提交标题逐字一致。
- **推送**：只有在维护者明确授权后才执行 `git push`；已发布标签不移动、不复用、不删除，发布后的更正通过新的补丁版本发布。

## 目录

| 路径 | 职责 |
|---|---|
| `hcb.py` | 四动词 CLI：`list` / `send` / `inbox` / `reply` 与身份解析 |
| `native/` | 会话发现与三条投递通道（agentapi / codex daemon / Claude 命名管道） |
| `tests/` | 标准库单测（`python -m unittest discover -s tests -v`） |
| `skill/` | 给 agent 看的通信说明（三种长度） |
| `roles/` | 两个角色提示词（用户侧 / 工程侧） |
| `wsl/` | WSL 一键验证脚本（实验性） |
| `docs/JOURNAL.md` | 工程日志与实测记录 |
