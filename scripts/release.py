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
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
MAX_QODER_ZIP_BYTES = 20 * 1024 * 1024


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
    heading = rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}$"
    if re.search(heading, content, re.MULTILINE) is None:
        raise ReleaseError(f"CHANGELOG.md 缺少 {version} 的正式版本标题和日期")
    unreleased = re.search(
        r"^## \[Unreleased\][ \t]*\n(.*?)(?=^## \[|\Z)",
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
    args = parser.parse_args()

    try:
        for module in ("pytest", "ruff", "pyright"):
            if importlib.util.find_spec(module) is None:
                raise ReleaseError(f"缺少开发依赖 {module}；请运行 python -m pip install pytest ruff pyright")
        if not args.allow_dirty:
            ensure_clean_worktree(ROOT)
        version = manifest_version(ROOT)
        validate_changelog(ROOT, version)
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
        print(f"error.code=release message={exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("release interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
