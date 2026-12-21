# Recurring mistakes

Mistakes an agent made here whose symptom pointed somewhere other than the cause. Each entry: **Looks like** (the symptom,
with the exact error text in backticks: the Bash hook matches failing output against those strings), **Rule** (one
imperative; its first sentence is what the hook prints), **Evidence** (a commit, `file:line`, a bench result). The
counterpart for approaches that work is [what-works.md](what-works.md).

## 1. DSP and bit-exactness

### 1.1 Hoisting a whole expression out of the sample loop changes the sound

**Looks like:** emubench prints `output differs:` for the effects you sped up, although the hoisted value cannot change
inside the block.

**Rule:** Move only the libm results (`powf`, `sinf`, `tanf` ...) out of the per-sample loop and leave the arithmetic that
uses them where it was. The core library is built with GCC's default `-ffp-contract=fast` (except the files
`cmake/core.cmake` lists with `-ffp-contract=off`), so `a * b + c` may become one `vfma` in one place and two roundings in
the other; the moved coefficient differs in the last bit.

**Evidence:** f2bb08e (body: "Only the libm results move"); emubench on perf-safe-fixes: 130 of 130 identical.

### 1.2 Global math flags change results

**Looks like:** after `-fno-math-errno` (or any `-ffast-math` part) in the firmware's flags, emubench prints
`output differs:` for Bellman 59N although no source changed.

**Rule:** Leave the firmware's compiler flags alone for speed; speed up the effect's code instead and prove it with
emubench. A flag changes every effect at once, and a single changed hash makes the whole change unmergeable as "safe".

**Evidence:** emubench run during the perf-safe-fixes work (2026-12-21), reverted before 16aeb49.

### 1.3 A plain copy loop becomes a slow newlib call

**Looks like:** an effect's run in `run.txt` (emubench) lists many `memmove:` or `memcpy:` calls you never wrote; a FIR
history shift costs far more instructions than its length.

**Rule:** For overlapping shifts use `audio/dsp/word_memmove.h`, and compile any file that implements a mem* function with
`-fno-tree-loop-distribute-patterns`. GCC turns copy loops into `memmove` calls, and newlib-nano's `memmove` copies an
overlapping range byte by byte when the destination is above the source; inside `memmove` itself the same rewrite recurses.

**Evidence:** 16aeb49 (`board/memmove.c`, ITCM); `tools/emubench/emubench.py` `link()` builds it with that flag.

### 1.4 The emulator stops on a double-precision instruction

**Looks like:** `Invalid instruction (UC_ERR_INSN_INVALID)` from Unicorn at a `vcvt.f64`, `vmul.f64` or `vmov.f64`.

**Rule:** Run the bench with the ARM `max` CPU model (`uc.ctl_set_cpu_model(UC_CPU_ARM_MAX)`), as `emubench/run.py` does.
Unicorn's Cortex-M7 model has no double-precision FPU; the max core executes the same Thumb-2 and VFPv5 code.

**Evidence:** `tools/emubench/run.py` (comment above `ctl_set_cpu_model`).

### 1.5 A correlation search returns lags a few samples off the period

**Looks like:** a pitch or time shifter's output has sidebands a few tens of Hz from the note (`spur` about -15 dB in
`pitchlab.py`), although the search keeps "the best" lag.

**Rule:** With a window shorter than the period, raw cross-correlation favours lags where the candidate is loudest.
Divide each score by the root of both windows' energies (slide the candidate's energy), then place the peak between
samples with a parabola through three scores.

**Evidence:** Pitch on branch `pitch-shifter` (0b9c73f): +12 on a 220 Hz sine, lags 194-206 → 200.45, spur -15.7 → -86 dB.

## 2. Measuring performance

### 2.1 Live CPU readings move by more than the change you measure

**Looks like:** `diagnostics()["cpu_last"]` or the Editor's load graph differs by 2-3 units between two runs of the same
build on delays, reverbs and modulation; an "improvement" disappears on the next run.

**Rule:** Compare builds with hwbench (`warm_med`: median 0.1 % run to run) or emubench instructions, never by polling the
live load. SDRAM-heavy effects depend on the D-cache state, and the poll samples whatever block it hits.

**Evidence:** `$GP100_DEPS/hw/measure-*.json` (live, ±3 units) against `hw/bench/main.json` and `main-run1.json` (hwbench,
two runs of one build: hashes 130/130 equal, `warm_med` median difference 0.11 %).

### 2.2 Charges are a table, not a measurement

**Looks like:** the Editor shows an effect "uses 9 %", yet a chain within the limit clicks or drops blocks; on upstream main
8 algorithms measure above their charge with fixed knobs and 28 while knobs move.

**Rule:** When you change what an effect costs, measure it with hwbench and change its charge in `cpu_cost()`
(`storage/patch_chain.c`) and the catalog JSON in the same change. `glide_max` (knobs moving) is the case the charge must
cover, not `warm_med`.

**Evidence:** `$GP100_DEPS/hw/bench/main-vs-pr.md`; PR #8 text, section "Charges".

### 2.3 A hand-copied firmware table drifts

**Looks like:** the app charges a new effect the whole limit or refuses a preset the pedal plays; Python and C disagree on a
limit (72 against 76).

**Rule:** Read firmware facts (limits, charges, parameter ranges) from `src/gp100mods/data/opengp100_params.json`, which
`tools/dump_effect_catalog.c` writes from the firmware, and regenerate it when the firmware changes.

**Evidence:** 39d43fd; `tests/test_power_groups.py` checks the JSON against the app.

### 2.4 The emulator's average hides one expensive block

**Looks like:** emubench says an effect got cheaper, yet the pedal's `warm_max` or `glide_max` is twice its median.

**Rule:** emubench's number is a 12-block average. When an effect does work every few blocks (a search, a table
rebuild), count every block: `emubench.py NAME --worktree --blocks FAMILY:ALG [--glide]`, split the worst block with
`profile.py`, and compare with the pedal's max columns. A block must never do that work twice: let voices take turns.

**Evidence:** Pitch, first version: average -16 %, worst block 61k instructions = 6.4 units on the pedal (charge 3);
0b9c73f: 24k.

### 2.5 The pedal's max is far above the emulator's worst block

**Looks like:** `glide_max` or `cold_max` on the pedal is 1.7-2x `warm_max`, while `--blocks --glide` in the emulator
shows the same worst block as fixed knobs.

**Rule:** That is cache misses, not instructions: `gp100_core` runs from SDRAM through the I-cache and keeps its state in
SDRAM, so code that runs only every few blocks is cold when it runs. The emulator has no caches; only hwbench shows it.
Fewer instructions help little there; less code and fewer touched lines on the rare path help. The glide phase follows
the cold phase, so its first block may start partly cold (not verified).

**Evidence:** Pitch 0b9c73f: emulator worst 24.4k (fixed knobs) vs 23.7k (glide); pedal warm max 3.18, glide max 5.33,
cold max 6.92 units; its code is 5 KB against the old 1.3 KB.

## 3. The pedal: flashing, USB, MIDI

### 3.1 A SysEx byte at 0x80 or above: no reply at all

**Looks like:** `Pedal did not reply` (`TimeoutError`) for a new command while the old commands work; the firmware never
sees the request.

**Rule:** Keep every byte of a SysEx address and payload below 0x80 (pack wider values into 7-bit bytes). A byte such as
0xF0 starts a new message on the USB MIDI stream, so the request is cut in two and dropped.

**Evidence:** hwbench's commands moved from `0x4F4700F0/F1` to `0x4F470078/79` (`tools/hwbench/hwtest.py`, `BENCH_START`).

### 3.2 Slow work in a MIDI handler stops the audio

**Looks like:** clicks or a gap in the sound while a SysEx command runs; `late_tx_blocks` or `audio_errors` in
`diagnostics()` go up after a command.

**Rule:** In a SysEx handler only check the request and queue the job; run it from the main loop's service functions. Requests
are handled with interrupts off (`DisableGlobalIRQ` around `gp100_midi_runtime_handle_message` in `app/application.c`).

**Evidence:** `GP100_ApplicationServiceCaptureJob` (NAM capture loading); `tools/hwbench/firmware/hw_bench.c`
(`gp100_hw_bench_service`).

### 3.3 Stopping a script that is installing firmware

**Looks like:** after you kill a background loop or its shell, an install still runs as an orphan, or the pedal is left on
its update screen or in recovery.

**Rule:** Never kill, time out or interrupt a process that may be installing; wait for it to finish. Before any `kill`,
check `pgrep -af "hwtest|gp100mods pedal|stock_usb_update"`; the hook asks before a kill while one runs. Killing a parent
shell does not stop the child that flashes.

**Evidence:** 2026-12-21: SIGTERM to a measuring loop's bash left its install of main running (finished, no harm).

### 3.4 The pedal looks unknown right after it boots

**Looks like:** `Pedal running OpenGP100, checking its version…` or a missing bench reply for a few seconds after an install.

**Rule:** Retry discovery a few times (2 s apart) before deciding the build is wrong. The USB device comes back before the
firmware answers live-edit commands.

**Evidence:** `tools/hwbench/hwtest.py` `bench_alive()` (3 tries); `src/gp100mods/pedal/__init__.py:120`.

### 3.5 Another program owns the MIDI port

**Looks like:** `Could not open the pedal's MIDI port` or `Another part of this app is still using the pedal` from a script.

**Rule:** Close the GP-100 app (and the official app) before a script talks to the pedal. One program at a time owns the
pedal's MIDI port.

**Evidence:** `src/gp100mods/pedal/portable.py:308` and `:322`.

### 3.6 A fresh build has no drums and silent cabinets

**Looks like:** the pedal boots and plays, but drums are silent and cabinets do nothing, after installing CMake's
`OpenGP100-v*-stock-update.bin` directly.

**Rule:** Install only files made by `update_file.compose` with the user's official V2.1 parts (the app, `opengp100-build`
or `hwtest.py` do this). The repository leaves Valeton's samples and IRs out, and the build fills them with silence.

**Evidence:** `firmware/opengp100/UPSTREAM.md` ("silent placeholders"); `tools/hwbench/hwtest.py` `build()`.

### 3.7 `pedal.install` with a string path

**Looks like:** `AttributeError: 'str' object has no attribute 'read_bytes'`

**Rule:** Pass a `pathlib.Path` to `gp100mods.pedal.install`.

**Evidence:** `src/gp100mods/pedal/__init__.py` (`install(path, log)` reads `path.read_bytes()`).

### 3.8 The install "failed", but the pedal runs the new build

**Looks like:** `TimeoutError: The pedal did not come back on USB (0022)` from `wait_for_device` during an hwtest install;
the kernel log shows the recovery device (84ef:0022) for about 50 s, then the app (84ef:0021) again.

**Rule:** Do not install again blindly. Check what the pedal runs: `hwtest.py probe --bench-only --only F:A` and compare
the output hash with emubench's for the new build; then fix `hw/bench/installed.json` by hand. Most likely the recovery
finished and rebooted into the app before the updater read its last reply.

**Evidence:** 2026-12-21, build `pitch`: after the error the pedal gave the new Pitch hash; the next two installs ran clean.

## 4. App, tests, update files

### 4.1 Qt does not start on Linux

**Looks like:** `xcb-cursor0 or libxcb-cursor0 is needed to load the Qt xcb platform plugin`

**Rule:** Ask the human to run `sudo apt install libxcb-cursor0`; for tests and screenshots without a display use
`QT_QPA_PLATFORM=offscreen`.

**Evidence:** first start of `python -m gp100mods.app` on Ubuntu 24.04 (X11), 2026-12-21.

### 4.2 Ten C host tests fail without a real flash dump

**Looks like:** `The following tests FAILED:` from `make host-check`, listing `effect_runtime`, `effect_chain`, `snap_tone`, `factory_preset_audio`,
`vendor_sysex_user_amp`, `expression_calibration_record`, `preset_record`, `settings_record`, `genre_record` and
`preset_normalize`, with `REFERENCE_FLASH` made by `synth_flash.py`.

**Rule:** Compare the failing set with upstream main built the same way; the same ten failing is a pass. They read regions
of a real pedal's flash that the update file does not have.

**Evidence:** `$GP100_DEPS/host-base` and `host-new`, `Testing/Temporary/LastTestsFailed.log`: the same ten on both.

## 5. Git, PRs and the fork

### 5.1 A commit with the machine's global identity

**Looks like:** `git log --format='%an <%ae>'` on your branch shows a name or address other than the fork account's
GitHub noreply identity.

**Rule:** Commit only with the repository-local identity, and re-author before any push if one slipped through
(`git rebase -r upstream/main --exec 'git commit --amend --no-edit --reset-author'`). The global identity belongs to
another context and must never reach this public repository.

**Evidence:** the hook refuses `git commit` when `git config --local user.email` is empty.

### 5.2 The PR comes from the wrong GitHub account

**Looks like:** `gh auth status` lists accounts other than the fork's owner, or the browser is logged into another
GitHub account.

**Rule:** Do not use `gh` for this repository unless `gh api user -q .login` prints the fork's owner. PRs to the author are
opened by the human, or in the browser after you checked the page's `meta[name="user-login"]`.

**Evidence:** PR #8 (2026-12-21) was nearly opened from another account; the human switched it.

### 5.3 Pushing to the author's repository

**Looks like:** `DISABLED-use-a-pull-request` in a push error.

**Rule:** Push to `origin` (the fork) only; the author gets changes through a PR.

**Evidence:** `git remote -v`: upstream's push URL is disabled on purpose.

### 5.4 Kit files on a feature branch

**Looks like:** `git status` on a feature branch lists `AGENTS.md`, `CLAUDE.md`, `.claude/` or `.agent-kit/`.

**Rule:** Run `.agent-kit/install.sh`; it adds them to `.git/info/exclude`. Kit changes are committed in `.agent-kit/` on
branch `agent-kit`.

**Evidence:** `.agent-kit/install.sh`.

### 5.5 A kit file never reached the `agent-kit` branch

**Looks like:** `git -C .agent-kit status` is clean, yet a fresh checkout of `agent-kit` has no `AGENTS.md`;
`git add AGENTS.md` in the kit says the path is ignored.

**Rule:** The kit and the main checkout share `.git/info/exclude`, whose `/AGENTS.md` (for the symlink at the repository
root) also hides the kit's own file. A new kit file with an excluded name needs `git -C .agent-kit add -f` once; after
that it is tracked. Check with `git -C .agent-kit ls-files` after adding files.

**Evidence:** `AGENTS.md` was missing from ee904a9 (pushed) and was added on 2026-12-21.

### 5.6 The click on "Create pull request" does nothing

**Looks like:** on GitHub's compare page a click on the "Create pull request" element (found by text) leaves the page
as it is; the visible green button says "Draft pull request".

**Rule:** The split button remembers the last choice. The element with that text is a hidden menu item (zero size):
open the arrow next to the green button, pick the type, check the button's label in a screenshot, then click it.
Check the "Pull requests" counter before trying again, so no second PR is opened.

**Evidence:** PR #9 (2026-12-21): the first click hit the hidden item; #8 had been opened as a draft.

## How to add an entry

Add an entry, in the same session as the change, when you made a mistake whose symptom pointed somewhere other than its
cause, or when a review, a test or the pedal caught one. Not for a one-off bug, a preference, or a lesson about another
repository.

1. Search first, by the exact error text and the tool's name:
   `grep -n -i -e '<error text>' -e '<tool>' .agent-kit/docs/recurring-mistakes.md .agent-kit/docs/what-works.md`.
   When the class is already there, sharpen that entry (evidence, a tighter rule); a second entry for one class is a defect.
2. Put it at the end of its section with the next number (`### N.M Title`), or start a section.
3. Under ten lines: **Looks like** with the exact error text in backticks (the hook uses a span with a space, or a long
   name such as a test or file name; not single words, not commands), **Rule** whose first sentence stands alone,
   **Evidence** someone can check.
4. Fix or delete an entry that proved wrong, or whose cause is gone (the code that caused it was removed).
5. Check that the hook finds it: `python3 .agent-kit/hooks/lessons.py match '<the error text>'`.
6. Commit it in `.agent-kit/` on branch `agent-kit`.
