# TaskPilot Guide

[Back to README](README.en.md) · [中文指南](GUIDE.md) · [Migration](MIGRATION.en.md)

This guide covers architecture, full commands, task formats, routing, and recovery. For a quick introduction, start with the [README](README.en.md).

## How It Works

The TaskPilot core handles four things: reading tasks, filtering routes, publishing status, and synchronizing Git. The current IDE agent performs the actual code changes and project verification.

![How Agent Task Spirit works](assets/architecture.svg)

The project working directory contains by default:

- `taskpilot/tasks.md`: the immutable task list maintained by you.
- `taskpilot/tasks/`: standalone descriptions for complex tasks; initialization includes a greeting demo.
- `taskpilot/status.md`: status and execution records maintained by TaskPilot.
- `taskpilot/agents.toml`: tools, models, capabilities, and off-peak time windows.
- `taskpilot/routing.toml`: hard constraints for each task.

Tasks advance in file order. The core first registers candidate executors, then confirms a single owner, and only then hands the task to the current agent. Status is synchronized through the Git remote, so different computers and tools can share one queue.

## Installation, Upgrade, and Uninstall

### Requirements

- Bash, `curl`, Git, and Python 3.11+
- Qoder or Cursor installed

A Git branch, upstream, author identity, and clean working tree are **runtime requirements for starting tasks**, not requirements for installing the plugin itself.

### One-Click Installation

Open a terminal at the root of the target Git project and choose the command that matches your network:

```bash
# Gitee (recommended in China)
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash

# GitHub mirror
curl -fsSL https://raw.githubusercontent.com/yuanliangding/taskpilot/main/install.sh | bash
```

The script detects the host automatically:

- Qoder: installs at `user` scope by default.
- Cursor: installs to the local plugin directory `~/.cursor/plugins/local/taskpilot/`.

You can also specify the host explicitly:

```bash
# Qoder
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host qoder --scope user

# Cursor
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host cursor

# Pin a version
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --ref v0.3.0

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
# Qoder; must match the installation scope
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host qoder --scope user --uninstall

# Cursor
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --host cursor --uninstall

# Preview uninstall
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash -s -- --uninstall --dry-run
```

Uninstalling **does not delete** `.taskpilot.toml` or `taskpilot/` files in your project. Repeated uninstalls report `not-installed`. If Cursor installation files were manually modified or the receipt is invalid, uninstall refuses to delete them so you can inspect the situation first.

### Manual Installation / Uninstallation from Source

```bash
# Install
python3 /path/to/taskpilot/scripts/install.py --host qoder --scope user --repo /path/to/project
python3 /path/to/taskpilot/scripts/install.py --host cursor --scope local --repo /path/to/project

# Uninstall
python3 /path/to/taskpilot/scripts/uninstall.py --host qoder --scope user --repo /path/to/project
python3 /path/to/taskpilot/scripts/uninstall.py --host cursor --scope local --repo /path/to/project
```

## First Use

Before starting, make sure the current branch is not detached, Git author identity is configured, the working tree is clean, and no merge, rebase, or cherry-pick is in progress. Uninitialized projects must also track an `origin` upstream, have no unpushed local commits, and have no existing `post-commit` hook. Initialized projects must track the remote configured in `.taskpilot.toml`.

### Automatic Initialization

Run `/taskpilot start` in a Qoder or Cursor conversation. If the project is not initialized, Agent Task Spirit runs `init --commit`: it creates the configuration, task, status, and routing files plus the greeting demo, commits only these initial files, pushes them to `origin`, and then continues startup.

If the initialization commit succeeds but the push fails, the local commit is preserved. Retry the `git push` command shown in the error message, then run `/taskpilot start` again.

### Manual Initialization

You can also run the following from the project root:

```bash
python3 /path/to/taskpilot/scripts/task_runner.py init --commit
```

This creates `.taskpilot.toml`, `taskpilot/tasks.md`, `taskpilot/status.md`, `taskpilot/agents.toml`, `taskpilot/routing.toml`, and `taskpilot/tasks/TASK-0001.md`, then commits and pushes automatically. New projects include a greeting example task that references a standalone description file and requires no file changes.

Running `init` without `--commit` only creates the files; you commit them yourself.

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
| `/taskpilot start` | Start or resume the queue; initializes, commits, and pushes when needed, and resumes first if stopped |
| `/taskpilot status` | Read-only view of the branch, working tree, stop signal, and task counts |
| `/taskpilot stop` | Publish a stop signal so no new tasks start; deactivate the session when idle |
| `/taskpilot resume` | Resume an initialized, stopped queue; does not initialize a new project |
| `/taskpilot retry TASK-0001` | Retry a failed task |

### Stop Semantics

`stop` does not forcibly kill a process:

1. It immediately publishes the `Taskpilot: stop` signal.
2. If no task is running, it removes the hook and session lock.
3. If a task is running, it lets the task finish or fail before leaving the loop.
4. Closing the IDE session also stops the loop without losing state.

After stopping, use `/taskpilot start` or `/taskpilot resume` to continue.

### Use the Core Directly

If you do not want to use the slash command, you can run the core directly:

```bash
python3 /path/to/taskpilot/scripts/task_runner.py status
python3 /path/to/taskpilot/scripts/task_runner.py init --commit
python3 /path/to/taskpilot/scripts/task_runner.py activate
python3 /path/to/taskpilot/scripts/task_runner.py claim
python3 /path/to/taskpilot/scripts/task_runner.py stop
python3 /path/to/taskpilot/scripts/task_runner.py resume
python3 /path/to/taskpilot/scripts/task_runner.py deactivate
```

`stop` and `resume` publish precise control signals through empty Git commits. They do not overwrite or clean up uncommitted work.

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

Special execution metadata lives in the project working directory, not in task descriptions or new slash arguments.

`taskpilot/agents.toml` declares execution profiles:

```toml
[profiles.qoder-default]
tool = "qoder"
models = ["model-a"]
capabilities = ["backend", "tests"]
enabled = true
```

`taskpilot/routing.toml` sets hard constraints for tasks:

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

The matching rules are simple:

- Fields within the same dimension use **OR**; different dimensions use **AND**.
- A missing field means unrestricted; an explicit empty array never matches.
- Task windows and profile windows are intersected, including overnight windows, IANA time zones, and daylight saving time.
- Ineligible tasks leave no `Ready` record and do not block later eligible tasks.
- Models and capabilities are declared in your configuration; TaskPilot does not detect the real model automatically.

See the complete [agents.toml](templates/agents.toml) and [routing.toml](templates/routing.toml) templates.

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

Startup is rejected when the working tree is dirty, HEAD is detached, an upstream is missing, or a Git operation is unfinished. Conflict artifacts are preserved as-is.

## FAQ

**Why reload after installation?**

The host caches the plugin list at startup. Run `/plugins reload` in Qoder or `Developer: Reload Window` in Cursor, or simply restart the application.

**Does stopping interrupt the current task?**

No. Stopping prevents new tasks from starting; the current task can still finish or fail.

**Does uninstalling delete my tasks?**

No. Uninstall removes only host plugin files. `.taskpilot.toml` and `taskpilot/` in your project are preserved.

**Why does reinstalling not overwrite anything?**

Installing the same version is idempotent. Only an explicit `--upgrade` upgrades a managed installation.

**Which hosts are supported?**

Qoder and Cursor are currently supported. They share the same Python core.
