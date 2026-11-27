"""TaskPilot host installer, receipt safety and portability contracts.

Author: TaskPilot contributors
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT
PLUGIN_VERSION = json.loads((ROOT / ".qoder-plugin/plugin.json").read_text(encoding="utf-8"))["version"]


def copy_plugin(tmp_path: Path) -> Path:
    target = tmp_path / "taskpilot"
    shutil.copytree(
        SOURCE, target,
        ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", ".git", ".pytest_cache", ".ruff_cache", ".venv", "tests"
        ),
    )
    return target


def run(plugin: Path, script: str, home: Path, repo: Path, *extra: str, path: Path | None = None) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PYTHONIOENCODING": "utf-8",
    }
    if path is not None:
        env["PATH"] = str(path) + os.pathsep + env.get("PATH", "")
    return subprocess.run(
        [sys.executable, str(plugin / "scripts" / script), "--repo", str(repo), *extra],
        cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", check=False,
    )


def fake_qoder(tmp_path: Path) -> Path:
    directory = tmp_path / "bin"
    directory.mkdir()
    cli = directory / "qoder-cn"
    cli.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\nfrom pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "with Path(os.environ['FAKE_QODER_LOG']).open('a') as f: f.write(json.dumps(args)+'\\n')\n"
        "state = Path(os.environ['FAKE_QODER_STATE'])\n"
        "version_file = Path(os.environ['FAKE_QODER_STATE'] + '.version')\n"
        "project_file = Path(os.environ['FAKE_QODER_STATE'] + '.project')\n"
        "def scopes():\n"
        "    return json.loads(state.read_text()) if state.exists() else []\n"
        "if args[:2] == ['plugin', 'validate'] and os.environ.get('FAKE_QODER_FAIL'):\n"
        "    print('invalid plugin', file=sys.stderr); sys.exit(1)\n"
        "if args[:2] == ['plugin', 'install']:\n"
        "    scope = args[args.index('--scope') + 1]\n"
        "    current = scopes()\n"
        "    if scope not in current: current.append(scope)\n"
        "    state.write_text(json.dumps(current))\n"
        f"    version_file.write_text({PLUGIN_VERSION!r})\n"
        "    project_file.write_text(os.getcwd())\n"
        "if args[:2] == ['plugin', 'uninstall']:\n"
        "    scope = args[args.index('--scope') + 1]\n"
        "    state.write_text(json.dumps([item for item in scopes() if item != scope]))\n"
        "    version_file.unlink(missing_ok=True)\n"
        "    project_file.unlink(missing_ok=True)\n"
        "if args[:2] == ['plugin', 'list']:\n"
        f"    version = version_file.read_text() if version_file.exists() else os.environ.get('FAKE_QODER_VERSION', {PLUGIN_VERSION!r})\n"
        "    source = os.environ.get('FAKE_QODER_SOURCE', 'taskpilot@local')\n"
        "    entries = [{'name': 'taskpilot', 'scope': scope, 'version': version, 'source': source} for scope in scopes()]\n"
        "    project = project_file.read_text() if project_file.exists() else os.environ.get('FAKE_QODER_PROJECT_PATH')\n"
        "    if project:\n"
        "        for entry in entries: entry['projectPath'] = project\n"
        "    print(json.dumps(entries))\n",
        encoding="utf-8",
    )
    cli.chmod(0o755)
    if os.name == "nt":
        (directory / "qoder-cn.cmd").write_text(
            f'@"{sys.executable}" "%~dp0qoder-cn" %*\n', encoding="utf-8"
        )
    return directory


@pytest.fixture
def install_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path, Path]:
    plugin = copy_plugin(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setenv("FAKE_QODER_STATE", str(tmp_path / "qoder-state"))
    monkeypatch.setenv("FAKE_QODER_LOG", str(tmp_path / "qoder-log"))
    return plugin, home, repo, tmp_path


class TestCursor:
    def test_dry_run_does_not_write(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        result = run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local", "--dry-run")
        assert result.returncode == 0, result.stderr
        assert not (home / ".cursor").exists()

    def test_install_copy_and_safe_uninstall(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        installed = run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local")
        assert installed.returncode == 0, installed.stderr
        target = home / ".cursor/plugins/local/taskpilot"
        wrapper = home / ".cursor/commands/taskpilot.md"
        assert target.is_dir() and not target.is_symlink()
        assert wrapper.is_file()
        assert "TASKPILOT_HOST=cursor" in wrapper.read_text(encoding="utf-8")
        assert "自动创建并提交推送" in wrapper.read_text(encoding="utf-8")
        assert (target / "scripts/task_runner.py").is_file()
        removed = run(plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local")
        assert removed.returncode == 0, removed.stderr
        assert not target.exists() and not wrapper.exists()

    def test_install_excludes_repository_task_data(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        (plugin / ".taskpilot.toml").write_text("local queue", encoding="utf-8")
        queue = plugin / "taskpilot"
        queue.mkdir()
        (queue / "tasks.md").write_text("local tasks", encoding="utf-8")

        result = run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local")

        assert result.returncode == 0, result.stderr
        target = home / ".cursor/plugins/local/taskpilot"
        assert not (target / ".taskpilot.toml").exists()
        assert not (target / "taskpilot").exists()
        assert (target / "skills/taskpilot/SKILL.md").is_file()

    def test_existing_unmanaged_target_is_not_overwritten(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        target = home / ".cursor/plugins/local/taskpilot"
        target.mkdir(parents=True)
        marker = target / "keep.txt"
        marker.write_text("keep", encoding="utf-8")
        result = run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local")
        assert result.returncode == 2
        assert marker.read_text(encoding="utf-8") == "keep"

    def test_modified_install_is_not_deleted(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0
        changed = home / ".cursor/plugins/local/taskpilot/README.md"
        changed.write_text("manual edit", encoding="utf-8")
        result = run(plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local")
        assert result.returncode == 2
        assert changed.read_text(encoding="utf-8") == "manual edit"

    def test_missing_receipt_refuses_delete(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        target = home / ".cursor/plugins/local/taskpilot"
        target.mkdir(parents=True)
        result = run(plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local")
        assert result.returncode == 2
        assert target.exists()

    @pytest.mark.parametrize("content", ["{broken", "[]", "{}"])
    def test_invalid_receipt_refuses_delete(self, install_env, content: str) -> None:
        plugin, home, repo, _ = install_env
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0
        receipt = home / ".cursor/taskpilot/install-receipt.json"
        receipt.write_text(content, encoding="utf-8")
        result = run(plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local")
        assert result.returncode == 2
        assert (home / ".cursor/plugins/local/taskpilot").is_dir()

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("host", "qoder"), ("name", "other"),
            ("target", "/tmp/other"), ("wrapper", "/tmp/other.md"),
            ("source_hash", "0" * 64), ("wrapper_hash", "0" * 64),
        ],
    )
    def test_receipt_mismatch_refuses_delete(self, install_env, field: str, value: str) -> None:
        plugin, home, repo, _ = install_env
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0
        receipt_file = home / ".cursor/taskpilot/install-receipt.json"
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        receipt[field] = value
        receipt_file.write_text(json.dumps(receipt), encoding="utf-8")
        result = run(plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local")
        assert result.returncode == 2
        assert (home / ".cursor/plugins/local/taskpilot").is_dir()
        assert (home / ".cursor/commands/taskpilot.md").is_file()

    def test_uninstall_accepts_older_managed_receipt(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0
        receipt_file = home / ".cursor/taskpilot/install-receipt.json"
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        receipt["version"] = "0.2.0"
        receipt_file.write_text(json.dumps(receipt), encoding="utf-8")
        result = run(plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local")
        assert result.returncode == 0, result.stderr
        assert not (home / ".cursor/plugins/local/taskpilot").exists()

    def test_uninstall_is_idempotent_when_absent(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        result = run(plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local")
        assert result.returncode == 0, result.stderr
        assert 'result="not-installed"' in result.stdout

    def test_uninstall_cleans_receipt_after_manual_file_removal(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0
        target = home / ".cursor/plugins/local/taskpilot"
        wrapper = home / ".cursor/commands/taskpilot.md"
        receipt = home / ".cursor/taskpilot/install-receipt.json"
        shutil.rmtree(target)
        wrapper.unlink()

        result = run(plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local")

        assert result.returncode == 0, result.stderr
        assert 'result="uninstalled"' in result.stdout
        assert not receipt.exists()
        assert not (home / ".cursor/taskpilot").exists()
        assert not (home / ".cursor/plugins/local").exists()
        assert not (home / ".cursor/commands").exists()

    def test_uninstall_cleans_inactive_project_runtime(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        directory = repo / ".git/taskpilot"
        directory.mkdir()
        hook = repo / ".git/hooks/post-commit"
        text = "#!/bin/sh\n# Managed by TaskPilot; do not edit.\nexit 0\n"
        hook.write_text(text, encoding="utf-8")
        (directory / "hook.sha256").write_text(
            hashlib.sha256(text.encode()).hexdigest() + "\n", encoding="utf-8"
        )
        (directory / "runner.lock").write_text("agent@test:1", encoding="utf-8")
        (directory / "session.json").write_text('{"active": false}\n', encoding="utf-8")
        (directory / "runtime.json").write_text(
            '{"pid": 999999999, "phase": "stopped", "terminated": true}\n', encoding="utf-8"
        )
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0

        result = run(plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local")

        assert result.returncode == 0, result.stderr
        assert 'runtime="cleaned"' in result.stdout
        assert not hook.exists()
        assert not directory.exists()
        assert not (home / ".cursor/plugins/local/taskpilot").exists()

    def test_uninstall_refuses_active_project_runtime(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        directory = repo / ".git/taskpilot"
        directory.mkdir()
        hook = repo / ".git/hooks/post-commit"
        text = "#!/bin/sh\n# Managed by TaskPilot; do not edit.\nexit 0\n"
        hook.write_text(text, encoding="utf-8")
        (directory / "hook.sha256").write_text(
            hashlib.sha256(text.encode()).hexdigest() + "\n", encoding="utf-8"
        )
        (directory / "runner.lock").write_text("agent@test:1", encoding="utf-8")
        (directory / "session.json").write_text('{"active": true}\n', encoding="utf-8")
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0

        result = run(plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local")

        assert result.returncode == 2
        assert "session.active" in result.stderr
        assert hook.is_file() and directory.is_dir()
        assert (home / ".cursor/plugins/local/taskpilot").is_dir()

    def test_modified_wrapper_refuses_delete(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0
        wrapper = home / ".cursor/commands/taskpilot.md"
        wrapper.write_text("manual edit", encoding="utf-8")
        result = run(plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local")
        assert result.returncode == 2
        assert wrapper.read_text(encoding="utf-8") == "manual edit"

    def test_uninstall_dry_run_keeps_managed_files(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0
        result = run(
            plugin, "uninstall.py", home, repo, "--host", "cursor", "--scope", "local", "--dry-run"
        )
        assert result.returncode == 0, result.stderr
        assert (home / ".cursor/plugins/local/taskpilot").is_dir()
        assert (home / ".cursor/commands/taskpilot.md").is_file()
        assert (home / ".cursor/taskpilot/install-receipt.json").is_file()

    def test_same_version_is_idempotent(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0
        result = run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local")
        assert result.returncode == 0, result.stderr
        assert 'result="already-installed"' in result.stdout

    def test_managed_upgrade_replaces_older_receipt(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0
        receipt_file = home / ".cursor/taskpilot/install-receipt.json"
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
        receipt["version"] = "0.0.9"
        receipt_file.write_text(json.dumps(receipt), encoding="utf-8")
        result = run(
            plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local", "--upgrade"
        )
        assert result.returncode == 0, result.stderr
        assert 'result="installed"' in result.stdout
        assert json.loads(receipt_file.read_text(encoding="utf-8"))["version"] == PLUGIN_VERSION

    def test_upgrade_refuses_modified_install(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        assert run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local").returncode == 0
        changed = home / ".cursor/plugins/local/taskpilot/README.md"
        changed.write_text("manual edit", encoding="utf-8")
        result = run(
            plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local", "--upgrade"
        )
        assert result.returncode == 2 and "已被修改" in result.stderr
        assert changed.read_text(encoding="utf-8") == "manual edit"

    def test_cursor_rejects_non_local_scope(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        result = run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "project")
        assert result.returncode == 2
        assert not (home / ".cursor").exists()


class TestQoder:
    def test_default_scope_is_project(self, install_env) -> None:
        plugin, home, repo, tmp_path = install_env
        binaries = fake_qoder(tmp_path)

        result = run(plugin, "install.py", home, repo, "--host", "qoder", path=binaries)

        assert result.returncode == 0, result.stderr
        assert json.loads((tmp_path / "qoder-state").read_text()) == ["project"]
        calls = [json.loads(line) for line in (tmp_path / "qoder-log").read_text().splitlines()]
        assert any(call[:2] == ["plugin", "install"] and call[-2:] == ["--scope", "project"] for call in calls)

    def test_default_install_warns_about_legacy_user_scope(self, install_env, tmp_path) -> None:
        plugin, home, repo, _ = install_env
        binaries = fake_qoder(tmp_path)
        (tmp_path / "qoder-state").write_text(json.dumps(["user"]), encoding="utf-8")

        result = run(plugin, "install.py", home, repo, "--host", "qoder", path=binaries)

        assert result.returncode == 0, result.stderr
        assert "所有项目可见" in result.stderr
        assert "--scope user --uninstall" in result.stderr
        assert json.loads((tmp_path / "qoder-state").read_text()) == ["user", "project"]
        calls = [json.loads(line) for line in (tmp_path / "qoder-log").read_text().splitlines()]
        assert not any(call[:2] == ["plugin", "uninstall"] for call in calls)

    def test_uninstall_cleans_runtime_when_plugin_already_absent(self, install_env, tmp_path) -> None:
        plugin, home, repo, _ = install_env
        binaries = fake_qoder(tmp_path)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        directory = repo / ".git/taskpilot"
        directory.mkdir()
        hook = repo / ".git/hooks/post-commit"
        text = "#!/bin/sh\n# Managed by TaskPilot; do not edit.\nexit 0\n"
        hook.write_text(text, encoding="utf-8")
        (directory / "hook.sha256").write_text(
            hashlib.sha256(text.encode()).hexdigest() + "\n", encoding="utf-8"
        )
        (directory / "runner.lock").write_text("agent@test:1", encoding="utf-8")
        (directory / "session.json").write_text('{"active": false}\n', encoding="utf-8")

        result = run(plugin, "uninstall.py", home, repo, "--host", "qoder", path=binaries)

        assert result.returncode == 0, result.stderr
        assert 'result="not-installed"' in result.stdout
        assert 'runtime="cleaned"' in result.stdout
        assert not hook.exists() and not directory.exists()

    def test_install_list_uninstall_contract(self, install_env) -> None:
        plugin, home, repo, tmp_path = install_env
        binaries = fake_qoder(tmp_path)
        installed = run(plugin, "install.py", home, repo, "--host", "qoder", "--scope", "local", path=binaries)
        assert installed.returncode == 0, installed.stderr
        removed = run(plugin, "uninstall.py", home, repo, "--host", "qoder", "--scope", "local", path=binaries)
        assert removed.returncode == 0, removed.stderr
        calls = [json.loads(line) for line in (tmp_path / "qoder-log").read_text().splitlines()]
        assert ["plugin", "validate", "--strict", str(plugin)] in calls
        assert ["plugin", "install", str(plugin), "--scope", "local"] in calls
        assert ["plugin", "uninstall", "taskpilot", "--scope", "local", "--keep-data"] in calls
        assert calls.count(["plugin", "list", "--json"]) == 4
        assert all("--scope" not in call for call in calls if call[:2] == ["plugin", "list"])

    def test_existing_same_version_is_idempotent(self, install_env) -> None:
        plugin, home, repo, tmp_path = install_env
        binaries = fake_qoder(tmp_path)
        (tmp_path / "qoder-state").write_text(json.dumps(["local"]), encoding="utf-8")
        result = run(plugin, "install.py", home, repo, "--host", "qoder", "--scope", "local", path=binaries)
        assert result.returncode == 0, result.stderr
        assert 'result="already-installed"' in result.stdout
        calls = [json.loads(line) for line in (tmp_path / "qoder-log").read_text().splitlines()]
        assert not any(call[:2] == ["plugin", "install"] for call in calls)
        assert not any(call[:2] == ["plugin", "uninstall"] for call in calls)

    def test_different_version_requires_upgrade(self, install_env, monkeypatch) -> None:
        plugin, home, repo, tmp_path = install_env
        binaries = fake_qoder(tmp_path)
        monkeypatch.setenv("FAKE_QODER_VERSION", "0.0.9")
        (tmp_path / "qoder-state").write_text(json.dumps(["local"]), encoding="utf-8")
        result = run(plugin, "install.py", home, repo, "--host", "qoder", "--scope", "local", path=binaries)
        assert result.returncode == 2 and "--upgrade" in result.stderr
        calls = [json.loads(line) for line in (tmp_path / "qoder-log").read_text().splitlines()]
        assert not any(call[:2] == ["plugin", "install"] for call in calls)

    def test_upgrade_reinstalls_local_plugin(self, install_env, monkeypatch) -> None:
        plugin, home, repo, tmp_path = install_env
        binaries = fake_qoder(tmp_path)
        monkeypatch.setenv("FAKE_QODER_VERSION", "0.0.9")
        (tmp_path / "qoder-state").write_text(json.dumps(["local"]), encoding="utf-8")
        result = run(
            plugin, "install.py", home, repo, "--host", "qoder", "--scope", "local", "--upgrade", path=binaries
        )
        assert result.returncode == 0, result.stderr
        assert 'result="installed"' in result.stdout
        calls = [json.loads(line) for line in (tmp_path / "qoder-log").read_text().splitlines()]
        assert ["plugin", "uninstall", "taskpilot", "--scope", "local", "--keep-data"] in calls
        assert ["plugin", "install", str(plugin), "--scope", "local"] in calls

    def test_upgrade_rejects_marketplace_install(self, install_env, monkeypatch) -> None:
        plugin, home, repo, tmp_path = install_env
        binaries = fake_qoder(tmp_path)
        monkeypatch.setenv("FAKE_QODER_VERSION", "0.0.9")
        monkeypatch.setenv("FAKE_QODER_SOURCE", "taskpilot@some-marketplace")
        (tmp_path / "qoder-state").write_text(json.dumps(["local"]), encoding="utf-8")
        result = run(
            plugin, "install.py", home, repo, "--host", "qoder", "--scope", "local", "--upgrade", path=binaries
        )
        assert result.returncode == 2 and "本地插件" in result.stderr
        calls = [json.loads(line) for line in (tmp_path / "qoder-log").read_text().splitlines()]
        assert not any(call[:2] == ["plugin", "uninstall"] for call in calls)

    def test_other_project_does_not_false_positive(self, install_env, monkeypatch) -> None:
        plugin, home, repo, tmp_path = install_env
        binaries = fake_qoder(tmp_path)
        monkeypatch.setenv("FAKE_QODER_PROJECT_PATH", str(tmp_path / "other-project"))
        (tmp_path / "qoder-state").write_text(json.dumps(["local"]), encoding="utf-8")
        result = run(plugin, "install.py", home, repo, "--host", "qoder", "--scope", "local", path=binaries)
        assert result.returncode == 0, result.stderr
        assert json.loads((tmp_path / "qoder-state").read_text()) == ["local"]

    def test_other_scope_does_not_false_positive(self, install_env) -> None:
        plugin, home, repo, tmp_path = install_env
        binaries = fake_qoder(tmp_path)
        (tmp_path / "qoder-state").write_text(json.dumps(["local"]), encoding="utf-8")
        result = run(plugin, "install.py", home, repo, "--host", "qoder", "--scope", "project", path=binaries)
        assert result.returncode == 0, result.stderr
        assert json.loads((tmp_path / "qoder-state").read_text()) == ["local", "project"]

    def test_uninstall_reports_not_installed(self, install_env, tmp_path) -> None:
        plugin, home, repo, _ = install_env
        binaries = fake_qoder(tmp_path)
        result = run(plugin, "uninstall.py", home, repo, "--host", "qoder", "--scope", "local", path=binaries)
        assert result.returncode == 0, result.stderr
        assert 'result="not-installed"' in result.stdout
        calls = [json.loads(line) for line in (tmp_path / "qoder-log").read_text().splitlines()]
        assert calls == [["plugin", "list", "--json"]]

    def test_validation_failure_prevents_install(self, install_env, monkeypatch) -> None:
        plugin, home, repo, tmp_path = install_env
        binaries = fake_qoder(tmp_path)
        monkeypatch.setenv("FAKE_QODER_FAIL", "1")
        result = run(plugin, "install.py", home, repo, "--host", "qoder", "--scope", "local", path=binaries)
        assert result.returncode == 2
        calls = [json.loads(line) for line in (tmp_path / "qoder-log").read_text().splitlines()]
        assert len(calls) == 1 and calls[0][:2] == ["plugin", "validate"]


class TestPackaging:
    def test_manifests_declare_real_components(self) -> None:
        for relative in (".qoder-plugin/plugin.json", ".cursor-plugin/plugin.json"):
            manifest = json.loads((SOURCE / relative).read_text(encoding="utf-8"))
            assert manifest["name"] == SOURCE.name == "taskpilot"
            assert (SOURCE / manifest["skills"]).is_dir()
            assert (SOURCE / manifest["commands"]).is_dir()

    @pytest.mark.parametrize("relative", [".qoder-plugin/plugin.json", ".cursor-plugin/plugin.json"])
    def test_installer_rejects_manifest_version_mismatch(self, install_env, relative: str) -> None:
        plugin, home, repo, _ = install_env
        manifest_path = plugin / relative
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["version"] = "9.9.9"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        result = run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local", "--dry-run")

        assert result.returncode == 2
        assert "版本必须为" in result.stderr
        assert not (home / ".cursor").exists()

    def test_manifests_declare_release_metadata(self) -> None:
        for relative in (".qoder-plugin/plugin.json", ".cursor-plugin/plugin.json"):
            manifest = json.loads((SOURCE / relative).read_text(encoding="utf-8"))
            assert manifest["version"] == PLUGIN_VERSION
            assert manifest["displayName"] == "TaskPilot Agent任务精灵"
            assert manifest["license"] == "MIT"
            assert manifest["homepage"].startswith("https://")
            assert manifest["repository"].startswith("https://")
        cursor = json.loads((SOURCE / ".cursor-plugin/plugin.json").read_text(encoding="utf-8"))
        assert (SOURCE / cursor["logo"]).is_file()

    @pytest.mark.skipif(os.name == "nt", reason="Windows 不依赖 POSIX 可执行位")
    def test_launchers_are_executable(self) -> None:
        for relative in (
            "bin/taskpilot", "install.sh", "scripts/task_runner.py", "scripts/install.py",
            "scripts/uninstall.py",
        ):
            assert (SOURCE / relative).stat().st_mode & stat.S_IXUSR, relative

    def test_chinese_copy_uses_spirit_core_name(self) -> None:
        for relative in (
            "README.md", "GUIDE.md", "CHANGELOG.md", "commands/taskpilot.md",
            "skills/taskpilot/SKILL.md", "templates/status.md", "scripts/_plugin_common.py",
        ):
            text = (SOURCE / relative).read_text(encoding="utf-8")
            assert "核心" not in text.replace("精灵核心", ""), relative

    def test_readmes_link_to_detail_guides(self) -> None:
        for readme, guide in (("README.md", "GUIDE.md"), ("README.en.md", "GUIDE.en.md")):
            text = (SOURCE / readme).read_text(encoding="utf-8")
            assert guide in text
            assert ("DESIGN.en.md" if guide == "GUIDE.en.md" else "DESIGN.md") in text
            assert len(text.splitlines()) < 180

    def test_skill_and_launcher_contract(self) -> None:
        command = (SOURCE / "commands/taskpilot.md").read_text(encoding="utf-8")
        assert "TASKPILOT_HOST=qoder" in command
        assert "status --bar" in command
        assert "resume" in command and "stop" in command
        assert "init --commit" in command
        skill = (SOURCE / "skills/taskpilot/SKILL.md").read_text(encoding="utf-8")
        assert skill.startswith("---\n") and "name: taskpilot" in skill
        assert "resume" in skill and "stop" in skill
        assert "status --bar" in skill
        assert "init --commit" in skill
        assert len(skill.splitlines()) < 500
        launcher = SOURCE / "bin/taskpilot"
        result = subprocess.run([sys.executable, str(launcher), "--help"], capture_output=True, text=True)
        assert result.returncode == 0 and "taskpilot" in result.stdout

    def test_plugin_can_run_after_copy_outside_repository(self, install_env) -> None:
        plugin, home, repo, _ = install_env
        result = run(plugin, "install.py", home, repo, "--host", "cursor", "--scope", "local")
        assert result.returncode == 0, result.stderr
        core = home / ".cursor/plugins/local/taskpilot/scripts/task_runner.py"
        help_result = subprocess.run([sys.executable, str(core), "--help"], capture_output=True, text=True)
        assert help_result.returncode == 0
        subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
        initialized = subprocess.run(
            [sys.executable, str(core), "init", "--repo", str(repo)],
            capture_output=True, text=True,
        )
        assert initialized.returncode == 0, initialized.stderr
        assert (repo / "taskpilot/config.toml").is_file()
        assert not (repo / ".taskpilot.toml").exists()
        assert (repo / "taskpilot/README.md").is_file()
        assert (repo / "taskpilot/AGENTS.md").is_file()
        assert (repo / "taskpilot/agents.toml").is_file()
        assert (repo / "taskpilot/routing.toml").is_file()
        assert (repo / "taskpilot/tasks/TASK-0001.md").is_file()
