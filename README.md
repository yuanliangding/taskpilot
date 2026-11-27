# TaskPilot（任务领航员）

TaskPilot 是宿主中立的 Vibe Coding 任务队列扩展：Python 核心负责任务状态与 Git 同步，当前 IDE Agent 负责任务实施。它不启动后台 Agent，也不依赖某个项目的业务代码或门禁。

本插件为 TaskPilot 原生实现，没有外部 `SKILL.md` 来源；核心、Skill、命令、模板、图标和双宿主安装脚本均随目录提供，没有省略的支持文件。

本目录本身是独立 Git 仓库，可整体复制或 clone；它不隶属于 TrustedPDE 或其他业务项目。

## 一键安装（推荐）

在目标 Git 项目根目录打开集成终端，根据网络环境选择一条命令：

```bash
# Gitee（国内推荐）
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash

# GitHub 镜像
curl -fsSL https://raw.githubusercontent.com/yuanliangding/taskpilot/main/install.sh | bash
```

安装脚本会自动探测 `qoder-cn`/`qoder`/`qodercli` 或 Cursor：Qoder 默认安装到 `user` 作用域，Cursor 使用 `local`。也可以显式指定宿主、作用域或版本：

```bash
# Qoder 全局安装
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host qoder --scope user

# Qoder 项目共享安装
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host qoder --scope project

# Cursor 本地安装
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host cursor

# 固定 tag、预览或升级
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --ref v0.3.0
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --dry-run
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --upgrade
```

重复执行不会覆盖已有安装；同版本会直接报告 `already-installed`，升级必须显式添加 `--upgrade`。Cursor 文件被手改或回执缺失时仍会拒绝覆盖。

一键安装要求 Bash、`curl`、Git 和 Python 3.11+。安装完成后，Qoder 执行 `/plugins reload` 或重启 CLI，Cursor 执行 `Developer: Reload Window` 或重启应用。

卸载 Qoder 插件：

```bash
qoder plugins uninstall taskpilot --scope user
```

卸载 Cursor 本地安装：

```bash
python3 ~/.cursor/plugins/local/taskpilot/scripts/uninstall.py --host cursor --scope local --repo /path/to/project
```

## 目录结构

```text
taskpilot/
├── .github/workflows/ci.yml
├── .qoder-plugin/plugin.json
├── .cursor-plugin/plugin.json
├── README.md / MIGRATION.md / CHANGELOG.md / LICENSE
├── install.sh
├── assets/{logo,showcase}.svg
├── bin/taskpilot
├── commands/taskpilot.md
├── skills/taskpilot/SKILL.md
├── scripts/{task_runner,task_routing,install,uninstall,package,_plugin_common}.py
├── templates/{taskpilot.toml,tasks.md,status.md,agents.toml,routing.toml}
└── tests/{test_taskpilot_core,test_taskpilot_routing,test_taskpilot_plugin,test_install_shell,test_package}.py
```

## 核心能力

- 任务与状态分文件，任务 ID 不可变；在满足路由约束的任务中按文件顺序执行。
- 状态持久化任务描述 SHA-256、稳定工具编号与候选登记。
- 工作目录声明工具、模型、能力与错峰时间窗口，领取前执行硬约束过滤。
- 登记推送成功后才能认领，认领推送成功后才允许实施。
- Git compare-and-swap 状态发布、重复登记确定性消歧，避免多工具重复执行。
- 每次业务提交后同步远端；状态变化独立提交并推送。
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

`init` 创建 `.taskpilot.toml`、`taskpilot/tasks.md`、`taskpilot/status.md`、`taskpilot/agents.toml` 和 `taskpilot/routing.toml`，拒绝覆盖已有文件。`taskpilot/` 是仓库根目录下的可提交工作目录；配置或任务文件被 `.gitignore` 忽略时拒绝初始化。首次使用前先提交并推送这些文件，确保当前分支已跟踪远端。

## 环境要求

- Python 3.11+；核心与安装卸载脚本只使用标准库。
- Git 2.x，当前分支非 detached HEAD，并跟踪配置的 remote upstream。
- 已配置 Git 作者身份；TaskPilot 不会修改 Git config。
- 工作区干净，没有进行中的 merge/rebase/cherry-pick。

## 安装到 Qoder

推荐使用上方的一键安装。若从源码手动安装，在目标项目根目录执行，安装脚本会自动探测 `qoder-cn`、`qoder` 或 `qodercli`：

```bash
python3 /path/to/taskpilot/scripts/install.py --host qoder --scope project --repo /path/to/project
python3 /path/to/taskpilot/scripts/install.py --host qoder --scope project --repo /path/to/project --dry-run
python3 /path/to/taskpilot/scripts/install.py --host qoder --scope project --repo /path/to/project --upgrade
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

默认创建 `.taskpilot.toml`、`taskpilot/tasks.md`、`taskpilot/status.md`、`taskpilot/agents.toml` 和 `taskpilot/routing.toml`，拒绝覆盖。自定义路径：

```bash
taskpilot init --tasks planning/queue.md --status planning/state.md
```

配置示例：

```toml
version = 1
[paths]
tasks = "taskpilot/tasks.md"
status = "taskpilot/status.md"
[git]
remote = "origin"
[loop]
idle_minutes = 10
poll_seconds = 60
[policy]
require_clean_worktree = true
require_task_commit = true
```

路径必须位于仓库内、不能被 Git 忽略，四个数据文件路径必须互不相同。未显式配置 `paths.agents`、`paths.routing` 时，它们默认位于任务文件同目录。已有项目继续使用 `.taskpilot.toml` 中的旧路径，无需迁移目录；缺少两个路由文件时保持旧行为。首次使用前先提交并推送初始文件，确保当前分支已跟踪远端。

## 命令

stdout 为单行 `key=value`；stderr 为 `error.code=... message=...`；无颜色。

| 命令 | 行为 |
| --- | --- |
| `init` | 创建配置、任务、状态与两个路由文件 |
| `status` | 只读显示配置、分支、脏状态、停止信号、当前任务和计数 |
| `activate` | 预检、同步、创建单执行者锁和受管 Hook；已有会话可恢复 |
| `deactivate` | 无进行中任务且工作区干净时撤回本人就绪登记，再清理 Hook 与锁 |
| `claim` | 按工具、模型、能力和时间窗口过滤；先登记并推送，再认领并推送 |
| `complete TASK [--note TEXT]` | 校验本人执行、任务未变和业务提交后写完成状态 |
| `fail TASK --reason TEXT` | 写失败状态并推送，不回滚文件 |
| `retry TASK` | 人工显式重试失败任务 |
| `wait --minutes 10` | 同步并检查 stop 与下一执行窗口，按最近时间点唤醒 |
| `hook post-commit` | 仅供受管 Git Hook 调用 |

### 任务格式

```text
TASK-0001 | 请描述需要完成的具体任务
```

只能追加新 ID，不修改、删除或重编号已有任务。状态文件由核心维护：

```text
任务ID | 任务散列码 | 工具编号 | 状态 | 开始时间 | 结束时间 | 关联提交 | 备注
TASK-0001 | <64位SHA-256> | agent@host:uuid | 已就绪 | - | - | - | -
```

状态为 `已就绪`、`进行中`、`已完成`、`失败`；旧 `待执行`、`执行中` 和旧七列状态仍可读取。时间使用本机时区，例如 `2026-11-26 15:30:00 +08:00`。

### 工具、模型与错峰路由

特殊执行信息放在 `taskpilot/agents.toml` 和 `taskpilot/routing.toml`，不进入任务描述，也不新增 slash 参数。`agents.toml` 声明可用的执行档案：

```toml
version = 1
default_profile = "qoder-default"

[hosts]
qoder = "qoder-default"
cursor = "cursor-default"

[tools.qoder]
models = ["model-a", "model-b"]

[tools.cursor]
models = ["model-c"]

[capabilities]
backend = "后端开发"
frontend = "前端开发"
tests = "测试与验证"

[profiles.qoder-default]
tool = "qoder"
models = ["model-a"]
capabilities = ["backend", "tests"]
enabled = true

[profiles.qoder-default.schedule]
timezone = "Asia/Shanghai"
windows = [{ days = ["mon", "tue", "wed", "thu", "fri"], start = "18:00", end = "08:00" }]

[profiles.cursor-default]
tool = "cursor"
models = ["model-c"]
capabilities = ["frontend", "tests"]
enabled = true
```

`routing.toml` 按任务 ID 设置硬约束：

```toml
version = 1

[tasks.TASK-0001]
tools = ["qoder"]
models = ["model-a"]
capabilities = ["backend", "tests"]

[tasks.TASK-0001.schedule]
timezone = "Asia/Shanghai"
windows = [
  { days = ["mon", "tue", "wed", "thu", "fri"], start = "18:00", end = "08:00" },
  { days = ["sat", "sun"], start = "00:00", end = "24:00" }
]
```

- 同一字段内为 OR，不同字段之间为 AND；字段缺失表示不限制，显式空数组表示永不匹配。
- 任务窗口与档案窗口取交集；支持跨午夜、IANA 时区和夏令时。
- `claim` 只登记当前合格的第一个任务；不合格任务不会留下 `已就绪` 行，也不会阻塞其他工具。
- Qoder/Cursor 命令包装设置 `TASKPILOT_HOST`；直接使用核心时可设置 `TASKPILOT_PROFILE` 覆盖宿主默认档案。
- 模型和能力是用户声明，TaskPilot 不自动探测或猜测真实模型。
- 路由文件独立于任务描述散列码；已认领任务的路由变化会返回 `routing.changed` 并阻断恢复和完成，失败仍可正常落盘。

### 两阶段领取握手

1. `activate` 生成 `agent@<host>:<uuid>`，同一持久会话内保持不变。
2. `claim` 先按执行档案和任务路由过滤；发现合格的未登记任务时，新增本工具的 `已就绪` 行并推送，推送失败立即退出。
3. 重新同步后，只有该任务唯一一条登记属于自己，才改为 `进行中` 并再次推送。
4. 只有认领推送成功，命令才返回 `claimed`。Agent 在此之前不得修改业务文件。
5. 完成后再次校验描述散列码、执行者与业务提交，推送 `已完成` 状态。

状态发布使用以已获取远端 HEAD 为父提交的 compare-and-swap：远端前进时拒绝旧状态提交，工具重新读取远端后再决策，不自动 rebase 重放认领变更。同一任务出现多条 `已就绪` 登记时，按工具编号字典序选唯一获胜者；非获胜者撤回自己的登记，获胜者收敛为唯一记录后领取。已有其他工具的 `进行中`、`已完成` 或 `失败` 记录时不会抢占。

任务描述在登记或执行后被修改，会使散列码校验失败并阻断领取、恢复或完成；TaskPilot 不会询问处理方式，也不会静默采用新描述。崩溃残留的 `已就绪` 行不会自动抢占；确认原工具已停止后，由人工删除该候选登记并提交推送。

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
- `4`：任务竞争、已被其他执行者认领或本地会话已锁定

## 安全边界与常见问题

- 工作区不干净、detached HEAD、缺少 upstream、Git 操作未结束或已有 `post-commit` Hook 时拒绝启动。
- 不 stash、restore、clean、强推或自动解决冲突；冲突现场保留，由人工处理。
- 不打印远端 URL，不把凭据写入日志；Git 作者身份缺失时退出。
- `activate` 的持久会话在 IDE 关闭后保留；下次调用恢复同一执行者，已认领任务不会丢失。
- 状态 CAS 推送失败不会留下本地半成品提交；工作区有未提交改动时不会自动同步或覆盖。
- 路由配置引用未知任务、工具、模型或能力时拒绝运行；不要通过手改状态文件绕过硬约束。
- Cursor 卸载提示“文件已被修改”时，先人工核对回执与目标文件，不要强行删除。
- Qoder 列表按插件名与作用域精确核验；其他作用域的 taskpilot 不会误报安装成功。

## 发布包与社区上架

社区安装包与源码仓库使用同一套核心和安装逻辑。构建发布包：

```bash
python3 scripts/package.py --output-dir dist
```

输出 `taskpilot-qoder-<version>.zip`、`taskpilot-cursor-<version>.zip` 及对应 `.sha256`。Qoder 包顶层直接包含 `.qoder-plugin/plugin.json`，不包含 Cursor 清单、测试、缓存或凭据。

- Qoder：在[发布中心](https://docs.qoder.com/zh/developers/publishing/plugins)上传 Qoder ZIP，补充图标、16:9 案例图和使用说明。
- Cursor：将公开 GitHub 仓库提交到 [Cursor Marketplace](https://cursor.com/marketplace/publish)，清单、README、LICENSE 和图标需保持可公开访问。
- 版本发布：创建 `v<version>` tag，并在一键安装命令中使用 `--ref v<version>` 固定版本。

## 抽取与校验

复制或 clone 整个 TaskPilot 仓库即可带走；不需要任何业务项目的 `backend/`、`frontend/`、数据库、`.env` 或门禁。迁移边界见 [MIGRATION.md](MIGRATION.md)。

在 TaskPilot 仓库根目录执行开发校验（需另装 pytest 与 Ruff，运行时核心仍只依赖标准库）：

```bash
python3 -m pytest -q tests
python3 -m ruff check .
pyright
bash -n install.sh
python3 scripts/package.py --output-dir dist
qoder-cn plugin validate --strict .
```

create-plugin 离线校验器只接受纯 Qoder 发布包；校验时在临时副本中排除 `.cursor-plugin/`。Cursor 清单由同一测试文件做 JSON、名称与声明路径校验。每次发布前必须重新运行上述命令并取得真实通过证据，文档描述不代替门禁输出。
