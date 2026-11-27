#!/usr/bin/env python3
"""Safely uninstall a TaskPilot installation owned by this tool.

Author: TaskPilot contributors
"""

from __future__ import annotations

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


def main() -> int:
    args = common_parser("卸载 TaskPilot 插件").parse_args()
    try:
        require_python()
        validate_plugin()
        repo = environment_repo(args.repo)
        if args.host == "cursor":
            if args.scope != "local":
                raise InstallError("Cursor 脚本安装只支持 local 作用域")
            result = uninstall_cursor(args.dry_run)
        else:
            cli = qoder_cli()
            listing = qoder_list(cli, repo)
            installed = qoder_installed(listing, args.scope, repo)
            if args.dry_run:
                result = {
                    "result": "dry-run" if installed else "not-installed",
                    "host": "qoder", "scope": args.scope,
                }
            elif not installed:
                result = {"result": "not-installed", "host": "qoder", "scope": args.scope}
            else:
                run([cli, "plugin", "uninstall", PLUGIN_NAME, "--scope", args.scope], cwd=repo)
                if qoder_installed(qoder_list(cli, repo), args.scope, repo):
                    raise InstallError("Qoder 卸载后插件仍存在")
                result = {"result": "uninstalled", "host": "qoder", "scope": args.scope}
        emit(result)
        return 0
    except (InstallError, OSError, ValueError) as exc:
        print(f"error.code=uninstall message={exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
