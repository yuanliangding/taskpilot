"""TaskPilot core contracts and temporary-remote integration tests.

Author: TaskPilot contributors
"""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "scripts" / "task_runner.py"
SPEC = importlib.util.spec_from_file_location("taskpilot_core", CORE)
assert SPEC is not None and SPEC.loader is not None
core = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = core
SPEC.loader.exec_module(core)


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


def status_rows(repo: Path) -> list[Any]:
    return core.parse_status(repo / "docs/tasks/status.md")


class TestFormats:
    def test_task_and_status_round_trip(self, tmp_path: Path) -> None:
        tasks = tmp_path / "tasks.md"
        tasks.write_text("# comment\nTASK-0001 | 做一件事\n", encoding="utf-8")
        parsed = core.parse_tasks(tasks)
        assert parsed[0].digest == core.hashlib.sha256("做一件事".encode()).hexdigest()
        rows = [core.Status("TASK-0001", "已完成", core.now(), core.now(), "abc1234", "agent@host:id", "通过")]
        output = tmp_path / "status.md"
        output.write_text(core.render_status(rows), encoding="utf-8")
        assert core.parse_status(output) == rows
        assert core.datetime.fromisoformat(rows[0].started).tzinfo is not None

    @pytest.mark.parametrize("text", ["TASK-1 | bad\n", "TASK-0001 | a | b\n", "TASK-0001 |\n"])
    def test_invalid_task_lines(self, tmp_path: Path, text: str) -> None:
        path = tmp_path / "tasks.md"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(core.TaskPilotError, match="格式"):
            core.parse_tasks(path)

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
        (tmp_path / core.CONFIG_NAME).write_text(
            template.replace('"docs/tasks/tasks.md"', '"../outside.md"'), encoding="utf-8"
        )
        with pytest.raises(core.TaskPilotError, match="仓库内"):
            core.Config.load(tmp_path)
        (tmp_path / core.CONFIG_NAME).write_text(
            template.replace("require_clean_worktree = true", "require_clean_worktree = false"),
            encoding="utf-8",
        )
        with pytest.raises(core.TaskPilotError, match="true"):
            core.Config.load(tmp_path)

    def test_init_refuses_overwrite(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        core.init_project(args(tmp_path, "init"))
        with pytest.raises(core.TaskPilotError, match="拒绝覆盖"):
            core.init_project(args(tmp_path, "init"))

    def test_fail_requires_reason(self) -> None:
        with pytest.raises(SystemExit):
            core.parser().parse_args(["fail", "TASK-0001"])


class TestLifecycle:
    def test_claim_business_commit_complete_and_idle(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        before_claim = int(git(repo, "rev-list", "--count", "HEAD"))
        claimed = core.claim(args(repo, "claim"))
        assert claimed["task"] == "TASK-0001"
        assert int(git(repo, "rev-list", "--count", "HEAD")) == before_claim + 1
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
        assert core.claim(args(repo, "claim"))["result"] == "idle"
        assert core.retry(args(repo, "retry", task="TASK-0002"))["result"] == "retried"
        assert status_rows(repo)[1].state == "待执行"
        assert core.deactivate(args(repo, "deactivate"))["result"] == "inactive"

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
        assert status_rows(repo)[0].state == "执行中"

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
        assert status_rows(repo)[0].state == "执行中"

    @pytest.mark.parametrize("marker", ["rebase-merge", "rebase-apply"])
    def test_fail_rejects_active_rebase_directory(self, remote: Path, tmp_path: Path, marker: str) -> None:
        repo = clone(remote, "worker", tmp_path)
        activate(repo)
        core.claim(args(repo, "claim"))
        (repo / ".git" / marker).mkdir()
        with pytest.raises(core.TaskPilotError, match="尚未结束"):
            core.fail(args(repo, "fail", task="TASK-0001", reason="拒绝失败"))
        assert status_rows(repo)[0].state == "执行中"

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

    def test_dirty_worktree_and_existing_hook_are_rejected(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        (repo / "dirty.txt").write_text("dirty\n", encoding="utf-8")
        with pytest.raises(core.TaskPilotError, match="不干净"):
            activate(repo)
        (repo / "dirty.txt").unlink()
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
        assert core.claim(args(repo, "claim"))["result"] == "claimed"

    def test_wait_detects_remote_stop_after_fetch(self, remote: Path, tmp_path: Path, monkeypatch) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        activate(repo)
        git(writer, "commit", "--allow-empty", "-m", "chore: pause", "-m", "Taskpilot: stop")
        git(writer, "push")
        clock = iter((0.0, 61.0))
        monkeypatch.setattr(core.time, "monotonic", lambda: next(clock))
        monkeypatch.setattr(core.time, "sleep", lambda _seconds: None)
        assert core.wait_for_tasks(args(repo, "wait", minutes=1))["result"] == "stopped"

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
        assert status_rows(repo)[0].state == "执行中"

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
        assert sum(row.state == "执行中" and row.task_id == "TASK-0001" for row in rows) == 1

    def test_non_fast_forward_push_rebases_and_retries(self, remote: Path, tmp_path: Path) -> None:
        repo = clone(remote, "worker", tmp_path)
        writer = clone(remote, "writer", tmp_path)
        (repo / "local.txt").write_text("local\n", encoding="utf-8")
        commit(repo, "feat: local change")
        (writer / "remote.txt").write_text("remote\n", encoding="utf-8")
        remote_commit = commit(writer, "feat: remote change")
        git(writer, "push")
        core.Git(repo).push(core.Config.load(repo))
        assert git(repo, "rev-parse", "HEAD") == git(remote, "rev-parse", "main")
        git(repo, "merge-base", "--is-ancestor", remote_commit, "HEAD")
        assert (repo / "local.txt").is_file() and (repo / "remote.txt").is_file()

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

    def test_core_has_no_host_or_project_dependencies(self) -> None:
        text = CORE.read_text(encoding="utf-8")
        for forbidden in ("TrustedPDE", "Qoder", "Cursor", "gate-quick", "frontend/"):
            assert forbidden not in text
