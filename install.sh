#!/bin/sh
# Wire the agent kit into the checkout it sits in: AGENTS.md and CLAUDE.md at the root, the Claude Code hooks in
# .claude/settings.json, and all of them in .git/info/exclude so they never reach a commit on a feature branch.
# Safe to run again. It never replaces a real file: it says so and leaves it.
set -e
KIT=$(cd "$(dirname "$0")" && pwd)
ROOT=$(dirname "$KIT")
EXCLUDE="$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir)/info/exclude"
mkdir -p "$(dirname "$EXCLUDE")"
touch "$EXCLUDE"
for p in /.agent-kit/ /AGENTS.md /CLAUDE.md /.claude/; do
    grep -qxF "$p" "$EXCLUDE" || echo "$p" >> "$EXCLUDE"
done

link() {  # link TARGET NAME: NAME -> TARGET, unless NAME is a real file
    if [ -e "$2" ] && [ ! -L "$2" ]; then
        echo "kept $2 (a real file; remove it to use the kit's)"
    else
        ln -sfn "$1" "$2" && echo "linked $2 -> $1"
    fi
}
link .agent-kit/AGENTS.md "$ROOT/AGENTS.md"
mkdir -p "$ROOT/.claude"
link ../.agent-kit/claude/settings.json "$ROOT/.claude/settings.json"
if [ ! -e "$ROOT/CLAUDE.md" ]; then
    printf '@AGENTS.md\n' > "$ROOT/CLAUDE.md" && echo "wrote CLAUDE.md (imports AGENTS.md)"
elif ! grep -qx '@AGENTS.md' "$ROOT/CLAUDE.md"; then
    echo "kept CLAUDE.md: add the line @AGENTS.md to it"
fi
python3 -m unittest discover -s "$KIT/hooks" -p 'test_*.py' 2>&1 | tail -1
git -C "$ROOT" status --short --ignored=no | grep -E 'AGENTS|CLAUDE|\.claude|agent-kit' && echo "warning: kit files visible to git" || true
