# TaskPilot Guide

[Back to README](README.en.md) · [中文指南](GUIDE.md)

This guide covers architecture, full commands, task formats, routing, and recovery. For a quick introduction, start with the [README](README.en.md).

## How It Works

The TaskPilot core handles four things: reading tasks, filtering routes, publishing status, and synchronizing Git. The current IDE agent performs the actual code changes and project verification.

![How Agent Task Spirit works](assets/architecture.svg)

The project working directory contains by default:

- `taskpilot/config.toml`: project configuration; both default and custom task directories use this path.
- `taskpilot/tasks.md`: the immutable task list maintained by you.
- `taskpilot/tasks/`: standalone descriptions for complex tasks; initialization includes a greeting demo.
- `taskpilot/status.md`: status and execution records maintained by TaskPilot.
- `taskpilot/agents.toml`: tools, models, capabilities, and off-peak time windows.
- `taskpilot/routing.toml`: hard constraints for each task.
- `taskpilot/README.md` and `taskpilot/AGENTS.md`: workspace purpose, commit requirements, and AI-tool boundaries.

Tasks advance in file order. The core first registers candidate executors, then confirms a single owner, and only then hands the task to the current agent. Status is synchronized through the Git remote, so different computers and tools can share one queue.

### Workspace Boundaries and Collaboration

`taskpilot/` is dedicated to TaskPilot. It is not a directory for business documentation, system design, source code, or temporary drafts. Business changes belong in the project's normal directories.

- Initialization creates `README.md` and `AGENTS.md`. Other AI tools should read them together with `tasks.md` and `status.md` before writing documentation, design, or code, so registered and running tasks are not ignored.
- Commit and push the entire workspace with the project; do not add it to `.gitignore`. This is required for agents in different locations to share one queue.
- Do not edit `status.md` manually, bypass the claim handshake or routing constraints, or place business files in the workspace.
- `.git/taskpilot/` contains local session locks, temporary indexes, and hook hashes. It is never committed.
- With a custom `--tasks` directory, configuration still lives at `taskpilot/config.toml`. Tasks, status, and agent profiles are placed in the selected directory, where `README.md` and `AGENTS.md` are also generated.

### Git Worktree Isolation

New projects default to `git.isolation = "worktree"`. TaskPilot does not create a separate repository. It creates a linked worktree under the same Git common dir; in a normal primary worktree, the path is `.git/taskpilot/worktrees/<uuid>`. Session metadata, locks, and private hooks also live in `.git/taskpilot/` and are never committed.

```toml
[git]
remote = "origin"
isolation = "worktree"
```

| Mode | Task execution location | Isolation guarantee |
| --- | --- | --- |
| `worktree` | TaskPilot's private linked worktree | Task workflows do not move primary-worktree files, index, or HEAD |
| `in-place` | The user's current working directory | Checks managed files and protects sync conflicts only; no full isolation |

Older configurations without `isolation` continue using `in-place`, avoiding a silent execution-directory change after upgrade. Before switching to `worktree`, finish or hand off running tasks and commit/push the configuration.

During activation, TaskPilot creates a local private branch from the fetched `origin/<user branch>`, not from the user's HEAD. After `claim` returns a `workspace`, the agent must switch there to edit files, verify, and commit. Business commits use a `Taskpilot-Task: <task ID>` trailer. The private hook pushes to `HEAD:refs/heads/<user's original remote branch>`, so the remote never receives the private branch.

In isolation mode, TaskPilot does not stash, restore, clean, commit, or reset primary-worktree business changes, overwrite user hooks, or merge task results back automatically. The primary worktree's status files may temporarily show stale state; pull/rebase later and resolve conflicts with local edits yourself. The first `init --commit` is the exception: it creates and commits TaskPilot initial files in the primary worktree, but does not commit unrelated changes or trigger user hooks.

Deactivation and cleanup remove an isolated worktree only when it is clean, fully synchronized with upstream, and its hook hash still matches. Dirty worktrees, unsynchronized commits, unknown sessions, modified hooks, and symbolic links are preserved. In `status`, `clean` describes the active execution worktree and `user_worktree_clean` describes the user's primary worktree; the latter is informational in isolation mode, not a startup blocker.

See the [Worktree Isolation and Data Safety Design](DESIGN.en.md) for the complete layout, remote model, impact, and boundaries. These safety guarantees provide workflow isolation and protection against mistakes, not encryption, backup, or disaster recovery. Never write secrets into tasks, status, or session files.

## Installation, Upgrade, and Uninstall

### Requirements

- Bash, `curl`, Git, and Python 3.11+
- Qoder or Cursor installed

A Git branch, upstream, author identity, and clean TaskPilot-managed files are **runtime requirements for starting tasks**, not requirements for installing the plugin itself. Unrelated worktree changes may remain.

### One-Click Installation

Open a terminal at the root of the target Git project and choose the command that matches your network:

```bash
# Gitee (recommended in China)
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash

# GitHub public repository
curl -fsSL https://raw.githubusercontent.com/yuanliangding/taskpilot/main/install.sh | TASKPILOT_REPO_URL=https://github.com/yuanliangding/taskpilot.git bash
```

The script detects the host automatically:

- Qoder: installs at `project` scope by default and is visible only in the current project.
- Cursor: installs to `~/.cursor/plugins/local/taskpilot/`. Plugin files live in the user directory, but task data still belongs only to the current project.

Qoder's `user` scope is global and makes TaskPilot visible in every project when explicitly selected. Installation, upgrade, and uninstall operate only on host plugin files. They do not initialize a project or copy project task data into other projects.

You can also specify the host explicitly:

```bash
# Qoder, project scope by default
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host qoder

# Qoder, only when global visibility is intentionally required
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host qoder --scope user

# Cursor
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host cursor

# Pin a version
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --ref v0.5.0

# Preview only; do not modify the host
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --dry-run
```

After installation:

- Qoder: run `/plugins reload` or restart the CLI.
- Cursor: run `Developer: Reload Window` or restart the application.

### Upgrade

```bash
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --upgrade
```

Installing the same version again is safe and reports `already-installed`. Upgrading replaces only plugin files; it does not delete `taskpilot/` data in your project.

### Uninstall

Use the same script with `--uninstall`:

```bash
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --uninstall
```

Specify the same host and scope used during installation:

```bash
# Qoder, project by default; use --scope user here if that was used during installation
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host qoder --uninstall

# Cursor
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host cursor --uninstall

# Preview uninstall
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --uninstall --dry-run
```

Uninstalling **does not delete** the project's `taskpilot/` workspace. For the current project, it also removes inactive managed hooks, session locks, session files, and temporary indexes only when their hashes validate. In isolation mode, it removes the worktree and private branch only when the worktree is clean and fully synchronized with upstream. Active or unrecognized sessions, modified hooks, dirty worktrees, unsynchronized commits, and symbolic links are preserved and reported. Repeated uninstalls report `not-installed`. Cursor uninstall refuses modified installation files or invalid receipts. If installation files were manually removed but the receipt is still valid, it removes the remaining receipt and empty directories.

You can also preview or clean project runtime state without uninstalling the plugin:

```bash
python3 /path/to/taskpilot/scripts/task_runner.py cleanup --dry-run
python3 /path/to/taskpilot/scripts/task_runner.py cleanup
python3 /path/to/taskpilot/scripts/task_runner.py cleanup --recover-stale --dry-run
```

Normal `cleanup` preserves active sessions. Only `/taskpilot start`, when run from the primary worktree without `taskpilot/config.toml`, uses `cleanup --recover-stale`. Recovery also requires an old `worktree` session with no claims, a clean private worktree fully synchronized with upstream, no active waiting process, an unmodified hook, no symbolic links, and configuration absent from both worktrees. Only then are the orphaned session and private branch removed before reinitialization. A `preserved` result stops startup and retains all state; never delete `.git/taskpilot/` directly.

### Manual Installation / Uninstallation from Source

```bash
# Install
python3 /path/to/taskpilot/scripts/install.py --host qoder --repo /path/to/project
python3 /path/to/taskpilot/scripts/install.py --host cursor --scope local --repo /path/to/project

# Uninstall
python3 /path/to/taskpilot/scripts/uninstall.py --host qoder --repo /path/to/project
python3 /path/to/taskpilot/scripts/uninstall.py --host cursor --scope local --repo /path/to/project
```

## First Use

Before starting, make sure the current branch is not detached, Git author identity is configured, TaskPilot-managed files have no uncommitted changes, and no merge, rebase, or cherry-pick is in progress. Unrelated modified, staged, or untracked files may remain. Uninitialized projects must track an `origin` upstream and have no unpushed local commits. Initialized projects must track the remote configured in `taskpilot/config.toml`. Existing `post-commit` or `pre-push` hooks are not triggered by initialization commits or TaskPilot pushes. Isolation mode rejects only local-only commits that change managed files. A primary branch that merely lags behind the remote, or has local-only commits touching business files only, can still start without a pull or a new commit. Activation is rejected when the branches have no common ancestor. In `in-place` mode, pulling pauses when the remote has advanced while the worktree has changes, avoiding overwrites.

### Automatic Initialization

Run `/taskpilot start` in a Qoder or Cursor conversation. If the project is not initialized, Agent Task Spirit first checks for an orphaned isolated session. When configuration is missing, it continues only if `cleanup --recover-stale` returns `cleaned` or `not-found`. It then runs `init --commit`: it creates the configuration, task, status, and routing files plus the greeting demo, commits only these initial files, pushes them to `origin`, and continues startup. Unrelated modified, staged, or untracked files are preserved and are never committed, stashed, or cleaned automatically. If the old session still has claims, a dirty worktree, unsynchronized commits, an active waiting process, or other task state, startup stops with the `preserved` reason and retains the old state.

If the initialization commit succeeds but the push fails, the local commit is preserved. Retry the `git push` command shown in the error message, then run `/taskpilot start` again.

### Manual Initialization

You can also run the following from the project root:

```bash
python3 /path/to/taskpilot/scripts/task_runner.py init --commit
```

This creates `taskpilot/config.toml`, `taskpilot/tasks.md`, `taskpilot/status.md`, `taskpilot/agents.toml`, `taskpilot/routing.toml`, `taskpilot/README.md`, `taskpilot/AGENTS.md`, and `taskpilot/tasks/TASK-0001.md`, then commits and pushes automatically. The commit includes only these initial files; unrelated changes and staged content are preserved. New projects include a greeting example task that references a standalone description file and requires no file changes.

Running `init` without `--commit` only creates the files; you commit them yourself. The remote queue does not start until managed files are committed and pushed.

## Task File Format

### Regular Tasks

Edit `taskpilot/tasks.md` and add one immutable task per row in the Markdown table:

```text
| Task ID | Description |
| --- | --- |
| TASK-0001 | Add unit tests for the login API |
| TASK-0002 | Fix the mobile navigation bar overlay |
| TASK-0003 | Update the installation guide |
```

Append new IDs only at the end of the table. Do not modify, delete, or renumber existing tasks. The legacy `TASK-0001 | Description` line format is still readable. Save, commit, and push; a running queue reads new tasks during its next synchronization.

### Standalone Descriptions

For a complex task, write the full description in a standalone file and keep only a reference in the table:

```text
| TASK-0004 | @tasks/TASK-0004.md |
```

Write the task content in `taskpilot/tasks/TASK-0004.md`. Reference paths are relative to the directory containing `tasks.md` and cannot escape it. The task digest is calculated from the referenced file content, so editing that file after a claim also triggers `task.changed`.

The description file can be a complete Markdown document with background, goals, constraints, and acceptance criteria without conflicting with the task table format.

## Daily Commands

| Conversation command | Purpose |
| --- | --- |
| `/taskpilot start` | Start or resume the queue; safely remove a proven orphaned session when configuration is missing, then create, commit, and push only initial files, resume first if stopped, and keep polling |
| `/taskpilot status` | Read-only view of the branch, working tree, runtime identity, stop signal, and task counts; `status --bar` shows only the one-line bar |
| `/taskpilot stop` | Publish a prompt local stop request and Git stop signal; deactivate after the wait process exits |
| `/taskpilot stop --force` | Forcibly terminate a verified TaskPilot `wait` process tree |
| `/taskpilot abort` | Publish a local/remote abort signal; leave the loop after `wait` returns `aborted` |
| `/taskpilot resume` | Resume an initialized, stopped queue; does not initialize a new project |
| `/taskpilot retry TASK-0001` | Retry a failed task |

### Stop Semantics

The three control modes serve different purposes:

| Spirit core command | Behavior | Does not |
| --- | --- | --- |
| `stop` | Write a local stop request and publish `Taskpilot: stop`; idle `wait` returns `stopped`, then the loop deactivates | Interrupt the current task or kill a process directly |
| `stop --force` | Publish the stop signal and terminate the registered, identity-matched TaskPilot `wait` process tree, reporting `force_result=terminated` | Kill the agent, Qoder/Cursor, or arbitrary Python processes |
| `abort` | Write a local abort request and publish `Taskpilot: abort`; idle `wait` returns `aborted` | Kill a process directly or interrupt the current task |

Normal `stop` checks the local request in 0.25-second slices, so idle waits usually do not last the full `loop.poll_seconds` interval (60 seconds by default). If the wait process is blocked in a Git subprocess, it must return or reach `git.timeout_seconds` (30 seconds by default, configurable from 5 to 600). The current task may still finish or fail, and `abort` does not discard an in-progress task.

Before forced termination, `stop --force` verifies `manager=taskpilot`, `kind=wait`, `run_id`, PID, process creation time, and executable. It rejects the current process, parent process, unsafe PIDs, changed identities, and objects not registered by TaskPilot. An `abort` published on another machine is only a Git control signal and cannot directly terminate the remote process. Use the host Stop button to cancel an agent model loop.

Both `start` and `resume` run continuously after one invocation. While idle, the queue uses `wait --until-task` to poll the remote and returns only when an executable task appears or a stop/abort signal is received. It does not end a cycle and ask you to start again. Closing the IDE session stops the loop but preserves persistent state. After stopping, use `/taskpilot start` or `/taskpilot resume` to continue.

### Inspect Runtime State

`status` fields related to stop control:

- `control_signal=run|stop|abort`: the latest exact control signal in Git first-parent history.
- `run_id`: the active session generation returned by `activate`; loop commands should reuse it through `--run-id`.
- `runner_state`: `unregistered` means no wait process is registered; `running` means identity and heartbeat are valid; `unresponsive` means the heartbeat is older than 30 seconds; `stopped` means the process exited or was forcibly terminated; `unverified` means the PID exists but its identity does not match; `stale` means the runtime belongs to another generation; `invalid` means the runtime file is damaged.
- `stop_mode`, `stop_request_id`, `stop_requested_at`: the local stop/abort request for the current generation.
- `stop_ack`, `stop_ack_at`: the one-shot acknowledgement result: `stopped` for normal stop, `aborted` for abort, and `terminated` for forced termination.
- `local_requested`, `force_result`, `force_pid`: whether `stop` wrote a local request and the forced-termination outcome.

Commands carrying an old `run_id` return `session.stale` and must not operate the new session. `deactivate` and `cleanup` preserve runtime state when a wait process is still registered, returning `runner.active` or preserving with `runtime.active`.

### Runtime Status Bar

`/taskpilot status` prints one compact line instead of a detailed table:

```text
TaskPilot | Waiting for tasks | Pending 1 · Running 0 · Completed 1 · Failed 0 | Active just now
```

The bar distinguishes running, waiting, loop offline, paused, and inactive states. `Loop offline` means the local session is still active but no IDE loop or heartbeat is running; remote tasks will not be claimed until you run `/taskpilot start` or `/taskpilot resume` again.

### Use the Core Directly

If you do not want to use the slash command, you can run the core directly:

```bash
python3 /path/to/taskpilot/scripts/task_runner.py status
python3 /path/to/taskpilot/scripts/task_runner.py status --bar
python3 /path/to/taskpilot/scripts/task_runner.py init --commit
python3 /path/to/taskpilot/scripts/task_runner.py activate
python3 /path/to/taskpilot/scripts/task_runner.py claim --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py wait --until-task --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py stop --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py stop --force --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py abort --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py resume
python3 /path/to/taskpilot/scripts/task_runner.py deactivate --run-id <activate.run_id>
python3 /path/to/taskpilot/scripts/task_runner.py cleanup --dry-run
python3 /path/to/taskpilot/scripts/task_runner.py cleanup
python3 /path/to/taskpilot/scripts/task_runner.py cleanup --recover-stale --dry-run
```

`cleanup --recover-stale` is a startup-recovery mode; normal `cleanup` never deletes active sessions. Recovery handles only old isolated sessions whose configuration the user removed and which have no task state. It cannot bypass `worktree.dirty`, `worktree.unpublished`, `session.claimed`, `runtime.active`, `hook.modified`, or symbolic-link protections.

`stop`, `abort`, and `resume` publish precise control signals through empty Git commits without overwriting or cleaning the scene. An active isolated session applies the local signal in its private worktree. When configured for `worktree` but not yet activated, they publish only the remote signal and do not pull or move the user's primary branch. `in-place` retains its existing local-application behavior. Local runtime state lives in `.git/taskpilot/` under the Git common dir: `runtime.json` stores wait-process identity and heartbeat, `runtime.lock` serializes registration and deactivation checks, and `control.json` / `control-ack.json` store stop requests and acknowledgements. These files are neither committed nor synchronized through Git.

## Two-Stage Claim Handshake

TaskPilot does not simply trust “I see that nobody is doing this task.” It uses two pushable state commits to confirm execution ownership.

![TaskPilot two-stage claim handshake](assets/handshake.svg)

1. **Register**: after finding the first eligible task, write your own `Ready` record and push it.
2. **Confirm**: synchronize with the remote again and verify that this is the only valid registration for the task.
3. **Claim**: change the record to `Running` and push again.
4. **Implement**: only after the second push succeeds does the core return `claimed`, allowing the agent to modify business files.
5. **Complete**: after validating the task description, executor, and business commit, write `Completed` and push.

Status publication uses Git compare-and-swap. If the remote advances in the meantime, the stale status commit is rejected and the tool rereads the remote before deciding what to do. When multiple tools register simultaneously, lexicographic executor ID order selects one winner; the others withdraw their registrations.

Task descriptions carry a SHA-256 digest. Changing a description after registration or execution causes digest validation to fail and blocks claiming, resuming, or completion. When a description comes from an `@relative-path.md` reference, the digest is calculated from that file's content.

## Tools, Models, and Off-Peak Routing

### Which File Gets Which Setting

Task descriptions and execution constraints are stored separately. Do not add tool, model, or time columns to `tasks.md`:

| File | Contents | Example |
| --- | --- | --- |
| `taskpilot/tasks.md` | Immutable task list containing only task IDs and business descriptions | `TASK-0001 → Review the backend architecture` |
| `taskpilot/agents.toml` | Models available to each tool, plus profile capabilities and availability | `tool = "qoder"`, `models = ["model-a"]` |
| `taskpilot/routing.toml` | Who may start a task, with which model, and during which hours | `[tasks.TASK-0001]` |

`routing.toml` is the task constraint file and links to `tasks.md` by task ID. Tasks without routing entries remain unrestricted, and adding a task does not require changing the task-table format.

### Complete Example

Suppose `TASK-0001` is a backend task that should start only under Qoder with `model-a`, during weekday off-peak hours from `18:00` to `08:00` the next morning.

First, write only the business task in `taskpilot/tasks.md`:

```text
| Task ID | Description |
| --- | --- |
| TASK-0001 | Review the backend architecture and suggest improvements |
```

Complex tasks can still use an `@tasks/TASK-0001.md` reference to a standalone description. Do not put tools, models, or time windows in the description, because changing it changes the task digest.

Second, declare tools, models, and execution profiles in `taskpilot/agents.toml`. This configuration matches the initialization template:

```toml
version = 1
default_profile = "qoder-default"

[hosts]
qoder = "qoder-default"
cursor = "cursor-default"

[tools.qoder]
models = ["model-a", "model-b"]

[tools.cursor]
models = ["model-c"]

[capabilities]
backend = "Backend development"
frontend = "Frontend development"
tests = "Testing and verification"

[profiles.qoder-default]
tool = "qoder"
models = ["model-a"]
capabilities = ["backend", "tests"]
enabled = true

[profiles.cursor-default]
tool = "cursor"
models = ["model-c"]
capabilities = ["frontend", "tests"]
enabled = true
```

`model-a`, `model-b`, and `model-c` are example identifiers. Replace them with your actual model names and keep `[tools.*].models` and `[profiles.*].models` consistent. TaskPilot only evaluates these declarations; it does not detect or switch the IDE's current model. Before starting the queue, the active agent's actual tool and model must match the selected profile.

Third, set hard constraints by task ID in `taskpilot/routing.toml`:

```toml
version = 1

[tasks.TASK-0001]
tools = ["qoder"]
models = ["model-a"]
capabilities = ["backend"]

[tasks.TASK-0001.schedule]
timezone = "Asia/Shanghai"
windows = [
  { days = ["mon", "tue", "wed", "thu", "fri"], start = "18:00", end = "08:00" },
]

# Another task constrained by tool and model, but not by start time
[tasks.TASK-0002]
tools = ["cursor"]
models = ["model-c"]
```

`TASK-0002` must already exist in `tasks.md`; otherwise validation reports an unknown task. If you want only one constraint, remove the other fields.

### Tool and Model Fields

| Field | Meaning | Example |
| --- | --- | --- |
| `tools` | Allowed tool identifiers | `tools = ["qoder"]` |
| `models` | Allowed model identifiers | `models = ["model-a"]` |
| `capabilities` | Allowed capabilities; the profile must have at least one | `capabilities = ["backend", "tests"]` |
| `schedule` | Time windows in which the task may start | See below |

Matching rules:

- Values within one field use **OR**; different fields use **AND**. For example, `tools = ["qoder", "cursor"]` allows either tool, but when `models = ["model-a"]` is also present, the active profile must declare `model-a`.
- A missing field is unrestricted; an explicit empty array never matches. `tools = []`, `models = []`, and `capabilities = []` are valid ways to disable matching.
- `tools` references tools declared in `agents.toml`, `models` references models declared by any tool, and `capabilities` references declared capabilities. Typos prevent startup instead of silently allowing a task.
- Model identifiers are matched globally, but the active profile's `models` must still contain at least one requested model.

### Off-Peak Time Windows

Time windows can be set in either a task route or an execution profile:

```toml
[tasks.TASK-0001.schedule]
timezone = "Asia/Shanghai"
windows = [
  # Weekday nights; days identifies the start day of an overnight window
  { days = ["mon", "tue", "wed", "thu", "fri"], start = "18:00", end = "08:00" },
  # All weekend; multiple windows use OR
  { days = ["sat", "sun"], start = "00:00", end = "24:00" },
]
```

- `days` uses lowercase English: `mon`, `tue`, `wed`, `thu`, `fri`, `sat`, `sun`.
- `start` is inclusive and `end` is exclusive. Both use 24-hour `HH:MM`; `24:00` is allowed only as an end time. Start and end cannot be equal.
- `start < end` is a same-day window. `start > end` crosses midnight, and `days` refers to the starting day. For example, Friday `18:00` to `08:00` covers Friday night and Saturday morning.
- Multiple `windows` use OR; `windows = []` means that level is never open.
- IANA time zones such as `Asia/Shanghai` are recommended and handle daylight saving time. When omitted, `timezone` defaults to `localtime` on the machine running TaskPilot.
- Task and profile windows are intersected. To constrain every task, add `[profiles.qoder-default.schedule]` to `agents.toml`; to constrain one task, add `[tasks.TASK-xxxx.schedule]` to `routing.toml`.

### Runtime Behavior

For the `TASK-0001` example above:

- At Friday `17:59`, Qoder does not register the task. The queue reports idle and provides a retry time for the next window.
- At Friday `18:00`, Qoder may enter the claim handshake only if tool, model, capability, and time constraints all match.
- Cursor and profiles that do not declare `model-a` cannot claim the task.
- Ineligible tasks leave no `Ready` record and do not block later eligible tasks.
- Time windows control when a task may **start being claimed**. They do not forcibly interrupt a task already running when the window closes. If discounted pricing has a hard cutoff, configure a timeout in the host or an external runner.

The initialization templates [agents.toml](templates/agents.toml) and [routing.toml](templates/routing.toml) also include examples that can be uncommented directly. After adding or changing an execution profile for the first time, run `/taskpilot stop` and then `/taskpilot start` to reactivate. Changing a claimed task's route during execution triggers `routing.changed`; safely release or fail the task before claiming it again.

## Failures, Retries, and Safety Boundaries

When implementation fails or errors such as `task.changed` or `routing.changed` occur, the workflow does not stop immediately. It synchronizes and checks the canonical task state first. If the existing commit is still valid, it completes the task; otherwise it runs `release TASK-0001` to return the task to pending so the current or another agent can continue. Uncommitted work is preserved and is not rolled back automatically.

Tasks explicitly marked as failed can be retried:

```text
/taskpilot retry TASK-0001
```

Failures are not rolled back automatically and are not retried infinitely.

TaskPilot does not:

- stash, restore, clean, force-push, or resolve Git conflicts automatically;
- overwrite existing hooks or unmanaged Cursor installations;
- bypass tool, model, capability, or time-window constraints;
- begin implementation after a registration or claim push fails;
- print remote URLs or write credentials to logs.

Startup is rejected when TaskPilot-managed files have uncommitted changes, HEAD is detached, an upstream is missing, or a Git operation is unfinished; unrelated worktree changes are not blockers. Isolation mode refuses creation when the primary worktree has local-only managed-file changes or no common ancestor with the remote. Merely lagging behind does not block activation and never triggers an automatic pull or a primary-worktree move. Deactivation and deletion are refused when the private worktree is dirty or has unsynchronized commits, preserving the scene. In `in-place` mode, synchronization pauses when the remote has advanced while the worktree has changes, preserving conflict artifacts and unrelated changes as-is.

## Release and Maintenance Packaging

`scripts/release.py` is the only release and packaging entry point in the TaskPilot repository. Run the commands below from the repository root. This script is for maintainers; it is not the `task_runner.py` installed into a business project.

### Operating Modes

| Mode | Command | Version behavior | Checks | Default artifacts |
| --- | --- | --- | --- | --- |
| Full release | `python scripts/release.py` | Increments patch by default | Version sync, shell syntax, regression tests, lint, type checking, Qoder validation, and archive verification | Qoder archive |
| Full validation of the current version | `python scripts/release.py --no-bump` | No increment | Same checks as a full release | Qoder archive |
| Packaging only | `python scripts/release.py --build-only` | No increment | Version consistency, archive build, and archive verification only | Qoder and Cursor archives |

Use `--build-only` for maintenance scripts, release tooling, CI, and internal refactors that do not need a new user-facing release. Use a full release only for features or fixes that should be published.

### Requirements

- Full releases and `--no-bump`: Python 3.11+, Bash, Git, the Qoder CLI, and the `pytest`, `ruff`, and `pyright` packages.
- `--build-only`: Python 3.11+ and a complete source checkout only. Bash, Git, the Qoder CLI, and test tools are not required.
- A full release requires a clean Git worktree by default. Use `--allow-dirty` to skip this check during development.
- Automatic version increments require release notes under `Unreleased` in `CHANGELOG.md`.
- `--no-bump` requires a dated formal CHANGELOG heading for the current version and an empty `Unreleased` section.
- Even a Cursor-only full release runs Qoder plugin validation, so the Qoder CLI is still required.

### Options

| Option | Values and default | Description |
| --- | --- | --- |
| `-h`, `--help` | No value | Show command-line help and exit without changing files or building archives. |
| `--kind {qoder,cursor,all}` | Full release: `qoder`; `--build-only`: `all` | Select the host archive. `all` builds both hosts. Available in every mode. |
| `--output-dir PATH` | `dist` | Directory for ZIP and `.zip.sha256` files. Relative paths resolve from the current working directory. Available in every mode. |
| `--allow-dirty` | Flag; off by default | Allow full release checks with an uncommitted worktree. It does not stage, commit, or clean up changes. Ignored by `--build-only`. |
| `--bump {patch,minor,major}` | Full release: `patch` | Increment the version before a full release. Use `patch` for compatible fixes, `minor` for backward-compatible features, and `major` for incompatible changes. Cannot be combined with `--build-only`. |
| `--no-bump` | Flag; off by default | Run all full release checks and build the current version without incrementing it. This is not a replacement for `--build-only`. |
| `--build-only` | Flag; off by default | Check version consistency, then build and verify current-version archives. Skips shell, test, lint, type, and Qoder release checks. Cannot be combined with `--bump`. |

Option combinations:

- `--kind` and `--output-dir` work with full releases, `--no-bump`, and `--build-only`.
- `--bump` and `--no-bump` are full-release options; choose one. If both are supplied, `--no-bump` currently takes precedence.
- `--allow-dirty` affects only the full-release worktree check. `--build-only` never checks the worktree and ignores `--allow-dirty`.
- If `--build-only` and `--no-bump` are supplied together, only packaging runs; there is no need to combine them.
- Without `--kind`, a full release builds only Qoder; `--build-only` builds both Qoder and Cursor.

### Full Release Process

1. Record the feature or fix under `Unreleased` in `CHANGELOG.md`, then commit and push the current changes so the worktree is clean.
2. Run `python scripts/release.py`, or select `--bump minor` or `--bump major` for the change type.
3. Using `.qoder-plugin/plugin.json` as the version source, the script synchronizes `.cursor-plugin/plugin.json`, `PLUGIN_VERSION` in `scripts/_plugin_common.py`, `INSTALLER_VERSION` in `install.sh`, both GUIDE version examples, old version assertions in tests, and CHANGELOG.
4. `Unreleased` entries move under a new version heading dated with the current day. The script then runs shell syntax checks, regression tests, Ruff, Pyright, and Qoder plugin validation.
5. It builds deterministic ZIP archives and SHA-256 files, then verifies the top-level host manifest, plugin name, version, safe paths, checksum, and the 20 MB Qoder archive limit.
6. A failed check or interruption rolls back this run's version-file changes. Errors exit with code `2`; interruption exits with code `130`.

### Examples

```bash
# Show every option
python scripts/release.py --help

# Fix release: increment patch and build the Qoder archive
python scripts/release.py

# Feature release: increment minor and build both host archives
python scripts/release.py --bump minor --kind all

# Incompatible change release: increment major
python scripts/release.py --bump major

# Fully validate and build the current Qoder version without a bump
python scripts/release.py --no-bump

# Allow uncommitted changes during development
python scripts/release.py --allow-dirty --bump patch

# Maintenance or CI: build both hosts without a version bump
python scripts/release.py --build-only

# Build only the current Cursor archive into a custom directory
python scripts/release.py --build-only --kind cursor --output-dir artifacts
```

### Output Files

Output defaults to `dist/`. A full release builds only Qoder by default; `--kind all` or the default `--build-only` mode generates both hosts:

```text
dist/taskpilot-qoder-<version>.zip
dist/taskpilot-qoder-<version>.zip.sha256
dist/taskpilot-cursor-<version>.zip
dist/taskpilot-cursor-<version>.zip.sha256
```

Archives exclude `release.py`, tests, `.git`, `.github`, caches, environment files, and common secret files. Qoder and Cursor archives each contain only their own top-level host manifest.

### After a Release

On success, the script updates version-related files and creates local archives. It **does not commit, push, create tags, or upload artifacts**. Review `git diff` and the archives, then follow the project's commit and push rules. Create and push a formal tag separately if needed.

Exit code `0` means success, `2` means an argument or release error, and `130` means interruption. Failure rollback covers this run's version-file changes; it does not delete archives already written to the output directory.

### Common Release Problems

**`Unreleased` has no publishable content?**

Add the current changes. If you only need a maintenance build, use `--build-only` instead of a full release.

**The worktree is not clean?**

Commit and push the current changes, or explicitly use `--allow-dirty` during development.

**Why does a Cursor-only build still require the Qoder CLI?**

Every full release runs Qoder plugin validation. To create only a Cursor archive, use `--build-only --kind cursor`.

**What is the difference between `--no-bump` and `--build-only`?**

`--no-bump` runs all release checks, including Qoder validation. `--build-only` checks version consistency and packages the current version, making it suitable for maintenance and CI.

## FAQ

**Why reload after installation?**

The host caches the plugin list at startup. Run `/plugins reload` in Qoder or `Developer: Reload Window` in Cursor, or simply restart the application.

**Does stopping interrupt the current task?**

No. Stopping prevents new tasks from starting; the current task can still finish or fail.

**Why can I see TaskPilot in another project?**

Check whether Qoder was explicitly installed with `--scope user`. That scope is global; the default `project` scope affects only the current project. The current installer warns when it detects a legacy `user` installation but never removes a global plugin automatically. Uninstall the old global installation with `--scope user --uninstall`, then reinstall with the default command.

**Does uninstalling delete my tasks?**

No. The project's `taskpilot/` workspace is preserved. Uninstall only additionally removes inactive managed runtime state in the current project.

**Why does reinstalling not overwrite anything?**

Installing the same version is idempotent. Only an explicit `--upgrade` upgrades a managed installation.

**Which hosts are supported?**

Qoder and Cursor are currently supported. They share the same Python core.

**Will tasks modify files in my current directory?**

In `worktree` mode, post-activation edits, verification, and business commits happen in the `workspace` returned by `claim`, not in the user's primary worktree. The first initialization still creates a TaskPilot initial commit in the primary worktree; legacy `in-place` mode does not provide this isolation.

**Why is task status unchanged in my primary directory?**

The active queue maintains status in the private worktree and pushes it remotely; it does not automatically check out or merge back into the primary worktree. Pull/rebase when convenient and resolve conflicts with local edits yourself.

**Which data has safety guarantees?**

Primary-worktree files, index, HEAD, and existing hooks are protected by workflow isolation. Dirty private-worktree changes and unsynchronized commits block deactivation or cleanup. These protections are not encryption, backup, or protection against malicious tampering. Remote data depends on Git repository permissions and local `.git/taskpilot/` depends on operating-system permissions; forced deletion can still lose work. See the [data safety design](DESIGN.en.md).
