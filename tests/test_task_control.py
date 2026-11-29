"""Local runtime identity and process ownership tests."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTROL = ROOT / "scripts" / "task_control.py"
SPEC = importlib.util.spec_from_file_location("taskpilot_control", CONTROL)
assert SPEC is not None and SPEC.loader is not None
control = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = control
SPEC.loader.exec_module(control)


def test_process_identity_is_stable_for_current_process() -> None:
    identity = control.process_identity()

    assert identity is not None
    assert identity["pid"] == os.getpid()
    assert identity["started"]
    assert identity["executable"]
    assert control.same_process(identity)


def test_runtime_registry_tracks_heartbeat_and_unregisters(tmp_path: Path) -> None:
    registry = control.RuntimeRegistry(tmp_path, "run-1")

    assert registry.register("starting")
    running = control.runtime_status(tmp_path, "run-1")
    assert running["state"] == "running"
    assert running["pid"] == os.getpid()
    assert running["phase"] == "starting"
    assert registry.heartbeat("sleeping")
    assert control.runtime_status(tmp_path, "run-1")["phase"] == "sleeping"

    registry.unregister()

    assert control.runtime_status(tmp_path, "run-1")["state"] == "unregistered"


def test_stop_request_is_acknowledged_once_and_reported(tmp_path: Path) -> None:
    request = control.request_stop(tmp_path, "run-1", "stop")

    assert control.read_stop_request(tmp_path, "run-1") == request
    assert control.control_status(tmp_path, "run-1")["stop_ack"] == "-"

    control.acknowledge_stop(tmp_path, request)

    assert control.read_stop_request(tmp_path, "run-1") is None
    status = control.control_status(tmp_path, "run-1")
    assert status["stop_mode"] == "stop"
    assert status["stop_request_id"] == request["request_id"]
    assert status["stop_ack"] == "stopped"
    assert status["stop_ack_at"] != "-"


def test_stop_control_ignores_another_generation(tmp_path: Path) -> None:
    control.request_stop(tmp_path, "run-old", "abort")

    assert control.read_stop_request(tmp_path, "run-new") is None
    assert control.control_status(tmp_path, "run-new")["stop_mode"] == "-"

    control.clear_control(tmp_path)

    assert control.control_status(tmp_path, "run-old")["stop_request_id"] == "-"


def test_runtime_status_rejects_another_generation(tmp_path: Path) -> None:
    registry = control.RuntimeRegistry(tmp_path, "run-1")
    assert registry.register()
    registry.unregister()
    control.atomic_write_json(tmp_path / control.RUNTIME_FILE, {
        "version": 1, "run_id": "run-2", "pid": os.getpid(),
        "identity": control.process_identity(), "heartbeat": time.time(),
    })

    assert control.runtime_status(tmp_path, "run-1")["state"] == "stale"


def test_force_stop_refuses_current_and_parent_process(tmp_path: Path) -> None:
    identity = control.process_identity()
    assert identity is not None
    control.atomic_write_json(tmp_path / control.RUNTIME_FILE, {
        "version": 1, "manager": "taskpilot", "kind": "wait",
        "run_id": "run-1", "pid": os.getpid(), "identity": identity,
        "heartbeat": time.time(),
    })

    result = control.terminate_runtime(tmp_path, "run-1")

    assert result["result"] == "refused"
    assert result["reason"] == "runtime.unsafe_pid"


def test_force_stop_refuses_unowned_runtime(tmp_path: Path) -> None:
    identity = control.process_identity()
    assert identity is not None
    control.atomic_write_json(tmp_path / control.RUNTIME_FILE, {
        "version": 1, "manager": "other", "kind": "wait",
        "run_id": "run-1", "pid": os.getpid(), "identity": identity,
        "heartbeat": time.time(),
    })

    result = control.terminate_runtime(tmp_path, "run-1")

    assert result["result"] == "refused"
    assert result["reason"] == "runtime.not_owned"


def test_force_stop_terminates_verified_wait_process(tmp_path: Path) -> None:
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=0x08000000 if os.name == "nt" else 0,
    )
    try:
        deadline = time.monotonic() + 5
        identity = None
        while identity is None and time.monotonic() < deadline:
            identity = control.process_identity(child.pid)
            if identity is None:
                time.sleep(0.02)
        assert identity is not None
        control.atomic_write_json(tmp_path / control.RUNTIME_FILE, {
            "version": 1, "manager": "taskpilot", "kind": "wait",
            "run_id": "run-child", "pid": child.pid, "identity": identity,
            "heartbeat": time.time(), "phase": "sleeping",
        })

        result = control.terminate_runtime(tmp_path, "run-child", timeout=3)

        assert result["result"] == "terminated"
        assert result["pid"] == child.pid
        assert control.runtime_status(tmp_path, "run-child")["state"] == "stopped"
        child.wait(timeout=5)
        assert child.returncode != 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=5)
