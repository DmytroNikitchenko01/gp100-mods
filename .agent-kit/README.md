# gp100-mods agent kit

Tools and notes for working on gp100-mods (and OpenGP100) with coding agents. The guide they read first is
[`AGENTS.md`](../AGENTS.md) in the repository root (`CLAUDE.md` imports it).

| Path | What |
|---|---|
| `docs/recurring-mistakes.md` | mistakes whose symptom pointed elsewhere: **Looks like** / **Rule** / **Evidence** |
| `docs/what-works.md` | approaches that turned a guess into a check: **Use when** / **Do** / **Evidence** |
| `hooks/guard.py` | Claude Code hook for Bash: refuses a few known-bad commands, and on a failing command points at the matching recurring-mistakes entry |
| `hooks/lessons.py` | the index behind that: `python3 hooks/lessons.py match '<error text>'`, `... list` |
| `tools/emubench/` | every effect algorithm in an emulator (Unicorn): output hashes and instruction counts, no pedal needed |
| `tools/hwbench/` | every effect algorithm on the pedal: cycles (warm, cold cache, knobs moving) and the same output hashes |
| `tools/render/` | host render of an effect to WAV, listening material and sound metrics |
| `tools/charges.py` | changes an effect's CPU charge in the three places that hold it |
| `tools/synth_flash.py` | a flash image from the official V2.1 file, for the C host tests |
| `claude/settings.json` | the hook wiring, linked as `.claude/settings.json` |

## Install

The guide and the tools work in any checkout. The Bash hook is off until you run, once per clone:

```sh
.agent-kit/install.sh
```

It links `.claude/settings.json` to the kit's and keeps `.claude/` out of git; it never overwrites a real file.
`GP100_HOOKS=0` switches the hook off for a session.

The bench tools need the firmware toolchain and the official V2.1 file outside the repository, in `../gp100-deps` or
wherever `GP100_DEPS` points (layout in `tools/common.py`), and the repository's venv (`.venv/bin/python`).

## Changing the kit

Commit it as `Kit: ...`, apart from firmware and app changes. Hook tests:
`python3 -m unittest discover -s .agent-kit/hooks -p 'test_*.py'`.
