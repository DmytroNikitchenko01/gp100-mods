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

**Evidence:** emubench run during the perf-safe-fixes work (2026-12-21), reverted before 16aeb49. A non-math flag
does it too: `-fno-tree-loop-distribute-patterns` on 23 amp files changed 6 hashes (GCC unrolled the loops over
constant coefficients and contracted other FMAs); `$GP100_DEPS/audit/phase1/ampb.md` (build ampb-x1).

### 1.3 A plain copy loop becomes a slow newlib call

**Looks like:** an effect's run in `run.txt` (emubench) lists many `memmove:` or `memcpy:` calls you never wrote; a FIR
history shift costs far more instructions than its length.

**Rule:** For overlapping shifts use `audio/dsp/word_memmove.h`, and compile any file that implements a mem* function with
`-fno-tree-loop-distribute-patterns`. GCC turns copy loops into `memmove` calls, and newlib-nano's `memmove` copies an
overlapping range byte by byte when the destination is above the source; inside `memmove` itself the same rewrite recurses.

**Evidence:** 16aeb49 (`board/memmove.c`, ITCM); `tools/emubench/emubench.py` `link()` builds it with that flag.
newlib-nano's `memset` and `memcpy` are byte loops in flash as well (~4 instructions a byte): preset preparation
8.84 M instructions, a NAM capture change 1.3 M in the audio ISR; word versions (cabnam audit 21dd2c8,
`board/memset_memcpy.c`) are bit-exact on 130 of 130 and cut both by 70-88 % (`audit/phase1/system/system.md`).
A struct copy or a `= {0}` of 40 bytes becomes such a call too: `arm-none-eabi-nm -u FILE.obj` shows it. A memcpy of our
own must not declare its parameters `restrict`: GCC then broke copies to a lower, overlapping address (d05ec4e).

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

### 1.6 Speeding up one effect makes its siblings slower

**Looks like:** emubench says one reverb got faster and the other nine of the family `+~1000` instructions a block,
with identical output.

**Rule:** When the family shares one process function, keep the new helper `noinline`: inlining it into the shared
function raises register pressure for every user. Compare the whole family, not the effect you changed.

**Evidence:** reverb audit 422451e (`shimmer` helper `noinline`), `$GP100_DEPS/audit/phase1/reverb.md`, lessons.

### 1.7 A knob glide never arrives

**Looks like:** an effect costs 5-25 % more at rest once its knobs glide; the sound is right.

**Rule:** End a glide when `next == current`, not when it is within a fixed tolerance. `current += (target - current) * k`
stalls in float32 about ulp/(2k) short of the target, so `current != target` stays true and the coefficients are redone
in every block. A test must run the glide to its end and check that it stopped. Time a full 10 -> 90 % turn too: a kept per-sample
speed limit left amp knobs 174 ms behind, and zip tests (sweeps of 0.5 s and more) never showed it (8a629f5: 64 ms).

**Evidence:** `audio/dsp/knob_follow_internal.h` and `tests/audio/dsp/test_knob_follow.c` (branch drive-perf); Vin-Rack Tone
+24 % (branch delay); `$GP100_DEPS/audit/phase3/amp.md`, `delay.md`, `drive.md`: three authors hit it independently.

### 1.8 A knob moved while the effect is off fades in after switching on

**Looks like:** zipper numbers are better, all tests pass, and the first 150 ms after switching a block on (or loading a
preset) sound wrong: too quiet, too dull, a pattern that starts late.

**Rule:** While an effect is off, and in its reset, set every glided value to its target. For each new glide test: move
the knob while off, wait, switch on, and compare with a run that had the knob there all along. Read the effect's
own state, not only its output: a stopped LFO hides the glide.

**Evidence:** Penesas VOL 1 -> 156 ms, Bass Dist Bass 2 -> 154 ms, Bias Trem 0 -> 456 ms, COMP4 -17 dB; LFOs started at
0 Hz after a reset (19c0c0f, ba7f54f). Found only by an independent review (`$GP100_DEPS/audit/phase3/review-dsp.md`).

### 1.9 Dropping a filter's history at the switch clicks

**Looks like:** every fixed setting is bit-exact or differs by rounding, but there is a step when an upstream effect stops or
a gain returns to 0.

**Rule:** Leave a cheap route (skip an identity filter, run stereo as mono) only after the history it drops has decayed: keep
the full route for some blocks more. Test the change of route, not only both routes.

**Evidence:** EQ right channel -4.2 dBFS at a stereo-to-mono change (c41b918, `review-dsp.md` bug 1); Global EQ -14.5 dBFS at
0 -> +6 -> 0 dB, fixed by draining first (7519677).

### 1.10 emubench reports no difference although the sound changed

**Looks like:** all hashes equal after a change that should be heard: a cabinet, a delay's feedback, the Shimmer's shifter.

**Rule:** Check that the bench reaches the code. emubench runs 768 samples: no delay echo (the shortest is 882), no Shimmer
grain (2048 and more), no cabinet (those: `emubench.py NAME --worktree --cabinets`), nothing from `board/` or `audio/engine/`. Use a long run (what-works §1.8).

**Evidence:** `$GP100_DEPS/audit/phase3/delay/dlong.c` (1,400 blocks), `cabnam/cab_blocks.c`, `reverb.md` (6108fae: equal in
emubench, 8 of 9 differ after 400 blocks).

### 1.11 ITCM grows although the effect runs from SDRAM

**Looks like:** `.ram_function` is larger after a change to an effect that is not in ITCM.

**Rule:** After any new libm call compare `.ram_function` in the map file: the linker puts all of `libm.a` there, and
`output_limiter.c` (Limitter and the global limiter). Without a release build: `cmake --build
$GP100_DEPS/emu/builds/NAME/cmake-build --target gp100_stock_slot`.

**Evidence:** `sincosf` +640 bytes (branch prefx); the merged audit build uses 128,544 of 131,072.

### 1.12 Two impulse responses added together sound hollow

**Looks like:** each cabinet is fine alone; together the middle is missing, differently for every pair.

**Rule:** line them up by the largest cross-correlation within +-64 samples (its sign says whether to turn one over), not by their first peaks. Then match
loudness with a weighting tried on several amps: high pass 200 Hz with low pass 500 Hz was good for one amp and wrong for bright ones, 2 kHz fits seven.

**Evidence:** `cab/cabinet_shape.c`; 1,600 pairs through six amps: bands below -6 dB 10.9 % just added, 0.4 % lined up; loudness 0.8 dB rms.

### 1.13 A filter knob clicks although its value glides

**Looks like:** a small step in the sound 690 times a second while Low Cut or Mic turns; a render of a still knob is clean.

**Rule:** a glide per block still steps the coefficients once per block. Ramp the coefficients themselves sample by sample while they move, and only then.
What starts late (an echo network that was off) needs a fade-in as well.

**Evidence:** `cab/cabinet_shape.c`: step 1.3e-2 -> 2.5e-4 of full scale, room switched on 7.4e-2 -> 1.3e-3.

### 1.14 A click comes after a fade that has no click

**Looks like:** the output fades in smoothly after a preset change, and a tick follows 20 to 500 ms later, only with a delay or a reverb.

**Rule:** fade the input of a chain (or an effect) that starts, not only its output: a delay line that gets a wave from its middle stores a step and plays it back at full level.

**Evidence:** `test_preset_change.c` (`SHOW=1`): a chain with Church reverb +65 dB over steady playing, +12 with `gp100_audio_transition_fade_input`.

### 1.15 Code for a moving knob changes the last bit of the sound at rest

**Looks like:** a ramp whose step is 0 at rest, yet the hash with still knobs differs, and only for some knob sets.

**Rule:** Keep the resting path's text as it was and put the moving path into a `noinline` function of its own, chosen by one flag before the loop. A coefficient
struct that may be written inside the loop is no constant to GCC any more: it fuses multiply and add elsewhere (`-ffp-contract=fast`).

**Evidence:** PRES of Shiva CL and JMP50, `moving_presence()` in `amp/bogsv_cl_amplifier.c` and `amp/uk50jp_amplifier.c`: different in 3 of 3 knob sets, identical
once moved out, and 1433 -> 919 instructions.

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

### 2.6 One install of the same image measures a few effects 3-10 % differently

**Looks like:** hwbench says Knights OD or Flagman+ got 7-10 % cheaper (or dearer) between two builds, but their
code did not change; `compare.py` lists them under changed algorithms although the hashes are equal.

**Rule:** Before calling a change of a few % on a single algorithm real, compare two installs of the same image.
Two runs without reflashing agree to 0.1 %, but after a reflash a few algorithms land elsewhere (cache set conflicts
of the moment); trust sums over a family, or repeat the install.

**Evidence:** `$GP100_DEPS/hw/bench/main.json` vs `base.json`, one image (sha aca94281): Knights OD 12.6 / 13.9,
Flagman+ 24.2 / 26.0, Hammy 7.3 / 7.6; `base.json` vs `base-run2.json` (no reflash): Flagman+ 26.0 / 25.1, rest 0.1 %.

### 2.7 A tool run from a second worktree finds no toolchain

**Looks like:** `missing (set GP100_DEPS or the variable in tools/common.py)` from emubench, hwtest or render run with
`GP100_REPO=<another worktree>`, or results that land in `<worktree>/../gp100-deps` instead of your deps.

**Rule:** Set `GP100_DEPS` and `GP100_REPO` in the same command as the tool: without the first, common.py takes
`GP100_REPO`'s parent folder; without the second, the tool silently builds the main checkout and overwrites `NAME.json`.
The line `built worktree@<commit>` must name your branch's commit.

**Evidence:** phase-1 audit agents (2026-12-21): a stray `~/projects/gp100-audit/gp100-deps/render/prefx-base`.

### 2.8 A new charge breaks `test_patch_chain`

**Looks like:** `test_shed_keeps_the_pedal_alive: Assertion` on `enabled_cost(slots) == 67u`, or another sum of charges
failing in `test_patch_chain.c`.

**Rule:** A test that pins today's charges fails on every charge change and conflicts between branches; take the sums from
`gp100_patch_effect_cpu_cost` and set the limits from them. Change a charge with `.agent-kit/tools/charges.py`
(patch_chain.c, presets.py and the catalog JSON at once).

**Evidence:** phase-3 audit branches cab-nam 0464501, reverb 8212303, modulation f41d0f0: the same unpinned test text in each.

### 2.9 `glide_max` of an unchanged effect jumps by 1.5-2 units

**Looks like:** an effect whose code did not change shows `glide_max` 4.20 in one run and 2.40 in the others.

**Rule:** Take the median of `glide_max` over five `--bench-only` runs, not the maximum. About one glide block in 700 takes
some 30 us longer (up to 1.9 units), on any effect; the cause is not known. A maximum over runs only collects those blocks.

**Evidence:** merged audit build, 8 runs: 90 such blocks in 1040 glide runs; charges summed over all effects 904 by maximum,
866 by median (`$GP100_DEPS/hw/bench/full-all-2-r1..r8.json`).

### 2.10 Late blocks although no block is over budget

**Looks like:** `acceptance.py` prints FAIL with `late_tx_blocks` above 0 and `over_budget_blocks` 0, only while knobs move
over USB.

**Rule:** Find out what delays the audio interrupt before you touch the DSP or the charges. Here it was the USB interrupt
(priority 2, audio has 3), whose code ran from flash: up to 113 us per message, and it counts in `cpu_peak` too. A debug
build that notes the DMA position at interrupt entry and the last section with interrupts off names the culprit in one run.

**Evidence:** USB code moved to ITCM (branch audit-all, "run the USB code from ITCM"): same chain, 60 s of knob moves, dozens
of late blocks -> 0, peak 97.1 -> 83.9 %.

If `audio_blocks` grows too slowly as well (3,640 instead of 4,146 in 6 s), the audio was silenced for flash writes: a settings
change that is stored at every step. Mark it with `gp100_settings_writer_mark_dirty_at_rest`. 0.9.0, a knob turned: 33 -> 0 late.

### 2.11 "the application image overlaps the factory audio"

* **Looks like:** the firmware links, then `tools/pack_code.py` stops with `the application image overlaps the factory audio` (before 0.18.0 the
  linker: `application load image overlaps factory audio`).
* **Rule:** the code outgrew the flash. The code for SDRAM and ITCM is compressed there since 0.18.0, so look first at what runs from the flash and
  is not (`.text`, 50 KB). Room for a new effect: 54 % of its size in the flash, all of it in the SDRAM. `memreport.py` says what is left.
* **Evidence:** 0.17.0 merged with the Effect builder had 1.1 KB left; compressed and with shared code 323 KB (`docs/memory.md`).

### 2.12 A larger array in a patch or preset struct overflows the stack, and nothing says so

**Looks like:** all host tests pass and the linker is content; on the pedal it would be random faults at a preset change.

**Rule:** After a change to the size of `gp100_effect_patch_t`, a slot or a preset struct run
`.agent-kit/tools/stackdepth.py <build>.elf` and compare it with `STACK_SIZE` in `linker/gp100_flexspi.ld`. Several copies of
such a struct live on the stack during one preset change, and the stack has no guard: it grows into the data below it.

**Evidence:** 32 effect slots instead of 8: the deepest path went from 13,248 to 18,600 bytes with a stack of 16,384. Found by
the tool before the first install; the stack is 24 KB since 0.11.0, 9 KB of MIDI buffer moved to SDRAM for it.

### 2.13 The bench copies the sources without one of their directories

**Looks like:** emubench stops with `fx_builder.h: No such file or directory` (any header that is there in the worktree).

**Rule:** Anchor rsync excludes at the root (`/build*/`). `build*/` matches at every depth and dropped `audio/effects/builder/` of the author's 0.5.5.

**Evidence:** `.agent-kit/tools/common.py`, `stage_sources` (2026-12-23).

### 2.14 A square root costs more than its 14 cycles

**Looks like:** a clipper with `sqrtf` costs far more on the pedal than its arithmetic: ODB-3 14 units instead of 8.

**Rule:** without `-fno-math-errno` GCC tests every `sqrtf` for a negative argument and waits for the flags. The effects build with it since 0.17.0
(bit-identical, up to -9.5 % instructions). Then count roots and divisions, 14 cycles each and not pipelined: keep the root of the last point, give the terms of a sum one
common denominator. A filter that divides by `a[0]` at every sample, or computes a tone stack there while no knob moves, is the next place to look.

**Evidence:** `gp100_smooth_curve_four`, `uk50jp_amplifier.c`, hwbench `sound17d` to `sound17h` (2026-12-24).

### 2.15 An effect fails alone although the firmware is fine

**Looks like:** `N of N effects work alone` from `alone.py` names fewer than all, and only effects you changed last are on its list.

**Rule:** Build the firmware (the map) and the emulator bench from the same tree right before `emubench/alone.py`. The map says which bytes belong to
whom; with another build they are other bytes.

**Evidence:** 8:12, 8:13 and 1:20 failed in this way, after a rebuild 161 of 161 passed (2026-12-27).

### 2.16 A shortcut for a mono signal shows no gain on any bench

**Looks like:** a drive should cost half when both sides are equal; emubench and hwtest say +0.1 %, with equal hashes.

**Rule:** Both benches play different signals left and right. Copy the left side in a driver of your own (emulator) or in
`hwbench/firmware/hw_bench.c` (pedal), and run mono, stereo, mono: equal hashes of the bench alone never ran the shortcut.

**Evidence:** `gp100_circuit_sides`: emubench +0.1 %, with a mono input -40 to -44 % (2026-12-28).

## 3. The pedal: flashing, USB, MIDI

### 3.1 A SysEx byte at 0x80 or above: no reply at all

**Looks like:** `Pedal did not reply` (`TimeoutError`) for a new command while the old commands work; the firmware never
sees the request.

**Rule:** Keep every byte of a SysEx address and payload below 0x80 (pack wider values into 7-bit bytes). A byte such as
0xF0 starts a new message on the USB MIDI stream, so the request is cut in two and dropped.

**Evidence:** hwbench's commands moved from `0x4F4700F0/F1` to `0x4F470078/79`, and to `0x4F470038` to `3E` when the slots of user effects took 78 to
7E (`the pedal does not answer the bench command`, although it was installed). Before you take an address, grep `vendor_sysex_og_edit.h` and the kit.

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

The opposite trap: `nohup setsid COMMAND` can return at once with exit code 0 while the install goes on, and the checks after it then
talk to a pedal in recovery (`Not editing: Pedal in recovery mode.`). Start the install without `setsid`; it has ended when
`pgrep -f "gp100mods pedal"` finds nothing and the log says `device-record readback matched`. (2026-12-22, no harm done.)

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
Again on 2026-12-29: `opengp100-build --out` is such a file too, whatever its name. It was flashed three times, `edit diag` was clean, and every preset with a built-in cabinet
gave exact digital zero (rms -240 dB) for hours. After an install record the pedal's USB output while somebody plays, not only `edit diag`. To find a silent block: switch the
blocks off one by one from the end and record each time.

### 3.7 `pedal.install` with a string path

**Looks like:** `AttributeError: 'str' object has no attribute 'read_bytes'`

**Rule:** Pass a `pathlib.Path` to `gp100mods.pedal.install`.

**Evidence:** `src/gp100mods/pedal/__init__.py` (`install(path, log)` reads `path.read_bytes()`).

### 3.8 The install "failed", but the pedal runs the new build

**Looks like:** `TimeoutError: The pedal did not come back on USB (0022)` from `wait_for_device` during an hwtest install;
the kernel log shows the recovery device (84ef:0022) for about 50 s, then the app (84ef:0021) again.

**Rule:** Do not install again blindly. `lsusb` shows 84ef:0021 and the log ends with all packets sent: the recovery wrote the
device record and rebooted before the updater read its last reply. Since 0.9.0 the installer knows this case
(`pedal/official_transfer.py`, `program_recovery`); a tool from an older tree does not: check what the pedal runs
(`hwtest.py probe --bench-only --only F:A` against emubench's hash, `edit diag`), then fix `hw/bench/installed.json` by hand.

**Evidence:** 2026-12-21, build `pitch`: after the error the pedal gave the new Pitch hash; 2026-12-22, 0.9.0: `expect_ack(midi, 8`
got ENODEV, the pedal was back as 0021 six seconds later with the new build.

### 3.9 The install dies while the pedal re-enumerates: the pedal stays in recovery

**Looks like:** `ValueError: invalid literal for int() with base 16: ''` from `linux_pedals` (`pedal/portable.py`)
right after `Waiting for Valeton recovery`, or `OSError: [Errno 19] Pedal disconnected` from `vendor_reply(midi,
ENTER_RECOVERY)`; `lsusb` shows 84ef:0022 (recovery), not 0021. The next install of another image then fails with
`Resume with the same OpenGP100 update package.`

**Rule:** Keep the pedal powered and run the same install again: the device record and the install plan were saved
before the jump into recovery, and the updater resumes from 0022. The cause is a race, not the firmware: while the
device enumerates, its sysfs `idProduct` exists but reads empty (skip entries whose ids do not parse); and the pedal
can restart into recovery before its ENTER_RECOVERY reply is read (treat ENODEV there as "entering recovery").
Resume with the image named in the plan, then install the other one.

**Evidence:** 2026-12-21, build `hw-drive-x3`: first install crashed at 0.7 s; the rerun with the parse guarded
(`try: int(...) except ValueError: continue`) went 0022 → record restored (49.7 s) → booted (58.0 s); build
`hw-prefx-x3`: ENODEV at 0.1 s, resumed the same way. Both guards: `$GP100_DEPS/audit/tools/portable-race.patch`.

### 3.10 The pedal's USB playback "runs dry", but the computer stopped sending

**Looks like:** `usbloop.py` shows playback restarts and a delay that jumps, a few times a minute; recording has none, and
the pedal received 5-10 packets less than it sent.

**Rule:** Check `"realtime": 1` in the output first. Without real-time priority Linux runs the program late, its driver has
nothing to send, and the gap looks like a bug in the pedal's buffer. Judge the firmware by the recording side, by the packet
counters, or with `aplay`/`arecord` (large buffers). `usbfill.py` shows the fill block by block. With real-time priority and 128 x 2
1-3 gaps still come in the first seconds; then the delay has grown to what the computer needs. A larger starting reserve does
not avoid that (76 to 114 frames tried, 25 runs: the same end delay); 128 x 3 has no gap.

**Evidence:** 2026-12-22, build `usb-1`: 2-4 restarts in 12 s without, 0-2 with real-time priority (RealtimeKit), 0 in 5 min
of `aplay` under full load.

### 3.13 A shorter buffer passes a 10 s trial and clicks later

**Looks like:** `gp100mods.listen` runs without a gap for ten seconds with 64 frames in reserve, then has one gap, with `late_ms` 3.7.

**Rule:** Linux hands over the pedal's packets about 3.3 ms late every few seconds, then all at once, also on an idle computer with
real-time priority. A reserve below that clicks: judge one by runs of 45 s, not by the median delay of a short one.

**Evidence:** 2026-12-23, time of every `snd_pcm_readi`: 5 of 62,000 took 3.0 to 3.6 ms. Reserve 64: 5 gaps in 66 s; 128: none in 69 s.

### 3.11 The install succeeded, but the pedal stays dark and silent

**Looks like:** `OpenGP100 booted and device-record readback matched`, the user data reads back right, yet the screen is off;
`edit diag` says `'peripheral_errors': '0x400'` and `'app_audio_running': False`.

**Rule:** After every install run `python -m gp100mods edit diag`: `peripheral_errors` must be `0x0` and `app_audio_running` True;
USB and the user data work without either. `0x400` was one refused transfer to the panel while starting: the SPI driver returns
before the last byte is out when an interrupt lets its queue run empty. Up to 0.7.0 that also kept the sound off.

**Evidence:** 2026-12-22, seen by the user, not by the install script; `panelstress.py`: 892 of 999,099 transfers refused, 0 of
1,000,005 since `GP100_DisplayWaitIdle` (`display/gp100_display.c`).

### 3.12 The pedal stays dark and off USB after its user data was erased

**Looks like:** the install log ends with `Erasing user data`, the screen goes off, and `lsusb` has no pedal until it is unplugged.

**Rule:** Restart only through `GP100_ResetAfterUserRestore()` (`board/`): it puts the factory's split of the fast memory (FlexRAM,
IOMUXC_GPR16/17) back first. After a bare `NVIC_SystemReset()` the factory's bootloader starts with ours and hangs. Look for new
ones: `arm-none-eabi-objdump -d` of the .elf, every `AIRCR` write.

**Evidence:** 2026-12-22, kernel log of the user's install of 0.9.0: off USB at 12:30:31, back at 12:31:38; a restart takes 6 s.
Factory Reset in the pedal's menu took the same way (`app/main.c`, `GP100_ServiceFactoryReset`); fixed in 002a430. 0.10.0
on the pedal, the same erase over USB: off at 13:27:45, back at 13:27:52. Factory Reset from the menu was not tried.

### 3.14 The pedal stops answering MIDI, only on some computers or USB ports

**Looks like:** `Pedal did not reply`, then `MidiOutWinMM::sendMessage: error sending sysex message` as soon as a playback stream opens; closing the
port never returns, and then every program hangs in Windows' MIDI until the USB cable is unplugged. On Linux, on another port, all is well.

**Rule:** Keep the isochronous IN endpoints on numbers that no other device uses (0x86, 0x87). NXP erratum ERR050101: an IN token to the
same number of another device on the bus disarms any OUT endpoint of ours, unseen by software. Hubs, mice and keyboards use 0x81. An empty hub
inside the computer is enough: look at the controller's whole tree, not at the plug. No number is safe for ever (a headset may use 0x86 too), so since
0.19.0 `GP100_USB_KeepArmed()` arms quiet OUT endpoints again. NXP's text says software cannot detect the fault; it can still undo it.

**Evidence:** 2026-12-23: 0.15.0 (feedback on 0x81) lost MIDI after 8 questions; with 0x86/0x87 `midiload.py both 180` answered 30,876 in 201 streams.
2026-12-25 (issue 39), recording put back on 0x81 on purpose: lost after 8 answers, back 5.04 to 5.08 s later when armed again after 5 s; armed after
10 ms of silence: 11,748 answers in 82 streams, none lost.

### 3.15 The install stops with "Save or discard preset edits before backing up user data"

**Symptom:** `hwtest.py` or an install ends in a traceback at step 2 although the pedal is fine.
**Cause:** a knob was turned on the pedal and not saved; the user data cannot be copied then. Nothing was flashed.
**Do:** these are the human's edits: do not `recall` or `save` on your own. Keep a copy (`Client.read_patch()` into `hw/backup/`) and ask which of the two.
Check `python -m gp100mods edit status` (`modified`) before you announce an install.
**Evidence:** 2026-12-24, preset 1.

### 3.16 A value on the pedal's screen is blank, only its unit shows

* **Looks like:** `%.2fHz` prints `Hz` on the pedal; the C host tests pass, because the computer's C library prints floats.
* **Rule:** newlib-nano has no float printf unless `_printf_float` is linked. `board/snprintf.c` prints `%.1f` to `%.6f`; a format it does not list
  in its first lines needs to be added there. Check what is linked: `arm-none-eabi-nm gp100_stock_slot.elf | grep printf`.
* **Evidence:** 0.17.0 and the 0.18.0 candidate had `_svfprintf_r` without `_printf_float`: Rate, Ratio and user effects were blank.

### 3.17 Exclusive sound on Windows runs dry every 6 seconds, although nothing is late

**Looks like:** `listen --fast` counts a gap every 5 to 7 s, `late_ms` stays at 3, and the delay falls evenly from 23 to 8 ms before each one.

**Rule:** Count the frames a second against the clock before you raise the reserve. USB counts in milliseconds: an exclusive recording of the pedal with 132
frames (3 ms at 44.1 kHz) gives 44,000 a second instead of 44,114. The rest is lost without `DISCONTINUITY` and without a jump in the device position,
so "no flags" proves nothing. From 176 frames (4 ms) on it is right.

**Evidence:** 2026-12-25, Windows 11: 3, 4, 5, 6, 7 and 10 ms measured for 7 s each; then 45 s with 0 gaps instead of 6 in 40 s. `wasapi.Exclusive.LEAST_UNEVEN`.

### 3.18 Other programs are far too soft in the fast way on Windows

**Looks like:** `listen --fast` runs without gaps, but Spotify is hardly heard, on a virtual mixer (SteelSeries Sonar) and not on the pedal.

**Rule:** Measure a loopback against what was played on every kind of output, one is not enough. Where the device does its volume (`QueryHardwareSupport`), the
recording is from before it; where Windows does, from after it. Asked for stereo, Windows makes 8 channels 13.5 dB softer: take all and fold them
(`wasapi.fold`). Sonar itself ignores Windows' dB and plays by the slider's place, plus about 13 dB with its spatial sound.

**Evidence:** 2026-12-25: 16 tones into Sonar Gaming at a slider of 0.35 came out at -45 dB, now at -9; Chat at -1.4.

### 3.19 `hwtest.py` ends with "Pedal did not reply" at the first cabinet, and the pedal is dead until it is unplugged

**Looks like:** the install worked, one or two effects are measured, then `TimeoutError: Pedal did not reply`; no program gets an answer any more.

**Rule:** Suspect the bench before the firmware: it puts a cabinet into the engine's own `s_firstCabinet`, so a change of the cabinet's state must be followed in
`hwbench/firmware/hw_bench.c`. `gp100_effect_processor_state_size_for()` counts the extras too, and those lie in another memory for the first cabinet.
Before a bench run while nobody is near the pedal, think of the unplugging.

**Evidence:** 2026-12-27: 0.20.0's extras (33 KB) made the bench clear 52 KB of DTCM from a 19 KB object on; fixed in the same session.

### 3.20 The sound crackles since the expression pedal was calibrated

**Looks like:** a preset that was fine is cut off over USB, right after a calibration, with nothing else changed. No late blocks, no gaps.

**Rule:** The calibration changes the volume. Without one the pedal counts from 0 to 239; a real one may only move from 35 to 83, so its toe gave 33 % and gives
100 % afterwards: 9 dB more. The USB recording is taken before Master and the limiter and is cut at full scale. Read `Client.pedal()` before you explain, and mind
that `volume_position` 0 in a backup means behind the effects (`gp100_preset_volume_pedal_position`), although `GP100_VOLUME_PEDAL_PRE` is 0.

**Evidence:** 2026-12-27, Korn (Level 99, cabinet VOL 99), the same riff and foot: old calibration -17 dB and 0 cut tops, new one -8 dB and about 700 in 5.4 s.

### 3.21 The headphones crackle loudly and for good, although "gaps" does not grow

**Looks like:** `--fast` on Windows, a computer that is idle again, a clean recording of the pedal, 5 gaps in 19 minutes, and an awful crackle.

**Rule:** Look into the running process instead of guessing: `py-spy dump --nonblocking --locals --pid PID` (`pip install --target` outside the project).
1,700 to 2,000 frames waited and `left` was 35, so whole blocks were left out all the time; half of all samples were in `GetBuffer` of the exclusive
output. Such headphones (Arctis Nova 5) go on too slowly after a busy moment; `listen.py` opens them anew (`Pace.piles`). A monitor's HDMI output
does not do it. The likely trigger was our own build on all cores: while the human plays, run builds and tests with `nice -n 19`.

**Evidence:** 2026-12-27, `tests/test_listen.py::test_an_output_that_got_stuck_is_opened_anew`; with the real loop on
a monitor's output slowed down on purpose, the sound was right again within a second. Not yet seen on the headphones themselves.

### 3.22 A short write to the flash still makes audio blocks late

**Looks like:** `late_tx_blocks` counts up at every preset change or setting although the write is one page, or two bytes of one.

**Cause:** programming a page takes 1.6 ms whatever is in it, an erase 55 ms, both with interrupts off: more than a block (1.45 ms). Slack between two blocks is never enough.

**Rule:** a write mutes (`GP100_AudioTransportBeginFlashWrite`) and therefore waits for a silent moment (`GP100_ApplicationSettingsMayBeWritten`). What needs the settings in the flash
calls `GP100_ApplicationStoreWaitingSettings()` first.

**Evidence:** 2026-12-28, page times by the cycle counter on the pedal; without the mute 23 late blocks in 12 preset changes.

### 3.23 A preset change was tested from the computer only

**Symptom:** no late block in 5,180 changes by SysEx, and the footswitch clicked at every one next to a heavy chain (153 of 153).
**Cause:** `app/application.c` has two ways in: MIDI (`GP100_ApplicationReadAhead`) and the event queue (`GP100_ApplicationHandleEvent`: footswitches, knobs). Only the first read the preset with interrupts on.
**Do:** a change in the handling of requests is tested both ways: `footpress.py` presses a footswitch in the bench build and does the same by SysEx.
**Evidence:** 2026-12-28, pedal, NAM chain at 83 %: foot 153 late of 153 before, 0 of 154 after; SysEx 0 in both.

### 3.24 A full preset drops blocks only while knobs move from the computer

**Looks like:** the chain is too heavy: `late_tx_blocks` grows from about 72 units on, `over_budget_blocks` stays 0, and nothing is late while no knob moves.

**Rule:** Ask what runs with interrupts off before you lower a limit or raise a charge. Main-loop state needs no lock; only what an interrupt shares does. Here
SET_PARAM was handled with interrupts off because its handler copies the whole runtime back, and the looper in it is moved by the audio interrupt. A handler
that is marked `GP100_OG_EDIT_IS_KNOB` writes the preset's part only and runs with interrupts on.

**Evidence:** `fullchains.py`, the same presets before and after: 76 units 67 -> 0 late blocks, 80 145 -> 0, 76 with USB audio 238 -> 0 (2026-12-28).
`test_a_knob_leaves_the_looper_alone` fails when the looper is copied.

### 3.25 The expression pedal's mode switches on, but not off again
Symptom: a hard press on the toe changes volume/knob once, the next press does nothing until the pedal was moved back. It is not the app:
`gp100_event_router_sample_expression` waited for a fixed position below the calibrated toe, and a real pedal rests above it (toe 81,
threshold 86, at rest 82 to 84; between quick presses only 85 to 87). Made-up calibrations with 35 steps of way hid it: on a real pedal the
whole press is 5 to 10 steps. Record `Client.pedal()` while a foot presses and replay it in the host test (`test_a_recorded_foot`, `1ef68a68`, `34299ada`).
There is no switch that clicks in the toe, the sensor measures force: do not write "click" in texts for the player.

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
of a real pedal's flash that the update file does not have. Compare names, not the count, over the whole ctest log: a
`tail` of it hid an eleventh, `patch_chain (Subprocess aborted)`, listed above the ten.

**Evidence:** `$GP100_DEPS/host-base` and `host-new`, `Testing/Temporary/LastTestsFailed.log`: the same ten on both;
cab-nam 987f85f passed `tail -15` with `test_patch_chain.c:1700` failing (fixed in 0464501).

### 4.3 The app installs the old firmware after a firmware change is merged

**Looks like:** the sources and the Editor's CPU charges on `main` are new, but the pedal gets the old build from the app.

**Rule:** The app installs `src/gp100mods/data/firmware/*.sec0`, which nothing rebuilds. After merging firmware changes, raise
the version in `sources/VERSION`, `pyproject.toml` and `src/gp100mods/__init__.py`, run `opengp100-build --register-version`
and delete the previous `.sec0` and its manifest entry (`tests/test_committed_bundle.py` allows one build).

The same symptom from a second worktree: the venv's `gp100mods` is the main checkout, so a script without
`PYTHONPATH=<worktree>/src` builds the file from the published version. Before an install, look for the version in the file:
`grep -c 0.11.0 <file>`; after it, `hello()` must show the new protocol.

**Evidence:** e4f40d8 had the audit's sources with the 0.5.4 build; fixed in 8e7d8e9 (0.6.0). 2026-12-22: 0.9.0 went onto the pedal
instead of 0.11.0; `max_blocks: 8` gave it away.

### 4.4 A Qt test dies in a line that does nothing wrong

**Looks like:** `Fatal Python error: Segmentation fault` or `munmap_chunk(): invalid pointer`, in every run or in one of twenty.

**Rule:** Do not trust the Python line, get the native stack (what-works §3.3). Tens of thousands of frames: a layout that
recurses, because a widget chose its width by its own height; keep `ScrollBarAlwaysOn` where the content gets higher when it
gets narrower. `runDeletionInMainThread`: a window was dropped, not deleted; close it and `deleteLater()`. A `QRunnable` that
Python holds too is freed twice: give the pool a function (`app/workers.py`). `getOverride` in the main thread and `~QSettings` (or another Qt
destructor) in a worker: the cycle collector ran there; keep `collect_garbage_here(app)`.

**Evidence:** fb405f0 (92,255 frames, 6 of 6 runs); 5789b0a (3 of 24 runs, then 0); 6aeb8ad (3 of 3 forced runs, then 0); 2026-12-23: 4 of 19 runs, then 0 of 41.

### 4.5 The Editor never connects in a script of your own

**Looks like:** `Plug the GP-100 in by USB and switch it on.` for 12 s, although the pedal answers other programs.

**Rule:** Wait with a `QEventLoop` and a `QTimer`, as `wait()` in `tests/test_gui.py` does. `QTest.qWait` keeps Python's lock, so
the Editor's USB thread hardly runs.

**Evidence:** the same page and pedal, 2026-12-22: no preset in 12 s with `qWait` (2 of 4 runs), connected with `QEventLoop`.

### 4.6 A layout test passes on Linux and fails in the Windows check

**Looks like:** `test_nothing_is_cut_off_in_a_small_window` or another test of widths fails only on `windows-latest`
(`assert 738 <= 604`), and no screenshot shows anything cut off.

**Rule:** Make the application in a test with `conftest.themed_app()`, never with a bare `QApplication([])`: without the app's theme
and its bundled font the widths are those of the system's style, wider on Windows. Show the window before you measure it. `main` is
only as good as its last `app` run on GitHub: look at both systems after a push (`gh run list -R <fork>`, reading only).

**Evidence:** run 51035199526 (2026-12-22): 3 failures on Windows, 0 on Ubuntu. With the theme, two more tests failed on
Linux too; one of them had found a real overlap (heel and toe knobs, 1 pixel).

### 4.7 Every counter of a sound program is fine, but it plays noise

**Looks like:** no gaps, a sensible delay and level, and `nan` or `inf` in a recording of what came out.

**Rule:** Check the type at every buffer that goes to C: NumPy makes `float64` of an `int32` array times a `float32`, and ALSA reads
the doubles as floats. Counters cannot see that: send a known signal through and compare (what-works §3.4).

**Evidence:** first version of `src/gp100mods/listen.py`, 2026-12-22: 40 s "without a gap" of garbage; `Pcm.write` now converts.

### 4.8 A test of a right-click menu hangs for ever

**Looks like:** pytest stands still, and with `-o faulthandler_timeout=20` the stack ends in `menu.exec(...)`, although the test did
`monkeypatch.setattr(QMenu, "exec"`.

**Rule:** Do not patch methods of Qt classes: PySide calls the C++ one, and the real menu waits for a click. Put the filling of the menu
in a method of its own, give it a `QMenu(page)` in the test and `trigger()` its action. A pytest behind `| tail` exits with 0 when
it is killed: look for the line with `passed`.

**Evidence:** `EditorPage._fill_preset_menu`, `_fill_footswitch_menu`; `preset_menu` in `tests/test_editor_gui.py` (ad5f7c2).

### 4.9 `opengp100-build` says a compiler is missing, although it is given

**Looks like:** `CMake was unable to find a build program corresponding to "Unix Makefiles"`, `CMAKE_C_COMPILER not set, after EnableLanguage`.

**Rule:** Give `--workdir`, `--sdk`, `--usb` and `--toolchain` as absolute paths: CMake reads the relative toolchain file from another folder. And read the
log for "Done:", because `build > log; tail log` exits with 0 after a failed build.

On Windows CMake also wants the `.exe`, `is not a full path to an existing compiler tool`: put the toolchain's `bin` into `PATH` and leave `--toolchain` out.

**Evidence:** 2026-12-22: the same call failed with `../gp100-deps/...` and passed with `$(realpath ../gp100-deps)/...`.

### 4.10 A slot runs on an object of another class, or the app dies

**Looks like:** `AttributeError: 'Mark' object has no attribute 'waiting'` in a method of `Quiz`, or a segmentation fault.

**Rule:** An object whose methods are connected to a signal from another thread must be a `QObject`. For a plain Python object PySide keeps
only its address: a signal still on its way after `disconnect` calls the method on whatever lies there now. Emit from a real thread in the test. If nobody holds the plain
object, its slot is silently never called (`DelayText` in `app/volume.py`, the same day).

**Evidence:** 2026-12-22, `app/practice_page.py`, found by the user; `test_a_note_that_arrives_after_the_quiz_hurts_nobody` crashes the old code.

### 4.11 The start hangs, or the window flashes, while pages load

**Looks like:** the start picture stays for ever in one run of several; or the window closes and opens again at the first visit of Tabs.

**Rule:** Wait for a page with `QCoreApplication.processEvents()` and a short sleep, against a deadline of your own:
`processEvents(WaitForMoreEvents, ms)` can sleep on without an event. Create the first `QWebEngineView` before the window is shown: Qt makes a shown
window anew for it.

**Evidence:** `app/main.py` `_wait_for`, `MainWindow.prepare` (2026-12-23): one run hung for 60 s before; 6 of 6 starts in 4.4-4.5 s after.

### 4.12 Times of the sound are 16 ms apart on Windows

**Looks like:** `test_listen.py` or a delay measurement jumps by 15.6 ms, only on Windows.

**Rule:** Time sound with `time.perf_counter()`: `time.monotonic()` advances in steps of 15.6 ms there (Python 3.12). All parts that compare
times must use the same clock (`listen.py`, `music/audio.py`, `app/session.py`, the pages).

**Evidence:** 035b851 (0.16.0) moved `listen.py`, `music/audio.py` and `app/session.py` to `perf_counter()`.

### 4.13 "No pedal found" in a script that borrows something from the tests

**Looks like:** `No pedal found. Connect the powered GP-100 by USB.` although `edit diag` works a second later.

**Rule:** Importing any test module runs `tests/conftest.py`, which replaces `portable._system` by an empty USB list. Put the real one back after the import.

**Evidence:** 2026-12-23, a script that drove the real app and took `SONG` from `test_studio.py`.

### 4.14 The pedal is in `/proc/asound/cards`, but not in `pactl list sinks`

**Looks like:** `pedal_output()` is None, and plugging the cable again does not help.

**Rule:** PipeWire leaves a card out while any program has one of its streams open, and our own `gp100mods.listen` holds the recording. Look with
`cat /proc/asound/OpenGP100/pcm0?/sub0/status` (`owner_pid`). Play through `audio.pedal_device()`, which goes to ALSA directly then. To see what
PipeWire thinks, start one of your own with `configure()` of `hwbench/pwloop.py` and `WIREPLUMBER_DEBUG=4 PIPEWIRE_DEBUG=4`.

**Evidence:** 2026-12-24, PipeWire 1.0.5: `alsa-udev.c: ALSA card 4 unavailable (busy): wait for it`, 0.5 s of silence played directly meanwhile. Once
the pedal was missing with nobody recording, right after an install: why is not known.

### 4.15 A shortcut does nothing in a test, `QShortcut` never fires
* **Looks like:** `QTest.keyClick` with a new key changes nothing, no error, `activatedAmbiguously` is silent too, while clicks work.
* **Rule:** Look at `QApplication.activeModalWidget()` first: with a pedal that has no saved USB mode the page opens `FirstRunDialog`, and a modal
  window stops every shortcut of the page. Close it with `reject()`.
* **Evidence:** `tests/test_beat.py::test_keys`; the same key fired in the `page` fixture of `tests/test_editor_sync.py`.

### 4.16 The app dies with `Segmentation fault` seconds after the start, all tests pass
* **Looks like:** `segfault at 8 ... in libpyside6.abi3.so`; `PySide::getWrapperForQObject` below `sendThroughApplicationEventFilters` in the backtrace.
* **Rule:** Never install a Python event filter on the `QApplication`. It also gets the events of objects the web engine is still constructing. Put it
  on the widgets concerned (`app/tips.py`, `watch`). The tests have no web engine: start the real app several times after such a change.
* **Evidence:** 2026-12-24, real app offscreen while the pages load: 8 of 8 starts died with the filter, 0 of 8 without. 2026-12-28: a test script
  that walks through the app brought its own filter, and the user got a crash window. It looks at `QApplication.activePopupWidget()` from a timer instead.
* **Scripts:** `ulimit -c 0` does not keep that window away (`core_pattern` is a pipe to apport). Run them under `gdb -batch -ex run -ex bt --args ...`:
  it takes the signal first and prints the native stack. End them with `app.exec()`, or `aboutToQuit` never stops the Editor's thread.

### 4.17 A test passes here and fails once on the CI, in a check after `wait_for(lambda: False, qapp, 300)`

* **Looks like:** `test_the_editor_leaves_the_pedal_alone_during_an_update - assert (not True)`, on one of two runs of the same commit.
* **Rule:** a fixed wait does not prove that something else is still going on. Look at both in one place, again and again, until the other thing has
  ended: `if page.busy: seen.append(editor.connected_ok)`. To prove the fix, stall the main thread for a second in a copy of the old and the new test.
* **Evidence:** the fake update ends 0.8 to 1.0 s after recovery starts; with a stall of 1.2 s the old test fails, the new one passes.

### 4.18 A script that shows the app's window wipes the user's own settings

* **Looks like:** nothing at all. The script takes its pictures; afterwards the real app starts with the default theme, no tags, no favorites.
* **Rule:** `app_settings()` is the real registry (Linux: `~/.config`) unless pytest's fixture runs. Before a script outside pytest makes a window or calls
  `clear()`, it calls `conftest.themed_app()` and checks `app_settings().fileName()` against the temp folder. Export the branch first
  (`reg export HKCU\Software\gp100-mods FILE`). There is no undo: Windows keeps no copy.
* **Evidence:** 2026-12-25, a screenshot script with `app_settings().clear()`; since then `themed_app()` sets a folder of its own (`settings_of_their_own`).

### 4.22 All tests pass and the app does not start

* **Looks like:** exit code -1073740791 (0xc0000409) in `Qt6Core.dll`. That is only how it ends; the Python error is in `errors.log` of the user data folder.
* **Rule:** the app makes every page at its start (`MainWindow.prepare`), the tests' window makes none until one is shown. After a change of the pages
  start the app itself once, not only the tests and pictures of some pages.
* **Evidence:** 2026-12-25, a missing import in `app_settings_page.py`; now `test_every_page_can_be_made` and `tests/test_names.py`.

### 4.21 Text looks tall and narrow on Windows, at some sizes only

* **Looks like:** a font without Cyrillic, or a wrong fallback. `QRawFont.supportsCharacter("Ж")` even says False: it wants a number (`0x416`).
* **Rule:** it is hinting. `font.setHintingPreference(PreferNoHinting)`, and again for lists, menus, tables and tooltips (`app.setFont(font, "QMenu")`): Windows
  has a font of its own for them and sets it anew with every stylesheet, so do it after `setStyleSheet`. Tests draw offscreen and do not see it: take
  pictures with `QT_QPA_PLATFORM=windows` and `WA_DontShowOnScreen`.
* **Evidence:** 2026-12-25, `theme._dress`, `test_lists_and_menus_have_the_same_letters_as_the_rest`.

### 4.20 A script that borrows from tests/conftest.py sees no pedal

* **Looks like:** `No pedal found. Connect the powered GP-100 by USB.` from the script, while `python -m gp100mods edit status` answers.
* **Rule:** importing `conftest` replaces `portable._system`, so that tests never touch a real pedal. Keep the old one and put it back after the import;
  take only `settings_of_their_own()` from there.
* **Evidence:** 2026-12-25, the test of *Equal loudness* on the pedal.

### 4.24 "Same failing C tests as before", but a new one is among them

**Looks like:** a comparison of `ctest`'s failures with the known list says equal, the total says one more.

**Rule:** a failed `assert` on Windows is listed as `(Exit code 0xc0000409)`, not `(Failed)`. Take every name after `The following tests FAILED`, and compare
the number of failures too.

And look into the build's log first (`-k 0`): a test that no longer compiles leaves its old program there, which passes.

**Evidence:** 2026-12-27: `patch_chain` had failed in its own new test and was reported as fine; 20 of 243 instead of 19.

### 4.23 A new modulation effect is taken for a slot of the player's own effects

**Looks like:** an effect of `audio/effects/extra` in the Modulation family has no knobs or an empty name in the app, or is asked for as slot 16 and up.

**Rule:** Ask `model.is_user_fx(effect)`, never `index >= USER_FX_FIRST`. The slots are 6:13 to 6:28, our own effects of the family begin at 6:29.

**Evidence:** `editor/model.py` and the places that compared the index themselves, found by the Editor's tests (0.20.0).

### 4.19 The fake pedal takes a command that the real one ignores

* **Looks like:** all tests pass; on the pedal `set_...` changes nothing and a read says `Pedal did not reply`.
* **Rule:** before you use one of Valeton's commands, read `gp100_sysex_live_handle`: for OpenGP100's presets it refuses the effect, preset and control
  domains. Try it on the pedal without saving (set, `read_patch`, `recall`) before you teach it to `tests/fake_og.py`.
* **Evidence:** 0x1009 and 0x100A, the volume range of the expression pedal: 0.19.0 has a command of its own for it (`SET_PEDAL_VOLUME`, protocol 16).

### 4.25 pytest dies before the first test when `PYTHONPATH` holds a folder of scripts

**Looks like:** `INTERNALERROR> FileNotFoundError: [Errno 2] No such file or directory: '-q/apply.py'`, or no output at all with `-n 0`.

**Rule:** Run pytest without `PYTHONPATH`. A scratch folder in it puts your scripts before pytest's and the project's modules of the same name, and a script runs
when it is imported.

**Evidence:** 2026-12-27: `apply.py` in the scratch folder; without the variable the same tests passed.

### 4.26 The pedal takes a new setting, the backup does not

**Looks like:** `Operation stopped. Invalid tuner settings` (or another `Invalid ...`) from `gp100mods pedal --backup`, all tests pass.

**Rule:** When a stored setting gets a new value, widen its check in `sources/tools/user_data_v1.py` too, and use the new value in `tests/test_long_chain.py`. Take a backup of a pedal that
has it set.

**Evidence:** 2026-12-28, the tuner's third view: `settings_record.c` knew it, the backup allowed 0 and 1 only.

### 4.27 A script that borrows a helper from the tests never finds the pedal

**Looks like:** an `EditorPage` in a script of your own stays offline for a minute, while `python -m gp100mods edit status` answers at once.

**Rule:** Do not import from `tests/` in a script that needs the real pedal: `test_editor_gui.py` brings `conftest.py` and its guards along. Copy the five lines of `wait_for` instead.

**Evidence:** 2026-12-28, the window for ready-made cabinets on the pedal: 60 s offline with `from test_editor_gui import wait_for`, connected in 0.4 s without it.

### 4.28 A dialog of wrapped texts and a list prints one over the other

**Looks like:** the status line lies on the last rows of the list, in one language or font only; no test fails.

**Rule:** `setMinimumWidth` is not enough when labels wrap: set `setMinimumSize(width, layout.heightForWidth(width))` after everything is in the layout, as `computer_sound.py` does. Look at a
picture of the window in both languages.

**Evidence:** 2026-12-28, `ready_cabs.py` in Russian on Linux: 558 pixels high, 590 needed.

### 4.29 The test run dies in `paintEvent` or `QWidget.__init__` of a window that has no fault

**Looks like:** `Fatal Python error: Segmentation fault` at a `qWait` or in a constructor, only after certain other tests; or one window is simply not drawn.

**Rule:** Give every one-shot timer its owner: `QTimer.singleShot(ms, self, call)`. Without one the call still comes when the widget is deleted; PySide 6.12.1 leaves
that error pending, skips the next Python override and takes a reference too many from it, until the function is freed. `tests/test_late_timers.py` looks for such timers.

**Evidence:** 2026-12-29, PR #15: `EditorPage._remember_preset` killed `test_clip.py` on both systems. Twenty lines show it: 23 references before, 22 after, 0 paints.

### 4.30 An output of the computer is called `(null)`

**Looks like:** *System default: (null)* in the sound panel on Linux, though `pactl list sinks` shows every name.

**Rule:** Take what people read from the text of `LC_ALL=C pactl list sinks`, not from `pactl -f json`: that one refuses every letter that is not ASCII and writes
`(null)` instead. A Ukrainian or Russian desktop has such letters in every description. `node.name` is ASCII, there JSON is fine.

**Evidence:** 2026-12-29, `music/audio.py outputs()`; "Invalid non-ASCII character" on stderr, which nobody sees.

### 4.31 Neither *Close* nor the window's X closes a dialog

**Looks like:** nothing happens and nothing is printed, though the button's slot runs.

**Rule:** `QDialog.closeEvent` calls `reject()`. If ours calls `close()`, that runs into the close under way and does nothing, and Qt takes the event back. In such a
dialog `closeEvent` ends with `e.accept()`, without `super()`. A test waits for `destroyed`; calling `close()` and going on proves nothing.

**Evidence:** 2026-12-29, `clip_dialog.py`: the window of 0.21.0.1 could not be closed at all, with 18 green tests.

### 4.32 The packaged app dies on some players' PCs only, in a native library

**Looks like:** `OSError: [WinError -1073741795] Windows Error 0xc000001d` (illegal instruction) in a report; our tests and the self-test on GitHub pass.

**Rule:** Give `zig cc` a processor: `-mcpu=baseline`. Without it (and without `-target`) it builds for the one it runs on, and GitHub's has AVX-512. The
self-test runs on that same machine and cannot see it: look for `%zmm`, `%k1` in the disassembly of the DLL from the release.

**Evidence:** issue #18, `gp100fxb.dll` of 0.22.1: 459 lines with mask registers, none with `baseline`; `fxbuilder/audition.py build()`.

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

### 5.4 A merge with the author's `main` takes our own fixes back

**Looks like:** no conflict and nothing red, but a mask of 32 slots is `uint8_t` again, a list ends at 99 presets, a faster `memmove` is gone.

**Rule:** He takes our PRs and changes them, and git then keeps his newer line. After a merge read `git diff <our last tag> HEAD` for every file
that existed before (`--diff-filter=MD`), the removed lines first, and bring back by hand what was ours for a reason. Run emubench against our last tag.

**Evidence:** merge of his 0.6.0 (2026-12-24): eleven places, among them `s_gateLeaving`, the looper's preset knob, `octb.c`, the pool of 14 MB.

### 5.5 A new kit file never reaches a commit

**Looks like:** `git status` is clean although you added a file under `.agent-kit/`; `git add` says
`The following paths are ignored by one of your .gitignore files`.

**Rule:** Run `.agent-kit/install.sh`: it takes the kit's old lines out of `.git/info/exclude`. Clones set up before the kit
moved into `main` exclude `/.agent-kit/`, `/AGENTS.md` and `/CLAUDE.md`, and all worktrees share that file.

**Evidence:** `AGENTS.md` was missing from ee904a9 (branch `agent-kit`, 2026-12-21) for that reason.

### 5.6 The click on "Create pull request" does nothing

**Looks like:** on GitHub's compare page a click on the "Create pull request" element (found by text) leaves the page
as it is; the visible green button says "Draft pull request".

**Rule:** The split button remembers the last choice. The element with that text is a hidden menu item (zero size):
open the arrow next to the green button, pick the type, check the button's label in a screenshot, then click it.
Check the "Pull requests" counter before trying again, so no second PR is opened.

**Evidence:** PR #9 (2026-12-21): the first click hit the hidden item; #8 had been opened as a draft.

### 5.7 `gh` changes a PR to the author, or pushes a workflow file

**Looks like:** `gh pr edit` ends with `Projects (classic) is being deprecated` and the PR text stays as it was; a push is refused with
`refusing to allow an OAuth App to create or update workflow`.

**Rule:** Change a PR's text with `gh api -X PATCH repos/OWNER/REPO/pulls/N -F body=@file`. A branch from `upstream/main` carries his workflow
files, so the login needs `gh auth refresh -h github.com -s workflow` (the human runs it).

**Evidence:** PRs #10 to #21 (2026-12-23).

### 5.8 A merge with the author's `dev` deletes the agent kit

**Looks like:** `Automatic merge went well`, no conflict, and `.agent-kit/`, `AGENTS.md`, `TODO.md`, `docs/memory.md` are gone, the version is 0.6.0 again.

**Rule:** Merge with `--no-ff --no-commit` and look at `git diff --cached --stat --diff-filter=DR HEAD` before the commit. He takes our work without those
files, so his deletion wins wherever we did not touch the file since; a plain `git merge` may even fast-forward. Bring them back with
`git checkout origin/main -- <paths>` (the list: AGENTS.md, *Between the fork and the author*).

**Evidence:** `ca92299`, `4cebb81` in his `dev` (2026-12-24): 52 of our files deleted, our `main` was their ancestor.

### 5.9 After a merge with the author every pedal setting is shifted by a few places, or the settings are gone after the update

**Looks like:** All tests of the merged tree pass; with a pedal of an earlier release the app shows the count-in in the row of another setting, or
the new firmware starts with default settings.

**Cause.** Both sides put new settings into the same places: `SETTING_*` of the live edit and the stored record of `settings_store.c` (his code
ignored our record of 247 bytes, 0.19.0 to 0.21.0). The protocol number was the same too (15 to 20).

**Rule.** After a merge compare both enums and every record length with the *released* firmware of both sides (`git show v0.21.0:...`), not only with
each other. The new firmware gets a number neither side has used; the app keeps one order for each (`editor/model.py`, `_settings_order()`), the
firmware reads each old record (`SETTINGS_FORK_TUNER_BYTES`). Evidence: merge 77a28647; `test_firmware_that_counts_the_settings_in_another_order`.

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
6. Commit it as `Kit: ...`, apart from the change it came from.
