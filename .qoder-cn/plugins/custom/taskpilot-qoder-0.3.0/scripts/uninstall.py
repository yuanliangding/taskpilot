#!/usr/bin/env python3
"""Safely uninstall a TaskPilot installation owned by this tool.

Author: TaskPilot contributors
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _plugin_common import (  # noqa: E402
    PLUGIN_NAME,
    InstallError,
    common_parser,
    emit,
    environment_repo,
    qoder_cli,
    qoder_installed,
    qoder_list,
    require_python,
    run,
    uninstall_cursor,
    validate_plugin,
)
from task_runner import TaskPilotError, cleanup_project  # noqa: E402


def _cleanup_runtime(repo: Path, dry_run: bool) -> dict[str, str]:
    try:
        return cleanup_project(argparse.Namespace(repo=str(repo), dry_run=dry_run))
    except TaskPilotError as exc:
        if exc.code == "git.repository":
            return {"result": "not-applicable"}
        raise InstallError(f"项目运行态清理失败：{exc}") from exc


def main() -> int:
    args = common_parser("卸载 TaskPilot 插件").parse_args()
    try:
        require_python()
        validate_plugin()
        repo = environment_repo(args.repo)
        runtime = _cleanup_runtime(repo, True)
        if runtime["result"] == "preserved":
            raise InstallError(
                f"项目运行态已保留（{runtime['reason']}）；请先停止 TaskPilot 或人工检查 Hook"
            )
        if args.host == "cursor":
            if args.scope != "local":
                raise InstallError("Cursor 脚本安装只支持 local 作用域")
            result = uninstall_cursor(args.dry_run)
            if not args.dry_run:
                runtime = _cleanup_runtime(repo, False)
                if runtime["result"] == "preserved":
                    raise InstallError(
                        f"项目运行态已保留（{runtime['reason']}）；请先停止 TaskPilot 或人工检查 Hook"
                    )
            result["runtime"] = runtime["result"]
        else:
            cli = qoder_cli()
            listing = qoder_list(cli, repo)
            installed = qoder_installed(listing, args.scope, repo)
            if args.dry_run:
                result = {
                    "result": "dry-run" if installed else "not-installed",
                    "host": "qoder", "scope": args.scope, "runtime": runtime["result"],
                }
            elif not installed:
                runtime = _cleanup_runtime(repo, False)
                if runtime["result"] == "preserved":
                    raise InstallError(
                        f"项目运行态已保留（{runtime['reason']}）；请先停止 TaskPilot 或人工检查 Hook"
                    )
                result = {
                    "result": "not-installed", "host": "qoder", "scope": args.scope,
                    "runtime": runtime["result"],
                }
            else:
                run([cli, "plugin", "uninstall", PLUGIN_NAME, "--scope", args.scope, "--keep-data"], cwd=repo)
                if qoder_installed(qoder_list(cli, repo), args.scope, repo):
                    raise InstallError("Qoder 卸载后插件仍存在")
                runtime = _cleanup_runtime(repo, False)
                if runtime["result"] == "preserved":
                    raise InstallError(
                        f"项目运行态已保留（{runtime['reason']}）；请先停止 TaskPilot 或人工检查 Hook"
                    )
                result = {
                    "result": "uninstalled", "host": "qoder", "scope": args.scope,
                    "runtime": runtime["result"],
                }
        emit(result)
        return 0
    except (InstallError, OSError, ValueError) as exc:
        print(f"error.code=uninstall message={exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
