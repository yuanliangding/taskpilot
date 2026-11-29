# TaskPilot Agent任务精灵 自测报告

## 1. 基本信息

| 项目 | 内容 |
| --- | --- |
| 扩展名称 | TaskPilot Agent任务精灵 |
| 扩展类型 | 插件（Plugin） |
| 本次版本 | v0.5.0 |
| 测试日期 | 2026-11-29 |
| 发布包 | `taskpilot-qoder-0.5.0.zip` |
| 发布包大小 | 2,646,300 bytes（约 2.52 MiB） |
| SHA-256 | `6aa4fb758ba23eaa7088e764ce15d58485253f30cb69c5b515e8ad3511e5f809` |
| 源码提交 | `e476cc5` |
| 外部服务 | 不包含 MCP 服务，不需要账号、API Key 或 OAuth 授权 |

## 2. 测试环境

| 项目 | 环境 |
| --- | --- |
| 客户端 | Qoder CN IDE / Qoder CLI 1.1.81 |
| 操作系统 | Windows 26H2，Build 26300.9974，x64 |
| Python | 3.13.5 |
| Git | 2.45.1.windows.1 |
| Bash | GNU Bash 5.2.26（Git for Windows / MSYS2） |
| 测试项目 | 临时目录中新建的隔离 Git 仓库 |
| 安装隔离 | 临时 `HOME` / `USERPROFILE`，未修改用户现有 Qoder 配置 |
| 前置权限 | 本地文件读写、Git 本地仓库操作 |

## 3. 测试结果概览

| 编号 | 测试项 | 结果 |
| --- | --- | --- |
| 1 | 发布包结构与版本一致性 | 通过 |
| 2 | Qoder 插件校验、隔离安装、资源识别与卸载 | 通过 |
| 3 | Skill 自然语言触发与状态只读行为 | 通过 |
| 4 | 核心队列、路由、安装与 worktree 安全回归 | 通过 |
| 5 | 静态检查与插件校验 | 通过 |
| 6 | 边界与异常场景 | 通过 |
| 7 | 单次启动后的持续轮询与停止信号 | 通过 |
| 8 | 远端动态新增任务与停止后重启 | 通过 |
| 9 | 显式停止、停止后重启与远端停止信号 | 通过 |

## 4. 测试用例

### 4.1 发布包结构与版本一致性

**测试目标**

验证本次 ZIP 可直接作为 Qoder 插件包提交，版本与清单一致。

**操作步骤**

1. 在仓库根目录执行 `python scripts/release.py --build-only --kind qoder`。
2. 使用 Python `zipfile` 检查归档顶层、路径安全性和清单内容。
3. 核对 `.zip.sha256` 与实际文件哈希。

**预期结果**

ZIP 顶层直接包含 `.qoder-plugin/plugin.json`；版本为 0.5.0；小于 20 MB；无绝对路径、`..`、测试目录、发布脚本或缓存。

**实际结果**

构建命令退出码为 0。归档共 40 个文件，大小为 2,646,300 bytes。顶层 manifest 存在，插件名为 `taskpilot`，版本为 `0.5.0`。`scripts/release.py` 与 `tests/` 均未进入发布包。不安全路径检查结果为空列表，SHA-256 与校验文件完全一致。

**测试日志**

```text
size_bytes=2646300
entries=40
name=taskpilot
version=0.5.0
root_manifest=True
release_script_excluded=True
tests_excluded=True
unsafe_paths=[]
SHA-256=6aa4fb758ba23eaa7088e764ce15d58485253f30cb69c5b515e8ad3511e5f809
```

**截图证据**

![Qoder 插件校验结果](screenshots/01-plugin-validation.png)

### 4.2 Qoder 插件校验、隔离安装、资源识别与卸载

**测试目标**

验证 ZIP 内容可被 Qoder 加载，Skill 与命令资源能被正确识别，卸载可回滚。

**操作步骤**

1. 执行 `qoder-cn plugins validate .`。
2. 将本次 ZIP 解压到临时目录。
3. 在临时项目中执行 `qoderclicn plugins install <解压目录> --scope local --json`。
4. 执行 `qoderclicn plugins list --json`。
5. 执行 `qoderclicn plugins uninstall taskpilot --scope local --keep-data --json`，再次列出插件。

**预期结果**

校验通过；安装返回 `taskpilot@local` 0.5.0；列表显示 1 个 Skill 和 1 个命令；卸载后列表为空。

**实际结果**

Qoder 校验输出 `Plugin "taskpilot" is valid and ready to install.`。安装退出码为 0，返回 `ok: true`、`pluginId: taskpilot@local`、`version: 0.5.0`。列表显示 `enabled: true`，识别到 Skill `taskpilot` 和命令 `taskpilot:taskpilot`。卸载返回 `fullyRemoved: true`，最终列表为 `[]`。

**测试日志**

```json
{"ok":true,"pluginId":"taskpilot@local","version":"0.5.0"}
resources.skills[0].name = taskpilot
resources.commands[0].name = taskpilot:taskpilot
scope = local
enabled = true
{"ok":true,"pluginId":"taskpilot@local","fullyRemoved":true,"reverseDependents":[]}
最终 plugins list --json：[]
```

**截图证据**

![Qoder 插件安装结果](screenshots/02-plugin-installed.png)

### 4.3 Skill 自然语言触发与状态只读行为

**测试目标**

验证在 Qoder 对话中触发 `/taskpilot status` 时，已初始化项目只报告当前状态，不激活循环、不提交或推送；未初始化项目仍返回缺少配置，不创建文件。

**操作步骤**

1. 在已初始化的测试仓库中输入 `/taskpilot status`。
2. 检查任务统计、当前任务、隔离方式、Git 状态和已完成任务信息。
3. 确认回复明确说明本次仅执行只读检查，未激活循环或提交、推送内容。
4. 在未初始化临时仓库执行发布包内的 `scripts/task_runner.py status --repo <临时仓库>`，核对核心返回。

**预期结果**

Skill 被触发；已初始化项目返回队列和 Git 状态且不做任何修改；未初始化项目返回 `config.missing`，不创建 TaskPilot 文件。

**实际结果**

Qoder 回复“TaskPilot 已初始化，当前队列空闲”，显示 `current=--`、`isolation=worktree`、`clean=true`、`user_worktree_clean=true`，并明确说明未激活循环或提交、推送任何内容。未初始化临时仓库的核心命令退出码为 2，输出 `error.code=config.missing`。

**测试日志**

```text
Qoder status: initialized=true, current=--, clean=true, isolation=worktree
read_only=true
核心 status（未初始化）退出码 = 2
error.code=config.missing message=缺少配置：taskpilot/config.toml
```

**截图证据**

![Skill 已初始化状态只读检查](screenshots/03-skill-status-readonly.png)

### 4.4 核心队列、路由、安装与 worktree 安全回归

**测试目标**

验证任务领取/完成、停止/恢复、路由约束、安装卸载、版本同步和 worktree 安全边界。

**操作步骤**

1. 在仓库根目录执行 `python -m pytest -q tests`。
2. 单独执行 worktree 脏目录与未推送提交保护测试。

**预期结果**

全部测试通过；Windows 无符号链接权限的用例按条件跳过；安全异常场景必须保留现场。

**实际结果**

完整回归基线按测试类分组执行，合计 `242 passed, 7 skipped`，退出码均为 0。本次新增的 2 个远端任务与停止后重启用例已单独通过，见 4.8。7 个跳过项均为 Windows 未启用符号链接创建权限的测试。脏 worktree 停用/清理测试通过，保留 `partial.txt` 和会话。未推送隔离提交测试通过，返回 `worktree.unpublished` 并保留工作区与提交。

**测试日志**

```text
TestLifecycle: 75 passed in 1453.83s (0:24:13)
TestFormats/TestCleanup/TestWorktreeIsolation: 45 passed, 5 skipped in 315.80s (0:05:15)
Routing/Installer/Package/Release/Plugin: 122 passed, 2 skipped in 769.37s (0:12:49)
Total: 242 passed, 7 skipped
2 passed in 87.28s
reason = worktree.dirty / worktree.unpublished
```

### 4.5 静态检查与插件校验

**测试目标**

验证代码风格、类型安全和 Qoder 清单/组件有效性。

**操作步骤**

1. 执行 `python -m ruff check .`。
2. 执行 `python -m pyright --pythonpath <当前 Python>`。
3. 执行 `qoder-cn plugins validate .`。

**预期结果**

无 Lint 错误、无类型错误、插件组件加载成功。

**实际结果**

Ruff 输出 `All checks passed!`。Pyright 输出 `0 errors, 0 warnings, 0 informations`。Qoder 识别 1 个 Skill 和 1 个命令，插件有效。

**测试日志**

```text
All checks passed!
0 errors, 0 warnings, 0 informations
Components loaded successfully:
  - skills (1)
  - commands (1)
Plugin "taskpilot" is valid and ready to install.
```

### 4.6 边界与异常场景

**测试目标**

验证无效版本、嵌套 manifest、错误校验值和缺失配置时 fail-closed，不产生误导性成功结果。

**操作步骤**

1. 运行发布包结构、版本一致性和 CHANGELOG 相关测试。
2. 在未初始化临时仓库执行 `status`。
3. 在脏 worktree 和未推送提交场景执行停用/清理。

**预期结果**

明确返回错误并保留现场，不覆盖有效状态。

**实际结果**

嵌套 manifest、版本不一致、错误 SHA-256 均被拒绝。未初始化状态返回 `config.missing`，未创建任何 TaskPilot 文件。脏 worktree 与未同步提交均保留，未强制删除。

**测试日志**

```text
nested_manifest = rejected
version_mismatch = rejected
invalid_sha256 = rejected
config_missing = returned
dirty_worktree = preserved
unpublished_commit = preserved
```

### 4.7 单次启动后的持续轮询与停止信号

**测试目标**

验证 `/taskpilot start` 或 `resume` 只需执行一次，空闲时持续轮询远端；出现可执行任务时返回 `ready`，收到远端停止信号时返回 `stopped`，且不会误用有界等待参数。

**操作步骤**

1. 执行 `python -m pytest -q tests/test_taskpilot_core.py -k wait`。
2. 核对 `wait --until-task` 的就绪返回、远端停止检测和 `--minutes` 互斥校验。
3. 核对 Skill 与命令文档均要求空闲时持续执行 `wait --until-task`，不得在空闲时结束本轮。

**预期结果**

持续等待用例全部通过；`ready` 仅在有可执行任务时返回，`stopped` 在收到停止信号时返回；`--until-task` 与 `--minutes` 同时使用时明确报错。

**实际结果**

专项测试结果为 `8 passed, 119 deselected`，退出码为 0。新增的持续轮询用例均通过；原有等待用例保持通过。Skill 与命令文档已同步为单次启动后持续轮询。

**测试日志**

```text
8 passed, 119 deselected in 211.76s (0:03:31)
ready_when_task_available = passed
remote_stop_detected = passed
remote_task_added = passed
until_task_with_minutes = rejected
skill_uses_until_task = verified
command_uses_until_task = verified
```

**截图证据**

![TaskPilot 任务完成后持续等待新任务](screenshots/04-task-execution-result.png)

### 4.8 远端动态新增任务与停止后重启

**测试目标**

验证队列空闲时远端新增 `TASK-0002` 会被持续轮询自动发现并领取；显式 `stop` 后新增任务不会被领取，再次执行 `start` 对应流程后恢复持续轮询。

**操作步骤**

1. 准备仅包含一个已完成任务的空闲队列。
2. 启动 `wait --until-task`，在轮询间隔从另一克隆追加 `TASK-0002 | 你好，这只是一个测试用的问候。` 并推送。
3. 验证等待返回 `ready`，随后 `claim` 领取 `TASK-0002`。
4. 执行 `stop`，在停止期间追加同样的远端任务，验证等待返回 `stopped`。
5. 执行 `resume` 与 `activate`（对应 `/taskpilot start` 的重启流程），再次等待并领取 `TASK-0002`。

**预期结果**

运行中新增任务自动返回 `ready` 并可领取；停止期间只返回 `stopped`；重启后恢复 `ready` 并可领取，队列统计正确。

**实际结果**

两个新增用例全部通过，结果为 `2 passed, 125 deselected`。运行中新增任务被自动发现并领取；停止期间新增任务未被领取；`resume + activate` 后再次返回 `ready` 并成功领取 `TASK-0002`。

**测试日志**

```text
2 passed, 125 deselected in 214.52s (0:03:34)
remote_task_added_while_running = ready_and_claimed
remote_task_added_while_stopped = stopped
resume_and_activate = ready_and_claimed
queue_total = 2
queue_completed = 1
queue_pending = 1
```

**截图证据**

![远端任务列表新增 TASK-0002](screenshots/05-remote-task-queue.png)

![远端状态文件显示任务完成](screenshots/06-remote-task-status.png)

![Qoder 自动领取并完成远端新增任务](screenshots/07-remote-task-auto-execution.png)

### 4.9 显式停止、停止后重启与远端停止信号

**测试目标**

验证 `/taskpilot stop` 能明确停止循环并保留工作区；停止后再次 `/taskpilot start` 能清除停止信号、恢复隔离会话和持续轮询；重新启动后收到远端停止信号时能安全退出。

**操作步骤**

1. 在任务完成后执行 `/taskpilot stop`。
2. 检查停止信号、进行中任务、会话状态和工作区状态。
3. 再次执行 `/taskpilot start`，检查主工作区同步、停止信号和隔离会话激活结果。
4. 从远端发布停止信号，检查循环退出和最终工作区状态。

**预期结果**

停止后 `stopped=true`、无进行中任务、会话返回 `inactive`，工作区保持干净；再次启动后恢复 `active` 并持续轮询；收到远端停止信号后退出循环，不遗留活动会话或隔离工作区。

**实际结果**

`/taskpilot stop` 返回 `stopped=true`，无进行中任务，会话状态为 `inactive`，隔离工作区与主工作区均保持干净。再次 `/taskpilot start` 后，主工作区与 `origin/master` 同步、无停止信号、2 个任务均已完成，隔离会话已激活并进入持续轮询。随后收到远端停止信号，循环退出，最终无活动会话或隔离工作区；主工作区干净但落后远端 10 个提交。期间一次 Git rebase 参数错误已通过同步恢复，未影响主工作区。

**截图证据**

![显式停止结果](screenshots/08-stop-result.png)

![停止后再次启动并恢复轮询](screenshots/09-start-after-stop.png)

![重新启动后收到远端停止信号](screenshots/10-start-remote-stop-result.png)

## 5. 已知限制

- 本插件不包含扩展 UI 或 MCP 服务，因此不涉及 UI 入口、OAuth、API Key 或服务连通性测试。
- Qoder CLI 的本地安装参数接受目录而不是本地 ZIP 文件；本次测试先校验 ZIP 结构，再解压到隔离目录进行 CLI 安装。Qoder Desktop 图形界面的 ZIP 拖拽导入未纳入自动化证据。
- Windows 当前账户未启用创建符号链接所需的权限，相关 7 个测试按条件跳过；其余测试全部通过。
- `init --commit` 和任务推送需要目标 Git 仓库配置有效的 `origin`；未初始化项目单独执行 `status` 时只返回缺少配置，不自动修改项目。
- 持续轮询依赖当前 Qoder 会话和 TaskPilot 进程保持运行。锁屏不会中断；注销、睡眠、休眠、关机或退出 Qoder 会停止循环。当前版本不提供脱离 IDE 会话的后台守护进程。
- 自动化测试均在临时仓库或临时 HOME 中完成；客户端截图来自本地测试项目，可能显示本机工作区路径。报告与证据不包含账号、密码、Token 或客户数据。

## 6. 自测结论

本次 v0.5.0 发布包通过结构校验、Qoder 插件校验、隔离安装/卸载、Skill 触发、状态只读行为、完整回归基线、静态检查、异常安全测试、单次启动后的持续轮询、远端动态新增任务、显式停止和停止后重启测试。未发现阻断上架的问题。

## 附录 A：测试日志索引

| 日志文件 | 内容 |
| --- | --- |
| `logs/01-package-validation.txt` | 发布包结构、版本、大小和 SHA-256 |
| `logs/02-plugin-install-list-uninstall.txt` | Qoder 插件安装、列表和卸载输出 |
| `logs/03-pytest.txt` | 完整回归测试结果 |
| `logs/04-static-checks.txt` | Ruff、Pyright 和 Qoder 插件校验输出 |
| `logs/05-skill-status.txt` | Skill 未初始化状态输出（补充证据） |
| `logs/06-worktree-safety.txt` | worktree 安全保护测试结果 |
| `logs/07-continuous-polling.txt` | 持续轮询、停止信号与参数互斥测试结果 |
| `logs/08-remote-task-and-restart.txt` | 远端动态新增任务与停止后重启测试结果 |
