"""Contracts for the project-level release command."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
import zipfile
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
VERSION = json.loads((ROOT / ".qoder-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
SPEC = importlib.util.spec_from_file_location("taskpilot_release", ROOT / "scripts/release.py")
assert SPEC is not None and SPEC.loader is not None
release = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = release
SPEC.loader.exec_module(release)

RELEASE_OPTIONS = {
    "--help",
    "--kind",
    "--output-dir",
    "--allow-dirty",
    "--bump",
    "--no-bump",
    "--build-only",
}


def test_release_help_lists_every_option() -> None:
    help_text = release.create_parser().format_help()

    assert set(re.findall(r"--[a-z][a-z-]*", help_text)) == RELEASE_OPTIONS
    assert "--kind {qoder,cursor,all}" in help_text
    assert "--output-dir PATH" in help_text
    assert "--bump {patch,minor,major}" in help_text
    assert "完整发布默认 qoder" in help_text
    assert "--build-only 默认 all" in help_text


@pytest.mark.parametrize(
    ("relative", "heading"),
    [("GUIDE.md", "参数说明"), ("GUIDE.en.md", "Options")],
)
def test_release_options_have_dedicated_guide_sections(relative: str, heading: str) -> None:
    content = (ROOT / relative).read_text(encoding="utf-8")
    matches = re.findall(
        rf"^### {re.escape(heading)}\r?\n(.*?)(?=^### |\Z)",
        content,
        re.MULTILINE | re.DOTALL,
    )

    assert len(matches) == 1
    section = matches[0]
    option_cells = [line.split("|")[1] for line in section.splitlines() if line.startswith("| `")]
    documented = {
        option
        for cell in option_cells
        for option in re.findall(r"`(--[a-z][a-z-]*)", cell)
    }
    assert RELEASE_OPTIONS <= documented


def write_metadata(root: Path, version: str = VERSION) -> None:
    manifest = root / ".qoder-plugin/plugin.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "taskpilot", "version": version}), encoding="utf-8")
    (root / "CHANGELOG.md").write_text(
        f"# Changelog\n\n## [Unreleased]\n\n## [{version}] - 2026-11-28\n\n### Added\n\n- release\n",
        encoding="utf-8",
    )


def write_versioned_project(root: Path, version: str = "1.2.3") -> None:
    files = {
        ".qoder-plugin/plugin.json": '{\n  "name": "taskpilot",\n  "version": "' + version + '"\n}\n',
        ".cursor-plugin/plugin.json": '{\n  "name": "taskpilot",\n  "version": "' + version + '"\n}\n',
        "scripts/_plugin_common.py": f'PLUGIN_VERSION = "{version}"\n',
        "install.sh": f'INSTALLER_VERSION="{version}"\n',
        "GUIDE.md": f"curl --ref v{version}\n",
        "GUIDE.en.md": f"curl --ref v{version}\n",
        "tests/test_versions.py": f'EXPECTED = "{version}"\n',
        "CHANGELOG.md": (
            "# Changelog\n\n## [Unreleased]\n\n### Added\n\n- automatic bump\n\n"
            f"## [{version}] - 2026-11-01\n\n### Added\n\n- previous\n"
        ),
    }
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.replace("\n", "\r\n").encode("utf-8"))


@pytest.mark.parametrize(
    ("part", "expected"),
    [("patch", "1.2.4"), ("minor", "1.3.0"), ("major", "2.0.0")],
)
def test_bump_version(part: str, expected: str) -> None:
    assert release.bump_version("1.2.3", part) == expected


def test_bump_version_rejects_invalid_part() -> None:
    with pytest.raises(release.ReleaseError, match="不支持"):
        release.bump_version("1.2.3", "invalid")


def test_prepare_version_bump_updates_all_managed_files(tmp_path: Path) -> None:
    write_versioned_project(tmp_path)

    version, snapshots = release.prepare_version_bump(tmp_path, "minor", date(2026, 11, 28))

    assert version == "1.3.0"
    assert release.manifest_version(tmp_path) == "1.3.0"
    assert json.loads((tmp_path / ".cursor-plugin/plugin.json").read_text(encoding="utf-8"))["version"] == "1.3.0"
    assert 'PLUGIN_VERSION = "1.3.0"' in (tmp_path / "scripts/_plugin_common.py").read_text(encoding="utf-8")
    assert 'INSTALLER_VERSION="1.3.0"' in (tmp_path / "install.sh").read_text(encoding="utf-8")
    assert "--ref v1.3.0" in (tmp_path / "GUIDE.md").read_text(encoding="utf-8")
    assert "--ref v1.3.0" in (tmp_path / "GUIDE.en.md").read_text(encoding="utf-8")
    assert 'EXPECTED = "1.3.0"' in (tmp_path / "tests/test_versions.py").read_text(encoding="utf-8")
    changelog = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [Unreleased]\n\n## [1.3.0] - 2026-11-28" in changelog
    assert "- automatic bump" in changelog
    assert "## [1.2.3] - 2026-11-01" in changelog
    assert b"\n" not in (tmp_path / "GUIDE.md").read_bytes().replace(b"\r\n", b"")

    release.restore_files(snapshots)
    assert release.manifest_version(tmp_path) == "1.2.3"


def test_prepare_version_bump_rolls_back_partial_updates(tmp_path: Path) -> None:
    write_versioned_project(tmp_path)
    (tmp_path / "GUIDE.en.md").write_text("missing version example\n", encoding="utf-8")
    before = {path: path.read_bytes() for path in release.managed_version_files(tmp_path)}

    with pytest.raises(release.ReleaseError, match="定位唯一版本号"):
        release.prepare_version_bump(tmp_path, "patch", date(2026, 11, 28))

    assert {path: path.read_bytes() for path in before} == before


def test_prepare_version_bump_rejects_empty_unreleased(tmp_path: Path) -> None:
    write_versioned_project(tmp_path)
    path = tmp_path / "CHANGELOG.md"
    path.write_text("# Changelog\n\n## [Unreleased]\n\n## [1.2.3] - 2026-11-01\n", encoding="utf-8")
    before = {item: item.read_bytes() for item in release.managed_version_files(tmp_path)}

    with pytest.raises(release.ReleaseError, match="没有可发布内容"):
        release.prepare_version_bump(tmp_path, "patch", date(2026, 11, 28))

    assert {item: item.read_bytes() for item in before} == before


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
