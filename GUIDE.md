# TaskPilot 使用详解

[返回 README](README.md) · [English guide](GUIDE.en.md)

本文介绍 TaskPilot 的工作原理、完整命令、任务格式、路由和异常恢复。只想快速上手时，先阅读 [README](README.md) 即可。

## 工作原理

TaskPilot 精灵核心只做四件事：读取任务、过滤路由、发布状态、同步 Git。真正的代码修改和项目验证由当前 IDE Agent 完成。

![Agent任务精灵工作原理](assets/architecture.svg)

项目中的工作目录默认包含：

- `taskpilot/config.toml`：项目配置；默认或自定义任务目录都统一使用此路径。
- `taskpilot/tasks.md`：你维护的不可变任务清单。
- `taskpilot/tasks/`：复杂任务的独立说明文件；初始化时包含一个问候 Demo。
- `taskpilot/status.md`：TaskPilot 维护的状态与执行记录。
- `taskpilot/agents.toml`：工具、模型、能力与错峰时间窗口。
- `taskpilot/routing.toml`：每个任务的硬约束。
- `taskpilot/README.md` 与 `taskpilot/AGENTS.md`：用途、提交方式与 AI 工具边界。

任务按文件顺序推进。精灵核心先登记候选执行者，再确认唯一执行权，最后把任务交给当前 Agent。状态通过 Git 远端同步，因此不同电脑和工具可以共享同一队列。

### 工作目录边界与协作

`taskpilot/` 只供 TaskPilot 使用，不是业务文档、系统设计、源代码或临时草稿目录。实施任务时，业务改动必须写入项目对应的正式目录。

- 初始化会生成 `README.md` 和 `AGENTS.md`。其他 AI 工具在撰写文档、设计或代码前，应先阅读它们以及 `tasks.md`、`status.md`，避免忽略已登记或进行中的任务。
- 请将整个工作目录随项目提交并推送，不要加入 `.gitignore`。这是不同地点的 Agent 共享同一队列的前提。
- 不得手工编辑 `status.md`，不得绕过领取握手或路由约束，也不得把业务文件放入工作目录。
- `.git/taskpilot/` 保存会话锁、临时索引和 Hook 散列，仅存在本地，不会提交。
- 自定义 `--tasks` 目录时，配置仍统一放在 `taskpilot/config.toml`；任务、状态和执行档案放在指定目录，并在该目录生成 `README.md` 与 `AGENTS.md`。

### Git worktree 隔离

新初始化项目默认设置 `git.isolation = "worktree"`。TaskPilot 不创建独立仓库，而是在同一 Git common dir 下创建 linked worktree；普通主工作区中的路径为 `.git/taskpilot/worktrees/<uuid>`。会话元数据、锁和私有 Hook 也位于 `.git/taskpilot/`，不会提交。

```toml
[git]
remote = "origin"
isolation = "worktree"
```

| 模式 | 任务执行位置 | 隔离保障 |
| --- | --- | --- |
| `worktree` | TaskPilot 私有 linked worktree | 用户主工作区文件、index 和 HEAD 不因任务流程移动 |
| `in-place` | 用户当前工作目录 | 仅检查托管文件并保护同步冲突，不提供完整隔离 |

旧配置缺少 `isolation` 时仍使用 `in-place`，避免升级后改变执行目录。切换到 `worktree` 前，先完成或交接进行中的任务，并提交推送配置。

激活时，TaskPilot 从 fetch 后的 `origin/<用户分支>` 创建本地私有分支，而不是从用户 HEAD 创建。`claim` 返回 `workspace` 后，Agent 必须切换到该目录修改文件、验证和提交；业务提交使用 `Taskpilot-Task: <任务ID>` trailer。私有 Hook 把提交推送到 `HEAD:refs/heads/<用户原远端分支>`，远端不会出现私有分支。

隔离模式下，TaskPilot 不代用户 stash、restore、clean、提交或重置主工作区业务改动，不覆盖用户 Hook，也不自动把任务结果合并回主工作区。用户主工作区的状态文件可能暂时显示旧状态；稍后应自行 pull/rebase 并处理与本地修改的冲突。首次 `init --commit` 是例外：它在主工作区创建并提交 TaskPilot 初始文件，但不会提交无关改动或触发用户 Hook。

停用和清理只删除干净、与 upstream 完全同步且 Hook 散列一致的隔离工作区。脏工作区、未同步提交、未知会话、被修改 Hook 和符号链接都会保留。`status` 的 `clean` 指活动执行工作区，`user_worktree_clean` 指用户主工作区；后者在隔离模式下只作提示，不是启动阻断。

完整目录布局、远端模型、影响范围和安全边界见[工作区隔离与数据安全设计](DESIGN.md)。所谓安全保障是流程隔离和防误操作，不是加密、备份或灾难恢复；不要向任务、状态或会话中写入密钥。

## 安装、升级与卸载

### 环境要求

- Bash、`curl`、Git、Python 3.11+
- 已安装 Qoder 或 Cursor

Git 分支、upstream、作者身份和干净的 TaskPilot 托管文件是**启动任务**前的运行条件，不是安装插件本身的条件；与 TaskPilot 无关的工作区改动可以保留。

### 一键安装

在目标 Git 项目根目录打开终端，按网络环境选择一条：

```bash
# Gitee（国内推荐）
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash

# GitHub 公共仓库
curl -fsSL https://raw.githubusercontent.com/yuanliangding/taskpilot/main/install.sh | TASKPILOT_REPO_URL=https://github.com/yuanliangding/taskpilot.git bash
```

脚本会自动探测宿主：

- Qoder：默认安装到 `project` 作用域，只对当前项目可见。
- Cursor：安装到本地插件目录 `~/.cursor/plugins/local/taskpilot/`；插件文件在用户目录，但任务数据仍只属于当前项目。

Qoder 的 `user` 作用域是全局的，显式指定后所有项目都会看到 TaskPilot。安装、升级和卸载只操作宿主插件，不会自动初始化项目，也不会把项目任务数据复制到其他项目。

也可以显式指定：

```bash
# Qoder，默认 project
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host qoder

# Qoder，仅在确实需要全局可见时使用
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host qoder --scope user

# Cursor
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host cursor

# 固定版本
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --ref v0.5.0

# 只预览，不修改宿主
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --dry-run
```

安装完成后：

- Qoder 执行 `/plugins reload` 或重启 CLI。
- Cursor 执行 `Developer: Reload Window` 或重启应用。

### 升级

```bash
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --upgrade
```

重复安装同一个版本是安全的，会报告 `already-installed`。升级只替换插件文件，不删除项目里的 `taskpilot/` 数据。

### 卸载

卸载和安装使用同一脚本，添加 `--uninstall`：

```bash
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --uninstall
```

显式指定宿主和作用域：

```bash
# Qoder，默认 project；若安装时显式用了 user，这里也改为 --scope user
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host qoder --uninstall

# Cursor
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host cursor --uninstall

# 预览卸载
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --uninstall --dry-run
```

卸载**不会删除**项目中的 `taskpilot/` 工作目录。对于当前项目，它还会删除未活动且散列校验通过的受管 Hook、会话锁、会话文件和临时索引；隔离模式还要求工作区干净且与 upstream 完全同步，才会删除 worktree 和私有分支。活动会话、无法识别的会话、被手改的 Hook、脏工作区、未同步提交或符号链接会保留并提示。重复卸载会报告 `not-installed`。Cursor 安装文件被手改或回执异常时会拒绝删除；若安装文件已手动删除但回执仍有效，则会清理剩余回执和空目录。

也可单独预览或清理项目运行态，而不卸载插件：

```bash
python3 /path/to/taskpilot/scripts/task_runner.py cleanup --dry-run
python3 /path/to/taskpilot/scripts/task_runner.py cleanup
python3 /path/to/taskpilot/scripts/task_runner.py cleanup --recover-stale --dry-run
```

普通 `cleanup` 保留活动会话。只有在主工作区执行 `/taskpilot start` 且 `taskpilot/config.toml` 已缺失时，工作流才会使用 `cleanup --recover-stale` 恢复清理；它也会检查旧 `worktree` 会话没有认领、私有工作区干净且与 upstream 完全同步、没有活动等待进程、Hook 未修改且路径不含符号链接，并要求主工作区与私有工作区都已删除配置。满足全部条件才删除失效会话和私有分支，然后自动重新初始化；返回 `preserved` 时保留现场并停止，不直接删除 `.git/taskpilot/`。

### 从源码手动安装 / 卸载

```bash
# 安装
python3 /path/to/taskpilot/scripts/install.py --host qoder --repo /path/to/project
python3 /path/to/taskpilot/scripts/install.py --host cursor --scope local --repo /path/to/project

# 卸载
python3 /path/to/taskpilot/scripts/uninstall.py --host qoder --repo /path/to/project
python3 /path/to/taskpilot/scripts/uninstall.py --host cursor --scope local --repo /path/to/project
```

## 第一次使用

启动前请确认：当前分支不是 detached HEAD、已配置 Git 作者身份、TaskPilot 托管文件没有未提交改动，且没有进行中的 merge / rebase / cherry-pick。与 TaskPilot 无关的已修改、已暂存或未跟踪文件可以保留。未初始化项目还必须跟踪 `origin` upstream、没有尚未推送的本地提交；已初始化项目必须跟踪 `taskpilot/config.toml` 中配置的 remote。已有 `post-commit` 或 `pre-push` Hook 不会被初始化提交或 TaskPilot push 触发。隔离模式只拒绝主工作区本地独有的托管文件提交；主工作区仅落后远端或本地独有提交只修改业务文件时，仍可启动，无需先 pull 或提交。双方没有共同祖先时会拒绝激活。`in-place` 模式在远端已更新且工作区有改动时会暂停拉取，避免覆盖现场。

### 自动初始化

在 Qoder 或 Cursor 对话中执行 `/taskpilot start`。如果项目尚未初始化，任务精灵会先检查是否有失效的旧隔离会话；配置缺失时仅在 `cleanup --recover-stale` 返回 `cleaned` 或 `not-found` 后继续。随后自动执行 `init --commit`：创建配置、任务、状态、路由文件和问候 Demo，仅提交这些初始文件并推送到 `origin`，然后继续启动。无关的已修改、已暂存或未跟踪文件会原样保留，不会被代提交、stash 或清理。旧会话仍有认领、脏工作区、未同步提交、活动等待进程或其他任务现场时，报告 `preserved` 原因并停止，不覆盖或删除旧现场。

若初始化提交成功但推送失败，本地提交会保留；按错误提示中的 `git push` 命令重试后，再执行 `/taskpilot start`。

### 手动初始化

也可以在项目根目录直接执行：

```bash
python3 /path/to/taskpilot/scripts/task_runner.py init --commit
```

会创建 `taskpilot/config.toml`、`taskpilot/tasks.md`、`taskpilot/status.md`、`taskpilot/agents.toml`、`taskpilot/routing.toml`、`taskpilot/README.md`、`taskpilot/AGENTS.md` 和 `taskpilot/tasks/TASK-0001.md`，并自动提交推送。提交只包含这些初始文件，无关改动和暂存内容会保留。新项目的任务表格会预置一条引用独立说明文件的问候示例任务，无需修改任何文件。

只执行 `init` 而不添加 `--commit` 时仅创建文件，由你自行提交；托管文件尚未提交推送前不会启动远端队列。

## 任务文件格式

### 普通任务

编辑 `taskpilot/tasks.md`，在 Markdown 表格中每行填写一个不可变任务：

```text
| 任务ID | 任务描述 |
| --- | --- |
| TASK-0001 | 为登录接口补充单元测试 |
| TASK-0002 | 修复移动端导航栏遮挡问题 |
| TASK-0003 | 更新安装文档 |
```

只能向表格末尾追加新 ID，不要修改、删除或重新编号已有任务。旧的 `TASK-编号 | 任务描述` 行格式仍可读取。保存后提交并推送；正在运行的队列会在下次同步时读取到新任务。

### 独立说明文件

复杂任务可以把完整描述写入单独文件，表格中只保留引用：

```text
| TASK-0004 | @tasks/TASK-0004.md |
```

同时在 `taskpilot/tasks/TASK-0004.md` 中编写任务内容。引用路径相对于 `tasks.md` 所在目录，不能逃逸该目录；任务散列码按说明文件内容计算，因此认领后修改说明文件也会触发 `task.changed`。

说明文件可以是完整的 Markdown 文档，例如背景、目标、约束、验收标准等，不会与任务表格的格式冲突。

## 日常命令

| 对话命令 | 作用 |
| --- | --- |
| `/taskpilot start` | 启动或继续队列；配置缺失且旧会话确认失效时先安全清理，再创建并仅提交推送初始文件，停止状态下会先恢复；之后持续轮询远端 |
| `/taskpilot status` | 只读查看分支、工作区、运行身份、停止信号和任务计数；`status --bar` 只显示一行状态栏 |
| `/taskpilot stop` | 发布本地快速停止请求和 Git 停止信号；等待进程退出后停用会话 |
| `/taskpilot stop --force` | 强制终止已验证的 TaskPilot `wait` 进程树 |
| `/taskpilot abort` | 发布本地/远端中止信号；等待返回 `aborted` 后退出 |
| `/taskpilot resume` | 恢复已初始化且处于停止状态的队列；未初始化时不会自动创建项目 |
| `/taskpilot retry TASK-0001` | 重试指定失败任务 |

### 停止语义

三种控制方式的目的不同：

| 精灵核心命令 | 行为 | 不做什么 |
| --- | --- | --- |
| `stop` | 写入本地停止请求并发布 `Taskpilot: stop`；空闲 `wait` 返回 `stopped`，循环随后停用 | 不中断当前任务，不直接杀进程 |
| `stop --force` | 发布停止信号，并终止已注册且身份匹配的 TaskPilot `wait` 进程树，返回 `force_result=terminated` | 不杀 Agent、Qoder/Cursor 或任意 Python 进程 |
| `abort` | 写入本地 abort 请求并发布 `Taskpilot: abort`；空闲 `wait` 返回 `aborted` | 不直接杀进程，不中断当前任务 |

普通 `stop` 的本地请求按 0.25 秒切片检查，因此空闲等待通常不必等满 `loop.poll_seconds`（默认 60 秒）。如果等待进程正阻塞在 Git 子进程中，要等该调用返回或达到 `git.timeout_seconds`（默认 30 秒，可配置为 5..600 秒）。当前任务仍可完成或失败；`abort` 也不会丢弃进行中任务。

`stop --force` 在终止前核对 `manager=taskpilot`、`kind=wait`、`run_id`、PID、进程创建时间和可执行文件；拒绝当前进程、父进程、危险 PID、身份变化或非 TaskPilot 注册对象。另一台机器上的 `abort` 只是 Git 控制信号，不能由本机直接终止远端进程。Agent 模型循环仍需宿主 Stop 按钮取消。

`start` 和 `resume` 都是单次启动、持续运行。队列空闲时使用 `wait --until-task` 轮询远端，只在出现可执行任务或收到停止/中止信号时返回；不会因为一轮等待结束而要求再次启动。IDE 会话关闭时循环停止，但持久化状态会保留。停止后使用 `/taskpilot start` 或 `/taskpilot resume` 即可继续。

### 查看运行状态

`status` 中与停止控制相关的字段：

- `control_signal=run|stop|abort`：Git first-parent 历史中的最新精确控制信号。
- `run_id`：活动会话代际；`activate` 返回该值，循环命令应通过 `--run-id` 复用。
- `runner_state`：`unregistered` 表示未注册等待进程；`running` 表示身份和心跳有效；`unresponsive` 表示心跳超过 30 秒；`stopped` 表示进程已退出或被强制终止；`unverified` 表示 PID 仍存在但身份不匹配；`stale` 表示 runtime 属于其他代际；`invalid` 表示运行态文件损坏。
- `stop_mode`、`stop_request_id`、`stop_requested_at`：当前代际的本地停止/中止请求。
- `stop_ack`、`stop_ack_at`：一次性确认结果，普通停止为 `stopped`，abort 为 `aborted`，强制终止为 `terminated`。
- `local_requested`、`force_result`、`force_pid`：`stop` 命令是否写入本地请求及强制终止结果。

旧 `run_id` 的命令返回 `session.stale`，不得继续操作新会话。`deactivate` 和 `cleanup` 遇到仍注册的等待进程会返回 `runner.active` 或保留 `runtime.active`，不会删除运行态。

### 运行状态栏

`/taskpilot status` 只展示一行摘要，不展开详细表格：

```text
TaskPilot | 等待任务 | 待执行 1 · 进行中 0 · 已完成 1 · 失败 0 | 活动 刚刚
```

状态栏会区分 `执行中`、`等待任务`、`循环离线`、`已暂停` 和 `未激活`。`循环离线` 表示本地会话仍已激活，但当前没有 IDE 执行循环或心跳；此时远端新增任务不会被自动领取，需要重新执行 `/taskpilot start` 或 `/taskpilot resume`。

### 直接使用精灵核心

如果不通过 slash 命令，也可以直接运行精灵核心：

```bash
python3 /path/to/taskpilot/scripts/task_runner.py status
python3 /path/to/taskpilot/scripts/task_runner.py status --bar
python3 /path/to/taskpilot/scripts/task_runner.py init --commit
python3 /path/to/taskpilot/scripts/task_runner.py activate
python3 /path/to/taskpilot/scripts/task_runner.py claim --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py wait --until-task --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py stop --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py stop --force --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py abort --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py resume
python3 /path/to/taskpilot/scripts/task_runner.py deactivate --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py cleanup --dry-run
python3 /path/to/taskpilot/scripts/task_runner.py cleanup
python3 /path/to/taskpilot/scripts/task_runner.py cleanup --recover-stale --dry-run
```

`cleanup --recover-stale` 是启动恢复专用模式；普通 `cleanup` 不会删除活动会话。恢复模式只处理用户已删除配置且没有任何任务现场的旧隔离会话，不能用于绕过 `worktree.dirty`、`worktree.unpublished`、`session.claimed`、`runtime.active`、`hook.modified` 或符号链接保护。

`stop` / `abort` / `resume` 通过 Git 空提交发布精确控制信号，不覆盖或清理现场。隔离会话已激活时在私有 worktree 应用本地信号；配置为 `worktree` 但尚未激活时只发布远端信号，不 pull 或移动用户主分支。`in-place` 保持原有本地应用行为。本地运行态位于 Git common dir 的 `.git/taskpilot/`：`runtime.json` 保存等待进程身份与心跳，`runtime.lock` 串行化注册和停用检查，`control.json` 与 `control-ack.json` 保存停止请求和确认；这些文件不提交、不通过 Git 同步。

## 两阶段领取握手

TaskPilot 不直接相信“我看到任务还没人做”，而是用两次可推送的状态提交确认执行权。

![TaskPilot 两阶段领取握手](assets/handshake.svg)

1. **登记**：发现首个合格任务后，写入本人的 `已就绪` 记录并推送。
2. **确认**：重新同步远端，确认该任务只有自己这一条有效登记。
3. **认领**：改为 `进行中` 并再次推送。
4. **实施**：只有第二次推送成功，精灵核心才返回 `claimed`，Agent 才能修改业务文件。
5. **完成**：校验任务描述、执行者和业务提交后，写入 `已完成` 并推送。

状态发布使用 Git compare-and-swap：如果远端在期间前进，旧状态提交会被拒绝，工具重新读取远端后再决策。多个工具同时登记时，按工具编号字典序确定唯一获胜者，其余工具撤回自己的登记。

任务描述带有 SHA-256 散列码。登记或执行后修改描述，会使散列码校验失败并阻断领取、恢复或完成。若描述来自 `@相对路径.md` 引用，散列码按该说明文件的内容计算。

## 工具、模型与错峰路由

### 三个文件分别写什么

任务描述和执行约束分开保存，不要给 `tasks.md` 增加工具、模型或时间列：

| 文件 | 内容 | 示例 |
| --- | --- | --- |
| `taskpilot/tasks.md` | 不可变任务清单，只写任务 ID 和业务描述 | `TASK-0001 → 梳理后端架构` |
| `taskpilot/agents.toml` | 当前工具实际可用的模型，以及执行档案的能力和可用时段 | `tool = "qoder"`、`models = ["model-a"]` |
| `taskpilot/routing.toml` | 某个任务允许由谁、用哪个模型、在什么时段开始 | `[tasks.TASK-0001]` |

`routing.toml` 就是任务约束文件，通过任务 ID 与 `tasks.md` 关联。没有路由配置的任务保持不限制；新增任务时无需修改任务表格格式。

### 完整实例

假设 `TASK-0001` 是后端任务，希望只由 Qoder 的 `model-a` 在工作日 `18:00` 到次日 `08:00` 的错峰窗口开始。

第一步，在 `taskpilot/tasks.md` 中只写业务任务：

```text
| 任务ID | 任务描述 |
| --- | --- |
| TASK-0001 | 梳理后端架构并补充改进建议 |
```

复杂任务仍可使用 `@tasks/TASK-0001.md` 引用独立说明文件。工具、模型和时间窗口不要写进描述，否则修改描述会改变任务散列码。

第二步，在 `taskpilot/agents.toml` 中声明工具、模型和执行档案。下面的配置可与初始化模板一起使用：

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

[profiles.cursor-default]
tool = "cursor"
models = ["model-c"]
capabilities = ["frontend", "tests"]
enabled = true
```

`model-a`、`model-b`、`model-c` 是示例标识符，请替换成你实际使用的模型名称，并确保 `[tools.*].models` 与 `[profiles.*].models` 一致。TaskPilot 只按这些声明判断资格，不会自动探测或切换 IDE 当前模型；启动队列前，当前 Agent 实际使用的工具和模型必须与所选执行档案一致。

第三步，在 `taskpilot/routing.toml` 中按任务 ID 设置硬约束：

```toml
version = 1

[tasks.TASK-0001]
tools = ["qoder"]
models = ["model-a"]
capabilities = ["backend"]

[tasks.TASK-0001.schedule]
timezone = "Asia/Shanghai"
windows = [
  { days = ["mon", "tue", "wed", "thu", "fri"], start = "18:00", end = "08:00" },
]

# 只限制工具和模型、不限制开始时间的另一个任务
[tasks.TASK-0002]
tools = ["cursor"]
models = ["model-c"]
```

`TASK-0002` 必须已经存在于 `tasks.md`，否则配置校验会报“未知任务”。如果只想限制其中一项，删除其他字段即可。

### 工具和模型字段

| 字段 | 含义 | 示例 |
| --- | --- | --- |
| `tools` | 允许的工具标识符 | `tools = ["qoder"]` |
| `models` | 允许的模型标识符 | `models = ["model-a"]` |
| `capabilities` | 允许的能力，执行档案至少具备其中一项 | `capabilities = ["backend", "tests"]` |
| `schedule` | 允许开始任务的时间窗口 | 见下文 |

匹配规则：

- 同一字段内是 **OR**，不同字段之间是 **AND**。例如 `tools = ["qoder", "cursor"]` 表示两种工具都可以，但若同时写了 `models = ["model-a"]`，当前档案还必须实际声明了 `model-a`。
- 字段缺失表示不限制；显式空数组表示永不匹配。`tools = []`、`models = []`、`capabilities = []` 都是有效的禁用方式。
- `tools` 引用 `agents.toml` 中声明的工具，`models` 引用任一工具已声明的模型，`capabilities` 引用已声明的能力。拼写错误会阻止启动，不会静默放行。
- 模型标识符是全局匹配的，但最终仍要求当前执行档案的 `models` 包含至少一个指定模型。

### 错峰时间窗口

时间窗口写在任务路由或执行档案中：

```toml
[tasks.TASK-0001.schedule]
timezone = "Asia/Shanghai"
windows = [
  # 工作日夜间；days 表示开始日期，跨午夜后仍属于同一窗口
  { days = ["mon", "tue", "wed", "thu", "fri"], start = "18:00", end = "08:00" },
  # 周末全天；多个窗口之间是 OR
  { days = ["sat", "sun"], start = "00:00", end = "24:00" },
]
```

- `days` 使用小写英文：`mon`、`tue`、`wed`、`thu`、`fri`、`sat`、`sun`。
- `start` 含边界，`end` 不含边界，格式为 24 小时制 `HH:MM`；`24:00` 只能作为结束时间。开始和结束不能相同。
- `start < end` 表示当天窗口；`start > end` 表示跨午夜窗口，`days` 对应开始日。例如周五 `18:00` 到 `08:00` 覆盖周五晚上和周六早上。
- 多个 `windows` 是 OR；`windows = []` 表示该层级永不开放。
- `timezone` 推荐使用 IANA 时区（如 `Asia/Shanghai`），可正确处理夏令时；省略时默认为运行 TaskPilot 机器的 `localtime`。
- 任务窗口与执行档案窗口取交集。若只想限制所有任务，把 `[profiles.qoder-default.schedule]` 写在 `agents.toml`；只想限制某个任务，则把 `[tasks.TASK-xxxx.schedule]` 写在 `routing.toml`。

### 实际运行行为

以上面的 `TASK-0001` 为例：

- 周五 `17:59`，Qoder 不会登记任务；队列返回空闲并给出下一窗口的重试时间。
- 周五 `18:00`，工具、模型、能力和时间窗口都匹配，Qoder 才能进入领取握手。
- Cursor 或其他未声明 `model-a` 的档案不会领取该任务。
- 不合格任务不会留下 `已就绪` 记录，也不会阻塞后面合格的任务。
- 时间窗口只控制**开始领取**，不会在窗口结束时强制中断已经开始的任务。若优惠有硬性截止时间，需要在宿主或外部运行器中另行设置超时。

初始化模板 [agents.toml](templates/agents.toml) 和 [routing.toml](templates/routing.toml) 也包含可直接取消注释的示例。首次添加或修改执行档案后，先执行 `/taskpilot stop`，再执行 `/taskpilot start` 重新激活；已认领任务的路由在执行中变化会触发 `routing.changed`，需先安全释放或失败任务，再重新领取。

## 失败、重试与安全边界

任务实施失败或遇到 `task.changed`、`routing.changed` 等异常时，工作流不会直接停止。它会先同步并核对任务准绳：现有提交仍有效时继续完成任务；无法安全完成时执行精灵核心 `release TASK-0001`，把任务恢复为待执行，让当前或其他 Agent 继续推进。未提交现场会保留，不会被自动回滚。

已标记为失败的任务可显式重试：

```text
/taskpilot retry TASK-0001
```

失败不会自动回滚文件，也不会无限重试。

TaskPilot 不会：

- stash、restore、clean、强推或自动解决 Git 冲突；
- 覆盖已有 Hook 或未托管的 Cursor 安装；
- 绕过工具、模型、能力或时间窗口硬约束；
- 在登记或认领推送失败后开始实施；
- 打印远端 URL 或把凭据写入日志。

TaskPilot 托管文件有未提交改动、detached HEAD、缺少 upstream 或 Git 操作未结束时，启动会被拒绝；无关工作区改动不会被当作阻断。隔离模式在主工作区存在本地独有的托管文件变更或与远端没有共同祖先时拒绝创建；仅落后远端不会阻断，也不会自动 pull 或移动主工作区。私有工作区脏或存在未同步提交时，停用和删除会拒绝并保留现场。`in-place` 模式若远端已更新且工作区有改动，同步会暂停，冲突现场和无关改动都会原样保留。

## 发布与维护打包

`scripts/release.py` 是 TaskPilot 仓库的唯一发布与打包入口。以下命令均在仓库根目录执行；它不是业务项目安装后使用的 `task_runner.py`。

### 三种运行模式

| 模式 | 命令 | 版本行为 | 检查范围 | 默认产物 |
| --- | --- | --- | --- | --- |
| 完整发布 | `python scripts/release.py` | 默认递增 patch | 版本同步、Shell、回归测试、Lint、类型检查、Qoder 校验、打包验证 | Qoder 包 |
| 当前版本完整验证 | `python scripts/release.py --no-bump` | 不递增 | 与完整发布相同 | Qoder 包 |
| 仅打包 | `python scripts/release.py --build-only` | 不递增 | 只校验版本一致性、构建并验证归档 | Qoder 和 Cursor 双包 |

维护脚本、发布工具、CI 和内部重构不需要发布新版本时，使用 `--build-only`。只有面向用户的功能或修复需要发布时，才执行完整发布。

### 环境要求

- 完整发布和 `--no-bump`：Python 3.11+、Bash、Git、Qoder CLI，以及 `pytest`、`ruff`、`pyright`。
- `--build-only`：只需要 Python 3.11+ 和完整的仓库源码，不依赖 Bash、Git、Qoder CLI 或测试工具。
- 完整发布默认要求 Git 工作区干净；开发阶段可用 `--allow-dirty` 跳过该检查。
- 自动递增版本要求 `CHANGELOG.md` 的 `Unreleased` 有可发布内容。
- `--no-bump` 要求当前版本已有带日期的正式 CHANGELOG 标题，且 `Unreleased` 为空。
- 即使只构建 Cursor 包，完整发布仍会执行 Qoder 插件校验，因此仍需 Qoder CLI。

### 参数说明

| 参数 | 取值与默认值 | 说明 |
| --- | --- | --- |
| `-h`, `--help` | 无参数 | 显示命令行帮助后退出，不修改文件或构建发布包。 |
| `--kind {qoder,cursor,all}` | 完整发布默认 `qoder`；`--build-only` 默认 `all` | 选择构建宿主。`all` 生成双宿主包。两种模式均使用此参数。 |
| `--output-dir PATH` | 默认 `dist` | 指定 ZIP 和 `.zip.sha256` 的输出目录；相对路径按当前工作目录解析。两种模式均使用此参数。 |
| `--allow-dirty` | 开关，默认关闭 | 只对完整发布生效，允许在未提交工作区上运行校验。不会暂存、提交或清理现场改动；`--build-only` 会忽略此参数。 |
| `--bump {patch,minor,major}` | 完整发布默认 `patch` | 完整发布前递增版本。`patch` 用于兼容修复，`minor` 用于向后兼容的新功能，`major` 用于不兼容变更。不能与 `--build-only` 同用。 |
| `--no-bump` | 开关，默认关闭 | 完整发布但不递增版本，仍执行全部发布检查并构建当前版本包。不能替代 `--build-only`。 |
| `--build-only` | 开关，默认关闭 | 只构建并验证当前版本包，不递增版本，也不执行 Shell、测试、Lint、类型检查或 Qoder 校验。不能与 `--bump` 同用。 |

参数组合建议：

- `--kind` 和 `--output-dir` 可用于完整发布、`--no-bump` 和 `--build-only`。
- `--bump` 与 `--no-bump` 只用于完整发布，建议二选一；当前若同时提供，以 `--no-bump` 为准。
- `--allow-dirty` 只影响完整发布的工作区检查；`--build-only` 本身不检查工作区，也会忽略 `--allow-dirty`。
- `--build-only` 与 `--no-bump` 同时出现时只执行打包，无需这样组合。
- 不带 `--kind` 时，完整发布只构建 Qoder 包；`--build-only` 构建 Qoder 和 Cursor 双包。

### 完整发布流程

1. 先把本次功能或修复记录到 `CHANGELOG.md` 的 `Unreleased`，并提交推送当前改动，使工作区干净。
2. 执行 `python scripts/release.py`，或按变更类型选择 `--bump minor` / `--bump major`。
3. 脚本以 `.qoder-plugin/plugin.json` 为版本基准，同步 `.cursor-plugin/plugin.json`、`scripts/_plugin_common.py` 的 `PLUGIN_VERSION`、`install.sh` 的 `INSTALLER_VERSION`、中英文 GUIDE 的版本示例、测试中的旧版本断言和 CHANGELOG。
4. `Unreleased` 内容自动归入带当天日期的新版本标题，随后执行 Shell 语法、回归测试、Ruff、Pyright 和 Qoder 插件校验。
5. 构建确定性 ZIP 和 SHA-256 文件，并验证顶层宿主清单、插件名、版本号、安全路径、校验值及 Qoder 包 20 MB 限制。
6. 任一校验失败或中断时，回滚本次版本文件变更；错误退出码为 `2`，中断退出码为 `130`。

### 常用示例

```bash
# 查看全部参数
python scripts/release.py --help

# 修复发布：递增 patch，构建 Qoder 包
python scripts/release.py

# 新功能发布：递增 minor，同时构建双宿主包
python scripts/release.py --bump minor --kind all

# 不兼容变更发布：递增 major
python scripts/release.py --bump major

# 不递增版本，但完整验证并构建当前 Qoder 包
python scripts/release.py --no-bump

# 开发阶段允许未提交改动
python scripts/release.py --allow-dirty --bump patch

# 维护或 CI：不升版本，构建双宿主包
python scripts/release.py --build-only

# 只构建当前版本的 Cursor 包到自定义目录
python scripts/release.py --build-only --kind cursor --output-dir artifacts
```

### 输出文件

默认输出到 `dist/`。完整发布默认只生成 Qoder 包；使用 `--kind all` 或 `--build-only` 默认生成以下双宿主文件：

```text
dist/taskpilot-qoder-<version>.zip
dist/taskpilot-qoder-<version>.zip.sha256
dist/taskpilot-cursor-<version>.zip
dist/taskpilot-cursor-<version>.zip.sha256
```

归档不包含 `release.py`、测试、`.git`、`.github`、缓存目录、环境文件和常见密钥文件。Qoder 与 Cursor 包分别只包含对应宿主的顶层清单。

### 发布后操作

脚本成功后只修改版本相关文件并生成本地发布包，**不会自动提交、推送、创建 Tag 或上传制品**。请先检查 `git diff` 和发布包，再按项目规则提交推送；需要正式标签时另行创建并推送 Tag。

退出码为 `0` 表示成功，`2` 表示参数或发布错误，`130` 表示用户中断。失败回滚覆盖本次版本文件变更，不会删除输出目录中已经生成的归档。

### 常见发布问题

**提示 Unreleased 没有可发布内容？**

先补充本次变更记录；如果只是维护打包，不使用完整发布，改用 `--build-only`。

**提示工作区不干净？**

先提交并推送当前改动，或在开发阶段显式使用 `--allow-dirty`。

**只构建 Cursor，为什么仍要求 Qoder CLI？**

完整发布统一执行 Qoder 插件校验。若只需 Cursor 归档，使用 `--build-only --kind cursor`。

**`--no-bump` 和 `--build-only` 有什么区别？**

`--no-bump` 会运行完整发布检查和 Qoder 校验；`--build-only` 只校验版本一致性并打包，适合维护和 CI。

## 常见问题

**安装后为什么还要 reload？**

宿主启动时缓存插件列表。Qoder 执行 `/plugins reload`，Cursor 执行 `Developer: Reload Window`，或直接重启应用。

**停止会中断当前任务吗？**

不会。停止只阻止开始新任务，当前任务仍可完成或失败。

**为什么另一个项目也看到了 TaskPilot？**

检查安装时是否显式使用了 Qoder `--scope user`。该作用域是全局的；默认 `project` 只影响当前项目。新版安装器检测到旧 `user` 安装时会明确警告，但不会自动删除全局插件。可用 `--scope user --uninstall` 卸载旧全局安装，再用默认命令重新安装。

**卸载会丢任务吗？**

不会。项目中的 `taskpilot/` 会保留；卸载只额外清理当前项目未活动的受管运行态。

**为什么重复安装没有覆盖？**

同版本安装是幂等的；只有显式添加 `--upgrade` 才会升级受管安装。

**支持哪些宿主？**

当前支持 Qoder 和 Cursor，二者共享同一套 Python 精灵核心。

**任务会修改我当前目录里的文件吗？**

`worktree` 模式下，激活后的文件修改、验证和业务提交都在 `claim` 返回的 `workspace` 中进行，不修改用户主工作区。首次初始化仍会在主工作区创建 TaskPilot 初始提交；旧 `in-place` 模式不提供此隔离。

**为什么主目录里的任务状态没有更新？**

活动队列在私有 worktree 中维护状态并推送远端，不会自动 checkout 或合并回用户主工作区。请在方便时自行 pull/rebase；存在本地修改时由你处理冲突。

**哪些数据有安全保障？**

用户主工作区文件、index、HEAD 和已有 Hook 受流程隔离保护；私有工作区的脏改动和未同步提交会阻止停用或清理。这些保护不是加密、备份或防恶意篡改。远端数据依赖 Git 仓库权限，本地 `.git/taskpilot/` 依赖操作系统权限，强制删除仍可能丢失现场。详见[数据安全设计](DESIGN.md)。
