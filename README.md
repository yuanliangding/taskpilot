# TaskPilot（任务领航员）

TaskPilot 是宿主中立的 Vibe Coding 任务队列扩展：Python 核心负责任务状态与 Git 同步，当前 IDE Agent 负责任务实施。它不启动后台 Agent，也不依赖某个项目的业务代码或门禁。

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
python /path/to/taskpilot/scripts/task_runner.py complete TASK-0001 --note "验证说明"
```

激活期间的受管 `post-commit` Hook 会在每次业务提交后推送并在干净工作区拉取。已有 Hook 不覆盖；状态提交不会递归触发 Hook。

### 失败与重试

```bash
python /path/to/taskpilot/scripts/task_runner.py fail TASK-0001 --reason "失败原因"
# 人工处理现场后重试
python /path/to/taskpilot/scripts/task_runner.py retry TASK-0001
```

失败不自动回滚文件，也不自动重试。

### 停止与恢复

远程电脑提交精确 trailer：

```bash
git commit --allow-empty -m "chore(tasks): 暂停自动执行" -m "Taskpilot: stop"
git push
```

恢复使用 `Taskpilot: resume`。普通后续提交不会隐式恢复；只有 first-parent 历史中最新的精确信号生效。

### 退出码

- `0`：成功，包括 `idle` / `stopped`
- `2`：参数、格式、前置条件或状态不允许
- `3`：Git、I/O、同步或冲突失败
- `4`：已被其他执行者认领

工作区不干净、detached HEAD、进行中的 merge/rebase、缺少 Git 作者身份或已有 `post-commit` Hook 时会拒绝启动。冲突现场保留，由人工处理。

## 安装与抽取

Qoder/Cursor 插件安装与卸载说明将在双宿主适配完成后补充。核心本身可直接复制整个 `taskpilot/` 目录使用，不依赖 TrustedPDE 的后端、前端、数据库、环境文件或门禁。
