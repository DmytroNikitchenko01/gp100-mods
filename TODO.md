# To do

Open ideas and jobs, so that none is forgotten. What is finished is in [docs/compared-to-valeton.md](docs/compared-to-valeton.md).

**How an entry looks.** The title and *Why* are for people, *How* and *Proof* for whoever builds it, human or agent: which files, which
approach, what could go wrong, and which test shows that it works. Write that down when the idea is added, as far as it is known; begin
with "First find out" when it is not. Numbers never change, so "do T12" is enough. When a job ships, delete its entry here and add its line
there.

**Marks:** 🎧 needs the owner's ears or hands · ❓ needs the owner's yes first (changes the sound, adds a dependency or a risk).
**Size:** S = hours, M = a day, L = days. `sources/` is `firmware/opengp100/sources/`, `GP100_DEPS` the folder outside the repository (AGENTS.md).

## To try, nothing to build

* **T3** 🎧 Playing through an amp program (AmpliTube), with Global > USB Audio on **Dry** for both sides. The short way is off until then.
* **T5** 🎧 The app with a pedal on macOS.
* **T60** 🎧 The fast way on Windows (`docs/usb-audio.md`, *Fast*) with a guitar and Discord: is it free of clicks for an hour, does Discord follow when the default
  output changes, is the loudness right with the volume keys, and does a call go on when the guitar is recorded there. Also a voice message in Telegram while playing (*Other programs may record the pedal*).
  Measured 2026-12-25: a second recording opened and closed 3 times in 55 s, 0 gaps in both.

* **T61** 🎧 Play the 31 new effects of 0.20.0 on a guitar (`docs/new-effects.md`). They were tuned by measurement only. What to listen for first: Mu-Tron III is about 7 dB
  softer on dull notes; Slow Swell, Swell and Freeze find about 82 % of made-up notes; Freeze wants 0.3 s of the chord before the switch; Key Harmony starts 10 to 30 ms
  late; Foxx Tone Machine has the most false tones of the drives (-44 dB); Rangemaster has little second harmonic at normal level.

* **T68** 🎧 The new knobs of the cabinets (0.21.0, `docs/cabinets.md`) on a guitar: is Mic natural at both ends, does Room sound like a room and not like a box, which pairs under Cab 2
  are good enough to become a list of suggestions. Recordings before and after: `$GP100_DEPS/listen/0.21`.

## Sound

### T11 Multi-Tap Echo: is its first echo right? ❓ S
* **Why:** the first echo comes at a quarter of Time.
* **How:** first find out whether Valeton's firmware does the same (their manual, a recording). Only then touch
  `sources/audio/effects/delay/m_echo2.c`.

### T55 The user's own cabinets as loud as the built-in ones ❓ S
* **Why:** the 40 factory cabinets are equally loud since 0.17.0, an imported WAV is only normalised to its peak.
* **How:** `src/gp100mods/cab/convert.py` scales to `PEAK`; compute the K-weighted loudness behind a guitar-like spectrum instead (the method:
  `cabinet.c`, `factory_trims`) and scale to the factory median, never above the peak. Cabinets already on the pedal stay as they are.
* **Proof:** a factory record exported and imported again gets the loudness of its trimmed self within 1 dB.

### T56 Pre Delay of the reverbs is a real pre-delay ❓ S
* **Why:** it adds a second copy 50 to 150 ms later instead of moving the reverb away from the note; one expects the second.
* **How:** `sources/audio/effects/reverb/room_reverb.c`, `process_chunk()`: only the delayed copy, from 0 ms on. The delayed copy alone is quieter: check the
  level. Changes every preset with a reverb.
* **Proof:** the render of an impulse starts at the knob's time; loudness of a riff within 0.5 dB.

### T65 Two ways through a preset: two amps at once, split and mixed ❓ 🎧 L
* **Why:** (the owner, 2026-12-27: "maybe later branch even more, amps and so on") two amps side by side, a clean one under a distorted one, a dry middle with
  wet sides: what players of amp programs build big sounds from. AmpliTube 5 has four such layouts: one line, two ways, three ways (wet/dry/wet) and
  parallel stereo, with up to three amps with their cabinets, and a mixer for two microphones, room and DI. The second cabinet of 0.21.0 is the first step.
* **How:** two block types, **Split** and **Mix**. Between them the chain has a lane A and a lane B; Mix has the level of each, Spread and polarity. One lane pair at a time,
  no nesting: that covers three of the four layouts, and lane A empty is the wet/dry one.
  * First find out how a preset stores the lane. A third marker block, "B starts here", needs no new record format: the chain stays one list, old presets do not change,
    older firmware shows a block it does not know (`storage/patch_chain.c`, packed chains are up to 32 blocks).
  * Playing: `sources/audio/engine/audio_binding.c` walks the list with one stereo buffer. Split copies it, "B" swaps the buffers, Mix adds them. A second buffer is 512 bytes.
  * Both lanes must arrive together: effects with a delay of their own (oversampling, NAM's converter, pitch) are late by `gp100_effect_delay_samples()`; the shorter lane
    waits, or the mix is a comb. The way it is done for two cabinets (correlation, `cab/cabinet_shape.c`) shows how much that matters: 10.9 % of all bands cancelled, then 0.4 %.
  * Power decides what fits: amps take 8 to 16 of 76 units, the second cabinet block 14 (T16 makes it 4), NAM 37 and only one of it. So two amps with cabinets and a few
    effects fit, NAM beside an amp fits barely, two NAM never.
  * Editor: the strip (`ChainStrip` in `app/editor_widgets.py`) gets two rows between Split and Mix. The pedal's screen (`ui/screens/patch_editor.c`) can show an A or B on the tile.
* **Proof:** a preset without Split has the same hashes in emubench; Split and Mix with two empty lanes give the input back, bit for bit; two equal lanes with a delay in one cancel
  nothing; load of two amps with cabinets on the pedal; the owner plays it.

### T66 The built-in cabinets equally loud for every amp ❓ S
* **Why:** the trims of 0.17.0 are right on average. With an amp of little middle or much treble (Twin Reverb, JCM800) some cabinets are still 1.3 to 2.8 dB off (rms over
  the 40), one of them (Vox AC15 1x12) 3 dB louder.
* **How:** `factory_trims` in `sources/audio/effects/cab/cabinet.c`. Compute them again with the recorded riff (`data/riff.wav`) through seven amps and the weighting that fits
  best there (high pass 200 Hz, low pass 2 kHz, as in `cab/cabinet_shape.c`). Changes the level of presets, so it needs a yes.
* **Proof:** loudness (BS.1770) of 40 cabinets behind seven amps, before and after.

### T67 Cabinets a step nearer to an amp program 🎧 M
* **Why:** AmpliTube has two microphones per cabinet at positions that were really recorded, about 600 impulses for every speaker. Ours has one recording, and Mic, Distance and Room
  imitate the rest (0.21.0).
* **How:** first the owner listens whether Mic and Distance are good enough. Then: **Pan** for each of the two cabinets, a switch that turns the second one's phase over (a wanted
  hollow sound), and longer impulses: 23 ms cut off lows below about 45 Hz and every room. What 46 ms cost has to be measured first.
* **Proof:** as for 0.21.0: `emubench.py --cabinets`, load on the pedal, renders.

### T63 Heavier, more exact versions of drives and amps, chosen when the firmware is built ❓ 🎧 L
* **Waits** (the owner, 2026-12-27): cabinets change the sound more (done in 0.21.0), and two versions of every effect are more to look after. If it comes, then
  better one good version that replaces the old one than two side by side.
* **Why:** (the owner, 2026-12-27) a ready preset leaves much of the pedal's power unused: the Korn preset takes 39 of 76 units. Who wants can spend it on a
  model that follows the real circuit; who does not keeps the light one.
* **How:** in *Firmware > Build > Effects* each such effect gets three positions: out, normal, heavy. One effect, one number, so presets need no change; both
  versions are in the build and `effect_choice.py` / `sources/tools/effect_map.py` remove the one not chosen, `cpu_cost()` in `storage/patch_chain.c`
  and READ_EFFECTS follow the choice (a new protocol version: ask). Before the file is made the app says which presets on the pedal would go over 76, or 65 with USB audio.
  * Drives first: `audio/effects/extra/circuit.[ch]` has the parts. The ones that follow a circuit take 10 to 19 units, the old ones 2 to 13. RAT, DS-1 and
    Tube Screamer are the ones to begin with.
  * Then one amp as a trial, the Dual Rectifier (12 units, two clipping stages, `amp/mess_dualv_amplifier.c`): the real number of stages with the shift of
    their bias, a power stage, sag. A guess is 20 to 35 units; NAM takes 37, a heavy amp must stay below that or it has no point. Go on with other
    amps only when this one wins the comparison.
  * First find out whether it sounds better at all: the same dry riff through the light version, the heavy one and a NAM capture of the real amp, equally loud, blind.
* **Proof:** the light versions keep their emubench hashes; the heavy ones against the circuit solved offline (frequency response, harmonics, false tones);
  load on the pedal with `hwtest.py`; the owner's blind choice.

### T13 More effects L
* **Why:** say which ones you miss.
* **How:** one file with one descriptor in `sources/audio/effects/extra/` (name, knobs, charge, shelf, functions), a line in `extra_effects.h` and in
  `cmake/core.cmake`; add it behind the last one of its family, stored presets count on the numbers. Then the catalog JSON and the pictures (what-works §3.2), its
  gear in `data/effect_origins.json`, a section in `docs/new-effects.md`. `tests/test_power_groups.py` finds what was forgotten. 279 KB of flash are free, an effect takes about 1.4.

## Speed and memory

### T14 NAM's buffers in fast memory ❓ M
* **Why:** NAM costs 35 of 76 units; an estimated 3 to 6 less, and its neighbours keep their cache.
* **How:** share the 512 KB of on-chip memory differently: OCRAM 256 → 128 KB, DTCM 128 → 256. The value is in
  `sources/board/stock_slot_entry.S:29`, the sizes in `linker/` and in the MPU table of `board/board.c`. A restart must set the factory's split
  first (`.agent-kit/docs/recurring-mistakes.md`), or the pedal stays dark.
* **Proof:** the NAM bench on the pedal, ten restarts, one recovery. Bit-identical.

### T15 Faster writes to the big memory S
* **Why:** delays and reverbs write a lot; the cache could take the writes.
* **How:** region 6 (SDRAM) in `BOARD_ConfigMPU`, `sources/board/board.c`: TEX 0 → 1 (write-allocate).
* **Proof:** `hwtest.py` over all effects against now. Keep it only if the sum of the needs falls.

### T16 A second cabinet in fast memory M
* **Why:** two cabinets cost 4 + 14 units; it could be 4 + 4.
* **How:** 19 KB more DTCM beside `first cabinet` in `sources/audio/engine/audio_binding.c`. Not free today (about 12 KB): after T14.
* **Proof:** as for the first one: 13 cabinet runs bit-identical, `cpu_next_cabinet` = 4 in the catalog.

### T57 A delay takes only the memory it can use S
* **Why:** every delay gets 1.4 MB, four seconds of stereo sound, and the whole pool is 14 MB for nine of them. Slapback uses 0.3 s. Room for longer
  effects of the player's own, or a longer looper.
* **How:** `gp100_effect_processor_state_size_for()` in `audio/effects/effect_processor.c` returns the size of the union for every delay: give each
  algorithm its own (Slapback: 13,230 samples). `gp100_patch_state_bytes()` follows by itself; `state_bytes` of `opengp100_catalog.json` and `_fits()` in
  `src/gp100mods/presets.py` are by family. It frees SDRAM, of which 0.6 MB is left beside the pool.
* **Proof:** emubench bit-identical, `test_patch_chain.c`, `memreport.py`.

### T58 Turning a time knob in a user effect without clicks ❓ 🎧 S
* **Why:** a delay time turned by 6 % makes a step of 0.31 beside a tone of 0.5 (DIFFUSE: 1.07), which is heard as a click.
* **How:** let the read position of DELAY and DIFFUSE glide in `audio/effects/builder/fx_builder.c`, as the built-in delays do. It changes how stored
  effects sound while a knob turns, so the author and the human decide.
* **Proof:** the step between two samples while a knob turns, in `tests/test_audition.py`; the 28 examples bit-identical while nothing turns.

### T59 Cleaner distortion and level in user effects ❓ 🎧 M
* **Why:** the SHAPER block has no oversampling: at 30 dB of drive false tones lie 22 to 24 dB below a 1.3 kHz tone. The example `comp` with Level at
  the end gives +24 dB, `fold_fuzz` is 10 dB louder than the dry guitar.
* **How:** the mean of the curve over each step, as in the amps of 0.17.0 (cheaper than oversampling); a smaller Level range in the two examples. Both
  change the sound of effects somebody may have stored. The cost in `fx_builder.c` and `compile.py` must stay the same number.
* **Proof:** false tones by render, `profile.py` for the cost, the pedal's peak.

### T54 The app offers the short delay while other music plays ❓ S
* **Why:** listening through the computer takes 9 ms, but 20 when a music player was already playing on the same headphones. A small settings file
  cures it (`docs/usb-audio.md`, *While other music plays*); a player should not have to write it by hand.
* **How:** `src/gp100mods/app/computer_sound.py`: when the output's `api.alsa.headroom` is large, offer to write the rule for that output, and to
  take it away again. It restarts WirePlumber, which interrupts all sound: only after a yes. WirePlumber 0.5 reads another format.
* **Proof:** `delay_ms` with a player running: 19.9 -> 8.6 ms on 2026-12-23, 42 s without a gap.

### T17 Blocks of 32 samples ❓ L
* **Why:** 2 to 3 ms less delay when playing through a computer.
* **How:** 64 is written into the engine, the looper, the cabinet's FFT and the USB buffers; every charge must be measured again, and the fixed
  cost per block counts twice. Not advised while T3 has not shown that the delay is a problem.

## The pedal

### T62 No late block when a preset is loaded 🎧 S
* **Why:** about one of 25 preset changes from the computer makes the sound skip for a millisecond, also with empty presets.
* **How:** first find out what the main loop does then: `late_tx_blocks` counted 8 to 9 in 195 loads on 0.19.0 and 7 on 0.20.0. A likely place is
  storing the last preset's number in the flash (`sources/app/application.c`), a guess so far.
* **Proof:** recall all presets with 0.12 s between them and read `Client.diagnostics()`: 0 late.

### T18 The expression pedal moves up to three knobs M
* **Why:** Valeton's firmware can do it, ours moves one.
* **How:** `gp100_patch_expression_t` in `sources/storage/patch_chain.[ch]` holds one link at 0x240 of the preset. First find out whether three
  fit before 0x272. Then the picker on the pedal, `midi_cc_runtime.c`, `SET_EXPRESSION` with a number (a new protocol version ❓),
  `editor/model.py`, the Editor's expression box, `presets.py` (converts one of three today).
* **Proof:** an old preset reads as one link; host tests, `test_long_chain.py`, a converted `.prst` with three targets.

### T19 Notice which jack is plugged in 🎧 M
* **Why:** Jacks and Phones would switch by themselves.
* **How:** first find out whether a pin follows the jacks: `.agent-kit/tools/hwbench/pins.py` while someone plugs in and out. If yes, debounce it in the
  main loop and call the switch that holding EXIT calls; an off switch in Global > I/O.

### T20 Tuner: more views and tunings M
* **Why:** a strobe view for fine work, all strings at once, capo, your own tunings.
* **How:** the pitch is there (`sources/tuner/tuner_pitch.c`); the views are drawing in `ui/screens/` and `app/tuner_dialog.py`. Tunings are the table
  in `tuner_model.c`; own ones need a place in the settings record (a new extension, like OGS7). Several strings at once needs a new
  detector: first try it on the computer with recordings.

### T21 Search and favorites in the pedal's effect list M
* **Why:** 46 amps are a long way to turn.
* **How:** `sources/ui/screens/effect_picker.c`: a group "Favorites" first, marked with a held button and stored in the settings; jump by first letter
  with Q2. The app's favorites could be sent over.

### T41 A press does not wait for a picture that is being sent M
* **Why:** a full picture blocks the main loop for up to 33 ms; a press in that time is heard later.
* **How:** `sources/ui/render/display_framebuffer.c`, `sources/display/display_transport.c`, `sources/app/application.c`: send one strip per pass of the main loop and look
  at the controls in between. Risk: a picture half old, half new for a moment.
* **Proof:** the longest pass of the main loop on the pedal, now about 33 ms, then about 4.

### T42 Panel bus at 15 MHz instead of 10 ❓ 🎧 S
* **Why:** a new screen in 22 ms instead of 33.
* **How:** `GP100_PANEL_SPI_BAUD_HZ`, used in `sources/board/peripherals.c:225`. First find out the panel's limit; Valeton drives it at 10.
* **Proof:** `hwbench/panelstress.py`, and somebody looks at the picture for faults.

### T43 The expression pedal's curve is computed only when the pedal moves S
* **Why:** under 1 % of the processor (estimated), all the time, for a value that rarely changes.
* **How:** `sources/input/analog_control.c`: keep the last input and its result.
* **Proof:** the same values for every input in a host test; `cpu_last` of an empty preset before and after.

### T44 The pedal's effect list in the order of a chain S
* **Why:** the app shows Dynamics, Wah, Pitch, Drive, Amp, Cabinet ... since 0.12.0; the pedal has its old order.
* **How:** the order of `gp100_effect_group_t` in `sources/ui/screens/effect_picker.h` and its tables in `effect_picker.c`; the app's
  is `Catalog.CHAIN_ORDER` in `editor/model.py`. First find out whether the number of a group is stored anywhere.
* **Proof:** the host test of the picker, `tests/test_power_groups.py`.

### T22 Build without drum machine or looper S
* **Why:** asked for once. Little to win: switched off they cost almost nothing and hold 6 KB of fast memory.
* **How:** a CMake option around `rhythm/` and `looper/`; the app can only install finished builds, so each option is a second firmware to ship.

## The app

### T27 Sort the pedal's presets by dragging M
* **How:** the pedal can reorder (Global > Presets), the live-edit protocol cannot: a new command ❓ or a chain of `SAVE_AS` with a free slot. First
  a backup, then nothing that can lose a preset when the cable comes out.

### T29 A real list of presets on the OpenGP100 page M
* **Why:** today file names in a block; single presets cannot be removed or moved.
* **How:** `presets_card` in `app/pages.py`: a list "P01 Name" with dragging and Remove, "39 of 99 slots used" under it.

### T30 Empty a cabinet slot S
* **How:** first find out whether the firmware can clear a slot (`edit cab-*` only uploads and renames). If not, a new command ❓. The button
  Remove exists in `slot_dialog.py` for captures.

### T31 Remember the folder of .nam and .wav files, take several at once S
* **How:** `SlotDialog._add` in `app/slot_dialog.py`: start folder from `app_settings()`, `getOpenFileNames`, fill the next empty slots.

### T32 Say plainly why a .nam file does not work S
* **How:** `nam/convert.py:261` raises "this file has another layout"; say "This is a standard NAM capture, the pedal plays only the small A2 kind" and link `docs/nam.md`,
  which should tell where to get one.

### T33 Count presets and boot animation together S
* **How:** the space bar in `app/pages.py` counts the animation only; add the presets' size and switch Generate off with "Too big by 40 KB".

### T34 Show the version on the pedal and in the file M
* **How:** the file: `update_file.inspect`. The pedal: HELLO has no version, only the protocol; a field at its end ❓. Text: "Pedal: 0.10.0, this file:
  0.11.0".

### T35 The pedal's sound on the computer, for macOS ❓ M
* **How:** a `Pcm` for Core Audio with the methods of `listen.Pcm` (ALSA) and `wasapi.Pcm` (Windows), through `ctypes` like those, so without a new
  dependency. The resampler and the pace control stay. Needs a Mac to try it.

### T45 Everything on the pedal also from the computer ❓ L
* **Why:** the owner wants to do on the computer all that the pedal can do.
* **Done:** presets and effects (Effects page), outputs and Global EQ, tuner, the Global menu's switches (Pedal settings page, protocol 13), drums
  (`app/beat_bar.py`).
* **How:** what is left: looper (record, play, undo, volume; Valeton's own command for the
  volume is in `sources/protocol/midi/sysex/vendor_sysex_performance.c`), "drums at the preset's tempo" off and on from the app, tap tempo as a button, expression pedal calibration, order of
  the presets (T27), language, factory reset. The pedal already takes record, play, stop and clear of the looper as MIDI CC
  (`sources/protocol/midi/midi_cc.c`), so those buttons may need no new command. New commands go into `vendor_sysex_og_edit.c` like `SET_SETTING` ❓.
* **Proof:** a C host test per command, `tests/fake_og.py`, then on the pedal: change it here, see it there.

### T47 Practice on macOS ❓ M
* **Why:** listening to the guitar, the metronome, marking, the pedal on the computer and the frequency display work on Linux and Windows only.
* **How:** `Recorder` and `Player` in `src/gp100mods/music/audio.py` work with any `Pcm`: T35 brings it along.

### T48 MIDI files as tabs M
* **Why:** alphaTab reads Guitar Pro, MusicXML and alphaTex, not MIDI.
* **How:** read the file in Python, quantise to 16ths and triplets, choose places on the neck by the least movement, write alphaTex and load that.
* **Proof:** a song exported from Guitar Pro as .gp and as .mid gives the same pitches and times in `tabs.section`.

### T50 Free playing over a chord loop S
* **Why:** to improvise over a scale without being marked. A metronome and drums for free playing are there since 0.17.0, now below every page.
* **How:** an entry on the Practice page: scale on the neck, chords from `triads_in` strummed by `synth`, `Session(marking=False)`.

### T51 Your own Songsterr tabs without the detour ❓ M
* **Why:** sign in to Songsterr once and have the tabs you made there in the app.
* **What is allowed** (terms and `songsterr.com/ai.txt`, read 2026-12-22): their MCP server (`https://www.songsterr.com/mcp`, OAuth with one's own account) gives
  the content of tabs the user made; of all other songs only title, artist, instruments and a link. Scraping pages or raw tab data and
  automated downloads are forbidden.
* **How:** first find out what `/mcp/server-card` offers and in which format; OAuth with a local address for the answer; keep the token in the system's
  keyring. The public search (`/api/search`) could list songs in the app instead of the browser.

### T52 A target curve for your sound 🎧 M
* **Why:** the frequency display shows what stands out and compares with a held curve; it does not know how a Korn or a blues guitar should look.
* **How:** `music/spectrum.py`, `app/spectrum_card.py`: a list of targets drawn like the held curve, or "Hold" from a sound file. First find out: openly
  licensed recordings of guitars alone; whole mixes, as measured for `band.js`, have bass and drums in them and would mislead.

## Project

### T37 The author's repository and this fork stay one project M
* **Why:** players of both get everything, and nobody has to choose.
* **How:** his `dev` into our `main`, and each topic as a PR to his `dev`, without the agent kit, plans and version numbers (AGENTS.md, *Between the
  fork and the author*; the human's decision, 2026-12-25). What a merge quietly takes back: recurring-mistakes §5.4, §5.8.
* **Done:** everything up to 0.19.0 is in his `dev` (PR #38 and #41, the last one merged 2026-12-26).
* **Left:** his two commits of 2026-12-26 into our `main` (f9eecae: drums and riff output on the Fretboard page, f0edb84: fast bends in a lick); the choice of
  effects, the 31 effects and the cabinets (0.20.0, 0.21.0) as PRs to his `dev`, when the owner says so.
* **Proof:** host tests, pytest, a firmware build, emubench against our last tag, and a round on the pedal.

### T38 Old branches and one sentence ❓ S
* Delete `agent-kit` and `v0.9` on GitHub. In the text of release 0.9.0: "a cabinet takes 4 units" holds for the first cabinet only.

### T39 Test the app on macOS in CI M
* **How:** a macOS job in `.github/workflows/app.yml` with `pytest` and `--selftest`; the job was dropped in 23ceb48, see why first.

## Decided against

| Idea | Why |
| --- | --- |
| Different sound on jacks and headphones at the same moment | the pedal has one converter for all outputs |
| Two NAM captures in one preset | more than the whole processor, and not enough fast memory |
| Link-time optimization, denormals off, NAM at `-O3` | the output changes, nothing is gained, or there is no room (audit of 2026-12-21) |
| Footswitches that act when pressed, not when released (was T40) | a press and the beginning of a hold are the same for 500 ms, and holding changes between presets and effects: the effect would switch and switch back every time (the owner, 2026-12-24) |
