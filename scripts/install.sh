#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
target=agy
dry=0
all=0
adopt=0
while (($#)); do
  case "$1" in
    --target) target="$2"; shift 2 ;;
    --all) all=1; shift ;;
    --dry-run) dry=1; shift ;;
    --adopt) adopt=1; shift ;;
    --help|-h) echo 'Usage: scripts/install.sh [--target agy|codex|both|claude] [--all] [--dry-run] [--adopt]'; exit ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [[ "$target" == claude ]]; then
  # Retain the legacy Claude entry point separately from the managed Codex/AGY installation.
  dest="$HOME/.claude/skills"
  if ((!dry)); then mkdir -p "$dest"; fi
  for kit in "$root"/plugins/*; do
    [[ -f "$kit/plugin.json" ]] || continue
    if ((!all)) && grep -Eq '"disabled"[[:space:]]*:[[:space:]]*true' "$kit/plugin.json"; then continue; fi
    for skill in "$kit"/skills/*; do
      [[ -f "$skill/SKILL.md" ]] || continue
      path="$dest/$(basename "$skill")"
      if [[ -e "$path" || -L "$path" ]]; then
        [[ "$path" -ef "$skill" ]] || { echo "Conflict: $path" >&2; exit 1; }
      elif ((dry)); then printf 'link %s\n' "$path"; else ln -s "$skill" "$path"; fi
    done
  done
  exit 0
fi
set -- install --target "$target"
if ((all)); then set -- "$@" --all; fi
if ((adopt)); then set -- "$@" --adopt; fi
if ((!dry)); then set -- "$@" --apply; fi
exec python3 -I -B "$root/scripts/workskills.py" "$@"
