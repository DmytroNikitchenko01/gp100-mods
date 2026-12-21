# gp100-mods agent kit

Tools and notes for working on gp100-mods (and OpenGP100) with coding agents, kept on their own branch so they never end up
in a pull request to the author.

| Path | What |
|---|---|
| `AGENTS.md` | the guide an agent reads first: map, commands, firmware facts, pedal safety, git rules |
| `docs/recurring-mistakes.md` | mistakes whose symptom pointed elsewhere: **Looks like** / **Rule** / **Evidence** |
| `docs/what-works.md` | approaches that turned a guess into a check: **Use when** / **Do** / **Evidence** |
| `hooks/guard.py` | Claude Code hook for Bash: refuses a few known-bad commands, and on a failing command points at the matching recurring-mistakes entry |
| `hooks/lessons.py` | the index behind that: `python3 hooks/lessons.py match '<error text>'`, `... list` |
| `tools/emubench/` | every effect algorithm in an emulator (Unicorn): output hashes and instruction counts, no pedal needed |
| `tools/hwbench/` | every effect algorithm on the pedal: cycles (warm, cold cache, knobs moving) and the same output hashes |
| `tools/synth_flash.py` | a flash image from the official V2.1 file, for the C host tests |
| `claude/settings.json` | the hook wiring, linked as `.claude/settings.json` |

## Install

From a clone of the fork:

```sh
git fetch origin agent-kit
git worktree add .agent-kit agent-kit
.agent-kit/install.sh
```

`install.sh` links `AGENTS.md` and `.claude/settings.json` into the checkout, writes a `CLAUDE.md` that imports
`AGENTS.md`, and adds all of them to `.git/info/exclude`. Run it again after pulling the kit; it never overwrites a real
file. `GP100_HOOKS=0` switches the hook off for a session.

The bench tools need the firmware toolchain and the official V2.1 file outside the repository, in `../gp100-deps` or
wherever `GP100_DEPS` points (layout in `tools/common.py`), and the repository's venv (`.venv/bin/python`).

## Changing the kit

Edit in `.agent-kit/` and commit there (`git -C .agent-kit commit`), on branch `agent-kit`. Hook tests:
`python3 -m unittest discover -s .agent-kit/hooks -p 'test_*.py'`.
