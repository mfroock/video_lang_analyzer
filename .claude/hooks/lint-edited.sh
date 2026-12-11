#!/usr/bin/env bash
# PostToolUse hook (Edit|Write|MultiEdit): lint-fix the edited .py file with ruff.
# Formatting is applied only once the whole project is ruff-formatted, so edits
# don't drown in style-only diffs before that one-time formatting commit.
# Exit 2 = show remaining problems to Claude so it fixes them.
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}" || exit 0
RUFF=.venv/bin/ruff
[ -x "$RUFF" ] || exit 0

file=$(python3 -c 'import json,sys; d=json.load(sys.stdin); print((d.get("tool_input") or {}).get("file_path",""))' 2>/dev/null)
case "$file" in *.py) ;; *) exit 0 ;; esac
[ -f "$file" ] || exit 0
file=$(realpath --relative-to=. "$file")

"$RUFF" check --fix --quiet "$file" >/dev/null 2>&1
if "$RUFF" format --check --quiet . >/dev/null 2>&1 || "$RUFF" format --check --quiet --exclude "$file" . >/dev/null 2>&1; then
  "$RUFF" format --quiet "$file"
fi

out=$("$RUFF" check --output-format concise "$file" 2>&1)
if [ $? -ne 0 ]; then
  echo "ruff found problems in $file (auto-fix couldn't solve them):" >&2
  echo "$out" >&2
  exit 2
fi
exit 0
