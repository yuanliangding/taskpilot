"""Host-neutral capability profiles, task routing and time windows."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
DAY_NAMES = tuple(DAYS)
EMPTY_ROUTE_DIGEST = hashlib.sha256(b"{}").hexdigest()


class RoutingError(ValueError):
    """A validated routing configuration failure."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class TimeWindow:
    days: frozenset[int]
    start: int
    end: int

    def active(self, local: datetime) -> bool:
        minute = local.hour * 60 + local.minute
        if self.start < self.end:
            return local.weekday() in self.days and self.start <= minute < self.end
        if self.start > self.end:
            return (
                local.weekday() in self.days and minute >= self.start
            ) or (
                (local.weekday() - 1) % 7 in self.days and minute < self.end
            )
        return False


@dataclass(frozen=True)
class Schedule:
    timezone: str
    windows: tuple[TimeWindow, ...]

    def allowed(self, moment: datetime) -> bool:
        local = moment.astimezone(self.zone())
        return any(window.active(local) for window in self.windows)

    def zone(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise RoutingError("routing.timezone", f"未知时区：{self.timezone}") from exc


@dataclass(frozen=True)
class AgentProfile:
    name: str
    tool: str
    models: frozenset[str]
    capabilities: frozenset[str]
    schedule: Schedule | None
    enabled: bool = True
    unconstrained: bool = False


@dataclass(frozen=True)
class TaskRoute:
    tools: frozenset[str] | None = None
    models: frozenset[str] | None = None
    capabilities: frozenset[str] | None = None
    schedule: Schedule | None = None


@dataclass(frozen=True)
class Eligibility:
    eligible: bool
    reason: str
    next_at: datetime | None = None


@dataclass(frozen=True)
class RoutingConfig:
    routes: Mapping[str, TaskRoute]
    profile: AgentProfile
    profile_digest: str


def _table(value: Any, key: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise RoutingError("routing.schema", f"{key} 必须是 TOML 表")
    return value


def _keys(data: Mapping[str, Any], allowed: set[str], key: str) -> None:
    unknown = set(data) - allowed
    if unknown:
        raise RoutingError("routing.schema", f"{key} 含未知字段：{sorted(unknown)[0]}")


def _name(value: Any, key: str) -> str:
    if not isinstance(value, str) or NAME.fullmatch(value) is None:
        raise RoutingError("routing.schema", f"{key} 必须是有效标识符")
    return value


def _names(value: Any, key: str) -> frozenset[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise RoutingError("routing.schema", f"{key} 必须是非空字符串数组")
    if len(value) != len(set(value)):
        raise RoutingError("routing.schema", f"{key} 不能包含重复值")
    return frozenset(value)


def _clock(value: Any, key: str) -> int:
    if not isinstance(value, str) or re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00", value) is None:
        raise RoutingError("routing.schedule", f"{key} 必须是 HH:MM 或 24:00")
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def _schedule(value: Any, key: str) -> Schedule:
    data = _table(value, key)
    _keys(data, {"timezone", "windows"}, key)
    timezone = data.get("timezone", "localtime")
    if not isinstance(timezone, str) or not timezone:
        raise RoutingError("routing.schedule", f"{key}.timezone 必须是非空字符串")
    if timezone != "localtime":
        try:
            ZoneInfo(timezone)
        except ZoneInfoNotFoundError as exc:
            raise RoutingError("routing.timezone", f"未知时区：{timezone}") from exc
    raw_windows = data.get("windows")
    if not isinstance(raw_windows, list):
        raise RoutingError("routing.schedule", f"{key}.windows 必须是数组")
    windows: list[TimeWindow] = []
    for index, raw in enumerate(raw_windows):
        item_key = f"{key}.windows[{index}]"
        item = _table(raw, item_key)
        _keys(item, {"days", "start", "end"}, item_key)
        days = _names(item.get("days"), f"{item_key}.days")
        if not days or not set(days) <= set(DAY_NAMES):
            raise RoutingError("routing.schedule", f"{item_key}.days 含未知星期")
        start = _clock(item.get("start"), f"{item_key}.start")
        end = _clock(item.get("end"), f"{item_key}.end")
        if start == end:
            raise RoutingError("routing.schedule", f"{item_key} 的开始和结束时间不能相同")
        windows.append(TimeWindow(frozenset(DAYS[day] for day in days), start, end))
    if not windows:
        return Schedule(timezone, ())
    return Schedule(timezone, tuple(sorted(windows, key=lambda item: (sorted(item.days), item.start, item.end))))


def schedule_allowed(schedule: Schedule | None, moment: datetime) -> bool:
    if schedule is None:
        return True
    if schedule.timezone == "localtime":
        return any(window.active(moment) for window in schedule.windows)
    return schedule.allowed(moment)


def next_allowed(schedules: tuple[Schedule | None, ...], moment: datetime) -> datetime | None:
    active = [schedule for schedule in schedules if schedule is not None]
    if (
        not active
        or any(not schedule.windows for schedule in active)
        or all(schedule_allowed(schedule, moment) for schedule in active)
    ):
        return None
    # Scan on the UTC timeline so nonexistent and repeated local times are both
    # handled by zoneinfo rather than by constructing ambiguous wall clocks.
    start = moment.astimezone(UTC)
    for offset in range(8 * 24 * 60 + 1):
        candidate = (start + timedelta(minutes=offset)).astimezone(moment.tzinfo)
        if all(schedule_allowed(schedule, candidate) for schedule in active):
            return candidate
    return None


def _read(path: Path, label: str) -> dict[str, Any]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RoutingError("routing.missing", f"缺少路由配置：{path.name}") from exc
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise RoutingError("routing.invalid", f"{label} 无法读取：{exc}") from exc
    return _table(data, label)


def _version(data: Mapping[str, Any], label: str) -> None:
    if data.get("version") != 1:
        raise RoutingError("routing.version", f"{label} 的 version 必须为 1")


def _catalog(value: Any, key: str) -> dict[str, frozenset[str]]:
    raw = _table(value, key)
    result: dict[str, frozenset[str]] = {}
    for name, item in raw.items():
        _name(name, f"{key}.{name}")
        table = _table(item, f"{key}.{name}")
        _keys(table, {"models"}, f"{key}.{name}")
        result[name] = _names(table.get("models", []), f"{key}.{name}.models")
    return result


def _profile_digest(profile: AgentProfile) -> str:
    schedule = None
    if profile.schedule is not None:
        schedule = {
            "timezone": profile.schedule.timezone,
            "windows": sorted(
                ([DAY_NAMES[day] for day in window.days], window.start, window.end)
                for window in profile.schedule.windows
            ),
        }
    value = {
        "name": profile.name,
        "tool": profile.tool,
        "models": sorted(profile.models),
        "capabilities": sorted(profile.capabilities),
        "schedule": schedule,
        "enabled": profile.enabled,
        "unconstrained": profile.unconstrained,
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def route_digest(route: TaskRoute) -> str:
    schedule = None
    if route.schedule is not None:
        schedule = {
            "timezone": route.schedule.timezone,
            "windows": sorted(
                ([DAY_NAMES[day] for day in window.days], window.start, window.end)
                for window in route.schedule.windows
            ),
        }
    value = {
        "tools": None if route.tools is None else sorted(route.tools),
        "models": None if route.models is None else sorted(route.models),
        "capabilities": None if route.capabilities is None else sorted(route.capabilities),
        "schedule": schedule,
    }
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _load_agents(path: Path) -> tuple[dict[str, AgentProfile], dict[str, str], str | None]:
    data = _read(path, "agents")
    _version(data, "agents")
    _keys(data, {"version", "default_profile", "hosts", "tools", "capabilities", "profiles"}, "agents")
    tools = _catalog(data.get("tools", {}), "tools")
    capabilities = _table(data.get("capabilities", {}), "capabilities")
    for name, description in capabilities.items():
        _name(name, f"capabilities.{name}")
        if not isinstance(description, str) or not description:
            raise RoutingError("routing.schema", f"capabilities.{name} 必须是非空字符串")
    raw_profiles = _table(data.get("profiles", {}), "profiles")
    profiles: dict[str, AgentProfile] = {}
    for name, raw in raw_profiles.items():
        _name(name, f"profiles.{name}")
        key = f"profiles.{name}"
        item = _table(raw, key)
        _keys(item, {"tool", "models", "capabilities", "enabled", "schedule"}, key)
        tool = _name(item.get("tool"), f"{key}.tool")
        if tool not in tools:
            raise RoutingError("routing.reference", f"{key} 引用未知工具：{tool}")
        models = _names(item.get("models", sorted(tools[tool])), f"{key}.models")
        if not models <= tools[tool]:
            raise RoutingError("routing.reference", f"{key} 引用未知模型：{sorted(models - tools[tool])[0]}")
        skills = _names(item.get("capabilities", []), f"{key}.capabilities")
        if not skills <= set(capabilities):
            raise RoutingError("routing.reference", f"{key} 引用未知能力：{sorted(skills - set(capabilities))[0]}")
        enabled = item.get("enabled", True)
        if type(enabled) is not bool:
            raise RoutingError("routing.schema", f"{key}.enabled 必须是布尔值")
        schedule = _schedule(item["schedule"], f"{key}.schedule") if "schedule" in item else None
        profiles[name] = AgentProfile(name, tool, models, skills, schedule, enabled)
    hosts_raw = _table(data.get("hosts", {}), "hosts")
    hosts: dict[str, str] = {}
    for host, profile in hosts_raw.items():
        _name(host, f"hosts.{host}")
        if not isinstance(profile, str) or profile not in profiles:
            raise RoutingError("routing.reference", f"hosts.{host} 引用未知档案：{profile}")
        hosts[host] = profile
    default = data.get("default_profile")
    if default is not None and (not isinstance(default, str) or default not in profiles):
        raise RoutingError("routing.reference", f"default_profile 引用未知档案：{default}")
    return profiles, hosts, default


def _load_routes(path: Path, tasks: set[str], tools: Mapping[str, frozenset[str]], capabilities: Mapping[str, Any]) -> dict[str, TaskRoute]:
    data = _read(path, "routing")
    _version(data, "routing")
    _keys(data, {"version", "tasks"}, "routing")
    raw_tasks = _table(data.get("tasks", {}), "tasks")
    unknown = set(raw_tasks) - tasks
    if unknown:
        raise RoutingError("routing.reference", f"路由配置含未知任务：{sorted(unknown)[0]}")
    all_models = set().union(*tools.values()) if tools else set()
    routes: dict[str, TaskRoute] = {}
    for task_id, raw in raw_tasks.items():
        key = f"tasks.{task_id}"
        item = _table(raw, key)
        _keys(item, {"tools", "models", "capabilities", "schedule"}, key)
        route_tools = _names(item["tools"], f"{key}.tools") if "tools" in item else None
        if route_tools is not None and not route_tools <= set(tools):
            raise RoutingError("routing.reference", f"{key} 引用未知工具：{sorted(route_tools - set(tools))[0]}")
        models = _names(item["models"], f"{key}.models") if "models" in item else None
        if models is not None and not models <= all_models:
            raise RoutingError("routing.reference", f"{key} 引用未知模型：{sorted(models - all_models)[0]}")
        skills = _names(item["capabilities"], f"{key}.capabilities") if "capabilities" in item else None
        if skills is not None and not skills <= set(capabilities):
            raise RoutingError("routing.reference", f"{key} 引用未知能力：{sorted(skills - set(capabilities))[0]}")
        schedule = _schedule(item["schedule"], f"{key}.schedule") if "schedule" in item else None
        routes[task_id] = TaskRoute(route_tools, models, skills, schedule)
    return routes


def load_routing(
    agents_path: Path,
    routing_path: Path,
    task_ids: set[str],
    environ: Mapping[str, str] | None = None,
    profile_name: str | None = None,
) -> RoutingConfig:
    env = os.environ if environ is None else environ
    agents_exists = agents_path.exists()
    routes_exist = routing_path.exists()
    if not agents_exists and not routes_exist:
        profile = AgentProfile("-", "-", frozenset(), frozenset(), None, unconstrained=True)
        return RoutingConfig({}, profile, _profile_digest(profile))
    if not agents_exists:
        raise RoutingError("routing.missing", "存在任务路由但缺少 agents.toml")
    profiles, hosts, default = _load_agents(agents_path)
    data = _read(agents_path, "agents")
    tools = _catalog(data.get("tools", {}), "tools")
    capabilities = _table(data.get("capabilities", {}), "capabilities")
    routes = _load_routes(routing_path, task_ids, tools, capabilities) if routes_exist else {}
    requested = profile_name or env.get("TASKPILOT_PROFILE")
    if requested is None and env.get("TASKPILOT_HOST"):
        requested = hosts.get(env["TASKPILOT_HOST"])
        if requested is None:
            raise RoutingError("routing.profile", f"宿主未映射执行档案：{env['TASKPILOT_HOST']}")
    if requested is None:
        requested = default
    enabled = [name for name, profile in profiles.items() if profile.enabled]
    if requested is None and len(enabled) == 1:
        requested = enabled[0]
    if requested is None:
        raise RoutingError("routing.profile", "无法确定执行档案，请设置 TASKPILOT_PROFILE 或 default_profile")
    if requested not in profiles:
        raise RoutingError("routing.profile", f"未知执行档案：{requested}")
    profile = profiles[requested]
    if not profile.enabled:
        raise RoutingError("routing.profile", f"执行档案已停用：{requested}")
    return RoutingConfig(routes, profile, _profile_digest(profile))


def evaluate(route: TaskRoute, profile: AgentProfile, moment: datetime) -> Eligibility:
    if profile.unconstrained:
        if any(value is not None for value in (route.tools, route.models, route.capabilities)) or route.schedule is not None:
            return Eligibility(False, "unconstrained")
        return Eligibility(True, "eligible")
    if route.tools is not None and profile.tool not in route.tools:
        return Eligibility(False, "tool")
    if route.models is not None and not profile.models.intersection(route.models):
        return Eligibility(False, "model")
    if route.capabilities is not None and (
        not route.capabilities or not profile.capabilities.intersection(route.capabilities)
    ):
        return Eligibility(False, "capability")
    schedules = (route.schedule, profile.schedule)
    if not all(schedule_allowed(schedule, moment) for schedule in schedules):
        return Eligibility(False, "schedule", next_allowed(schedules, moment))
    return Eligibility(True, "eligible")
