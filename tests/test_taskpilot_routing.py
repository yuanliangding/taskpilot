"""Capability routing, hard constraints and off-peak schedule contracts."""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "scripts" / "task_runner.py"
SPEC = importlib.util.spec_from_file_location("taskpilot_routing_core", CORE)
assert SPEC is not None and SPEC.loader is not None
core = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = core
SPEC.loader.exec_module(core)
ROUTING_SPEC = importlib.util.spec_from_file_location(
    "taskpilot_routing", ROOT / "scripts" / "task_routing.py"
)
assert ROUTING_SPEC is not None and ROUTING_SPEC.loader is not None
routing = importlib.util.module_from_spec(ROUTING_SPEC)
sys.modules[ROUTING_SPEC.name] = routing
ROUTING_SPEC.loader.exec_module(routing)

AGENTS = """\
version = 1
default_profile = "alpha"

[hosts]
host-a = "alpha"
host-b = "beta"

[tools.alpha]
models = ["m1", "m2"]

[tools.beta]
models = ["m3"]

[capabilities]
backend = "后端"
frontend = "前端"
tests = "测试"

[profiles.alpha]
tool = "alpha"
models = ["m1"]
capabilities = ["backend", "tests"]
enabled = true

[profiles.beta]
tool = "beta"
models = ["m3"]
capabilities = ["frontend", "tests"]
enabled = true
"""


def git(repo: Path, *args: str, check: bool = True) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=check, capture_output=True,
        text=True, encoding="utf-8",
    ).stdout.strip()


def commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-m", message],
        check=True, capture_output=True, text=True,
    )


def args(repo: Path, command: str, **values: object) -> argparse.Namespace:
    base: dict[str, object] = {
        "repo": str(repo), "tasks": "taskpilot/tasks.md", "status": "taskpilot/status.md",
    }
    base.update(values)
    return argparse.Namespace(command=command, **base)


@pytest.fixture
def queue(tmp_path: Path) -> Path:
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
    config_path = seed / core.DEFAULT_CONFIG
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            'isolation = "worktree"', 'isolation = "in-place"'
        ),
        encoding="utf-8",
    )
    (seed / "taskpilot/tasks.md").write_text(
        "# tasks\nTASK-0001 | 后端任务\nTASK-0002 | 前端任务\nTASK-0003 | 通用任务\n",
        encoding="utf-8",
    )
    (seed / "taskpilot/agents.toml").write_text(AGENTS, encoding="utf-8")
    (seed / "taskpilot/routing.toml").write_text("version = 1\n", encoding="utf-8")
    commit(seed, "test: initialize routing queue")
    git(seed, "remote", "add", "origin", str(bare))
    git(seed, "push", "-u", "origin", "main")
    return bare


def clone(remote: Path, name: str, tmp_path: Path) -> Path:
    target = tmp_path / name
    subprocess.run(["git", "clone", str(remote), str(target)], check=True, capture_output=True)
    git(target, "config", "user.name", "TaskPilot Test")
    git(target, "config", "user.email", "taskpilot@example.invalid")
    return target


def activate(repo: Path, monkeypatch: pytest.MonkeyPatch, profile: str) -> None:
    monkeypatch.setenv("TASKPILOT_PROFILE", profile)
    assert core.activate(args(repo, "activate"))["result"] == "active"


def rows(repo: Path) -> list[Any]:
    return core.parse_status(repo / "taskpilot/status.md")


class TestRouteMatching:
    def test_or_within_fields_and_and_across_fields(self, tmp_path: Path) -> None:
        agents = tmp_path / "agents.toml"
        agents.write_text(AGENTS, encoding="utf-8")
        routes = tmp_path / "routing.toml"
        routes.write_text(
            "version = 1\n[tasks.TASK-0001]\ntools = [\"alpha\", \"beta\"]\n"
            "models = [\"m1\"]\ncapabilities = [\"backend\", \"tests\"]\n",
            encoding="utf-8",
        )
        config = routing.load_routing(agents, routes, {"TASK-0001"}, environ={})
        moment = datetime.fromisoformat("2026-11-27T12:00:00+08:00")
        assert routing.evaluate(config.routes["TASK-0001"], config.profile, moment).eligible
        beta = routing.AgentProfile("beta", "beta", frozenset({"m3"}), frozenset({"tests"}), None)
        assert not routing.evaluate(config.routes["TASK-0001"], beta, moment).eligible

    def test_legacy_claim_record_rejects_added_route(self) -> None:
        with pytest.raises(core.TaskPilotError, match="路由"):
            core._validate_claim_route({}, routing.TaskRoute(tools=frozenset({"alpha"})))

    @pytest.mark.parametrize(("field", "reason"), [("tools", "tool"), ("models", "model"), ("capabilities", "capability")])
    def test_empty_constraints_never_match(self, tmp_path: Path, field: str, reason: str) -> None:
        agents = tmp_path / "agents.toml"
        agents.write_text(AGENTS, encoding="utf-8")
        routes = tmp_path / "routing.toml"
        routes.write_text(f"version = 1\n[tasks.TASK-0001]\n{field} = []\n", encoding="utf-8")
        config = routing.load_routing(agents, routes, {"TASK-0001"}, environ={})
        result = routing.evaluate(
            config.routes["TASK-0001"], config.profile,
            datetime.fromisoformat("2026-11-27T12:00:00+08:00"),
        )
        assert not result.eligible and result.reason == reason

    def test_capability_values_are_or_not_and(self, tmp_path: Path) -> None:
        agents = tmp_path / "agents.toml"
        agents.write_text(AGENTS, encoding="utf-8")
        routes = tmp_path / "routing.toml"
        routes.write_text(
            "version = 1\n[tasks.TASK-0001]\ncapabilities = [\"backend\", \"frontend\"]\n",
            encoding="utf-8",
        )
        config = routing.load_routing(agents, routes, {"TASK-0001"}, environ={})
        assert routing.evaluate(
            config.routes["TASK-0001"], config.profile,
            datetime.fromisoformat("2026-11-27T12:00:00+08:00"),
        ).eligible

    def test_profile_resolution_precedence(self, tmp_path: Path) -> None:
        agents = tmp_path / "agents.toml"
        agents.write_text(AGENTS, encoding="utf-8")
        routes = tmp_path / "routing.toml"
        routes.write_text("version = 1\n", encoding="utf-8")
        selected = routing.load_routing(
            agents, routes, set(), environ={"TASKPILOT_HOST": "host-a", "TASKPILOT_PROFILE": "beta"}
        )
        assert selected.profile.name == "beta"
        selected = routing.load_routing(agents, routes, set(), environ={"TASKPILOT_HOST": "host-a"})
        assert selected.profile.name == "alpha"
        selected = routing.load_routing(agents, routes, set(), environ={})
        assert selected.profile.name == "alpha"

    def test_route_digest_is_semantic_and_stable(self, tmp_path: Path) -> None:
        agents = tmp_path / "agents.toml"
        agents.write_text(AGENTS, encoding="utf-8")
        first = tmp_path / "first.toml"
        second = tmp_path / "second.toml"
        first.write_text(
            "version = 1\n[tasks.TASK-0001]\ntools = [\"alpha\", \"beta\"]\ncapabilities = [\"tests\"]\n",
            encoding="utf-8",
        )
        second.write_text(
            "version = 1\n[tasks.TASK-0001]\ncapabilities = [\"tests\"]\ntools = [\"beta\", \"alpha\"]\n",
            encoding="utf-8",
        )
        one = routing.load_routing(agents, first, {"TASK-0001"}, environ={})
        two = routing.load_routing(agents, second, {"TASK-0001"}, environ={})
        assert routing.route_digest(one.routes["TASK-0001"]) == routing.route_digest(two.routes["TASK-0001"])

    @pytest.mark.parametrize(
        ("text", "code"),
        [
            ("version = 2\n", "routing.version"),
            ("version = 1\nunknown = true\n", "routing.schema"),
            ("version = 1\n[tasks.TASK-9999]\n", "routing.reference"),
            ("version = 1\n[tasks.TASK-0001]\ntools = [\"missing\"]\n", "routing.reference"),
            ("version = 1\n[tasks.TASK-0001]\nmodels = [\"missing\"]\n", "routing.reference"),
            ("version = 1\n[tasks.TASK-0001]\ncapabilities = [\"missing\"]\n", "routing.reference"),
            (
                "version = 1\n[tasks.TASK-0001.schedule]\ntimezone = \"Asia/Shanghai\"\n"
                "windows = [{ days = [\"mon\"], start = \"18:00\", end = \"18:00\" }]\n",
                "routing.schedule",
            ),
            (
                "version = 1\n[tasks.TASK-0001.schedule]\ntimezone = \"Missing/Zone\"\nwindows = []\n",
                "routing.timezone",
            ),
        ],
    )
    def test_invalid_routing_fails_closed(self, tmp_path: Path, text: str, code: str) -> None:
        agents = tmp_path / "agents.toml"
        agents.write_text(AGENTS, encoding="utf-8")
        routes = tmp_path / "routing.toml"
        routes.write_text(text, encoding="utf-8")
        with pytest.raises(routing.RoutingError) as caught:
            routing.load_routing(agents, routes, {"TASK-0001"}, environ={})
        assert caught.value.code == code

    def test_missing_profiles_fail_closed(self, tmp_path: Path) -> None:
        routes = tmp_path / "routing.toml"
        routes.write_text("version = 1\n", encoding="utf-8")
        with pytest.raises(routing.RoutingError, match="缺少 agents"):
            routing.load_routing(tmp_path / "agents.toml", routes, set(), environ={})


class TestSchedules:
    def test_cross_midnight_and_full_day_windows(self) -> None:
        overnight = routing.Schedule(
            "Asia/Shanghai",
            (routing.TimeWindow(frozenset({4}), 18 * 60, 8 * 60),),
        )
        assert routing.schedule_allowed(overnight, datetime.fromisoformat("2026-11-28T02:00:00+08:00"))
        assert not routing.schedule_allowed(overnight, datetime.fromisoformat("2026-11-27T12:00:00+08:00"))
        full_day = routing.Schedule(
            "Asia/Shanghai",
            (routing.TimeWindow(frozenset({5, 6}), 0, 24 * 60),),
        )
        assert routing.schedule_allowed(full_day, datetime.fromisoformat("2026-11-29T23:59:00+08:00"))
        assert not routing.schedule_allowed(full_day, datetime.fromisoformat("2026-11-30T00:00:00+08:00"))

    def test_window_boundaries_are_start_inclusive_end_exclusive(self) -> None:
        overnight = routing.Schedule(
            "Asia/Shanghai",
            (routing.TimeWindow(frozenset({4}), 18 * 60, 8 * 60),),
        )
        assert not routing.schedule_allowed(
            overnight, datetime.fromisoformat("2026-11-27T17:59:00+08:00")
        )
        assert routing.schedule_allowed(
            overnight, datetime.fromisoformat("2026-11-27T18:00:00+08:00")
        )
        assert routing.schedule_allowed(
            overnight, datetime.fromisoformat("2026-11-28T07:59:00+08:00")
        )
        assert not routing.schedule_allowed(
            overnight, datetime.fromisoformat("2026-11-28T08:00:00+08:00")
        )

    def test_empty_windows_never_match(self) -> None:
        schedule = routing.Schedule("Asia/Shanghai", ())
        moment = datetime.fromisoformat("2026-11-27T12:00:00+08:00")
        assert not routing.schedule_allowed(schedule, moment)
        assert routing.next_allowed((schedule,), moment) is None

    def test_next_allowed_uses_intersection(self) -> None:
        task = routing.Schedule(
            "Asia/Shanghai",
            (routing.TimeWindow(frozenset(range(7)), 18 * 60, 20 * 60),),
        )
        profile = routing.Schedule(
            "Asia/Shanghai",
            (routing.TimeWindow(frozenset(range(7)), 19 * 60, 21 * 60),),
        )
        moment = datetime.fromisoformat("2026-11-27T17:00:00+08:00")
        assert routing.next_allowed((task, profile), moment) == datetime.fromisoformat(
            "2026-11-27T19:00:00+08:00"
        )

    def test_daylight_saving_uses_zoneinfo(self) -> None:
        schedule = routing.Schedule(
            "America/New_York",
            (routing.TimeWindow(frozenset(range(7)), 90, 210),),
        )
        assert routing.schedule_allowed(schedule, datetime.fromisoformat("2026-03-08T01:45:00-05:00"))
        assert routing.schedule_allowed(schedule, datetime.fromisoformat("2026-03-08T03:15:00-04:00"))
        assert not routing.schedule_allowed(schedule, datetime.fromisoformat("2026-03-08T04:00:00-04:00"))

    def test_next_allowed_handles_spring_gap(self) -> None:
        schedule = routing.Schedule(
            "America/New_York",
            (routing.TimeWindow(frozenset(range(7)), 150, 210),),
        )
        moment = datetime.fromisoformat("2026-03-08T00:00:00-05:00")
        assert routing.next_allowed((schedule,), moment) == datetime.fromisoformat(
            "2026-03-08T03:00:00-04:00"
        )

    def test_next_allowed_handles_repeated_fall_hour(self) -> None:
        schedule = routing.Schedule(
            "America/New_York",
            (routing.TimeWindow(frozenset(range(7)), 75, 105),),
        )
        moment = datetime.fromisoformat("2026-11-01T01:50:00-04:00")
        assert routing.next_allowed((schedule,), moment) == datetime.fromisoformat(
            "2026-11-01T01:15:00-05:00"
        )


class TestRoutingLifecycle:
    def test_two_tools_claim_only_matching_tasks(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        (writer / "taskpilot/routing.toml").write_text(
            "version = 1\n[tasks.TASK-0001]\ntools = [\"alpha\"]\n"
            "[tasks.TASK-0002]\ntools = [\"beta\"]\n",
            encoding="utf-8",
        )
        commit(writer, "test: route by tool")
        git(writer, "push")
        alpha = clone(queue, "alpha", tmp_path)
        beta = clone(queue, "beta", tmp_path)
        activate(alpha, monkeypatch, "alpha")
        activate(beta, monkeypatch, "beta")
        assert core.claim(args(alpha, "claim"))["task"] == "TASK-0001"
        assert core.claim(args(beta, "claim"))["task"] == "TASK-0002"
        core.Git(alpha).sync(core.Config.load(alpha))
        assert {row.task_id for row in rows(alpha)} == {"TASK-0001", "TASK-0002"}

    def test_ineligible_tool_does_not_register(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        (writer / "taskpilot/routing.toml").write_text(
            "version = 1\n[tasks.TASK-0001]\ntools = [\"alpha\"]\n"
            "[tasks.TASK-0002]\ntools = [\"alpha\"]\n"
            "[tasks.TASK-0003]\ntools = [\"alpha\"]\n",
            encoding="utf-8",
        )
        commit(writer, "test: alpha only")
        git(writer, "push")
        beta = clone(queue, "beta", tmp_path)
        activate(beta, monkeypatch, "beta")
        result = core.claim(args(beta, "claim"))
        assert result["result"] == "idle" and result["deferred"] == 3
        assert rows(beta) == []

    def test_model_and_capability_are_hard_constraints(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        (writer / "taskpilot/routing.toml").write_text(
            "version = 1\n[tasks.TASK-0001]\nmodels = [\"m1\"]\n"
            "[tasks.TASK-0002]\ncapabilities = [\"backend\"]\n"
            "[tasks.TASK-0003]\ncapabilities = [\"frontend\"]\n",
            encoding="utf-8",
        )
        commit(writer, "test: route by model and capability")
        git(writer, "push")
        beta = clone(queue, "beta", tmp_path)
        activate(beta, monkeypatch, "beta")
        assert core.claim(args(beta, "claim"))["task"] == "TASK-0003"

    def test_combined_tool_model_and_off_peak_window_controls_claim(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        (writer / "taskpilot/routing.toml").write_text(
            "version = 1\n[tasks.TASK-0001]\ntools = [\"alpha\"]\nmodels = [\"m1\"]\n"
            "[tasks.TASK-0001.schedule]\ntimezone = \"Asia/Shanghai\"\n"
            "windows = [{ days = [\"mon\", \"tue\", \"wed\", \"thu\", \"fri\", \"sat\", \"sun\"], "
            "start = \"18:00\", end = \"20:00\" }]\n"
            "[tasks.TASK-0002]\ntools = [\"beta\"]\nmodels = [\"m1\"]\n"
            "[tasks.TASK-0003]\ntools = [\"alpha\"]\nmodels = [\"m2\"]\n",
            encoding="utf-8",
        )
        commit(writer, "test: combined tool model and off-peak route")
        git(writer, "push")
        alpha = clone(queue, "alpha", tmp_path)
        beta = clone(queue, "beta", tmp_path)
        activate(alpha, monkeypatch, "alpha")
        activate(beta, monkeypatch, "beta")
        monkeypatch.setattr(
            core, "current_time", lambda: datetime.fromisoformat("2026-11-27T12:00:00+08:00")
        )
        alpha_result = core.claim(args(alpha, "claim"))
        beta_result = core.claim(args(beta, "claim"))
        assert alpha_result["result"] == "idle" and alpha_result["deferred"] == 3
        assert alpha_result["next_retry_after"] == 6 * 60 * 60
        assert beta_result["result"] == "idle" and beta_result["deferred"] == 3
        assert rows(alpha) == [] and rows(beta) == []
        monkeypatch.setattr(
            core, "current_time", lambda: datetime.fromisoformat("2026-11-27T19:00:00+08:00")
        )
        assert core.claim(args(alpha, "claim"))["task"] == "TASK-0001"
        assert core.claim(args(beta, "claim"))["result"] == "idle"

    def test_schedule_defers_without_registration_then_opens(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        (writer / "taskpilot/routing.toml").write_text(
            "version = 1\n[tasks.TASK-0001.schedule]\ntimezone = \"Asia/Shanghai\"\n"
            "windows = [{ days = [\"mon\", \"tue\", \"wed\", \"thu\", \"fri\", \"sat\", \"sun\"], "
            "start = \"18:00\", end = \"20:00\" }]\n"
            "[tasks.TASK-0002]\ntools = [\"beta\"]\n[tasks.TASK-0003]\ntools = [\"beta\"]\n",
            encoding="utf-8",
        )
        commit(writer, "test: off peak task")
        git(writer, "push")
        alpha = clone(queue, "alpha", tmp_path)
        activate(alpha, monkeypatch, "alpha")
        monkeypatch.setattr(core, "current_time", lambda: datetime.fromisoformat("2026-11-27T12:00:00+08:00"))
        result = core.claim(args(alpha, "claim"))
        assert result["result"] == "idle" and result["next_retry_after"] > 0
        assert rows(alpha) == []
        monkeypatch.setattr(core, "current_time", lambda: datetime.fromisoformat("2026-11-27T19:00:00+08:00"))
        assert core.claim(args(alpha, "claim"))["task"] == "TASK-0001"

    def test_window_closing_between_registration_and_claim_withdraws(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        (writer / "taskpilot/routing.toml").write_text(
            "version = 1\n[tasks.TASK-0001.schedule]\ntimezone = \"Asia/Shanghai\"\n"
            "windows = [{ days = [\"mon\", \"tue\", \"wed\", \"thu\", \"fri\", \"sat\", \"sun\"], "
            "start = \"18:00\", end = \"20:00\" }]\n"
            "[tasks.TASK-0002]\ntools = [\"beta\"]\n[tasks.TASK-0003]\ntools = [\"beta\"]\n",
            encoding="utf-8",
        )
        commit(writer, "test: closing window")
        git(writer, "push")
        alpha = clone(queue, "alpha", tmp_path)
        activate(alpha, monkeypatch, "alpha")
        moments = iter([
            datetime.fromisoformat("2026-11-27T19:00:00+08:00"),
            datetime.fromisoformat("2026-11-27T19:00:00+08:00"),
            datetime.fromisoformat("2026-11-27T21:00:00+08:00"),
        ])
        monkeypatch.setattr(core, "current_time", lambda: next(moments))
        assert core.claim(args(alpha, "claim"))["result"] == "idle"
        assert rows(alpha) == []

    def test_route_change_blocks_resume_and_complete_but_allows_fail(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        (writer / "taskpilot/routing.toml").write_text(
            "version = 1\n[tasks.TASK-0001]\ntools = [\"alpha\"]\n"
            "[tasks.TASK-0002]\ntools = [\"beta\"]\n[tasks.TASK-0003]\ntools = [\"beta\"]\n",
            encoding="utf-8",
        )
        commit(writer, "test: initial route")
        git(writer, "push")
        alpha = clone(queue, "alpha", tmp_path)
        activate(alpha, monkeypatch, "alpha")
        assert core.claim(args(alpha, "claim"))["task"] == "TASK-0001"
        (writer / "taskpilot/routing.toml").write_text(
            "version = 1\n[tasks.TASK-0001]\ntools = [\"beta\"]\n"
            "[tasks.TASK-0002]\ntools = [\"beta\"]\n[tasks.TASK-0003]\ntools = [\"beta\"]\n",
            encoding="utf-8",
        )
        commit(writer, "test: change route")
        git(writer, "pull", "--rebase")
        git(writer, "push")
        with pytest.raises(core.TaskPilotError, match="路由"):
            core.claim(args(alpha, "claim"))
        (alpha / "result.txt").write_text("done\n", encoding="utf-8")
        git(alpha, "add", "result.txt")
        subprocess.run(
            ["git", "-C", str(alpha), "commit", "-m", "feat: implement", "-m", "Taskpilot-Task: TASK-0001"],
            check=True, capture_output=True, text=True,
        )
        with pytest.raises(core.TaskPilotError, match="路由"):
            core.complete(args(alpha, "complete", task="TASK-0001", note=None))
        assert core.fail(args(alpha, "fail", task="TASK-0001", reason="路由变化"))["result"] == "failed"

    def test_route_cas_competition_reloads_constraints(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        (writer / "taskpilot/routing.toml").write_text(
            "version = 1\n[tasks.TASK-0001]\ntools = [\"alpha\"]\n"
            "[tasks.TASK-0002]\ntools = [\"beta\"]\n[tasks.TASK-0003]\ntools = [\"beta\"]\n",
            encoding="utf-8",
        )
        commit(writer, "test: initial route")
        git(writer, "push")
        alpha = clone(queue, "alpha", tmp_path)
        activate(alpha, monkeypatch, "alpha")
        original = core.Git.publish_status
        injected = False

        def advance_remote(git_instance: Any, *values: object, **kwargs: object) -> str | None:
            nonlocal injected
            if not injected:
                injected = True
                (writer / "taskpilot/routing.toml").write_text(
                    "version = 1\n[tasks.TASK-0001]\ntools = [\"beta\"]\n"
                    "[tasks.TASK-0002]\ntools = [\"beta\"]\n[tasks.TASK-0003]\ntools = [\"beta\"]\n",
                    encoding="utf-8",
                )
                commit(writer, "test: change route during claim")
                git(writer, "pull", "--rebase")
                git(writer, "push")
            return original(git_instance, *values, **kwargs)

        monkeypatch.setattr(core.Git, "publish_status", advance_remote)
        assert core.claim(args(alpha, "claim"))["result"] == "idle"
        assert rows(alpha) == []

    @pytest.mark.parametrize("change", ["agents", "delete"])
    def test_profile_change_during_claim_withdraws_and_stops(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        (writer / "taskpilot/routing.toml").write_text(
            "version = 1\n[tasks.TASK-0001]\ntools = [\"alpha\"]\n"
            "[tasks.TASK-0002]\ntools = [\"beta\"]\n[tasks.TASK-0003]\ntools = [\"beta\"]\n",
            encoding="utf-8",
        )
        commit(writer, "test: initial route")
        git(writer, "push")
        alpha = clone(queue, "alpha", tmp_path)
        activate(alpha, monkeypatch, "alpha")
        original = core.Git.publish_status
        calls = 0

        def change_profile(git_instance: Any, *values: object, **kwargs: object) -> str | None:
            nonlocal calls
            calls += 1
            if calls == 2:
                if change == "agents":
                    (writer / "taskpilot/agents.toml").write_text(
                        AGENTS.replace('capabilities = ["backend", "tests"]', 'capabilities = ["backend"]'),
                        encoding="utf-8",
                    )
                else:
                    (writer / "taskpilot/agents.toml").unlink()
                    (writer / "taskpilot/routing.toml").unlink()
                commit(writer, "test: change profile during claim")
                git(writer, "pull", "--rebase")
                git(writer, "push")
            return original(git_instance, *values, **kwargs)

        monkeypatch.setattr(core.Git, "publish_status", change_profile)
        with pytest.raises(core.TaskPilotError, match="档案"):
            core.claim(args(alpha, "claim"))
        assert rows(alpha) == []

    def test_profile_change_requires_reactivation(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        alpha = clone(queue, "alpha", tmp_path)
        activate(alpha, monkeypatch, "alpha")
        (writer / "taskpilot/agents.toml").write_text(
            AGENTS.replace('capabilities = ["backend", "tests"]', 'capabilities = ["backend"]'),
            encoding="utf-8",
        )
        commit(writer, "test: change profile")
        git(writer, "push")
        with pytest.raises(core.TaskPilotError, match="档案"):
            core.activate(args(alpha, "activate"))
        assert core.deactivate(args(alpha, "deactivate"))["result"] == "inactive"
        assert core.activate(args(alpha, "activate"))["result"] == "active"

    def test_wait_uses_next_schedule_opening(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        (writer / "taskpilot/routing.toml").write_text(
            "version = 1\n[tasks.TASK-0001.schedule]\ntimezone = \"Asia/Shanghai\"\n"
            "windows = [{ days = [\"mon\", \"tue\", \"wed\", \"thu\", \"fri\", \"sat\", \"sun\"], "
            "start = \"18:00\", end = \"20:00\" }]\n"
            "[tasks.TASK-0002]\ntools = [\"beta\"]\n[tasks.TASK-0003]\ntools = [\"beta\"]\n",
            encoding="utf-8",
        )
        commit(writer, "test: wait for window")
        git(writer, "push")
        alpha = clone(queue, "alpha", tmp_path)
        activate(alpha, monkeypatch, "alpha")
        monkeypatch.setattr(core, "current_time", lambda: datetime.fromisoformat("2026-11-27T17:59:00+08:00"))
        clock = [0.0]
        sleeps: list[float] = []
        monkeypatch.setattr(core.time, "monotonic", lambda: clock[0])

        def advance_clock(seconds: float) -> None:
            if seconds != core.LOCAL_STOP_INTERVAL:
                return
            sleeps.append(seconds)
            clock[0] += seconds
            if clock[0] >= 60:
                raise StopIteration

        monkeypatch.setattr(core.time, "sleep", advance_clock)
        with pytest.raises(StopIteration):
            core.wait_for_tasks(args(alpha, "wait", minutes=2))
        assert sleeps
        assert set(sleeps) == {core.LOCAL_STOP_INTERVAL}
        assert sum(sleeps) == pytest.approx(60)

    def test_custom_paths_create_sidecars_and_ignored_sidecars_are_rejected(self, tmp_path: Path) -> None:
        git(tmp_path, "init")
        core.init_project(args(
            tmp_path, "init", tasks="docs/queue/tasks.md", status="docs/queue/status.md",
        ))
        assert (tmp_path / "docs/queue/agents.toml").is_file()
        assert (tmp_path / "docs/queue/routing.toml").is_file()
        assert (tmp_path / "docs/queue/README.md").is_file()
        assert (tmp_path / "docs/queue/AGENTS.md").is_file()
        assert (tmp_path / core.DEFAULT_CONFIG).is_file()
        assert not (tmp_path / ".taskpilot.toml").exists()
        config = core.Config.load(tmp_path)
        assert config.agents == tmp_path / "docs/queue/agents.toml"
        ignored = tmp_path / "ignored"
        ignored.mkdir()
        (tmp_path / ".gitignore").write_text("ignored/\n", encoding="utf-8")
        with pytest.raises(core.TaskPilotError, match="忽略"):
            core.init_project(args(
                tmp_path, "init", tasks="ignored/tasks.md", status="ignored/status.md",
            ))

    def test_project_without_sidecars_keeps_legacy_behavior(
        self, queue: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        writer = clone(queue, "writer", tmp_path)
        (writer / "taskpilot/agents.toml").unlink()
        (writer / "taskpilot/routing.toml").unlink()
        (writer / ".gitignore").write_text("taskpilot/*.toml\n", encoding="utf-8")
        commit(writer, "test: remove optional routing")
        git(writer, "push")
        repo = clone(queue, "legacy", tmp_path)
        assert core.activate(args(repo, "activate"))["result"] == "active"
        assert core.claim(args(repo, "claim"))["task"] == "TASK-0001"
