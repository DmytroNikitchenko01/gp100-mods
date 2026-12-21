# What works

Approaches that turned a guess into a check here. Each entry: **Use when**, **Do** (the commands), **Evidence**. The
counterpart for mistakes is [recurring-mistakes.md](recurring-mistakes.md). Paths are from the repository root; the tools
read `GP100_DEPS` (default `../gp100-deps`) for the toolchain, the SDK, the official V2.1 file and results
(`.agent-kit/tools/common.py`).

## 1. DSP and performance

### 1.1 Prove a firmware change bit-exact in a minute, without the pedal

**Use when:** you changed anything under `firmware/opengp100/sources/audio/`, a compiler flag or the linker script.

**Do:** `.venv/bin/python .agent-kit/tools/emubench/emubench.py wip --worktree --vs main` (once: `emubench.py main --ref
main`). It builds `gp100_core` with the firmware's toolchain, runs all 130 algorithms in Unicorn (12 blocks, knobs changed
at blocks 4 and 8) and compares output hashes and instructions; exit status 1 when any output differs. Results:
`$GP100_DEPS/emu/NAME.json`.

**Evidence:** perf-safe-fixes against main: `outputs: all identical`, instructions −33.7 %; the pedal gives the same hashes.

### 1.2 Find where an effect spends its time

**Use when:** you look for something to speed up, or an effect costs more than its code suggests.

**Do:** read `$GP100_DEPS/emu/builds/NAME/run.txt`: per algorithm, instructions per run and how often each libm and mem*
function was called. A count of 768 (12 blocks × 64 frames) means a call every sample; a count that follows the
oversampling factor means a call inside the inner loop.

**Evidence:** the every-sample `powf`/`sinf`/`tanf` calls moved out in f2bb08e and the per-sample `memmove` behind 16aeb49
were found this way.

### 1.3 Run the C host tests without a pedal's flash dump

**Use when:** you changed C code that has host tests (`firmware/opengp100/sources/tests`, `audio/effects/test_*`).

**Do:** `python3 .agent-kit/tools/synth_flash.py "$GP100_DEPS/valeton/GP-100-Firmware-V2.1.bin" /tmp/synth_flash.bin`,
then `make -C firmware/opengp100/sources host-check REFERENCE_FLASH=/tmp/synth_flash.bin HOST_BUILD_DIR=<dir>`. Run it on
upstream main too: the ten tests in recurring-mistakes §4.2 fail on both.

**Evidence:** `$GP100_DEPS/host-base` and `host-new`: 208 of 218 pass on both; on 0.5.4 (d174029) 206 of 216.

### 1.4 Measure every effect on the pedal in seconds

**Use when:** a claim about speed, a charge in `cpu_cost()`, anything the emulator cannot see (cycles, caches, SDRAM).
Flashing needs the human's yes.

**Do:** `.venv/bin/python .agent-kit/tools/hwbench/hwtest.py NAME --ref REF --vs main` (or `--worktree`). It builds a
bench variant of the firmware (`patch_tree.py` adds two SysEx commands), installs it only when it differs from the last
one, and times every algorithm on the pedal with interrupts off: `warm_med` (steady state), `cold_med` (caches flushed
before each block), `glide_max` (knobs moving), plus the output hash. `--only 0:10,0:11` for single effects,
`--bench-only` to measure again, `hwbench/compare.py A.json B.json --md out.md` for tables.

**Evidence:** 130 algorithms in 5 s; two runs of one build: hashes 130/130 equal, `warm_med` median difference 0.11 %;
pedal hashes equal emubench's 258/258.

### 1.5 Listen to and measure a DSP change without the pedal

**Use when:** a change is meant to sound different (a new algorithm), or the PR needs numbers about the sound.

**Do:** `tools/render/render.py build NAME --worktree` (or `--ref main`; a host build, seconds), then
`render.py run NAME FAMILY ALG in.wav out.wav 0=12 1=-12 ...` for any 44.1 kHz WAV. For pitch effects
`tools/render/pitchlab.py NAME` prints level ripple, spurs, cents and latency and writes WAVs to
`$GP100_DEPS/render/NAME/lab/` to listen to.

**Evidence:** the old/new tables in 0b9c73f (branch `pitch-shifter`).

### 1.6 Find the block that costs the most

**Use when:** hwbench's max is well above its median, or an effect does work only every few blocks.

**Do:** `emubench.py NAME --worktree --blocks 0:10` runs one algorithm for 200 blocks of a plucked tone (`--glide`: the
pedal bench's signal and random knobs every 8 blocks) and prints median, 90 % and max instructions per block;
`profile.py $GP100_DEPS/emu/builds/NAME/blocks-0-10.elf [FUNCTION]` splits the median and worst blocks by function.

**Evidence:** Pitch's worst block 61k → 24k instructions while 0b9c73f was written (two searches in a block, masked copies).

## 2. The pedal

### 2.1 Back up the user's data before the first install

**Use when:** before you flash a pedal that has presets on it.

**Do:** `.venv/bin/python -m gp100mods pedal --backup "$GP100_DEPS/hw/backup/<date>.ogpbackup"`; restore with
`--restore FILE`.

**Evidence:** `$GP100_DEPS/hw/backup/after-first-install-2026-12-21.ogpbackup`.

### 2.2 Drive the pedal from a script without saving anything

**Use when:** a check needs the pedal in a known state (empty chain, one effect) and must leave the user's presets alone.

**Do:** `gp100mods.editor.protocol.Client(MidiTransport(u, midi))` with `u = gp100mods.pedal.updater()`,
`midi = u.Midi(u.discover()[0])`; note `status()["position"]`, use `new_patch()` and the block calls, and finish with
`recall(position)`, which drops the edits. Close the app first.

**Evidence:** `.agent-kit/tools/hwbench/hwtest.py` `measure()`.

## 3. App and tests

### 3.1 Test the Editor and GUI without a pedal or a display

**Use when:** you change the Editor, the protocol client or a page.

**Do:** `QT_QPA_PLATFORM=offscreen .venv/bin/pytest -q tests/test_editor_gui.py tests/test_editor_protocol.py`;
`tests/fake_og.py` (`FakeOg`) answers the live-edit protocol like a pedal.

**Evidence:** `tests/test_editor_protocol.py`, `tests/test_editor_gui.py`.

### 3.2 Keep the app's effect data in step with the firmware

**Use when:** you changed an effect's parameters, a charge, a limit or the picker groups.

**Do:** after a host build, from `firmware/opengp100/sources`:
`gcc -I. tools/dump_effect_catalog.c <host-build>/libgp100_core.a -lm -o /tmp/dump && /tmp/dump >
../../../src/gp100mods/data/opengp100_params.json`, then `pytest -q tests/test_power_groups.py`.

**Evidence:** 39d43fd (the preset converter reads charges from this file).

## 4. Git and PRs

### 4.1 Re-author a branch before pushing

**Use when:** a commit carries an identity other than the repository-local one (recurring-mistakes §5.1).

**Do:** `git rebase -r upstream/main --exec 'git commit --amend --no-edit --reset-author'`, then check
`git log --format='%an <%ae>' upstream/main..`.

**Evidence:** `git log --format='%an <%ae>' upstream/main..perf-safe-fixes`: every commit has the local identity.

### 4.2 Write the PR text from measured files

**Use when:** a PR claims speed or "no change in sound".

**Do:** write the English text in a local file first and take every number from a result file (`hwbench/compare.py --md`,
emubench's output); say what was not checked (listening, a feature without a test). The human reads it before it is posted.

**Evidence:** PR #8 (draft), numbers from `$GP100_DEPS/hw/bench/main-vs-pr.md`.

## How to add an entry

Add an entry, in the same session, when a command, tool or source of truth saved real time or turned a guess into a check.
Search both files first (`grep -n -i '<tool>' .agent-kit/docs/*.md`) and sharpen an entry that is already there. Under ten
lines: **Use when**, **Do** with the exact commands, **Evidence**. Put it at the end of its section with the next number.
Fix or delete an entry that stopped working. Commit it in `.agent-kit/` on branch `agent-kit`.
