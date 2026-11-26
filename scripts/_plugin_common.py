"""Shared validation, hashing and host adapters for TaskPilot installers.

Author: TaskPilot contributors
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

PLUGIN_NAME = "taskpilot"
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
RUNTIME_NAMES = {"__pycache__", ".pytest_cache", ".ruff_cache", ".DS_Store"}


def receipt_path() -> Path:
    return Path.home() / ".cursor" / "taskpilot" / "install-receipt.json"


class InstallError(Exception):
    """A safe installation failure that should be shown without a traceback."""


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_hashes(root: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in RUNTIME_NAMES or part.endswith(".pyc") for part in relative.parts):
            continue
        if path.is_symlink():
            raise InstallError(f"插件包含符号链接，拒绝安装：{relative}")
        if path.is_file():
            result[relative.as_posix()] = digest(path)
    return result


def validate_plugin(root: Path = PLUGIN_ROOT) -> dict[str, Any]:
    if sys.version_info < (3, 11):
        raise InstallError("TaskPilot 需要 Python 3.11 或更高版本")
    if root.name != PLUGIN_NAME:
        raise InstallError("插件目录名必须为 taskpilot")
    required = (
        "scripts/task_runner.py", "scripts/install.py", "scripts/uninstall.py",
        "skills/taskpilot/SKILL.md", "commands/taskpilot.md", "bin/taskpilot",
        "templates/taskpilot.toml", "templates/tasks.md", "templates/status.md",
        "README.md", "MIGRATION.md", ".qoder-plugin/plugin.json", ".cursor-plugin/plugin.json",
    )
    for relative in required:
        if not (root / relative).is_file():
            raise InstallError(f"插件缺少必需文件：{relative}")
    for relative in (".qoder-plugin/plugin.json", ".cursor-plugin/plugin.json"):
        manifest = json.loads((root / relative).read_text(encoding="utf-8"))
        if manifest.get("name") != PLUGIN_NAME:
            raise InstallError(f"{relative} 名称必须为 {PLUGIN_NAME}")
        for key in ("skills", "commands"):
            target = manifest.get(key)
            if not isinstance(target, str) or not target.startswith("./"):
                raise InstallError(f"{relative} 的 {key} 路径无效")
            if not (root / target).is_dir():
                raise InstallError(f"{relative} 声明的目录不存在：{target}")
    skill = (root / "skills/taskpilot/SKILL.md").read_text(encoding="utf-8")
    if not skill.startswith("---\n") or "\nname: taskpilot\n" not in skill:
        raise InstallError("Skill frontmatter 无效")
    if "TrustedPDE" in (root / "scripts/task_runner.py").read_text(encoding="utf-8"):
        raise InstallError("核心不得依赖具体项目")
    return {"name": PLUGIN_NAME, "version": "0.1.0", "source_hash": digest(root / "scripts/task_runner.py")}


def run(command: list[str], cwd: Path | None = None) -> str:
    process = subprocess.run(command, cwd=cwd, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", check=False)
    if process.returncode:
        detail = (process.stderr or process.stdout).strip()
        raise InstallError(f"命令失败：{' '.join(command[:3])}：{detail}")
    return process.stdout.strip()


def qoder_cli() -> str:
    for name in ("qoder-cn", "qoder"):
        found = shutil.which(name)
        if found:
            return found
    raise InstallError("未找到 qoder-cn 或 qoder CLI")


def qoder_list(cli: str, repo: Path, scope: str) -> str:
    return run([cli, "plugin", "list", "--json", "--scope", scope], cwd=repo)


def qoder_installed(output: str) -> bool:
    try:
        data = json.loads(output)
    except json.JSONDecodeError:
        return PLUGIN_NAME in output
    return PLUGIN_NAME in json.dumps(data, ensure_ascii=False)


def cursor_paths() -> tuple[Path, Path]:
    return Path.home() / ".cursor/plugins/local" / PLUGIN_NAME, Path.home() / ".cursor/commands/taskpilot.md"


def cursor_wrapper(core: Path) -> str:
    interpreter = Path(sys.executable).resolve()
    return (
        "---\ndescription: 启动、查看或控制 TaskPilot 任务队列\n---\n\n"
        "使用 TaskPilot Skill，通过以下核心执行用户请求：\n\n"
        f"`\"{interpreter}\" \"{core}\" <命令> --repo <项目根>`\n\n"
        "无参数时激活并循环执行；status 只读查看；stop 停止；retry TASK 重试。\n"
    )


def install_cursor(root: Path, dry_run: bool) -> dict[str, Any]:
    target, wrapper = cursor_paths()
    if target.exists() or target.is_symlink() or wrapper.exists() or wrapper.is_symlink():
        raise InstallError("Cursor 目标已存在；拒绝覆盖未托管安装")
    if dry_run:
        return {"result": "dry-run", "host": "cursor", "target": str(target)}
    hashes = tree_hashes(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(root, target, ignore=shutil.ignore_patterns(*RUNTIME_NAMES, "*.pyc"))
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    wrapper.write_text(cursor_wrapper(target / "scripts/task_runner.py"), encoding="utf-8")
    receipt = {
        "name": PLUGIN_NAME, "version": "0.1.0", "host": "cursor",
        "target": str(target), "wrapper": str(wrapper),
        "files": hashes, "wrapper_hash": digest(wrapper),
    }
    receipt_file = receipt_path()
    receipt_file.parent.mkdir(parents=True, exist_ok=True)
    receipt_file.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"result": "installed", "host": "cursor", "target": str(target)}


def uninstall_cursor(dry_run: bool) -> dict[str, Any]:
    target, wrapper = cursor_paths()
    receipt_file = receipt_path()
    if not receipt_file.is_file():
        raise InstallError("缺少 Cursor 安装回执，拒绝删除")
    receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
    if receipt.get("name") != PLUGIN_NAME or Path(receipt.get("target", "")) != target:
        raise InstallError("安装回执与目标不匹配，拒绝删除")
    if Path(receipt.get("wrapper", "")) != wrapper:
        raise InstallError("命令包装路径与回执不匹配，拒绝删除")
    if tree_hashes(target) != receipt.get("files") or digest(wrapper) != receipt.get("wrapper_hash"):
        raise InstallError("安装文件已被修改，拒绝删除；请人工检查")
    if dry_run:
        return {"result": "dry-run", "host": "cursor", "target": str(target)}
    shutil.rmtree(target)
    wrapper.unlink()
    receipt_file.unlink()
    return {"result": "uninstalled", "host": "cursor"}


def common_parser(description: str) -> Any:
    import argparse

    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--host", choices=("qoder", "cursor"), required=True)
    parser.add_argument("--scope", choices=("project", "user", "local"), default="project")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--dry-run", action="store_true")
    return parser


def emit(values: dict[str, Any]) -> None:
    print(" ".join(f"{key}={json.dumps(str(value), ensure_ascii=False)}" for key, value in values.items()))


def environment_repo(value: Path) -> Path:
    return value.resolve()
