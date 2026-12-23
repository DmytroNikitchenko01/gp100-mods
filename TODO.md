# To do

Open ideas and jobs, so that none is forgotten. What is finished is in [docs/compared-to-valeton.md](docs/compared-to-valeton.md).

**How an entry looks.** The title and *Why* are for people, *How* and *Proof* for whoever builds it, human or agent: which files, which
approach, what could go wrong, and which test shows that it works. Write that down when the idea is added, as far as it is known; begin
with "First find out" when it is not. Numbers never change, so "do T12" is enough. When a job ships, delete its entry here and add its line
there.

**Marks:** 🎧 needs the owner's ears or hands · ❓ needs the owner's yes first (changes the sound, adds a dependency or a risk).
**Size:** S = hours, M = a day, L = days. `sources/` is `firmware/opengp100/sources/`, `GP100_DEPS` the folder outside the repository (AGENTS.md).

## To try, nothing to build

* **T1** 🎧 The tuner with real strings. So far only made-up ones, played in over USB.
* **T2** 🎧 The left/right balance on headphones, by ear.
* **T3** 🎧 Playing through an amp program (AmpliTube), with Global > USB Audio on **Dry** for both sides. The short way is off until then.
* **T4** 🎧 The sound changes of 0.6.0 on your own presets: drives, amps, Pitch Bend, Whammy.
* **T5** 🎧 The app with a pedal on Windows, and on macOS.

## Sound

### T7 Noise gate with hold and hysteresis ❓ S
* **Why:** a fading note near the threshold makes the gate open and close quickly.
* **How:** `sources/audio/effects/dynamics/noise_gate.c`: hold 20 ms, close at half the opening level. The patch exists:
  `GP100_DEPS/audit/phase1/nreq/nreq-gate-hold.patch`.
* **Proof:** distortion of a sine just above the threshold: -38 → -119 dB in the trial. Closes 0.2 to 0.28 s later, so listen to it.

### T8 Reverbs: denser, less metallic ❓ M
* **Why:** single echoes ring; Mod Verb and Deep Sea do not move although their names say so.
* **How:** `sources/audio/effects/reverb/reverb_fdn_internal.h`: allpass diffusion before the network, slowly moving taps for those two.
  Costs 2,000 to 4,000 instructions a block. The taps are whole samples now; moving ones need interpolation, only in those two.
* **Proof:** ringing -1.5 to -3.8 dB in the trial; the other eight reverbs must keep their emubench hash.

### T9 Rotary Speaker at the level of the others ❓ S
* **Why:** switching it on makes the preset about 10 dB louder.
* **How:** `sources/audio/effects/modulation/rotary.c:243` adds both inputs; use half the sum and check the output gain. Old presets get quieter.
* **Proof:** `render.py`, level on and off within 1 dB.

### T11 Multi-Tap Echo: is its first echo right? ❓ S
* **Why:** the first echo comes at a quarter of Time.
* **How:** first find out whether Valeton's firmware does the same (their manual, a recording). Only then touch
  `sources/audio/effects/delay/m_echo2.c`.

### T12 Cabinets equally loud ❓ S
* **Why:** changing the cabinet changes the volume, so louder seems better.
* **How:** measure all 40 with one signal, put a gain per cabinet beside the names (`effect_catalog.c`) and apply it when the response is
  loaded (`sources/audio/effects/cab/`). Changes every preset, so perhaps a Global switch.
* **Proof:** loudness of a pink-noise render within 1 dB over all cabinets.

### T13 More effects L
* **Why:** say which ones you miss.
* **How:** a new file in `sources/audio/effects/<group>/`, an entry in `effect_catalog.c`, `effect_processor.c`,
  `effect_parameter_*.c`, the group in `ui/screens/effect_picker.c`, a charge in `patch_chain.c`, a picture in `data/effect_art/`, a section in
  `docs/new-effects.md`. `tests/test_power_groups.py` finds what was forgotten.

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

### T55 198 preset slots instead of 99 ❓ L
* **Why:** more room for one's own presets. Valeton's 99 factory presets are still written to the pedal (480 KB at `0x700000`), but OpenGP100 does not
  show them and nothing in its sources reads them.
* **How:** deleting them alone gives no slot: the limit is `GP100_PRESETS_PER_BANK` = 99 in the code, and 3.4 MB of flash are free anyway. A second
  store like the one at `0x78B000` (200 KB: `sources/storage/preset_store.[ch]`, `flash_layout.h`) can take the place of the factory data. Logical numbers up
  to 197 exist already (`GP100_TOTAL_LOGICAL_PRESETS`, the old bank F), but `gp100_preset_flash_address`, `app/preset_runtime.c` (own presets only
  below 99), the order store, the save, reorder and play screens and the names over SysEx stop at 99. In the app: `editor/protocol.py` `names`,
  the preset list, backup, the converter (`presets.py` `MAX_PRESETS`). MIDI: a program change holds 0 to 127, the second bank needs Bank Select.
* **Can go wrong:** the official updater writes `0x700000` again with every Valeton file, and our installer does too (`stock_usb_update.py`,
  "Factory presets"): both would overwrite the new slots. So first find out whether a free place that no update touches is better, and that a
  Factory Reset and a way back to Valeton's firmware still work. The old 99 presets must stay where they are.
* **Proof:** host tests of the store with a power cut at every write; on the pedal a backup, 198 presets saved, read back, reordered, an update
  over it, and the backup restored.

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

### T40 Footswitches act when pressed, not when released ❓ 🎧 M
* **Why:** an effect switches only when the foot lifts, so every press comes late by as long as the foot stays down. Nothing else in the
  pedal's controls costs that much time.
* **How:** `sources/ui/screens/play_screen.c:563` and `sources/board/input/control_input.c`: act on the press; a hold or both switches
  together (tuner, looper) must then undo it. Only for effects and tap tempo at first: a preset change is hard to undo.
* **Proof:** host tests for press, hold and both together; then the owner's feet.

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

### T35 The pedal's sound on the computer, for Windows and macOS ❓ M
* **How:** `gp100mods/listen.py` uses ALSA. A sound library (`sounddevice`) would serve all three: a new dependency. The resampler and the pace
  control stay.

### T45 Everything on the pedal also from the computer ❓ L
* **Why:** the owner wants to do on the computer all that the pedal can do.
* **Done:** presets and effects (Effects page), outputs and Global EQ, tuner, the Global menu's switches (Pedal settings page, protocol 13).
* **How:** what is left: looper (record, play, undo, volume), drums (pattern, volume, tempo; Valeton's own commands for these volumes and the
  tempo are in `sources/protocol/midi/sysex/vendor_sysex_performance.c`, look there first), tap tempo as a button, expression pedal calibration, order of
  the presets (T27), language, factory reset. New commands go into `vendor_sysex_og_edit.c` like `SET_SETTING` ❓.
* **Proof:** a C host test per command, `tests/fake_og.py`, then on the pedal: change it here, see it there.

### T46 Tabs in the packaged app ❓ S
* **Why:** the ready-made download cannot show tabs, because the web engine (about 170 MB) is not in it.
* **How:** a second artifact in `.github/workflows/release.yml` with `PySide6-Addons` installed (PyInstaller collects QtWebEngine by its own hook), or a
  download into the app's data folder. `tab_view.available()` decides at the start.

### T47 Practice on Windows and macOS ❓ M
* **Why:** listening to the guitar, the metronome, marking, the pedal on the computer and the frequency display work on Linux only (asked for on 2026-12-23).
* **How:** `Recorder` and `Player` in `src/gp100mods/music/audio.py` use ALSA. Same library as T35; both need the time at which a sample was played.

### T48 MIDI files as tabs M
* **Why:** alphaTab reads Guitar Pro, MusicXML and alphaTex, not MIDI.
* **How:** read the file in Python, quantise to 16ths and triplets, choose places on the neck by the least movement, write alphaTex and load that.
* **Proof:** a song exported from Guitar Pro as .gp and as .mid gives the same pitches and times in `tabs.section`.

### T49 The marking with a real guitar 🎧 S
* **Why:** it was tested with computed strings and with the tab player's own sound, never with a person playing.
* **How:** play `pent1`, `chords_145` and a song, recording dry on one side; keep the takes (`Take.since`) and tune the limits in `music/score.py` on them.
  First find out: palm mutes, vibrato, heavy distortion, 8-string low notes.

### T50 Free playing with a metronome or a chord loop S
* **Why:** to improvise over a scale without being marked.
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
* **Also:** check on the pedal with a guitar that +6 dB on an EQ knob shows as +6 dB, and whether the hints say what the ears say.

## Project

### T37 Offer our fixes to the author ❓ S
* **What:** they are in his code too: a dark pedal at start (ea4b4ba), settings stored at every knob step (caebc23), the installer's false
  "failed" (3d7fd49).
* **How:** one branch each from `upstream/main`, without the agent kit.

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
