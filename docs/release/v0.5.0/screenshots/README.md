# v0.5.0 自测截图

将截图保存为本目录下的以下文件。PNG 优先，文件名中的序号用于在自测报告中排序。

| 文件名 | 截图内容 | 必要性 |
| --- | --- | --- |
| `01-plugin-validation.png` | `qoder-cn plugins validate .` 的校验成功输出 | 建议 |
| `02-plugin-installed.png` | Qoder 插件列表显示 `taskpilot@local`、版本 `0.5.0`、Skill 和命令 | 必填 |
| `03-skill-status-uninitialized.png` | 对话中执行 `/taskpilot status`，未初始化项目只报告状态且不修改文件 | 必填 |
| `04-task-execution-result.png` | 启动队列、领取任务并完成任务的对话或终端结果 | 必填 |
| `05-worktree-safety.png` | 脏 worktree 或未推送提交被保留的异常场景 | 可选 |
| `06-stop-resume.png` | `stop` / `resume` 的状态变化 | 可选 |

## 截图要求

- 保留关键上下文，但裁剪或遮挡用户名、真实项目路径、账号和业务数据。
- 不展示密码、Token、Cookie、API Key 或客户隐私信息。
- 终端截图需同时包含命令和结果；客户端截图需包含版本或插件名称。
- 若某个场景无法截图，可在自测报告中明确写“未测试”或改用脱敏日志，不要伪造证据。
