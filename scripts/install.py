#!/usr/bin/env python3
"""Install TaskPilot into Qoder or Cursor without overwriting user files.

Author: TaskPilot contributors
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _plugin_common import (  # noqa: E402
    PLUGIN_ROOT,
    InstallError,
    common_parser,
    emit,
    environment_repo,
    install_cursor,
    qoder_cli,
    qoder_installed,
    qoder_list,
    require_python,
    run,
    validate_plugin,
)


def main() -> int:
    args = common_parser("安装 TaskPilot 插件").parse_args()
    try:
        require_python()
        validate_plugin()
        repo = environment_repo(args.repo)
        if args.host == "cursor":
            if args.scope != "local":
                raise InstallError("Cursor 脚本安装只支持 local 作用域")
            result = install_cursor(PLUGIN_ROOT, args.dry_run)
        else:
            cli = qoder_cli()
            run([cli, "plugin", "validate", "--strict", str(PLUGIN_ROOT)], cwd=repo)
            if qoder_installed(qoder_list(cli, repo), args.scope):
                raise InstallError(f"Qoder 的 {args.scope} 作用域已安装 taskpilot；拒绝覆盖")
            if args.dry_run:
                result = {"result": "dry-run", "host": "qoder", "scope": args.scope}
            else:
                run([cli, "plugin", "install", str(PLUGIN_ROOT), "--scope", args.scope], cwd=repo)
                if not qoder_installed(qoder_list(cli, repo), args.scope):
                    raise InstallError("Qoder 安装后未在插件列表中发现 taskpilot")
                result = {"result": "installed", "host": "qoder", "scope": args.scope}
        emit(result)
        return 0
    except (InstallError, OSError, ValueError) as exc:
        print(f"error.code=install message={exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
