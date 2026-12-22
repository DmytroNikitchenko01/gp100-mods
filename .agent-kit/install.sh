#!/bin/sh
# Switch on the kit's Claude Code hook in this checkout: link claude/settings.json as .claude/settings.json and keep
# .claude/ out of git (it is per clone; AGENTS.md and CLAUDE.md are ordinary files of the repository).
# Safe to run again. It never replaces a real file: it says so and leaves it.
set -e
KIT=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$KIT")
EXCLUDE="$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir)/info/exclude"
mkdir -p "$(dirname "$EXCLUDE")"
touch "$EXCLUDE"
# Until 2026-12-22 the kit lived on its own branch and these lines hid it from git; they would hide its new files now.
sed -i.old -e '\#^/\.agent-kit/$#d' -e '\#^/AGENTS\.md$#d' -e '\#^/CLAUDE\.md$#d' "$EXCLUDE" && rm -f "$EXCLUDE.old"
grep -qxF /.claude/ "$EXCLUDE" || echo /.claude/ >> "$EXCLUDE"

SETTINGS="$ROOT/.claude/settings.json"
mkdir -p "$ROOT/.claude"
if [ -e "$SETTINGS" ] && [ ! -L "$SETTINGS" ]; then
    echo "kept $SETTINGS (a real file; copy the hooks from .agent-kit/claude/settings.json into it)"
else
    ln -sfn ../.agent-kit/claude/settings.json "$SETTINGS" && echo "linked $SETTINGS"
fi
python3 -m unittest discover -s "$KIT/hooks" -p 'test_*.py' 2>&1 | tail -1
