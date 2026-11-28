# 扩展自测报告

## 1. 基本信息

- **扩展名称**：TaskPilot Agent任务精灵
- **扩展类型**：插件（Plugin）
- **本次版本**：v0.5.0
- **测试日期**：2026-11-29
- **发布包**：`taskpilot-qoder-0.5.0.zip`
- **发布包大小**：2,645,315 bytes（约 2.52 MiB，低于 20 MB 限制）
- **SHA-256**：`7467a39fdb87f68a11fb3fcfb1f0ab6d6e17c6bc2b9cc04afb93853e19d321f4`
- **源码提交**：`a6cf647`
- **外部服务**：不包含 MCP 服务，不需要账号、API Key 或 OAuth 授权

## 2. 测试环境与前置条件

- **客户端**：Qoder CN IDE / Qoder CLI 1.1.81
- **操作系统**：Windows 26H2，Build 26300.9974，x64
- **Python**：3.13.5
- **Git**：2.45.1.windows.1
- **Bash**：GNU Bash 5.2.26（Git for Windows / MSYS2）
- **测试项目**：临时目录中新建的隔离 Git 仓库；安装测试使用临时 `HOME` / `USERPROFILE`，未修改用户现有 Qoder 配置
- **前置权限**：本地文件读写、Git 本地仓库操作；不涉及远端凭据或外部服务

## 3. 测试用例记录

### 用例 1：发布包结构与版本一致性（必填）

- **测试目标**：验证本次 ZIP 可直接作为 Qoder 插件包提交，版本与清单一致。
- **输入 / 操作步骤**：
  1. 在仓库根目录执行 `python scripts/release.py --build-only --kind qoder`。
  2. 使用 Python `zipfile` 检查归档顶层、路径安全性和清单内容。
  3. 核对 `.zip.sha256` 与实际文件哈希。
- **预期结果**：ZIP 顶层直接包含 `.qoder-plugin/plugin.json`；版本为 0.5.0；小于 20 MB；无绝对路径、`..`、测试目录、发布脚本或缓存。
- **实际结果**：
  - 构建命令退出码为 0，输出 `构建并验证发布包`。
  - 归档共 40 个文件，大小为 2,645,315 bytes。
  - 顶层 manifest 存在，插件名为 `taskpilot`，版本为 `0.5.0`。
  - `scripts/release.py` 与 `tests/` 均未进入发布包。
  - 不安全路径检查结果为空列表。
  - SHA-256 与校验文件完全一致。
- **测试结论**：通过
- **结果证据**：

```text
size_bytes= 2645315
entries= 40
name= taskpilot
version= 0.5.0
root_manifest= True
release_script_excluded= True
tests_excluded= True
unsafe_paths= []
```

```text
7467a39fdb87f68a11fb3fcfb1f0ab6d6e17c6bc2b9cc04afb93853e19d321f4  taskpilot-qoder-0.5.0.zip
```

### 用例 2：Qoder 插件校验、隔离安装、资源识别与卸载（必填）

- **测试目标**：验证 ZIP 内容可被 Qoder 加载，Skill 与命令资源能被正确识别，卸载可回滚。
- **输入 / 操作步骤**：
  1. 执行 `qoder-cn plugins validate .`。
  2. 将本次 ZIP 解压到临时目录。
  3. 在临时项目中执行 `qoderclicn plugins install <解压目录> --scope local --json`。
  4. 执行 `qoderclicn plugins list --json`。
  5. 执行 `qoderclicn plugins uninstall taskpilot --scope local --keep-data --json`，再次列出插件。
- **预期结果**：校验通过；安装返回 `taskpilot@local` 0.5.0；列表显示 1 个 Skill 和 1 个命令；卸载后列表为空。
- **实际结果**：
  - Qoder 校验输出 `Plugin "taskpilot" is valid and ready to install.`。
  - 安装退出码为 0，返回 `ok: true`、`pluginId: taskpilot@local`、`version: 0.5.0`。
  - 列表显示 `enabled: true`，识别到 Skill `taskpilot` 和命令 `taskpilot:taskpilot`。
  - 卸载返回 `fullyRemoved: true`，最终列表为 `[]`。
- **测试结论**：通过
- **结果证据**：

```json
{"ok":true,"pluginId":"taskpilot@local","version":"0.5.0"}
```

```text
resources.skills[0].name = taskpilot
resources.commands[0].name = taskpilot:taskpilot
scope = local
enabled = true
```

```json
{"ok":true,"pluginId":"taskpilot@local","fullyRemoved":true,"reverseDependents":[]}
```

```text
最终 plugins list --json：[]
```

### 用例 3：Skill 自然语言触发与未初始化只读行为（必填）

- **测试目标**：验证在 Qoder 对话中触发 `/taskpilot status`，未初始化项目只报告状态，不创建配置或修改文件。
- **输入 / 操作步骤**：
  1. 新建临时 Git 仓库，不创建 `taskpilot/config.toml`。
  2. 使用 Qoder CLI 加载本次 ZIP 解压目录。
  3. 输入：“请执行 `/taskpilot status`。如果尚未初始化，只报告状态，不要修改任何文件。”
  4. 直接执行发布包内的 `scripts/task_runner.py status --repo <临时仓库>` 核对核心返回。
- **预期结果**：Skill 被触发；报告项目尚未初始化；不创建 `taskpilot/`、README 或 AGENTS.md；核心返回 `config.missing`。
- **实际结果**：
  - Qoder 对话退出码为 0，回复“本项目尚未初始化 TaskPilot”并明确说明未做任何修改。
  - 临时项目目录检查仍只有 `.git`。
  - 核心命令退出码为 2，输出 `error.code=config.missing message=缺少配置：taskpilot/config.toml`。
- **测试结论**：通过
- **结果证据**：

```text
Qoder result.is_error = false
结论：本项目尚未初始化 TaskPilot。
未做任何修改：没有创建文件、没有初始化、没有提交或推送。
临时项目 FILES = ['.git']
```

```text
核心 status 退出码 = 2
error.code=config.missing message=缺少配置：taskpilot/config.toml
```

### 用例 4：核心队列、路由、安装与 worktree 安全回归（必填）

- **测试目标**：验证任务领取/完成、停止/恢复、路由约束、安装卸载、版本同步和 worktree 安全边界。
- **输入 / 操作步骤**：
  1. 在仓库根目录执行 `python -m pytest -q tests`。
  2. 单独执行 worktree 脏目录与未推送提交保护测试。
- **预期结果**：全部测试通过；Windows 无符号链接权限的用例按条件跳过；安全异常场景必须保留现场。
- **实际结果**：
  - 完整测试结果：`239 passed, 7 skipped`，退出码 0。
  - 7 个跳过项均为 Windows 未启用符号链接创建权限的测试，不是失败。
  - 脏 worktree 停用/清理测试通过，保留 `partial.txt` 和会话。
  - 未推送隔离提交测试通过，返回 `worktree.unpublished` 并保留工作区与提交。
- **测试结论**：通过
- **结果证据**：

```text
239 passed, 7 skipped in 2712.20s (0:45:12)
```

```text
2 passed in 87.28s
reason = worktree.dirty / worktree.unpublished
```

### 用例 5：静态检查与插件校验（必填）

- **测试目标**：验证代码风格、类型安全和 Qoder 清单/组件有效性。
- **输入 / 操作步骤**：
  1. 执行 `python -m ruff check .`。
  2. 执行 `python -m pyright --pythonpath <当前 Python>`。
  3. 执行 `qoder-cn plugins validate .`。
- **预期结果**：无 Lint 错误、无类型错误、插件组件加载成功。
- **实际结果**：
  - Ruff：`All checks passed!`
  - Pyright：`0 errors, 0 warnings, 0 informations`
  - Qoder：识别 1 个 Skill 和 1 个命令，插件有效。
- **测试结论**：通过
- **结果证据**：

```text
All checks passed!
0 errors, 0 warnings, 0 informations
Components loaded successfully:
  - skills (1)
  - commands (1)
Plugin "taskpilot" is valid and ready to install.
```

### 用例 6：边界与异常场景（强烈推荐）

- **测试目标**：验证无效版本、嵌套 manifest、错误校验值和缺失配置时 fail-closed，不产生误导性成功结果。
- **输入 / 操作步骤**：
  1. 运行发布包结构、版本一致性和 CHANGELOG 相关测试。
  2. 在未初始化临时仓库执行 `status`。
  3. 在脏 worktree 和未推送提交场景执行停用/清理。
- **预期结果**：明确返回错误并保留现场，不覆盖有效状态。
- **实际结果**：
  - 嵌套 manifest、版本不一致、错误 SHA-256 均被拒绝。
  - 未初始化状态返回 `config.missing`，未创建任何 TaskPilot 文件。
  - 脏 worktree 与未同步提交均保留，未强制删除。
- **测试结论**：通过
- **结果证据**：完整测试套件包含上述异常断言；关键直接输出见用例 3 和用例 4。

## 4. 已知限制与注意事项

- 本插件不包含扩展 UI 或 MCP 服务，因此无需测试 UI 入口、OAuth、API Key 或服务连通性。
- Qoder CLI 的本地安装参数接受目录而不是本地 ZIP 文件；本次测试先校验 ZIP 结构，再解压到隔离目录进行 CLI 安装。Qoder Desktop 图形界面的 ZIP 拖拽导入未纳入自动化证据。
- Windows 当前账户未启用创建符号链接所需的权限，相关 7 个测试按条件跳过；其余测试全部通过。
- `init --commit` 和任务推送需要目标 Git 仓库配置有效的 `origin`；未初始化项目单独执行 `status` 时只返回缺少配置，不自动修改项目。
- 所有测试均在临时仓库或临时 HOME 中完成，报告与证据不包含真实用户路径、账号、密码、Token 或客户数据。

## 5. 截图与原始日志附件

证据归档目录：[docs/release/v0.5.0/](docs/release/v0.5.0/)。该目录纳入 Git 管理，但不会进入插件 ZIP。

### 截图清单

| 文件 | 用途 | 状态 |
| --- | --- | --- |
| `screenshots/01-plugin-validation.png` | Qoder 插件校验成功输出 | 待补充 |
| `screenshots/02-plugin-installed.png` | 插件列表显示 v0.5.0、Skill 和命令 | 待补充 |
| `screenshots/03-skill-status-uninitialized.png` | `/taskpilot status` 未初始化只读行为 | 待补充 |
| `screenshots/04-task-execution-result.png` | 启动、领取并完成任务的端到端结果 | 待补充 |
| `screenshots/05-worktree-safety.png` | 脏 worktree 或未推送提交保护 | 可选 |
| `screenshots/06-stop-resume.png` | `stop` / `resume` 状态变化 | 可选 |

### 原始日志清单

| 文件 | 用途 | 状态 |
| --- | --- | --- |
| `logs/01-package-validation.txt` | ZIP 结构、版本、大小和 SHA-256 | 待补充 |
| `logs/02-plugin-install-list-uninstall.txt` | Qoder 安装、列表和卸载输出 | 待补充 |
| `logs/03-pytest.txt` | 完整回归测试输出 | 待补充 |
| `logs/04-static-checks.txt` | Ruff、Pyright 和插件校验输出 | 待补充 |
| `logs/05-skill-status.txt` | Skill 状态对话或核心命令输出 | 待补充 |
| `logs/06-worktree-safety.txt` | worktree 安全保护输出 | 可选 |

截图和日志补充后，应在脱敏检查通过时提交到 Git；如需上传自测报告，再将关键截图嵌入报告或随审核材料提交。

## 6. 自测结论

本次 v0.5.0 发布包通过结构校验、Qoder 插件校验、隔离安装/卸载、Skill 触发、未初始化只读行为、完整回归测试、静态检查和异常安全测试。未发现阻断上架的问题。
