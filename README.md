# TaskPilot（任务领航员）

TaskPilot 是宿主中立的 Vibe Coding 任务队列扩展：Python 核心负责任务状态与 Git 同步，当前 IDE Agent 负责任务实施。它不启动后台 Agent，也不依赖某个项目的业务代码或门禁。

本插件为 TaskPilot 原生实现，没有外部 `SKILL.md` 来源或 logo；核心、Skill、命令、模板和双宿主安装脚本均随目录提供，没有省略的支持文件。

本目录本身是独立 Git 仓库，可整体复制或 clone；它不隶属于 TrustedPDE 或其他业务项目。

## 目录结构

```text
taskpilot/
├── .gitignore
├── .qoder-plugin/plugin.json
├── .cursor-plugin/plugin.json
├── README.md / MIGRATION.md
├── bin/taskpilot
├── commands/taskpilot.md
├── skills/taskpilot/SKILL.md
├── scripts/{task_runner,install,uninstall,_plugin_common}.py
├── templates/{taskpilot.toml,tasks.md,status.md}
└── tests/{test_taskpilot_core,test_taskpilot_plugin}.py
```

## 核心能力

- 任务与状态分文件，任务 ID 不可变、按顺序执行。
- 认领、执行、完成、失败、重试的持久状态机。
- 每次业务提交后同步远端；状态变化独立提交并推送。
- 单执行者锁、推送竞争重读和任务描述哈希避免重复执行。
- 支持十分钟空闲等待与精确的停止/恢复信号。
- 只使用 Python 3.11+ 标准库；不自动 stash、覆盖或解决冲突。

## 直接使用核心

在目标 Git 仓库根目录执行：

```bash
python /path/to/taskpilot/scripts/task_runner.py init
python /path/to/taskpilot/scripts/task_runner.py status
python /path/to/taskpilot/scripts/task_runner.py activate
python /path/to/taskpilot/scripts/task_runner.py claim
```

`init` 创建 `.taskpilot.toml`、`docs/tasks/tasks.md` 和 `docs/tasks/status.md`，拒绝覆盖已有文件。首次使用前先提交并推送这三个文件，确保当前分支已跟踪远端。

## 环境要求

- Python 3.11+；核心与安装卸载脚本只使用标准库。
- Git 2.x，当前分支非 detached HEAD，并跟踪配置的 remote upstream。
- 已配置 Git 作者身份；TaskPilot 不会修改 Git config。
- 工作区干净，没有进行中的 merge/rebase/cherry-pick。

## 安装到 Qoder

在目标项目根目录执行，安装脚本会自动探测 `qoder-cn` 或 `qoder`：

```bash
python3 /path/to/taskpilot/scripts/install.py --host qoder --scope project --repo /path/to/project
python3 /path/to/taskpilot/scripts/install.py --host qoder --scope project --repo /path/to/project --dry-run
qoder-cn plugin list --json
```

安装前先执行 `plugin validate --strict`，成功后安装并再次列出插件。`project` 是团队共享作用域，`local` 只影响当前开发者，`user` 是全局安装。脚本不会修改宿主安全策略。

卸载必须使用相同作用域：

```bash
python3 /path/to/taskpilot/scripts/uninstall.py --host qoder --scope project --repo /path/to/project
```

安装后若 Qoder 尚未发现插件，执行 `Developer: Reload Window`。

## 安装到 Cursor

Cursor 的脚本安装采用官方本地测试目录，只支持 `local`：

```bash
python3 /path/to/taskpilot/scripts/install.py --host cursor --scope local --repo /path/to/project
python3 /path/to/taskpilot/scripts/uninstall.py --host cursor --scope local --repo /path/to/project
```

- 插件复制到 `~/.cursor/plugins/local/taskpilot/`，不使用指向仓库外部的符号链接。
- 命令包装写入 `~/.cursor/commands/taskpilot.md`，指向安装后的核心脚本。
- 回执在 `~/.cursor/taskpilot/install-receipt.json`，记录版本、来源哈希、目标路径和逐文件哈希。
- 已有未托管目录、回执或命令文件时拒绝覆盖；文件被手改或回执缺失时拒绝删除。
- 安装后重启 Cursor 或执行 `Developer: Reload Window`。脚本不修改企业策略；若 Cursor 禁止本地导入，以宿主提示为准，脚本不会绕过。

Cursor 的 project/user 市场安装通过 Customize UI 完成，不由本地脚本模拟。

## 初始化项目

在目标 Git 仓库根目录执行：

```bash
taskpilot init
# 或
python3 /path/to/taskpilot/scripts/task_runner.py init
```

默认创建 `.taskpilot.toml`、`docs/tasks/tasks.md` 和 `docs/tasks/status.md`，拒绝覆盖。自定义路径：

```bash
taskpilot init --tasks planning/queue.md --status planning/state.md
```

配置示例：

```toml
version = 1
[paths]
tasks = "docs/tasks/tasks.md"
status = "docs/tasks/status.md"
[git]
remote = "origin"
[loop]
idle_minutes = 10
poll_seconds = 60
[policy]
require_clean_worktree = true
require_task_commit = true
```

路径必须位于仓库内，两个文件不能相同。首次使用前先提交并推送这三个文件，确保当前分支已跟踪远端。

## 命令

stdout 为单行 `key=value`；stderr 为 `error.code=... message=...`；无颜色。

| 命令 | 行为 |
| --- | --- |
| `init` | 创建配置与两个任务文件 |
| `status` | 只读显示配置、分支、脏状态、停止信号、当前任务和计数 |
| `activate` | 预检、同步、创建单执行者锁和受管 Hook；已有会话可恢复 |
| `deactivate` | 无执行中任务且工作区干净时清理受管 Hook 与锁 |
| `claim` | 认领首个待执行任务并推送状态 |
| `complete TASK [--note TEXT]` | 校验本人执行、任务未变和业务提交后写完成状态 |
| `fail TASK --reason TEXT` | 写失败状态并推送，不回滚文件 |
| `retry TASK` | 人工显式重试失败任务 |
| `wait --minutes 10` | 每分钟 fetch 检查远程 stop，否则等待后返回 idle |
| `hook post-commit` | 仅供受管 Git Hook 调用 |

### 任务格式

```text
TASK-0001 | 请描述需要完成的具体任务
```

只能追加新 ID，不修改、删除或重编号已有任务。状态文件由核心维护：

```text
任务ID | 状态 | 开始时间 | 结束时间 | 关联提交 | 执行者 | 备注
TASK-0001 | 待执行 | - | - | - | - | -
```

状态为 `待执行`、`执行中`、`已完成`、`失败`。时间使用本机时区，例如 `2026-11-26 15:30:00 +08:00`。

### 执行与提交

Agent 认领任务后按目标项目规则实施并验证。业务提交必须带精确 trailer：

```bash
git commit -m "feat: 实现任务" -m "Taskpilot-Task: TASK-0001"
taskpilot complete TASK-0001 --note "验证说明"
```

激活期间的受管 `post-commit` Hook 会在每次业务提交后推送并在干净工作区拉取。已有 Hook 不覆盖；状态提交不会递归触发 Hook；非激活 Hook 直接 no-op。

### 失败与重试

```bash
taskpilot fail TASK-0001 --reason "失败原因"
# 人工处理现场后重试
taskpilot retry TASK-0001
```

失败不自动回滚文件，也不自动重试。失败任务会停止循环，人工处理后重新调用 `/taskpilot`。

### 停止与恢复

远程电脑提交精确 trailer：

```bash
git commit --allow-empty -m "chore(tasks): 暂停自动执行" -m "Taskpilot: stop"
git push
```

恢复使用 `Taskpilot: resume`。普通后续提交不会隐式恢复；只有 first-parent 历史中最新的精确信号生效。等待期间每分钟 fetch 远程引用，stop 最迟约一分钟被发现；当前任务仍可完成或失败，但不会开始新任务。

### 退出码

- `0`：成功，包括 `idle` / `stopped`
- `2`：参数、格式、前置条件或状态不允许
- `3`：Git、I/O、同步或冲突失败
- `4`：已被其他执行者认领或本地会话已锁定

## 安全边界与常见问题

- 工作区不干净、detached HEAD、缺少 upstream、Git 操作未结束或已有 `post-commit` Hook 时拒绝启动。
- 不 stash、restore、clean、强推或自动解决冲突；冲突现场保留，由人工处理。
- 不打印远端 URL，不把凭据写入日志；Git 作者身份缺失时退出。
- `activate` 的持久会话在 IDE 关闭后保留；下次调用恢复同一执行者，已认领任务不会丢失。
- Cursor 卸载提示“文件已被修改”时，先人工核对回执与目标文件，不要强行删除。
- Qoder 列表按插件名与作用域精确核验；其他作用域的 taskpilot 不会误报安装成功。

## 抽取与校验

复制或 clone 整个 TaskPilot 仓库即可带走；不需要任何业务项目的 `backend/`、`frontend/`、数据库、`.env` 或门禁。迁移边界见 [MIGRATION.md](MIGRATION.md)。

在 TaskPilot 仓库根目录执行开发校验（需另装 pytest 与 Ruff，运行时核心仍只依赖标准库）：

```bash
python3 -m pytest -q tests
python3 -m ruff check .
qoder-cn plugin validate --strict .
```

create-plugin 离线校验器只接受纯 Qoder 发布包；校验时在临时副本中排除 `.cursor-plugin/`。Cursor 清单由同一测试文件做 JSON、名称与声明路径校验。每次发布前必须重新运行上述命令并取得真实通过证据，文档描述不代替门禁输出。
