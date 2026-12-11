#!/usr/bin/env bash
# SessionStart hook: prints project state; stdout is added to Claude's context.
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}" || exit 0
git rev-parse --git-dir >/dev/null 2>&1 || exit 0

echo "## Git: branch $(git branch --show-current)"
echo "### Uncommitted changes"
git status --short | head -30
git diff --stat HEAD | tail -1
echo
echo "### Recent commits"
git log --oneline -15
echo
echo "### Open roadmap items (TODO.md)"
grep -n -- '- \[ \]' TODO.md 2>/dev/null | head -20
echo
echo "### TODO/FIXME in code"
git grep -n -E 'TODO|FIXME' -- '*.py' 2>/dev/null | head -15
exit 0
