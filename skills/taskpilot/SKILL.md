---
name: taskpilot
description: 执行 Git 同步的 Vibe Coding 任务队列。用户要求启动、继续、停止、重试 TaskPilot，或要求依次完成项目配置的远程任务时使用。
description_zh: 在当前对话中认领、实施并同步任务，不启动独立 Agent。
user-invocable: true
argument-hint: "[status|start|stop|resume|retry TASK-0001]"
---

# TaskPilot 任务执行工作流

## 定位精灵核心

优先使用 PATH 中的 `taskpilot`；不可用时用 Python 运行本 Skill 所在插件根目录的 `scripts/task_runner.py`。插件根目录是 `skills/taskpilot/` 的上两级。命令可在目标项目根目录执行，也可追加 `--repo <项目根>`；活动隔离会话会自动解析到私有 worktree。

## 启动前

1. 读取目标项目自己的 `AGENTS.md`、`README.md` 和适用规则；读取 `taskpilot/config.toml`，并读取其中配置的任务目录说明文件及 `tasks.md`、`status.md`（若存在）。
2. 执行 `status`。缺少 `taskpilot/config.toml` 时先不修改项目；`status`、`stop`、`resume` 或 `retry` 请求只报告尚未初始化。
3. 自动初始化前确认：当前分支不是 detached HEAD、已跟踪 `origin` upstream、没有尚未推送的本地提交、已配置 Git 作者身份、没有进行中的 Git 操作。已初始化项目启动前确认分支与 Git 状态正常，并跟踪配置的 remote。TaskPilot 托管文件必须没有未提交改动；与 TaskPilot 无关的已修改、已暂存或未跟踪文件可以保留。已有用户 Hook 不会被覆盖或触发。不代用户 stash、提交或清理这些阻断。
4. 配置缺失且用户请求无参数或 `start` 时，执行 `init --commit`，自动创建、提交并推送初始文件；只提交初始文件，不代提交无关改动。成功后重新执行 `status`。若远端已更新且工作区仍有改动，同步会暂停以避免覆盖现场。
5. 保留调用方环境中的 `TASKPILOT_PROFILE`；宿主命令包装会设置 `TASKPILOT_HOST`。无参数或 `start` 请求且 `status` 显示 `stopped=true` 时，先执行 `resume`。执行 `activate`，然后进入循环。

## 启动、停止与恢复

- `start` 或无参数：未初始化时先执行 `init --commit`，需要时再 `resume`，然后 `activate` 并进入持续循环。空闲时执行 `wait --until-task`，不因暂无任务结束本轮。
- `resume`：仅用于已初始化项目；需要时先 `resume`，再 `activate` 并进入持续循环。
- `status`：只执行 `status`，不激活、不领取。
- `stop`：先执行 `stop` 发布精确停止信号，再执行 `status`。若 `current=-`，继续 `deactivate`；若有进行中任务，不中断它，待其完成或失败后由循环执行 `deactivate` 并退出。
- `retry TASK-0001`：按任务参数执行 `retry`，然后重新进入循环。

## 循环

1. 执行 `claim`，读取单行 `key=value` 输出。
2. `claimed`：精灵核心已完成“登记推送、认领推送”，此时才按返回的任务描述实施并运行目标项目自己的验证。任何登记或认领推送失败都不得开始实施。若输出含 `workspace`，立即切换到该目录；它是 `worktree` 隔离模式的任务文件修改、验证和提交位置，不得改回用户主工作区实施。
3. 在 `workspace` 中精确暂存本任务文件，业务提交必须包含 `Taskpilot-Task: <任务ID>`；受管 Hook 负责推送和拉取。完成后返回主工作区，或继续用 `--repo <主仓库>` 调用精灵核心。
4. 执行 `complete <任务ID> --note <验证说明>`，随后继续 `claim`。
5. `idle`：执行 `wait --until-task`，在同一轮启动流程中持续轮询远端。该命令只在出现可执行任务（`ready`）或收到停止信号（`stopped`）时返回；`ready` 后重新 `claim`。不得在空闲时结束本轮或要求用户再次执行 `start`。路由时间窗口由精灵核心依据 `next_retry_after` 处理。
6. `stopped`：执行 `deactivate` 并退出。停止只阻止开始新任务，不中断当前任务。
7. 遇到退出码 4 或 `task.contended`：重新同步并检查状态，不重复实施；若当前任务仍可完成则继续 `complete`，否则执行 `release <任务ID>` 释放为待执行。唯一登记属于其他工具时等待，不抢占。
8. 遇到 `task.changed`、`routing.changed`、`session.invalid` 或实施失败时，不得直接停止或停用会话。先同步并核对准绳：任务描述未变且现有提交仍有效时，重试 `complete`；无法安全完成时执行 `release <任务ID>`，保留未提交现场并继续 `claim`。`release` 持续 contended 时等待后重试，只有持久 Git 阻塞才报告具体错误。

## 安全约束

- 不启动第二个 Agent、daemon 或独立 Qoder/Cursor 进程。
- `taskpilot/` 只供 TaskPilot 使用，必须随项目提交；不得在其中写入业务文档、系统设计、源代码或构建产物，也不得忽略其他 Agent 已登记的任务。
- 不绕过精灵核心直接编辑状态文件；任务散列码或路由不匹配时，按上述恢复流程完成或释放任务，不得让任务永久锁死。
- 不绕过 `taskpilot/agents.toml` 的硬约束抢任务；模型和能力由项目配置声明，不猜测当前宿主能力。
- 不使用 `git add -A`，不 stash、restore、clean、强推或自动解决冲突。
- `worktree` 隔离模式下只操作 `claim` 返回的 `workspace`；不修改用户主工作区文件、index 或 HEAD。首次 `init --commit` 会在主工作区创建 TaskPilot 初始提交，但不提交无关改动。
- 不把任务结果自动合并回用户主工作区；主目录状态可能暂时陈旧，由用户稍后自行 pull/rebase 并处理冲突。
- 停用或清理遇到 `worktree.dirty`、`worktree.unpublished`、`hook.modified` 或符号链接时保留现场，不强制删除。
- 不伪造门禁结果；验证以目标项目规则和真实命令输出为准。
- IDE 会话关闭时循环停止，下次调用从持久化状态继续。
- 不依赖宿主 Stop Hook 维持循环。
