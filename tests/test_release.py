"""Contracts for the project-level release command."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VERSION = json.loads((ROOT / ".qoder-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
SPEC = importlib.util.spec_from_file_location("taskpilot_release", ROOT / "scripts/release.py")
assert SPEC is not None and SPEC.loader is not None
release = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = release
SPEC.loader.exec_module(release)


def write_metadata(root: Path, version: str = VERSION) -> None:
    manifest = root / ".qoder-plugin/plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "taskpilot", "version": version}), encoding="utf-8")
    (root / "CHANGELOG.md").write_text(
        f"# Changelog\n\n## [Unreleased]\n\n## [{version}] - 2026-11-28\n\n### Added\n\n- release\n",
        encoding="utf-8",
    )


def write_archive(path: Path, manifest: str, version: str = VERSION) -> None:
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr(manifest, json.dumps({"name": "taskpilot", "version": version}))
    checksum = hashlib.sha256(path.read_bytes()).hexdigest()
    path.with_suffix(".zip.sha256").write_text(f"{checksum}  {path.name}\n", encoding="utf-8")


def test_manifest_version_uses_qoder_manifest(tmp_path: Path) -> None:
    write_metadata(tmp_path)
    assert release.manifest_version(tmp_path) == VERSION


def test_manifest_version_rejects_invalid_semver(tmp_path: Path) -> None:
    write_metadata(tmp_path, "next")
    with pytest.raises(release.ReleaseError, match="版本号无效"):
        release.manifest_version(tmp_path)


def test_validate_changelog_accepts_empty_unreleased(tmp_path: Path) -> None:
    write_metadata(tmp_path)
    release.validate_changelog(tmp_path, VERSION)


def test_validate_changelog_rejects_unreleased_content(tmp_path: Path) -> None:
    write_metadata(tmp_path)
    path = tmp_path / "CHANGELOG.md"
    content = path.read_text(encoding="utf-8").replace("## [Unreleased]\n", "## [Unreleased]\n\n- pending\n")
    path.write_text(content, encoding="utf-8")
    with pytest.raises(release.ReleaseError, match="Unreleased"):
        release.validate_changelog(tmp_path, VERSION)


def test_validate_changelog_requires_release_heading(tmp_path: Path) -> None:
    write_metadata(tmp_path)
    with pytest.raises(release.ReleaseError, match="正式版本标题"):
        release.validate_changelog(tmp_path, "9.9.9")


def test_verify_archive_accepts_root_manifest_and_checksum(tmp_path: Path) -> None:
    archive = tmp_path / f"taskpilot-qoder-{VERSION}.zip"
    write_archive(archive, ".qoder-plugin/plugin.json")
    assert release.verify_archive(archive, "qoder", VERSION) == archive.stat().st_size


def test_verify_archive_rejects_nested_manifest(tmp_path: Path) -> None:
    archive = tmp_path / f"taskpilot-qoder-{VERSION}.zip"
    write_archive(archive, "taskpilot/.qoder-plugin/plugin.json")
    with pytest.raises(release.ReleaseError, match="顶层缺少"):
        release.verify_archive(archive, "qoder", VERSION)


def test_verify_archive_rejects_version_mismatch(tmp_path: Path) -> None:
    archive = tmp_path / f"taskpilot-qoder-{VERSION}.zip"
    write_archive(archive, ".qoder-plugin/plugin.json", "9.9.9")
    with pytest.raises(release.ReleaseError, match="版本号"):
        release.verify_archive(archive, "qoder", VERSION)


def test_verify_archive_rejects_bad_checksum(tmp_path: Path) -> None:
    archive = tmp_path / f"taskpilot-qoder-{VERSION}.zip"
    write_archive(archive, ".qoder-plugin/plugin.json")
    archive.with_suffix(".zip.sha256").write_text("invalid\n", encoding="utf-8")
    with pytest.raises(release.ReleaseError, match="校验值"):
        release.verify_archive(archive, "qoder", VERSION)
