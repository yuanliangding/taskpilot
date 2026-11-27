# TaskPilot 抽取与迁移

[English](MIGRATION.en.md)

TaskPilot 是独立 Git 仓库。复制或 clone 整个仓库即可带走 TaskPilot；目录名与两个插件清单中的 `name` 都保持 `taskpilot`。

## 独立性

- 精灵核心只依赖 Python 3.11+ 标准库。
- 不读取任何业务项目的 `backend/`、`frontend/`、数据库、`.env` 或门禁。
- 项目实例住在目标仓库自己的 `.taskpilot.toml`、任务与状态文件，以及可选的 `agents.toml`、`routing.toml`；新项目默认使用根目录 `taskpilot/`。
- Qoder/Cursor 适配共享同一精灵核心、Skill、命令和模板。

## 抽取步骤

1. 停止并停用正在运行的 TaskPilot 会话。
2. 复制整个目录，排除 `__pycache__`、`.pytest_cache` 等本机产物。
3. 在仓库外临时目录运行离线插件校验：create-plugin 校验器只接受纯 Qoder 发布包，因此在临时副本中排除 `.cursor-plugin/`；Cursor 清单由 `tests/test_taskpilot_plugin.py` 单独校验。
4. 在临时 Git 仓库执行 `init`、`activate`、`claim`、`complete`、`deactivate` 冒烟。
5. 使用临时 HOME 验证 Cursor 安装与卸载；使用临时目录验证 Qoder local scope 安装与卸载。
6. 确认卸载只删除安装回执匹配的文件，然后发布或投入使用。

不要只复制 `SKILL.md`；精灵核心、模板、双宿主清单和安装脚本都是插件的组成部分。

## 旧任务状态兼容

0.2.0 读取旧的七列状态文件及 `待执行`、`执行中` 状态。已有 `.taskpilot.toml` 的路径不变，不需要把 `docs/tasks/` 移到 `taskpilot/`；下一次状态变更会写出包含任务散列码、工具编号、`已就绪` 和 `进行中` 的新格式。迁移前先停用所有会话并提交推送未完成的状态变更。

新协议要求登记和认领分别推送成功。旧版本工具不认识新状态列，升级时应确保所有协作工具都升级到 0.2.0 后再开始领取。

任务与状态文件现在默认使用 Markdown 表格；旧的逐行任务格式和状态表头仍可读取，已有项目无需手工改写。

## 0.3.0 路由配置迁移

0.3.0 新增可选的 `agents.toml` 与 `routing.toml`。已有项目不增加这两个文件时继续按旧行为运行；新 `init` 会创建它们。路由文件默认位于任务文件同目录，也可通过 `.taskpilot.toml` 的 `paths.agents`、`paths.routing` 显式指定。

升级前先停用所有会话。添加路由配置后，旧会话会因缺少执行档案而要求重新激活；已认领任务的路由变化会阻断恢复和完成，但不会阻止失败状态落盘。模型和能力是项目声明，不由宿主自动探测。

## 双宿主元数据边界

Qoder 当前严格校验器会把 `preserveUpstreamMetadata` 等 create-plugin 扩展元数据视为警告；TaskPilot 的 Qoder 清单因此只声明运行时接受的字段。离线校验针对排除 Cursor 清单的 Qoder 发布副本，不修改源目录，也不把 Cursor 清单冒充为 Qoder 清单。
