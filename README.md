# TaskPilot（Agent任务精灵）

[English](README.en.md) · [使用详解](GUIDE.md)

TaskPilot 把任务清单接入当前 Qoder / Cursor 对话：你按顺序写任务，Agent 逐个领取、实施、验证并同步状态。它**不启动后台 Agent，也不需要常驻进程**；关闭 IDE 后循环停止，下次调用从已保存的状态继续。

公共仓库：[Gitee](https://gitee.com/yuanliangding/taskpilot) · [GitHub](https://github.com/yuanliangding/taskpilot)。

<img src="assets/logo.svg" alt="TaskPilot Agent任务精灵：直接使用用户提供的原图，仅做等比缩放与格式转换" width="96" />

## 适用场景

- 你有多台电脑或多个 AI 工具，希望任务按顺序接力，而不是每台机器各自重复劳动。
- 你不想一直守着 Agent，希望外出时也能从 Git 远端看到任务进展。
- 你希望任务、执行者和状态都留在项目里，随时暂停、恢复或交接。

## 开发故事

我家里和公司各有一台电脑，日常会在文档、设计、编码等不同类型的任务之间切换。不同 AI 工具和模型擅长的方向不同，有些模型在晚上还有错峰优化机制。如果能让合适的工具在合适的时间处理合适的任务，就能用更低的成本把事情推得更快。

但我不希望其中一台电脑停下来，人就只能守在那里。外出时也想随时了解每台机器的任务进展，因此需要一套远程通信方案，并且能跨越 Linux、Windows 和手机等不同系统。

任务精灵就是为了解决这个问题而诞生的：把任务、执行档案和状态放进项目工作目录，以 Git 远端作为通信主干，让当前 AI Agent 按顺序接力。无论任务分布在家里的电脑还是公司的电脑，我都能通过同一套队列了解进展、暂停或恢复。

## 快速开始

### 1. 安装

需要 Bash、`curl`、Git、Python 3.11+，以及已安装的 Qoder 或 Cursor。在目标 Git 项目根目录打开终端，按网络环境选择一条：

```bash
# Gitee（国内推荐）
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash

# GitHub 公共仓库
curl -fsSL https://raw.githubusercontent.com/yuanliangding/taskpilot/main/install.sh | TASKPILOT_REPO_URL=https://github.com/yuanliangding/taskpilot.git bash
```

安装完成后，Qoder 执行 `/plugins reload` 或重启 CLI；Cursor 执行 `Developer: Reload Window` 或重启应用。升级、卸载和源码安装方式见[使用详解](GUIDE.md#安装升级与卸载)。

Qoder 默认使用 `project` 作用域，只对当前项目可见。显式添加 `--scope user` 会安装到全局作用域，使所有项目都能看到 TaskPilot；通常不需要这样做。安装插件本身不会初始化项目，也不会把任务队列写入其他项目。

### 2. 启动队列

在 Qoder 或 Cursor 对话中执行：

```text
/taskpilot start
```

如果项目尚未初始化，任务精灵会自动创建配置、任务、状态、路由文件和问候 Demo，仅提交这些初始文件并推送到 `origin`，然后继续启动。与 TaskPilot 无关的未提交、已暂存或未跟踪文件会原样保留，不会被代提交或清理；已有用户 Hook 不会被覆盖或触发。初始化是唯一会在用户主工作区创建提交的阶段。已初始化项目默认在独立 Git worktree 中执行任务，用户主工作区的文件、暂存区和 HEAD 不会因任务流程而移动。

启动后只需执行一次。队列会持续轮询远端，当前任务完成后自动继续；空闲时不会要求再次执行 `/taskpilot start`。远端新增并推送任务后，会在下一次轮询自动领取执行，直到执行 `/taskpilot stop` 或关闭 IDE 会话。

### 3. 停止与恢复

| 对话命令 | 作用 |
| --- | --- |
| `/taskpilot start` | 启动或继续队列；未初始化时自动初始化，停止状态下会先恢复；之后持续轮询远端 |
| `/taskpilot status` | 只读查看分支、工作区、运行身份、停止信号和任务计数；`status --bar` 只显示一行状态栏 |
| `/taskpilot stop` | 发布本地快速停止请求和 Git 停止信号；等待进程退出后停用会话 |
| `/taskpilot stop --force` | 强制终止已验证的 TaskPilot `wait` 进程树 |
| `/taskpilot abort` | 发布本地/远端中止信号；等待返回 `aborted` 后退出 |
| `/taskpilot resume` | 恢复已初始化且处于停止状态的队列 |

普通 `stop` 不会强制中断当前任务：当前任务仍可完成或失败，然后循环退出。空闲等待进程通常在 0.25 秒检查切片内响应本地停止，不必等满 60 秒轮询周期；正在阻塞的 Git 操作仍受 `git.timeout_seconds` 限制。`stop --force` 只杀 TaskPilot 自己注册、且 PID/创建时间/可执行文件均匹配的 `wait` 进程，不杀 Agent、IDE 或其他 Python 进程。

`abort` 也不是杀进程命令，且不会中断当前任务；另一台机器只能收到 Git 信号，不能由本机直接终止。Agent 模型循环仍需点击宿主 Stop 按钮取消。IDE 会话关闭会停止循环且保留状态；之后使用 `/taskpilot start` 或 `/taskpilot resume` 继续。

`/taskpilot status` 会显示一行低干扰状态栏。`循环离线` 表示会话仍已激活，但当前没有 IDE 执行循环或心跳；新增任务不会被自动领取，此时重新执行 `/taskpilot start` 或 `/taskpilot resume` 即可。

### 4. 写入任务

编辑 `taskpilot/tasks.md`，在 Markdown 表格中每行填写一个不可变任务：

```text
| 任务ID | 任务描述 |
| --- | --- |
| TASK-0001 | 为登录接口补充单元测试 |
| TASK-0002 | 修复移动端导航栏遮挡问题 |
| TASK-0003 | 更新安装文档 |
```

只能向表格末尾追加新 ID，不要修改、删除或重新编号已有任务。保存后提交并推送，正在运行的队列会在下次同步时读取到新任务。

复杂任务可以把完整描述写入单独文件，表格中只保留 `@相对路径.md` 引用。例如 `| TASK-0004 | @tasks/TASK-0004.md |`，然后在 `taskpilot/tasks/TASK-0004.md` 中编写内容。更多格式、路由和异常处理细节见[使用详解](GUIDE.md)。

## 工作区隔离与数据安全

新项目默认使用 `git.isolation = "worktree"`：TaskPilot 在同一仓库的 `.git/taskpilot/worktrees/<uuid>` 创建 linked worktree，用本地私有分支执行任务，再把提交推送到用户原来的远端分支。它不会创建独立仓库，也不会代用户 stash、提交、清理或重置主工作区的业务改动。

任务实施必须使用 `claim` 返回的 `workspace`。用户主工作区可能仍显示旧的任务状态；任务结果不会自动合并回主工作区，请在方便时自行 pull/rebase 并处理冲突。停用或清理遇到隔离工作区脏、存在未同步提交、Hook 被修改或符号链接时会保留现场。

这些保障属于工作区隔离和防误操作，不是加密或备份。远端任务数据遵循 Git 仓库权限；本地 `.git/taskpilot/` 运行态不是备份，强制删除仍有丢失现场的风险。旧配置缺少 `git.isolation` 时继续使用 `in-place`，该模式不提供完整工作区隔离。完整设计、影响范围和安全边界见[工作区隔离与数据安全设计](DESIGN.md)。

## 数据保存在哪里

- `taskpilot/config.toml`：项目配置；默认或自定义任务目录都统一使用此路径。
- `taskpilot/tasks.md`：你维护的不可变任务清单。
- `taskpilot/tasks/`：复杂任务的独立说明文件；初始化时包含一个问候 Demo。
- `taskpilot/status.md`：TaskPilot 维护的状态与执行记录。
- `taskpilot/agents.toml`：工具、模型、能力与错峰时间窗口。
- `taskpilot/routing.toml`：每个任务的硬约束。
- `taskpilot/README.md` 与 `taskpilot/AGENTS.md`：工作目录用途、提交要求和 AI 工具边界。

`taskpilot/` 是 TaskPilot 专用目录，不是业务文档、系统设计或代码目录。请将整个目录随项目提交并推送，不要加入 `.gitignore`，这样不同电脑和 Agent 才能通过同一远端队列协作。其他 AI 工具开始工作前应先读取其中的 `AGENTS.md`、`tasks.md` 和 `status.md`。

会话锁、会话元数据、等待进程身份与心跳、本地停止请求/ACK、临时索引、隔离 worktree 和私有 Hook 位于 Git common dir 的 `.git/taskpilot/`，只存在本地，不应提交。普通主工作区通常就是 `<仓库>/.git/taskpilot/`；用户本身使用 linked worktree 时则位于共享 common dir。卸载会保留整个项目工作目录，并只清理可确认由 TaskPilot 管理、未活动、干净且已同步的运行态；活动会话、未知会话、脏工作区、未同步提交、被手改的 Hook 或符号链接会保留并提示。

## 发布

在仓库根目录安装 Python 3.11+、Bash、Git、Qoder CLI，以及 `pytest`、`ruff`、`pyright` 后，执行：

```bash
python scripts/release.py
```

该命令默认先递增 patch 版本，再检查 Shell 语法、运行回归测试、Lint、类型检查和 Qoder 插件校验，最后生成并验证 `dist/taskpilot-qoder-<version>.zip` 及其 SHA-256 文件。版本递增会自动同步双宿主 `plugin.json`、`PLUGIN_VERSION`、`INSTALLER_VERSION`、GUIDE 示例、测试断言和 CHANGELOG，并把 Unreleased 内容归入带日期的新版本；任一校验失败会回滚本次版本变更。发布与打包已整合为同一个脚本；维护脚本调整或 CI 打包使用 `--build-only`，不会递增版本。

```bash
# 同时生成 Qoder 和 Cursor 发布包
python scripts/release.py --kind all

# 新功能发布：递增 minor 版本
python scripts/release.py --bump minor

# 仅验证当前版本，不递增版本号
python scripts/release.py --no-bump

# 仅构建当前版本的双宿主发布包，不递增版本或执行发布检查
python scripts/release.py --build-only

# 开发阶段允许未提交改动
python scripts/release.py --allow-dirty
```

全部参数、默认值、参数组合、发布前提和产物说明见 [发布与维护打包](GUIDE.md#发布与维护打包)。

## 了解更多

- [使用详解](GUIDE.md)：工作原理、完整命令、任务格式、路由、失败恢复与常见问题。
- [工作区隔离与数据安全设计](DESIGN.md)：目录布局、远端模型、对用户工作区的影响与安全边界。
