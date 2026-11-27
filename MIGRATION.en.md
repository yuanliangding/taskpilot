# TaskPilot Extraction and Migration

[中文](MIGRATION.md)

TaskPilot is an independent Git repository. Copy or clone the entire repository to take TaskPilot with you; the directory name and the `name` field in both plugin manifests remain `taskpilot`.

## Independence

- The core depends only on the Python 3.11+ standard library.
- It does not read a business project's `backend/`, `frontend/`, database, `.env`, or quality gates.
- A project instance lives in the target repository's own `.taskpilot.toml`, task and status files, and optional `agents.toml` and `routing.toml` files. New projects use the root-level `taskpilot/` directory by default.
- Qoder and Cursor adapters share the same core, Skill, command, and templates.

## Extraction Steps

1. Stop and deactivate any running TaskPilot session.
2. Copy the entire directory, excluding local artifacts such as `__pycache__` and `.pytest_cache`.
3. Run offline plugin validation in a temporary directory outside the repository. The create-plugin validator accepts only a pure Qoder package, so exclude `.cursor-plugin/` in the temporary copy. The Cursor manifest is validated separately by `tests/test_taskpilot_plugin.py`.
4. In a temporary Git repository, run the `init`, `activate`, `claim`, `complete`, and `deactivate` smoke test.
5. Use a temporary HOME to verify Cursor installation and uninstallation; use a temporary directory to verify Qoder local-scope installation and uninstallation.
6. Confirm that uninstall deletes only files whose installation receipt matches, then publish or put the extracted copy into service.

Do not copy only `SKILL.md`. The core, templates, dual-host manifests, and installation scripts are all part of the plugin.

## Legacy Task Status Compatibility

Version 0.2.0 reads legacy seven-column status files and the `Pending` and `Running` states. Existing `.taskpilot.toml` paths remain unchanged; there is no need to move `docs/tasks/` to `taskpilot/`. The next status change writes the newer format containing the task digest, executor ID, `Ready`, and `Running` states. Before migrating, deactivate all sessions and commit and push any pending status changes.

The new protocol requires registration and claiming to succeed as separate pushes. Older tools do not understand the new status columns. During an upgrade, make sure every collaborating tool is on 0.2.0 or later before tasks are claimed.

Task and status files now use Markdown tables by default. Legacy line-based task rows and status headers remain readable, so existing projects do not need to rewrite their files manually.

## Routing Configuration Migration in 0.3.0

Version 0.3.0 adds optional `agents.toml` and `routing.toml` files. Existing projects continue with legacy behavior when these files are absent; a new `init` creates them. Routing files default to the task file's directory and can also be set explicitly through `paths.agents` and `paths.routing` in `.taskpilot.toml`.

Deactivate all sessions before upgrading. After routing configuration is added, old sessions must reactivate because they lack an execution profile. Routing changes for a claimed task block resume and completion, but do not prevent failure status from being recorded. Models and capabilities are project declarations; the host does not detect them automatically.

## Dual-Host Metadata Boundary

Qoder's current strict validator treats create-plugin extension metadata such as `preserveUpstreamMetadata` as warnings. TaskPilot's Qoder manifest therefore declares only fields accepted at runtime. Offline validation targets a Qoder package copy with the Cursor manifest excluded. It does not modify the source directory or present the Cursor manifest as a Qoder manifest.
