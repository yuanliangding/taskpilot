---
description: 启动、查看或控制 TaskPilot 任务队列
argument-hint: "[status|start|stop|resume|retry TASK-0001]"
---

使用 `taskpilot` Skill 处理以下请求：$ARGUMENTS

默认动作：

- 无参数或 `start`：未初始化时自动执行 `init --commit`，仅提交初始文件并保留无关改动；若存在停止信号先执行 `resume`，再激活并持续循环。空闲时执行 `wait --until-task`，远端出现可执行任务后自动领取执行，直到 `stop` 或 IDE 会话关闭。新项目默认 worktree 隔离，任务实施必须切换到 `claim` 返回的 `workspace`。
- `status`：只读显示队列与 Git 状态，关注 `isolation`、`workspace`、`clean` 和 `user_worktree_clean`。
- `stop`：执行 `stop` 发布停止信号；无进行中任务时继续 `deactivate`，有进行中任务时等待其完成。隔离工作区脏或未同步时保留现场，不强制删除。
- `resume`：仅恢复已初始化项目；执行 `resume` 清除停止信号，再激活并持续循环。未初始化时报告尚未初始化，不修改项目。
- `retry TASK-0001`：重试指定失败任务。
- 异常恢复：遇到 `task.changed` 等错误时，不直接停止；能安全完成就继续 `complete`，否则用精灵核心 `release TASK-0001` 释放为待执行并继续循环。

精灵核心位于插件根目录 `scripts/task_runner.py`。执行精灵核心命令时设置 `TASKPILOT_HOST=qoder`；调用方已设置 `TASKPILOT_PROFILE` 时必须保留。不要复制精灵核心逻辑，不要启动独立 Agent。
