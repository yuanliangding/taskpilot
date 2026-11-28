"""Release archive structure, checksum and version consistency contracts."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_VERSION = json.loads((ROOT / ".qoder-plugin/plugin.json").read_text(encoding="utf-8"))["version"]


def run_builder(source: Path, output: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable, str(source / "scripts/release.py"), "--build-only",
            "--output-dir", str(output), *extra,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        check=False,
    )


def copy_source(tmp_path: Path) -> Path:
    source = tmp_path / "source"
    shutil.copytree(
        ROOT,
        source,
        ignore=shutil.ignore_patterns(
            ".git", ".github", ".pytest_cache", ".ruff_cache", "__pycache__", "*.pyc", "dist"
        ),
    )
    return source


def test_build_only_does_not_change_version_files(tmp_path: Path) -> None:
    relatives = (
        ".qoder-plugin/plugin.json", ".cursor-plugin/plugin.json",
        "scripts/_plugin_common.py", "install.sh", "CHANGELOG.md", "GUIDE.md", "GUIDE.en.md",
    )
    before = {relative: (ROOT / relative).read_bytes() for relative in relatives}

    result = run_builder(ROOT, tmp_path / "dist")

    assert result.returncode == 0, result.stderr
    assert {relative: (ROOT / relative).read_bytes() for relative in relatives} == before


def test_build_only_rejects_version_bump(tmp_path: Path) -> None:
    result = run_builder(ROOT, tmp_path / "dist", "--bump", "patch")

    assert result.returncode == 2
    assert "--build-only 不能与 --bump 同时使用" in result.stderr


def test_archives_have_host_specific_manifests_and_checksums(tmp_path: Path) -> None:
    output = tmp_path / "dist"
    result = run_builder(ROOT, output)
    assert result.returncode == 0, result.stderr

    for kind, manifest, other_manifest in (
        ("qoder", ".qoder-plugin/plugin.json", ".cursor-plugin/plugin.json"),
        ("cursor", ".cursor-plugin/plugin.json", ".qoder-plugin/plugin.json"),
    ):
        archive = output / f"taskpilot-{kind}-{PLUGIN_VERSION}.zip"
        checksum_file = archive.with_suffix(".zip.sha256")
        assert archive.is_file() and checksum_file.is_file()
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        assert checksum_file.read_text(encoding="utf-8") == f"{digest}  {archive.name}\n"
        with zipfile.ZipFile(archive) as bundle:
            names = set(bundle.namelist())
            manifest_data = json.loads(bundle.read(manifest))
        assert manifest_data["name"] == "taskpilot"
        assert manifest_data["version"] == PLUGIN_VERSION
        assert manifest in names
        assert other_manifest not in names
        assert "skills/taskpilot/SKILL.md" in names
        assert "scripts/task_runner.py" in names
        assert "scripts/task_routing.py" in names
        assert "scripts/release.py" not in names
        assert "scripts/package.py" not in names
        assert "templates/agents.toml" in names
        assert "templates/routing.toml" in names
        assert "templates/task_detail.md" in names
        assert "templates/workspace_README.md" in names
        assert "templates/workspace_AGENTS.md" in names
        assert "assets/architecture.svg" in names
        assert "assets/handshake.svg" in names
        assert "README.en.md" in names
        assert "MIGRATION.md" not in names
        assert "MIGRATION.en.md" not in names
        assert "GUIDE.md" in names
        assert "GUIDE.en.md" in names
        assert "DESIGN.md" in names
        assert "DESIGN.en.md" in names
        assert "LICENSE" in names
        assert ".taskpilot.toml" not in names
        assert not any(name.startswith("taskpilot/") for name in names)
        assert not any(name.startswith(("tests/", ".git/", ".github/")) for name in names)
        assert not any(name.endswith((".pyc", ".pyo", ".pem", ".key")) for name in names)


def test_archives_are_deterministic(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    assert run_builder(ROOT, first).returncode == 0
    assert run_builder(ROOT, second).returncode == 0
    for kind in ("qoder", "cursor"):
        name = f"taskpilot-{kind}-{PLUGIN_VERSION}.zip"
        assert (first / name).read_bytes() == (second / name).read_bytes()


@pytest.mark.parametrize(
    "relative",
    [".qoder-plugin/plugin.json", ".cursor-plugin/plugin.json", "scripts/_plugin_common.py", "install.sh"],
)
def test_version_mismatch_is_rejected(tmp_path: Path, relative: str) -> None:
    source = copy_source(tmp_path)
    target = source / relative
    if target.suffix == ".json":
        data = json.loads(target.read_text(encoding="utf-8"))
        data["version"] = "9.9.9"
        target.write_text(json.dumps(data), encoding="utf-8")
    else:
        content = target.read_text(encoding="utf-8")
        target.write_text(content.replace(f'"{PLUGIN_VERSION}"', '"9.9.9"', 1), encoding="utf-8")
    result = run_builder(source, tmp_path / "dist")
    assert result.returncode == 2
    assert "版本号不一致" in result.stderr


def test_symlink_is_rejected(tmp_path: Path) -> None:
    source = copy_source(tmp_path)
    try:
        (source / "skills/taskpilot/linked.md").symlink_to(source / "README.md")
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows 未启用创建符号链接所需的权限")
        raise
    result = run_builder(source, tmp_path / "dist")
    assert result.returncode == 2
    assert "符号链接" in result.stderr
