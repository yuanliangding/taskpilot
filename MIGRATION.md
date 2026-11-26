# TaskPilot 抽取与迁移

TaskPilot 是独立 Git 仓库。复制或 clone 整个仓库即可带走 TaskPilot；目录名与两个插件清单中的 `name` 都保持 `taskpilot`。

## 独立性

- 核心只依赖 Python 3.11+ 标准库。
- 不读取任何业务项目的 `backend/`、`frontend/`、数据库、`.env` 或门禁。
- 项目实例只住在目标仓库自己的 `.taskpilot.toml` 与配置指定的两个任务文件。
- Qoder/Cursor 适配共享同一核心、Skill、命令和模板。

## 抽取步骤

1. 停止并停用正在运行的 TaskPilot 会话。
2. 复制整个目录，排除 `__pycache__`、`.pytest_cache` 等本机产物。
3. 在仓库外临时目录运行离线插件校验：create-plugin 校验器只接受纯 Qoder 发布包，因此在临时副本中排除 `.cursor-plugin/`；Cursor 清单由 `tests/test_taskpilot_plugin.py` 单独校验。
4. 在临时 Git 仓库执行 `init`、`activate`、`claim`、`complete`、`deactivate` 冒烟。
5. 使用临时 HOME 验证 Cursor 安装与卸载；使用临时目录验证 Qoder local scope 安装与卸载。
6. 确认卸载只删除安装回执匹配的文件，然后发布或投入使用。

不要只复制 `SKILL.md`；核心、模板、双宿主清单和安装脚本都是插件的组成部分。

## 双宿主元数据边界

Qoder 当前严格校验器会把 `preserveUpstreamMetadata` 等 create-plugin 扩展元数据视为警告；TaskPilot 的 Qoder 清单因此只声明运行时接受的字段。离线校验针对排除 Cursor 清单的 Qoder 发布副本，不修改源目录，也不把 Cursor 清单冒充为 Qoder 清单。
