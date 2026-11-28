# TaskPilot Worktree Isolation and Data Safety Design

[中文](DESIGN.md) · [Back to README](README.en.md) · [Guide](GUIDE.en.md)

This document explains how TaskPilot isolates task execution inside the same Git repository and what that means for the user's worktree, remote, and local data. Here, “safety” means workflow isolation, protection against accidental overwrites, and preservation of failure state. It does not mean encryption, access control, backup, or disaster recovery.

## 1. Design Goals

TaskPilot needs the Git remote to claim tasks and publish status, but it must not take over the user's everyday working directory. The core constraints are:

- Do not create a separate repository; reuse the current repository's remote as the communication channel.
- Never automatically stash, restore, clean, commit, or reset business changes in the user's primary worktree.
- Perform task file edits, verification, and business commits in TaskPilot's own linked worktree.
- Do not move the primary worktree's HEAD, current branch, index, modified files, staged files, or untracked files during the task lifecycle.
- Share one Python core across Qoder, Cursor, and future hosts without relying on private IDE APIs.

## 2. Two Modes

Newly initialized projects default to isolation:

```toml
[git]
remote = "origin"
isolation = "worktree"
```

| Mode | Execution location | User's primary worktree | Intended use |
| --- | --- | --- | --- |
| `worktree` | A linked worktree under `.git/taskpilot/worktrees/<uuid>` | Activation and task commands do not change its files, index, or HEAD | New projects; recommended |
| `in-place` | The user's current working directory | Tasks execute directly on the current branch and files | Legacy compatibility |

If an older configuration omits `git.isolation`, it is still read as `in-place`, so upgrading does not silently change the execution directory. Initialized projects may explicitly add `isolation = "worktree"`. Finish or hand off running tasks first, then commit and push `taskpilot/config.toml` before switching.

`in-place` retains only the protections that managed files must be clean and synchronization pauses on remote conflicts. It does not provide full worktree isolation. Isolation guarantees apply only to `worktree` mode.

## 3. Directory and Git Layout

For a normal primary worktree:

```text
<repository>/
├── taskpilot/                         # Queue data committed with the project
│   ├── config.toml
│   ├── tasks.md
│   ├── status.md
│   └── ...
└── .git/
    ├── taskpilot/                     # Local runtime state; never committed
    │   ├── session.json               # Session and isolated workspace metadata
    │   ├── runner.lock
    │   ├── hook.sha256
    │   ├── worktrees/<uuid>/          # TaskPilot linked worktree
    │   └── hooks/<uuid>/post-commit   # TaskPilot-private hook
    ├── config                         # Shared repository configuration
    ├── config.worktree                # Standard per-worktree configuration
    └── worktrees/<uuid>/              # Git's linked-worktree administration data
```

If the user is already in a linked worktree, `.git/taskpilot/` lives in the Git common dir rather than beside that worktree's `.git` file. Every TaskPilot worktree still shares the same common dir.

Linked worktrees share the object database, refs, tags, and remote configuration, but have separate working directories, indexes, HEADs, and current branches. TaskPilot commits therefore enter the repository's local Git object database without moving the user's primary HEAD.

## 4. Activation and Synchronization Lifecycle

### Activation

1. Validate the user's current branch, upstream, author identity, and Git operation state.
2. Require only TaskPilot-managed files in the primary worktree to be clean; unrelated business changes may remain.
3. Fetch the configured remote without pulling or switching the user's primary branch.
4. Verify that managed files in the primary HEAD match the remote upstream. Reject an isolated baseline if managed changes have not been pushed.
5. Create a private branch `taskpilot/<16 hexadecimal characters>` and linked worktree from `origin/<user branch>`.
6. Configure `core.hooksPath` for the private worktree and install TaskPilot's own `post-commit` hook.

Worktree creation, TaskPilot pushes, and initialization commits temporarily disable user hooks so they do not trigger `post-checkout`, `pre-push`, or `post-commit`. Existing user hooks are not overwritten. Business commits in the isolated worktree run only TaskPilot's private hook.

### Task Execution

`claim`, `complete`, `fail`, `release`, `retry`, `wait`, and `deactivate` resolve to the private worktree through the shared `session.json`. The `workspace` returned by `claim` is the only file-operation location for the agent's task implementation.

The agent should:

1. Switch to the returned `workspace`.
2. Edit task files and run project verification there.
3. Stage only task files precisely; never use `git add -A`.
4. Create a business commit there with a `Taskpilot-Task: <task ID>` trailer.
5. Return to the primary worktree or invoke the next TaskPilot command with `--repo <primary repository>`.

The primary worktree's `taskpilot/status.md` may show stale state while tasks run. The active queue reads status from the private worktree and synchronizes it through the remote.

### Remote Communication

The private branch exists only locally. TaskPilot pushes with:

```text
HEAD:refs/heads/<user's original remote branch>
```

The remote therefore sees ordinary commits on the user's existing branch, not `taskpilot/<uuid>` branches. `fetch` updates remote-tracking refs without checking out user files.

Status publication uses a temporary index, `commit-tree`, and `update-ref`; it never clears or rebuilds the primary worktree's index. Compare-and-swap rejects stale status when the remote advances.

### Deactivation and Cleanup

An isolated worktree is removed only when all of these conditions hold:

- No task is running.
- The worktree has no modified or untracked files.
- The private branch has no ahead or behind commits relative to upstream.
- The private hook still matches TaskPilot's recorded hash.
- The runtime path contains no symbolic links.

For a dirty worktree or unsynchronized commits, `deactivate` reports an error and preserves the session; `cleanup` returns `preserved` with a reason. When cleanup is invoked from inside the isolated worktree, TaskPilot first switches to the user's primary worktree to avoid directory-in-use deletion failures.

## 5. Impact on the User's Working Directory

### After Activation in `worktree` Mode

TaskPilot does not automatically:

- Modify, stage, commit, or reset user business files.
- Run `git stash`, `git restore`, `git clean`, or resolve conflicts automatically.
- Switch the user's current branch or move the user's HEAD.
- Delete user untracked files.
- Overwrite existing user hooks.

It does:

- Create `.git/taskpilot/` and a linked worktree under the Git common dir.
- Create and later delete a local private branch; pushed commits enter the shared object database.
- Update remote-tracking refs and push TaskPilot commits to the user's original remote branch.
- Enable standard `extensions.worktreeConfig` and write `core.hooksPath` for the private worktree. The extension setting remains in shared configuration but does not change the hooks actually used by the primary worktree.
- Leave the primary worktree's task status files unchanged rather than updating them from the remote.

### The Initialization Exception

The first `init --commit` still runs in the user's primary worktree. It creates TaskPilot initial files, commits them, and pushes, so it moves the user's HEAD. The commit uses exact pathspecs and includes only initial files; unrelated modifications, staged content, and untracked files remain. Existing user hooks are not triggered.

### User-Initiated Synchronization Later

TaskPilot does not automatically merge remote task results back into the primary worktree. The user should pull or rebase when convenient. If the user modified the same files in the primary worktree or has independent unpushed commits, the user must resolve those conflicts; TaskPilot does not resolve them on the user's behalf.

## 6. Data Safety Guarantees and Boundaries

| Data | Guarantee | Boundary |
| --- | --- | --- |
| Primary worktree files | Post-activation task commands run in the private worktree without committing, stashing, or cleaning user changes | Agents must still obey the returned `workspace`; `in-place` has no such guarantee |
| User index and HEAD | Separate worktree index/HEAD; status publication uses a temporary index | Initialization creates a primary-worktree commit; user-initiated Git operations remain unrestricted |
| Existing user hooks | Not overwritten; TaskPilot initialization commits, worktree creation, and pushes temporarily disable them | User-initiated Git commands may still trigger the user's own hooks |
| Uncommitted private worktree state | A dirty worktree blocks deactivation and cleanup | This is not a backup; manually deleting `.git/taskpilot` or forcing removal loses the state |
| Unsynchronized commits | Ahead/behind checks block deletion | Crashes, power loss, and forced cleanup are outside the guarantee |
| Session metadata | Stored only in local `.git/taskpilot/session.json`, with repository, common-dir, branch, and path-boundary validation | Modifiable by users with local permissions; not encrypted |
| Tasks and status | Shared through Git with task digests and a claim handshake to prevent duplicate execution | Remote repository readers can access them according to their permissions; Git does not encrypt content |
| Hook integrity | Hash validation prevents accidental removal of a modified managed hook | Protects against mistakes, not malicious local tampering |

TaskPilot does not provide encryption, backup, auditing, protection against malicious agents, or disaster recovery. Do not place passwords, tokens, or private keys in task descriptions, status, commit messages, or session files. Remote task security depends on the Git hosting platform and repository permissions; local runtime security depends on operating-system permissions. Disabling Git hooks does not disable user-configured filters, LFS, signing, or remote helpers; operations such as worktree checkout may still invoke those Git extensions.

## 7. Status Fields and Failure Interpretation

Key `status` fields:

- `isolation=worktree`: the active session uses an isolated worktree.
- `workspace`: the absolute path where the agent should perform task file operations.
- `branch`: the active execution branch, usually a private `taskpilot/...` branch in isolation mode.
- `clean`: whether the active execution worktree is clean.
- `user_worktree_clean`: whether the user's primary worktree is clean. This is informational, not a startup blocker in isolation mode.

When configured for `worktree` but not yet activated, `stop` / `resume` publish only the remote signal, report `local_applied=false`, and do not move the user's HEAD. In this state, `status.stopped` reads the fetched upstream so `/taskpilot start` can resume a remotely stopped queue first.

Common protection results:

| Result | Meaning | Action |
| --- | --- | --- |
| `worktree.managed_dirty` | Managed files have uncommitted changes | Review and commit managed files first |
| `worktree.managed_diverged` | Managed files in the primary HEAD differ from the remote | Commit and push before enabling isolation |
| `worktree.dirty` | The private worktree still contains work | Preserve it; finish or hand off the work before deactivation |
| `worktree.unpublished` | The private worktree has unsynchronized commits | Check and synchronize the remote; do not force deletion |
| `hook.modified` | The private hook was modified | Inspect it manually before proceeding |

## 8. Compatibility Conclusion

Git linked worktrees are a Git capability, not a Qoder- or Cursor-specific concept. Any host that can run Python and Git and let an agent use a command-returned working directory can reuse this implementation. Future host adapters should only pass environment and invoke the core; they should not reimplement Git isolation.
