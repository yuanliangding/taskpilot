"""Release archive structure, checksum and version consistency contracts."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGER = ROOT / "scripts/package.py"


def run_packager(source: Path, output: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(source / "scripts/package.py"), "--output-dir", str(output)],
        capture_output=True,
        text=True,
        encoding="utf-8",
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


def test_archives_have_host_specific_manifests_and_checksums(tmp_path: Path) -> None:
    output = tmp_path / "dist"
    result = run_packager(ROOT, output)
    assert result.returncode == 0, result.stderr

    for kind, manifest, other_manifest in (
        ("qoder", ".qoder-plugin/plugin.json", ".cursor-plugin/plugin.json"),
        ("cursor", ".cursor-plugin/plugin.json", ".qoder-plugin/plugin.json"),
    ):
        archive = output / f"taskpilot-{kind}-0.3.0.zip"
        checksum_file = archive.with_suffix(".zip.sha256")
        assert archive.is_file() and checksum_file.is_file()
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        assert checksum_file.read_text(encoding="utf-8") == f"{digest}  {archive.name}\n"
        with zipfile.ZipFile(archive) as bundle:
            names = set(bundle.namelist())
            manifest_data = json.loads(bundle.read(manifest))
        assert manifest_data["name"] == "taskpilot"
        assert manifest_data["version"] == "0.3.0"
        assert manifest in names
        assert other_manifest not in names
        assert "skills/taskpilot/SKILL.md" in names
        assert "scripts/task_runner.py" in names
        assert "scripts/task_routing.py" in names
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
        assert "LICENSE" in names
        assert ".taskpilot.toml" not in names
        assert not any(name.startswith("taskpilot/") for name in names)
        assert not any(name.startswith(("tests/", ".git/", ".github/")) for name in names)
        assert not any(name.endswith((".pyc", ".pyo", ".pem", ".key")) for name in names)


def test_archives_are_deterministic(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    assert run_packager(ROOT, first).returncode == 0
    assert run_packager(ROOT, second).returncode == 0
    for kind in ("qoder", "cursor"):
        name = f"taskpilot-{kind}-0.3.0.zip"
        assert (first / name).read_bytes() == (second / name).read_bytes()


def test_version_mismatch_is_rejected(tmp_path: Path) -> None:
    source = copy_source(tmp_path)
    manifest = source / ".cursor-plugin/plugin.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["version"] = "9.9.9"
    manifest.write_text(json.dumps(data), encoding="utf-8")
    result = run_packager(source, tmp_path / "dist")
    assert result.returncode == 2
    assert "版本号不一致" in result.stderr


def test_symlink_is_rejected(tmp_path: Path) -> None:
    source = copy_source(tmp_path)
    (source / "skills/taskpilot/linked.md").symlink_to(source / "README.md")
    result = run_packager(source, tmp_path / "dist")
    assert result.returncode == 2
    assert "符号链接" in result.stderr
