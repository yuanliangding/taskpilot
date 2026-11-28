#!/usr/bin/env python3
"""Run release checks and build verified TaskPilot plugin archives."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
MAX_QODER_ZIP_BYTES = 20 * 1024 * 1024
VERSION_FILES = (
    ".qoder-plugin/plugin.json",
    ".cursor-plugin/plugin.json",
    "scripts/_plugin_common.py",
    "install.sh",
)
GUIDE_FILES = ("GUIDE.md", "GUIDE.en.md")


class ReleaseError(Exception):
    """A release failure that should be shown without a traceback."""


def run_command(
    command: list[str], cwd: Path = ROOT, env: dict[str, str] | None = None
) -> None:
    print(f"+ {subprocess.list2cmdline(command)}", flush=True)
    try:
        result = subprocess.run(command, cwd=cwd, env=env, check=False)
    except FileNotFoundError as exc:
        raise ReleaseError(f"找不到命令：{command[0]}") from exc
    if result.returncode:
        raise ReleaseError(f"命令失败，退出码 {result.returncode}：{command[0]}")


def manifest_version(root: Path) -> str:
    path = root / ".qoder-plugin/plugin.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReleaseError(f"无法读取 {path}: {exc}") from exc
    version = data.get("version") if isinstance(data, dict) else None
    if not isinstance(version, str) or re.fullmatch(r"\d+\.\d+\.\d+", version) is None:
        raise ReleaseError(".qoder-plugin/plugin.json 中的版本号无效")
    return version


def bump_version(version: str, part: str) -> str:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    if match is None:
        raise ReleaseError(f"版本号不是语义化版本：{version}")
    major, minor, patch = (int(value) for value in match.groups())
    if part == "major":
        major, minor, patch = major + 1, 0, 0
    elif part == "minor":
        minor, patch = minor + 1, 0
    elif part == "patch":
        patch += 1
    else:
        raise ReleaseError(f"不支持的版本递增类型：{part}")
    return f"{major}.{minor}.{patch}"


def managed_version_files(root: Path) -> list[Path]:
    files = [root / relative for relative in (*VERSION_FILES, *GUIDE_FILES, "CHANGELOG.md")]
    files.extend(sorted((root / "tests").glob("*.py")))
    return files


def restore_files(snapshots: dict[Path, bytes]) -> None:
    for path, content in snapshots.items():
        path.write_bytes(content)


def replace_required(path: Path, content: str, pattern: str, replacement: str) -> str:
    updated, count = re.subn(pattern, replacement, content, flags=re.MULTILINE)
    if count != 1:
        raise ReleaseError(f"无法在 {path} 中定位唯一版本号")
    return updated


def update_version_files(root: Path, current: str, version: str) -> None:
    for relative in VERSION_FILES:
        path = root / relative
        content = path.read_bytes().decode("utf-8")
        if relative.endswith(".json"):
            pattern = r'("version"\s*:\s*")[^"]+(")'
        elif relative.endswith("_plugin_common.py"):
            pattern = r'^(PLUGIN_VERSION\s*=\s*")[^"]+(")\r?$'
        else:
            pattern = r'^(INSTALLER_VERSION\s*=\s*")[^"]+(")\r?$'
        content = replace_required(path, content, pattern, rf'\g<1>{version}\g<2>')
        path.write_bytes(content.encode("utf-8"))

    for relative in GUIDE_FILES:
        path = root / relative
        content = path.read_bytes().decode("utf-8")
        content = replace_required(
            path, content, r"(--ref\s+v)\d+\.\d+\.\d+", rf"\g<1>{version}"
        )
        path.write_bytes(content.encode("utf-8"))

    for path in sorted((root / "tests").glob("*.py")):
        content = path.read_bytes().decode("utf-8")
        if current in content:
            path.write_bytes(content.replace(current, version).encode("utf-8"))


def update_changelog(root: Path, version: str, release_date: date | None = None) -> None:
    path = root / "CHANGELOG.md"
    content = path.read_bytes().decode("utf-8")
    if re.search(rf"^## \[{re.escape(version)}\]", content, re.MULTILINE):
        raise ReleaseError(f"CHANGELOG.md 已包含版本 {version}")
    match = re.search(
        r"^## \[Unreleased\][ \t]*\r?\n(.*?)(?=^## \[|\Z)",
        content,
        re.MULTILINE | re.DOTALL,
    )
    if match is None:
        raise ReleaseError("CHANGELOG.md 缺少 Unreleased 章节")
    body = match.group(1).strip()
    if not body:
        raise ReleaseError("CHANGELOG.md 的 Unreleased 没有可发布内容")
    newline = "\r\n" if "\r\n" in content else "\n"
    released = date.today() if release_date is None else release_date
    section = newline.join(
        ["## [Unreleased]", "", f"## [{version}] - {released.isoformat()}", "", body, "", ""]
    )
    path.write_bytes((content[: match.start()] + section + content[match.end() :]).encode("utf-8"))


def validate_version_sync(root: Path, version: str) -> None:
    for relative in VERSION_FILES[:2]:
        data = json.loads((root / relative).read_text(encoding="utf-8"))
        if data.get("version") != version:
            raise ReleaseError(f"{relative} 版本必须为 {version}")
    common = (root / "scripts/_plugin_common.py").read_text(encoding="utf-8")
    installer = (root / "install.sh").read_text(encoding="utf-8")
    if f'PLUGIN_VERSION = "{version}"' not in common:
        raise ReleaseError(f"PLUGIN_VERSION 必须为 {version}")
    if f'INSTALLER_VERSION="{version}"' not in installer:
        raise ReleaseError(f"INSTALLER_VERSION 必须为 {version}")
    for relative in GUIDE_FILES:
        if f"--ref v{version}" not in (root / relative).read_text(encoding="utf-8"):
            raise ReleaseError(f"{relative} 缺少版本 {version} 的安装示例")


def prepare_version_bump(
    root: Path, part: str, release_date: date | None = None
) -> tuple[str, dict[Path, bytes]]:
    current = manifest_version(root)
    version = bump_version(current, part)
    snapshots = {path: path.read_bytes() for path in managed_version_files(root)}
    try:
        update_changelog(root, version, release_date)
        update_version_files(root, current, version)
        validate_version_sync(root, version)
        validate_changelog(root, version)
    except (OSError, ReleaseError):
        restore_files(snapshots)
        raise
    return version, snapshots


def ensure_clean_worktree(root: Path) -> None:
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "--untracked-files=normal"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise ReleaseError(f"无法检查 Git 工作区：{detail}")
    if result.stdout.strip():
        raise ReleaseError("请先提交并推送当前改动，或使用 --allow-dirty 进行开发校验：\n" + result.stdout)


def validate_changelog(root: Path, version: str) -> None:
    path = root / "CHANGELOG.md"
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReleaseError(f"无法读取 {path}: {exc}") from exc
    heading = rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}\r?$"
    if re.search(heading, content, re.MULTILINE) is None:
        raise ReleaseError(f"CHANGELOG.md 缺少 {version} 的正式版本标题和日期")
    unreleased = re.search(
        r"^## \[Unreleased\][ \t]*\r?\n(.*?)(?=^## \[|\Z)",
        content,
        re.MULTILINE | re.DOTALL,
    )
    if unreleased is not None and unreleased.group(1).strip():
        raise ReleaseError("CHANGELOG.md 的 Unreleased 仍有未发布内容，请先归入正式版本")


def find_bash() -> str:
    if os.name == "nt":
        candidates: list[Path] = []
        for variable in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(variable)
            if base:
                candidates.append(Path(base) / "Git/bin/bash.exe")
                if variable == "LOCALAPPDATA":
                    candidates.append(Path(base) / "Programs/Git/bin/bash.exe")
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
    found = shutil.which("bash")
    if found is None:
        raise ReleaseError("未找到 Bash；Windows 请安装 Git for Windows 并确保 Git Bash 可用")
    return found


def find_qoder() -> str:
    for name in ("qoder-cn", "qoder", "qodercli"):
        found = shutil.which(name)
        if found:
            return found
    raise ReleaseError("未找到 qoder-cn、qoder 或 qodercli CLI")


def verify_archive(archive: Path, kind: str, version: str) -> int:
    manifest = ".qoder-plugin/plugin.json" if kind == "qoder" else ".cursor-plugin/plugin.json"
    try:
        with zipfile.ZipFile(archive) as bundle:
            names = set(bundle.namelist())
            if manifest not in names:
                raise ReleaseError(f"{archive.name} 顶层缺少 {manifest}")
            for name in names:
                path = PurePosixPath(name)
                if path.is_absolute() or ".." in path.parts:
                    raise ReleaseError(f"{archive.name} 包含不安全路径：{name}")
            data = json.loads(bundle.read(manifest))
    except (OSError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
        raise ReleaseError(f"无法验证 {archive}: {exc}") from exc
    if not isinstance(data, dict) or data.get("name") != "taskpilot":
        raise ReleaseError(f"{archive.name} 的插件名称无效")
    if data.get("version") != version:
        raise ReleaseError(f"{archive.name} 的版本号与 {version} 不一致")
    size = archive.stat().st_size
    if kind == "qoder" and size > MAX_QODER_ZIP_BYTES:
        raise ReleaseError(f"{archive.name} 超过 Qoder 20 MB 限制")
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    expected = f"{checksum}  {archive.name}\n"
    checksum_path = archive.with_suffix(".zip.sha256")
    if not checksum_path.is_file() or checksum_path.read_text(encoding="utf-8") != expected:
        raise ReleaseError(f"{checksum_path.name} 缺失或校验值不正确")
    return size


def main() -> int:
    parser = argparse.ArgumentParser(description="完成 TaskPilot 发布检查并生成插件 ZIP")
    parser.add_argument("--kind", choices=("qoder", "cursor", "all"), default="qoder")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--allow-dirty", action="store_true", help="允许在未提交工作区上开发校验")
    parser.add_argument(
        "--bump", choices=("patch", "minor", "major"), default="patch",
        help="发布前自动递增版本，默认 patch",
    )
    parser.add_argument("--no-bump", action="store_true", help="仅验证当前版本，不递增版本号")
    args = parser.parse_args()

    snapshots: dict[Path, bytes] = {}
    try:
        for module in ("pytest", "ruff", "pyright"):
            if importlib.util.find_spec(module) is None:
                raise ReleaseError(f"缺少开发依赖 {module}；请运行 python -m pip install pytest ruff pyright")
        if not args.allow_dirty:
            ensure_clean_worktree(ROOT)
        if args.no_bump:
            version = manifest_version(ROOT)
            validate_changelog(ROOT, version)
        else:
            version, snapshots = prepare_version_bump(ROOT, args.bump)
            print(f"版本已递增：{version}", flush=True)
        validate_version_sync(ROOT, version)
        bash = find_bash()
        qoder = find_qoder()
        env = os.environ.copy()
        if os.name == "nt":
            env["PATH"] = (
                str(Path(sys.executable).parent)
                + os.pathsep
                + str(Path(bash).parent)
                + os.pathsep
                + env.get("PATH", "")
            )

        steps = [
            ("Shell 语法", [bash, "-n", "install.sh"]),
            ("回归测试", [sys.executable, "-m", "pytest", "-q", "tests"]),
            ("Lint", [sys.executable, "-m", "ruff", "check", "."]),
            ("类型检查", [sys.executable, "-m", "pyright", "--pythonpath", sys.executable]),
            ("Qoder 插件校验", [qoder, "plugins", "validate", "."]),
            (
                "构建发布包",
                [
                    sys.executable,
                    str(ROOT / "scripts/package.py"),
                    "--kind",
                    args.kind,
                    "--output-dir",
                    str(args.output_dir.resolve()),
                ],
            ),
        ]
        for index, (label, command) in enumerate(steps, start=1):
            print(f"\n[{index}/{len(steps)}] {label}", flush=True)
            run_command(command, env=env)

        output_dir = args.output_dir.resolve()
        kinds = ("qoder", "cursor") if args.kind == "all" else (args.kind,)
        print(f"\n发布包验证通过（TaskPilot {version}）：", flush=True)
        for kind in kinds:
            archive = output_dir / f"taskpilot-{kind}-{version}.zip"
            size = verify_archive(archive, kind, version)
            print(f"  {archive} ({size} bytes)", flush=True)
        return 0
    except (ReleaseError, OSError) as exc:
        if snapshots:
            restore_files(snapshots)
            print("发布失败，已回滚本次版本变更。", file=sys.stderr)
        print(f"error.code=release message={exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        if snapshots:
            restore_files(snapshots)
            print("发布中断，已回滚本次版本变更。", file=sys.stderr)
        print("release interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
