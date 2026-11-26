#!/usr/bin/env python3
"""TaskPilot host-neutral task queue and Git synchronization core.

Author: TaskPilot contributors

This module deliberately depends only on the Python standard library. It is the
single implementation shared by all host adapters.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

CONFIG_NAME = ".taskpilot.toml"
STATES = ("待执行", "执行中", "已完成", "失败")
TASK_ID = re.compile(r"TASK-[0-9]{4,}\Z")
STATUS_HEADER = "任务ID | 状态 | 开始时间 | 结束时间 | 关联提交 | 执行者 | 备注"
TASK_TRAILER = "Taskpilot-Task:"
STOP = "Taskpilot: stop"
RESUME = "Taskpilot: resume"
HOOK_MARKER = "# Managed by TaskPilot; do not edit."
URL = re.compile(r"(?:https?|ssh|git|file)://[^\s]+|[\w.+-]+@[\w.-]+:[^\s]+", re.IGNORECASE)


class TaskPilotError(Exception):
    """An expected, user-actionable failure with a stable process exit code."""

    def __init__(self, code: str, message: str, exit_code: int = 2):
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code


@dataclass(frozen=True)
class Config:
    root: Path
    tasks: Path
    status: Path
    remote: str
    idle_minutes: int
    poll_seconds: int

    @classmethod
    def load(cls, root: Path) -> Config:
        path = root / CONFIG_NAME
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise TaskPilotError("config.missing", f"缺少配置：{CONFIG_NAME}") from exc
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise TaskPilotError("config.invalid", f"配置无法读取：{exc}") from exc
        if data.get("version") != 1:
            raise TaskPilotError("config.version", "version 必须为 1")
        paths = _table(data, "paths")
        tasks = _inside(root, paths.get("tasks"), "paths.tasks")
        status = _inside(root, paths.get("status"), "paths.status")
        if tasks == status:
            raise TaskPilotError("config.paths", "任务文件与状态文件不能相同")
        git = _table(data, "git")
        loop = _table(data, "loop")
        policy = _table(data, "policy")
        remote = git.get("remote", "origin")
        if not isinstance(remote, str) or not remote.strip():
            raise TaskPilotError("config.remote", "git.remote 必须是非空字符串")
        idle = loop.get("idle_minutes", 10)
        poll = loop.get("poll_seconds", 60)
        if type(idle) is not int or not 1 <= idle <= 720:
            raise TaskPilotError("config.loop", "idle_minutes 必须是 1..720 的整数")
        if type(poll) is not int or not 1 <= poll <= 3600:
            raise TaskPilotError("config.loop", "poll_seconds 必须是 1..3600 的整数")
        for key in ("require_clean_worktree", "require_task_commit"):
            if policy.get(key) is not True:
                raise TaskPilotError("config.policy", f"{key} 必须为 true")
        return cls(root, tasks, status, remote, idle, poll)


@dataclass(frozen=True)
class Task:
    task_id: str
    description: str
    digest: str


@dataclass(frozen=True)
class Status:
    task_id: str
    state: str
    started: str = "-"
    ended: str = "-"
    commit: str = "-"
    executor: str = "-"
    note: str = "-"


def _table(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise TaskPilotError("config.invalid", f"{key} 必须是 TOML 表")
    return value


def _inside(root: Path, value: Any, key: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise TaskPilotError("config.path", f"{key} 必须是非空相对路径")
    candidate = Path(value)
    if candidate.is_absolute():
        raise TaskPilotError("config.path", f"{key} 必须使用相对路径")
    resolved = (root / candidate).resolve()
    git_dir = root / ".git"
    if not resolved.is_relative_to(root) or resolved == git_dir or git_dir in resolved.parents:
        raise TaskPilotError("config.path", f"{key} 必须位于仓库内且不能指向 .git")
    return resolved


def now() -> str:
    """Return a localized, ISO-parseable timestamp with an explicit UTC offset."""
    return datetime.now().astimezone().isoformat(sep=" ", timespec="seconds")


def parse_tasks(path: Path) -> list[Task]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise TaskPilotError("tasks.read", f"任务文件无法读取：{exc}", 3) from exc
    result: list[Task] = []
    seen: set[str] = set()
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 2 or not TASK_ID.fullmatch(parts[0]) or not parts[1]:
            raise TaskPilotError("tasks.format", f"任务文件第 {number} 行格式无效")
        if parts[0] in seen:
            raise TaskPilotError("tasks.duplicate", f"任务 ID 重复：{parts[0]}")
        seen.add(parts[0])
        result.append(Task(parts[0], parts[1], hashlib.sha256(parts[1].encode()).hexdigest()))
    return result


def parse_status(path: Path) -> list[Status]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise TaskPilotError("status.read", f"状态文件无法读取：{exc}", 3) from exc
    result: list[Status] = []
    seen: set[str] = set()
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#") or line == STATUS_HEADER:
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 7 or not TASK_ID.fullmatch(parts[0]) or parts[1] not in STATES:
            raise TaskPilotError("status.format", f"状态文件第 {number} 行格式或状态无效")
        if parts[0] in seen:
            raise TaskPilotError("status.duplicate", f"状态 ID 重复：{parts[0]}")
        for index, label in ((2, "开始时间"), (3, "结束时间"), (4, "关联提交")):
            if parts[index] != "-":
                try:
                    if index < 4:
                        datetime.fromisoformat(parts[index])
                    elif not re.fullmatch(r"[0-9a-f]{7,64}", parts[index]):
                        raise ValueError
                except ValueError as exc:
                    raise TaskPilotError("status.field", f"第 {number} 行{label}无效") from exc
        seen.add(parts[0])
        result.append(Status(*parts))
    return result


def render_status(rows: list[Status]) -> str:
    body = [STATUS_HEADER]
    body.extend(
        " | ".join((row.task_id, row.state, row.started, row.ended, row.commit,
                    row.executor, row.note.replace("|", "｜").replace("\n", " ")))
        for row in rows
    )
    return "\n".join(body) + "\n"


def atomic_write(path: Path, text: str, mode: int | None = None) -> None:
    """Replace a managed file atomically without following a final symlink."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if mode is not None:
            os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Git:
    """Small subprocess wrapper that never invokes a shell or prints remote URLs."""

    def __init__(self, root: Path):
        self.root = root

    def run(
        self, *args: str, check: bool = True, env: dict[str, str] | None = None, strip: bool = True
    ) -> str:
        process = subprocess.run(
            ["git", "-C", str(self.root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env={**os.environ, **(env or {})}, check=False,
        )
        if check and process.returncode:
            detail = (process.stderr or process.stdout).strip()
            detail = URL.sub("<remote>", detail)
            raise TaskPilotError("git.command", f"Git 操作失败：{detail or args[0]}", 3)
        return process.stdout.strip() if strip else process.stdout

    def clean(self) -> bool:
        return not self.run("status", "--porcelain", "--untracked-files=normal")

    def require_clean(self) -> None:
        if not self.clean():
            raise TaskPilotError("worktree.dirty", "工作区不干净；请先处理现有改动", 3)

    def require_ready(self, *, allow_dirty: bool = False) -> None:
        if not allow_dirty:
            self.require_clean()
        if self.run("symbolic-ref", "-q", "HEAD", check=False):
            self.run("symbolic-ref", "--short", "HEAD")
        else:
            raise TaskPilotError("git.detached", "detached HEAD 不允许执行任务", 3)
        common = Path(self.run("rev-parse", "--git-path", "HEAD"))
        if not common.is_absolute():
            common = self.root / common
        common = common.parent
        for marker in ("MERGE_HEAD", "REBASE_HEAD", "CHERRY_PICK_HEAD", "rebase-merge", "rebase-apply"):
            if (common / marker).exists():
                raise TaskPilotError("git.in_progress", "Git 合并或变基尚未结束", 3)
        self.run("var", "GIT_AUTHOR_IDENT")

    def require_upstream(self, config: Config) -> str:
        upstream = self.run(
            "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", check=False
        )
        if not upstream.startswith(f"{config.remote}/"):
            raise TaskPilotError(
                "git.upstream", f"当前分支必须跟踪配置的 remote {config.remote} 的 upstream", 3
            )
        return upstream

    def pull(self) -> None:
        self.require_clean()
        self.run("pull", "--rebase")

    def sync(self, config: Config) -> None:
        self.require_upstream(config)
        self.require_clean()
        self.run("fetch", config.remote)
        self.pull()

    def push(self, config: Config) -> None:
        """Push, then rebase and retry if another executor advanced the branch."""
        try:
            self.run("push", config.remote, "HEAD")
            return
        except TaskPilotError:
            pass
        self.run("fetch", config.remote)
        local = self.run("rev-parse", "HEAD")
        remote = self.run("rev-parse", f"{config.remote}/{self.branch()}", check=False)
        if local == remote:
            return
        self.pull()
        self.run("push", config.remote, "HEAD")

    def branch(self) -> str:
        return self.run("symbolic-ref", "--short", "HEAD")

    def commit_status(self, config: Config, message: str, allow_dirty: bool = False) -> str:
        relative = str(config.status.relative_to(config.root)).replace(os.sep, "/")
        self.run("add", "--", relative)
        staged = self.run("diff", "--cached", "--name-only").splitlines()
        allowed = staged if allow_dirty else [relative]
        if relative not in allowed:
            raise TaskPilotError("status.staging", "状态文件未正确暂存", 3)
        output = self.run(
            "commit", "--only", "-m", message, "--", relative,
            env={"TASKPILOT_INTERNAL": "1"},
        )
        match = re.search(r"\b[0-9a-f]{7,40}\b", output)
        return match.group(0) if match else self.run("rev-parse", "--short", "HEAD")

    def stop_signal(self, ref: str = "HEAD") -> str:
        history = self.run("log", "--first-parent", "--format=%B", ref, check=False, strip=False)
        for line in history.splitlines():
            if line in (STOP, RESUME):
                return "stop" if line == STOP else "run"
        return "run"

    def task_commit(self, task_id: str, since: str) -> str | None:
        commits = self.run("rev-list", "--reverse", f"{since}..HEAD", check=False)
        for commit in commits.splitlines():
            body = self.run("show", "-s", "--format=%B", commit, check=False, strip=False)
            if any(line == f"{TASK_TRAILER} {task_id}" for line in body.splitlines()):
                return self.run("rev-parse", "--short", commit)
        return None


def repository(start: Path | None = None) -> Path:
    location = start or Path.cwd()
    process = subprocess.run(
        ["git", "-C", str(location), "rev-parse", "--show-toplevel"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    if process.returncode:
        raise TaskPilotError("git.repository", "当前目录不在 Git 仓库内", 3)
    return Path(process.stdout.strip()).resolve()


def state_dir(root: Path, git: Git) -> Path:
    value = Path(git.run("rev-parse", "--git-path", "taskpilot"))
    return value if value.is_absolute() else root / value


def executor_id() -> str:
    return f"agent@{socket.gethostname()}:{uuid.uuid4()}"


def load_session(directory: Path) -> dict[str, Any]:
    try:
        data = json.loads((directory / "session.json").read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TaskPilotError("session.inactive", "TaskPilot 尚未激活") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise TaskPilotError("session.invalid", "会话状态损坏，请人工检查", 3) from exc
    if not isinstance(data, dict) or data.get("active") is not True:
        raise TaskPilotError("session.inactive", "TaskPilot 尚未激活")
    return data


def require_session(directory: Path) -> dict[str, Any]:
    session = load_session(directory)
    if not (directory / "runner.lock").exists():
        raise TaskPilotError("session.inactive", "TaskPilot 尚未激活")
    return session


def save_session(directory: Path, session: dict[str, Any]) -> None:
    atomic_write(directory / "session.json", json.dumps(session, ensure_ascii=False, indent=2) + "\n")


def hook_path(root: Path, git: Git) -> Path:
    value = Path(git.run("rev-parse", "--git-path", "hooks/post-commit"))
    return value if value.is_absolute() else root / value


def hook_text(script: Path) -> str:
    interpreter = Path(sys.executable).resolve()
    return (
        f"#!{interpreter}\n{HOOK_MARKER}\n"
        "# Author: TaskPilot contributors\n"
        "import importlib.util\nimport sys\n"
        f"spec = importlib.util.spec_from_file_location('_taskpilot_hook', {str(script)!r})\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "sys.modules[spec.name] = module\n"
        "spec.loader.exec_module(module)\n"
        "raise SystemExit(module.run_hook())\n"
    )


def install_hook(root: Path, git: Git, script: Path, directory: Path) -> None:
    path = hook_path(root, git)
    if path.exists() or path.is_symlink():
        raise TaskPilotError("hook.exists", "已存在 post-commit Hook，拒绝覆盖", 3)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = hook_text(script)
    atomic_write(path, text, 0o755)
    atomic_write(directory / "hook.sha256", hashlib.sha256(text.encode()).hexdigest() + "\n")


def managed_hook_matches(path: Path, directory: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    try:
        text = path.read_text(encoding="utf-8")
        expected = (directory / "hook.sha256").read_text(encoding="utf-8").strip()
    except OSError:
        return False
    return HOOK_MARKER in text and hashlib.sha256(text.encode()).hexdigest() == expected


def remove_hook(root: Path, git: Git, directory: Path) -> None:
    path = hook_path(root, git)
    if not path.exists() and not path.is_symlink():
        (directory / "hook.sha256").unlink(missing_ok=True)
        return
    if not managed_hook_matches(path, directory):
        raise TaskPilotError("hook.modified", "post-commit Hook 已被修改，拒绝删除", 3)
    path.unlink()
    (directory / "hook.sha256").unlink(missing_ok=True)


def _rows_for(tasks: list[Task], statuses: list[Status]) -> list[Status]:
    existing = {row.task_id: row for row in statuses}
    unknown = set(existing) - {task.task_id for task in tasks}
    if unknown:
        raise TaskPilotError("status.unknown", f"状态文件含未知任务：{sorted(unknown)[0]}")
    return [existing.get(task.task_id, Status(task.task_id, "待执行")) for task in tasks]


def write_rows(config: Config, rows: list[Status]) -> None:
    atomic_write(config.status, render_status(rows))


def init_project(args: argparse.Namespace) -> dict[str, Any]:
    root = repository(Path(args.repo).resolve() if args.repo else None)
    targets = [root / CONFIG_NAME, _inside(root, args.tasks, "tasks"), _inside(root, args.status, "status")]
    if targets[1] == targets[2]:
        raise TaskPilotError("init.paths", "任务文件与状态文件不能相同")
    for path in targets:
        if path.exists() or path.is_symlink():
            raise TaskPilotError("init.exists", f"拒绝覆盖已有文件：{path.relative_to(root)}")
    template = Path(__file__).resolve().parents[1] / "templates"
    config_text = (template / "taskpilot.toml").read_text(encoding="utf-8")
    config_text = config_text.replace('"docs/tasks/tasks.md"', json.dumps(args.tasks, ensure_ascii=False))
    config_text = config_text.replace('"docs/tasks/status.md"', json.dumps(args.status, ensure_ascii=False))
    atomic_write(targets[0], config_text)
    atomic_write(targets[1], (template / "tasks.md").read_text(encoding="utf-8"))
    atomic_write(targets[2], (template / "status.md").read_text(encoding="utf-8"))
    return {"result": "initialized", "config": CONFIG_NAME}


def status_project(args: argparse.Namespace) -> dict[str, Any]:
    root = repository(Path(args.repo).resolve() if args.repo else None)
    config = Config.load(root)
    git = Git(root)
    tasks = parse_tasks(config.tasks)
    rows = _rows_for(tasks, parse_status(config.status))
    counts = {state: sum(row.state == state for row in rows) for state in STATES}
    current = next((row.task_id for row in rows if row.state == "执行中"), "-")
    branch = git.run("symbolic-ref", "--short", "HEAD", check=False) or "detached"
    return {
        "result": "status",
        "tasks": str(config.tasks.relative_to(root)).replace(os.sep, "/"),
        "status_file": str(config.status.relative_to(root)).replace(os.sep, "/"),
        "remote": config.remote,
        "idle_minutes": config.idle_minutes,
        "poll_seconds": config.poll_seconds,
        "branch": branch,
        "clean": str(git.clean()).lower(),
        "stopped": str(git.stop_signal() == "stop").lower(),
        "current": current,
        "total": len(tasks),
        **counts,
    }


def activate(args: argparse.Namespace) -> dict[str, Any]:
    root = repository(Path(args.repo).resolve() if args.repo else None)
    config = Config.load(root)
    git = Git(root)
    git.require_ready()
    git.sync(config)
    directory = state_dir(root, git)
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / "runner.lock"
    if lock.exists():
        try:
            load_session(directory)
        except TaskPilotError as exc:
            raise TaskPilotError("session.locked", "已有锁但会话不可恢复，请人工检查", 4) from exc
        path = hook_path(root, git)
        if path.exists() or path.is_symlink():
            if not managed_hook_matches(path, directory):
                raise TaskPilotError("hook.modified", "post-commit Hook 已被修改，拒绝恢复", 3)
        else:
            install_hook(root, git, Path(__file__).resolve(), directory)
        return {"result": "active", "branch": git.branch(), "resumed": "true"}
    executor = executor_id()
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise TaskPilotError("session.locked", "另一 TaskPilot 会话已激活", 4) from exc
    hook_installed = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(executor)
        install_hook(root, git, Path(__file__).resolve(), directory)
        hook_installed = True
        save_session(directory, {"active": True, "executor": executor, "claims": {}})
    except Exception:
        lock.unlink(missing_ok=True)
        if hook_installed:
            hook_path(root, git).unlink(missing_ok=True)
            (directory / "hook.sha256").unlink(missing_ok=True)
        raise
    return {"result": "active", "branch": git.branch()}


def deactivate(args: argparse.Namespace) -> dict[str, Any]:
    root = repository(Path(args.repo).resolve() if args.repo else None)
    config = Config.load(root)
    git = Git(root)
    directory = state_dir(root, git)
    require_session(directory)
    rows = _rows_for(parse_tasks(config.tasks), parse_status(config.status))
    if any(row.state == "执行中" for row in rows):
        raise TaskPilotError("task.in_progress", "仍有执行中任务，不能停用")
    git.require_clean()
    remove_hook(root, git, directory)
    session = load_session(directory)
    session["active"] = False
    save_session(directory, session)
    (directory / "runner.lock").unlink(missing_ok=True)
    return {"result": "inactive"}


def _find_row(rows: list[Status], task_id: str) -> Status:
    return next((row for row in rows if row.task_id == task_id), Status(task_id, "待执行"))


def _commit_and_sync(config: Config, git: Git, message: str, allow_dirty: bool = False) -> str:
    commit = git.commit_status(config, message, allow_dirty)
    git.push(config)
    if not allow_dirty:
        git.pull()
    return commit


def claim(args: argparse.Namespace) -> dict[str, Any]:
    root = repository(Path(args.repo).resolve() if args.repo else None)
    config = Config.load(root)
    git = Git(root)
    directory = state_dir(root, git)
    session = require_session(directory)
    git.require_ready()
    git.sync(config)
    tasks = parse_tasks(config.tasks)
    rows = _rows_for(tasks, parse_status(config.status))
    current = next(
        (row for row in rows if row.state == "执行中" and row.executor == session["executor"]),
        None,
    )
    if current is not None:
        record = session.get("claims", {}).get(current.task_id)
        task = next(task for task in tasks if task.task_id == current.task_id)
        if not isinstance(record, dict):
            raise TaskPilotError("session.invalid", "当前任务缺少本地认领记录，请人工检查", 3)
        if hashlib.sha256(task.description.encode()).hexdigest() != record.get("digest"):
            raise TaskPilotError("task.changed", "任务描述已被修改，拒绝继续执行")
        return {
            "result": "claimed", "task": task.task_id,
            "description": task.description, "resumed": "true",
        }
    if git.stop_signal() == "stop":
        return {"result": "stopped"}
    pending = next((task for task, row in zip(tasks, rows, strict=True) if row.state == "待执行"), None)
    if pending is None:
        return {"result": "idle", "count": len(tasks)}
    rows = [Status(pending.task_id, "执行中", now(), executor=session["executor"])
            if row.task_id == pending.task_id else row for row in rows]
    write_rows(config, rows)
    commit = _commit_and_sync(config, git, f"chore(tasks): 认领 {pending.task_id}")
    session.setdefault("claims", {})[pending.task_id] = {
        "digest": pending.digest, "claim_commit": commit, "description": pending.description,
    }
    save_session(directory, session)
    final = _find_row(_rows_for(parse_tasks(config.tasks), parse_status(config.status)), pending.task_id)
    if final.executor != session["executor"]:
        raise TaskPilotError("task.claimed_elsewhere", f"任务已被其他执行者认领：{pending.task_id}", 4)
    return {"result": "claimed", "task": pending.task_id, "description": pending.description}


def complete(args: argparse.Namespace) -> dict[str, Any]:
    root = repository(Path(args.repo).resolve() if args.repo else None)
    config = Config.load(root)
    git = Git(root)
    session = require_session(state_dir(root, git))
    git.require_ready()
    git.sync(config)
    tasks = {task.task_id: task for task in parse_tasks(config.tasks)}
    rows = _rows_for(list(tasks.values()), parse_status(config.status))
    if args.task not in tasks:
        raise TaskPilotError("task.unknown", f"未知任务：{args.task}")
    row = _find_row(rows, args.task)
    record = session.get("claims", {}).get(args.task)
    if row.state != "执行中" or row.executor != session["executor"] or not isinstance(record, dict):
        raise TaskPilotError("task.not_owned", "只能完成本人当前执行的任务")
    if hashlib.sha256(tasks[args.task].description.encode()).hexdigest() != record.get("digest"):
        raise TaskPilotError("task.changed", "任务描述已被修改，拒绝完成")
    claim_commit = record.get("claim_commit")
    if not isinstance(claim_commit, str) or not claim_commit:
        raise TaskPilotError("session.invalid", "本地认领记录缺少关联提交，请人工检查", 3)
    commit = git.task_commit(args.task, claim_commit)
    if commit is None:
        raise TaskPilotError("task.commit_missing", f"找不到 {args.task} 的关联业务提交")
    rows = [Status(row.task_id, "已完成", row.started, now(), commit, row.executor, args.note or "-")
            if item.task_id == args.task else item for item in rows]
    write_rows(config, rows)
    _commit_and_sync(config, git, f"chore(tasks): 完成 {args.task}")
    session["claims"].pop(args.task, None)
    save_session(state_dir(root, git), session)
    return {"result": "completed", "task": args.task, "commit": commit}


def fail(args: argparse.Namespace) -> dict[str, Any]:
    root = repository(Path(args.repo).resolve() if args.repo else None)
    config = Config.load(root)
    git = Git(root)
    directory = state_dir(root, git)
    session = require_session(directory)
    git.require_ready(allow_dirty=True)
    rows = _rows_for(parse_tasks(config.tasks), parse_status(config.status))
    if args.task not in {item.task_id for item in rows}:
        raise TaskPilotError("task.unknown", f"未知任务：{args.task}")
    row = _find_row(rows, args.task)
    if row.state != "执行中" or row.executor != session["executor"]:
        raise TaskPilotError("task.not_owned", "只能标记本人当前执行的任务失败")
    rows = [Status(row.task_id, "失败", row.started, now(), "-", row.executor, args.reason or "-")
            if item.task_id == args.task else item for item in rows]
    write_rows(config, rows)
    _commit_and_sync(config, git, f"chore(tasks): 失败 {args.task}", allow_dirty=True)
    session.get("claims", {}).pop(args.task, None)
    save_session(directory, session)
    return {"result": "failed", "task": args.task}


def retry(args: argparse.Namespace) -> dict[str, Any]:
    root = repository(Path(args.repo).resolve() if args.repo else None)
    config = Config.load(root)
    git = Git(root)
    require_session(state_dir(root, git))
    git.require_ready()
    git.sync(config)
    rows = _rows_for(parse_tasks(config.tasks), parse_status(config.status))
    row = _find_row(rows, args.task)
    if row.state != "失败":
        raise TaskPilotError("task.not_failed", "只能重试失败任务")
    rows = [Status(item.task_id, "待执行") if item.task_id == args.task else item for item in rows]
    write_rows(config, rows)
    _commit_and_sync(config, git, f"chore(tasks): 重试 {args.task}")
    return {"result": "retried", "task": args.task}


def wait_for_tasks(args: argparse.Namespace) -> dict[str, Any]:
    root = repository(Path(args.repo).resolve() if args.repo else None)
    config = Config.load(root)
    git = Git(root)
    require_session(state_dir(root, git))
    upstream = git.require_upstream(config)
    minutes = args.minutes if args.minutes is not None else config.idle_minutes
    if not 1 <= minutes <= 720:
        raise TaskPilotError("wait.minutes", "minutes 必须是 1..720 的整数")
    deadline = time.monotonic() + minutes * 60
    while True:
        git.run("fetch", config.remote)
        if git.stop_signal(upstream) == "stop":
            return {"result": "stopped"}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"result": "idle", "minutes": minutes}
        time.sleep(min(config.poll_seconds, remaining))


def run_hook() -> int:
    """Entry point used by the generated Git post-commit hook."""
    if os.environ.get("TASKPILOT_INTERNAL") == "1":
        return 0
    try:
        root = repository()
        git = Git(root)
        directory = state_dir(root, git)
        if not (directory / "runner.lock").exists() or not (directory / "session.json").exists():
            return 0
        try:
            load_session(directory)
        except TaskPilotError as exc:
            if exc.code == "session.inactive":
                return 0
            raise
        config = Config.load(root)
        git.require_upstream(config)
        git.push(config)
        if git.clean():
            git.pull()
        # 拉取后检查停止信号，后续 claim/wait 从本地 first-parent 历史读取。
        git.stop_signal()
        return 0
    except TaskPilotError as exc:
        print(f"error.code={exc.code} message={_output_value(exc.message)}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:  # The hook must report a failure without hiding it.
        print(f"error.code=internal message={type(exc).__name__}", file=sys.stderr)
        return 3


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog="taskpilot", description="宿主中立的 Vibe Coding 任务队列")
    sub = result.add_subparsers(dest="command", required=True)
    for name in ("init", "status", "activate", "deactivate", "claim", "complete", "fail", "retry", "wait"):
        command = sub.add_parser(name)
        command.add_argument("--repo", help="Git 仓库根；默认当前目录")
        if name == "init":
            command.add_argument("--tasks", default="docs/tasks/tasks.md")
            command.add_argument("--status", default="docs/tasks/status.md")
        if name in ("complete", "fail", "retry"):
            command.add_argument("task", metavar="TASK")
        if name == "complete":
            command.add_argument("--note")
        if name == "fail":
            command.add_argument("--reason", required=True)
        if name == "wait":
            command.add_argument("--minutes", type=int)
    hook = sub.add_parser("hook")
    hook.add_argument("action", choices=("post-commit",))
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    handlers = {
        "init": init_project, "status": status_project, "activate": activate,
        "deactivate": deactivate, "claim": claim, "complete": complete,
        "fail": fail, "retry": retry, "wait": wait_for_tasks,
    }
    try:
        if args.command == "hook":
            return run_hook()
        output = handlers[args.command](args)
        print(" ".join(f"{key}={_output_value(value)}" for key, value in output.items()))
        return 0
    except TaskPilotError as exc:
        print(f"error.code={exc.code} message={_output_value(exc.message)}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:
        print(f"error.code=internal message={type(exc).__name__}", file=sys.stderr)
        return 3


def _output_value(value: Any) -> str:
    text = str(value).replace("\n", " ").replace("\r", " ")
    return json.dumps(text, ensure_ascii=False) if any(char in text for char in ' ="') else text


if __name__ == "__main__":
    raise SystemExit(main())
