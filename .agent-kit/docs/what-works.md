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

What the numbers mean: warm starts 240 blocks (0.35 s) after the knobs jump back to their defaults. It was 32 until
2026-12-21, so older results time slow glides as "warm" (Bass Pre +59 %); hash and glide_max compare across both. A full bench measures cabinet 0, which keeps 15 of 16 partitions; name a longer IR for the
cabinet's charge: `--only 4:2` (cold 13.64 units against 13.04).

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

### 1.7 Measure the sound of every effect in two minutes

**Use when:** a change may alter the sound (a filter, smoothing, a new algorithm), or you look for aliasing, zipper
noise, denormals, unstable tails or level jumps.

**Do:** `render.py build NAME --worktree`, then `tools/render/dsplab.py NAME --all --vs base` (or `F:A ...`,
`--set 0=99`, `--wav`): THD and alias on stepped sines, zip (a knob's integer-step sweep minus the same sweep in tiny
steps), silence and -60/-80 dBFS behaviour, impulse tail, level. Results `$GP100_DEPS/render/NAME/dsplab.json`.

**Evidence:** `$GP100_DEPS/audit/baseline/dsplab-base.txt`: found Plate/Spring returning ERROR at Decay/Tone 100
and Flagman's unsmoothed Gain (zip -30 dB vs PRES -61 dB); pr89 vs base: only Pitch moved, as expected.
Zip is not valid for an LFO Rate or a delay Time knob: the stepped and the fine sweep drift apart in phase (or in
Doppler); compare the spectrum above 3 kHz instead (`audit/phase1/mod.md`, `reverb.md`).

### 1.8 Prove bit-exactness on paths that 12 blocks never reach

**Use when:** the change touches bypass, trail, tails, glides or anything that only happens after many blocks.

**Do:** link your own emulator driver against the core library (like `tools/emubench/driver.c`) and hash the output of
one algorithm over hundreds of blocks with bypass and knob changes, before and after.

**Evidence:** `$GP100_DEPS/audit/phase1/reverb/emu/rv_hash.py` (400 blocks with bypass and trail) and
`audit/phase1/mod/cycle.c` (300 pluck + 400 glide blocks): both proved changes that emubench's 12 blocks could not reach.
For a new glide, hold the knobs: `audit/phase3/mod/longhash.py A B F:A --hold` (1,200 blocks) must be identical, so that
emubench's "differs" means only the knob moves at blocks 4 and 8.

### 1.9 Judge a rounding-level change against double precision

**Use when:** an optimization changes only rounding, and old against new shows a difference you cannot place.

**Do:** run the same filter in float64 (numpy) and compare both builds with that, not only with each other. If both are
equally far from the ideal, the change is acceptable.

**Evidence:** Global EQ (`$GP100_DEPS/audit/phase3/nreq/geqref.py`): old against new -66 dB, but -70.2 and -68.5 dB from the ideal.

### 1.10 Let someone else review a branch that passes all its tests

**Use when:** a branch changes sound or timing and its author's tests are green.

**Do:** give a fresh agent the commits, not your conclusions, and ask for states the author did not test: switch on and off
quickly, knobs moved while off, preset loads, stereo to mono, two branches merged. Ask for a measured before/after.

**Evidence:** `$GP100_DEPS/audit/phase3/review-engine.md`, `review-dsp.md`: eight confirmed bugs in ten branches with green tests.

### 1.11 Tell a factory quirk from our bug

**Use when:** a curve has a jump or an odd constant, and you do not know if the original firmware has it too.

**Do:** search the official V2.1 file for the float constants as little-endian words (1.275 = `3333a33f`), then disassemble
around the hit with `objdump -D -b binary -marm -Mforce-thumb`; the constants sit a few hundred bytes after the code.
Read only: nothing from that file goes into a commit.

**Evidence:** Z38 CL's jump at 1.275 is Valeton's (offset 0x81961); f6ddfff keeps the level and removes only the jump.

### 1.12 Measure and compare the pedal's screens without the pedal

**Use when:** you change drawing, a screen or the main loop's redraws.

**Do:** `$GP100_DEPS/audit/ui-speed/`: `stage.py NAME [REF]` builds the core for Arm and the host, `run.sh NAME` the walk
(`uidrive.c`: real button and knob events). `uirun.py builds/NAME/ui.elf` prints instructions of event, drawing and flush per
step, and the panel bus time; `uifuzz 60000 LOG` writes a hash of the picture after each of 60,000 random events: `cmp` two logs.

**Evidence:** 2026-12-22: 83 % of the drawing was `fill_rect` and `memcmp`, not text or pictures; a fifth of the
instructions was left after a804e06, with 60,000 of 60,000 pictures identical.

### 1.13 Score a pitch effect on chords, not only on single notes

**Use when:** a shifter, harmonizer or detune sounds rough on power chords, while `pitchlab.py` (sine, plucks) shows nothing.

**Do:** `$GP100_DEPS/audit/pitch-chords/t10.py -7 12`: strings made of partials, once shifted by the C code and once computed at
the shifted pitch. It prints the energy beside the partials, the same after a high-gain stage, the spectrogram error, and the delay of
an attack. `t7.py` searches every lag of the full signal: the limit of the method, so you know when to stop tuning.

**Evidence:** 2026-12-22, -7: single notes -26 dB, power chords -7: the search ended below the chord's common period (1070 samples).

### 1.14 Tune a gate or an envelope with a sweep over low strings

**Use when:** you choose a detector window, a hold or a release. **Do:** compile the one C file as a shared library, call it from numpy with made-up strings,
and count how often the gain turns round in a dying note, for every note from B0 up and for pure tones as well. One guitar note hides the fault:
a window of 9 ms was clean on six strings and with overtones, and fluttered on a pure 37 to 55 Hz tone; 15 ms is clean everywhere.
**Evidence:** `tests/audio/effects/dynamics/test_noise_gate.c`, `test_a_dying_note_closes_it_once`; the shorter window fails there.
The same for a compressor: the THD of a steady 41 Hz tone shows whether the gain follows the wave (2.2 % before, 0.00 after; at 1 kHz both look clean).

### 1.15 Find what is wrong with an amp or a drive: play it softly

**Use when:** a clipping effect "sounds harsh" or a clean amp "is not clean".

**Do:** measure distortion at -70 to -10 dBFS, not at one level. If it falls slower than 20 dB per 20 dB, the curve has a corner at zero (halves with different
slopes, or `1 - exp(-|x|)`). For aliasing use a double stop on high notes and count the energy beside all legal partials. Shared cures: `audio/dsp/clip_stage.c`
(high gain; `effects/amp/fine_clip_stage.c` where a second stage follows), `effects/amp/clean_stage_internal.h` (clean), `dsp/antialias_internal.h` (drives), and
`effects/amp/precise_tone.c` when the residue is rumble below 250 Hz: a tone stack with poles at 5 to 30 Hz needs double. Interpolation or the mean of the curve alone gave 2 dB, both together 15 to 30.

**Evidence:** 2026-12-24, 37 amps and 9 drives; `$GP100_DEPS/audit/sound17/*/REPORT.md`.

### 1.16 Choose reverb line lengths by search, on numbers

**Do:** compile only the reverb's two files with other profiles against the host library (0.3 s each), and score ringing, echo density, decay time and the wobble of a
held note at Decay 30 to 90. A denser network rang *more* on short tails (Room at Decay 50: 13.8 -> 19.2 dB); 130 random sets of primes gave 15.5 at the old decay time.

**Evidence:** `room_reverb.c`, `spring_reverb.c`, 2026-12-24; the measures are in `$GP100_DEPS/audit/sound17/space/lab.py`.

### 1.17 Sweep all effects for faults before trusting that they were "looked at"

**Do:** build a render, then `$GP100_DEPS/audit/sound17/tools18/sweep.py BUILD [FAMILIES]` (8 s for all): level against bypass, noise in silence, DC, tails that do not
end, aliasing, dirt on quiet notes, dead or silent parts of every knob, peaks. `amps.py`, `mod.py` (LFO rate, delay time, feedback), `all.py` (drives) go deeper.
Pitch effects, wahs and the ring modulator show "ALIAS": they make new tones on purpose. Then change the effect's line in `docs/effects-review.json`.

**Evidence:** 2026-12-24: after five agents had been through the effects it still found the Supro's rumble, aliasing at high Gain in 14 clean amps, a dead fifth of the Grind.

### 1.20 Try a change of sound on real chains before you make a rule of it

**Use when:** a rule says "this knob never helps" or "always changes the sound", for a whole kind of effects.

**Do:** run the chain through `libgp100_core.a` (levels.c shows how to set up an effect; call them one after the other), once as it is and once changed,
and compare `riff.loudness` and `riff.difference`. All 46 amplifiers with a compressor and a drive before them take 10 s.

**Evidence:** 2026-12-25: the rule "nothing before an amplifier" was right for 25 amplifiers (< 0.5 dB) and gave away 2 to 19 dB on 15 others.

### 1.19 Ask every effect which knob changes only the volume, and whether it hears loud and soft alike

**Use when:** something shall change a preset's loudness but not its sound, or you add or change a volume knob or a clipping stage.

**Do:** `python .agent-kit/tools/render/levels.py BUILD_DIR [--write]` runs a riff through each effect with every knob at its ends, takes the best factor
away and looks at what is left (dB). It writes `data/volume_knobs.json`, the table of *Equal loudness*. Names lie: "Master" of 10 amps drives the power stage.

**Evidence:** 2026-12-25: 67 knobs leave less than -50 dB; on the pedal three presets 16.9 dB apart came within 0.0 dB.

### 1.18 Find effects that push themselves out of the I-cache, before you flash

**Use when:** any firmware build that will be released, also when the effects' own code did not change.

**Do:** `python3 .agent-kit/tools/icache.py BUILD_DIR`. It counts the cache lines that the functions of one effect cannot keep together (32 KB, 2
ways). Up to 3 is normal; from about 10 on measure that effect with `hwtest.py`. Cure: code that several effects run for every sample belongs into the
ITCM (`linker/gp100_flexspi.ld`), not a lucky order of the files.

**Evidence:** JMP50 Jumped, machine code identical to the byte: 0 lines, 12.2 units; 17 lines, 22.5 units; shared stages in the ITCM: 11.8. The emulator
said +1 % (`hw/bench/r018.json`, `sizetry.json`, `sizetry2.json`).

### 1.21 Prove that the player can remove any effect

An update file can lack effects (`effect_choice.py`; the map comes from `sources/tools/effect_map.py`, which reads the linker's map). Whether the map is right:
`.agent-kit/tools/emubench/alone.py` removes all effects but one, overwrites their code, runs the one in the emulator and compares its hash with the full
build, for every effect (161 in about a minute). A byte that the map gives to the wrong effect shows as a crash or another hash. On the pedal:
`hwbench/livecheck.py LEFT_OUT...` after installing a reduced file.

### 1.22 Say by how much a new knob makes a sound more flexible

**Use when:** knobs are added to a sound that already is right, so there is no error to measure.

**Do:** take each of the 40 cabinets as a target and see how near the other 39 come (rms over thirds, level removed), first as they are, then with the best
setting of the new knobs. Filters add up in dB, so one curve per knob position is enough: 3,168 settings x 39 x 40 in seconds.

**Evidence:** 0.20.0: 2.14 dB by choosing, 1.63 with the filters, 1.62 with a second cabinet, 1.36 with both; the worst tenth 3.53 -> 2.13.

### 1.27 Ask how far two real recordings are apart before you judge a model of the thing

**Use when:** something is modelled on a real device and the error against one recording looks large.
**Do:** compare the recordings of the same kind with each other first; that spread is the floor. Leave the checked one out of every fit, and compare with the plain average as well.
**Evidence:** 2026-12-28, `.agent-kit/tools/cabmodel/cabmodel.py`: the model is 2.8 dB (thirds, rms) from a built-in 4x12 it did not see, four recordings of "4x12, Vintage 30" are 2.95 dB
from each other, the average 4x12 2.3. So the names say "of this kind", not "this cabinet". A maker's curve tells Celestion from Jensen, not a Greenback from a Vintage 30.
The same comparison found two pairs in Valeton's bank that are one recording: 4:12 = 4:18 (every sample), 4:25 = 4:27 (0.1 dB).

### 1.24 Find the clicks of every knob, switch and tempo by script

**Use when:** you touch a knob's smoothing, Trail or on/off of a block, or a user says "it clicks".

**Do:** `.agent-kit/tools/render/clicklab.py build NAME --worktree`, then `scan NAME 6 7 8 fx --json OUT` (a minute per family), `vs OLD NEW`; `same NAME OLD`
proves nothing changes while no knob turns, `long NAME` looks at ring wraps and dying tails. It counts what an event adds above 5 kHz. Time jumps of a delay
over seconds are read at 40 times the speed and are listed though they are no steps: look at moves of 20 %.

**Evidence:** branch `clicks-time`: 4,098 cases, 354 listed before, 150 after, of which 53 are Time and Bits; `same`: 788 settings, 0 differ.

### 1.25 Find every click of every knob and switch in a minute

**Use when:** a knob, a switch or on/off may click, or a change glides something that jumped.

**Do:** `render.py build NAME --worktree`, then `.agent-kit/tools/render/clicks.py $GP100_DEPS/render/NAME/host-build OUT.txt --flash $GP100_DEPS/synth_flash.bin
--vs BEFORE.txt`. It takes the largest second difference within 80 ms of the event against the steady sound; read dB and dBFS together. Then prove that
nothing changed at rest: emubench turns its knobs at blocks 4 and 8 and `--cabinets` switches off and on, so their hashes differ rightly. Copy the driver, keep
the knobs still, compare several random knob sets.

**Evidence:** 105,364 events; amp Bright 98 dB over the steady sound at 0 dBFS, Key Harmony +560 dBFS; 161 algorithms x 3 knob sets identical afterwards.

## 2. The pedal

### 1.23 Run a job of the main loop on the computer at the pedal's pace

**Use when:** code is spread over passes of the main loop (the tuner's looks) and works on the computer, but the pedal leaves some answers out.

**Do:** call its step only every fourth block (5.8 ms, what `strumtest.py` measured) instead of every block, and play the sounds in one row as the
pedal gets them. Then the computer fails on the same ones, and a fix can be tried in seconds.

**Evidence:** 0.21.0, tuner for all strings: strums 1 and 9 of 13 without an answer on the pedal and, at its pace, here; at full pace none.

### 1.26 Find clicks around the chain (tuner, looper, drums, EQ, routing) on the computer

**Use when** something switches or moves outside the effects, or you touch `audio_binding.c`.
**Do:** `tests/audio/engine/binding_rig.h` runs the pedal's whole audio callback on the computer, with drums of its own: `rig_start()`, `rig_set()` + `rig_sync()`,
`rig_block()`. Look at the largest second difference after the event against that of steady playing, with a **low sine (82 Hz)** and at several moments; a chord
hides a step 40 dB better. Add the event with its limit to `test_audio_binding.c`; `SHOW=1 gp100_audio_binding_test` prints all of them. For "nothing changes at
rest" compare a hash of the output with one built from the old sources, and give the guitar silence while the input gain rises, or the filters' last bits differ.
**Evidence:** 2026-12-28, branch `clicks-engine`: steps of -3 to -26 dBFS at some 25 events nobody had listed, gone; 13 steady cases bit-identical.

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

### 2.3 Measure what the engine costs with an empty chain

**Use when:** a change touches the engine or features outside the effects (pre/post filters, drums, looper, Global EQ,
limiter, USB): hwbench measures only the effects.

**Do:** `GP100_REPO=<tree> python .agent-kit/tools/hwbench/acceptance.py base --seconds 20 --json OUT`. It
loads an empty chain into the working copy, reads `cpu_last` from diagnostics and recalls the preset (nothing saved;
refuses when the preset has unsaved edits). `chain` and `features` test the limit and each feature.

**Evidence:** `$GP100_DEPS/audit/phase1/base-pr89-again.json` (9.3 %, peak 15 %) vs `base-system-x5.json` (5.9 %);
`accept-pr89.json`: `chain` on pr89 FAILS (charge 76, need 97.8: 5891 late blocks in 75 s, peak 104.8 %).

### 2.4 Time the way computer -> pedal -> computer

**Use when:** a change touches USB audio, or someone asks about the delay or crackle of the pedal as a sound card.

**Do:** install any bench build (`hwtest.py NAME --ref REF --only 4:2`), then `usbloop.py --period 128 --seconds 40`. The
pedal sends back what it gets; the tool times noise bursts (no cable, no ears) and checks them bit for bit. `--cycles 60`
opens and closes the streams in every combination. Compare two builds with the same period and the same priority.

**Evidence:** 2026-12-22: 0.6.0 15.3-16.3 ms, 23 % of the bursts exact; 0.7.0 5.7-6.0 ms, 100 % exact (128 x 2). `--dry` times the way of the
dry guitar, which leaves before the effects run: 3.6-4.0 ms.

These figures are without the program's own buffer (128 x 2 adds 5.8 ms): say so when you quote them. `pwloop.py` times the whole
way through PipeWire, in an instance of its own, so the user's sound goes on: 15-21 ms as it comes, 10-15 ms and bit for bit with
the settings of `docs/usb-audio.md`.

With both directions open a smaller recording buffer shows in the result only if the stream *starts* with it: the round trip is counted in
frames and fixed at the start. For recording alone read `ring_in` and `target` instead (2026-12-23: 111 -> 70 frames, same round trip).

### 2.5 Find the blocks that come late when something is switched

**Use when:** `acceptance.py` counts late blocks only in its `toggles` or `knobs` phase, and the chain is under the limit.

**Do:** switch one block of the chain at a time (off and on at once, 20 times) and read `late_tx_blocks` and the peak after
each; do not guess from the charges.

**Evidence:** a chain with a new cabinet memory failed; the culprit was Shimmer (31 of 42 late blocks): a reverb switched on
again cleared the rest of its memory in one block. Fixed in 0200c4f.

### 2.6 Test the tuner on the pedal without touching a string

**Use when:** a change touches `tuner/`, the main loop or the drawing of the screen.

**Do:** install a bench build (`hwtest.py NAME --worktree --only 0:0`), then `tunertest.py`. It opens the tuner by MIDI, plays
plucked strings from B0 to E6 over USB instead of the guitar, and reads what the screen shows, with the pedal's own clock.
Change the detector first on the host (`tests/tuner/test_tuner_pitch.c`): an attack, a weak fundamental, hum and a fading note
show there in a second. Made-up strings are not real ones: ask the human to try the guitar before a release.

**Evidence:** 2026-12-22: the host said 37 ms to the first answer, the pedal 75. The rest was the redraw (33 ms for a whole
frame on the panel bus), which no host test sees; sending only the changed strips made it 33-56 ms.

### 2.7 Look for a pin nobody documented

**Use when:** a feature would need to know something about the hardware (a plugged jack, a switch).

**Do:** `pins.py --pull-up` leads through three rounds of plugging and says which pins followed every one, `--self-test` proves its reasoning without a
pedal. The pull-ups (100 kOhm, only while it reads) matter: unused pads only have a keeper, so a bare contact to ground would move them once and
never back. It cannot see the pads of the screen, the SDRAM and the flash. Not tried with a jack yet: the headphone socket may have no switch at all.

### 2.8 Turn a fault of one start in many into a rate

**Use when:** the pedal fails once and works after a restart.

**Do:** read `edit diag` before anything restarts it; `peripheral_errors` names the step (`board/peripherals.h`). Then count in a
bench build instead of restarting: every return value of the suspect call since boot, and the old and the new way a million
times in one build, with the sound running (`panelstress.py`, `hw_bench.c`).

**Evidence:** two refused transfers in a start that looked fine, 0.09 % under load, 0 after the change.

### 2.9 Measure NAM on the pedal

**Use when:** you changed the NAM kernel, its rate or its memory; hwbench leaves NAM out because it needs a capture.

**Do:** `$GP100_DEPS/audit/nam48/pedal/namhw.py` (needs `PYTHONPATH`): it puts a real capture into slot 10, NAM into the empty preset 51
unsaved, turns knobs, fills the chain, adds USB audio with `usbloop.py`, reads `nam_peak`, and takes the capture away again. A unit is
10,000 cycles, a block 87.07 units. Measure before you raise the charge.

**Evidence:** 2026-12-22, 48 kHz: 39 units estimated from the emulator's instructions; measured 33.5, with USB audio 36.1: charged 37.
`stress.py 65 usb` beside it plays random full chains; it found the one late block that 35 allowed.

### 2.10 Test the pedal and the firmware build on Windows

**Use when:** a change touches USB, `wasapi.py` or MIDI, or you build firmware on Windows.

**Do:** `midiload.py both 180` asks over MIDI while streams come and go. To hear what a program plays without ears, record the output itself:
`audio.Recorder(..., device="monitor:pedal")` (WASAPI loopback; `monitor:default` for the system's). Before you trust a build made there, build the
last release from `git archive` and compare its `.sec0` with the bundled one: they must be identical. `hwtest.py` and `emubench.py` need `rsync` and do
not run there: build both versions and compare the `.obj` files without debug data (`objcopy -g`); no difference below `audio/` = bit-exact. The C host
tests and `libgp100_core.a` build with zig as the compiler (`pip install ziglang`, a `.cmd` with `python-zig cc %*`): 223 of 242 pass, the same 19 fail
without your change.

**Evidence:** 2026-12-23: 0.15.0 built on Windows 11 was byte for byte the bundled file; then only 41 of 2,333 functions differed, all of them USB.

### 2.11 Hear on Windows what a knob or the expression pedal does

**Use when:** a change moves something that `READ_PATCH` does not show: the expression pedal moves the sound only, never the record.

**Do:** `Client.set_input(True)`, a sine through `wasapi.Pcm("pedal", 0)`, the level of `wasapi.Pcm("pedal", 1)`. Repeat `set_input(True)` every few seconds: after ten the
pedal goes back to the guitar and the level falls to -100 dB. After a `write` that returns False call `begin` again. For the pedal: link the knobs, CC 13 = 127
(a new link starts in volume mode), then CC 11. First record the level with nothing changing.
Send the position again every 20 ms while you measure: the GP-100's own built-in expression pedal takes the knobs back to where it stands, after 0.1 to 1 s.

**Evidence:** 2026-12-27: three level knobs alone -4.3, -3.0, -1.9 dB, together -9.3; the first two attempts had shown -193 dB and nonsense for these reasons.

### 2.12 Count cycles of a small loop on the pedal, not instructions

**Use when:** you changed a block of the effect builder, or judge a loop by emubench's instructions.

**Do:** `fxcost.py shaper:curve=3 ...` loads the block alone and reads the pedal's own meter, beside its charge in `blocks.json`. A `clampf()` made of
compares costs little in instructions and much in time (the FPU's flags have to reach the processor, then a branch): `fminf`/`fmaxf` are one instruction each.

**Evidence:** 0.21.0, SHAPER with a drawn curve: 11,225 instructions = 26,100 cycles; with `fminf`/`fmaxf` 11,662 instructions = 15,700 cycles, the same sound.

### 2.13 Try a PipeWire or WirePlumber setting without touching the user's sound

**Use when:** a rule for the sound system has to be proven, and music plays on this computer.

**Do:** start `pipewire`, `wireplumber` and `pipewire-pulse` under `dbus-run-session` with `XDG_RUNTIME_DIR`, `XDG_CONFIG_HOME`, `XDG_STATE_HOME` and `PULSE_SERVER` of their own, on a sound card
nobody uses (the pedal). Set `clock.quantum` 1024 and `clock.max-quantum` 2048 there with `pw-metadata`, play silence with `paplay`, read `pactl list sinks`.

**Evidence:** 2026-12-28, `short_output.py`: headroom 512 without the rule, 32 with it.

### 2.14 How long the sound is gone at a preset change

**Use when:** you touch the preset change, NAM's start, a cabinet's loading or the settings journal.
**Do:** `.venv/bin/python .agent-kit/tools/hwbench/presetgap.py` (30 s, any firmware), `--series` for 40 changes with the main loop's longest pass. A pass above 50 ms is a
flash erase with interrupts off. Which stage takes the time: stamps of `DWT->CYCCNT` in a throwaway build (branch `preset-gap`).
**It does not hear** the DAC's mute for flash writes nor blocks that were never made: the recording is taken before them. Look at `late_tx_blocks` and the longest pass too.
**Evidence:** 2026-12-28: repeats within 1 ms in 12 changes; NAM's own mute of 46 ms and a journal write in every change, both unknown before, came out of it in an hour.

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
../../../src/gp100mods/data/opengp100_params.json`, then `pytest -q tests/test_power_groups.py`. For charges alone:
`.venv/bin/python .agent-kit/tools/charges.py <worktree> 8:0=5 8:9=6 ...` changes `patch_chain.c`, `presets.py` and the JSON
together and aborts when the JSON changes anything but "cost".

**Evidence:** 39d43fd (the preset converter reads charges from this file).

### 3.3 Catch a crash that comes once in twenty runs

**Use when:** pytest or the app dies with a signal and a second run passes.

**Do:** no debugger, it changes the timing. `ulimit -c unlimited`, then six copies of the tree at once until one dies (Ubuntu puts
the dump into `/var/lib/apport/coredump`, 1.4 GB: empty it afterwards), then
`gdb -batch -ex "bt 40" /usr/bin/python3.12 <dump>`. Then force the condition the stack names, and show that it dies every time
before the fix and never after it; for the cycle collector: `-p gc_in_worker` (`.agent-kit/tools/gc_in_worker.py`).

Whether it comes depends on the number of allocations: 0 of 35 runs of the old code do not acquit it. Look at all threads of the dump.

**Evidence:** 18 runs under gdb showed nothing, the 9th run with dumps did; 6aeb8ad. 2026-12-23: 97 under gdb nothing, 4 of 19 with dumps.

### 3.4 Test a program that plays sound without touching the user's sound

**Do:** Start a PipeWire and a WirePlumber of your own (`configure()` in `hwbench/pwloop.py` makes the copies; switch the ALSA monitor
off in `90-enable-all.lua`) with two `support.null-audio-sink` nodes in `pipewire.conf`, "guitar" and "phones". Play noise bursts on a tone
into "guitar", run the program from `pipewire:NODE=guitar` to `pipewire:NODE=phones` (`stream.capture.sink = true` in `PIPEWIRE_ALSA`),
record both monitors with one `pw-cat -r --channels 4`: the bursts give the delay, the tone between them shows every click.

**Evidence:** `listen.py`, 2026-12-22: 8.0 ms, 0 clicks in 20 s, and the garbage of recurring-mistakes §4.7. On the user's own
headset at `--volume 0` afterwards: 22 ms, 0 gaps in 30 s.

### 3.5 Prove the marking of a performance without a guitar

**Use when:** you change `music/score.py`, `music/audio.py` or the tab player.

**Do:** `tests/test_music_score.py` plays computed strings with known mistakes. For the whole way, let the tab player play into a silent output of
your own (`pactl load-module module-null-sink sink_name=NAME`, `PULSE_SINK=NAME`), record it with
`PIPEWIRE_ALSA='{ target.object = "NAME" stream.capture.sink = true }'` and mark that: it must get 100 %. Unload the module in a `finally`.

**Evidence:** 2026-12-22: 31 of 31 notes right at 100 % and at 60 % speed, attacks within 9 ms, common delay 38 ms.

### 3.6 Measure the sound of the tabs in the app itself, not only beside it

**Use when:** `data/alphatab/band.js`, the sound font or the volume of the tabs changes.

**Do:** `node tests/band_check.js song.atex` renders with alphaTab's synthesizer in a second. Then play in the real page into a null sink and record its
monitor (`parec`): bands, left/right correlation, holes. Both must agree.

**Evidence:** 2026-12-23: the offline render was right, the app played the old sound: the web engine runs at 48000 Hz and the code only took 44100. For the balance compare
third-octave levels with openly licensed recordings of the style (archive.org, netlabels): it showed guitars 16 dB over the bass at once. A sample file
that loads as nothing: alphaTab does not skip the padding byte of an odd chunk.

### 3.7 Marking complaints: play the player's own song through their own preset, on the computer

"It marks me wrong" has three suspects: delay, notes, sound. Take the song's targets (alphaTab in node, `page.js` `targets()`), play them with the
clean strings of `band.sf3`, send that through the preset with `render.py run`, and give both sounds to `score.mark`, with known mistakes in one take.
**Evidence**: 1c617dc. The history said timing 98%, so not the delay; dry 576 of 576 right, behind the high-gain chain 96. Check wrong strokes too: a
marker that accepts everything also gives 576. Track numbers count from 0 in alphaTab: the first "bass" measured was a guitar.

### 3.8 Prove that a sound starts, stops or changes without a click

**Use when:** something plays, records, or changes the volume of what plays.

**Do:** play a low sine (82.4 Hz, .5) through it with a fake `Pcm` that keeps what is written, and take the largest step between two samples around the
event: the sine's own is .0059, a click is .1 and more. A plucked string hides steps up to .17, an ocarina (`\instrument 79`) shows those of the tabs.
`GP100_ONLY_MEASURE=1 pytest -n 0 -s tests/test_clicks.py` prints the numbers without judging: run it on the old tree too. `node tests/clicks_check.js DIR`
does it for the tabs.

**Evidence:** 2026-12-28: stop .139 -> .0059, volume .426 -> .0059, tabs muted .195 -> .0028; 17 of the first 20 tests fail on the old code.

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

### 4.3 Many PRs at once: one worktree each, then all of them merged (since 2026-12-25 PRs go to his `dev`: AGENTS.md)

Whole effect families can be taken from our `main` while he has not touched their directory; shared files (`effect_processor.c`,
`effect_parameter_rules.c`, `core.cmake`, `patch_chain.c`) only hunk by hunk, or his code gets lost. Then merge all branches into a throwaway
one from `upstream/main` and run host tests, pytest, a firmware build and emubench on it: that shows what no single branch does.
A branch that needs another one merges it (no cherry-picked copies: they conflict later); README rows go into the last PR. The merge found what no branch
had: a test that broke with the new effect names, and 15 KB too much in DTCM once the first cabinet is there.
**Evidence:** 25 branches (PRs #10 to #34) merged without a conflict, -21.4 % instructions over 146 algorithms, his builder slots unchanged.

## How to add an entry

Add an entry, in the same session, when a command, tool or source of truth saved real time or turned a guess into a check.
Search both files first (`grep -n -i '<tool>' .agent-kit/docs/*.md`) and sharpen an entry that is already there. Under ten
lines: **Use when**, **Do** with the exact commands, **Evidence**. Put it at the end of its section with the next number.
Fix or delete an entry that stopped working. Commit it as `Kit: ...`.
