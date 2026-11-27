---
description: 启动、查看或控制 TaskPilot 任务队列
argument-hint: "[status|start|stop|retry TASK-0001]"
---

使用 `taskpilot` Skill 处理以下请求：$ARGUMENTS

默认动作：

- 无参数或 `start`：激活并循环执行未完成任务。
- `status`：只读显示队列与 Git 状态。
- `stop`：停止认领新任务并停用当前会话。
- `retry TASK-0001`：重试指定失败任务。

核心位于插件根目录 `scripts/task_runner.py`。执行核心命令时设置 `TASKPILOT_HOST=qoder`；调用方已设置 `TASKPILOT_PROFILE` 时必须保留。不要复制核心逻辑，不要启动独立 Agent。
