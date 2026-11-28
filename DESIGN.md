# TaskPilot 工作区隔离与数据安全设计

[English](DESIGN.en.md) · [返回 README](README.md) · [使用详解](GUIDE.md)

本文说明 TaskPilot 如何在同一个 Git 仓库中隔离任务执行，以及对用户工作区、远端和本地数据的影响。这里的“安全”指流程隔离、防误覆盖和故障现场保留，不指加密、权限控制、备份或灾难恢复。

## 1. 设计目标

TaskPilot 需要通过 Git 远端领取任务和发布状态，但不能因此接管用户的日常工作目录。核心约束是：

- 不创建独立仓库，继续复用当前仓库的 remote 作为通信通道。
- 不自动 stash、restore、clean、提交或重置用户主工作区的业务改动。
- 任务文件修改、验证和业务提交发生在 TaskPilot 自己的 linked worktree 中。
- 用户主工作区的 HEAD、当前分支、index、已修改文件、已暂存文件和未跟踪文件不因任务生命周期而移动。
- Qoder、Cursor 和后续宿主共享同一套 Python 核心，不依赖 IDE 私有 API。

## 2. 两种模式

新初始化项目默认使用隔离模式：

```toml
[git]
remote = "origin"
isolation = "worktree"
```

| 模式 | 执行位置 | 用户主工作区 | 适用场景 |
| --- | --- | --- | --- |
| `worktree` | `.git/taskpilot/worktrees/<uuid>` 中的 linked worktree | 激活后的任务流程不修改其文件、index 或 HEAD | 新项目，推荐 |
| `in-place` | 用户当前工作目录 | 任务直接在当前分支和文件上执行 | 旧配置兼容 |

旧配置没有 `git.isolation` 时仍按 `in-place` 读取，避免升级后突然改变执行目录。已初始化项目可显式添加 `isolation = "worktree"`；切换前应完成或交接进行中的任务，并先提交、推送 `taskpilot/config.toml`。

`in-place` 只保留“托管文件必须干净、远端冲突时暂停”的保护，不提供完整工作区隔离。隔离保障仅适用于 `worktree` 模式。

## 3. 目录与 Git 结构

普通主工作区中的布局如下：

```text
<repository>/
├── taskpilot/                         # 随项目提交的队列数据
│   ├── config.toml
│   ├── tasks.md
│   ├── status.md
│   └── ...
└── .git/
    ├── taskpilot/                     # 本地运行态，不提交
    │   ├── session.json               # 会话与隔离工作区元数据
    │   ├── runner.lock
    │   ├── hook.sha256
    │   ├── worktrees/<uuid>/          # TaskPilot linked worktree
    │   └── hooks/<uuid>/post-commit   # TaskPilot 私有 Hook
    ├── config                         # 共享仓库配置
    ├── config.worktree                # 标准 per-worktree 配置
    └── worktrees/<uuid>/              # Git 的 linked worktree 管理数据
```

如果用户本身就在一个 linked worktree 中，`.git/taskpilot/` 位于 Git common dir，而不是该工作目录内的 `.git` 文件旁边。所有 TaskPilot worktree 仍共享同一 common dir。

linked worktree 共享对象数据库、refs、tags 和 remote 配置，但拥有独立的工作目录、index、HEAD 和当前分支。因此 TaskPilot 的提交会进入当前仓库的本地 Git 对象库，但不会移动用户主工作区的 HEAD。

## 4. 激活与同步生命周期

### 激活

1. 校验用户当前分支、upstream、作者身份和 Git 操作状态。
2. 仅要求主工作区的 TaskPilot 托管文件干净；无关业务改动可以保留。
3. `fetch` 配置的 remote，不拉取或切换用户主分支。
4. 确认主工作区 HEAD 中的托管文件与远端 upstream 一致。若存在未推送的托管文件变更，拒绝创建隔离基线。
5. 从 `origin/<用户分支>` 创建私有分支 `taskpilot/<16 位十六进制>` 和 linked worktree。
6. 为私有 worktree 配置 `core.hooksPath`，安装 TaskPilot 自己的 `post-commit` Hook。

创建 worktree、TaskPilot push 和初始化提交会临时禁用用户 Hook，避免触发 `post-checkout`、`pre-push` 或 `post-commit`。用户已有 Hook 不会被覆盖；隔离 worktree 的业务提交只运行 TaskPilot 私有 Hook。

### 任务执行

`claim`、`complete`、`fail`、`release`、`retry`、`wait` 和 `deactivate` 会依据共享 `session.json` 自动解析到私有 worktree。`claim` 返回的 `workspace` 是 Agent 实施任务的唯一文件操作位置。

Agent 应：

1. 切换到返回的 `workspace`。
2. 在该目录修改本任务文件并运行项目验证。
3. 精确暂存本任务文件，不使用 `git add -A`。
4. 在该目录创建带 `Taskpilot-Task: <任务ID>` trailer 的业务提交。
5. 返回用户主工作区或通过 `--repo <主仓库>` 调用下一个 TaskPilot 命令。

用户主工作区中的 `taskpilot/status.md` 在任务运行期间可能显示旧状态；活动队列的状态来自私有 worktree，并通过远端同步。

### 远端通信

私有分支只存在于本地。TaskPilot 推送时使用：

```text
HEAD:refs/heads/<用户原来的远端分支>
```

因此远端看到的是用户原分支上的普通提交，不会出现 `taskpilot/<uuid>` 分支。`fetch` 只更新 remote-tracking refs，不 checkout 用户文件。

状态发布使用临时 index、`commit-tree` 和 `update-ref`，不会清空或重建用户主工作区的 index。竞争时通过 compare-and-swap 拒绝过期状态。

### 停用与清理

隔离工作区只有同时满足以下条件才会被删除：

- 会话没有进行中的任务。
- worktree 没有未提交或未跟踪改动。
- 私有分支相对 upstream 没有 ahead 或 behind 提交。
- 私有 Hook 仍与 TaskPilot 记录的散列一致。
- 运行路径不包含符号链接。

出现脏工作区或未同步提交时，`deactivate` 报错并保留会话；`cleanup` 返回 `preserved` 及原因。从隔离 worktree 内部执行清理时，TaskPilot 会先切换到用户主工作区，避免目录占用导致删除失败。

## 5. 对用户工作目录的影响

### `worktree` 模式激活后

不会由 TaskPilot 自动执行：

- 修改、暂存、提交或重置用户业务文件。
- `git stash`、`git restore`、`git clean` 或自动解决冲突。
- 切换用户当前分支或移动用户 HEAD。
- 删除用户未跟踪文件。
- 覆盖用户已有 Hook。

会发生：

- 在 Git common dir 下创建 `.git/taskpilot/` 和 linked worktree。
- 创建并随后删除本地私有分支；已推送提交进入共享对象库。
- 更新 remote-tracking refs，并向用户原远端分支推送 TaskPilot 提交。
- 启用标准 `extensions.worktreeConfig`，并为私有 worktree 写入 `core.hooksPath`。该扩展设置保留在共享配置中，但不改变用户主工作区实际使用的 Hook。
- 用户主工作区的任务状态文件不会自动跟随远端更新。

### 初始化的例外

首次 `init --commit` 仍发生在用户主工作区：它创建 TaskPilot 初始文件、提交这些文件并推送，因此会移动用户 HEAD。提交使用精确 pathspec，只包含初始文件；无关修改、暂存内容和未跟踪文件保留。已有用户 Hook 不会被触发。

### 用户稍后自行同步

TaskPilot 不会把远端任务结果自动合并回用户主工作区。用户方便时应自行 `pull` 或 `rebase`。如果用户在主工作区修改了同一文件，或主工作区有独立未推送提交，需要由用户处理冲突；TaskPilot 不会代替用户解决。

## 6. 数据安全保障与边界

| 数据 | 保障 | 边界 |
| --- | --- | --- |
| 用户主工作区文件 | 激活后的任务命令在私有 worktree 执行，不代提交、stash 或清理 | Agent 仍必须遵守返回的 `workspace`；`in-place` 无此保障 |
| 用户 index 与 HEAD | 独立 worktree index/HEAD；状态发布使用临时 index | 初始化会在主工作区创建提交；用户自行 Git 操作不受限制 |
| 用户已有 Hook | 不覆盖；TaskPilot 初始化提交、worktree 创建和推送临时禁用 | 不保证用户手动执行 Git 时不触发自己的 Hook |
| 私有 worktree 未提交现场 | 脏工作区阻止停用和清理 | 不是备份；手动删除 `.git/taskpilot` 或强制 remove 会丢失现场 |
| 未同步提交 | ahead/behind 检查阻止删除 | 进程崩溃、断电或强制清理不在保护范围内 |
| 会话元数据 | 仅存于本地 `.git/taskpilot/session.json`，校验仓库、common dir、分支和路径边界 | 可被本机有权限的用户修改；不是加密存储 |
| 任务与状态 | 通过 Git 远端共享，使用任务散列和领取握手防止重复执行 | 远端仓库的访问者可按其权限读取；Git 不提供内容加密 |
| Hook 完整性 | 散列校验可防止误删被手改的受管 Hook | 只防误操作，不防恶意本机篡改 |

TaskPilot 不提供加密、备份、审计、防恶意 Agent 或灾难恢复保证。不要把密码、令牌或私钥写入任务说明、状态、提交信息或会话文件。远端任务数据的安全依赖 Git 托管平台和仓库权限；本地运行态的安全依赖操作系统权限。禁用 Git Hook 不等于禁用用户配置的 filter、LFS、签名或 remote helper；worktree checkout 等操作仍可能触发这些 Git 扩展。

## 7. 状态字段与故障判断

`status` 中的关键字段：

- `isolation=worktree`：当前活动会话使用隔离工作区。
- `workspace`：Agent 应执行任务文件操作的绝对路径。
- `branch`：活动执行分支；隔离模式通常是私有 `taskpilot/...` 分支。
- `clean`：活动执行工作区是否干净。
- `user_worktree_clean`：用户主工作区是否干净，只用于提示，不是隔离模式的启动阻断条件。

配置为 `worktree` 但尚未激活时，`stop` / `resume` 只发布远端信号，`local_applied=false`，不移动用户 HEAD；此时 `status.stopped` 读取已 fetch 的 upstream，以便 `/taskpilot start` 先恢复远端停止状态。

常见保护结果：

| 结果 | 含义 | 处理 |
| --- | --- | --- |
| `worktree.managed_dirty` | 托管文件有未提交改动 | 先核对并提交托管文件 |
| `worktree.managed_diverged` | 主工作区 HEAD 的托管文件与远端不同 | 先提交推送，再启用隔离 |
| `worktree.dirty` | 私有工作区仍有现场 | 保留现场，完成或手动交接后再停用 |
| `worktree.unpublished` | 私有工作区仍有未同步提交 | 检查远端并同步，不强行删除 |
| `hook.modified` | 私有 Hook 被修改 | 人工确认后再处理 |

## 8. 兼容性结论

Git linked worktree 是 Git 自身能力，不是 Qoder 或 Cursor 的私有概念。只要宿主能运行 Python、Git，并允许 Agent 使用命令返回的工作目录，就可以复用同一实现。未来宿主适配层只负责传递环境和调用核心，不应重新实现 Git 隔离逻辑。
