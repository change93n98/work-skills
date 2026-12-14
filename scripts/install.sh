#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="agy"
INCLUDE_ALL=0
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: scripts/install.sh [--target agy|claude|codex] [--all] [--dry-run]

Targets:
  agy     Symlink all plugins into ~/.gemini/config/plugins/ and disable
          plugins declaring "disabled": true via `agy plugin disable` (default).
  claude  Symlink active plugin skills into ~/.claude/skills/.
  codex   Symlink active plugin skills into ~/.codex/skills/.

Options:
  --all      For claude/codex, also symlink disabled-by-default kits.
  --dry-run  Print planned actions without changing the filesystem.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target)
      TARGET="${2:-}"
      shift 2
      ;;
    --all)
      INCLUDE_ALL=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

run_cmd() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] %s\n' "$*"
  else
    "$@"
  fi
}

is_disabled_plugin() {
  local pj="$1/plugin.json"
  [[ -f "$pj" ]] && grep -Eq '"disabled"[[:space:]]*:[[:space:]]*true' "$pj"
}

case "$TARGET" in
  agy)
    DEST="$HOME/.gemini/config/plugins"
    run_cmd mkdir -p "$DEST"
    for pdir in "$REPO_ROOT"/plugins/*; do
      [[ -d "$pdir" && -f "$pdir/plugin.json" ]] || continue
      pname="$(basename "$pdir")"
      run_cmd ln -sfn "$pdir" "$DEST/$pname"
      if is_disabled_plugin "$pdir"; then
        if command -v agy >/dev/null 2>&1; then
          run_cmd agy plugin disable "$pname"
        else
          echo "Note: $pname is disabled by default; run 'agy plugin disable $pname' when agy is available."
        fi
      fi
    done
    ;;
  claude|codex)
    DEST="$HOME/.${TARGET}/skills"
    run_cmd mkdir -p "$DEST"
    for pdir in "$REPO_ROOT"/plugins/*; do
      [[ -d "$pdir/skills" ]] || continue
      if [[ "$INCLUDE_ALL" -eq 0 ]] && is_disabled_plugin "$pdir"; then
        continue
      fi
      for sdir in "$pdir"/skills/*; do
        [[ -d "$sdir" && -f "$sdir/SKILL.md" ]] || continue
        sname="$(basename "$sdir")"
        run_cmd ln -sfn "$sdir" "$DEST/$sname"
      done
    done
    ;;
  *)
    echo "Unsupported target: $TARGET (expected agy, claude, or codex)" >&2
    exit 1
    ;;
esac

echo "Done (target=$TARGET, dry_run=$DRY_RUN)."
