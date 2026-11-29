# TaskPilot 工作区隔离、运行控制与数据安全设计

[English](DESIGN.en.md) · [返回 README](README.md) · [使用详解](GUIDE.md)

本文说明 TaskPilot 如何在同一个 Git 仓库中隔离任务执行、控制等待进程的停止与恢复，以及对用户工作区、远端和本地数据的影响。这里的“安全”指流程隔离、防误覆盖和故障现场保留，不指加密、权限控制、备份或灾难恢复。

## 1. 设计目标

TaskPilot 需要通过 Git 远端领取任务和发布状态，但不能因此接管用户的日常工作目录。核心约束是：

- 不创建独立仓库，继续复用当前仓库的 remote 作为通信通道。
- 不自动 stash、restore、clean、提交或重置用户主工作区的业务改动。
- 任务文件修改、验证和业务提交发生在 TaskPilot 自己的 linked worktree 中。
- 用户主工作区的 HEAD、当前分支、index、已修改文件、已暂存文件和未跟踪文件不因任务生命周期而移动。
- Qoder、Cursor 和后续宿主共享同一套 Python 核心，不依赖 IDE 私有 API。
- 停止信号必须绑定会话代际；旧循环、旧停止请求和旧运行态不得操作新会话。
- 本地快速控制与 Git 远端控制互补，但都不越过当前任务和宿主 Agent 的执行边界。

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
    │   ├── runtime.json               # wait 进程身份、代际与心跳
    │   ├── runtime.lock               # 注册、心跳和停用检查的跨进程锁
    │   ├── control.json               # 本地 stop / abort 请求
    │   ├── control-ack.json           # 对应请求的一次性确认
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
4. 以 `merge-base(HEAD, upstream)` 为基线，确认主工作区没有本地独有的托管文件变更。仅落后远端不阻断激活；本地独有的业务提交也不阻断。双方没有共同祖先时拒绝激活，避免无法确认本地队列变更。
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

### 会话代际与运行身份

每个新会话都会生成唯一的 `run_id`；恢复已有活动会话时沿用原值。`activate` 返回该值，宿主循环应在此后的 `claim`、`complete`、`wait` 等命令中通过 `--run-id` 显式复用。命令入口会拒绝不匹配的代际；循环内部也会在 Git 同步后、认领发布前和状态写回前重新核对，避免无显式参数的旧进程误操作新会话。校验失败返回 `session.stale`，旧循环应立即退出，不得停用新会话。

`wait` 只有在 `session.json` 仍为活动状态且 `run_id` 匹配时才能注册。`runtime.json` 记录 PID、进程创建时间、可执行文件、宿主、阶段、心跳和代际。注册、心跳和注销先取得 `runtime.lock`，再完成会话校验、所有权检查和文件更新，防止两个进程同时注册成功；Windows 使用非阻塞字节锁，POSIX 使用 `flock`。同一时刻只允许一个已验证的等待进程拥有运行态。

### 远端通信

私有分支只存在于本地。TaskPilot 推送时使用：

```text
HEAD:refs/heads/<用户原来的远端分支>
```

因此远端看到的是用户原分支上的普通提交，不会出现 `taskpilot/<uuid>` 分支。`fetch` 只更新 remote-tracking refs，不 checkout 用户文件。

状态发布使用临时 index、`commit-tree` 和 `update-ref`，不会清空或重建用户主工作区的 index。竞争时通过 compare-and-swap 拒绝过期状态。

### 停止与中止控制

TaskPilot 同时使用本地文件和 Git 精确提交信号，二者分工不同：

| 命令 | 本地通道 | Git 通道 | 执行边界 |
| --- | --- | --- | --- |
| `stop` | 为当前 `run_id` 写入带 `request_id` 的停止请求 | 发布 `Taskpilot: stop` | 空闲 `wait` 返回 `stopped`；当前任务可完成或失败后循环退出 |
| `stop --force` | 请求停止并验证、终止已注册的 `wait` 进程树，成功终止时写入 `terminated` ACK | 发布 `Taskpilot: stop` | 只以该 `wait` 为根，不主动选择 Agent、IDE 或无关 Python 进程 |
| `abort` | 为当前 `run_id` 写入中止请求 | 发布 `Taskpilot: abort` | 空闲 `wait` 返回 `aborted`；不中断当前任务，也不直接杀进程 |
| `resume` | 删除当前代际的本地请求与 ACK | 发布 `Taskpilot: resume` | 只恢复队列，不恢复已退出的等待进程 |

等待循环在轮询边界和休眠中以 0.25 秒切片检查本地请求；收到请求后按 `request_id` 写入一次性 ACK，旧请求不会重复触发。Git 阻塞仍受 `git.timeout_seconds` 限制（默认 30 秒，范围 5..600 秒），因此本地快速停止不承诺中断正在执行的 Git 子进程。

强停只接受 `manager=taskpilot`、`kind=wait`、代际匹配且 PID、创建时间、可执行文件全部匹配的注册对象，并拒绝当前进程、父进程和不安全 PID。Windows 使用 `taskkill /T` 终止已验证根进程的进程树；POSIX 先发送 `SIGTERM`，超时后升级为 `SIGKILL`。只有根进程完成完整身份校验，子进程按操作系统进程树关系纳入终止范围。身份校验降低 PID 复用和误杀风险，但不等同于操作系统级安全隔离。远端 `abort` 只能被另一台机器在下次同步时读取，不能由发信机器直接终止远端进程；Agent 模型循环仍需宿主 Stop 按钮取消。

### 停用与清理

隔离工作区只有同时满足以下条件才会被删除：

- 会话没有进行中的任务。
- worktree 没有未提交或未跟踪改动。
- 私有分支相对 upstream 没有 ahead 或 behind 提交。
- 私有 Hook 仍与 TaskPilot 记录的散列一致。
- 运行路径不包含符号链接。
- 当前代际没有运行、无响应、未验证、陈旧或损坏的等待进程。

`deactivate` 在 Git 同步前后都在 `runtime_guard` 内检查运行态，最终删除会话前再次核对代际，避免同步期间新等待进程注册后被误删。仍有等待进程或锁被占用时返回 `runner.active`。即使会话已不活动，`cleanup` 发现异常 runtime 也会返回 `preserved` 和 `reason=runtime.active`。

出现脏工作区或未同步提交时，`deactivate` 报错并保留会话；`cleanup` 返回 `preserved` 及原因。从隔离 worktree 内部执行清理时，TaskPilot 会先切换到用户主工作区，避免目录占用导致删除失败。

普通 `cleanup` 始终保留活动会话。用户在主工作区删除并提交 `taskpilot/config.toml` 后，旧会话可能仍标记为活动，导致 `status` 读到旧队列而 `activate` 报 `config.missing`。为此，`start` 在这种配置缺失场景下使用 `cleanup --recover-stale`：核心在 `runtime_guard` 内确认这是 `worktree` 隔离会话，主工作区与私有工作区都已删除配置、没有认领记录、私有工作区干净且与 upstream 完全同步、没有活动等待进程、Hook 未修改且路径不含符号链接后，才删除失效会话和私有分支，返回 `cleaned` 与 `recovered=true`。随后 `/taskpilot start` 才执行 `init --commit` 重新初始化。

恢复清理不是强制删除：`preserved` 时保留全部现场并停止启动，不得直接删除 `.git/taskpilot/`。配置仍存在、使用 `in-place`、残留认领或有其他任务现场时，也不会恢复清理。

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
| 会话元数据 | 仅存于本地 `.git/taskpilot/session.json`，校验仓库、common dir、分支、路径边界和 `run_id` | 可被本机有权限的用户修改；不是加密存储 |
| 本地控制与进程身份 | 请求按代际和 `request_id` 隔离；强停核对注册归属、PID、创建时间和可执行文件 | 本地文件可被有权限用户篡改；不保证取消竞态、远程杀进程或中断 Agent 模型循环 |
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
- `control_signal=run|stop|abort`：Git first-parent 历史中的最新精确控制信号；`resume` 发布后显示为 `run`。
- `run_id`：活动会话代际；循环命令必须复用 `activate` 返回的值。
- `runner_state`：当前代际等待进程的状态，取值见下表。
- `stop_mode`、`stop_request_id`、`stop_requested_at`：当前代际的本地停止或中止请求。
- `stop_ack`、`stop_ack_at`：与请求 ID 匹配的一次性确认；普通停止为 `stopped`，中止为 `aborted`，强停为 `terminated`。
`stop` / `abort` 命令响应还包含：

- `local_requested`、`stop_request_id`：是否写入当前代际的本地请求及请求 ID。
- `force_result`、`force_pid`、`force_reason`：`stop --force` 的强停结果，只在执行 `--force` 且结果提供相关值时出现；它们不是 `status` 字段。

| `runner_state` | 含义 | 处理 |
| --- | --- | --- |
| `unregistered` | 没有运行态文件 | 尚无已注册等待进程 |
| `running` | 身份匹配且心跳不超过 30 秒 | 等待进程正在运行 |
| `unresponsive` | 身份匹配但心跳超过 30 秒 | 检查宿主或 Git 阻塞；不要直接删除运行态 |
| `stopped` | 进程已退出或被强停 | 可继续停用或恢复 |
| `unverified` | PID 仍存在，但身份无法验证或不匹配 | 保留现场并人工核对，禁止强停 |
| `stale` | runtime 属于其他 `run_id` | 旧命令退出，不得操作新会话 |
| `invalid` | runtime 文件损坏或 PID 无效 | 保留现场并人工检查 |

配置为 `worktree` 但尚未激活时，`stop` / `resume` 只发布远端信号，`local_applied=false`，不移动用户 HEAD；此时 `status.stopped` 读取已 fetch 的 upstream，以便 `/taskpilot start` 先恢复远端停止状态。

常见保护结果：

| 结果 | 含义 | 处理 |
| --- | --- | --- |
| `worktree.managed_dirty` | 托管文件有未提交改动 | 先核对并提交托管文件 |
| `worktree.managed_diverged` | 主工作区存在本地独有的托管文件变更，或与远端没有共同祖先 | 推送本地独有的托管文件提交，或人工核对分支历史；仅落后远端无需处理 |
| `worktree.dirty` | 私有工作区仍有现场 | 保留现场，完成或手动交接后再停用 |
| `worktree.unpublished` | 私有工作区仍有未同步提交 | 检查远端并同步，不强行删除 |
| `hook.modified` | 私有 Hook 被修改 | 人工确认后再处理 |
| `session.stale` | 命令或循环属于旧代际 | 退出旧循环，不操作新会话 |
| `runner.active` | 等待进程仍在运行，或运行态正被其他进程更新 | 先正常停止；必要时使用 `stop --force` |
| `runner.force_failed` | 强停被安全规则拒绝或终止失败 | 查看错误消息中的原因，人工核对后再处理 |
| `runtime.active` | `cleanup` 发现仍需保留的运行态 | 停止并确认等待进程退出后再清理 |
| `session.claimed` | 失效会话仍残留认领记录 | 保留现场，先完成或释放原任务，不自动清理 |
| `git.timeout` | Git 子进程达到配置时限 | 检查网络和凭据；本地停止在此期间不能中断该调用 |

## 8. 兼容性结论

Git linked worktree 是 Git 自身能力，不是 Qoder 或 Cursor 的私有概念。只要宿主能运行 Python、Git，并允许 Agent 使用命令返回的工作目录，就可以复用同一实现。未来宿主适配层只负责传递环境和调用核心，不应重新实现 Git 隔离逻辑。
