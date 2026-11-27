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
    qoder_find,
    qoder_installed,
    qoder_list,
    qoder_source_is_local,
    require_python,
    run,
    validate_plugin,
    version_tuple,
)


def main() -> int:
    args = common_parser("安装 TaskPilot 插件", upgrade=True).parse_args()
    try:
        require_python()
        metadata = validate_plugin()
        version = str(metadata["version"])
        repo = environment_repo(args.repo)
        if args.host == "cursor":
            if args.scope != "local":
                raise InstallError("Cursor 脚本安装只支持 local 作用域")
            result = install_cursor(PLUGIN_ROOT, args.dry_run, upgrade=args.upgrade)
        else:
            cli = qoder_cli()
            run([cli, "plugin", "validate", "--strict", str(PLUGIN_ROOT)], cwd=repo)
            listing = qoder_list(cli, repo)
            if args.scope != "user" and qoder_find(listing, "user") is not None:
                print(
                    "warning: 检测到旧版 Qoder user 作用域安装，它仍对所有项目可见；"
                    "请先运行 --scope user --uninstall，再用默认 project 作用域安装。",
                    file=sys.stderr,
                )
            existing = qoder_find(listing, args.scope, repo)
            if existing is not None:
                installed_version = str(existing.get("version", ""))
                if installed_version == version:
                    result = {
                        "result": "already-installed", "host": "qoder",
                        "scope": args.scope, "version": version,
                    }
                    emit(result)
                    return 0
                if not args.upgrade:
                    raise InstallError("Qoder 已安装不同版本；如需升级请添加 --upgrade")
                if not qoder_source_is_local(existing):
                    raise InstallError("仅升级由本脚本安装的 Qoder 本地插件")
                if installed_version and version_tuple(installed_version) > version_tuple(version):
                    raise InstallError("拒绝将 Qoder 插件降级到较旧版本")
                if args.dry_run:
                    result = {
                        "result": "dry-run", "host": "qoder",
                        "scope": args.scope, "upgrade": True,
                    }
                    emit(result)
                    return 0
                run(
                    [cli, "plugin", "uninstall", "taskpilot", "--scope", args.scope, "--keep-data"],
                    cwd=repo,
                )
                if qoder_installed(qoder_list(cli, repo), args.scope, repo):
                    raise InstallError("Qoder 卸载后插件仍存在")
            if args.dry_run:
                result = {"result": "dry-run", "host": "qoder", "scope": args.scope}
            else:
                run([cli, "plugin", "install", str(PLUGIN_ROOT), "--scope", args.scope], cwd=repo)
                installed = qoder_find(qoder_list(cli, repo), args.scope, repo)
                if installed is None:
                    raise InstallError("Qoder 安装后未在插件列表中发现 taskpilot")
                installed_version = str(installed.get("version", ""))
                if installed_version and installed_version != version:
                    raise InstallError("Qoder 安装后版本与发布包不一致")
                result = {"result": "installed", "host": "qoder", "scope": args.scope, "version": version}
        emit(result)
        return 0
    except (InstallError, OSError, ValueError) as exc:
        print(f"error.code=install message={exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
