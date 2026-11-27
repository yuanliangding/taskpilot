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

## 安装、升级与卸载

### 环境要求

- Bash、`curl`、Git、Python 3.11+
- 已安装 Qoder 或 Cursor

Git 分支、upstream、作者身份和干净工作区是**启动任务**前的运行条件，不是安装插件本身的条件。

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
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --ref v0.3.0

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

卸载**不会删除**项目中的 `taskpilot/` 工作目录。对于当前项目，它还会删除未活动且散列校验通过的受管 Hook、会话锁、会话文件和临时索引；活动会话、无法识别的会话、被手改的 Hook 或符号链接会保留并提示。重复卸载会报告 `not-installed`。Cursor 安装文件被手改或回执异常时会拒绝删除；若安装文件已手动删除但回执仍有效，则会清理剩余回执和空目录。

也可单独预览或清理项目运行态，而不卸载插件：

```bash
python3 /path/to/taskpilot/scripts/task_runner.py cleanup --dry-run
python3 /path/to/taskpilot/scripts/task_runner.py cleanup
```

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

启动前请确认：当前分支不是 detached HEAD、已配置 Git 作者身份、工作区干净，且没有进行中的 merge / rebase / cherry-pick。未初始化项目还必须跟踪 `origin` upstream、没有尚未推送的本地提交，且不存在 `post-commit` Hook；已初始化项目必须跟踪 `taskpilot/config.toml` 中配置的 remote。

### 自动初始化

在 Qoder 或 Cursor 对话中执行 `/taskpilot start`。如果项目尚未初始化，任务精灵会自动执行 `init --commit`：创建配置、任务、状态、路由文件和问候 Demo，仅提交这些初始文件并推送到 `origin`，然后继续启动。

若初始化提交成功但推送失败，本地提交会保留；按错误提示中的 `git push` 命令重试后，再执行 `/taskpilot start`。

### 手动初始化

也可以在项目根目录直接执行：

```bash
python3 /path/to/taskpilot/scripts/task_runner.py init --commit
```

会创建 `taskpilot/config.toml`、`taskpilot/tasks.md`、`taskpilot/status.md`、`taskpilot/agents.toml`、`taskpilot/routing.toml`、`taskpilot/README.md`、`taskpilot/AGENTS.md` 和 `taskpilot/tasks/TASK-0001.md`，并自动提交推送。新项目的任务表格会预置一条引用独立说明文件的问候示例任务，无需修改任何文件。

只执行 `init` 而不添加 `--commit` 时仅创建文件，由你自行提交。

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
| `/taskpilot start` | 启动或继续队列；未初始化时自动创建并提交推送，停止状态下会先恢复 |
| `/taskpilot status` | 只读查看分支、工作区、停止信号和任务计数 |
| `/taskpilot stop` | 发布停止信号，不再开始新任务；空闲时同时停用会话 |
| `/taskpilot resume` | 恢复已初始化且处于停止状态的队列；未初始化时不会自动创建项目 |
| `/taskpilot retry TASK-0001` | 重试指定失败任务 |

### 停止语义

`stop` 不是强制杀进程：

1. 立即发布 `Taskpilot: stop` 信号。
2. 如果当前没有进行中的任务，清理 Hook 和会话锁。
3. 如果当前任务正在执行，让它继续完成或失败，然后退出循环。
4. IDE 会话关闭也会停止循环，状态不会丢失。

停止后使用 `/taskpilot start` 或 `/taskpilot resume` 即可继续。

### 直接使用精灵核心

如果不通过 slash 命令，也可以直接运行精灵核心：

```bash
python3 /path/to/taskpilot/scripts/task_runner.py status
python3 /path/to/taskpilot/scripts/task_runner.py init --commit
python3 /path/to/taskpilot/scripts/task_runner.py activate
python3 /path/to/taskpilot/scripts/task_runner.py claim
python3 /path/to/taskpilot/scripts/task_runner.py stop
python3 /path/to/taskpilot/scripts/task_runner.py resume
python3 /path/to/taskpilot/scripts/task_runner.py deactivate
python3 /path/to/taskpilot/scripts/task_runner.py cleanup --dry-run
python3 /path/to/taskpilot/scripts/task_runner.py cleanup
```

`stop` / `resume` 通过 Git 空提交发布精确控制信号；当前工作区有未提交改动时也不会覆盖或清理现场。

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

特殊执行信息放在项目工作目录，不写进任务描述，也不新增 slash 参数。

`taskpilot/agents.toml` 声明执行档案：

```toml
[profiles.qoder-default]
tool = "qoder"
models = ["model-a"]
capabilities = ["backend", "tests"]
enabled = true
```

`taskpilot/routing.toml` 为任务设置硬约束：

```toml
[tasks.TASK-0001]
tools = ["qoder"]
models = ["model-a"]
capabilities = ["backend", "tests"]

[tasks.TASK-0001.schedule]
timezone = "Asia/Shanghai"
windows = [
  { days = ["mon", "tue", "wed", "thu", "fri"], start = "18:00", end = "08:00" }
]
```

匹配规则很简单：

- 同一字段内是 **OR**，不同字段之间是 **AND**。
- 字段缺失表示不限制；显式空数组表示永不匹配。
- 任务窗口与档案窗口取交集，支持跨午夜、IANA 时区和夏令时。
- 不合格任务不会留下 `已就绪` 记录，也不会阻塞后续合格任务。
- 模型和能力由你在配置中声明，TaskPilot 不自动探测真实模型。

完整模板见 [agents.toml](templates/agents.toml) 和 [routing.toml](templates/routing.toml)。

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

工作区不干净、detached HEAD、缺少 upstream 或 Git 操作未结束时，启动会被拒绝。冲突现场会原样保留。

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
