"""TaskPilot core contracts and temporary-remote integration tests.

Author: TaskPilot contributors
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "scripts" / "task_runner.py"
OLD_CONFIG_NAME = ".taskpilot.toml"
SPEC = importlib.util.spec_from_file_location("taskpilot_core", CORE)
assert SPEC is not None and SPEC.loader is not None
core = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = core
SPEC.loader.exec_module(core)


def create_symlink(link: Path, target: Path, target_is_directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows 未启用创建符号链接所需的权限")
        raise


def git(repo: Path, *args: str, check: bool = True) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=check, capture_output=True,
        text=True, encoding="utf-8",
    ).stdout.strip()


def commit(repo: Path, message: str, trailer: str | None = None) -> str:
    git(repo, "add", "-A")
    command = ["git", "-C", str(repo), "commit", "-m", message]
    if trailer:
        command += ["-m", trailer]
    subprocess.run(command, check=True, capture_output=True, text=True)
    return git(repo, "rev-parse", "--short", "HEAD")


def args(repo: Path, command: str, **values: object) -> argparse.Namespace:
    base: dict[str, object] = {"repo": str(repo), "tasks": "docs/tasks/tasks.md", "status": "docs/tasks/status.md"}
    base.update(values)
    return argparse.Namespace(command=command, **base)


def controllable_clock(monkeypatch) -> list[float]:
    current = [0.0]
    monkeypatch.setattr(core.time, "monotonic", lambda: current[0])
    monkeypatch.setattr(core.time, "sleep", lambda seconds: current.__setitem__(0, current[0] + seconds))
    return current


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    bare = tmp_path / "remote.git"
    bare.mkdir()
    git(bare, "init", "--bare")
    git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init", "-b", "main")
    git(seed, "config", "user.name", "TaskPilot Test")
    git(seed, "config", "user.email", "taskpilot@example.invalid")
    core.init_project(args(seed, "init"))
    set_isolation(seed, "in-place")
    (seed / "docs/tasks/tasks.md").write_text(
        "# tasks\nTASK-0001 | 第一个任务\nTASK-0002 | 第二个任务\n", encoding="utf-8"
    )
    commit(seed, "test: initialize queue")
    git(seed, "remote", "add", "origin", str(bare))
    git(seed, "push", "-u", "origin", "main")
    return bare


def clone(remote: Path, name: str, tmp_path: Path) -> Path:
    target = tmp_path / name
    subprocess.run(["git", "clone", str(remote), str(target)], check=True, capture_output=True)
    git(target, "config", "user.name", "TaskPilot Test")
    git(target, "config", "user.email", "taskpilot@example.invalid")
    return target


def activate(repo: Path) -> None:
    assert core.activate(args(repo, "activate"))["result"] == "active"


def set_isolation(repo: Path, mode: str) -> None:
    path = repo / core.DEFAULT_CONFIG
    lines = [line for line in path.read_text(encoding="utf-8").splitlines()
             if not line.startswith("isolation =")]
    lines.insert(lines.index('remote = "origin"') + 1, f'isolation = "{mode}"')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def delete_taskpilot_and_sync(repo: Path, workspace: Path) -> None:
    git(repo, "rm", "-r", "--", "taskpilot", "docs/tasks")
    commit(repo, "test: user removes taskpilot workspace")
    git(repo, "push")
    git(workspace, "pull", "--ff-only")


def status_rows(repo: Path) -> list[Any]:
    return core.parse_status(repo / "docs/tasks/status.md")


def idle_queue_with_one_completed_task(remote: Path, tmp_path: Path) -> tuple[Path, Path]:
    repo = clone(remote, "worker", tmp_path)
    writer = clone(remote, "writer", tmp_path)
    tasks = writer / "docs/tasks/tasks.md"
    tasks.write_text("# tasks\nTASK-0001 | 第一个任务\n", encoding="utf-8")
    commit(writer, "test: keep one initial task")
    git(writer, "push")
    git(repo, "pull", "--rebase")
    activate(repo)
    assert core.claim(args(repo, "claim"))["task"] == "TASK-0001"
    (repo / "result.txt").write_text("done\n", encoding="utf-8")
    commit(repo, "feat: complete initial task", "Taskpilot-Task: TASK-0001")
    core.complete(args(repo, "complete", task="TASK-0001", note="验证通过"))
    assert core.claim(args(repo, "claim"))["result"] == "idle"
    return repo, writer


class TestFormats:
    def test_task_and_status_round_trip(self, tmp_path: Path) -> None:
        tasks = tmp_path / "tasks.md"
        tasks.write_text("# comment\nTASK-0001 | 做一件事\n", encoding="utf-8")
        parsed = core.parse_tasks(tasks)
        assert parsed[0].digest == core.hashlib.sha256("做一件事".encode()).hexdigest()
        digest = parsed[0].digest
        rows = [core.Status("TASK-0001", digest, "agent@host:id", "已完成", core.now(),
                            core.now(), "abc1234", "通过")]
        output = tmp_path / "status.md"
        output.write_text(core.render_status(rows), encoding="utf-8")
        assert core.parse_status(output) == rows
        assert "| --- |" in output.read_text(encoding="utf-8")
        assert core.datetime.fromisoformat(rows[0].started).tzinfo is not None

    def test_markdown_task_table_and_quoted_examples(self, tmp_path: Path) -> None:
        tasks = tmp_path / "tasks.md"
        tasks.write_text(
            "# 任务队列\n\n"
            "> 示例：\n>\n"
            "> | 任务ID | 任务描述 |\n> | --- | --- |\n"
            "> | TASK-9999 | 示例不会执行 |\n\n"
            "| 任务ID | 任务描述 |\n| --- | --- |\n"
            "| TASK-0001 | 做一件事 |\n",
            encoding="utf-8",
        )

        parsed = core.parse_tasks(tasks)

        assert [(task.task_id, task.description) for task in parsed] == [("TASK-0001", "做一件事")]

    def test_task_reference_reads_detail_file(self, tmp_path: Path) -> None:
        detail = tmp_path / "tasks" / "TASK-0001.md"
        detail.parent.mkdir()
        detail.write_text("# 复杂任务\n\n请先阅读设计文档，再实施改动。\n", encoding="utf-8")
        tasks = tmp_path / "tasks.md"
        tasks.write_text("| TASK-0001 | @tasks/TASK-0001.md |\n", encoding="utf-8")

        parsed = core.parse_tasks(tasks)

        assert parsed[0].description == "# 复杂任务\n\n请先阅读设计文档，再实施改动。"
        assert parsed[0].digest == core.hashlib.sha256(parsed[0].description.encode()).hexdigest()

    @pytest.mark.parametrize("reference", ["@../outside.md", "@/outside.md", "@"])
    def test_task_reference_rejects_unsafe_paths(self, tmp_path: Path, reference: str) -> None:
        tasks = tmp_path / "tasks.md"
        tasks.write_text(f"TASK-0001 | {reference}\n", encoding="utf-8")
        with pytest.raises(core.TaskPilotError, match="任务说明引用"):
            core.parse_tasks(tasks)

    @pytest.mark.parametrize("content", [None, ""])
    def test_task_reference_requires_nonempty_file(self, tmp_path: Path, content: str | None) -> None:
        tasks = tmp_path / "tasks.md"
        tasks.write_text("TASK-0001 | @tasks/TASK-0001.md\n", encoding="utf-8")
        if content is not None:
            detail = tmp_path / "tasks" / "TASK-0001.md"
            detail.parent.mkdir()
            detail.write_text(content, encoding="utf-8")
        with pytest.raises(core.TaskPilotError, match="任务说明文件"):
            core.parse_tasks(tasks)

    @pytest.mark.parametrize("text", ["TASK-1 | bad\n", "TASK-0001 | a | b\n", "TASK-0001 |\n"])
    def test_invalid_task_lines(self, tmp_path: Path, text: str) -> None:
        path = tmp_path / "tasks.md"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(core.TaskPilotError, match="格式"):
            core.parse_tasks(path)

    def test_status_supports_candidates_and_legacy_rows(self, tmp_path: Path) -> None:
        status = tmp_path / "status.md"
        digest = "a" * 64
        status.write_text(
            "TASK-0001 | 待执行 | - | - | - | - | -\n"
            f"TASK-0002 | {digest} | agent@host:a | 已就绪 | - | - | - | -\n"
            f"TASK-0002 | {digest} | agent@host:b | 已就绪 | - | - | - | -\n",
            encoding="utf-8",
        )
        rows = core.parse_status(status)
        assert [row.state for row in rows] == ["待执行", "已就绪", "已就绪"]
        assert core.parse_status(tmp_path / "missing.md") == []

    def test_legacy_running_and_completed_timestamps(self, tmp_path: Path) -> None:
        status = tmp_path / "status.md"
        status.write_text(
            core.LEGACY_STATUS_HEADER + "\n"
            "TASK-0001 | 执行中 | 2026-11-27 10:00:00 +08:00 | - | - | agent@host:a | -\n"
            "TASK-0002 | 已完成 | 2026-11-27 10:00:00 +08:00 | "
            "2026-11-27 11:00:00 +08:00 | abc1234 | agent@host:a | 通过\n",
            encoding="utf-8",
        )
        rows = core.parse_status(status)
        assert rows[0].state == "进行中" and rows[0].executor == "agent@host:a"
        assert rows[1].state == "已完成" and rows[1].commit == "abc1234"
        assert rows[1].note == "通过"

    @pytest.mark.parametrize(
        "text",
        [
            f"TASK-0001 | {'a' * 64} | agent@host:a | 已就绪 | - | - | - | -\n" * 2,
            f"TASK-0001 | {'a' * 64} | agent@host:a | 进行中 | - | - | - | -\n"
            f"TASK-0001 | {'a' * 64} | agent@host:b | 进行中 | - | - | - | -\n",
            "TASK-0001 | bad | agent@host:a | 已就绪 | - | - | - | -\n",
            "TASK-0001 | - | agent@host:a | 已就绪 | - | - | - | -\n",
        ],
    )
    def test_invalid_candidate_status(self, tmp_path: Path, text: str) -> None:
        path = tmp_path / "status.md"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(core.TaskPilotError):
            core.parse_status(path)

    def test_duplicate_ids_and_invalid_state(self, tmp_path: Path) -> None:
        tasks = tmp_path / "tasks.md"
        tasks.write_text("TASK-0001 | a\nTASK-0001 | b\n", encoding="utf-8")
        with pytest.raises(core.TaskPilotError, match="重复"):
            core.parse_tasks(tasks)
        status = tmp_path / "status.md"
        status.write_text("TASK-0001 | 完成 | - | - | - | - | -\n", encoding="utf-8")
        with pytest.raises(core.TaskPilotError, match="状态"):
            core.parse_status(status)

    def test_config_rejects_escape_and_relaxed_policy(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        template = (ROOT / "templates" / "taskpilot.toml").read_text(encoding="utf-8")
        config_path = tmp_path / core.DEFAULT_CONFIG
        config_path.parent.mkdir()
        config_path.write_text(
            template.replace('"taskpilot/tasks.md"', '"../outside.md"'), encoding="utf-8"
        )
        with pytest.raises(core.TaskPilotError, match="仓库内"):
            core.Config.load(tmp_path)
        config_path.write_text(
            template.replace("require_clean_worktree = true", "require_clean_worktree = false"),
            encoding="utf-8",
        )
        with pytest.raises(core.TaskPilotError, match="true"):
            core.Config.load(tmp_path)

    def test_init_seeds_greeting_task(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        core.init_project(args(
            tmp_path, "init", tasks=core.DEFAULT_TASKS, status=core.DEFAULT_STATUS
        ))

        tasks = core.parse_tasks(tmp_path / "taskpilot/tasks.md")
        detail = tmp_path / "taskpilot/tasks/TASK-0001.md"

        assert detail.is_file()
        assert "@tasks/TASK-0001.md" in (tmp_path / "taskpilot/tasks.md").read_text(encoding="utf-8")
        assert [(task.task_id, task.description) for task in tasks] == [
            ("TASK-0001", detail.read_text(encoding="utf-8").strip())
        ]
        assert (tmp_path / core.DEFAULT_CONFIG).is_file()
        assert core.Config.load(tmp_path).isolation == "worktree"
        assert not (tmp_path / OLD_CONFIG_NAME).exists()
        assert "本目录只供 **TaskPilot Agent任务精灵** 使用" in (tmp_path / "taskpilot/README.md").read_text(encoding="utf-8")
        assert "AI 工具必读" in (tmp_path / "taskpilot/AGENTS.md").read_text(encoding="utf-8")

    def test_legacy_root_config_is_not_supported(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        template = (ROOT / "templates" / "taskpilot.toml").read_text(encoding="utf-8")
        (tmp_path / OLD_CONFIG_NAME).write_text(template, encoding="utf-8")

        with pytest.raises(core.TaskPilotError, match="缺少配置") as error:
            core.Config.load(tmp_path)

        assert error.value.code == "config.missing"
        assert core.DEFAULT_CONFIG in str(error.value)

    def test_custom_root_paths_preserve_project_instructions(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        readme = tmp_path / "README.md"
        agents = tmp_path / "AGENTS.md"
        readme.write_text("project readme", encoding="utf-8")
        agents.write_text("project agents", encoding="utf-8")

        core.init_project(args(tmp_path, "init", tasks="tasks.md", status="status.md"))

        assert (tmp_path / core.DEFAULT_CONFIG).is_file()
        assert not (tmp_path / OLD_CONFIG_NAME).exists()
        assert (tmp_path / "tasks.md").is_file()
        assert readme.read_text(encoding="utf-8") == "project readme"
        assert agents.read_text(encoding="utf-8") == "project agents"
        (tmp_path / ".gitignore").write_text("README.md\nAGENTS.md\n", encoding="utf-8")
        config = core.Config.load(tmp_path)
        assert config.config_path == tmp_path / core.DEFAULT_CONFIG
        core._require_trackable(config, core.Git(tmp_path))

    def test_init_refuses_overwrite(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        core.init_project(args(tmp_path, "init"))
        with pytest.raises(core.TaskPilotError, match="拒绝覆盖"):
            core.init_project(args(tmp_path, "init"))

    def test_init_refuses_symlinked_config(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        target = tmp_path / "external-config"
        target.write_text("keep", encoding="utf-8")
        config_path = tmp_path / core.DEFAULT_CONFIG
        config_path.parent.mkdir()
        create_symlink(config_path, target)

        with pytest.raises(core.TaskPilotError, match="拒绝覆盖"):
            core.init_project(args(
                tmp_path, "init", tasks=core.DEFAULT_TASKS, status=core.DEFAULT_STATUS
            ))

        assert target.read_text(encoding="utf-8") == "keep"

    def test_default_paths_are_trackable_and_ignored_paths_are_rejected(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        core.init_project(args(tmp_path, "init", tasks=core.DEFAULT_TASKS, status=core.DEFAULT_STATUS))
        assert (tmp_path / core.DEFAULT_CONFIG).is_file()
        assert (tmp_path / "taskpilot/tasks.md").is_file()
        assert (tmp_path / "taskpilot/status.md").is_file()
        assert (tmp_path / "taskpilot/README.md").is_file()
        assert (tmp_path / "taskpilot/AGENTS.md").is_file()
        custom_repo = tmp_path / "custom-repo"
        custom_repo.mkdir()
        git(custom_repo, "init")
        ignored = custom_repo / "ignored"
        ignored.mkdir()
        git(custom_repo, "config", "core.excludesFile", str(custom_repo / ".gitignore"))
        (custom_repo / ".gitignore").write_text("ignored/\n", encoding="utf-8")
        with pytest.raises(core.TaskPilotError, match="忽略"):
            core.init_project(args(
                custom_repo, "init", tasks="ignored/tasks.md", status="ignored/status.md"
            ))

    def test_referenced_task_detail_must_not_be_ignored(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        core.init_project(args(
            tmp_path, "init", tasks=core.DEFAULT_TASKS, status=core.DEFAULT_STATUS
        ))
        (tmp_path / ".gitignore").write_text("taskpilot/tasks/\n", encoding="utf-8")

        with pytest.raises(core.TaskPilotError, match="忽略"):
            core._require_trackable(core.Config.load(tmp_path), core.Git(tmp_path))

    def test_workspace_instructions_must_not_be_ignored(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        core.init_project(args(
            tmp_path, "init", tasks=core.DEFAULT_TASKS, status=core.DEFAULT_STATUS
        ))
        (tmp_path / ".gitignore").write_text("taskpilot/README.md\n", encoding="utf-8")

        with pytest.raises(core.TaskPilotError, match="忽略"):
            core._require_trackable(core.Config.load(tmp_path), core.Git(tmp_path))

    def test_init_commit_flag_is_parsed(self) -> None:
        assert core.parser().parse_args(["init", "--commit"]).commit is True

    def test_cleanup_dry_run_flag_is_parsed(self) -> None:
        assert core.parser().parse_args(["cleanup", "--dry-run"]).dry_run is True

    def test_status_bar_flag_is_parsed(self) -> None:
        assert core.parser().parse_args(["status", "--bar"]).bar is True

    def test_cleanup_recover_stale_flag_is_parsed(self) -> None:
        assert core.parser().parse_args(["cleanup", "--recover-stale"]).recover_stale is True

    def test_run_id_flag_is_parsed(self) -> None:
        parsed = core.parser().parse_args(["wait", "--run-id", "run-1", "--until-task"])
        assert parsed.run_id == "run-1"

    def test_stop_force_flag_is_parsed(self) -> None:
        assert core.parser().parse_args(["stop", "--force"]).force is True

    def test_abort_command_is_parsed(self) -> None:
        assert core.parser().parse_args(["abort"]).command == "abort"

    def test_fail_requires_reason(self) -> None:
        with pytest.raises(SystemExit):
            core.parser().parse_args(["fail", "TASK-0001"])


class TestGitTimeouts:
    @pytest.mark.parametrize("value", [0, 4, 601, True, "30"])
    def test_config_rejects_invalid_git_timeout(self, tmp_path: Path, value: object) -> None:
        git(tmp_path, "init")
        template = (ROOT / "templates" / "taskpilot.toml").read_text(encoding="utf-8")
        config_path = tmp_path / core.DEFAULT_CONFIG
        config_path.parent.mkdir()
        config_path.write_text(
            template.replace("timeout_seconds = 30", f"timeout_seconds = {json.dumps(value)}"),
            encoding="utf-8",
        )

        with pytest.raises(core.TaskPilotError, match="timeout_seconds") as caught:
            core.Config.load(tmp_path)

        assert caught.value.code == "config.git_timeout"

    def test_git_timeout_has_stable_error(self, tmp_path: Path, monkeypatch) -> None:
        def timeout(*_args: object, **_kwargs: object) -> None:
            raise subprocess.TimeoutExpired("git", 0.01)

        monkeypatch.setattr(core.subprocess, "run", timeout)

        with pytest.raises(core.TaskPilotError, match="Git 操作超时") as caught:
            core.Git(tmp_path).run("fetch", "origin", timeout=0.01)

        assert caught.value.code == "git.timeout"
        assert caught.value.exit_code == 3

    def test_sync_forwards_timeout(self, tmp_path: Path, monkeypatch) -> None:
        git(tmp_path, "init")
        core.init_project(args(tmp_path, "init"))
        calls: list[tuple[str, float | None]] = []

        def record(self: Any, *command: str, **kwargs: object) -> str:
            timeout = kwargs.get("timeout")
            numeric_timeout = float(timeout) if isinstance(timeout, int | float) else None
            calls.append((command[0], numeric_timeout))
            return "origin/main" if command[0] == "rev-parse" else ""

        monkeypatch.setattr(core.Git, "run", record)
        core.Git(tmp_path).sync(core.Config.load(tmp_path), timeout=12)

        assert ("fetch", 12) in calls
        assert ("pull", 12) in calls


class TestCleanup:
    def test_cleanup_removes_inactive_managed_runtime_only(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        session = core.load_session(directory)
        session["active"] = False
        core.save_session(directory, session)
        temporary = directory / "state-index-stale"
        temporary.write_text("stale", encoding="utf-8")
        request = core.request_stop(directory, "run-old", "stop")
        core.acknowledge_stop(directory, request)
        unknown = directory / "keep.txt"
        unknown.write_text("keep", encoding="utf-8")

        preview = core.cleanup_project(args(repo, "cleanup", dry_run=True))

        assert preview["result"] == "dry-run"
        assert (repo / ".git/hooks/post-commit").exists()
        assert (directory / "runner.lock").exists()
        result = core.cleanup_project(args(repo, "cleanup", dry_run=False))
        assert result["result"] == "cleaned"
        assert not (repo / ".git/hooks/post-commit").exists()
        assert not (directory / "hook.sha256").exists()
        assert not (directory / "runner.lock").exists()
        assert not (directory / "session.json").exists()
        assert not (directory / "control.json").exists()
        assert not (directory / "control-ack.json").exists()
        assert not (directory / "runtime.json").exists()
        assert not temporary.exists()
        assert unknown.read_text(encoding="utf-8") == "keep"
        assert (repo / "docs/tasks/tasks.md").is_file()

    @pytest.mark.parametrize("keep_lock", [True, False])
    def test_cleanup_preserves_active_session(
        self, remote: Path, tmp_path: Path, keep_lock: bool
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        if not keep_lock:
            (directory / "runner.lock").unlink()

        result = core.cleanup_project(args(repo, "cleanup", dry_run=False))

        assert result == {"result": "preserved", "reason": "session.active"}
        assert (repo / ".git/hooks/post-commit").is_file()
        assert (directory / "runner.lock").is_file() == keep_lock
        assert (directory / "session.json").is_file()

    @pytest.mark.parametrize("keep_lock", [True, False])
    def test_cleanup_preserves_unknown_session(
        self, remote: Path, tmp_path: Path, keep_lock: bool
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        (directory / "session.json").write_text("{broken", encoding="utf-8")
        if not keep_lock:
            (directory / "runner.lock").unlink()

        result = core.cleanup_project(args(repo, "cleanup", dry_run=False))

        assert result == {"result": "preserved", "reason": "session.unknown"}
        assert (repo / ".git/hooks/post-commit").is_file()
        assert (directory / "runner.lock").is_file() == keep_lock

    def test_cleanup_preserves_symlinked_hook(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        outside = tmp_path / "outside-hook"
        outside.write_text("keep", encoding="utf-8")
        hook = tmp_path / ".git/hooks/post-commit"
        create_symlink(hook, outside)

        result = core.cleanup_project(args(tmp_path, "cleanup", dry_run=False))

        assert result == {"result": "preserved", "reason": "runtime.symlink"}
        assert hook.is_symlink() and outside.read_text(encoding="utf-8") == "keep"

    def test_cleanup_preserves_modified_hook(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        session = core.load_session(directory)
        session["active"] = False
        core.save_session(directory, session)
        hook = repo / ".git/hooks/post-commit"
        hook.write_text(hook.read_text(encoding="utf-8") + "# manual\n", encoding="utf-8")

        result = core.cleanup_project(args(repo, "cleanup", dry_run=False))

        assert result == {"result": "preserved", "reason": "hook.modified"}
        assert "# manual" in hook.read_text(encoding="utf-8")
        assert (directory / "runner.lock").is_file()

    def test_cleanup_preserves_symlinked_runtime(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        outside = tmp_path / "outside"
        outside.mkdir()
        marker = outside / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        create_symlink(tmp_path / ".git/taskpilot", outside, target_is_directory=True)

        result = core.cleanup_project(args(tmp_path, "cleanup", dry_run=False))

        assert result == {"result": "preserved", "reason": "runtime.symlink"}
        assert marker.read_text(encoding="utf-8") == "keep"

    def test_cleanup_preserves_symlinked_hooks_directory(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        hooks = tmp_path / ".git/hooks"
        outside = tmp_path / "outside-hooks"
        hooks.rename(outside)
        create_symlink(hooks, outside, target_is_directory=True)
        hook = outside / "post-commit"
        hook.write_text("keep", encoding="utf-8")

        result = core.cleanup_project(args(tmp_path, "cleanup", dry_run=False))

        assert result == {"result": "preserved", "reason": "runtime.symlink"}
        assert hooks.is_symlink() and hook.read_text(encoding="utf-8") == "keep"

    def test_cleanup_preserves_symlinked_git_directory(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        git_dir = tmp_path / "outside-git"
        (tmp_path / ".git").rename(git_dir)
        create_symlink(tmp_path / ".git", git_dir, target_is_directory=True)
        hook = git_dir / "hooks/post-commit"
        hook.write_text("keep", encoding="utf-8")

        result = core.cleanup_project(args(tmp_path, "cleanup", dry_run=False))

        assert result == {"result": "preserved", "reason": "runtime.symlink"}
        assert (tmp_path / ".git").is_symlink()
        assert hook.read_text(encoding="utf-8") == "keep"

    def test_cleanup_is_idempotent_when_absent(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        assert core.cleanup_project(args(tmp_path, "cleanup", dry_run=False))["result"] == "not-found"


class TestLifecycle:
    def test_missing_isolation_keeps_legacy_in_place_mode(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        core.init_project(args(tmp_path, "init"))
        path = tmp_path / core.DEFAULT_CONFIG
        lines = [line for line in path.read_text(encoding="utf-8").splitlines()
                 if not line.startswith("isolation =")]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        assert core.Config.load(tmp_path).isolation == "in-place"

    def test_init_commit_skips_user_hooks_and_allows_activate(self, tmp_path: Path) -> None:
        bare = tmp_path / "remote.git"
        bare.mkdir()
        git(bare, "init", "--bare")
        git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
        seed = tmp_path / "seed"
        seed.mkdir()
        git(seed, "init", "-b", "main")
        git(seed, "config", "user.name", "TaskPilot Test")
        git(seed, "config", "user.email", "taskpilot@example.invalid")
        (seed / "README.md").write_text("seed\n", encoding="utf-8")
        commit(seed, "test: seed")
        git(seed, "remote", "add", "origin", str(bare))
        git(seed, "push", "-u", "origin", "main")
        repo = clone(bare, "worker", tmp_path)
        marker = tmp_path / "user-hook-ran"
        for name in ("post-commit", "pre-push"):
            hook = repo / f".git/hooks/{name}"
            hook.write_text(
                f"#!/bin/sh\nprintf '{name}\\n' >> '{marker.as_posix()}'\nexit 0\n",
                encoding="utf-8",
            )
            hook.chmod(0o755)

        result = core.init_project(args(repo, "init", commit=True))

        assert not marker.exists()
        assert result["committed"] == "true" and result["pushed"] == "true"
        assert (repo / core.DEFAULT_CONFIG).is_file()
        assert not (repo / OLD_CONFIG_NAME).exists()
        assert (repo / "docs/tasks/tasks.md").is_file()
        assert (repo / "docs/tasks/tasks/TASK-0001.md").is_file()
        assert (repo / "docs/tasks/agents.toml").is_file()
        assert (repo / "docs/tasks/routing.toml").is_file()
        assert (repo / "docs/tasks/README.md").is_file()
        assert (repo / "docs/tasks/AGENTS.md").is_file()
        assert git(repo, "status", "--porcelain") == ""
        assert git(repo, "rev-parse", "HEAD") == git(bare, "rev-parse", "main")
        assert "初始化 Agent任务精灵" in git(repo, "show", "-s", "--format=%B", "HEAD")
        assert core.activate(args(repo, "activate"))["result"] == "active"

    @pytest.mark.parametrize("state", ["untracked", "staged", "modified"])
    def test_init_commit_preserves_unrelated_dirty_worktree(
        self, tmp_path: Path, state: str
    ) -> None:
        bare = tmp_path / "remote.git"
        bare.mkdir()
        git(bare, "init", "--bare")
        git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
        seed = tmp_path / "seed"
        seed.mkdir()
        git(seed, "init", "-b", "main")
        git(seed, "config", "user.name", "TaskPilot Test")
        git(seed, "config", "user.email", "taskpilot@example.invalid")
        (seed / "README.md").write_text("seed\n", encoding="utf-8")
        commit(seed, "test: seed")
        git(seed, "remote", "add", "origin", str(bare))
        git(seed, "push", "-u", "origin", "main")
        repo = clone(bare, "worker", tmp_path)
        dirty = repo / ("README.md" if state == "modified" else "dirty.txt")
        dirty.write_text("keep\n", encoding="utf-8")
        if state == "staged":
            git(repo, "add", "dirty.txt")

        result = core.init_project(args(repo, "init", commit=True))

        assert result["committed"] == "true" and result["pushed"] == "true"
        assert dirty.read_text(encoding="utf-8") == "keep\n"
        if state == "modified":
            assert git(repo, "show", "HEAD:README.md") == "seed"
            assert git(repo, "status", "--porcelain") == "M README.md"
        else:
            assert git(repo, "show", "HEAD:dirty.txt", check=False) == ""
            if state == "staged":
                assert git(repo, "show", ":dirty.txt") == "keep"
                assert git(repo, "status", "--porcelain") == "A  dirty.txt"
            else:
                assert git(repo, "status", "--porcelain") == "?? dirty.txt"
        assert git(repo, "rev-parse", "HEAD") == git(bare, "rev-parse", "main")

    def test_init_commit_requires_origin_upstream(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        git(repo, "init", "-b", "main")
        git(repo, "config", "user.name", "TaskPilot Test")
        git(repo, "config", "user.email", "taskpilot@example.invalid")
        (repo / "README.md").write_text("seed\n", encoding="utf-8")
        commit(repo, "test: seed")
        with pytest.raises(core.TaskPilotError, match="origin"):
            core.init_project(args(repo, "init", commit=True))
        assert not (repo / OLD_CONFIG_NAME).exists()

    def test_init_commit_preserves_existing_user_post_commit_hook(self, tmp_path: Path) -> None:
        bare = tmp_path / "remote.git"
        bare.mkdir()
        git(bare, "init", "--bare")
        git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
        seed = tmp_path / "seed"
        seed.mkdir()
        git(seed, "init", "-b", "main")
        git(seed, "config", "user.name", "TaskPilot Test")
        git(seed, "config", "user.email", "taskpilot@example.invalid")
        (seed / "README.md").write_text("seed\n", encoding="utf-8")
        commit(seed, "test: seed")
        git(seed, "remote", "add", "origin", str(bare))
        git(seed, "push", "-u", "origin", "main")
        repo = clone(bare, "worker", tmp_path)
        hook = repo / ".git/hooks/post-commit"
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)

        result = core.init_project(args(repo, "init", commit=True))

        assert result["pushed"] == "true"
        assert hook.read_text(encoding="utf-8") == "#!/bin/sh\nexit 1\n"
        assert not (repo / OLD_CONFIG_NAME).exists()

    def test_init_commit_rejects_unpushed_local_commits(self, tmp_path: Path) -> None:
        bare = tmp_path / "remote.git"
        bare.mkdir()
        git(bare, "init", "--bare")
        git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
        seed = tmp_path / "seed"
        seed.mkdir()
        git(seed, "init", "-b", "main")
        git(seed, "config", "user.name", "TaskPilot Test")
        git(seed, "config", "user.email", "taskpilot@example.invalid")
        (seed / "README.md").write_text("seed\n", encoding="utf-8")
        commit(seed, "test: seed")
        git(seed, "remote", "add", "origin", str(bare))
        git(seed, "push", "-u", "origin", "main")
        repo = clone(bare, "worker", tmp_path)
        (repo / "local.txt").write_text("local\n", encoding="utf-8")
        commit(repo, "feat: local only")

        with pytest.raises(core.TaskPilotError, match="尚未推送"):
            core.init_project(args(repo, "init", commit=True))
        assert not (repo / OLD_CONFIG_NAME).exists()
        assert git(bare, "rev-parse", "main") != git(repo, "rev-parse", "HEAD")

    @pytest.mark.parametrize("failed_command", ["add", "commit"])
    def test_init_commit_failure_cleans_unchanged_templates(
        self, remote: Path, tmp_path: Path, monkeypatch, failed_command: str
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        for name in (
            core.DEFAULT_CONFIG, "docs/tasks/tasks.md", "docs/tasks/status.md",
            "docs/tasks/agents.toml", "docs/tasks/routing.toml",
            "docs/tasks/tasks/TASK-0001.md", "docs/tasks/README.md", "docs/tasks/AGENTS.md",
        ):
            (repo / name).unlink()
        commit(repo, "test: remove taskpilot config")
        git(repo, "push")
        original = core.Git.run

        def fail_command(git_instance: Any, *command: str, **kwargs: object) -> str:
            if command and command[0] == failed_command:
                raise core.TaskPilotError("git.command", "injected failure", 3)
            return original(git_instance, *command, **kwargs)

        monkeypatch.setattr(core.Git, "run", fail_command)
        with pytest.raises(core.TaskPilotError, match="初始化提交失败"):
            core.init_project(args(repo, "init", commit=True))
        assert git(repo, "status", "--porcelain") == ""
        assert not (repo / OLD_CONFIG_NAME).exists()
        assert not (repo / "docs/tasks/agents.toml").exists()
        assert not (repo / "docs/tasks/tasks/TASK-0001.md").exists()

    def test_init_push_failure_preserves_local_commit_with_recovery_hint(
        self, remote: Path, tmp_path: Path, monkeypatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        for name in (
            core.DEFAULT_CONFIG, "docs/tasks/tasks.md", "docs/tasks/status.md",
            "docs/tasks/agents.toml", "docs/tasks/routing.toml",
            "docs/tasks/tasks/TASK-0001.md", "docs/tasks/README.md", "docs/tasks/AGENTS.md",
        ):
            (repo / name).unlink()
        commit(repo, "test: remove taskpilot config")
        git(repo, "push")

        def fail_push(git_instance: Any, *command: str, **kwargs: object) -> str:
            if command and command[0] == "push":
                raise core.TaskPilotError("git.command", "injected push failure", 3)
            return original(git_instance, *command, **kwargs)

        original = core.Git.run
        monkeypatch.setattr(core.Git, "run", fail_push)
        with pytest.raises(core.TaskPilotError, match="已提交.*未推送") as caught:
            core.init_project(args(repo, "init", commit=True))
        assert "git push origin HEAD:refs/heads/main" in str(caught.value)
        assert git(repo, "status", "--porcelain") == ""
        assert "初始化 Agent任务精灵" in git(repo, "show", "-s", "--format=%B", "HEAD")
        assert git(repo, "show", f"HEAD:{core.DEFAULT_CONFIG}", check=False)
        assert git(repo, "show", f"HEAD:{OLD_CONFIG_NAME}", check=False) == ""
        assert git(remote, "show", f"main:{core.DEFAULT_CONFIG}", check=False) == ""

    def test_init_rebase_conflict_reports_safe_recovery(
        self, remote: Path, tmp_path: Path, monkeypatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        for name in (
            core.DEFAULT_CONFIG, "docs/tasks/tasks.md", "docs/tasks/status.md",
            "docs/tasks/agents.toml", "docs/tasks/routing.toml",
            "docs/tasks/tasks/TASK-0001.md", "docs/tasks/README.md", "docs/tasks/AGENTS.md",
        ):
            (repo / name).unlink()
        commit(repo, "test: remove taskpilot config")
        git(repo, "push")

        def fail_during_rebase(git_instance: Any, config: Any) -> str:
            path = Path(git_instance.run("rev-parse", "--git-path", "rebase-merge"))
            if not path.is_absolute():
                path = repo / path
            path.mkdir()
            raise core.TaskPilotError("git.command", "injected rebase conflict", 3)

        monkeypatch.setattr(core.Git, "push", fail_during_rebase)
        with pytest.raises(core.TaskPilotError, match="rebase --continue.*rebase --abort") as caught:
            core.init_project(args(repo, "init", commit=True))
        assert caught.value.code == "init.push_failed"
        assert "git push origin" not in str(caught.value)

    def test_init_commit_only_includes_target_paths(
        self, remote: Path, tmp_path: Path, monkeypatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        for name in (
            core.DEFAULT_CONFIG, "docs/tasks/tasks.md", "docs/tasks/status.md",
            "docs/tasks/agents.toml", "docs/tasks/routing.toml",
            "docs/tasks/tasks/TASK-0001.md", "docs/tasks/README.md", "docs/tasks/AGENTS.md",
        ):
            (repo / name).unlink()
        (repo / "README.md").write_text("seed\n", encoding="utf-8")
        commit(repo, "test: remove taskpilot config")
        git(repo, "push")
        original = core.Git.run
        injected = False

        def stage_other_file(git_instance: Any, *command: str, **kwargs: object) -> str:
            nonlocal injected
            result = original(git_instance, *command, **kwargs)
            if command and command[0] == "add" and not injected:
                injected = True
                (repo / "README.md").write_text("do not commit\n", encoding="utf-8")
                original(git_instance, "add", "README.md")
            return result

        monkeypatch.setattr(core.Git, "run", stage_other_file)
        core.init_project(args(repo, "init", commit=True))
        assert "do not commit" not in git(repo, "show", "HEAD:README.md")
        assert "do not commit" in git(repo, "show", ":README.md")

    def test_init_commit_uses_literal_paths_and_preserves_staging(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        for name in (
            core.DEFAULT_CONFIG, "docs/tasks/tasks.md", "docs/tasks/status.md",
            "docs/tasks/agents.toml", "docs/tasks/routing.toml",
            "docs/tasks/tasks/TASK-0001.md", "docs/tasks/README.md", "docs/tasks/AGENTS.md",
        ):
            (repo / name).unlink()
        commit(repo, "test: remove taskpilot config")
        git(repo, "push")
        unrelated = (repo / "docs/tasks/tasks1.md", repo / "docs/tasks/status1.md")
        for path in unrelated:
            path.write_text("keep staged\n", encoding="utf-8")
            git(repo, "add", "--", path.relative_to(repo).as_posix())

        result = core.init_project(args(
            repo, "init", commit=True,
            tasks="docs/tasks/tasks[1].md", status="docs/tasks/status[1].md",
        ))

        assert result["committed"] == "true" and result["pushed"] == "true"
        assert "TASK-0001" in git(repo, "show", "HEAD:docs/tasks/tasks[1].md")
        assert git(repo, "show", "HEAD:docs/tasks/status[1].md")
        for path in unrelated:
            relative = path.relative_to(repo).as_posix()
            assert git(repo, "show", f"HEAD:{relative}", check=False) == ""
            assert git(repo, "show", f":{relative}") == "keep staged"
            assert git(remote, "show", f"main:{relative}", check=False) == ""
        assert set(git(repo, "diff", "--cached", "--name-only").splitlines()) == {
            path.relative_to(repo).as_posix() for path in unrelated
        }

        activate(repo)
        assert core.claim(args(repo, "claim"))["task"] == "TASK-0001"
        for path in unrelated:
            relative = path.relative_to(repo).as_posix()
            assert git(repo, "show", f"HEAD:{relative}", check=False) == ""
            assert git(repo, "show", f":{relative}") == "keep staged"

    def test_init_commit_failure_preserves_staging_with_literal_paths(
        self, remote: Path, tmp_path: Path, monkeypatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        for name in (
            core.DEFAULT_CONFIG, "docs/tasks/tasks.md", "docs/tasks/status.md",
            "docs/tasks/agents.toml", "docs/tasks/routing.toml",
            "docs/tasks/tasks/TASK-0001.md", "docs/tasks/README.md", "docs/tasks/AGENTS.md",
        ):
            (repo / name).unlink()
        commit(repo, "test: remove taskpilot config")
        git(repo, "push")
        unrelated = repo / "docs/tasks/tasks1.md"
        unrelated.write_text("keep staged\n", encoding="utf-8")
        git(repo, "add", "--", "docs/tasks/tasks1.md")
        original = core.Git.run

        def fail_commit(git_instance: Any, *command: str, **kwargs: object) -> str:
            if command and command[0] == "commit":
                raise core.TaskPilotError("git.command", "injected failure", 3)
            return original(git_instance, *command, **kwargs)

        monkeypatch.setattr(core.Git, "run", fail_commit)
        with pytest.raises(core.TaskPilotError, match="初始化提交失败"):
            core.init_project(args(
                repo, "init", commit=True,
                tasks="docs/tasks/tasks[1].md", status="docs/tasks/status[1].md",
            ))

        assert not (repo / "docs/tasks/tasks[1].md").exists()
        assert not (repo / core.DEFAULT_CONFIG).exists()
        assert git(repo, "show", ":docs/tasks/tasks1.md") == "keep staged"
        assert git(repo, "status", "--porcelain") == "A  docs/tasks/tasks1.md"

    def test_init_commit_rejects_staged_deleted_target(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        for name in (
            core.DEFAULT_CONFIG, "docs/tasks/status.md", "docs/tasks/agents.toml",
            "docs/tasks/routing.toml", "docs/tasks/tasks/TASK-0001.md",
            "docs/tasks/README.md", "docs/tasks/AGENTS.md",
        ):
            (repo / name).unlink()
        commit(repo, "test: keep only tasks target")
        git(repo, "push")
        git(repo, "rm", "--", "docs/tasks/tasks.md")
        unrelated = repo / "unrelated.txt"
        unrelated.write_text("keep staged\n", encoding="utf-8")
        git(repo, "add", "--", "unrelated.txt")
        before = git(repo, "rev-parse", "HEAD")

        with pytest.raises(core.TaskPilotError, match="拒绝覆盖"):
            core.init_project(args(repo, "init", commit=True))

        assert git(repo, "rev-parse", "HEAD") == before
        assert not (repo / core.DEFAULT_CONFIG).exists()
        assert not (repo / "docs/tasks/tasks.md").exists()
        assert git(repo, "show", ":docs/tasks/tasks.md", check=False) == ""
        assert git(repo, "show", ":unrelated.txt") == "keep staged"
        assert set(git(repo, "diff", "--cached", "--name-status").splitlines()) == {
            "D\tdocs/tasks/tasks.md", "A\tunrelated.txt",
        }

    def test_git_path_queries_use_literal_paths(self, tmp_path: Path) -> None:
        repo = tmp_path / "repo"
        repo.mkdir()
        git(repo, "init", "-b", "main")
        git(repo, "config", "user.name", "TaskPilot Test")
        git(repo, "config", "user.email", "taskpilot@example.invalid")
        literal = repo / "tasks[1].md"
        matching = repo / "tasks1.md"
        missing_literal = repo / "missing[1].md"
        matching_missing = repo / "missing1.md"
        for path in (literal, matching, matching_missing):
            path.write_text("seed\n", encoding="utf-8")
        commit(repo, "test: seed literal paths")
        literal.write_text("changed\n", encoding="utf-8")
        matching.write_text("changed\n", encoding="utf-8")
        wrapper = core.Git(repo)

        assert wrapper.dirty_paths(literal) == ["tasks[1].md"]
        assert wrapper.tracked(missing_literal) is False
        assert wrapper.tracked(matching_missing) is True

    @pytest.mark.parametrize("staged", [False, True])
    def test_claim_and_complete_preserve_unrelated_dirty_worktree(
        self, remote: Path, tmp_path: Path, staged: bool
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        partial = repo / "partial.txt"
        partial.write_text("keep me\n", encoding="utf-8")
        if staged:
            git(repo, "add", "partial.txt")
        activate(repo)
        assert core.claim(args(repo, "claim"))["task"] == "TASK-0001"
        (repo / "result.txt").write_text("done\n", encoding="utf-8")
        git(repo, "add", "result.txt")
        git(
            repo, "commit", "--only", "-m", "feat: complete first task",
            "-m", "Taskpilot-Task: TASK-0001", "--", "result.txt",
        )

        result = core.complete(args(repo, "complete", task="TASK-0001", note="验证通过"))

        assert result["result"] == "completed"
        assert partial.read_text(encoding="utf-8") == "keep me\n"
        if staged:
            assert git(repo, "show", ":partial.txt") == "keep me"
        else:
            assert git(repo, "show", ":partial.txt", check=False) == ""
        assert status_rows(repo)[0].state == "已完成"
        assert core.deactivate(args(repo, "deactivate"))["result"] == "inactive"
        assert partial.read_text(encoding="utf-8") == "keep me\n"

    def test_claim_business_commit_complete_and_idle(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        before_claim = int(git(repo, "rev-list", "--count", "HEAD"))
        claimed = core.claim(args(repo, "claim"))
        assert claimed["task"] == "TASK-0001"
        assert int(git(repo, "rev-list", "--count", "HEAD")) == before_claim + 2
        (repo / "result.txt").write_text("done\n", encoding="utf-8")
        business = commit(repo, "feat: complete first task", "Taskpilot-Task: TASK-0001")
        # The managed hook has already pushed and pulled the business commit.
        assert git(repo, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
        before_complete = int(git(repo, "rev-list", "--count", "HEAD"))
        result = core.complete(args(repo, "complete", task="TASK-0001", note="验证通过"))
        assert result["commit"] == business
        assert int(git(repo, "rev-list", "--count", "HEAD")) == before_complete + 1
        assert status_rows(repo)[0].state == "已完成"
        assert core.claim(args(repo, "claim"))["task"] == "TASK-0002"
        core.fail(args(repo, "fail", task="TASK-0002", reason="缺少输入"))
        assert status_rows(repo)[1].state == "失败"
        idle = core.claim(args(repo, "claim"))
        assert idle["result"] == "idle"
        assert idle["total"] == 2 and idle["已完成"] == 1 and idle["失败"] == 1
        assert idle["待执行"] == 0 and idle["current"] == "-"
        assert core.retry(args(repo, "retry", task="TASK-0002"))["result"] == "retried"
        assert status_rows(repo)[1].state == "待执行"
        assert core.deactivate(args(repo, "deactivate"))["result"] == "inactive"
        assert not (repo / ".git/taskpilot").exists()

    def test_release_after_remote_task_change_allows_other_agent(
        self, remote: Path, tmp_path: Path
    ) -> None:
        first = clone(remote, "first", tmp_path)
        activate(first)
        assert core.claim(args(first, "claim"))["task"] == "TASK-0001"
        writer = clone(remote, "writer", tmp_path)
        (writer / "docs/tasks/tasks.md").write_text(
            "# tasks\nTASK-0001 | 远程改写\nTASK-0002 | 第二个任务\n", encoding="utf-8"
        )
        commit(writer, "test: change task after claim")
        git(writer, "push")

        assert core.release(args(first, "release", task="TASK-0001"))["result"] == "released"
        assert status_rows(first)[0].state == "待执行"

        second = clone(remote, "second", tmp_path)
        activate(second)
        assert core.claim(args(second, "claim"))["task"] == "TASK-0001"

    def test_release_preserves_dirty_worktree(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        partial = repo / "partial.txt"
        partial.write_text("keep me\n", encoding="utf-8")

        assert core.release(args(repo, "release", task="TASK-0001"))["result"] == "released"

        assert partial.read_text(encoding="utf-8") == "keep me\n"
        assert status_rows(repo)[0].state == "待执行"

    def test_complete_requires_owned_task_and_trailer(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        with pytest.raises(core.TaskPilotError, match="关联业务提交"):
            core.complete(args(repo, "complete", task="TASK-0001", note=None))
        (repo / "result.txt").write_text("done\n", encoding="utf-8")
        commit(repo, "feat: wrong trailer", "Taskpilot-Task: TASK-9999")
        with pytest.raises(core.TaskPilotError, match="关联业务提交"):
            core.complete(args(repo, "complete", task="TASK-0001", note=None))
        with pytest.raises(core.TaskPilotError, match="未知任务"):
            core.complete(args(repo, "complete", task="TASK-9999", note=None))

    def test_trailer_before_claim_does_not_complete_task(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        git(repo, "commit", "--allow-empty", "-m", "feat: old work", "-m", "Taskpilot-Task: TASK-0001")
        git(repo, "push")
        activate(repo)
        core.claim(args(repo, "claim"))
        with pytest.raises(core.TaskPilotError, match="关联业务提交"):
            core.complete(args(repo, "complete", task="TASK-0001", note=None))

    def test_sync_failure_does_not_mark_complete(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        (repo / "result.txt").write_text("done\n", encoding="utf-8")
        commit(repo, "feat: implement", "Taskpilot-Task: TASK-0001")
        git(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
        with pytest.raises(core.TaskPilotError, match="Git 操作失败"):
            core.complete(args(repo, "complete", task="TASK-0001", note="不应完成"))
        assert status_rows(repo)[0].state == "进行中"

    def test_remote_task_edit_blocks_completion(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        (writer / "docs/tasks/tasks.md").write_text(
            "# tasks\nTASK-0001 | 被远程改写\nTASK-0002 | 第二个任务\n", encoding="utf-8"
        )
        commit(writer, "test: edit task")
        git(writer, "pull", "--rebase")
        git(writer, "push")
        (repo / "result.txt").write_text("done\n", encoding="utf-8")
        commit(repo, "feat: implement", "Taskpilot-Task: TASK-0001")
        with pytest.raises(core.TaskPilotError, match="任务描述"):
            core.complete(args(repo, "complete", task="TASK-0001", note=None))

    def test_failure_preserves_dirty_files_and_unrelated_staging(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        (repo / "partial.txt").write_text("keep me\n", encoding="utf-8")
        git(repo, "add", "partial.txt")
        core.fail(args(repo, "fail", task="TASK-0001", reason="失败保留现场"))
        assert (repo / "partial.txt").read_text(encoding="utf-8") == "keep me\n"
        assert git(repo, "diff", "--cached", "--name-only") == "partial.txt"
        assert status_rows(repo)[0].state == "失败"

    @pytest.mark.parametrize("marker", ["MERGE_HEAD", "REBASE_HEAD", "CHERRY_PICK_HEAD"])
    def test_fail_rejects_in_progress_git_operation(self, remote: Path, tmp_path: Path, marker: str) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        (repo / ".git" / marker).write_text(git(repo, "rev-parse", "HEAD") + "\n", encoding="utf-8")
        with pytest.raises(core.TaskPilotError, match="尚未结束"):
            core.fail(args(repo, "fail", task="TASK-0001", reason="拒绝失败"))
        assert status_rows(repo)[0].state == "进行中"

    @pytest.mark.parametrize("marker", ["rebase-merge", "rebase-apply"])
    def test_fail_rejects_active_rebase_directory(self, remote: Path, tmp_path: Path, marker: str) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        (repo / ".git" / marker).mkdir()
        with pytest.raises(core.TaskPilotError, match="尚未结束"):
            core.fail(args(repo, "fail", task="TASK-0001", reason="拒绝失败"))
        assert status_rows(repo)[0].state == "进行中"

    def test_activate_failure_cleans_created_lock_and_hook(self, remote: Path, tmp_path: Path, monkeypatch) -> None:
        repo = clone(remote, "worker", tmp_path)

        def fail_save(_directory: Path, _session: dict) -> None:
            raise OSError("simulated session write failure")

        monkeypatch.setattr(core, "save_session", fail_save)
        with pytest.raises(OSError, match="simulated"):
            core.activate(args(repo, "activate"))
        assert not (repo / ".git/hooks/post-commit").exists()
        assert not (repo / ".git/taskpilot/runner.lock").exists()
        assert not (repo / ".git/taskpilot/hook.sha256").exists()

    def test_activate_preserves_unrelated_dirty_worktree(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        dirty = repo / "dirty.txt"
        dirty.write_text("dirty\n", encoding="utf-8")

        assert core.activate(args(repo, "activate"))["result"] == "active"

        assert dirty.read_text(encoding="utf-8") == "dirty\n"
        assert (repo / ".git/hooks/post-commit").is_file()

    def test_activate_rejects_dirty_managed_file(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        tasks = repo / "docs/tasks/tasks.md"
        tasks.write_text(tasks.read_text(encoding="utf-8") + "# local edit\n", encoding="utf-8")

        with pytest.raises(core.TaskPilotError, match="托管文件"):
            activate(repo)

        assert not (repo / ".git/hooks/post-commit").exists()

    def test_activate_rejects_deleted_managed_files(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        for relative in (
            "docs/tasks/README.md", "docs/tasks/AGENTS.md",
            "docs/tasks/agents.toml", "docs/tasks/routing.toml",
        ):
            path = repo / relative
            content = path.read_bytes()
            path.unlink()

            with pytest.raises(core.TaskPilotError, match="托管文件"):
                activate(repo)

            path.write_bytes(content)

    @pytest.mark.parametrize("relatives", [
        ("docs/tasks/README.md",),
        ("docs/tasks/AGENTS.md",),
        ("docs/tasks/agents.toml", "docs/tasks/routing.toml"),
    ])
    def test_activate_rejects_staged_deleted_managed_files(
        self, remote: Path, tmp_path: Path, relatives: tuple[str, ...]
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        git(repo, "rm", "--", *relatives)
        config = core.Config.load(repo)
        managed = core._managed_paths(config, core.Git(repo))

        assert all(repo / relative in managed for relative in relatives)
        with pytest.raises(core.TaskPilotError, match="托管文件"):
            activate(repo)

        assert not (repo / ".git/hooks/post-commit").exists()
        assert set(git(repo, "diff", "--cached", "--name-status").splitlines()) == {
            f"D\t{relative}" for relative in relatives
        }

    def test_dirty_worktree_blocks_remote_advance_without_overwrite(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        dirty = repo / "dirty.txt"
        dirty.write_text("keep\n", encoding="utf-8")
        activate(repo)
        writer = clone(remote, "writer", tmp_path)
        (writer / "remote.txt").write_text("remote\n", encoding="utf-8")
        commit(writer, "test: advance remote")
        git(writer, "push")
        before = git(repo, "rev-parse", "HEAD")

        with pytest.raises(core.TaskPilotError, match="远端分支已更新"):
            core.claim(args(repo, "claim"))

        assert git(repo, "rev-parse", "HEAD") == before
        assert dirty.read_text(encoding="utf-8") == "keep\n"
        assert not (repo / "remote.txt").exists()

    def test_existing_hook_is_rejected(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        hook = repo / ".git/hooks/post-commit"
        hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        before = hook.read_bytes()
        with pytest.raises(core.TaskPilotError, match="拒绝覆盖"):
            activate(repo)
        assert hook.read_bytes() == before

    def test_modified_managed_hook_is_not_deleted(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        hook = repo / ".git/hooks/post-commit"
        hook.write_text(hook.read_text(encoding="utf-8") + "# manual\n", encoding="utf-8")
        with pytest.raises(core.TaskPilotError, match="已被修改"):
            core.deactivate(args(repo, "deactivate"))
        assert hook.exists()

    def test_resume_refreshes_trusted_managed_hook(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        hook = repo / ".git/hooks/post-commit"
        previous = f"#!/usr/bin/env python3\n{core.HOOK_MARKER}\n# previous managed version\n"
        hook.write_text(previous, encoding="utf-8")
        (directory / "hook.sha256").write_text(
            core.hashlib.sha256(previous.encode()).hexdigest() + "\n", encoding="utf-8"
        )

        assert core.activate(args(repo, "activate"))["resumed"] == "true"

        current = core.hook_text(CORE)
        assert hook.read_text(encoding="utf-8") == current
        assert (directory / "hook.sha256").read_text(encoding="utf-8").strip() == (
            core.hashlib.sha256(current.encode()).hexdigest()
        )

    def test_stop_resume_and_fake_trailer(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        git(repo, "commit", "--allow-empty", "-m", "chore: pause", "-m", "Taskpilot: stop")
        assert core.Git(repo).stop_signal() == "stop"
        assert core.claim(args(repo, "claim"))["result"] == "stopped"
        git(repo, "commit", "--allow-empty", "-m", "docs: mention Taskpilot: stop in a sentence")
        assert core.Git(repo).stop_signal() == "stop"
        git(
            repo, "commit", "--allow-empty", "--cleanup=verbatim",
            "-m", "chore: not an exact signal", "-m", " Taskpilot: resume ",
        )
        assert core.Git(repo).stop_signal() == "stop"
        git(repo, "commit", "--allow-empty", "-m", "chore: resume", "-m", "Taskpilot: resume")
        assert core.Git(repo).stop_signal() == "run"
        assert core.claim(args(repo, "claim"))["result"] == "claimed"
        git(repo, "commit", "--allow-empty", "-m", "chore: abort", "-m", "Taskpilot: abort")
        assert core.Git(repo).stop_signal() == "abort"

    def test_core_abort_and_resume_commands(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)

        aborted = core.abort_project(args(repo, "abort"))

        assert aborted["result"] == "aborted" and aborted["signal"] == "abort"
        assert aborted["local_requested"] == "true"
        assert core.Git(remote).stop_signal("main") == "abort"
        status = core.status_project(args(repo, "status"))
        assert status["stopped"] == "true" and status["control_signal"] == "abort"
        assert core.claim(args(repo, "claim"))["result"] == "aborted"
        assert core.abort_project(args(repo, "abort"))["result"] == "unchanged"

        resumed = core.resume_project(args(repo, "resume"))

        assert resumed["result"] == "resumed"
        assert core.Git(remote).stop_signal("main") == "run"
        assert core.claim(args(repo, "claim"))["result"] == "claimed"

    def test_core_stop_and_resume_commands(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        stopped = core.stop_project(args(repo, "stop"))
        assert stopped["result"] == "stopped" and stopped["local_applied"] == "true"
        assert stopped["local_requested"] == "true"
        directory = core.state_dir(repo, core.Git(repo))
        run_id = core.load_session(directory)["run_id"]
        assert core.read_stop_request(directory, run_id)["request_id"] == stopped["stop_request_id"]
        assert core.Git(repo).stop_signal() == "stop"
        assert core.Git(remote).stop_signal("main") == "stop"
        assert core.claim(args(repo, "claim"))["result"] == "stopped"
        assert core.stop_project(args(repo, "stop"))["result"] == "unchanged"
        resumed = core.resume_project(args(repo, "resume"))
        assert resumed["result"] == "resumed" and resumed["local_applied"] == "true"
        assert not (directory / "control.json").exists()
        assert not (directory / "control-ack.json").exists()
        assert core.Git(remote).stop_signal("main") == "run"
        assert core.claim(args(repo, "claim"))["result"] == "claimed"

    def test_stop_writes_local_request_before_git_publish(
        self, remote: Path, tmp_path: Path, monkeypatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        run_id = core.load_session(directory)["run_id"]
        observed = []

        def publish(_self, _config, _signal, *, apply_local=True):
            observed.append(core.read_stop_request(directory, run_id))
            return {"result": "stopped", "signal": "stop", "local_applied": "true"}

        monkeypatch.setattr(core.Git, "publish_signal", publish)

        result = core.stop_project(args(repo, "stop"))

        assert observed and observed[0]["mode"] == "stop"
        assert result["stop_request_id"] == observed[0]["request_id"]

    def test_force_stop_terminates_registered_wait_process(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        run_id = core.load_session(directory)["run_id"]
        script = (
            "import sys, time\n"
            "from pathlib import Path\n"
            f"sys.path.insert(0, {str(ROOT / 'scripts')!r})\n"
            "from task_control import RuntimeRegistry\n"
            "registry = RuntimeRegistry(Path(sys.argv[1]), sys.argv[2])\n"
            "if not registry.register('sleeping'): raise SystemExit(2)\n"
            "print('ready', flush=True)\n"
            "time.sleep(60)\n"
        )
        child = subprocess.Popen(
            [sys.executable, "-c", script, str(directory), run_id],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8",
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        try:
            deadline = time.monotonic() + 5
            while core.runtime_status(directory, run_id)["state"] != "running":
                if child.poll() is not None:
                    stderr = child.stderr.read() if child.stderr is not None else ""
                    pytest.fail(f"等待进程启动失败：{stderr}")
                if time.monotonic() >= deadline:
                    pytest.fail("等待进程没有注册运行身份")
                time.sleep(0.02)

            stopped = core.stop_project(args(repo, "stop", force=True))

            assert stopped["force_result"] == "terminated"
            assert stopped["force_pid"] == child.pid
            child.wait(timeout=5)
            assert child.returncode != 0
            assert core.Git(remote).stop_signal("main") == "stop"
            status = core.status_project(args(repo, "status"))
            assert status["runner_state"] == "stopped"
            assert status["stop_ack"] == "terminated"
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)

    def test_force_stop_reports_safety_refusal(self, remote: Path, tmp_path: Path, monkeypatch) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        published = []

        def refuse(_directory, _run_id):
            return {"result": "refused", "reason": "runtime.not_owned"}

        def publish(_self, _config, _signal, *, apply_local=True):
            published.append(_signal)
            return {"result": "stopped", "signal": "stop", "local_applied": "true"}

        monkeypatch.setattr(core, "terminate_runtime", refuse)
        monkeypatch.setattr(core.Git, "publish_signal", publish)

        with pytest.raises(core.TaskPilotError) as error:
            core.stop_project(args(repo, "stop", force=True))

        assert error.value.code == "runner.force_failed"
        assert "runtime.not_owned" in error.value.message
        assert published == [core.STOP]

    def test_force_stop_without_active_session_still_publishes_signal(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)

        stopped = core.stop_project(args(repo, "stop", force=True))

        assert stopped["force_result"] == "not-running"
        assert stopped["force_reason"] == "session.inactive"
        assert stopped["local_requested"] == "false"
        assert core.Git(remote).stop_signal("main") == "stop"

    def test_stop_rejects_another_session_generation(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))

        with pytest.raises(core.TaskPilotError) as error:
            core.stop_project(args(repo, "stop", run_id="run-old"))

        assert error.value.code == "session.stale"
        assert not (directory / "control.json").exists()

    def test_stop_command_preserves_dirty_worktree(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        partial = repo / "partial.txt"
        partial.write_text("keep me\n", encoding="utf-8")
        stopped = core.stop_project(args(repo, "stop"))
        assert stopped["result"] == "stopped" and stopped["local_applied"] == "false"
        assert partial.read_text(encoding="utf-8") == "keep me\n"
        assert core.Git(remote).stop_signal("main") == "stop"

    @pytest.mark.parametrize(
        ("signal", "expected"), [(core.STOP, "stopped"), (core.ABORT, "aborted")]
    )
    def test_halt_between_registration_and_claim_blocks_start(
        self, remote: Path, tmp_path: Path, monkeypatch, signal: str, expected: str
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        activate(repo)
        publish = core._publish_claim

        def publish_then_stop(config, git_client, rows, message):
            commit = publish(config, git_client, rows, message)
            if message.startswith("chore(tasks): 登记"):
                git(writer, "pull", "--rebase")
                git(writer, "commit", "--allow-empty", "-m", "chore: halt", "-m", signal)
                git(writer, "push")
            return commit

        monkeypatch.setattr(core, "_publish_claim", publish_then_stop)
        assert core.claim(args(repo, "claim"))["result"] == expected
        assert core.Git(remote).stop_signal("main") == ("abort" if signal == core.ABORT else "stop")
        assert all(row.state != "进行中" for row in status_rows(repo))

    def test_wait_until_task_returns_ready(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)

        result = core.wait_for_tasks(args(repo, "wait", until_task=True))

        assert result["result"] == "ready"
        assert result["total"] == 2 and result["待执行"] == 2
        assert result["current"] == "-"

    def test_wait_until_task_detects_remote_stop(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        activate(repo)
        git(writer, "commit", "--allow-empty", "-m", "chore: pause", "-m", "Taskpilot: stop")
        git(writer, "push")

        assert core.wait_for_tasks(args(repo, "wait", until_task=True))["result"] == "stopped"

    def test_wait_until_task_detects_remote_abort(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        activate(repo)
        git(writer, "commit", "--allow-empty", "-m", "chore: abort", "-m", "Taskpilot: abort")
        git(writer, "push")

        result = core.wait_for_tasks(args(repo, "wait", until_task=True))

        assert result["result"] == "aborted" and result["stop_mode"] == "git_abort"

    def test_wait_until_task_detects_remote_task_added(
        self, remote: Path, tmp_path: Path, monkeypatch
    ) -> None:
        repo, writer = idle_queue_with_one_completed_task(remote, tmp_path)
        added = False
        clock = controllable_clock(monkeypatch)

        def add_remote_task(seconds: float) -> None:
            if seconds != core.LOCAL_STOP_INTERVAL:
                return
            nonlocal added
            assert not added, "持续轮询应在发现新任务后返回 ready"
            added = True
            git(writer, "pull", "--rebase")
            tasks = writer / "docs/tasks/tasks.md"
            tasks.write_text(
                tasks.read_text(encoding="utf-8") + "TASK-0002 | 你好，这只是一个测试用的问候。\n",
                encoding="utf-8",
            )
            commit(writer, "test: add remote greeting task")
            git(writer, "push")
            clock[0] += 60

        monkeypatch.setattr(core.time, "sleep", add_remote_task)

        result = core.wait_for_tasks(args(repo, "wait", until_task=True))

        assert added
        assert result["result"] == "ready"
        assert result["total"] == 2 and result["待执行"] == 1 and result["已完成"] == 1
        assert core.claim(args(repo, "claim"))["task"] == "TASK-0002"

    def test_stop_then_start_resumes_continuous_polling(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo, writer = idle_queue_with_one_completed_task(remote, tmp_path)
        stopped = core.stop_project(args(repo, "stop"))
        assert stopped["result"] == "stopped" and stopped["local_applied"] == "true"
        git(writer, "pull", "--rebase")
        tasks = writer / "docs/tasks/tasks.md"
        tasks.write_text(
            tasks.read_text(encoding="utf-8") + "TASK-0002 | 你好，这只是一个测试用的问候。\n",
            encoding="utf-8",
        )
        commit(writer, "test: add task while stopped")
        git(writer, "push")

        assert core.wait_for_tasks(args(repo, "wait", until_task=True))["result"] == "stopped"

        resumed = core.resume_project(args(repo, "resume"))
        assert resumed["result"] == "resumed" and resumed["local_applied"] == "true"
        assert core.activate(args(repo, "activate"))["result"] == "active"
        result = core.wait_for_tasks(args(repo, "wait", until_task=True))
        assert result["result"] == "ready"
        assert result["total"] == 2 and result["待执行"] == 1 and result["已完成"] == 1
        assert core.claim(args(repo, "claim"))["task"] == "TASK-0002"

    @pytest.mark.parametrize("mode", ["stop", "abort"])
    def test_wait_responds_promptly_to_local_stop_and_acknowledges(
        self, remote: Path, tmp_path: Path, mode: str
    ) -> None:
        repo, _writer = idle_queue_with_one_completed_task(remote, tmp_path)
        directory = core.state_dir(repo, core.Git(repo))
        run_id = core.load_session(directory)["run_id"]
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(core.wait_for_tasks, args(repo, "wait", until_task=True))
        try:
            deadline = time.monotonic() + 5
            while core.runtime_status(directory, run_id)["state"] != "running":
                if future.done():
                    future.result()
                    pytest.fail("等待进程在本地停止测试触发前退出")
                if time.monotonic() >= deadline:
                    pytest.fail("等待进程没有注册运行身份")
                time.sleep(0.01)
            request = core.request_stop(directory, run_id, mode)
            started = time.monotonic()
            result = future.result(timeout=2)
            elapsed = time.monotonic() - started
        finally:
            if not future.done():
                session = core.load_session(directory)
                session["active"] = False
                core.save_session(directory, session)
                with pytest.raises(core.TaskPilotError):
                    future.result(timeout=5)
            executor.shutdown(wait=True, cancel_futures=True)

        assert elapsed < 2
        assert result["result"] == ("aborted" if mode == "abort" else "stopped")
        assert result["stop_mode"] == mode
        assert result["stop_request_id"] == request["request_id"]
        status = core.status_project(args(repo, "status"))
        assert status["stop_ack"] == ("aborted" if mode == "abort" else "stopped")
        assert status["stop_request_id"] == request["request_id"]
        assert status["runner_state"] == "unregistered"

    def test_wait_until_task_rejects_minutes_option(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)

        with pytest.raises(core.TaskPilotError, match="--until-task"):
            core.wait_for_tasks(args(repo, "wait", minutes=1, until_task=True))

    def test_wait_idle_reports_queue_counts(self, remote: Path, tmp_path: Path, monkeypatch) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        controllable_clock(monkeypatch)

        result = core.wait_for_tasks(args(repo, "wait", minutes=1))

        assert result["result"] == "idle" and result["minutes"] == 1
        assert result["total"] == 2 and result["待执行"] == 2
        assert result["已完成"] == 0 and result["current"] == "-"

    def test_wait_preserves_unrelated_dirty_worktree(
        self, remote: Path, tmp_path: Path, monkeypatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        dirty = repo / "dirty.txt"
        dirty.write_text("keep\n", encoding="utf-8")
        controllable_clock(monkeypatch)

        assert core.wait_for_tasks(args(repo, "wait", minutes=1))["result"] == "idle"

        assert dirty.read_text(encoding="utf-8") == "keep\n"

    def test_wait_rejects_dirty_managed_file(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        tasks = repo / "docs/tasks/tasks.md"
        tasks.write_text(tasks.read_text(encoding="utf-8") + "# local edit\n", encoding="utf-8")

        with pytest.raises(core.TaskPilotError, match="托管文件"):
            core.wait_for_tasks(args(repo, "wait", minutes=1))

    def test_wait_detects_remote_stop_after_fetch(
        self, remote: Path, tmp_path: Path, monkeypatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        activate(repo)
        git(writer, "commit", "--allow-empty", "-m", "chore: pause", "-m", "Taskpilot: stop")
        git(writer, "push")
        clock = iter((0.0, 61.0))
        monkeypatch.setattr(core.time, "monotonic", lambda: next(clock))
        monkeypatch.setattr(core.time, "sleep", lambda _seconds: None)
        assert core.wait_for_tasks(args(repo, "wait", minutes=1))["result"] == "stopped"

    def test_activate_returns_stable_run_id(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        first = core.activate(args(repo, "activate"))
        second = core.activate(args(repo, "activate"))

        assert first["run_id"] == second["run_id"]
        directory = core.state_dir(repo, core.Git(repo))
        assert core.load_session(directory)["run_id"] == first["run_id"]

    def test_status_bar_distinguishes_working_waiting_offline_and_inactive(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        inactive = core.status_project(args(repo, "status"))
        assert inactive["session"] == "inactive" and inactive["runtime"] == "inactive"
        assert "未激活" in core.format_status_bar(inactive)

        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        run_id = core.load_session(directory)["run_id"]
        registry = core.RuntimeRegistry(directory, run_id, session_path=directory / "session.json")
        assert registry.register("sleeping")
        waiting = core.status_project(args(repo, "status"))
        assert waiting["runtime"] == "waiting"
        assert "等待任务" in core.format_status_bar(waiting)
        registry.unregister()

        offline = core.status_project(args(repo, "status"))
        assert offline["runtime"] == "offline"
        assert "循环离线" in core.format_status_bar(offline)

        assert core.claim(args(repo, "claim"))["task"] == "TASK-0001"
        working = core.status_project(args(repo, "status"))
        assert working["runtime"] == "working" and working["current"] == "TASK-0001"
        assert "执行中 TASK-0001" in core.format_status_bar(working)

    def test_status_reports_stale_heartbeat(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        run_id = core.load_session(directory)["run_id"]
        registry = core.RuntimeRegistry(directory, run_id, session_path=directory / "session.json")
        assert registry.register("sleeping")
        try:
            path = directory / "runtime.json"
            runtime = core.json.loads(path.read_text(encoding="utf-8"))
            runtime["heartbeat"] = 0
            core.atomic_write(path, core.json.dumps(runtime) + "\n")

            status = core.status_project(args(repo, "status"))

            assert status["runner_state"] == "unresponsive" and status["runtime"] == "stalled"
            assert "心跳超时" in core.format_status_bar(status)
        finally:
            registry.unregister()

    def test_activate_resumes_persistent_session(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        assert core.claim(args(repo, "claim"))["task"] == "TASK-0001"
        resumed = core.activate(args(repo, "activate"))
        assert resumed["result"] == "active" and resumed["resumed"] == "true"
        current = core.claim(args(repo, "claim"))
        assert current["task"] == "TASK-0001" and current["resumed"] == "true"
        core.fail(args(repo, "fail", task="TASK-0001", reason="恢复后失败"))
        assert core.deactivate(args(repo, "deactivate"))["result"] == "inactive"

    def test_resumed_current_task_can_finish_after_abort(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        git(writer, "pull", "--rebase")
        git(writer, "commit", "--allow-empty", "-m", "chore: abort", "-m", "Taskpilot: abort")
        git(writer, "push")

        resumed = core.claim(args(repo, "claim"))

        assert resumed["task"] == "TASK-0001" and resumed["resumed"] == "true"
        core.fail(args(repo, "fail", task="TASK-0001", reason="中止后失败"))
        assert core.claim(args(repo, "claim"))["result"] == "aborted"

    def test_resumed_current_task_can_finish_after_stop(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        git(writer, "commit", "--allow-empty", "-m", "chore: pause", "-m", "Taskpilot: stop")
        git(writer, "pull", "--rebase")
        git(writer, "push")
        resumed = core.claim(args(repo, "claim"))
        assert resumed["task"] == "TASK-0001" and resumed["resumed"] == "true"
        core.fail(args(repo, "fail", task="TASK-0001", reason="停止后失败"))
        assert core.claim(args(repo, "claim"))["result"] == "stopped"

    def test_fail_rejects_detached_head(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        git(repo, "checkout", "--detach")
        with pytest.raises(core.TaskPilotError, match="detached"):
            core.fail(args(repo, "fail", task="TASK-0001", reason="拒绝失败"))
        assert status_rows(repo)[0].state == "进行中"

    def test_inactive_hook_is_noop(self, remote: Path, tmp_path: Path, monkeypatch, capsys) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        session = core.load_session(directory)
        session["active"] = False
        core.save_session(directory, session)
        monkeypatch.chdir(repo)
        assert core.run_hook() == 0
        assert capsys.readouterr().err == ""
        (repo / "result.txt").write_text("done\n", encoding="utf-8")
        commit(repo, "feat: inactive hook")
        assert git(repo, "rev-parse", "HEAD") != git(remote, "rev-parse", "main")

    def test_missing_upstream_is_rejected(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        git(repo, "branch", "--unset-upstream")
        with pytest.raises(core.TaskPilotError, match="upstream"):
            core.activate(args(repo, "activate"))

    def test_two_workers_cannot_both_keep_the_claim(self, remote: Path, tmp_path: Path) -> None:
        first = clone(remote, "first", tmp_path)
        second = clone(remote, "second", tmp_path)
        activate(first)
        activate(second)
        outcomes = []
        for repo in (first, second):
            try:
                outcomes.append(core.claim(args(repo, "claim"))["task"])
            except core.TaskPilotError as exc:
                outcomes.append(exc.code)
        assert outcomes.count("TASK-0001") == 1
        assert outcomes.count("TASK-0002") == 1
        assert len(set(outcomes)) == 2
        rows = status_rows(first)
        assert sum(row.state == "进行中" and row.task_id == "TASK-0001" for row in rows) == 1

    @pytest.mark.parametrize("renamed", [False, True])
    def test_non_fast_forward_push_rebases_and_retries(
        self, remote: Path, tmp_path: Path, renamed: bool
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        if renamed:
            git(repo, "branch", "-m", "worker")
        (repo / "local.txt").write_text("local\n", encoding="utf-8")
        commit(repo, "feat: local change")
        (writer / "remote.txt").write_text("remote\n", encoding="utf-8")
        remote_commit = commit(writer, "feat: remote change")
        git(writer, "push")
        core.Git(repo).push(core.Config.load(repo))
        assert git(repo, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
        git(repo, "merge-base", "--is-ancestor", remote_commit, "HEAD")
        assert (repo / "local.txt").is_file() and (repo / "remote.txt").is_file()
        assert git(remote, "show-ref", "--verify", "refs/heads/worker", check=False) == ""

    def test_rebase_conflict_is_preserved_without_auto_resolution(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        (repo / "conflict.txt").write_text("local\n", encoding="utf-8")
        commit(repo, "feat: local conflict")
        (writer / "conflict.txt").write_text("remote\n", encoding="utf-8")
        commit(writer, "feat: remote conflict")
        git(writer, "push")
        remote_head = git(remote, "rev-parse", "main")
        with pytest.raises(core.TaskPilotError, match="Git 操作失败"):
            core.Git(repo).push(core.Config.load(repo))
        assert git(remote, "rev-parse", "main") == remote_head
        assert (repo / ".git/rebase-merge").is_dir() or (repo / ".git/rebase-apply").is_dir()
        text = (repo / "conflict.txt").read_text(encoding="utf-8")
        assert "<<<<<<<" in text and "local" in text and "remote" in text

    def test_remote_append_is_visible_after_sync(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        activate(repo)
        with (writer / "docs/tasks/tasks.md").open("a", encoding="utf-8") as stream:
            stream.write("TASK-0003 | 远程新任务\n")
        commit(writer, "test: append task")
        git(writer, "push")
        core.Git(repo).sync(core.Config.load(repo))
        assert core.parse_tasks(repo / "docs/tasks/tasks.md")[-1].task_id == "TASK-0003"

    def test_claim_publishes_registration_before_running(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        before = int(git(repo, "rev-list", "--count", "HEAD"))
        core.claim(args(repo, "claim"))
        messages = git(repo, "log", "--format=%s", f"HEAD~{2}..HEAD").splitlines()
        assert messages == ["chore(tasks): 认领 TASK-0001", "chore(tasks): 登记 TASK-0001"]
        assert int(git(repo, "rev-list", "--count", "HEAD")) == before + 2
        remote_text = git(remote, "show", "main:docs/tasks/status.md")
        row = next(line for line in remote_text.splitlines() if line.startswith("| TASK-0001"))
        assert " | 进行中 | " in row
        assert git(repo, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")

    @pytest.mark.parametrize("failed_push", [1, 2])
    def test_claim_push_failure_never_returns_claimed(
        self, remote: Path, tmp_path: Path, monkeypatch, failed_push: int
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        original = core.Git.run
        pushes = 0

        def fail_once(git_instance: Any, *command: str, **kwargs: object) -> str:
            nonlocal pushes
            if command and command[0] == "push":
                pushes += 1
                if pushes == failed_push:
                    raise core.TaskPilotError("git.push", "模拟推送失败", 3)
            return original(git_instance, *command, **kwargs)

        monkeypatch.setattr(core.Git, "run", fail_once)
        with pytest.raises(core.TaskPilotError, match="模拟推送失败"):
            core.claim(args(repo, "claim"))
        assert git(repo, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
        assert core.Git(repo).clean()
        rows = status_rows(repo)
        assert not any(row.task_id == "TASK-0001" and row.state == "进行中" for row in rows)
        if failed_push == 1:
            assert not any(row.task_id == "TASK-0001" for row in rows)
        else:
            assert any(row.task_id == "TASK-0001" and row.state == "已就绪" for row in rows)
            assert core.claim(args(repo, "claim"))["task"] == "TASK-0001"

    def test_claim_uses_upstream_branch_when_local_name_differs(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        git(repo, "branch", "-m", "worker")
        activate(repo)
        assert core.claim(args(repo, "claim"))["task"] == "TASK-0001"
        assert " | 进行中 | " in git(remote, "show", "main:docs/tasks/status.md")
        assert git(remote, "show-ref", "--verify", "refs/heads/worker", check=False) == ""
        (repo / "result.txt").write_text("done\n", encoding="utf-8")
        commit(repo, "feat: implement on renamed branch", "Taskpilot-Task: TASK-0001")
        assert git(repo, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
        assert git(remote, "show-ref", "--verify", "refs/heads/worker", check=False) == ""

    def test_complete_push_failure_preserves_running_state(
        self, remote: Path, tmp_path: Path, monkeypatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        (repo / "result.txt").write_text("done\n", encoding="utf-8")
        commit(repo, "feat: implement", "Taskpilot-Task: TASK-0001")
        original = core.Git.run
        failed = False

        def fail_once(git_instance: Any, *command: str, **kwargs: object) -> str:
            nonlocal failed
            if command and command[0] == "push" and not failed:
                failed = True
                raise core.TaskPilotError("git.push", "模拟完成推送失败", 3)
            return original(git_instance, *command, **kwargs)

        monkeypatch.setattr(core.Git, "run", fail_once)
        with pytest.raises(core.TaskPilotError, match="模拟完成推送失败"):
            core.complete(args(repo, "complete", task="TASK-0001", note="通过"))
        assert status_rows(repo)[0].state == "进行中"
        assert " | 已完成 | " not in git(remote, "show", "main:docs/tasks/status.md")
        assert core.complete(args(repo, "complete", task="TASK-0001", note="通过"))["result"] == "completed"

    def test_fail_retries_remote_competition_when_worktree_is_clean(
        self, remote: Path, tmp_path: Path, monkeypatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        writer = clone(remote, "writer", tmp_path)
        original = core.Git.publish_status
        injected = False

        def advance_remote(git_instance: Any, *args: object, **kwargs: object) -> str | None:
            nonlocal injected
            if not injected:
                injected = True
                (writer / "remote.txt").write_text("remote\n", encoding="utf-8")
                commit(writer, "test: advance remote")
                git(writer, "push")
            return original(git_instance, *args, **kwargs)

        monkeypatch.setattr(core.Git, "publish_status", advance_remote)
        assert core.fail(args(repo, "fail", task="TASK-0001", reason="同步竞争"))["result"] == "failed"
        assert status_rows(repo)[0].state == "失败"
        assert " | 失败 | " in git(remote, "show", "main:docs/tasks/status.md")
        assert (repo / "remote.txt").is_file()

    def test_simultaneous_registration_has_one_winner(self, remote: Path, tmp_path: Path, monkeypatch) -> None:
        first = clone(remote, "first", tmp_path)
        second = clone(remote, "second", tmp_path)
        activate(first)
        activate(second)
        barrier = threading.Barrier(2)
        original = core.Git.publish_status
        local = threading.local()

        def synchronized(git_instance: Any, *args: object, **kwargs: object) -> str | None:
            if not getattr(local, "synchronized", False):
                local.synchronized = True
                barrier.wait(timeout=10)
            return original(git_instance, *args, **kwargs)

        monkeypatch.setattr(core.Git, "publish_status", synchronized)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(core.claim, args(repo, "claim")) for repo in (first, second)]
            outcomes = [future.result(timeout=30) for future in futures]
        assert sum(item["result"] == "claimed" for item in outcomes) == 1
        assert sum(item["result"] == "idle" for item in outcomes) == 1
        for repo, outcome in zip((first, second), outcomes, strict=True):
            if outcome["result"] == "claimed":
                assert git(repo, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
            else:
                core.Git(repo).sync(core.Config.load(repo))
                assert git(repo, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
        rows = status_rows(first)
        assert sum(row.task_id == "TASK-0001" and row.state == "进行中" for row in rows) == 1
        assert sum(row.task_id == "TASK-0001" and row.state == "已就绪" for row in rows) == 0

    def test_duplicate_registration_uses_deterministic_winner(
        self, remote: Path, tmp_path: Path, monkeypatch
    ) -> None:
        first = clone(remote, "first", tmp_path)
        second = clone(remote, "second", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        activate(first)
        activate(second)
        executors = [core.load_session(core.state_dir(repo, core.Git(repo)))["executor"]
                     for repo in (first, second)]
        winner = min(zip(executors, (first, second), strict=True))
        loser = max(zip(executors, (first, second), strict=True))
        digest = core.parse_tasks(writer / "docs/tasks/tasks.md")[0].digest
        rows = [core.Status("TASK-0001", digest, executor, "已就绪") for executor in executors]
        (writer / "docs/tasks/status.md").write_text(core.render_status(rows), encoding="utf-8")
        commit(writer, "test: duplicate registrations")
        git(writer, "push")
        barrier = threading.Barrier(2)
        original = core.Git.publish_status
        local = threading.local()

        def synchronized(git_instance: Any, *args: object, **kwargs: object) -> str | None:
            if not getattr(local, "synchronized", False):
                local.synchronized = True
                barrier.wait(timeout=10)
            return original(git_instance, *args, **kwargs)

        monkeypatch.setattr(core.Git, "publish_status", synchronized)

        def compete(repo: Path) -> tuple[Any, str] | None:
            config = core.Config.load(repo)
            task = core.parse_tasks(config.tasks)[0]
            executor = core.load_session(core.state_dir(repo, core.Git(repo)))["executor"]
            return core._claim_task(config, core.Git(repo), task, executor)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(compete, repo) for repo in (winner[1], loser[1])]
            results = [future.result(timeout=30) for future in futures]
        assert sum(result is not None for result in results) == 1
        rows = status_rows(winner[1])
        claimed = [row for row in rows if row.task_id == "TASK-0001"]
        assert len(claimed) == 1 and claimed[0].state == "进行中"
        assert claimed[0].executor == winner[0]

    def test_legacy_status_migrates_on_claim(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        (repo / "docs/tasks/status.md").write_text(
            core.LEGACY_STATUS_HEADER + "\nTASK-0001 | 待执行 | - | - | - | - | -\n",
            encoding="utf-8",
        )
        commit(repo, "test: legacy status")
        git(repo, "push")
        activate(repo)
        assert core.claim(args(repo, "claim"))["task"] == "TASK-0001"
        row = status_rows(repo)[0]
        assert row.state == "进行中" and row.digest != "-"

    def test_remote_task_edit_blocks_resumed_claim(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        (writer / "docs/tasks/tasks.md").write_text(
            "# tasks\nTASK-0001 | 被远程改写\nTASK-0002 | 第二个任务\n", encoding="utf-8"
        )
        commit(writer, "test: edit task")
        git(writer, "pull", "--rebase")
        git(writer, "push")
        with pytest.raises(core.TaskPilotError, match="任务描述"):
            core.claim(args(repo, "claim"))

    def test_core_has_no_host_or_project_dependencies(self) -> None:
        text = CORE.read_text(encoding="utf-8") + (ROOT / "scripts/task_routing.py").read_text(
            encoding="utf-8"
        )
        for forbidden in ("TrustedPDE", "Qoder", "Cursor", "gate-quick", "frontend/"):
            assert forbidden not in text


class TestSessionGuards:
    def test_commands_reject_previous_generation(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        previous = core.load_session(directory)["run_id"]
        assert core.deactivate(args(repo, "deactivate"))["result"] == "inactive"
        activate(repo)
        current = core.load_session(directory)["run_id"]
        assert current != previous
        commands = [
            ("status", {}), ("activate", {}), ("deactivate", {}),
            ("cleanup", {"dry_run": True}), ("stop", {}), ("abort", {}),
            ("resume", {}), ("claim", {}),
            ("complete", {"task": "TASK-0001"}),
            ("fail", {"task": "TASK-0001", "reason": "test"}),
            ("release", {"task": "TASK-0001"}),
            ("retry", {"task": "TASK-0001"}), ("wait", {"minutes": 1}),
        ]
        handlers = {
            "status": core.status_project, "activate": core.activate,
            "deactivate": core.deactivate, "cleanup": core.cleanup_project,
            "stop": core.stop_project, "abort": core.abort_project,
            "resume": core.resume_project, "claim": core.claim,
            "complete": core.complete, "fail": core.fail,
            "release": core.release, "retry": core.retry, "wait": core.wait_for_tasks,
        }

        for command, values in commands:
            with pytest.raises(core.TaskPilotError) as error:
                handlers[command](args(repo, command, run_id=previous, **values))
            assert error.value.code == "session.stale"
        assert core.load_session(directory)["run_id"] == current

    def test_claim_binds_generation_even_without_explicit_run_id(
        self, remote: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        original = core.Git.sync

        def replace_session(git_instance: Any, config: Any, **kwargs: Any) -> None:
            session = core.load_session(directory)
            session["run_id"] = "run-replacement"
            core.save_session(directory, session)
            original(git_instance, config, **kwargs)

        monkeypatch.setattr(core.Git, "sync", replace_session)

        with pytest.raises(core.TaskPilotError) as error:
            core.claim(args(repo, "claim"))

        assert error.value.code == "session.stale"
        assert core.load_session(directory)["run_id"] == "run-replacement"

    def test_save_session_refuses_to_overwrite_new_generation(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        previous = core.load_session(directory)
        current = dict(previous, run_id="run-replacement")
        core.save_session(directory, current)
        previous["claims"]["TASK-0001"] = {"digest": "stale"}

        with pytest.raises(core.TaskPilotError) as error:
            core.save_session(directory, previous, expected_run_id=previous["run_id"])

        assert error.value.code == "session.stale"
        assert core.load_session(directory)["claims"] == {}

    def test_deactivate_preserves_registered_wait_process(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        run_id = core.load_session(directory)["run_id"]
        registry = core.RuntimeRegistry(directory, run_id, session_path=directory / "session.json")
        assert registry.register("sleeping")
        try:
            with pytest.raises(core.TaskPilotError) as error:
                core.deactivate(args(repo, "deactivate"))
            assert error.value.code == "runner.active"
            assert (directory / "session.json").is_file()
            assert (repo / ".git/hooks/post-commit").is_file()
        finally:
            registry.unregister()

        assert core.deactivate(args(repo, "deactivate"))["result"] == "inactive"
        assert not directory.exists()

    def test_deactivate_rechecks_runtime_after_sync(
        self, remote: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        run_id = core.load_session(directory)["run_id"]
        registry = core.RuntimeRegistry(directory, run_id, session_path=directory / "session.json")
        original = core.Git.sync

        def register_during_sync(git_instance: Any, config: Any, **kwargs: Any) -> None:
            assert registry.register("sleeping")
            original(git_instance, config, **kwargs)

        monkeypatch.setattr(core.Git, "sync", register_during_sync)
        try:
            with pytest.raises(core.TaskPilotError) as error:
                core.deactivate(args(repo, "deactivate"))
            assert error.value.code == "runner.active"
            assert (directory / "session.json").is_file()
            assert (repo / ".git/hooks/post-commit").is_file()
        finally:
            registry.unregister()

    def test_cleanup_preserves_inactive_session_with_live_runtime(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        directory = core.state_dir(repo, core.Git(repo))
        session = core.load_session(directory)
        session["active"] = False
        core.save_session(directory, session)
        registry = core.RuntimeRegistry(directory, session["run_id"])
        assert registry.register("sleeping")
        try:
            result = core.cleanup_project(args(repo, "cleanup", dry_run=False))
            assert result == {"result": "preserved", "reason": "runtime.active"}
            assert (directory / "session.json").is_file()
            assert (repo / ".git/hooks/post-commit").is_file()
        finally:
            registry.unregister()


class TestWorktreeIsolation:
    def test_activation_preserves_user_checkout_and_uses_private_hook(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        user_file = repo / "user.txt"
        user_file.write_text("committed baseline\n", encoding="utf-8")
        commit(repo, "test: user baseline")
        git(repo, "push")
        user_file.write_text("user modification\n", encoding="utf-8")
        staged = repo / "staged.txt"
        staged.write_text("user staging\n", encoding="utf-8")
        git(repo, "add", "staged.txt")
        untracked = repo / "untracked.txt"
        untracked.write_text("user untracked\n", encoding="utf-8")
        user_hook = repo / ".git/hooks/post-commit"
        user_hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        user_hook.chmod(0o755)
        before_head = git(repo, "rev-parse", "HEAD")
        before_status = git(repo, "status", "--porcelain")

        result = core.activate(args(repo, "activate"))
        workspace = Path(result["workspace"])
        session = core.load_session(core.state_dir(repo, core.Git(repo)))

        assert result["isolation"] == "worktree"
        assert workspace.is_relative_to(repo / ".git/taskpilot/worktrees")
        assert workspace != repo and workspace.is_dir()
        assert git(repo, "branch", "--show-current") == "main"
        assert git(workspace, "branch", "--show-current") == session["branch"]
        assert git(repo, "rev-parse", "HEAD") == before_head
        assert git(repo, "status", "--porcelain") == before_status
        assert user_file.read_text(encoding="utf-8") == "user modification\n"
        assert git(repo, "show", ":staged.txt") == "user staging"
        assert untracked.read_text(encoding="utf-8") == "user untracked\n"
        assert user_hook.read_text(encoding="utf-8") == "#!/bin/sh\nexit 0\n"
        assert git(repo, "config", "--get", "core.hooksPath", check=False) == ""
        private_hook = core.hook_path(workspace, core.Git(workspace))
        assert private_hook.is_relative_to(repo / ".git/taskpilot/hooks")
        assert core.managed_hook_matches(private_hook, core.state_dir(repo, core.Git(repo)))
        resumed = core.activate(args(repo, "activate"))
        assert resumed["resumed"] == "true"
        assert resumed["workspace"] == str(workspace)
        status = core.status_project(args(repo, "status"))
        assert status["isolation"] == "worktree"
        assert status["user_worktree_clean"] == "false"

    def test_recover_stale_preserves_symlinked_runtime_lock(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        outside = tmp_path / "outside-lock"
        outside.write_text("keep", encoding="utf-8")
        directory = tmp_path / ".git/taskpilot"
        directory.mkdir()
        create_symlink(directory / "runtime.lock", outside)

        result = core.cleanup_project(args(tmp_path, "cleanup", recover_stale=True))

        assert result == {"result": "preserved", "reason": "runtime.symlink"}
        assert (directory / "runtime.lock").is_symlink()
        assert outside.read_text(encoding="utf-8") == "keep"

    def test_start_recovers_deleted_configuration_and_reinitializes(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        workspace = Path(core.activate(args(repo, "activate"))["workspace"])
        delete_taskpilot_and_sync(repo, workspace)
        directory = core.state_dir(repo, core.Git(repo))
        unrelated = repo / "unrelated.txt"
        unrelated.write_text("keep local work\n", encoding="utf-8")
        before_head = git(repo, "rev-parse", "HEAD")
        before_status = git(repo, "status", "--porcelain")

        preview = core.cleanup_project(args(repo, "cleanup", dry_run=True, recover_stale=True))

        assert preview == {"result": "dry-run"}
        assert (directory / "session.json").is_file() and workspace.is_dir()
        assert core.cleanup_project(args(repo, "cleanup")) == {
            "result": "preserved", "reason": "session.active"
        }
        recovered = core.cleanup_project(args(repo, "cleanup", recover_stale=True))
        assert recovered == {"result": "cleaned", "recovered": "true"}
        assert not workspace.exists() and not (directory / "session.json").exists()
        assert git(repo, "rev-parse", "HEAD") == before_head
        assert git(repo, "status", "--porcelain") == before_status
        assert unrelated.read_text(encoding="utf-8") == "keep local work\n"

        core.init_project(args(
            repo, "init", commit=True, tasks=core.DEFAULT_TASKS, status=core.DEFAULT_STATUS
        ))
        activated = core.activate(args(repo, "activate"))

        assert activated["result"] == "active"
        assert (repo / core.DEFAULT_CONFIG).is_file()
        assert (Path(activated["workspace"]) / core.DEFAULT_CONFIG).is_file()
        assert unrelated.read_text(encoding="utf-8") == "keep local work\n"

    def test_recover_stale_preserves_session_while_configuration_exists(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        workspace = Path(core.activate(args(repo, "activate"))["workspace"])

        result = core.cleanup_project(args(repo, "cleanup", recover_stale=True))

        assert result == {"result": "preserved", "reason": "session.active"}
        assert workspace.is_dir()
        assert core.load_session(core.state_dir(repo, core.Git(repo)))["active"] is True

    @pytest.mark.parametrize(("scenario", "reason"), [
        ("dirty", "worktree.dirty"),
        ("unpublished", "worktree.unpublished"),
        ("claimed", "session.claimed"),
        ("private_config", "session.active"),
        ("hook", "hook.modified"),
        ("runtime", "runtime.active"),
    ])
    def test_recover_stale_preserves_any_remaining_task_state(
        self, remote: Path, tmp_path: Path, scenario: str, reason: str
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        workspace = Path(core.activate(args(repo, "activate"))["workspace"])
        delete_taskpilot_and_sync(repo, workspace)
        directory = core.state_dir(repo, core.Git(repo))
        registry = None
        if scenario == "dirty":
            (workspace / "partial.txt").write_text("keep partial work\n", encoding="utf-8")
        elif scenario == "unpublished":
            empty_hooks = tmp_path / "empty-hooks"
            empty_hooks.mkdir()
            git(
                workspace, "-c", f"core.hooksPath={empty_hooks.as_posix()}",
                "commit", "--allow-empty", "-m", "test: unpublished work",
            )
        elif scenario == "claimed":
            session = core.load_session(directory)
            session["claims"]["TASK-0001"] = {"digest": "unfinished"}
            core.save_session(directory, session)
        elif scenario == "private_config":
            private_config = workspace / core.DEFAULT_CONFIG
            private_config.parent.mkdir(parents=True)
            private_config.write_text("keep config\n", encoding="utf-8")
        elif scenario == "hook":
            hook = core.hook_path(workspace, core.Git(workspace))
            hook.write_text(hook.read_text(encoding="utf-8") + "# manual\n", encoding="utf-8")
        else:
            session = core.load_session(directory)
            registry = core.RuntimeRegistry(directory, session["run_id"])
            assert registry.register("sleeping")
        try:
            result = core.cleanup_project(args(repo, "cleanup", recover_stale=True))

            assert result == {"result": "preserved", "reason": reason}
            assert workspace.is_dir() and (directory / "session.json").is_file()
            assert core.load_session(directory)["active"] is True
        finally:
            if registry is not None:
                registry.unregister()

    def test_resume_syncs_only_isolated_workspace_when_profile_changes(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        user_file = repo / "user.txt"
        user_file.write_text("keep local\n", encoding="utf-8")
        before_head = git(repo, "rev-parse", "HEAD")
        before_status = git(repo, "status", "--porcelain")
        before_agents = (repo / "docs/tasks/agents.toml").read_text(encoding="utf-8")
        activated = core.activate(args(repo, "activate"))
        workspace = Path(activated["workspace"])
        writer = clone(remote, "writer", tmp_path)
        (writer / "docs/tasks/agents.toml").write_text(
            'version = 1\ndefault_profile = "alpha"\n\n'
            '[tools.alpha]\nmodels = ["m1"]\n\n'
            '[profiles.alpha]\ntool = "alpha"\nmodels = ["m1"]\nenabled = true\n',
            encoding="utf-8",
        )
        commit(writer, "test: change remote execution profile")
        git(writer, "push")

        with pytest.raises(core.TaskPilotError, match="档案"):
            core.activate(args(repo, "activate"))

        assert (workspace / "docs/tasks/agents.toml").is_file()
        assert (repo / "docs/tasks/agents.toml").read_text(encoding="utf-8") == before_agents
        assert git(repo, "rev-parse", "HEAD") == before_head
        assert git(repo, "status", "--porcelain") == before_status
        assert user_file.read_text(encoding="utf-8") == "keep local\n"
        assert core.load_session(core.state_dir(repo, core.Git(repo)))["active"] is True
        assert core.deactivate(args(repo, "deactivate"))["result"] == "inactive"
        assert git(repo, "rev-parse", "HEAD") == before_head

    def test_remote_sync_and_completion_never_move_user_head(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        user_file = repo / "user.txt"
        user_file.write_text("keep local\n", encoding="utf-8")
        before_head = git(repo, "rev-parse", "HEAD")
        before_tasks = (repo / "docs/tasks/tasks.md").read_text(encoding="utf-8")
        before_status = (repo / "docs/tasks/status.md").read_text(encoding="utf-8")
        activated = core.activate(args(repo, "activate"))
        workspace = Path(activated["workspace"])
        session = core.load_session(core.state_dir(repo, core.Git(repo)))
        writer = clone(remote, "writer", tmp_path)
        (writer / "docs/tasks/tasks.md").write_text(
            "# tasks\nTASK-0001 | 远程隔离任务\nTASK-0002 | 第二个任务\n", encoding="utf-8"
        )
        commit(writer, "test: publish remote task")
        git(writer, "push")

        claimed = core.claim(args(repo, "claim"))

        assert claimed["description"] == "远程隔离任务"
        assert claimed["workspace"] == str(workspace)
        assert (repo / "docs/tasks/tasks.md").read_text(encoding="utf-8") == before_tasks
        assert (repo / "docs/tasks/status.md").read_text(encoding="utf-8") == before_status
        (workspace / "result.txt").write_text("done in isolated worktree\n", encoding="utf-8")
        private_hook = core.hook_path(workspace, core.Git(workspace))
        assert private_hook.is_file()
        business = commit(workspace, "feat: complete isolated task", "Taskpilot-Task: TASK-0001")
        assert private_hook.is_file()
        assert git(workspace, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
        assert git(remote, "show-ref", "--verify", f"refs/heads/{session['branch']}", check=False) == ""
        completed = core.complete(args(repo, "complete", task="TASK-0001", note="隔离验证通过"))
        assert completed["commit"] == business
        assert core.parse_status(workspace / "docs/tasks/status.md")[0].state == "已完成"
        assert (repo / "docs/tasks/status.md").read_text(encoding="utf-8") == before_status
        assert git(repo, "rev-parse", "HEAD") == before_head
        assert user_file.read_text(encoding="utf-8") == "keep local\n"
        assert not (repo / "result.txt").exists()
        assert core.deactivate(args(repo, "deactivate"))["result"] == "inactive"
        assert not workspace.exists()
        assert git(repo, "rev-parse", "HEAD") == before_head
        assert user_file.read_text(encoding="utf-8") == "keep local\n"

    def test_dirty_isolated_worktree_is_preserved_on_deactivate_and_cleanup(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        activated = core.activate(args(repo, "activate"))
        workspace = Path(activated["workspace"])
        dirty = workspace / "partial.txt"
        dirty.write_text("preserve partial work\n", encoding="utf-8")
        directory = core.state_dir(repo, core.Git(repo))

        with pytest.raises(core.TaskPilotError, match="保留会话与现场"):
            core.deactivate(args(repo, "deactivate"))

        assert workspace.is_dir() and dirty.read_text(encoding="utf-8") == "preserve partial work\n"
        assert core.load_session(directory)["active"] is True
        session = core.load_session(directory)
        session["active"] = False
        core.save_session(directory, session)
        assert core.cleanup_project(args(repo, "cleanup")) == {
            "result": "preserved", "reason": "worktree.dirty"
        }
        assert dirty.is_file() and (directory / "session.json").is_file()

    def test_preactivation_signals_publish_remotely_without_moving_user_head(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        before_head = git(repo, "rev-parse", "HEAD")
        before_status = git(repo, "status", "--porcelain")

        stopped = core.stop_project(args(repo, "stop"))

        assert stopped["result"] == "stopped"
        assert stopped["local_applied"] == "false"
        assert core.Git(remote).stop_signal("main") == "stop"
        assert core.status_project(args(repo, "status"))["stopped"] == "true"
        assert git(repo, "rev-parse", "HEAD") == before_head
        assert git(repo, "status", "--porcelain") == before_status
        resumed = core.resume_project(args(repo, "resume"))
        assert resumed["result"] == "resumed"
        assert resumed["local_applied"] == "false"
        assert core.status_project(args(repo, "status"))["stopped"] == "false"
        assert git(repo, "rev-parse", "HEAD") == before_head
        assert git(repo, "status", "--porcelain") == before_status

    def test_isolated_lifecycle_never_runs_user_hooks(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        marker = tmp_path / "user-hook-ran"
        for name in ("post-checkout", "pre-push"):
            hook = repo / f".git/hooks/{name}"
            hook.write_text(
                f"#!/bin/sh\nprintf '{name}\\n' >> '{marker.as_posix()}'\nexit 0\n",
                encoding="utf-8",
            )
            hook.chmod(0o755)

        activated = core.activate(args(repo, "activate"))
        workspace = Path(activated["workspace"])
        assert not marker.exists()
        assert core.claim(args(repo, "claim"))["task"] == "TASK-0001"
        assert not marker.exists()
        (workspace / "result.txt").write_text("done\n", encoding="utf-8")
        commit(workspace, "feat: isolated task", "Taskpilot-Task: TASK-0001")
        assert not marker.exists()
        assert core.stop_project(args(repo, "stop"))["result"] == "stopped"
        assert not marker.exists()

    def test_cleanup_can_remove_worktree_while_cwd_is_inside(
        self, remote: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        activated = core.activate(args(repo, "activate"))
        workspace = Path(activated["workspace"])
        directory = core.state_dir(repo, core.Git(repo))
        session = core.load_session(directory)
        session["active"] = False
        core.save_session(directory, session)
        monkeypatch.chdir(workspace)

        assert core.cleanup_project(args(repo, "cleanup", dry_run=False))["result"] == "cleaned"

        assert not workspace.exists()
        assert Path.cwd() == repo
        assert not (directory / "session.json").exists()

    def test_unpublished_isolated_commit_is_preserved_on_deactivate_and_cleanup(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        activated = core.activate(args(repo, "activate"))
        workspace = Path(activated["workspace"])
        empty_hooks = tmp_path / "empty-hooks"
        empty_hooks.mkdir()
        git(
            workspace, "-c", f"core.hooksPath={empty_hooks.as_posix()}",
            "commit", "--allow-empty", "-m", "test: unpublished isolated commit",
        )
        unpublished = git(workspace, "rev-parse", "HEAD")
        directory = core.state_dir(repo, core.Git(repo))

        with pytest.raises(core.TaskPilotError, match="未同步提交"):
            core.deactivate(args(repo, "deactivate"))

        assert git(workspace, "rev-parse", "HEAD") == unpublished
        assert core.load_session(directory)["active"] is True
        session = core.load_session(directory)
        session["active"] = False
        core.save_session(directory, session)
        assert core.cleanup_project(args(repo, "cleanup")) == {
            "result": "preserved", "reason": "worktree.unpublished"
        }
        assert workspace.is_dir()
        assert git(workspace, "rev-parse", "HEAD") == unpublished
        assert (directory / "session.json").is_file()

    def test_resume_then_activate_allows_primary_branch_that_only_lags_remote(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        writer = clone(remote, "writer", tmp_path)
        (writer / "docs/tasks/tasks.md").write_text(
            "# tasks\nTASK-0001 | 远端更新后的任务\nTASK-0002 | 第二个任务\n", encoding="utf-8"
        )
        commit(writer, "test: advance remote queue")
        git(writer, "push")
        core.stop_project(args(repo, "stop"))
        core.resume_project(args(repo, "resume"))
        before_head = git(repo, "rev-parse", "HEAD")
        before_tasks = (repo / "docs/tasks/tasks.md").read_bytes()
        unrelated = repo / "unrelated.txt"
        unrelated.write_text("keep local work\n", encoding="utf-8")
        before_status = git(repo, "status", "--porcelain")
        assert git(repo, "rev-list", "--left-right", "--count", "HEAD...origin/main") == "0\t3"

        result = core.activate(args(repo, "activate"))
        workspace = Path(result["workspace"])

        assert result["result"] == "active"
        assert git(workspace, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
        assert "远端更新后的任务" in (workspace / "docs/tasks/tasks.md").read_text(encoding="utf-8")
        assert git(repo, "rev-parse", "HEAD") == before_head
        assert (repo / "docs/tasks/tasks.md").read_bytes() == before_tasks
        assert git(repo, "status", "--porcelain") == before_status
        assert unrelated.read_text(encoding="utf-8") == "keep local work\n"

    def test_unpushed_business_commits_do_not_block_isolated_activation(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        (repo / "business.txt").write_text("local business work\n", encoding="utf-8")
        commit(repo, "feat: unpushed business work")
        before_head = git(repo, "rev-parse", "HEAD")

        result = core.activate(args(repo, "activate"))

        assert result["result"] == "active"
        assert not (Path(result["workspace"]) / "business.txt").exists()
        assert (repo / "business.txt").read_text(encoding="utf-8") == "local business work\n"
        assert git(repo, "rev-parse", "HEAD") == before_head

    def test_diverged_branch_with_unpushed_managed_changes_is_rejected(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        writer = clone(remote, "writer", tmp_path)
        (writer / "docs/tasks/tasks.md").write_text(
            "# tasks\nTASK-0001 | 远端任务\nTASK-0002 | 第二个任务\n", encoding="utf-8"
        )
        commit(writer, "test: advance remote queue")
        git(writer, "push")
        tasks = repo / "docs/tasks/tasks.md"
        tasks.write_text("# tasks\nTASK-0001 | local only\nTASK-0002 | 第二个任务\n", encoding="utf-8")
        commit(repo, "test: unpushed managed change")
        before_head = git(repo, "rev-parse", "HEAD")

        with pytest.raises(core.TaskPilotError, match="本地独有.*托管文件变更"):
            core.activate(args(repo, "activate"))

        assert not list((repo / ".git/taskpilot/worktrees").glob("*"))
        assert not (repo / ".git/taskpilot/runner.lock").exists()
        assert git(repo, "rev-parse", "HEAD") == before_head
        assert "local only" in tasks.read_text(encoding="utf-8")

    def test_unrelated_history_is_rejected_without_isolated_baseline(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        git(repo, "checkout", "--orphan", "unrelated-history")
        commit(repo, "test: create unrelated history")
        git(repo, "branch", "--set-upstream-to", "origin/main")
        before_head = git(repo, "rev-parse", "HEAD")

        with pytest.raises(core.TaskPilotError, match="没有共同祖先"):
            core.activate(args(repo, "activate"))

        assert not list((repo / ".git/taskpilot/worktrees").glob("*"))
        assert not (repo / ".git/taskpilot/runner.lock").exists()
        assert git(repo, "rev-parse", "HEAD") == before_head

    def test_unpushed_managed_changes_are_not_used_as_isolated_baseline(
        self, remote: Path, tmp_path: Path
    ) -> None:
        repo = clone(remote, "worker", tmp_path)
        set_isolation(repo, "worktree")
        commit(repo, "test: enable worktree isolation")
        git(repo, "push")
        tasks = repo / "docs/tasks/tasks.md"
        tasks.write_text("# tasks\nTASK-0001 | local only\nTASK-0002 | 第二个任务\n", encoding="utf-8")
        commit(repo, "test: unpushed managed change")

        with pytest.raises(core.TaskPilotError, match="本地独有.*托管文件变更"):
            core.activate(args(repo, "activate"))

        assert not list((repo / ".git/taskpilot/worktrees").glob("*"))
        assert not (repo / ".git/taskpilot/runner.lock").exists()
        assert "local only" in tasks.read_text(encoding="utf-8")
