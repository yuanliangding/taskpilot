# TaskPilot（Agent任务精灵）

[English](README.en.md)

TaskPilot 把“任务清单”接入当前 Qoder / Cursor 对话：你按顺序写任务，Agent 逐个领取、实施、验证并同步状态。它**不启动后台 Agent，也不需要常驻进程**；关闭 IDE 后循环停止，下次调用从已保存的状态继续。

<img src="assets/logo.svg" alt="TaskPilot Agent任务精灵标志" width="96" height="96" />

## 为什么做 Agent任务精灵

我家里和公司各有一台电脑，日常会在文档、设计、编码等不同类型的任务之间切换。不同 AI 工具和模型擅长的方向不同，有些模型在晚上还有错峰优化机制。如果能让合适的工具在合适的时间处理合适的任务，就能用更低的成本把事情推得更快。

但我不希望其中一台电脑停下来，人就只能守在那里。外出时也想随时了解每台机器的任务进展，因此需要一套远程通信方案，并且能跨越 Linux、Windows 和手机等不同系统。

任务精灵就是为了解决这个问题而诞生的：把任务、执行档案和状态放进项目工作目录，以 Git 远端作为通信主干，让当前 AI Agent 按顺序接力。无论任务分布在家里的电脑还是公司的电脑，我都能通过同一套队列了解进展、暂停或恢复。

## 它解决什么

- **有序执行**：任务按文件顺序推进，已完成、失败和进行中状态都持久化。
- **避免抢任务**：通过“登记 → 认领”两阶段 Git 握手，确认唯一执行者后才开始改代码。
- **按能力分派**：可在项目里声明工具、模型、能力和错峰时间窗口，不满足条件的任务不会被领取。
- **随时暂停**：停止只阻止开始新任务，不打断当前任务；恢复后继续队列。

## 大概原理

TaskPilot 精灵核心只做四件事：读取任务、过滤路由、发布状态、同步 Git。真正的代码修改和项目验证由当前 IDE Agent 完成。

![Agent任务精灵工作原理](assets/architecture.svg)

项目中的工作目录默认包含：

- `taskpilot/tasks.md`：你维护的不可变任务清单。
- `taskpilot/tasks/`：复杂任务的独立说明文件；初始化时包含一个问候 Demo。
- `taskpilot/status.md`：TaskPilot 维护的状态与执行记录。
- `taskpilot/agents.toml`：工具、模型、能力与错峰时间窗口。
- `taskpilot/routing.toml`：每个任务的硬约束。

---

## 安装

### 环境要求

- Bash、`curl`、Git、Python 3.11+
- 已安装 Qoder 或 Cursor

Git 分支、upstream、作者身份和干净工作区是**启动任务**前的运行条件，不是安装插件本身的条件。

### 一键安装（推荐）

在目标 Git 项目根目录打开终端，按网络环境选择一条：

```bash
# Gitee（国内推荐）
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash

# GitHub 镜像
curl -fsSL https://raw.githubusercontent.com/yuanliangding/taskpilot/main/install.sh | bash
```

脚本会自动探测宿主：

- Qoder：默认安装到 `user` 作用域。
- Cursor：安装到本地插件目录 `~/.cursor/plugins/local/taskpilot/`。

也可以显式指定：

```bash
# Qoder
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
# Qoder，需与安装时一致
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host qoder --scope user --uninstall

# Cursor
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host cursor --uninstall

# 预览卸载
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --uninstall --dry-run
```

卸载**不会删除**项目中的 `.taskpilot.toml` 和 `taskpilot/` 文件。重复卸载会报告 `not-installed`。Cursor 安装文件被手改或回执异常时，卸载会拒绝删除，请先人工核对。

### 从源码手动安装 / 卸载

```bash
# 安装
python3 /path/to/taskpilot/scripts/install.py --host qoder --scope user --repo /path/to/project
python3 /path/to/taskpilot/scripts/install.py --host cursor --scope local --repo /path/to/project

# 卸载
python3 /path/to/taskpilot/scripts/uninstall.py --host qoder --scope user --repo /path/to/project
python3 /path/to/taskpilot/scripts/uninstall.py --host cursor --scope local --repo /path/to/project
```

---

## 第一次使用

启动前请确认：当前分支不是 detached HEAD、已配置 Git 作者身份、工作区干净，且没有进行中的 merge / rebase / cherry-pick。未初始化项目还必须跟踪 `origin` upstream、没有尚未推送的本地提交，且不存在 `post-commit` Hook；已初始化项目必须跟踪 `.taskpilot.toml` 中配置的 remote。

### 直接启动（推荐）

在 Qoder 或 Cursor 对话中执行：

```text
/taskpilot start
```

如果项目尚未初始化，任务精灵会自动检测并执行 `init --commit`：创建配置、任务、状态、路由文件和问候 Demo，仅提交这些初始文件并推送到 `origin`，然后继续启动。无需手工初始化或第一次提交推送。已有未推送提交或 `post-commit` Hook 时会拒绝自动初始化，避免顺带发布或触发项目逻辑。

若初始化提交成功但推送失败，本地提交会保留；按错误提示中的 `git push` 命令重试后，再执行 `/taskpilot start`。

### 写入任务

编辑 `taskpilot/tasks.md`，在 Markdown 表格中每行填写一个不可变任务：

```text
| 任务ID | 任务描述 |
| --- | --- |
| TASK-0001 | 为登录接口补充单元测试 |
| TASK-0002 | 修复移动端导航栏遮挡问题 |
| TASK-0003 | 更新安装文档 |
```

只能向表格末尾追加新 ID，不要修改、删除或重新编号已有任务。旧的 `TASK-编号 | 任务描述` 行格式仍可读取。保存后提交推送；正在运行的队列会在下次同步时读取到新任务。

复杂任务可以把完整描述写入单独文件，表格中只保留引用：

```text
| TASK-0004 | @tasks/TASK-0004.md |
```

同时在 `taskpilot/tasks/TASK-0004.md` 中编写任务内容。引用路径相对于 `tasks.md` 所在目录，不能逃逸该目录；任务散列码按说明文件内容计算，因此认领后修改说明文件也会触发 `task.changed`。

### 手动初始化（可选）

也可以在项目根目录直接执行：

```bash
python3 /path/to/taskpilot/scripts/task_runner.py init --commit
```

会创建 `.taskpilot.toml`、`taskpilot/tasks.md`、`taskpilot/status.md`、`taskpilot/agents.toml`、`taskpilot/routing.toml` 和 `taskpilot/tasks/TASK-0001.md`，并自动提交推送。新项目的任务表格会预置一条引用独立说明文件的问候示例任务，无需修改任何文件。只执行 `init` 而不添加 `--commit` 时仅创建文件，由你自行提交。

---

## 日常使用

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
```

`stop` / `resume` 通过 Git 空提交发布精确控制信号；当前工作区有未提交改动时也不会覆盖或清理现场。

---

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

---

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

---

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

**卸载会丢任务吗？**

不会。卸载只移除宿主插件文件，项目中的 `.taskpilot.toml` 和 `taskpilot/` 会保留。

**为什么重复安装没有覆盖？**

同版本安装是幂等的；只有显式添加 `--upgrade` 才会升级受管安装。

**支持哪些宿主？**

当前支持 Qoder 和 Cursor，二者共享同一套 Python 精灵核心。
