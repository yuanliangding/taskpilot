#!/usr/bin/env python3
"""Build deterministic Qoder and Cursor plugin archives with checksums."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import stat
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMON_DIRECTORIES = ("assets", "bin", "commands", "scripts", "skills", "templates")
COMMON_FILES = (
    "CHANGELOG.md", "GUIDE.en.md", "GUIDE.md", "LICENSE", "README.md", "README.en.md",
)
EXCLUDED_NAMES = {
    ".DS_Store",
    ".git",
    ".github",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "tests",
}
FORBIDDEN_SUFFIXES = {".key", ".pem", ".pyc", ".pyo"}
EXCLUDED_FILES = {Path("scripts/release.py")}
QODER_MANIFEST = Path(".qoder-plugin/plugin.json")
CURSOR_MANIFEST = Path(".cursor-plugin/plugin.json")
MAX_QODER_ZIP_BYTES = 20 * 1024 * 1024


class PackageError(Exception):
    """A safe packaging failure."""


def read_json(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PackageError(f"无法读取 {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise PackageError(f"{path} 必须是 JSON 对象")
    return data


def plugin_version() -> str:
    qoder = read_json(ROOT / QODER_MANIFEST)
    cursor = read_json(ROOT / CURSOR_MANIFEST)
    common = (ROOT / "scripts/_plugin_common.py").read_text(encoding="utf-8")
    match = re.search(r'^PLUGIN_VERSION = "([^"]+)"$', common, re.MULTILINE)
    if match is None:
        raise PackageError("无法从 scripts/_plugin_common.py 读取 PLUGIN_VERSION")
    installer = (ROOT / "install.sh").read_text(encoding="utf-8")
    installer_match = re.search(r'^INSTALLER_VERSION="([^"]+)"$', installer, re.MULTILINE)
    if installer_match is None:
        raise PackageError("无法从 install.sh 读取 INSTALLER_VERSION")
    versions = {
        str(qoder.get("version", "")), str(cursor.get("version", "")),
        match.group(1), installer_match.group(1),
    }
    if len(versions) != 1 or "" in versions:
        raise PackageError(f"版本号不一致：{sorted(versions)}")
    version = versions.pop()
    if re.fullmatch(r"\d+\.\d+\.\d+", version) is None:
        raise PackageError(f"版本号不是语义化版本：{version}")
    return version


def excluded(relative: Path) -> bool:
    for part in relative.parts:
        if part in EXCLUDED_NAMES or part == ".env" or part.startswith(".env."):
            return True
        if any(part.endswith(suffix) for suffix in FORBIDDEN_SUFFIXES):
            return True
    return False


def collect_files(kind: str) -> list[Path]:
    manifest = QODER_MANIFEST if kind == "qoder" else CURSOR_MANIFEST
    required = [ROOT / manifest, *(ROOT / name for name in COMMON_FILES)]
    required.extend(ROOT / name for name in COMMON_DIRECTORIES)
    for path in required:
        if not path.exists():
            raise PackageError(f"缺少发布文件：{path.relative_to(ROOT)}")

    files: list[Path] = []
    for relative_name in (str(manifest), *COMMON_FILES, *COMMON_DIRECTORIES):
        path = ROOT / relative_name
        candidates = path.rglob("*") if path.is_dir() else [path]
        for candidate in candidates:
            relative = candidate.relative_to(ROOT)
            if relative in EXCLUDED_FILES or excluded(relative):
                continue
            if candidate.is_symlink():
                raise PackageError(f"发布包包含符号链接：{relative}")
            if candidate.is_file():
                files.append(candidate)
    return sorted(set(files))


def zip_info(path: Path, relative: Path) -> zipfile.ZipInfo:
    executable = bool(path.stat().st_mode & 0o111)
    info = zipfile.ZipInfo(relative.as_posix(), date_time=(1980, 1, 1, 0, 0, 0))
    info.create_system = 3
    info.external_attr = (stat.S_IFREG | (0o755 if executable else 0o644)) << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def build_archive(kind: str, output_dir: Path, version: str) -> Path:
    files = collect_files(kind)
    output_dir.mkdir(parents=True, exist_ok=True)
    archive = output_dir / f"taskpilot-{kind}-{version}.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in files:
            bundle.writestr(zip_info(path, path.relative_to(ROOT)), path.read_bytes())
    if kind == "qoder" and archive.stat().st_size > MAX_QODER_ZIP_BYTES:
        raise PackageError("Qoder 发布包超过 20 MB 限制")
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{checksum}  {archive.name}\n", encoding="utf-8")
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 TaskPilot 发布包")
    parser.add_argument("--kind", choices=("all", "qoder", "cursor"), default="all")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    try:
        version = plugin_version()
        kinds = ("qoder", "cursor") if args.kind == "all" else (args.kind,)
        for kind in kinds:
            archive = build_archive(kind, args.output_dir.resolve(), version)
            print(f"{kind}: {archive}")
    except (PackageError, OSError) as exc:
        print(f"error.code=package message={exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
