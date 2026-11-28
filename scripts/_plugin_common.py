"""Shared validation, hashing and host adapters for TaskPilot installers.

Author: TaskPilot contributors
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from os import PathLike
from pathlib import Path
from typing import Any

PLUGIN_NAME = "taskpilot"
PLUGIN_VERSION = "0.5.0"
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
RUNTIME_NAMES = {"__pycache__", ".pytest_cache", ".ruff_cache", ".DS_Store"}
INSTALL_IGNORE_NAMES = RUNTIME_NAMES | {".git", ".github", "tests", "dist", "build"}
INSTALL_ROOT_IGNORE_NAMES = {".taskpilot.toml", "taskpilot"}


def receipt_path() -> Path:
    return Path.home() / ".cursor" / "taskpilot" / "install-receipt.json"


class InstallError(Exception):
    """A safe installation failure that should be shown without a traceback."""


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _install_ignored(relative: Path) -> bool:
    root_ignored = bool(relative.parts and relative.parts[0] in INSTALL_ROOT_IGNORE_NAMES)
    return root_ignored or any(
        part in INSTALL_IGNORE_NAMES or part.endswith(".pyc") for part in relative.parts
    )


def _cursor_ignore(root: Path, directory: str | PathLike[str], names: list[str]) -> set[str]:
    ignored = {name for name in names if name in INSTALL_IGNORE_NAMES or name.endswith(".pyc")}
    if Path(directory).resolve() == root.resolve():
        ignored.update(INSTALL_ROOT_IGNORE_NAMES.intersection(names))
    return ignored


def tree_hashes(root: Path) -> dict[str, str]:
    if root.is_symlink():
        raise InstallError(f"拒绝读取符号链接目录：{root}")
    result: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if _install_ignored(relative):
            continue
        if path.is_symlink():
            raise InstallError(f"插件包含符号链接，拒绝安装：{relative}")
        if path.is_file():
            result[relative.as_posix()] = digest(path)
    return result


def validate_plugin(root: Path = PLUGIN_ROOT) -> dict[str, Any]:
    if root.name != PLUGIN_NAME:
        raise InstallError("插件目录名必须为 taskpilot")
    required = (
        "scripts/task_runner.py", "scripts/task_routing.py", "scripts/install.py", "scripts/uninstall.py",
        "scripts/_plugin_common.py", "skills/taskpilot/SKILL.md", "commands/taskpilot.md", "bin/taskpilot",
        "templates/taskpilot.toml", "templates/tasks.md", "templates/status.md",
        "templates/task_detail.md", "templates/agents.toml", "templates/routing.toml",
        "templates/workspace_README.md", "templates/workspace_AGENTS.md",
        "README.md", "README.en.md", "GUIDE.md", "GUIDE.en.md", "DESIGN.md", "DESIGN.en.md",
        ".qoder-plugin/plugin.json", ".cursor-plugin/plugin.json",
    )
    for relative in required:
        if not (root / relative).is_file():
            raise InstallError(f"插件缺少必需文件：{relative}")
    for relative in (".qoder-plugin/plugin.json", ".cursor-plugin/plugin.json"):
        manifest = json.loads((root / relative).read_text(encoding="utf-8"))
        if manifest.get("name") != PLUGIN_NAME:
            raise InstallError(f"{relative} 名称必须为 {PLUGIN_NAME}")
        if manifest.get("version") != PLUGIN_VERSION:
            raise InstallError(f"{relative} 版本必须为 {PLUGIN_VERSION}")
        for key in ("skills", "commands"):
            target = manifest.get(key)
            if not isinstance(target, str) or not target.startswith("./"):
                raise InstallError(f"{relative} 的 {key} 路径无效")
            if not (root / target).is_dir():
                raise InstallError(f"{relative} 声明的目录不存在：{target}")
    version_tuple(PLUGIN_VERSION)
    skill = (root / "skills/taskpilot/SKILL.md").read_text(encoding="utf-8")
    if not skill.startswith("---\n") or "\nname: taskpilot\n" not in skill:
        raise InstallError("Skill frontmatter 无效")
    if "TrustedPDE" in (root / "scripts/task_runner.py").read_text(encoding="utf-8"):
        raise InstallError("精灵核心不得依赖具体项目")
    return {"name": PLUGIN_NAME, "version": PLUGIN_VERSION, "source_hash": digest(root / "scripts/task_runner.py")}


def run(command: list[str], cwd: Path | None = None) -> str:
    process = subprocess.run(command, cwd=cwd, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", check=False)
    if process.returncode:
        detail = (process.stderr or process.stdout).strip()
        raise InstallError(f"命令失败：{' '.join(command[:3])}：{detail}")
    return process.stdout.strip()


def qoder_cli() -> str:
    for name in ("qoder-cn", "qoder", "qodercli"):
        found = shutil.which(name)
        if found:
            return found
    raise InstallError("未找到 qoder-cn、qoder 或 qodercli CLI")


def qoder_list(cli: str, repo: Path) -> str:
    return run([cli, "plugin", "list", "--json"], cwd=repo)


def qoder_entries(output: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(output)
    except json.JSONDecodeError as exc:
        raise InstallError("Qoder 插件列表不是有效 JSON") from exc
    entries = data if isinstance(data, list) else data.get("plugins", []) if isinstance(data, dict) else []
    if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
        raise InstallError("Qoder 插件列表格式无效")
    return entries


def qoder_find(output: str, scope: str, repo: Path | None = None) -> dict[str, Any] | None:
    for item in qoder_entries(output):
        if item.get("name") != PLUGIN_NAME or item.get("scope") != scope:
            continue
        project_path = item.get("projectPath")
        if scope in {"project", "local"} and repo is not None and project_path:
            if Path(str(project_path)).resolve() != repo.resolve():
                continue
        return item
    return None


def qoder_installed(output: str, scope: str, repo: Path | None = None) -> bool:
    return qoder_find(output, scope, repo) is not None


def qoder_source_is_local(entry: dict[str, Any]) -> bool:
    source = entry.get("source") or entry.get("id") or ""
    return isinstance(source, str) and source.endswith("@local")


def version_tuple(value: str) -> tuple[int, int, int]:
    parts = value.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise InstallError(f"版本号不是语义化版本：{value}")
    return int(parts[0]), int(parts[1]), int(parts[2])


def require_python() -> None:
    if sys.version_info < (3, 11):  # noqa: UP036 - 安装入口须在运行时明确拒绝旧解释器
        raise InstallError("需要 Python 3.11 或更高版本")


def cursor_paths() -> tuple[Path, Path]:
    return Path.home() / ".cursor/plugins/local" / PLUGIN_NAME, Path.home() / ".cursor/commands/taskpilot.md"


def cursor_wrapper(core: Path) -> str:
    interpreter = Path(sys.executable).resolve()
    return (
        "---\ndescription: 启动、查看或控制 TaskPilot 任务队列\n---\n\n"
        "使用 TaskPilot Skill，通过以下精灵核心执行用户请求：\n\n"
        f"`TASKPILOT_HOST=cursor \"{interpreter}\" \"{core}\" <命令> --repo <项目根>`\n\n"
        "保留调用方已设置的 TASKPILOT_PROFILE；无参数或 start 时未初始化会自动创建并提交推送，然后激活并循环执行，status 只读查看，stop 发布停止信号并在空闲时停用，resume 清除停止信号后继续，retry TASK 重试。\n"
    )


def _sha256(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def load_cursor_receipt(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise InstallError("缺少有效的 Cursor 安装回执，拒绝删除")
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InstallError("Cursor 安装回执无法读取，拒绝删除") from exc
    if not isinstance(receipt, dict):
        raise InstallError("Cursor 安装回执格式无效，拒绝删除")
    for key in ("name", "version", "host", "source_hash", "target", "wrapper", "wrapper_hash"):
        if not isinstance(receipt.get(key), str) or not receipt[key]:
            raise InstallError(f"Cursor 安装回执缺少 {key}，拒绝删除")
    files = receipt.get("files")
    if not isinstance(files, dict) or not files or any(
        not isinstance(name, str) or not name or not _sha256(value)
        for name, value in files.items()
    ):
        raise InstallError("Cursor 安装回执文件清单无效，拒绝删除")
    if not _sha256(receipt["source_hash"]) or not _sha256(receipt["wrapper_hash"]):
        raise InstallError("Cursor 安装回执哈希无效，拒绝删除")
    return receipt


def _validate_cursor_receipt(
    receipt: dict[str, Any], target: Path, wrapper: Path, expected_version: str | None
) -> None:
    if receipt.get("host") != "cursor":
        raise InstallError("Cursor 安装回执宿主不匹配，拒绝删除")
    if expected_version is not None and receipt.get("version") != expected_version:
        raise InstallError("Cursor 安装回执版本不匹配，拒绝删除")
    if receipt.get("name") != PLUGIN_NAME or Path(receipt.get("target", "")) != target:
        raise InstallError("Cursor 安装回执与目标不匹配，拒绝删除")
    if Path(receipt.get("wrapper", "")) != wrapper:
        raise InstallError("Cursor 命令包装路径与回执不匹配，拒绝删除")


def _cursor_target_matches(receipt: dict[str, Any], target: Path) -> bool:
    return (
        tree_hashes(target) == receipt["files"]
        and digest(target / "scripts/task_runner.py") == receipt["source_hash"]
        and receipt["files"].get("scripts/task_runner.py") == receipt["source_hash"]
    )


def _cursor_wrapper_matches(receipt: dict[str, Any], wrapper: Path) -> bool:
    return digest(wrapper) == receipt["wrapper_hash"]


def _cursor_files_match(receipt: dict[str, Any], target: Path, wrapper: Path) -> bool:
    return _cursor_target_matches(receipt, target) and _cursor_wrapper_matches(receipt, wrapper)


def _remove_empty_directory(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        pass


def _remove_cursor_installation(target: Path, wrapper: Path, receipt_file: Path) -> None:
    if target.exists():
        shutil.rmtree(target)
    wrapper.unlink(missing_ok=True)
    receipt_file.unlink(missing_ok=True)
    for path in (receipt_file.parent, target.parent, target.parent.parent, wrapper.parent):
        _remove_empty_directory(path)


def install_cursor(root: Path, dry_run: bool, upgrade: bool = False) -> dict[str, Any]:
    target, wrapper = cursor_paths()
    receipt_file = receipt_path()
    hashes = tree_hashes(root)
    if receipt_file.exists() or receipt_file.is_symlink():
        receipt = load_cursor_receipt(receipt_file)
        _validate_cursor_receipt(receipt, target, wrapper, expected_version=None)
        if target.is_symlink() or not target.is_dir() or wrapper.is_symlink() or not wrapper.is_file():
            raise InstallError("Cursor 安装文件已被修改，拒绝升级；请人工检查")
        if not _cursor_files_match(receipt, target, wrapper):
            raise InstallError("Cursor 安装文件已被修改，拒绝升级；请人工检查")
        installed_version = receipt["version"]
        if version_tuple(installed_version) > version_tuple(PLUGIN_VERSION):
            raise InstallError("拒绝将 Cursor 插件降级到较旧版本")
        if installed_version == PLUGIN_VERSION:
            if dry_run:
                return {"result": "dry-run", "host": "cursor", "target": str(target), "installed": True}
            return {"result": "already-installed", "host": "cursor", "target": str(target)}
        if not upgrade:
            raise InstallError("Cursor 已安装不同版本；如需升级请添加 --upgrade")
        if dry_run:
            return {"result": "dry-run", "host": "cursor", "target": str(target), "upgrade": True}
        _remove_cursor_installation(target, wrapper, receipt_file)
    elif target.exists() or target.is_symlink() or wrapper.exists() or wrapper.is_symlink():
        raise InstallError("Cursor 目标已存在；拒绝覆盖未托管安装")
    if dry_run:
        return {"result": "dry-run", "host": "cursor", "target": str(target)}
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        root, target, ignore=lambda directory, names: _cursor_ignore(root, directory, names)
    )
    try:
        if tree_hashes(target) != hashes:
            raise InstallError("Cursor 插件复制结果与来源不一致")
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        wrapper.write_text(cursor_wrapper(target / "scripts/task_runner.py"), encoding="utf-8")
        receipt = {
            "name": PLUGIN_NAME,
            "version": PLUGIN_VERSION,
            "host": "cursor",
            "source_hash": digest(root / "scripts/task_runner.py"),
            "target": str(target),
            "wrapper": str(wrapper),
            "files": hashes,
            "wrapper_hash": digest(wrapper),
        }
        receipt_file.parent.mkdir(parents=True, exist_ok=True)
        receipt_file.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        wrapper.unlink(missing_ok=True)
        receipt_file.unlink(missing_ok=True)
        raise
    return {"result": "installed", "host": "cursor", "target": str(target)}


def uninstall_cursor(dry_run: bool) -> dict[str, Any]:
    target, wrapper = cursor_paths()
    receipt_file = receipt_path()
    if not receipt_file.exists() and not receipt_file.is_symlink():
        if target.exists() or target.is_symlink() or wrapper.exists() or wrapper.is_symlink():
            raise InstallError("缺少有效的 Cursor 安装回执，拒绝删除")
        return {"result": "not-installed", "host": "cursor"}
    receipt = load_cursor_receipt(receipt_file)
    _validate_cursor_receipt(receipt, target, wrapper, expected_version=None)
    if target.exists() or target.is_symlink():
        if target.is_symlink() or not target.is_dir() or not _cursor_target_matches(receipt, target):
            raise InstallError("Cursor 插件目录已被修改，拒绝删除；请人工检查")
    if wrapper.exists() or wrapper.is_symlink():
        if wrapper.is_symlink() or not wrapper.is_file() or not _cursor_wrapper_matches(receipt, wrapper):
            raise InstallError("Cursor 命令包装已被修改，拒绝删除；请人工检查")
    if dry_run:
        return {"result": "dry-run", "host": "cursor", "target": str(target)}
    _remove_cursor_installation(target, wrapper, receipt_file)
    return {"result": "uninstalled", "host": "cursor"}


def common_parser(description: str, *, upgrade: bool = False) -> Any:
    import argparse

    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--host", choices=("qoder", "cursor"), required=True)
    parser.add_argument("--scope", choices=("project", "user", "local"), default="project")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--dry-run", action="store_true")
    if upgrade:
        parser.add_argument("--upgrade", action="store_true")
    return parser


def emit(values: dict[str, Any]) -> None:
    print(" ".join(f"{key}={json.dumps(str(value), ensure_ascii=False)}" for key, value in values.items()))


def environment_repo(value: Path) -> Path:
    return value.resolve()
