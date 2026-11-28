# v0.5.0 原始测试日志

本目录保存可复现命令的脱敏输出，建议使用 UTF-8 纯文本。

| 文件名 | 对应命令或内容 |
| --- | --- |
| `01-package-validation.txt` | ZIP 结构、版本、大小和 SHA-256 校验结果 |
| `02-plugin-install-list-uninstall.txt` | Qoder 插件安装、列表和卸载输出 |
| `03-pytest.txt` | `python -m pytest -q tests` 的完整结果 |
| `04-static-checks.txt` | Ruff、Pyright 和 Qoder 插件校验输出 |
| `05-skill-status.txt` | `/taskpilot status` 的对话结果或核心命令输出 |
| `06-worktree-safety.txt` | 脏 worktree / 未推送提交保护测试输出 |

日志中不得包含凭据或真实客户隐私数据。临时路径可替换为 `<TEMP>` 后再归档。
