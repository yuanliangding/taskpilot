"""Local TaskPilot runtime identity, heartbeat, and stop control.

This module intentionally uses only the Python standard library. Runtime files are
local to the Git common directory and are never committed or synchronized through
Git.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

RUNTIME_VERSION = 1
CONTROL_VERSION = 1
STALE_AFTER_SECONDS = 30
RUNTIME_FILE = "runtime.json"
CONTROL_FILE = "control.json"
ACK_FILE = "control-ack.json"
RUNTIME_LOCK_FILE = "runtime.lock"


def utc_now() -> str:
    return datetime.now().astimezone().isoformat(sep=" ", timespec="seconds")


def new_run_id() -> str:
    return uuid.uuid4().hex


def atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if os.name != "nt":
            os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _windows_process_identity(pid: int) -> dict[str, Any] | None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
    ]
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        creation = wintypes.FILETIME()
        exit_time = wintypes.FILETIME()
        kernel = wintypes.FILETIME()
        user = wintypes.FILETIME()
        if not kernel32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exit_time),
                                        ctypes.byref(kernel), ctypes.byref(user)):
            return None
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return None
        started = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
        return {
            "pid": pid,
            "started": str(started),
            "executable": os.path.normcase(buffer.value),
        }
    finally:
        kernel32.CloseHandle(handle)


def _proc_stat(pid: int) -> tuple[str, int] | None:
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        tail = text.rsplit(")", 1)[1].split()
        return tail[0], int(tail[1])
    except (IndexError, ValueError):
        return None


def _posix_process_identity(pid: int) -> dict[str, Any] | None:
    stat = _proc_stat(pid)
    if stat is None or stat[0] == "Z":
        return None
    if Path("/proc").is_dir():
        try:
            tail = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
            executable = os.readlink(f"/proc/{pid}/exe")
        except OSError:
            return None
        return {
            "pid": pid,
            "started": tail[19],
            "executable": os.path.normcase(executable),
        }
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "lstart=", "-o", "comm="],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode or not result.stdout.strip():
        return None
    started, _, executable = result.stdout.strip().rpartition(" ")
    return {
        "pid": pid,
        "started": started,
        "executable": os.path.normcase(executable),
    }


def process_identity(pid: int | None = None) -> dict[str, Any] | None:
    target = os.getpid() if pid is None else pid
    if target <= 0:
        return None
    if os.name == "nt":
        return _windows_process_identity(target)
    return _posix_process_identity(target)


def process_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def same_process(identity: object, pid: int | None = None) -> bool:
    if not isinstance(identity, dict):
        return False
    current = process_identity(pid)
    if current is None:
        return False
    return all(current.get(key) == identity.get(key) for key in ("pid", "started", "executable"))


def runtime_status(
    directory: Path, run_id: str | None = None, *, stale_after: int = STALE_AFTER_SECONDS
) -> dict[str, Any]:
    path = directory / RUNTIME_FILE
    runtime = read_json(path)
    if runtime is None:
        return {"state": "invalid" if path.exists() else "unregistered"}
    if run_id is not None and runtime.get("run_id") != run_id:
        return {"state": "stale", "run_id": runtime.get("run_id", "-")}
    pid = runtime.get("pid")
    if type(pid) is not int:
        return {"state": "invalid", "run_id": runtime.get("run_id", "-")}
    if runtime.get("terminated") is True:
        return {
            "state": "stopped", "run_id": runtime.get("run_id", "-"), "pid": pid,
            "phase": runtime.get("phase", "-"),
            "terminated_at": runtime.get("terminated_at", "-"),
        }
    if not same_process(runtime.get("identity"), pid):
        return {
            "state": "unverified" if process_exists(pid) else "stopped",
            "run_id": runtime.get("run_id", "-"),
            "pid": pid, "phase": runtime.get("phase", "-"),
        }
    heartbeat = runtime.get("heartbeat")
    age = stale_after
    if isinstance(heartbeat, int | float) and not isinstance(heartbeat, bool):
        age = max(0, int(time.time() - heartbeat))
    return {
        "state": "running" if age <= stale_after else "unresponsive",
        "run_id": runtime.get("run_id", "-"), "pid": pid,
        "phase": runtime.get("phase", "-"), "heartbeat_age": age,
        "host": runtime.get("host", "-"),
    }


@contextmanager
def runtime_guard(directory: Path) -> Iterator[bool]:
    """Serialize runtime registration, heartbeat, and deactivation checks."""
    directory.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(directory / RUNTIME_LOCK_FILE, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if os.name == "nt":
            import msvcrt

            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"\0")
            os.lseek(descriptor, 0, os.SEEK_SET)
            try:
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
                return
        else:
            import fcntl

            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                yield False
                return
        try:
            yield True
        finally:
            if os.name == "nt":
                import msvcrt

                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


class RuntimeRegistry:
    def __init__(self, directory: Path, run_id: str, *, session_path: Path | None = None):
        self.directory = directory
        self.run_id = run_id
        self.session_path = session_path
        self.path = directory / RUNTIME_FILE

    def _session_is_current(self) -> bool:
        if self.session_path is None:
            return True
        session = read_json(self.session_path)
        return (
            session is not None
            and session.get("active") is True
            and session.get("run_id") == self.run_id
        )

    def _write(self, phase: str) -> bool:
        with runtime_guard(self.directory) as acquired:
            if not acquired or not self._session_is_current():
                return False
            current = read_json(self.path)
            if current is not None and (
                current.get("run_id") != self.run_id or current.get("pid") != os.getpid()
            ):
                current_pid = current.get("pid")
                if type(current_pid) is int and same_process(current.get("identity"), current_pid):
                    return False
            identity = process_identity()
            if identity is None:
                return False
            atomic_write_json(self.path, {
                "version": RUNTIME_VERSION,
                "manager": "taskpilot",
                "kind": "wait",
                "run_id": self.run_id,
                "pid": identity["pid"],
                "host": os.environ.get("TASKPILOT_HOST", "unknown"),
                "phase": phase,
                "heartbeat": time.time(),
                "updated_at": utc_now(),
                "identity": identity,
            })
            return True

    def register(self, phase: str = "starting") -> bool:
        return self._write(phase)

    def heartbeat(self, phase: str) -> bool:
        return self._write(phase)

    def unregister(self) -> None:
        with runtime_guard(self.directory) as acquired:
            if not acquired:
                return
            current = read_json(self.path)
            if current is not None and (
                current.get("run_id") == self.run_id and current.get("pid") == os.getpid()
            ):
                self.path.unlink(missing_ok=True)


def request_stop(directory: Path, run_id: str, mode: str, *, source: str = "cli") -> dict[str, Any]:
    if mode not in ("stop", "abort"):
        raise ValueError("mode must be stop or abort")
    request = {
        "version": CONTROL_VERSION,
        "request_id": uuid.uuid4().hex,
        "run_id": run_id,
        "mode": mode,
        "source": source,
        "requested_at": utc_now(),
    }
    atomic_write_json(directory / CONTROL_FILE, request)
    return request


def read_stop_request(directory: Path, run_id: str) -> dict[str, Any] | None:
    request = read_json(directory / CONTROL_FILE)
    if request is None or request.get("run_id") != run_id:
        return None
    if request.get("mode") not in ("stop", "abort"):
        return None
    acknowledgement = read_json(directory / ACK_FILE)
    if acknowledgement is not None and acknowledgement.get("request_id") == request.get("request_id"):
        return None
    return request


def acknowledge_stop(directory: Path, request: dict[str, Any], *, result: str = "stopped") -> None:
    atomic_write_json(directory / ACK_FILE, {
        "version": CONTROL_VERSION,
        "request_id": request.get("request_id", "-"),
        "run_id": request.get("run_id", "-"),
        "mode": request.get("mode", "-"),
        "result": result,
        "acknowledged_at": utc_now(),
    })


def control_status(directory: Path, run_id: str | None) -> dict[str, str]:
    result = {
        "stop_mode": "-", "stop_request_id": "-", "stop_requested_at": "-",
        "stop_ack": "-", "stop_ack_at": "-",
    }
    if run_id is None:
        return result
    request = read_json(directory / CONTROL_FILE)
    if request is None or request.get("run_id") != run_id:
        return result
    if request.get("mode") not in ("stop", "abort"):
        return result
    result.update({
        "stop_mode": str(request.get("mode", "-")),
        "stop_request_id": str(request.get("request_id", "-")),
        "stop_requested_at": str(request.get("requested_at", "-")),
    })
    acknowledgement = read_json(directory / ACK_FILE)
    if acknowledgement is not None and acknowledgement.get("request_id") == request.get("request_id"):
        result["stop_ack"] = str(acknowledgement.get("result", "-"))
        result["stop_ack_at"] = str(acknowledgement.get("acknowledged_at", "-"))
    return result


def clear_control(directory: Path) -> None:
    (directory / CONTROL_FILE).unlink(missing_ok=True)
    (directory / ACK_FILE).unlink(missing_ok=True)


def _process_table() -> dict[int, int]:
    parents: dict[int, int] = {}
    if Path("/proc").is_dir():
        for path in Path("/proc").iterdir():
            if not path.name.isdigit():
                continue
            stat = _proc_stat(int(path.name))
            if stat is not None:
                parents[int(path.name)] = stat[1]
        return parents
    try:
        result = subprocess.run(
            ["ps", "-axo", "pid=", "-o", "ppid="],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return parents
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) == 2 and all(field.isdigit() for field in fields):
            parents[int(fields[0])] = int(fields[1])
    return parents


def _descendants(pid: int) -> list[int]:
    parents = _process_table()
    children: dict[int, list[int]] = {}
    for child, parent in parents.items():
        children.setdefault(parent, []).append(child)
    result: list[int] = []
    pending = list(children.get(pid, []))
    while pending:
        child = pending.pop()
        if child not in result:
            result.append(child)
            pending.extend(children.get(child, []))
    return result


def _signal_tree(pid: int, sig: int) -> None:
    descendants = _descendants(pid)
    os.kill(pid, sig)
    for child in descendants:
        try:
            os.kill(child, sig)
        except ProcessLookupError:
            pass


def terminate_runtime(directory: Path, run_id: str, *, timeout: float = 5) -> dict[str, Any]:
    runtime = read_json(directory / RUNTIME_FILE)
    if runtime is None:
        return {"result": "not-running", "reason": "runtime.unregistered"}
    if runtime.get("run_id") != run_id:
        return {"result": "refused", "reason": "runtime.stale"}
    if runtime.get("manager") != "taskpilot" or runtime.get("kind") != "wait":
        return {"result": "refused", "reason": "runtime.not_owned"}
    pid = runtime.get("pid")
    if type(pid) is not int or pid <= 1 or pid in (os.getpid(), os.getppid()):
        return {"result": "refused", "reason": "runtime.unsafe_pid"}
    if not same_process(runtime.get("identity"), pid):
        return {"result": "not-running", "reason": "process.changed", "pid": pid}
    if os.name == "nt":
        try:
            result = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                timeout=timeout + 2, creationflags=0x08000000,
            )
        except (OSError, subprocess.TimeoutExpired):
            return {"result": "failed", "reason": "process.terminate_failed", "pid": pid}
        if result.returncode and same_process(runtime.get("identity"), pid):
            return {"result": "failed", "reason": "process.terminate_failed", "pid": pid}
    else:
        try:
            _signal_tree(pid, signal.SIGTERM)
        except ProcessLookupError:
            return {"result": "not-running", "reason": "process.exited", "pid": pid}
        except OSError:
            return {"result": "failed", "reason": "process.terminate_failed", "pid": pid}
    deadline = time.monotonic() + timeout
    while same_process(runtime.get("identity"), pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    if same_process(runtime.get("identity"), pid) and os.name != "nt":
        try:
            _signal_tree(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            return {"result": "failed", "reason": "process.kill_failed", "pid": pid}
        deadline = time.monotonic() + timeout
        while same_process(runtime.get("identity"), pid) and time.monotonic() < deadline:
            time.sleep(0.05)
    if same_process(runtime.get("identity"), pid):
        return {"result": "failed", "reason": "process.still_running", "pid": pid}
    current = read_json(directory / RUNTIME_FILE)
    if current is not None and all(
        current.get(key) == runtime.get(key) for key in ("run_id", "pid", "identity")
    ):
        current["terminated"] = True
        current["terminated_at"] = utc_now()
        try:
            atomic_write_json(directory / RUNTIME_FILE, current)
        except OSError:
            pass
    return {"result": "terminated", "pid": pid}


if __name__ == "__main__":
    print(json.dumps({"pid": os.getpid(), "identity": process_identity()}, ensure_ascii=False))
