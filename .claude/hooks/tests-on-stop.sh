#!/usr/bin/env bash
# Stop hook: when Claude finishes, run pytest if .py files changed since the last run.
# On failure exit 2 -> Claude sees the output and keeps working to fix it.
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}" || exit 0
PYTEST=.venv/bin/pytest
[ -x "$PYTEST" ] || exit 0

input=$(cat)
# Avoid an endless loop: if we're already continuing because of this hook, block at most once more.
active=$(printf '%s' "$input" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("stop_hook_active", False))' 2>/dev/null)

state_file=.claude/.last-tested
state=$( { git diff HEAD -- '*.py'; git ls-files --others --exclude-standard -- '*.py' | xargs -r cat; } 2>/dev/null | sha1sum | cut -d' ' -f1)
[ "$state" = "$(cat "$state_file" 2>/dev/null)" ] && exit 0

out=$(timeout 170 "$PYTEST" -q -x --no-header -p no:cacheprovider 2>&1)
if [ $? -eq 0 ]; then
  echo "$state" > "$state_file"
  exit 0
fi
[ "$active" = "True" ] && { echo "Tests still failing (not blocking again)." >&2; exit 0; }
echo "Tests failed after your changes. Fix them before finishing:" >&2
echo "$out" | tail -40 >&2
exit 2
