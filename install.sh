#!/usr/bin/env bash
# Install TaskPilot into Qoder or Cursor from a public Git repository.
set -euo pipefail

INSTALLER_VERSION="0.5.0"
REPO_URL="${TASKPILOT_REPO_URL:-https://gitee.com/yuanliangding/taskpilot.git}"
DEFAULT_REF="${TASKPILOT_REF:-main}"

HOST="auto"
SCOPE=""
REF="$DEFAULT_REF"
REPO_PATH="$PWD"
UPGRADE=0
UNINSTALL=0
DRY_RUN=0

usage() {
  cat <<'EOF'
TaskPilot one-click installer

Usage:
  curl -fsSL https://gitee.com/yuanliangding/taskpilot/raw/main/install.sh | bash
  curl -fsSL https://raw.githubusercontent.com/yuanliangding/taskpilot/main/install.sh | TASKPILOT_REPO_URL=https://github.com/yuanliangding/taskpilot.git bash

Options:
  --host auto|qoder|cursor  Host to install into (default: auto)
  --scope user|project|local
                            Qoder scope (default: project); user is global; Cursor only supports local
  --ref branch|tag|commit    Source ref (default: main)
  --repo PATH               Target project directory (default: current directory)
  --upgrade                 Replace a managed older installation
  --uninstall               Remove the installation without deleting project data
  --dry-run                 Validate and preview without changing the host
  --version                 Print installer version
  -h, --help                Show this help

Environment:
  TASKPILOT_REPO_URL        Override the public repository URL
  TASKPILOT_REF             Override the default ref
EOF
}

fail() {
  printf 'error: %s\n' "$*" >&2
  exit 2
}

has_command() {
  command -v "$1" >/dev/null 2>&1
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host)
      [[ $# -ge 2 ]] || fail "--host requires a value"
      HOST="$2"
      shift 2
      ;;
    --scope)
      [[ $# -ge 2 ]] || fail "--scope requires a value"
      SCOPE="$2"
      shift 2
      ;;
    --ref)
      [[ $# -ge 2 ]] || fail "--ref requires a value"
      REF="$2"
      shift 2
      ;;
    --repo)
      [[ $# -ge 2 ]] || fail "--repo requires a value"
      REPO_PATH="$2"
      shift 2
      ;;
    --upgrade)
      UPGRADE=1
      shift
      ;;
    --uninstall)
      UNINSTALL=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --version)
      printf 'taskpilot-installer %s\n' "$INSTALLER_VERSION"
      exit 0
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      fail "unknown option: $1 (use --help)"
      ;;
  esac
done

case "$HOST" in
  auto|qoder|cursor) ;;
  *) fail "invalid --host: $HOST" ;;
esac

case "$SCOPE" in
  ""|user|project|local) ;;
  *) fail "invalid --scope: $SCOPE" ;;
esac

[[ -n "$REF" && "$REF" != -* ]] || fail "invalid --ref: $REF"
[[ -n "$REPO_URL" && "$REPO_URL" != -* ]] || fail "invalid repository URL"
[[ "$UPGRADE" -eq 0 || "$UNINSTALL" -eq 0 ]] || fail "--upgrade and --uninstall cannot be used together"

PYTHON=""
for candidate in python3 python; do
  if has_command "$candidate" && "$candidate" -c 'import sys; raise SystemExit(sys.version_info < (3, 11))'; then
    PYTHON="$candidate"
    break
  fi
done
[[ -n "$PYTHON" ]] || fail "Python 3.11 or higher is required"

for dependency in curl git; do
  has_command "$dependency" || fail "missing dependency: $dependency"
done

if [[ "$HOST" == "auto" ]]; then
  if has_command qoder-cn || has_command qoder || has_command qodercli; then
    HOST="qoder"
  elif has_command cursor || has_command cursor-agent || [[ -n "${HOME:-}" && -d "$HOME/.cursor" ]]; then
    HOST="cursor"
  else
    fail "could not detect Qoder or Cursor; rerun with --host qoder or --host cursor"
  fi
fi

if [[ "$HOST" == "cursor" ]]; then
  [[ -z "$SCOPE" || "$SCOPE" == "local" ]] || fail "Cursor only supports --scope local"
  SCOPE="local"
else
  [[ -n "$SCOPE" ]] || SCOPE="project"
fi

if [[ "$HOST" == "qoder" && "$SCOPE" == "user" ]]; then
  printf 'Note: Qoder user scope is global and makes TaskPilot available in every project.\n' >&2
fi

[[ -d "$REPO_PATH" ]] || fail "target repository does not exist: $REPO_PATH"
REPO_PATH="$(cd "$REPO_PATH" && pwd -P)"

TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/taskpilot-install.XXXXXX")"
cleanup() {
  rm -rf -- "$TMP_ROOT"
}
trap cleanup EXIT HUP INT TERM

CLONE_DIR="$TMP_ROOT/taskpilot"
git init -q "$CLONE_DIR"
git -C "$CLONE_DIR" remote add origin "$REPO_URL"
if ! git -C "$CLONE_DIR" fetch -q --depth 1 origin "$REF"; then
  fail "unable to fetch ref '$REF' from $REPO_URL"
fi
git -C "$CLONE_DIR" checkout -q --detach FETCH_HEAD

[[ -f "$CLONE_DIR/scripts/install.py" ]] || fail "downloaded source is not a TaskPilot repository"

if [[ "$UNINSTALL" -eq 1 ]]; then
  [[ -f "$CLONE_DIR/scripts/uninstall.py" ]] || fail "downloaded source has no uninstaller"
  UNINSTALL_ARGS=(--host "$HOST" --scope "$SCOPE" --repo "$REPO_PATH")
  if [[ "$DRY_RUN" -eq 1 ]]; then
    UNINSTALL_ARGS+=(--dry-run)
  fi
  "$PYTHON" "$CLONE_DIR/scripts/uninstall.py" "${UNINSTALL_ARGS[@]}"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf 'Dry run complete; no host files were changed.\n'
  else
    printf 'TaskPilot is uninstalled. Project task files were kept.\n'
  fi
  exit 0
fi

INSTALL_ARGS=(--host "$HOST" --scope "$SCOPE" --repo "$REPO_PATH")
if [[ "$UPGRADE" -eq 1 ]]; then
  INSTALL_ARGS+=(--upgrade)
fi
if [[ "$DRY_RUN" -eq 1 ]]; then
  INSTALL_ARGS+=(--dry-run)
fi

"$PYTHON" "$CLONE_DIR/scripts/install.py" "${INSTALL_ARGS[@]}"

if [[ "$DRY_RUN" -eq 1 ]]; then
  printf 'Dry run complete; no host files were changed.\n'
elif [[ "$HOST" == "qoder" ]]; then
  printf 'TaskPilot is installed. Run /plugins reload in Qoder or restart the CLI to apply it.\n'
else
  printf 'TaskPilot is installed. Run Developer: Reload Window in Cursor or restart Cursor to apply it.\n'
fi
