# TaskPilot (Agent Task Sprite)

[中文](README.md) · [Guide](GUIDE.en.md)

TaskPilot connects a task queue to your current Qoder or Cursor conversation: you add tasks in order, and the agent claims, implements, verifies, and synchronizes them one by one. It **does not launch a background agent or require a resident process**. When you close the IDE, the loop stops and resumes from its persisted state the next time you invoke it.

Public repositories: [Gitee](https://gitee.com/yuanliangding/taskpilot) · [GitHub](https://github.com/yuanliangding/taskpilot).

<img src="assets/logo.svg" alt="TaskPilot Agent Task Sprite: the user-provided original artwork, converted to icon formats without changing its content" width="96" />

## When to Use It

- You have multiple computers or AI tools and want tasks to move between them in order instead of duplicating work.
- You do not want to watch an agent continuously and still need visibility into progress while away.
- You want tasks, executors, and status to stay in the project so you can pause, resume, or hand work over at any time.

## Why I Built It

I use one computer at home and another at work, and I switch between documentation, design, coding, and other kinds of tasks throughout the day. Different AI tools and models excel at different things, and some models offer off-peak optimizations in the evening. Letting the right tool handle the right task at the right time can move work forward faster and at lower cost.

However, I do not want progress to depend on someone sitting beside a computer. When I am away, I still want to see what every machine is working on. That requires a remote communication approach that works across Linux, Windows, and mobile devices.

Agent Task Sprite was built for this problem: tasks, execution profiles, and status live in the project working directory, while a Git remote acts as the communication backbone. The current AI agent picks up tasks in sequence. No matter whether a task runs on my home or work computer, I can use the same queue to inspect progress, pause, or resume it.

## Quick Start

### 1. Install

You need Bash, `curl`, Git, Python 3.11+, and an installed Qoder or Cursor. Open a terminal at the root of the target Git project and choose the command that matches your network:

```bash
# Gitee (recommended in China)
curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash

# GitHub public repository
curl -fsSL https://raw.githubusercontent.com/yuanliangding/taskpilot/main/install.sh | TASKPILOT_REPO_URL=https://github.com/yuanliangding/taskpilot.git bash
```

After installation, run `/plugins reload` or restart the Qoder CLI. In Cursor, run `Developer: Reload Window` or restart the application. See the [guide](GUIDE.en.md#installation-upgrade-and-uninstall) for upgrade, uninstall, and source installation options.

Qoder uses `project` scope by default, so TaskPilot is visible only in the current project. Explicitly adding `--scope user` installs it globally and makes it visible in every project; this is usually unnecessary. Installing the plugin does not initialize a project or write a task queue into any other project.

### 2. Start the Queue

Run the following in a Qoder or Cursor conversation:

```text
/taskpilot start
```

If the project is not initialized, Agent Task Spirit creates the configuration, task, status, and routing files plus the greeting demo, commits only those initial files, pushes them to `origin`, and then continues startup. Unrelated modified, staged, or untracked files are preserved and are never committed or cleaned automatically; existing user hooks are neither overwritten nor triggered. Initialization is the only phase that creates a commit in the user's primary worktree. Initialized projects execute tasks in a separate Git worktree by default, so task workflows do not move the primary worktree's files, index, or HEAD.

Start only once. The queue keeps polling the remote and continues automatically after each task. While idle, it does not ask you to run `/taskpilot start` again. Newly pushed remote tasks are claimed on the next poll until you run `/taskpilot stop` or close the IDE session.

### 3. Stop and Resume

| Conversation command | Purpose |
| --- | --- |
| `/taskpilot start` | Start or resume the queue; initializes when needed, resumes first if stopped, then keeps polling the remote |
| `/taskpilot status` | Read-only view of the branch, working tree, runtime identity, stop signal, and task counts; `status --bar` shows only the one-line bar |
| `/taskpilot stop` | Publish a prompt local stop request and Git stop signal; deactivate after the wait process exits |
| `/taskpilot stop --force` | Forcibly terminate a verified TaskPilot `wait` process tree |
| `/taskpilot abort` | Publish a local/remote abort signal; leave the loop after `wait` returns `aborted` |
| `/taskpilot resume` | Resume an initialized, stopped queue |

Normal `stop` does not forcibly interrupt the current task: it can still finish or fail before the loop exits. An idle wait process usually checks the local request within a 0.25-second slice instead of waiting for the full 60-second poll; a blocking Git operation remains bounded by `git.timeout_seconds`. `stop --force` kills only a TaskPilot-registered `wait` process whose PID, creation time, and executable all match. It does not kill the agent, IDE, or arbitrary Python processes.

`abort` does not kill a process or interrupt the current task either. Another machine can only receive the Git signal; it cannot be terminated directly from this computer. Use the host Stop button to cancel an agent model loop. Closing the IDE stops the loop without losing state; use `/taskpilot start` or `/taskpilot resume` to continue.

`/taskpilot status` shows a compact one-line status bar. `Loop offline` means the session is still active but no IDE loop or heartbeat is running, so newly added tasks will not be claimed until you run `/taskpilot start` or `/taskpilot resume` again.

### 4. Add Tasks

Edit `taskpilot/tasks.md` and add one immutable task per row in the Markdown table:

```text
| Task ID | Description |
| --- | --- |
| TASK-0001 | Add unit tests for the login API |
| TASK-0002 | Fix the mobile navigation bar overlay |
| TASK-0003 | Update the installation guide |
```

Append new IDs only at the end of the table. Do not modify, delete, or renumber existing tasks. Save, commit, and push; a running queue reads new tasks during its next synchronization.

For a complex task, write the full description in a standalone file and keep only an `@relative-path.md` reference in the table. For example, use `| TASK-0004 | @tasks/TASK-0004.md |` and write the content in `taskpilot/tasks/TASK-0004.md`. See the [guide](GUIDE.en.md) for formats, routing, and recovery details.

## Worktree Isolation and Data Safety

New projects default to `git.isolation = "worktree"`: TaskPilot creates a linked worktree under `.git/taskpilot/worktrees/<uuid>` in the same repository, executes tasks on a local private branch, and pushes commits to the user's original remote branch. It does not create a separate repository or automatically stash, commit, clean, or reset business changes in the primary worktree.

Task implementation must use the `workspace` returned by `claim`. The primary worktree may still show stale task status; task results are not merged back automatically, so pull/rebase and resolve conflicts when convenient. Deactivation or cleanup preserves the scene when the isolated worktree is dirty, has unsynchronized commits, has a modified hook, or contains symbolic links.

These guarantees provide workflow isolation and protection against mistakes, not encryption or backup. Remote task data follows Git repository permissions; local `.git/taskpilot/` runtime state is not a backup, and forced deletion can still lose work. Older configurations without `git.isolation` continue using `in-place`, which does not provide full worktree isolation. See the [Worktree Isolation and Data Safety Design](DESIGN.en.md) for the full design, impact, and boundaries.

## Where the Data Lives

- `taskpilot/config.toml`: project configuration; both default and custom task directories use this path.
- `taskpilot/tasks.md`: the immutable task list maintained by you.
- `taskpilot/tasks/`: standalone descriptions for complex tasks; initialization includes a greeting demo.
- `taskpilot/status.md`: status and execution records maintained by TaskPilot.
- `taskpilot/agents.toml`: tools, models, capabilities, and off-peak time windows.
- `taskpilot/routing.toml`: hard constraints for each task.
- `taskpilot/README.md` and `taskpilot/AGENTS.md`: workspace purpose, commit requirements, and AI-tool boundaries.

`taskpilot/` is dedicated to TaskPilot. It is not a directory for business documentation, system design, or source code. Commit and push the entire directory with the project; do not add it to `.gitignore`. This lets computers and agents collaborate through the same remote queue. Other AI tools should read its `AGENTS.md`, `tasks.md`, and `status.md` before starting work.

Session locks, session metadata, wait-process identity and heartbeat, local stop requests/ACKs, temporary indexes, isolated worktrees, and private hooks live in `.git/taskpilot/` under the Git common dir. They are local-only and must not be committed. For a normal primary worktree this is usually `<repository>/.git/taskpilot/`; if the user is already in a linked worktree, it lives in the shared common dir. Uninstall preserves the project workspace and removes only runtime state verified as TaskPilot-managed, inactive, clean, and synchronized. Active or unknown sessions, dirty worktrees, unsynchronized commits, modified hooks, and symbolic links are preserved and reported.

## Releasing

Install Python 3.11+, Bash, Git, the Qoder CLI, and the `pytest`, `ruff`, and `pyright` packages. From the repository root, run:

```bash
python scripts/release.py
```

The command increments the patch version by default, then checks shell syntax, runs regression tests, lint, type checking, and Qoder plugin validation, and finally builds and verifies `dist/taskpilot-qoder-<version>.zip` and its SHA-256 file. The bump synchronizes both host manifests, `PLUGIN_VERSION`, `INSTALLER_VERSION`, GUIDE examples, test assertions, and CHANGELOG, and moves Unreleased entries into the dated new version. Any failed check rolls back the version changes. Releasing and packaging now share one script; use `--build-only` for maintenance or CI builds without bumping the version.

```bash
# Build both Qoder and Cursor archives
python scripts/release.py --kind all

# Release a new feature: increment the minor version
python scripts/release.py --bump minor

# Validate the current version without bumping it
python scripts/release.py --no-bump

# Build both archives for the current version without release checks or a bump
python scripts/release.py --build-only

# Allow uncommitted changes during development
python scripts/release.py --allow-dirty
```

See [Release and Maintenance Packaging](GUIDE.en.md#release-and-maintenance-packaging) for every option, default, combination, prerequisite, and output.

## Learn More

- [Guide](GUIDE.en.md): architecture, full commands, task formats, routing, failure recovery, and FAQ.
- [Worktree Isolation and Data Safety Design](DESIGN.en.md): layout, remote model, impact on the user's worktree, and safety boundaries.
