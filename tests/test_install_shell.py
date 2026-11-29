"""Contracts for the curl-oriented TaskPilot shell installer."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install.sh"
PLUGIN_VERSION = json.loads((ROOT / ".qoder-plugin/plugin.json").read_text(encoding="utf-8"))["version"]


def bash_executable() -> str:
    if os.name == "nt":
        for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(variable)
            if base:
                candidates = [Path(base) / "Git/bin/bash.exe"]
                if variable == "LOCALAPPDATA":
                    candidates.append(Path(base) / "Programs/Git/bin/bash.exe")
                for candidate in candidates:
                    if candidate.is_file():
                        return str(candidate)
    return shutil.which("bash") or "bash"


def bash_path(path: Path) -> str:
    resolved = path.resolve()
    if os.name != "nt" or not resolved.drive:
        return resolved.as_posix()
    return f"/{resolved.drive[0].lower()}{resolved.as_posix()[2:]}"


def copy_source(tmp_path: Path) -> Path:
    source = tmp_path / "source"
    shutil.copytree(
        ROOT,
        source,
        ignore=shutil.ignore_patterns(
            ".git", ".github", ".pytest_cache", ".ruff_cache", "__pycache__", "*.pyc", "dist", "tests"
        ),
    )
    subprocess.run(["git", "init", "-q", "-b", "main", str(source)], check=True)
    subprocess.run(["git", "-C", str(source), "config", "user.name", "TaskPilot Test"], check=True)
    subprocess.run(["git", "-C", str(source), "config", "user.email", "taskpilot@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(source), "add", "."], check=True)
    subprocess.run(["git", "-C", str(source), "commit", "-q", "-m", "test: source"], check=True)
    return source


def fake_qoder(directory: Path, state: Path, log: Path, version: str = PLUGIN_VERSION) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    cli = directory / "qoder-cn"
    cli.write_text(
        f"#!{bash_path(Path(sys.executable))}\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "with Path(os.environ['FAKE_QODER_LOG']).open('a') as f: f.write(json.dumps(args)+'\\n')\n"
        "state = Path(os.environ['FAKE_QODER_STATE'])\n"
        "version_file = Path(os.environ['FAKE_QODER_STATE'] + '.version')\n"
        "def scopes():\n"
        "    return json.loads(state.read_text()) if state.exists() else []\n"
        "if args[:2] == ['plugin', 'install']:\n"
        "    scope = args[args.index('--scope') + 1]\n"
        "    current = scopes()\n"
        "    if scope not in current: current.append(scope)\n"
        "    state.write_text(json.dumps(current))\n"
        f"    version_file.write_text({PLUGIN_VERSION!r})\n"
        "if args[:2] == ['plugin', 'uninstall']:\n"
        "    scope = args[args.index('--scope') + 1]\n"
        "    state.write_text(json.dumps([item for item in scopes() if item != scope]))\n"
        "    version_file.unlink(missing_ok=True)\n"
        "if args[:2] == ['plugin', 'list']:\n"
        f"    version = version_file.read_text() if version_file.exists() else os.environ.get('FAKE_QODER_VERSION', {PLUGIN_VERSION!r})\n"
        "    print(json.dumps([{'name': 'taskpilot', 'scope': scope, 'version': version, 'source': 'taskpilot@local'} for scope in scopes()]))\n",
        encoding="utf-8",
    )
    cli.chmod(0o755)
    if os.name == "nt":
        (directory / "qoder-cn.cmd").write_text(
            f'@"{sys.executable}" "%~dp0qoder-cn" %*\n', encoding="utf-8"
        )
    state.write_text(json.dumps([]), encoding="utf-8")
    log.write_text("", encoding="utf-8")
    if version != PLUGIN_VERSION:
        Path(str(state) + ".version").write_text(version, encoding="utf-8")


def run_installer(
    source: Path,
    tmp_path: Path,
    home: Path,
    repo: Path,
    *extra: str,
    path: Path | None = None,
    qoder_state: Path | None = None,
    qoder_log: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "HOME": bash_path(home),
        "USERPROFILE": str(home),
        "TMPDIR": bash_path(tmp_path / "tmp"),
        "TASKPILOT_REPO_URL": bash_path(source),
        "TASKPILOT_REF": "main",
        "PYTHONIOENCODING": "utf-8",
    }
    path_entries = [str(path)] if path is not None else []
    path_entries.extend([str(Path(sys.executable).parent), env.get("PATH", "")])
    env["PATH"] = os.pathsep.join(path_entries)
    if qoder_state is not None:
        env["FAKE_QODER_STATE"] = str(qoder_state)
    if qoder_log is not None:
        env["FAKE_QODER_LOG"] = str(qoder_log)
    return subprocess.run(
        [bash_executable(), bash_path(INSTALLER), "--repo", bash_path(repo), *extra],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


@pytest.fixture
def installer_env(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    source = copy_source(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "tmp").mkdir()
    return source, tmp_path, home, repo


def test_help_and_version() -> None:
    help_result = subprocess.run(
        [bash_executable(), bash_path(INSTALLER), "--help"],
        capture_output=True,
        text=True,
        errors="replace",
    )
    version_result = subprocess.run(
        [bash_executable(), bash_path(INSTALLER), "--version"],
        capture_output=True,
        text=True,
        errors="replace",
    )
    assert help_result.returncode == 0 and "--host" in help_result.stdout
    assert "default: project" in help_result.stdout
    assert "user is global" in help_result.stdout
    assert "--uninstall" in help_result.stdout
    assert version_result.returncode == 0 and f"taskpilot-installer {PLUGIN_VERSION}" in version_result.stdout


def test_qoder_auto_install_is_idempotent(installer_env) -> None:
    source, tmp_path, home, repo = installer_env
    binaries = tmp_path / "bin"
    state = tmp_path / "qoder-state"
    log = tmp_path / "qoder-log"
    fake_qoder(binaries, state, log)

    first = run_installer(
        source, tmp_path, home, repo, "--host", "auto", path=binaries, qoder_state=state, qoder_log=log
    )
    second = run_installer(
        source, tmp_path, home, repo, "--host", "auto", path=binaries, qoder_state=state, qoder_log=log
    )

    assert first.returncode == 0, first.stderr
    assert 'result="installed"' in first.stdout
    assert second.returncode == 0, second.stderr
    assert 'result="already-installed"' in second.stdout
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    installs = [call for call in calls if call[:2] == ["plugin", "install"]]
    assert len(installs) == 1
    assert installs[0][-2:] == ["--scope", "project"]
    assert not list((tmp_path / "tmp").glob("taskpilot-install.*"))


def test_qoder_default_install_warns_about_legacy_user_scope(installer_env) -> None:
    source, tmp_path, home, repo = installer_env
    binaries = tmp_path / "bin"
    state = tmp_path / "qoder-state"
    log = tmp_path / "qoder-log"
    fake_qoder(binaries, state, log)
    state.write_text(json.dumps(["user"]), encoding="utf-8")

    result = run_installer(
        source, tmp_path, home, repo, "--host", "qoder",
        path=binaries, qoder_state=state, qoder_log=log,
    )

    assert result.returncode == 0, result.stderr
    assert "所有项目可见" in result.stderr
    assert "--scope user --uninstall" in result.stderr
    assert json.loads(state.read_text(encoding="utf-8")) == ["user", "project"]
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert not any(call[:2] == ["plugin", "uninstall"] for call in calls)


def test_qoder_upgrade_is_forwarded(installer_env) -> None:
    source, tmp_path, home, repo = installer_env
    binaries = tmp_path / "bin"
    state = tmp_path / "qoder-state"
    log = tmp_path / "qoder-log"
    fake_qoder(binaries, state, log, version="0.0.9")
    state.write_text(json.dumps(["project"]), encoding="utf-8")

    result = run_installer(
        source, tmp_path, home, repo, "--host", "qoder", "--upgrade",
        path=binaries, qoder_state=state, qoder_log=log,
    )

    assert result.returncode == 0, result.stderr
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert ["plugin", "uninstall", "taskpilot", "--scope", "project", "--keep-data"] in calls
    assert sum(call[:2] == ["plugin", "install"] for call in calls) == 1


def test_qoder_explicit_user_scope_warns_about_global_visibility(installer_env) -> None:
    source, tmp_path, home, repo = installer_env
    binaries = tmp_path / "bin"
    state = tmp_path / "qoder-state"
    log = tmp_path / "qoder-log"
    fake_qoder(binaries, state, log)

    result = run_installer(
        source, tmp_path, home, repo, "--host", "qoder", "--scope", "user",
        path=binaries, qoder_state=state, qoder_log=log,
    )

    assert result.returncode == 0, result.stderr
    assert "global" in result.stderr and "every project" in result.stderr
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert ["plugin", "install", str(source), "--scope", "user"] not in calls
    assert any(call[:2] == ["plugin", "install"] and call[-2:] == ["--scope", "user"] for call in calls)


def test_qoder_uninstall_is_idempotent(installer_env) -> None:
    source, tmp_path, home, repo = installer_env
    binaries = tmp_path / "bin"
    state = tmp_path / "qoder-state"
    log = tmp_path / "qoder-log"
    fake_qoder(binaries, state, log)
    installed = run_installer(
        source, tmp_path, home, repo, "--host", "qoder", path=binaries, qoder_state=state, qoder_log=log
    )
    assert installed.returncode == 0, installed.stderr
    removed = run_installer(
        source, tmp_path, home, repo, "--host", "qoder", "--uninstall",
        path=binaries, qoder_state=state, qoder_log=log,
    )
    repeated = run_installer(
        source, tmp_path, home, repo, "--host", "qoder", "--uninstall",
        path=binaries, qoder_state=state, qoder_log=log,
    )
    assert removed.returncode == 0, removed.stderr
    assert 'result="uninstalled"' in removed.stdout
    assert repeated.returncode == 0, repeated.stderr
    assert 'result="not-installed"' in repeated.stdout


def test_cursor_uninstall_dry_run_and_removal(installer_env) -> None:
    source, tmp_path, home, repo = installer_env
    installed = run_installer(source, tmp_path, home, repo, "--host", "cursor")
    assert installed.returncode == 0, installed.stderr
    dry_run = run_installer(source, tmp_path, home, repo, "--host", "cursor", "--uninstall", "--dry-run")
    assert dry_run.returncode == 0, dry_run.stderr
    assert (home / ".cursor/plugins/local/taskpilot").is_dir()
    removed = run_installer(source, tmp_path, home, repo, "--host", "cursor", "--uninstall")
    repeated = run_installer(source, tmp_path, home, repo, "--host", "cursor", "--uninstall")
    assert removed.returncode == 0, removed.stderr
    assert not (home / ".cursor/plugins/local/taskpilot").exists()
    assert repeated.returncode == 0, repeated.stderr
    assert 'result="not-installed"' in repeated.stdout


def test_uninstall_rejects_upgrade_and_keeps_project_data(installer_env) -> None:
    source, tmp_path, home, repo = installer_env
    conflict = run_installer(source, tmp_path, home, repo, "--host", "cursor", "--uninstall", "--upgrade")
    assert conflict.returncode == 2 and "cannot be used together" in conflict.stderr
    marker = repo / "keep.txt"
    marker.write_text("keep", encoding="utf-8")
    assert run_installer(source, tmp_path, home, repo, "--host", "cursor").returncode == 0
    assert run_installer(source, tmp_path, home, repo, "--host", "cursor", "--uninstall").returncode == 0
    assert marker.read_text(encoding="utf-8") == "keep"


def test_cursor_dry_run_install_and_repeat(installer_env) -> None:
    source, tmp_path, home, repo = installer_env
    dry_run = run_installer(source, tmp_path, home, repo, "--host", "cursor", "--dry-run")
    assert dry_run.returncode == 0, dry_run.stderr
    assert not (home / ".cursor").exists()

    installed = run_installer(source, tmp_path, home, repo, "--host", "cursor")
    repeated = run_installer(source, tmp_path, home, repo, "--host", "cursor")
    assert installed.returncode == 0, installed.stderr
    assert repeated.returncode == 0, repeated.stderr
    assert 'result="already-installed"' in repeated.stdout
    assert (home / ".cursor/plugins/local/taskpilot/scripts/task_runner.py").is_file()
    assert (home / ".cursor/taskpilot/install-receipt.json").is_file()


def test_cursor_rejects_non_local_scope(installer_env) -> None:
    source, tmp_path, home, repo = installer_env
    result = run_installer(source, tmp_path, home, repo, "--host", "cursor", "--scope", "user")
    assert result.returncode == 2
    assert "only supports --scope local" in result.stderr
    assert not (home / ".cursor").exists()


def test_fetch_failure_cleans_temporary_directory(installer_env) -> None:
    _, tmp_path, home, repo = installer_env
    result = run_installer(tmp_path / "missing-source", tmp_path, home, repo, "--host", "cursor")
    assert result.returncode != 0
    assert not list((tmp_path / "tmp").glob("taskpilot-install.*"))
