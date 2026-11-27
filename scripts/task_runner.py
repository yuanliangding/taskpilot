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
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from task_control import (  # noqa: E402
    RuntimeRegistry,
    acknowledge_stop,
    clear_control,
    control_status,
    new_run_id,
    read_stop_request,
    request_stop,
    runtime_guard,
    runtime_status,
    terminate_runtime,
)
from task_routing import (  # noqa: E402
    RoutingConfig,
    RoutingError,
    TaskRoute,
    evaluate,
    load_routing,
    route_digest,
)

DEFAULT_CONFIG = "taskpilot/config.toml"
DEFAULT_TASKS = "taskpilot/tasks.md"
DEFAULT_STATUS = "taskpilot/status.md"
DEFAULT_TASK_DETAIL = "tasks/TASK-0001.md"
STATES = ("已就绪", "进行中", "已完成", "失败")
LEGACY_STATES = {"待执行": "待执行", "执行中": "进行中"}
TASK_ID = re.compile(r"TASK-[0-9]{4,}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
TASK_HEADER = "任务ID | 任务描述"
STATUS_HEADER = "任务ID | 任务散列码 | 工具编号 | 状态 | 开始时间 | 结束时间 | 关联提交 | 备注"
LEGACY_STATUS_HEADER = "任务ID | 状态 | 开始时间 | 结束时间 | 关联提交 | 执行者 | 备注"
MAX_STATE_ATTEMPTS = 8
TASK_TRAILER = "Taskpilot-Task:"
STOP = "Taskpilot: stop"
ABORT = "Taskpilot: abort"
RESUME = "Taskpilot: resume"
LOCAL_STOP_INTERVAL = 0.25
HOOK_MARKER = "# Managed by TaskPilot; do not edit."
URL = re.compile(r"(?:https?|ssh|git|file)://[^\s]+|[\w.+-]+@[\w.-]+:[^\s]+", re.IGNORECASE)


class TaskPilotError(Exception):
    """An expected, user-actionable failure with a stable process exit code."""

    def __init__(self, code: str, message: str, exit_code: int = 2):
        super().__init__(message)
        self.code = code
        self.message = message
        self.exit_code = exit_code


class _StopRequested(Exception):
    """Internal control flow for a halt signal observed during claim CAS."""

    def __init__(self, signal: str):
        super().__init__(signal)
        self.signal = signal


def _signal_result(signal: str) -> dict[str, str]:
    aborted = signal == "abort"
    return {
        "result": "aborted" if aborted else "stopped",
        "stop_mode": "git_abort" if aborted else "git",
    }


@dataclass(frozen=True)
class Config:
    root: Path
    config_path: Path
    tasks: Path
    status: Path
    agents: Path
    routing: Path
    remote: str
    isolation: str
    git_timeout_seconds: int
    idle_minutes: int
    poll_seconds: int

    @classmethod
    def load(cls, root: Path) -> Config:
        path = root / DEFAULT_CONFIG
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise TaskPilotError("config.missing", f"缺少配置：{DEFAULT_CONFIG}") from exc
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise TaskPilotError("config.invalid", f"配置无法读取：{exc}") from exc
        if data.get("version") != 1:
            raise TaskPilotError("config.version", "version 必须为 1")
        paths = _table(data, "paths")
        tasks = _inside(root, paths.get("tasks"), "paths.tasks")
        status = _inside(root, paths.get("status"), "paths.status")
        sidecar_dir = tasks.parent.relative_to(root)
        agents = _inside(root, paths.get("agents", str(sidecar_dir / "agents.toml")), "paths.agents")
        routing = _inside(root, paths.get("routing", str(sidecar_dir / "routing.toml")), "paths.routing")
        if len({tasks, status, agents, routing}) != 4:
            raise TaskPilotError("config.paths", "任务、状态与路由文件路径必须互不相同")
        git = _table(data, "git")
        loop = _table(data, "loop")
        policy = _table(data, "policy")
        remote = git.get("remote", "origin")
        if not isinstance(remote, str) or not remote.strip():
            raise TaskPilotError("config.remote", "git.remote 必须是非空字符串")
        isolation = git.get("isolation", "in-place")
        if isolation not in ("in-place", "worktree"):
            raise TaskPilotError("config.isolation", "git.isolation 必须是 in-place 或 worktree")
        git_timeout = git.get("timeout_seconds", 30)
        if type(git_timeout) is not int or not 5 <= git_timeout <= 600:
            raise TaskPilotError("config.git_timeout", "git.timeout_seconds 必须是 5..600 的整数")
        idle = loop.get("idle_minutes", 10)
        poll = loop.get("poll_seconds", 60)
        if type(idle) is not int or not 1 <= idle <= 720:
            raise TaskPilotError("config.loop", "idle_minutes 必须是 1..720 的整数")
        if type(poll) is not int or not 1 <= poll <= 3600:
            raise TaskPilotError("config.loop", "poll_seconds 必须是 1..3600 的整数")
        for key in ("require_clean_worktree", "require_task_commit"):
            if policy.get(key) is not True:
                raise TaskPilotError("config.policy", f"{key} 必须为 true")
        return cls(
            root, path, tasks, status, agents, routing, remote, isolation,
            git_timeout, idle, poll,
        )


def _managed_paths(config: Config, git: Git) -> list[Path]:
    paths = [config.config_path, config.tasks, config.status, *_task_detail_files(config.tasks)]
    profiles = (config.agents, config.routing)
    if any(path.exists() or path.is_symlink() or git.tracked(path) for path in profiles):
        paths.extend(profiles)
    if config.tasks.parent != config.root:
        for name in ("README.md", "AGENTS.md"):
            path = config.tasks.parent / name
            if path.exists() or path.is_symlink() or git.tracked(path):
                paths.append(path)
    return paths


def _require_trackable(config: Config, git: Git) -> None:
    git.require_trackable(*_managed_paths(config, git))


def _require_managed_clean(config: Config, git: Git) -> None:
    dirty = git.dirty_paths(*_managed_paths(config, git))
    if dirty:
        raise TaskPilotError(
            "worktree.managed_dirty", f"TaskPilot 托管文件有未提交改动：{', '.join(dirty)}", 3
        )


@dataclass(frozen=True)
class Task:
    task_id: str
    description: str
    digest: str


@dataclass(frozen=True)
class Status:
    task_id: str
    digest: str
    executor: str
    state: str
    started: str = "-"
    ended: str = "-"
    commit: str = "-"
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


def task_digest(description: str) -> str:
    return hashlib.sha256(description.strip().encode()).hexdigest()


def current_time() -> datetime:
    return datetime.now().astimezone()


def _load_routing(
    config: Config, tasks: list[Task], profile_name: str | None = None
) -> RoutingConfig:
    try:
        return load_routing(
            config.agents, config.routing, {task.task_id for task in tasks}, profile_name=profile_name
        )
    except RoutingError as exc:
        raise TaskPilotError(exc.code, str(exc), 3) from exc


def _routing_for_session(config: Config, tasks: list[Task], session: dict[str, Any]) -> RoutingConfig:
    stored = session.get("profile")
    try:
        routing = _load_routing(config, tasks, stored if isinstance(stored, str) else None)
    except TaskPilotError as exc:
        if stored is not None and exc.code in {"routing.profile", "routing.missing"}:
            raise TaskPilotError("profile.changed", "执行档案已变化，请停用后重新激活", 3) from exc
        raise
    if stored is not None and routing.profile.name != stored:
        raise TaskPilotError("profile.changed", "执行档案已变化，请停用后重新激活", 3)
    if stored is None and (config.agents.exists() or config.routing.exists()):
        raise TaskPilotError("profile.changed", "旧会话缺少执行档案，请停用后重新激活", 3)
    digest = session.get("profile_digest")
    if digest is not None and digest != routing.profile_digest:
        raise TaskPilotError("profile.changed", "执行档案配置已变化，请停用后重新激活", 3)
    return routing


def _route_for(routing: RoutingConfig, task_id: str) -> TaskRoute:
    return routing.routes.get(task_id, TaskRoute())


def _validate_claim_route(record: dict[str, Any], route: TaskRoute) -> None:
    expected = route_digest(route)
    recorded = record.get("route_digest", route_digest(TaskRoute()))
    if recorded != expected:
        raise TaskPilotError("routing.changed", "任务路由已被修改，拒绝继续执行")


def _retry_seconds(moment: datetime, next_at: datetime | None) -> int | None:
    if next_at is None:
        return None
    return max(1, int((next_at - moment).total_seconds() + 0.999))


def _eligible_task(
    tasks: list[Task], rows: list[Status], routing: RoutingConfig, moment: datetime
) -> tuple[Task | None, dict[str, Any]]:
    deferred = 0
    next_at: datetime | None = None
    for task in tasks:
        states = {row.state for row in _task_rows(rows, task.task_id)}
        if states.intersection({"进行中", "已完成", "失败"}):
            continue
        result = evaluate(_route_for(routing, task.task_id), routing.profile, moment)
        if result.eligible:
            return task, {}
        deferred += 1
        if result.reason == "schedule":
            candidate = result.next_at
            if candidate is not None and (next_at is None or candidate < next_at):
                next_at = candidate
    info: dict[str, Any] = {"eligible": 0, "deferred": deferred}
    retry = _retry_seconds(moment, next_at)
    if retry is not None:
        info["next_retry_after"] = retry
    return None, info


def _markdown_cells(raw: str) -> list[str]:
    line = raw.strip()
    if not line:
        return []
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [part.strip() for part in line.split("|")]


def _is_markdown_separator(cells: list[str]) -> bool:
    return len(cells) >= 2 and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)


def _task_entries(path: Path) -> list[tuple[int, str, str]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise TaskPilotError("tasks.read", f"任务文件无法读取：{exc}", 3) from exc
    result: list[tuple[int, str, str]] = []
    seen: set[str] = set()
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        parts = _markdown_cells(raw)
        header = " | ".join(parts)
        if (
            not parts
            or line.startswith(("#", ">"))
            or header == TASK_HEADER
            or _is_markdown_separator(parts)
        ):
            continue
        if len(parts) != 2 or not TASK_ID.fullmatch(parts[0]) or not parts[1]:
            raise TaskPilotError("tasks.format", f"任务文件第 {number} 行格式无效")
        if parts[0] in seen:
            raise TaskPilotError("tasks.duplicate", f"任务 ID 重复：{parts[0]}")
        seen.add(parts[0])
        result.append((number, parts[0], parts[1]))
    return result


def _task_reference(path: Path, value: str) -> Path:
    reference = value[1:]
    if not reference:
        raise TaskPilotError("tasks.reference", "任务说明引用不能为空", 3)
    candidate = Path(reference)
    if candidate.is_absolute():
        raise TaskPilotError("tasks.reference", "任务说明引用必须使用相对路径", 3)
    root = path.parent.resolve()
    resolved = (root / candidate).resolve()
    git_dir = root / ".git"
    if (
        resolved == root
        or not resolved.is_relative_to(root)
        or resolved == git_dir
        or git_dir in resolved.parents
    ):
        raise TaskPilotError("tasks.reference", "任务说明引用不能逃逸任务文件所在目录", 3)
    return resolved


def _task_description(path: Path, value: str) -> str:
    if not value.startswith("@"):
        return value
    detail = _task_reference(path, value)
    try:
        description = detail.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError) as exc:
        raise TaskPilotError("tasks.reference", f"任务说明文件无法读取：{detail}", 3) from exc
    if not description:
        raise TaskPilotError("tasks.reference", f"任务说明文件不能为空：{detail}", 3)
    return description


def _task_detail_files(path: Path) -> list[Path]:
    return [
        _task_reference(path, value)
        for _, _, value in _task_entries(path)
        if value.startswith("@")
    ]


def parse_tasks(path: Path) -> list[Task]:
    result: list[Task] = []
    for _, task_id, value in _task_entries(path):
        description = _task_description(path, value)
        result.append(Task(task_id, description, task_digest(description)))
    return result


def parse_status(path: Path) -> list[Status]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise TaskPilotError("status.read", f"状态文件无法读取：{exc}", 3) from exc
    result: list[Status] = []
    seen: set[tuple[str, str]] = set()
    running: set[str] = set()
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        parts = _markdown_cells(raw)
        header = " | ".join(parts)
        if (
            not parts
            or line.startswith(("#", ">"))
            or header in (STATUS_HEADER, LEGACY_STATUS_HEADER)
            or _is_markdown_separator(parts)
        ):
            continue
        if len(parts) == 7:
            task_id, state, started, ended, commit, executor, note = parts
            digest = "-"
            state = LEGACY_STATES.get(state, state)
        elif len(parts) == 8:
            task_id, digest, executor, state, started, ended, commit, note = parts
        else:
            raise TaskPilotError("status.format", f"状态文件第 {number} 行格式无效")
        if not TASK_ID.fullmatch(task_id) or state not in (*STATES, "待执行"):
            raise TaskPilotError("status.format", f"状态文件第 {number} 行格式或状态无效")
        if digest != "-" and not DIGEST.fullmatch(digest):
            raise TaskPilotError("status.field", f"第 {number} 行任务散列码无效")
        if not executor or any(char in executor for char in "|\r\n"):
            raise TaskPilotError("status.field", f"第 {number} 行工具编号无效")
        if state != "待执行" and digest == "-" and len(parts) == 8:
            raise TaskPilotError("status.field", f"第 {number} 行缺少任务散列码")
        key = (task_id, executor)
        if key in seen:
            raise TaskPilotError("status.duplicate", f"任务与工具编号重复：{task_id} / {executor}")
        if state == "进行中":
            if task_id in running:
                raise TaskPilotError("status.conflict", f"任务存在多个进行中记录：{task_id}")
            running.add(task_id)
        time_indexes = (2, 3, 4) if len(parts) == 7 else (4, 5, 6)
        for index, label in zip(time_indexes, ("开始时间", "结束时间", "关联提交"), strict=True):
            if parts[index] != "-":
                try:
                    if index < time_indexes[-1]:
                        datetime.fromisoformat(parts[index])
                    elif not re.fullmatch(r"[0-9a-f]{7,64}", parts[index]):
                        raise ValueError
                except ValueError as exc:
                    raise TaskPilotError("status.field", f"第 {number} 行{label}无效") from exc
        seen.add(key)
        result.append(Status(task_id, digest, executor, state, started, ended, commit, note))
    return result


def render_status(rows: list[Status]) -> str:
    body = [f"| {STATUS_HEADER} |", "| " + " | ".join(["---"] * 8) + " |"]
    body.extend(
        "| " + " | ".join((row.task_id, row.digest, row.executor, row.state, row.started,
                           row.ended, row.commit, row.note.replace("|", "｜").replace("\n", " "))) + " |"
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


def _hooks_env(directory: Path) -> dict[str, str]:
    """Disable hooks for one Git command without losing existing config env entries."""
    try:
        count = int(os.environ.get("GIT_CONFIG_COUNT", "0"))
    except ValueError:
        count = 0
    return {
        "GIT_CONFIG_COUNT": str(count + 1),
        f"GIT_CONFIG_KEY_{count}": "core.hooksPath",
        f"GIT_CONFIG_VALUE_{count}": str(directory),
    }


def _run_without_hooks(git: Git, *args: str) -> str:
    """Run one TaskPilot-owned Git command without invoking user hooks."""
    with tempfile.TemporaryDirectory(prefix="taskpilot-no-hooks-") as temporary:
        return git.run(*args, env=_hooks_env(Path(temporary)))


class Git:
    """Small subprocess wrapper that never invokes a shell or prints remote URLs."""

    def __init__(self, root: Path):
        self.root = root

    def run(
        self, *args: str, check: bool = True, env: dict[str, str] | None = None,
        strip: bool = True, input_text: str | None = None, timeout: float | None = None
    ) -> str:
        try:
            process = subprocess.run(
                ["git", "-C", str(self.root), *args],
                input=input_text.encode("utf-8") if input_text is not None else None,
                capture_output=True, text=False, env={**os.environ, **(env or {})}, check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise TaskPilotError(
                "git.timeout", f"Git 操作超时：{args[0]}（{timeout:g} 秒）", 3
            ) from exc
        stdout = process.stdout.decode("utf-8", errors="replace")
        stderr = process.stderr.decode("utf-8", errors="replace")
        if check and process.returncode:
            detail = (stderr or stdout).strip()
            detail = URL.sub("<remote>", detail)
            raise TaskPilotError("git.command", f"Git 操作失败：{detail or args[0]}", 3)
        return stdout.strip() if strip else stdout

    def clean(self) -> bool:
        return not self.run("status", "--porcelain", "--untracked-files=normal")

    def pathspec(self, path: Path) -> str:
        return f":(literal){path.relative_to(self.root).as_posix()}"

    def dirty_paths(self, *paths: Path) -> list[str]:
        if not paths:
            return []
        output = self.run(
            "status", "--porcelain=v1", "--untracked-files=all", "--",
            *(self.pathspec(path) for path in paths), strip=False,
        )
        return [line[3:] for line in output.splitlines() if line.strip()]

    def require_clean(self) -> None:
        if not self.clean():
            raise TaskPilotError("worktree.dirty", "工作区不干净；请先处理现有改动", 3)

    def ignored(self, path: Path) -> bool:
        relative = path.relative_to(self.root).as_posix()
        return bool(self.run(
            "check-ignore", "-z", "--stdin", input_text=relative + "\0", check=False
        ))

    def require_trackable(self, *paths: Path) -> None:
        for path in paths:
            if self.ignored(path):
                relative = path.relative_to(self.root).as_posix()
                raise TaskPilotError("paths.ignored", f"任务路径被 Git 忽略：{relative}", 3)

    def tracked(self, path: Path) -> bool:
        """Return whether a path exists in either the index or HEAD."""
        relative = path.relative_to(self.root).as_posix()
        indexed = self.run("ls-files", "--error-unmatch", "--", self.pathspec(path), check=False)
        committed = self.run("rev-parse", "--verify", "--quiet", f"HEAD:{relative}", check=False)
        return bool(indexed or committed)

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

    def pull(self, *, allow_dirty: bool = False, timeout: float | None = None) -> None:
        if not allow_dirty:
            self.require_clean()
            self.run("pull", "--rebase", "--no-autostash", timeout=timeout)
            return
        upstream = self.run(
            "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", check=False
        )
        if upstream:
            _ahead, behind = map(
                int, self.run("rev-list", "--left-right", "--count", f"HEAD...{upstream}").split()
            )
            if behind == 0:
                return
            if not self.clean():
                raise TaskPilotError(
                    "git.remote_advanced",
                    "远端分支已更新且工作区有未提交改动；请先保存、提交或同步改动，避免覆盖现场",
                    3,
                )
        self.require_clean()
        self.run("pull", "--rebase", "--no-autostash", timeout=timeout)

    def sync(
        self, config: Config, *, allow_dirty: bool = False, timeout: float | None = None
    ) -> None:
        self.require_upstream(config)
        if not allow_dirty:
            self.require_clean()
        self.run("fetch", config.remote, timeout=timeout)
        self.pull(allow_dirty=allow_dirty, timeout=timeout)

    def upstream_branch(self, config: Config) -> str:
        upstream = self.require_upstream(config)
        return upstream[len(config.remote) + 1:]

    def push(self, config: Config) -> None:
        """Push without running user hooks, then rebase and retry after contention."""
        upstream = self.require_upstream(config)
        target = f"HEAD:refs/heads/{self.upstream_branch(config)}"
        try:
            _run_without_hooks(self, "push", config.remote, target)
            return
        except TaskPilotError:
            pass
        self.run("fetch", config.remote)
        local = self.run("rev-parse", "HEAD")
        remote = self.run("rev-parse", upstream, check=False)
        if local == remote:
            return
        self.pull()
        _run_without_hooks(self, "push", config.remote, target)

    def branch(self) -> str:
        return self.run("symbolic-ref", "--short", "HEAD")

    def common_dir(self) -> Path:
        value = Path(self.run("rev-parse", "--path-format=absolute", "--git-common-dir"))
        return value.resolve()

    def publish_status(
        self, config: Config, text: str, message: str, base: str, *, allow_dirty: bool = False
    ) -> str | None:
        """Publish one status commit with compare-and-swap semantics.

        None means the remote advanced. The local branch and worktree stay at base so
        the caller can reread remote state instead of replaying a stale transition.
        """
        if not allow_dirty:
            self.require_clean()
        relative = config.status.relative_to(self.root).as_posix()
        blob = self.run("hash-object", "-w", "--stdin", input_text=text)
        directory = state_dir(self.root, self)
        directory.mkdir(parents=True, exist_ok=True)
        fd, index_name = tempfile.mkstemp(prefix="state-index-", dir=directory)
        os.close(fd)
        os.unlink(index_name)
        index_env = {"GIT_INDEX_FILE": index_name}
        try:
            self.run("read-tree", base, env=index_env)
            self.run("update-index", "--add", "--cacheinfo", "100644", blob, relative, env=index_env)
            tree = self.run("write-tree", env=index_env)
            commit = self.run("commit-tree", tree, "-p", base, "-m", message)
        finally:
            Path(index_name).unlink(missing_ok=True)
        upstream = self.require_upstream(config)
        try:
            _run_without_hooks(
                self, "push", config.remote,
                f"{commit}:refs/heads/{self.upstream_branch(config)}",
            )
        except TaskPilotError:
            self.run("fetch", config.remote)
            remote = self.run("rev-parse", upstream, check=False)
            if remote == commit:
                pass
            elif remote != base:
                return None
            else:
                raise
        self.run("update-ref", "-m", message, f"refs/heads/{self.branch()}", commit, base)
        atomic_write(config.status, text)
        self.run("add", "--", self.pathspec(config.status))
        return commit

    def stop_signal(self, ref: str = "HEAD") -> str:
        history = self.run("log", "--first-parent", "--format=%B", ref, check=False, strip=False)
        for line in history.splitlines():
            if line == ABORT:
                return "abort"
            if line == STOP:
                return "stop"
            if line == RESUME:
                return "run"
        return "run"

    def publish_signal(
        self, config: Config, signal: str, *, apply_local: bool = True
    ) -> dict[str, Any]:
        """Publish an exact stop/abort/resume trailer without touching the worktree."""
        if signal not in (STOP, ABORT, RESUME):
            raise TaskPilotError("signal.invalid", "未知的 TaskPilot 控制信号")
        self.require_ready(allow_dirty=True)
        upstream = self.require_upstream(config)
        branch = self.upstream_branch(config)
        clean = self.clean()
        if clean and apply_local:
            self.sync(config)
        else:
            self.run("fetch", config.remote)
            if apply_local and self.run("rev-parse", "HEAD") != self.run("rev-parse", upstream):
                raise TaskPilotError(
                    "git.local_diverged", "工作区有改动且本地分支与远端不一致；请先完成或保存改动", 3
                )
        desired = "run" if signal == RESUME else "stop" if signal == STOP else "abort"
        message = {
            STOP: "chore(tasks): 暂停自动执行",
            ABORT: "chore(tasks): 中止自动执行",
            RESUME: "chore(tasks): 恢复自动执行",
        }[signal]
        for _attempt in range(MAX_STATE_ATTEMPTS):
            base = self.run("rev-parse", upstream)
            if self.stop_signal(upstream) == desired:
                if clean and apply_local:
                    self.pull()
                return {
                    "result": "unchanged", "signal": desired,
                    "local_applied": str(clean and apply_local).lower(),
                }
            tree = self.run("rev-parse", f"{base}^{{tree}}")
            commit = self.run("commit-tree", tree, "-p", base, input_text=f"{message}\n\n{signal}\n")
            try:
                _run_without_hooks(self, "push", config.remote, f"{commit}:refs/heads/{branch}")
            except TaskPilotError:
                self.run("fetch", config.remote)
                remote = self.run("rev-parse", upstream, check=False)
                if remote == commit:
                    pass
                elif remote != base:
                    continue
                else:
                    raise
            if clean and apply_local:
                self.pull()
            return {
                "result": {STOP: "stopped", ABORT: "aborted", RESUME: "resumed"}[signal],
                "signal": desired, "commit": self.run("rev-parse", "--short", commit),
                "local_applied": str(clean and apply_local).lower(),
            }
        raise TaskPilotError("signal.contended", "发布停止信号时远端持续更新，请重试", 4)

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
    # Session state is shared by the primary checkout and all TaskPilot worktrees.
    return git.common_dir() / "taskpilot"


def _path_crosses_symlink(path: Path, boundary: Path) -> bool:
    current = path
    while True:
        if current.is_symlink():
            return True
        if current == boundary:
            return False
        if current.parent == current:
            return True
        current = current.parent


def _remove_empty_state_dir(directory: Path) -> None:
    try:
        directory.rmdir()
    except OSError:
        pass


def executor_id() -> str:
    return f"agent@{socket.gethostname()}:{uuid.uuid4()}"


def load_session(directory: Path, *, require_active: bool = True) -> dict[str, Any]:
    try:
        data = json.loads((directory / "session.json").read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TaskPilotError("session.inactive", "TaskPilot 尚未激活") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise TaskPilotError("session.invalid", "会话状态损坏，请人工检查", 3) from exc
    if not isinstance(data, dict):
        raise TaskPilotError("session.invalid", "会话状态损坏，请人工检查", 3)
    if require_active:
        if data.get("active") is not True:
            raise TaskPilotError("session.inactive", "TaskPilot 尚未激活")
    elif type(data.get("active")) is not bool:
        raise TaskPilotError("session.invalid", "会话状态损坏，请人工检查", 3)
    return data


def require_session(directory: Path, run_id: str | None = None) -> dict[str, Any]:
    session = load_session(directory)
    if not (directory / "runner.lock").exists():
        raise TaskPilotError("session.inactive", "TaskPilot 尚未激活")
    if run_id is not None and session.get("run_id") != run_id:
        raise TaskPilotError("session.stale", "TaskPilot 会话已更新，旧循环不得继续操作", 4)
    return session


def save_session(
    directory: Path, session: dict[str, Any], *, expected_run_id: str | None = None
) -> None:
    if expected_run_id is not None:
        current = load_session(directory)
        if current.get("run_id") != expected_run_id:
            raise TaskPilotError("session.stale", "TaskPilot 会话已更新，旧循环不得保存状态", 4)
    atomic_write(directory / "session.json", json.dumps(session, ensure_ascii=False, indent=2) + "\n")


def _runtime_label(state: Any, phase: Any, current: str, stopped: bool) -> str:
    if stopped or state == "stopped":
        return "stopped"
    if current != "-":
        return "working"
    if state == "running":
        return {"polling": "polling", "sleeping": "waiting", "active": "waiting"}.get(
            phase, "waiting"
        )
    return {"unresponsive": "stalled", "unregistered": "offline"}.get(state, "unknown")


def format_status_bar(info: dict[str, Any]) -> str:
    runtime = info.get("runtime", "unknown")
    current = info.get("current", "-")
    labels = {
        "working": f"执行中 {current}" if current != "-" else "执行中",
        "waiting": "等待任务",
        "claiming": "领取任务",
        "polling": "检查远端",
        "finishing": "收尾中",
        "ready": "已激活",
        "offline": "循环离线",
        "stalled": "心跳超时",
        "stopped": "已暂停",
        "inactive": "未激活",
        "unknown": "状态未知",
    }
    label = labels.get(runtime, "状态未知")
    queue = (
        f"待执行 {info.get('待执行', 0)} · 进行中 {info.get('进行中', 0)} · "
        f"已完成 {info.get('已完成', 0)} · 失败 {info.get('失败', 0)}"
    )
    return " | ".join(("TaskPilot", label, queue))


@dataclass(frozen=True)
class Project:
    """Resolve user input to the execution worktree without moving the user's checkout."""

    repository: Path
    root: Path
    config: Config
    git: Git
    main_git: Git
    directory: Path
    session: dict[str, Any] | None

    @property
    def isolated(self) -> bool:
        return self.root != self.repository


def _session_workspace(directory: Path, session: dict[str, Any]) -> tuple[Path, Git, Git]:
    repository_text = session.get("repository")
    workspace_text = session.get("workspace")
    branch = session.get("branch")
    if (
        not isinstance(repository_text, str)
        or not repository_text
        or not isinstance(workspace_text, str)
        or not workspace_text
        or not isinstance(branch, str)
        or not branch
    ):
        raise TaskPilotError("session.invalid", "隔离会话缺少工作区记录，请人工检查", 3)
    repository_root = Path(os.path.abspath(repository_text))
    workspace = Path(os.path.abspath(workspace_text))
    if not repository_root.is_absolute() or not workspace.is_absolute():
        raise TaskPilotError("session.invalid", "隔离会话路径无效，请人工检查", 3)
    if not workspace.is_relative_to(directory / "worktrees"):
        raise TaskPilotError("session.invalid", "隔离工作区越界，拒绝访问", 3)
    if not workspace.exists():
        raise TaskPilotError("session.workspace_missing", "隔离工作区已丢失，请人工检查后清理会话", 3)
    if _path_crosses_symlink(workspace, directory):
        raise TaskPilotError("session.invalid", "隔离工作区包含符号链接，拒绝访问", 3)
    try:
        if repository(workspace) != workspace.resolve():
            raise TaskPilotError("session.invalid", "隔离工作区不是有效仓库根", 3)
    except TaskPilotError as exc:
        raise TaskPilotError("session.workspace_missing", "隔离工作区无法访问，请人工检查", 3) from exc
    main_git = Git(repository_root)
    work_git = Git(workspace)
    if main_git.common_dir() != work_git.common_dir() or work_git.branch() != branch:
        raise TaskPilotError("session.invalid", "隔离工作区与会话仓库或分支不匹配", 3)
    return repository_root, main_git, work_git


def _project(args: argparse.Namespace, *, require_active: bool = False) -> Project:
    location = repository(Path(args.repo).resolve() if args.repo else None)
    location_git = Git(location)
    directory = state_dir(location, location_git)
    session: dict[str, Any] | None = None
    if (directory / "session.json").exists():
        session = load_session(directory, require_active=require_active)
    selected_run_id = getattr(args, "run_id", None)
    if selected_run_id is not None and (
        session is None or session.get("run_id") != selected_run_id
    ):
        raise TaskPilotError("session.stale", "TaskPilot 会话已更新，旧命令不得继续操作", 4)
    if session is not None and session.get("isolation") == "worktree":
        repository_root, main_git, work_git = _session_workspace(directory, session)
        root = work_git.root
    else:
        repository_root, main_git, work_git = location, location_git, location_git
        root = location
    return Project(
        repository_root, root, Config.load(root), work_git, main_git, directory, session
    )


def _workspace_result(project: Project, result: dict[str, Any]) -> dict[str, Any]:
    result["isolation"] = "worktree" if project.isolated else "in-place"
    if project.isolated:
        result["workspace"] = str(project.root)
    return result


def _session_run_id(project: Project, args: argparse.Namespace) -> str:
    session = require_session(project.directory, getattr(args, "run_id", None))
    run_id = session.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise TaskPilotError("session.invalid", "会话缺少运行身份，请人工检查", 3)
    return run_id


def _require_inactive_runtime(directory: Path, run_id: str, acquired: bool) -> None:
    if not acquired:
        raise TaskPilotError("runner.active", "另一进程正在更新运行状态，请稍后停用", 4)
    if runtime_status(directory, run_id)["state"] not in ("unregistered", "stopped"):
        raise TaskPilotError("runner.active", "等待进程仍在运行，请先停止或强制停止", 4)


def hook_path(root: Path, git: Git) -> Path:
    configured = git.run("config", "--worktree", "--get", "core.hooksPath", check=False).strip()
    if not configured:
        configured = git.run("config", "--get", "core.hooksPath", check=False).strip()
    if configured:
        value = Path(configured)
        directory = value if value.is_absolute() else root / value
        return directory / "post-commit"
    value = Path(git.run("rev-parse", "--git-path", "hooks/post-commit"))
    return value if value.is_absolute() else root / value


def hook_text(script: Path) -> str:
    # Git for Windows cannot launch Python directly from an absolute shebang.
    interpreter = Path(sys.executable).resolve()
    command = shlex.join((interpreter.as_posix(), script.as_posix(), "hook", "post-commit"))
    return (
        f"#!/bin/sh\n{HOOK_MARKER}\n"
        "# Author: TaskPilot contributors\n"
        f"exec {command}\n"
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


def cleanup_project(args: argparse.Namespace) -> dict[str, Any]:
    """Remove inactive runtime files, or explicitly recover a proven orphaned session."""
    root = repository(Path(args.repo).resolve() if args.repo else None)
    git = Git(root)
    common_dir = git.common_dir()
    directory = state_dir(root, git)
    if _path_crosses_symlink(directory, common_dir):
        return {"result": "preserved", "reason": "runtime.symlink"}
    if (directory / "runtime.lock").is_symlink():
        return {"result": "preserved", "reason": "runtime.symlink"}
    if not getattr(args, "recover_stale", False):
        return _cleanup_project(args, root, git)
    with runtime_guard(directory) as acquired:
        if not acquired:
            return {"result": "preserved", "reason": "runtime.active"}
        result = _cleanup_project(args, root, git, recover_stale=True)
    if result["result"] in ("cleaned", "not-found"):
        (directory / "runtime.lock").unlink(missing_ok=True)
        _remove_empty_state_dir(directory)
    if result["result"] == "cleaned":
        result["recovered"] = "true"
    return result


def _cleanup_project(
    args: argparse.Namespace, root: Path, git: Git, *, recover_stale: bool = False
) -> dict[str, Any]:
    common_dir = git.common_dir()
    directory = state_dir(root, git)
    lock = directory / "runner.lock"
    managed = [
        directory / name
        for name in (
            "hook.sha256", "runner.lock", "runtime.json", "runtime.lock", "session.json",
            "control.json", "control-ack.json",
        )
    ]
    if recover_stale:
        # Windows cannot unlink the byte-range lock while this process still holds it.
        managed.remove(directory / "runtime.lock")
    temporary = sorted(directory.glob("state-index-*")) if directory.is_dir() else []
    if _path_crosses_symlink(directory, common_dir) or any(
        path.is_symlink() for path in [*managed, *temporary]
    ):
        return {"result": "preserved", "reason": "runtime.symlink"}
    session: dict[str, Any] | None = None
    if lock.exists() or (directory / "session.json").exists():
        try:
            session = load_session(directory, require_active=False)
        except TaskPilotError:
            return {"result": "preserved", "reason": "session.unknown"}
        selected_run_id = getattr(args, "run_id", None)
        if selected_run_id is not None and session.get("run_id") != selected_run_id:
            raise TaskPilotError("session.stale", "TaskPilot 会话已更新，旧命令不得继续操作", 4)
        if session["active"]:
            if not recover_stale or session.get("isolation") != "worktree":
                return {"result": "preserved", "reason": "session.active"}
            primary_config = root / DEFAULT_CONFIG
            if primary_config.exists() or primary_config.is_symlink():
                return {"result": "preserved", "reason": "session.active"}
            if session.get("claims") != {}:
                return {"result": "preserved", "reason": "session.claimed"}
            try:
                repository_root, _, stale_git = _session_workspace(directory, session)
            except TaskPilotError:
                return {"result": "preserved", "reason": "session.unknown"}
            private_config = stale_git.root / DEFAULT_CONFIG
            if (
                repository_root.resolve() != root.resolve()
                or private_config.exists()
                or private_config.is_symlink()
            ):
                return {"result": "preserved", "reason": "session.active"}
    runtime_run_id = session.get("run_id") if session is not None else None
    if runtime_status(directory, runtime_run_id)["state"] not in ("unregistered", "stopped"):
        return {"result": "preserved", "reason": "runtime.active"}
    work_root, work_git, main_git = root, git, git
    if session is not None and session.get("isolation") == "worktree":
        try:
            _, main_git, work_git = _session_workspace(directory, session)
        except TaskPilotError:
            return {"result": "preserved", "reason": "session.unknown"}
        work_root = work_git.root
        if not work_git.clean():
            return {"result": "preserved", "reason": "worktree.dirty"}
        ahead, behind = map(
            int, work_git.run(
                "rev-list", "--left-right", "--count", f"HEAD...{session['upstream']}"
            ).split()
        )
        if ahead or behind:
            return {"result": "preserved", "reason": "worktree.unpublished"}
        if Path.cwd().is_relative_to(work_root):
            os.chdir(Path(session["repository"]))
    hook = hook_path(work_root, work_git)
    hook_boundary = directory if work_root != root else common_dir
    if _path_crosses_symlink(hook, hook_boundary):
        return {"result": "preserved", "reason": "runtime.symlink"}
    if hook.exists() and not managed_hook_matches(hook, directory):
        return {"result": "preserved", "reason": "hook.modified"}
    if getattr(args, "dry_run", False):
        return {"result": "dry-run"}
    removed = False
    if hook.exists():
        hook.unlink()
        removed = True
    if session is not None and session.get("isolation") == "worktree":
        main_git.run("worktree", "remove", str(work_root))
        branch = session["branch"]
        main_git.run("branch", "-d", branch, check=False)
        _remove_empty_state_dir(hook.parent)
        _remove_empty_state_dir(directory / "hooks")
        _remove_empty_state_dir(directory / "worktrees")
        removed = True
    for path in [*managed, *temporary]:
        if path.is_file():
            path.unlink()
            removed = True
    _remove_empty_state_dir(directory)
    return {"result": "cleaned" if removed else "not-found"}


def _rows_for(tasks: list[Task], statuses: list[Status]) -> list[Status]:
    task_ids = {task.task_id for task in tasks}
    unknown = {row.task_id for row in statuses} - task_ids
    if unknown:
        raise TaskPilotError("status.unknown", f"状态文件含未知任务：{sorted(unknown)[0]}")
    return statuses


def _task_rows(rows: list[Status], task_id: str) -> list[Status]:
    return [row for row in rows if row.task_id == task_id]


def _validate_task_hash(task: Task, rows: list[Status]) -> None:
    if any(row.digest not in ("-", task.digest) for row in rows):
        raise TaskPilotError("task.changed", f"任务描述已被修改：{task.task_id}")


def _pending_task(tasks: list[Task], rows: list[Status]) -> Task | None:
    for task in tasks:
        states = {row.state for row in _task_rows(rows, task.task_id)}
        if not states.intersection({"进行中", "已完成", "失败"}):
            return task
    return None


def init_project(args: argparse.Namespace) -> dict[str, Any]:
    root = repository(Path(args.repo).resolve() if args.repo else None)
    git = Git(root)
    commit = bool(getattr(args, "commit", False))
    if commit:
        git.require_ready(allow_dirty=True)
        upstream = git.run(
            "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", check=False
        )
        if not upstream.startswith("origin/"):
            raise TaskPilotError("git.upstream", "自动初始化要求当前分支跟踪 origin 的 upstream", 3)
        git.run("fetch", "origin")
        ahead = int(git.run("rev-list", "--count", f"{upstream}..HEAD"))
        if ahead:
            raise TaskPilotError(
                "git.unpushed",
                "本地分支有尚未推送的提交；请先明确处理，再自动初始化",
                3,
            )
    tasks = _inside(root, args.tasks, "tasks")
    status = _inside(root, args.status, "status")
    sidecar = tasks.parent.relative_to(root)
    agents = _inside(root, getattr(args, "agents", str(sidecar / "agents.toml")), "agents")
    routing = _inside(root, getattr(args, "routing", str(sidecar / "routing.toml")), "routing")
    detail = _inside(tasks.parent, DEFAULT_TASK_DETAIL, "task_detail")
    config_path = root / DEFAULT_CONFIG
    template = Path(__file__).resolve().parents[1] / "templates"
    targets = [config_path, tasks, status, agents, routing, detail]
    contents = [
        (template / "tasks.md").read_text(encoding="utf-8"),
        (template / "status.md").read_text(encoding="utf-8"),
        (template / "agents.toml").read_text(encoding="utf-8"),
        (template / "routing.toml").read_text(encoding="utf-8"),
        (template / "task_detail.md").read_text(encoding="utf-8"),
    ]
    if tasks.parent != root:
        targets.extend((tasks.parent / "README.md", tasks.parent / "AGENTS.md"))
        contents.extend((
            (template / "workspace_README.md").read_text(encoding="utf-8"),
            (template / "workspace_AGENTS.md").read_text(encoding="utf-8"),
        ))
    git.require_trackable(*targets)
    if len(set(targets)) != len(targets):
        raise TaskPilotError("init.paths", "初始文件路径必须互不相同")
    for path in targets:
        if path.exists() or path.is_symlink() or git.tracked(path):
            raise TaskPilotError("init.exists", f"拒绝覆盖已有文件：{path.relative_to(root)}")
    config_text = (template / "taskpilot.toml").read_text(encoding="utf-8")
    config_text = config_text.replace(json.dumps(DEFAULT_TASKS), json.dumps(args.tasks, ensure_ascii=False))
    config_text = config_text.replace(json.dumps(DEFAULT_STATUS), json.dumps(args.status, ensure_ascii=False))
    atomic_write(targets[0], config_text)
    for path, content in zip(targets[1:], contents, strict=True):
        atomic_write(path, content)
    result = {"result": "initialized", "config": config_path.relative_to(root).as_posix()}
    if commit:
        relative = [git.pathspec(path) for path in targets]
        try:
            git.run("add", "--", *relative)
            with tempfile.TemporaryDirectory(prefix="taskpilot-init-hooks-") as temporary:
                git.run(
                    "commit", "--only", "-m", "chore: 初始化 Agent任务精灵", "--", *relative,
                    env=_hooks_env(Path(temporary)),
                )
        except TaskPilotError as exc:
            for path, content in zip(targets, [config_text, *contents], strict=True):
                try:
                    unchanged = not path.is_symlink() and path.read_text(encoding="utf-8") == content
                except OSError:
                    unchanged = False
                if unchanged:
                    git.run("reset", "--", git.pathspec(path), check=False)
                    path.unlink()
            raise TaskPilotError("init.commit_failed", f"初始化提交失败：{exc}", 3) from exc
        commit_id = git.run("rev-parse", "--short", "HEAD")
        branch = git.run(
            "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"
        ).removeprefix("origin/")
        try:
            git.push(Config.load(root))
        except TaskPilotError as exc:
            rebase_paths = []
            for marker in ("rebase-merge", "rebase-apply"):
                path = Path(git.run("rev-parse", "--git-path", marker))
                rebase_paths.append(path if path.is_absolute() else root / path)
            if any(path.exists() for path in rebase_paths):
                message = (
                    f"初始化已提交（{commit_id}），但同步远端时发生 rebase 冲突；"
                    "请执行 git rebase --continue 或 git rebase --abort，再重新启动"
                )
            else:
                message = (
                    f"初始化已提交（{commit_id}）但未推送；请检查远端后执行 "
                    f"git push origin HEAD:refs/heads/{branch}，再重新启动"
                )
            raise TaskPilotError("init.push_failed", message, 3) from exc
        result.update({
            "committed": "true", "pushed": "true",
            "commit": commit_id,
        })
    return result


def _queue_counts(tasks: list[Task], rows: list[Status]) -> dict[str, int]:
    counts = {state: sum(row.state == state for row in rows) for state in (*STATES, "待执行")}
    counts["待执行"] += sum(not _task_rows(rows, task.task_id) for task in tasks)
    return counts


def _idle_result(tasks: list[Task], rows: list[Status], **extra: Any) -> dict[str, Any]:
    current = next((row.task_id for row in rows if row.state == "进行中"), "-")
    return {
        "result": "idle",
        "count": len(tasks),
        "total": len(tasks),
        "current": current,
        **_queue_counts(tasks, rows),
        **extra,
    }


def status_project(args: argparse.Namespace) -> dict[str, Any]:
    project = _project(args)
    config = project.config
    git = project.git
    session = project.session
    tasks = parse_tasks(config.tasks)
    rows = _rows_for(tasks, parse_status(config.status))
    counts = _queue_counts(tasks, rows)
    current = next((row.task_id for row in rows if row.state == "进行中"), "-")
    branch = git.run("symbolic-ref", "--short", "HEAD", check=False) or "detached"
    upstream = git.run(
        "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}", check=False
    )
    stop_ref = (
        upstream if not project.isolated and config.isolation == "worktree" and upstream else "HEAD"
    )
    run_id = session.get("run_id") if session is not None else None
    runtime = runtime_status(project.directory, run_id)
    stop_control = control_status(project.directory, run_id)
    signal = git.stop_signal(stop_ref)
    session_state = "active" if session is not None and session.get("active") is True else "inactive"
    runtime_label = (
        "inactive" if session_state == "inactive"
        else _runtime_label(runtime["state"], runtime.get("phase"), current, signal != "run")
    )
    return _workspace_result(project, {
        "result": "status",
        "tasks": config.tasks.relative_to(project.root).as_posix(),
        "status_file": config.status.relative_to(project.root).as_posix(),
        "remote": config.remote,
        "idle_minutes": config.idle_minutes,
        "poll_seconds": config.poll_seconds,
        "branch": branch,
        "clean": str(git.clean()).lower(),
        "user_worktree_clean": str(project.main_git.clean()).lower(),
        "stopped": str(signal in ("stop", "abort")).lower(),
        "control_signal": signal,
        "run_id": run_id if run_id is not None else "-",
        "runner_state": runtime["state"],
        "session": session_state,
        "runtime": runtime_label,
        **{key: value for key, value in runtime.items() if key != "state"},
        **stop_control,
        "current": current,
        "total": len(tasks),
        **counts,
    })


def _create_isolated_session(
    root: Path, config: Config, git: Git, directory: Path, executor: str,
    routing: RoutingConfig, run_id: str,
) -> dict[str, Any]:
    """Create a private branch from the fetched remote, never from the user's HEAD."""
    upstream = git.require_upstream(config)
    git.run("fetch", config.remote)
    managed = _managed_paths(config, git)
    base = git.run("merge-base", "HEAD", upstream, check=False)
    if not base:
        raise TaskPilotError(
            "worktree.managed_diverged",
            "主工作区与远端没有共同祖先；无法确认本地独有的 TaskPilot 托管文件变更",
            3,
        )
    # Only local-only managed changes are unsafe; remote-only changes belong in the baseline.
    diverged = git.run(
        "diff", "--name-only", base, "HEAD", "--",
        *(git.pathspec(path) for path in managed),
    )
    if diverged:
        raise TaskPilotError(
            "worktree.managed_diverged",
            "主工作区存在本地独有的 TaskPilot 托管文件变更；请先推送这些提交，再启用隔离模式",
            3,
        )
    token = uuid.uuid4().hex
    branch = f"taskpilot/{token[:16]}"
    workspace = directory / "worktrees" / token
    hooks = directory / "hooks" / token
    if _path_crosses_symlink(directory, git.common_dir()):
        raise TaskPilotError("worktree.runtime_symlink", "TaskPilot 运行目录包含符号链接，拒绝创建", 3)
    workspace.parent.mkdir(parents=True, exist_ok=True)
    hooks.mkdir(parents=True, exist_ok=True)
    git.run(
        "-c", f"core.hooksPath={hooks.as_posix()}",
        "worktree", "add", "-b", branch, str(workspace), upstream,
    )
    work_git = Git(workspace)
    hook_installed = False
    try:
        work_git.run("branch", "--set-upstream-to", upstream, branch)
        # Per-worktree configuration leaves the primary worktree's hooks untouched.
        # Enabling the standard extension only adds an optional config.worktree file.
        git.run("config", "extensions.worktreeConfig", "true")
        work_git.run("config", "--worktree", "core.hooksPath", hooks.as_posix())
        work_config = Config.load(workspace)
        _require_trackable(work_config, work_git)
        _require_managed_clean(work_config, work_git)
        install_hook(workspace, work_git, Path(__file__).resolve(), directory)
        hook_installed = True
        return {
            "version": 2, "active": True, "isolation": "worktree",
            "repository": str(root), "workspace": str(workspace), "branch": branch,
            "upstream": upstream, "executor": executor, "run_id": run_id, "claims": {},
            "profile": routing.profile.name, "profile_digest": routing.profile_digest,
        }
    except Exception:
        if hook_installed:
            path = hook_path(workspace, work_git)
            if managed_hook_matches(path, directory):
                path.unlink(missing_ok=True)
            (directory / "hook.sha256").unlink(missing_ok=True)
        git.run("worktree", "remove", str(workspace), check=False)
        if not workspace.exists():
            git.run("branch", "-D", branch, check=False)
        raise


def activate(args: argparse.Namespace) -> dict[str, Any]:
    root = repository(Path(args.repo).resolve() if args.repo else None)
    config = Config.load(root)
    git = Git(root)
    git.require_ready(allow_dirty=True)
    _require_trackable(config, git)
    _require_managed_clean(config, git)
    directory = state_dir(root, git)
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / "runner.lock"
    if lock.exists():
        try:
            project = _project(args, require_active=True)
        except TaskPilotError as exc:
            if exc.code == "session.stale":
                raise
            raise TaskPilotError("session.locked", "已有锁但会话不可恢复，请人工检查", 4) from exc
        session = project.session
        assert session is not None
        if not isinstance(session.get("run_id"), str) or not session["run_id"]:
            session["run_id"] = new_run_id()
            save_session(directory, session)
        project.git.require_ready(allow_dirty=True)
        _require_trackable(project.config, project.git)
        _require_managed_clean(project.config, project.git)
        project.git.sync(project.config, allow_dirty=True)
        project = _project(args, require_active=True)
        session = project.session
        assert session is not None
        if session.get("profile") is not None:
            routing = _load_routing(project.config, parse_tasks(project.config.tasks))
            if (
                session.get("profile") != routing.profile.name
                or session.get("profile_digest") != routing.profile_digest
            ):
                raise TaskPilotError("profile.changed", "执行档案已变化，请停用后重新激活", 3)
        elif project.config.agents.exists() or project.config.routing.exists():
            raise TaskPilotError("profile.changed", "旧会话缺少执行档案，请停用后重新激活", 3)
        path = hook_path(project.root, project.git)
        script = Path(__file__).resolve()
        if path.exists() or path.is_symlink():
            if not managed_hook_matches(path, directory):
                raise TaskPilotError("hook.modified", "post-commit Hook 已被修改，拒绝恢复", 3)
            text = hook_text(script)
            if path.read_text(encoding="utf-8") != text:
                atomic_write(path, text, 0o755)
                atomic_write(
                    directory / "hook.sha256", hashlib.sha256(text.encode()).hexdigest() + "\n"
                )
        else:
            install_hook(project.root, project.git, script, directory)
        return _workspace_result(project, {
            "result": "active", "branch": project.git.branch(), "resumed": "true",
            "run_id": session["run_id"],
        })
    executor = executor_id()
    run_id = new_run_id()
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise TaskPilotError("session.locked", "另一 TaskPilot 会话已激活", 4) from exc
    hook_installed = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(executor)
        if config.isolation == "worktree":
            routing = _load_routing(config, parse_tasks(config.tasks))
            session = _create_isolated_session(
                root, config, git, directory, executor, routing, run_id
            )
            save_session(directory, session)
            project = _project(args, require_active=True)
        else:
            git.sync(config, allow_dirty=True)
            routing = _load_routing(config, parse_tasks(config.tasks))
            install_hook(root, git, Path(__file__).resolve(), directory)
            hook_installed = True
            save_session(directory, {
                "version": 2, "active": True, "isolation": "in-place",
                "executor": executor, "run_id": run_id, "claims": {},
                "profile": routing.profile.name, "profile_digest": routing.profile_digest,
            })
            project = _project(args, require_active=True)
    except Exception:
        lock.unlink(missing_ok=True)
        if hook_installed:
            hook_path(root, git).unlink(missing_ok=True)
            (directory / "hook.sha256").unlink(missing_ok=True)
        raise
    return _workspace_result(project, {
        "result": "active", "branch": project.git.branch(), "run_id": run_id,
    })


def deactivate(args: argparse.Namespace) -> dict[str, Any]:
    project = _project(args, require_active=True)
    config = project.config
    git = project.git
    directory = project.directory
    run_id = _session_run_id(project, args)
    with runtime_guard(directory) as acquired:
        _require_inactive_runtime(directory, run_id, acquired)
    session = require_session(directory, run_id)
    rows = _rows_for(parse_tasks(config.tasks), parse_status(config.status))
    if any(row.state == "进行中" for row in rows):
        raise TaskPilotError("task.in_progress", "仍有执行中任务，不能停用")
    git.require_ready(allow_dirty=True)
    _require_trackable(config, git)
    _require_managed_clean(config, git)
    git.sync(config, allow_dirty=True)
    with runtime_guard(directory) as acquired:
        _require_inactive_runtime(directory, run_id, acquired)
        session = require_session(directory, run_id)
        ready = [row for row in rows if row.state == "已就绪" and row.executor == session["executor"]]
        for row in ready:
            commit = _cas_status(
                config, git, f"chore(tasks): 撤回 {row.task_id} 登记",
                lambda current, registered=row: [
                    item for item in current
                    if not (item.task_id == registered.task_id
                            and item.executor == registered.executor and item.state == "已就绪")
                ],
                allow_dirty=True,
            )
            if commit is None:
                raise TaskPilotError("task.contended", "撤回登记时远端持续更新，请重试", 4)
        if project.isolated:
            if not git.clean():
                raise TaskPilotError("worktree.dirty", "隔离工作区仍有未提交改动，保留会话与现场", 3)
            ahead, behind = map(
                int, git.run("rev-list", "--left-right", "--count", f"HEAD...{session['upstream']}").split()
            )
            if ahead or behind:
                raise TaskPilotError("worktree.unpublished", "隔离工作区仍有未同步提交，保留会话与现场", 3)
            if Path.cwd().is_relative_to(project.root):
                os.chdir(project.repository)
        remove_hook(project.root, git, directory)
        branch = git.branch()
        if project.isolated:
            private_hook = hook_path(project.root, git)
            project.main_git.run("worktree", "remove", str(project.root))
            project.main_git.run("branch", "-d", branch, check=False)
            _remove_empty_state_dir(private_hook.parent)
            _remove_empty_state_dir(directory / "hooks")
            _remove_empty_state_dir(directory / "worktrees")
        (directory / "runner.lock").unlink(missing_ok=True)
        (directory / "session.json").unlink(missing_ok=True)
    (directory / "runtime.lock").unlink(missing_ok=True)
    _remove_empty_state_dir(directory)
    return {"result": "inactive"}


def _control_run_id(project: Project, args: argparse.Namespace) -> str | None:
    session = project.session
    if session is None or session.get("active") is not True:
        return None
    run_id = session.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        return None
    selected = getattr(args, "run_id", None)
    if selected is not None and selected != run_id:
        raise TaskPilotError("session.stale", "TaskPilot 会话已更新，旧控制命令不得继续操作", 4)
    return run_id


def stop_project(args: argparse.Namespace) -> dict[str, Any]:
    project = _project(args)
    run_id = _control_run_id(project, args)
    request = request_stop(project.directory, run_id, "stop") if run_id is not None else None
    force = bool(getattr(args, "force", False))
    force_result: dict[str, Any] | None = None
    if force:
        if run_id is None:
            force_result = {"result": "not-running", "reason": "session.inactive"}
        else:
            force_result = terminate_runtime(project.directory, run_id)
            if force_result["result"] == "terminated" and request is not None:
                acknowledge_stop(project.directory, request, result="terminated")
    apply_local = project.isolated or project.config.isolation == "in-place"
    result = project.git.publish_signal(project.config, STOP, apply_local=apply_local)
    if request is not None:
        result.update({
            "local_requested": "true", "stop_request_id": request["request_id"],
        })
    else:
        result["local_requested"] = "false"
    if force_result is not None:
        result["force_result"] = force_result["result"]
        for key in ("reason", "pid"):
            if key in force_result:
                result[f"force_{key}"] = force_result[key]
        if force_result["result"] in ("failed", "refused"):
            reason = force_result.get("reason", "unknown")
            raise TaskPilotError("runner.force_failed", f"强制停止失败：{reason}", 3)
    return result


def abort_project(args: argparse.Namespace) -> dict[str, Any]:
    project = _project(args)
    run_id = _control_run_id(project, args)
    request = request_stop(project.directory, run_id, "abort") if run_id is not None else None
    apply_local = project.isolated or project.config.isolation == "in-place"
    result = project.git.publish_signal(project.config, ABORT, apply_local=apply_local)
    if request is not None:
        result.update({
            "local_requested": "true", "stop_request_id": request["request_id"],
        })
    else:
        result["local_requested"] = "false"
    return result


def resume_project(args: argparse.Namespace) -> dict[str, Any]:
    project = _project(args)
    run_id = _control_run_id(project, args)
    apply_local = project.isolated or project.config.isolation == "in-place"
    result = project.git.publish_signal(project.config, RESUME, apply_local=apply_local)
    if run_id is not None:
        clear_control(project.directory)
    return result


def _cas_status(
    config: Config, git: Git, message: str, transform: Callable[[list[Status]], list[Status]],
    *, allow_dirty: bool = False
) -> str | None:
    for _attempt in range(MAX_STATE_ATTEMPTS):
        base = git.run("rev-parse", "HEAD")
        tasks = parse_tasks(config.tasks)
        rows = _rows_for(tasks, parse_status(config.status))
        updated = transform(rows)
        if updated == rows:
            return base
        commit = git.publish_status(
            config, render_status(updated), message, base, allow_dirty=allow_dirty
        )
        if commit is not None:
            return commit
        if allow_dirty:
            if not git.clean():
                raise TaskPilotError(
                    "worktree.dirty", "远端已更新且工作区有未提交改动，请人工同步后再重试", 3
                )
            git.sync(config)
            continue
        git.sync(config)
    raise TaskPilotError("task.contended", "远端状态持续更新，请重新领取", 4)


def _publish_claim(
    config: Config, git: Git, rows: list[Status], message: str
) -> str | None:
    base = git.run("rev-parse", "HEAD")
    return git.publish_status(config, render_status(rows), message, base, allow_dirty=True)


def _claim_task(
    config: Config,
    git: Git,
    task: Task,
    executor: str,
    routing: RoutingConfig | None = None,
    moment: datetime | None = None,
    validate_session: Callable[[], object] | None = None,
) -> tuple[Task, str, str] | None:
    profile_name = routing.profile.name if routing is not None else None
    profile_digest = routing.profile_digest if routing is not None else None
    for _attempt in range(MAX_STATE_ATTEMPTS):
        git.sync(config, allow_dirty=True)
        if validate_session is not None:
            validate_session()
        signal = git.stop_signal()
        if signal != "run":
            raise _StopRequested(signal)
        tasks = parse_tasks(config.tasks)
        current_task = next((item for item in tasks if item.task_id == task.task_id), None)
        if current_task is None:
            raise TaskPilotError("task.unknown", f"未知任务：{task.task_id}")
        task = current_task
        routing = _load_routing(config, tasks, profile_name)
        route = _route_for(routing, task.task_id)
        rows = _rows_for(tasks, parse_status(config.status))
        candidates = _task_rows(rows, task.task_id)
        if profile_digest is not None and routing.profile_digest != profile_digest:
            own_ready = any(row.state == "已就绪" and row.executor == executor for row in candidates)
            if own_ready:
                rows = [
                    row for row in rows
                    if not (row.task_id == task.task_id and row.executor == executor and row.state == "已就绪")
                ]
                commit = _publish_claim(config, git, rows, f"chore(tasks): 撤回失效登记 {task.task_id}")
                if commit is None:
                    continue
            raise TaskPilotError("profile.changed", "执行档案已变化，已撤回登记并中止认领", 3)
        _validate_task_hash(task, candidates)
        if any(row.state in {"进行中", "已完成", "失败"} for row in candidates):
            return None
        eligibility = evaluate(route, routing.profile, moment or current_time())
        own_ready = any(row.state == "已就绪" and row.executor == executor for row in candidates)
        if not eligibility.eligible:
            if own_ready:
                rows = [
                    row for row in rows
                    if not (row.task_id == task.task_id and row.executor == executor and row.state == "已就绪")
                ]
                commit = _publish_claim(config, git, rows, f"chore(tasks): 撤回失效登记 {task.task_id}")
                if commit is None:
                    continue
            return None
        ready = [row for row in candidates if row.state == "已就绪"]
        legacy = [row for row in candidates if row.state == "待执行"]
        if len(ready) > 1:
            winner = min(row.executor for row in ready)
            if executor != winner:
                rows = [row for row in rows if row.executor != executor or row.task_id != task.task_id]
                message = f"chore(tasks): 撤回重复登记 {task.task_id}"
            else:
                rows = [row for row in rows if row.task_id != task.task_id]
                rows.append(Status(task.task_id, task.digest, executor, "已就绪"))
                message = f"chore(tasks): 收敛 {task.task_id} 登记"
        elif ready:
            if ready[0].executor != executor:
                return None
            rows = [
                Status(task.task_id, task.digest, executor, "进行中", now())
                if row.task_id == task.task_id and row.executor == executor else row
                for row in rows
            ]
            message = f"chore(tasks): 认领 {task.task_id}"
        else:
            rows = [row for row in rows if row.task_id != task.task_id or row.state != "待执行"]
            rows.append(Status(task.task_id, task.digest, executor, "已就绪"))
            message = f"chore(tasks): 登记 {task.task_id}"
        if validate_session is not None:
            validate_session()
        commit = _publish_claim(config, git, rows, message)
        if commit is None:
            continue
        if message.startswith("chore(tasks): 认领"):
            return task, commit, route_digest(route)
        if legacy and not ready:
            continue
    raise TaskPilotError("task.contended", f"任务登记竞争持续失败：{task.task_id}", 4)


def claim(args: argparse.Namespace) -> dict[str, Any]:
    project = _project(args, require_active=True)
    config = project.config
    git = project.git
    directory = project.directory
    run_id = _session_run_id(project, args)
    session = require_session(directory, run_id)
    git.require_ready(allow_dirty=True)
    _require_trackable(config, git)
    _require_managed_clean(config, git)
    git.sync(config, allow_dirty=True)
    require_session(directory, run_id)
    tasks = parse_tasks(config.tasks)
    rows = _rows_for(tasks, parse_status(config.status))
    routing = _routing_for_session(config, tasks, session)
    executor = session["executor"]
    current = next(
        (row for row in rows if row.state == "进行中" and row.executor == executor), None
    )
    if current is not None:
        record = session.get("claims", {}).get(current.task_id)
        task = next(task for task in tasks if task.task_id == current.task_id)
        if not isinstance(record, dict):
            raise TaskPilotError("session.invalid", "当前任务缺少本地认领记录，请人工检查", 3)
        _validate_task_hash(task, [current])
        if record.get("digest") != task.digest:
            raise TaskPilotError("task.changed", "任务描述已被修改，拒绝继续执行")
        _validate_claim_route(record, _route_for(routing, task.task_id))
        return _workspace_result(project, {
            "result": "claimed", "task": task.task_id,
            "description": task.description, "resumed": "true",
        })
    signal = git.stop_signal()
    if signal != "run":
        return _signal_result(signal)
    pending, routing_info = _eligible_task(tasks, rows, routing, current_time())
    if pending is None:
        return _idle_result(tasks, rows, **routing_info)
    try:
        claimed = _claim_task(
            config, git, pending, executor, routing,
            validate_session=lambda: require_session(directory, run_id),
        )
    except _StopRequested as exc:
        return _signal_result(exc.signal)
    if claimed is None:
        return _idle_result(tasks, rows)
    task, commit, routing_digest = claimed
    require_session(directory, run_id)
    session.setdefault("claims", {})[task.task_id] = {
        "digest": task.digest, "claim_commit": commit, "description": task.description,
        "route_digest": routing_digest,
    }
    save_session(directory, session, expected_run_id=run_id)
    final = next(
        row for row in parse_status(config.status)
        if row.task_id == task.task_id and row.state == "进行中" and row.executor == executor
    )
    if final.digest != task.digest:
        raise TaskPilotError("task.changed", "远端认领散列码不匹配", 4)
    return _workspace_result(project, {
        "result": "claimed", "task": task.task_id, "description": task.description,
    })


def complete(args: argparse.Namespace) -> dict[str, Any]:
    project = _project(args, require_active=True)
    config = project.config
    git = project.git
    directory = project.directory
    run_id = _session_run_id(project, args)
    session = require_session(directory, run_id)
    git.require_ready(allow_dirty=True)
    _require_trackable(config, git)
    _require_managed_clean(config, git)
    git.sync(config, allow_dirty=True)
    require_session(directory, run_id)
    if args.task not in {task.task_id for task in parse_tasks(config.tasks)}:
        raise TaskPilotError("task.unknown", f"未知任务：{args.task}")
    record = session.get("claims", {}).get(args.task)
    if not isinstance(record, dict):
        raise TaskPilotError("task.not_owned", "只能完成本人当前执行的任务")
    claim_commit = record.get("claim_commit")
    if not isinstance(claim_commit, str) or not claim_commit:
        raise TaskPilotError("session.invalid", "本地认领记录缺少关联提交，请人工检查", 3)
    business_commit: str | None = None

    def finish(rows: list[Status]) -> list[Status]:
        require_session(directory, run_id)
        task_list = parse_tasks(config.tasks)
        tasks = {task.task_id: task for task in task_list}
        routing = _routing_for_session(config, task_list, session)
        if args.task not in tasks:
            raise TaskPilotError("task.unknown", f"未知任务：{args.task}")
        task = tasks[args.task]
        candidates = _task_rows(rows, args.task)
        _validate_task_hash(task, candidates)
        row = next(
            (item for item in candidates
             if item.state == "进行中" and item.executor == session["executor"]), None
        )
        if row is None:
            raise TaskPilotError("task.not_owned", "只能完成本人当前执行的任务")
        if record.get("digest") != task.digest:
            raise TaskPilotError("task.changed", "任务描述已被修改，拒绝完成")
        _validate_claim_route(record, _route_for(routing, args.task))
        business = git.task_commit(args.task, claim_commit)
        if business is None:
            raise TaskPilotError("task.commit_missing", f"找不到 {args.task} 的关联业务提交")
        nonlocal business_commit
        business_commit = business
        return [
            Status(row.task_id, task.digest, row.executor, "已完成", row.started, now(),
                   business, args.note or "-")
            if item == row else item for item in rows
        ]

    commit = _cas_status(
        config, git, f"chore(tasks): 完成 {args.task}", finish, allow_dirty=True
    )
    if commit is None:
        raise TaskPilotError("task.contended", "完成状态同步失败，请重试", 4)
    session["claims"].pop(args.task, None)
    save_session(directory, session, expected_run_id=run_id)
    if business_commit is None:
        raise TaskPilotError("task.commit_missing", "缺少关联业务提交", 3)
    return {"result": "completed", "task": args.task, "commit": business_commit}


def fail(args: argparse.Namespace) -> dict[str, Any]:
    project = _project(args, require_active=True)
    config = project.config
    git = project.git
    directory = project.directory
    run_id = _session_run_id(project, args)
    session = require_session(directory, run_id)
    git.require_ready(allow_dirty=True)
    _require_trackable(config, git)
    _require_managed_clean(config, git)

    def mark_failed(rows: list[Status]) -> list[Status]:
        require_session(directory, run_id)
        tasks = {task.task_id: task for task in parse_tasks(config.tasks)}
        if args.task not in tasks:
            raise TaskPilotError("task.unknown", f"未知任务：{args.task}")
        task = tasks[args.task]
        candidates = _task_rows(rows, args.task)
        _validate_task_hash(task, candidates)
        row = next(
            (item for item in candidates
             if item.state == "进行中" and item.executor == session["executor"]), None
        )
        if row is None:
            raise TaskPilotError("task.not_owned", "只能标记本人当前执行的任务失败")
        return [
            Status(row.task_id, task.digest, row.executor, "失败", row.started, now(),
                   "-", args.reason or "-")
            if item == row else item for item in rows
        ]

    commit = _cas_status(
        config, git, f"chore(tasks): 失败 {args.task}", mark_failed, allow_dirty=True
    )
    if commit is None:
        raise TaskPilotError("task.contended", "失败状态同步失败，请重试", 4)
    session.get("claims", {}).pop(args.task, None)
    save_session(directory, session, expected_run_id=run_id)
    return {"result": "failed", "task": args.task}


def release(args: argparse.Namespace) -> dict[str, Any]:
    project = _project(args, require_active=True)
    config = project.config
    git = project.git
    directory = project.directory
    run_id = _session_run_id(project, args)
    session = require_session(directory, run_id)
    git.require_ready(allow_dirty=True)
    _require_trackable(config, git)
    _require_managed_clean(config, git)

    def unlock(rows: list[Status]) -> list[Status]:
        require_session(directory, run_id)
        owned = [
            row for row in rows
            if row.task_id == args.task
            and row.executor == session["executor"]
            and row.state in {"已就绪", "进行中"}
        ]
        if not owned:
            raise TaskPilotError("task.not_owned", "只能释放本人当前登记或执行的任务")
        running = next((row for row in owned if row.state == "进行中"), None)
        ready = {row for row in owned if row.state == "已就绪"}
        return [
            Status(args.task, "-", "-", "待执行") if item == running else item
            for item in rows
            if item not in ready
        ]

    commit = _cas_status(config, git, f"chore(tasks): 释放 {args.task}", unlock, allow_dirty=True)
    if commit is None:
        raise TaskPilotError("task.contended", "释放状态同步失败，请重试", 4)
    session.get("claims", {}).pop(args.task, None)
    save_session(directory, session, expected_run_id=run_id)
    return {"result": "released", "task": args.task}


def retry(args: argparse.Namespace) -> dict[str, Any]:
    project = _project(args, require_active=True)
    config = project.config
    git = project.git
    run_id = _session_run_id(project, args)
    require_session(project.directory, run_id)
    git.require_ready(allow_dirty=True)
    _require_trackable(config, git)
    _require_managed_clean(config, git)
    git.sync(config, allow_dirty=True)

    def reset(rows: list[Status]) -> list[Status]:
        require_session(project.directory, run_id)
        tasks = {task.task_id: task for task in parse_tasks(config.tasks)}
        if args.task not in tasks:
            raise TaskPilotError("task.unknown", f"未知任务：{args.task}")
        candidates = _task_rows(rows, args.task)
        _validate_task_hash(tasks[args.task], candidates)
        if not any(row.state == "失败" for row in candidates):
            raise TaskPilotError("task.not_failed", "只能重试失败任务")
        return [
            Status(row.task_id, "-", "-", "待执行") if row.task_id == args.task else row
            for row in rows
        ]

    commit = _cas_status(
        config, git, f"chore(tasks): 重试 {args.task}", reset, allow_dirty=True
    )
    if commit is None:
        raise TaskPilotError("task.contended", "重试状态同步失败，请重试", 4)
    return {"result": "retried", "task": args.task}


def wait_for_tasks(args: argparse.Namespace) -> dict[str, Any]:
    project = _project(args, require_active=True)
    config = project.config
    git = project.git
    directory = project.directory
    session = require_session(directory, getattr(args, "run_id", None))
    run_id = session.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        run_id = new_run_id()
        session["run_id"] = run_id
        save_session(directory, session)
    upstream = git.require_upstream(config)
    until_task = bool(getattr(args, "until_task", False))
    minutes_option = getattr(args, "minutes", None)
    minutes = minutes_option if minutes_option is not None else config.idle_minutes
    if until_task and minutes_option is not None:
        raise TaskPilotError("wait.options", "--until-task 不能与 --minutes 同时使用")
    if not until_task and not 1 <= minutes <= 720:
        raise TaskPilotError("wait.minutes", "minutes 必须是 1..720 的整数")
    deadline = None if until_task else time.monotonic() + minutes * 60
    registry = RuntimeRegistry(directory, run_id, session_path=directory / "session.json")
    if not registry.register():
        raise TaskPilotError("runner.active", "另一等待进程已注册，拒绝重复运行", 4)
    heartbeat_stop = threading.Event()

    def heartbeat() -> None:
        while not heartbeat_stop.wait(5):
            if not registry.heartbeat("active"):
                return

    heartbeat_thread = threading.Thread(target=heartbeat, name="taskpilot-heartbeat", daemon=True)
    heartbeat_thread.start()

    def local_stop_result() -> dict[str, Any] | None:
        request = read_stop_request(directory, run_id)
        if request is None:
            return None
        aborted = request["mode"] == "abort"
        acknowledge_stop(directory, request, result="aborted" if aborted else "stopped")
        return {
            "result": "aborted" if aborted else "stopped",
            "stop_mode": request["mode"],
            "stop_request_id": request["request_id"],
        }

    try:
        while True:
            require_session(directory, run_id)
            stopped = local_stop_result()
            if stopped is not None:
                return stopped
            registry.heartbeat("polling")
            _require_managed_clean(config, git)
            git.run("fetch", config.remote, timeout=config.git_timeout_seconds)
            stopped = local_stop_result()
            if stopped is not None:
                return stopped
            signal = git.stop_signal(upstream)
            if signal != "run":
                return _signal_result(signal)
            git.pull(allow_dirty=True, timeout=config.git_timeout_seconds)
            stopped = local_stop_result()
            if stopped is not None:
                return stopped
            tasks = parse_tasks(config.tasks)
            rows = _rows_for(tasks, parse_status(config.status))
            routing = _routing_for_session(config, tasks, session)
            pending, routing_info = _eligible_task(tasks, rows, routing, current_time())
            if until_task and pending is not None:
                registry.heartbeat("claiming")
                result = _idle_result(tasks, rows, **routing_info)
                result["result"] = "ready"
                result["next_task"] = pending.task_id
                return result
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                return _idle_result(tasks, rows, minutes=minutes)
            delay = min(config.poll_seconds, routing_info.get("next_retry_after", config.poll_seconds))
            if remaining is not None:
                delay = min(delay, remaining)
            registry.heartbeat("sleeping")
            sleep_until = time.monotonic() + max(0, delay)
            while True:
                require_session(directory, run_id)
                stopped = local_stop_result()
                if stopped is not None:
                    return stopped
                remaining_sleep = sleep_until - time.monotonic()
                if remaining_sleep <= 0:
                    break
                time.sleep(min(LOCAL_STOP_INTERVAL, remaining_sleep))
    finally:
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=2)
        registry.unregister()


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
    for name in (
        "init", "status", "activate", "deactivate", "cleanup", "stop", "abort", "resume", "claim",
        "complete", "fail", "release", "retry", "wait",
    ):
        command = sub.add_parser(name)
        command.add_argument("--repo", help="Git 仓库根；默认当前目录")
        command.add_argument("--run-id", help="限定只能操作指定 TaskPilot 运行会话")
        if name == "cleanup":
            command.add_argument("--dry-run", action="store_true")
            command.add_argument(
                "--recover-stale", action="store_true",
                help="配置已删除且旧会话无任务、无现场时，清理失效的活动会话",
            )
        if name == "status":
            command.add_argument("--bar", action="store_true", help="只输出一行运行状态栏")
        if name == "stop":
            command.add_argument("--force", action="store_true", help="强制终止已注册的 TaskPilot wait 进程")
        if name == "init":
            command.add_argument("--tasks", default=DEFAULT_TASKS)
            command.add_argument("--status", default=DEFAULT_STATUS)
            command.add_argument("--commit", action="store_true", help="创建后自动提交并推送初始文件")
        if name in ("complete", "fail", "release", "retry"):
            command.add_argument("task", metavar="TASK")
        if name == "complete":
            command.add_argument("--note")
        if name == "fail":
            command.add_argument("--reason", required=True)
        if name == "wait":
            command.add_argument("--minutes", type=int, help="最多等待分钟数；省略时使用 loop.idle_minutes")
            command.add_argument(
                "--until-task",
                action="store_true",
                help="持续轮询远端，直到出现可执行任务或收到停止信号",
            )
    hook = sub.add_parser("hook")
    hook.add_argument("action", choices=("post-commit",))
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    handlers = {
        "init": init_project, "status": status_project, "activate": activate,
        "deactivate": deactivate, "cleanup": cleanup_project,
        "stop": stop_project, "abort": abort_project, "resume": resume_project,
        "claim": claim, "complete": complete,
        "fail": fail, "release": release, "retry": retry, "wait": wait_for_tasks,
    }
    try:
        if args.command == "hook":
            return run_hook()
        output = handlers[args.command](args)
        if args.command == "status" and getattr(args, "bar", False):
            print(format_status_bar(output))
        else:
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
