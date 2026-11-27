---
description: 启动、查看或控制 TaskPilot 任务队列
argument-hint: "[status|start|stop|stop --force|abort|resume|retry TASK-0001]"
---

使用 `taskpilot` Skill 处理以下请求：$ARGUMENTS

默认动作：

- 无参数或 `start`：主工作区缺少配置时先执行 `cleanup --recover-stale`，仅清理已删除配置且无认领、无脏工作区、无未同步提交、无活动等待进程的失效会话；精灵核心保留现场时停止，不绕过删除。清理成功或不存在旧会话后执行 `init --commit`，仅提交初始文件并保留无关改动；若存在停止信号先执行 `resume`，再激活并持续循环。保存 `activate` 返回的 `run_id`，本轮 `claim`、`wait`、`complete` 和 `deactivate` 都追加 `--run-id`。空闲时执行 `wait --until-task`，远端出现可执行任务后自动领取执行，直到 `stop` 或 IDE 会话关闭。新项目默认 worktree 隔离，任务实施必须切换到 `claim` 返回的 `workspace`。
- `status`：先只读显示队列与 Git 状态，关注 `isolation`、`workspace`、`clean`、`user_worktree_clean`、`control_signal`、`run_id`、`runner_state` 和 `stop_ack`；用户只需要摘要时执行 `status --bar`。
- `stop`：执行带本轮 `--run-id` 的 `stop`，再查看 `status`。本地 `wait` 通常在 0.25 秒检查切片内返回 `stopped`；只有 `runner_state` 为 `unregistered` 或 `stopped` 时才停用。当前任务继续完成或失败，隔离工作区脏或未同步时保留现场。
- `stop --force`：仅在用户明确要求时执行带 `--run-id` 的 `stop --force`。只终止已验证的 TaskPilot `wait` 进程树，不杀 Agent、IDE 或任意 Python 进程。
- `abort`：执行带本轮 `--run-id` 的 `abort`，发布 `Taskpilot: abort`；`wait` 返回 `aborted` 后退出循环。它不直接杀进程，也不中断当前任务。
- `resume`：仅恢复已初始化项目；执行 `resume` 清除停止信号，再激活并持续循环。未初始化时报告尚未初始化，不修改项目。
- `retry TASK-0001`：重试指定失败任务。
- 异常恢复：遇到 `session.stale` 立即退出旧循环，不操作新会话；遇到 `runner.active` 保留现场并报告。`cleanup --recover-stale` 返回 `preserved` 时不得直接删除 `.git/taskpilot/`。遇到 `task.changed` 等错误时，不直接停止；能安全完成就继续 `complete`，否则用精灵核心 `release TASK-0001` 释放为待执行并继续循环。

精灵核心位于插件根目录 `scripts/task_runner.py`。执行精灵核心命令时设置 `TASKPILOT_HOST=qoder`；调用方已设置 `TASKPILOT_PROFILE` 时必须保留。不要复制精灵核心逻辑，不要启动独立 Agent。
