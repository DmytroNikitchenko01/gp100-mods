# To do

Open ideas and jobs, so that none is forgotten. What is finished is in [docs/compared-to-valeton.md](docs/compared-to-valeton.md).

**How an entry looks.** The title and *Why* are for people, *How* and *Proof* for whoever builds it, human or agent: which files, which
approach, what could go wrong, and which test shows that it works. Write that down when the idea is added, as far as it is known; begin
with "First find out" when it is not. Numbers never change, so "do T12" is enough. When a job ships, delete its entry here and add its line
there.

**Marks:** 🎧 needs the owner's ears or hands · ❓ needs the owner's yes first (changes the sound, adds a dependency or a risk).
**Size:** S = hours, M = a day, L = days. `sources/` is `firmware/opengp100/sources/`, `GP100_DEPS` the folder outside the repository (AGENTS.md).

**What the owner decided on 2026-12-27.** On hold: T21, T63, T65, T71. The jobs marked to build are on the branch `strum-tuner-predelay`, not released.

## To try, nothing to build

* **T3** 🎧 Playing through an amp program (AmpliTube), with Global > USB Audio on **Dry** for both sides. The short way is off until then.
* **T5** 🎧 The app with a pedal on macOS.
* **T56** ❓ 🎧 Pre Delay of Room, Hall, Church, Mod Verb and Shimmer moves the whole reverb now (`process_chunk()` in `reverb/room_reverb.c`). Presets with one of them change:
  at 50, the default, the reverb comes 50 ms later. Does it sound right, and does it stay?
* **T20** 🎧 ❓ The tuner for all strings on a real guitar: EDIT in the tuner, View, All strings, or the tuner window of the app. Strums mixed by the computer give the pedal the same answer
  as the computer. Weak: a string more than 60 cents off, and a guitar that is off all over: with six strings up to 15 cents off no ringing string
  was wrong in 240 made-up strums, with 30 cents one or more were in 12 of 120 (2026-12-28).
  **Patents** (looked up 2026-12-28, no lawyer asked): the PolyTune family (Empower Tribe, Behringer's parent), in force until 2030 or 2031 by Google Patents. EP 2,462,584 and US 8,350,141, 9,070,350, 9,076,416 want something
  that tells one string from several and chooses the display by it. Ours does not do that, on purpose: the view is the player's choice and always has a mark per string. **Do not add a switch to the needle for one string.**
  What is left is US 8,338,683 (the player chooses between two views): a US court found it not patentable in July 2026 (their suit against Roland; Google lists an appeal, 26-2147, not confirmed).
* **T48** 🎧 A MIDI file exported by Guitar Pro on the Tabs page: are the notes and the places on the neck sensible? Tried with files the tests make and with the three of Windows.
* **T50** 🎧 *Play over chords*: do the strums sound nice, are they as loud as the guitar?
* **T58, T59** 🎧 Effects of the builder: turning a time knob without clicks, and distortion with fewer false tones. Effects with a Shaper block that somebody stored sound a little cleaner.
* **T60** 🎧 The fast way on Windows (`docs/usb-audio.md`, *Fast*) with a guitar and Discord: is it free of clicks for an hour, does Discord follow when the default
  output changes, is the loudness right with the volume keys, and does a call go on when the guitar is recorded there. Also a voice message in Telegram while playing (*Other programs may record the pedal*).
  Measured 2026-12-25: a second recording opened and closed 3 times in 55 s, 0 gaps in both.

### T74 The branch `strum-tuner-predelay` on Linux: what needs ears and hands 🎧 S
* **Done** on 2026-12-28 on Linux: both test suites, the new windows, the strums on the pedal (13 of 13), the firmware without the Looper and the drums.
* **Left:** the chords of *Play over chords* through PipeWire by ear; choosing several files at once in the desktop's own file window; the button *Shorten…* (*Sound on this computer*) on a
  computer with PipeWire's usual buffers, while a player runs: 19.9 -> 8.6 ms was measured by hand on 2026-12-23, the rule the app writes gave 32 frames instead of 512 in a sound system of its own.

### T75 The pedal starts without sound, once in a while M
* **Why:** 2026-12-28, after an install: screen and USB fine, no sound until the next start. The same file started well the second time.
* **What is known:** `edit diag` said `peripheral_errors` 0x10000 (`kGP100_ErrorAudioStart`), `app_audio_running` False, `audio_blocks` 0. So `GP100_ApplicationStartAudio()` (`sources/app/application.c`) said no; nothing tries again.
  Likely `GP100_CodecStartup()` (`sources/audio/`, its three attempts take about 40 ms) after a restart without a power cut, not proven.
* **How:** first find out: a bench build that keeps which of the steps failed, the codec's address and the registers written, then many restarts. Then try again from the main loop, a few times a second, until it runs.
* **Proof:** the fault as a rate before and after (what-works §2.8), on the pedal.

### T76 The echo of the old preset rings on over a preset change ❓ 🎧 M
* **Why:** the hole itself is gone (0.21.0: 4 ms). What is still cut is the tail: a long echo or reverb stops at the change. Expensive pedals call this spillover.
* **How:** both chains are in memory at the change (`GP100_AudioBindingService`, two banks). Keep the old bank's delays and reverbs with Trail on running with silence at the input, mixed to the new chain's
  output, until they are below -60 dB or the next change comes. Only while the load of both fits (`gp100_patch_cpu_budget`); else fade them out over 50 ms. The pool must not be cleared ahead or staged into meanwhile
  (`effect_pool.c` needs a third part). ❓ always, or a switch in Global.
* **First find out:** what Valeton's firmware does at a change, by cable: the reporter of the author's issue #1 says "no gap", nobody measured it.
* **Proof:** `presetgap.py`, a decay curve over the change, late blocks 0 with two chains at 40 %, the owner's ears.

### T77 The clicks that are left 🎧 M
* **Why:** (the owner, 2026-12-28: "minimise clicks of every kind, test it in all positions") a click is what a player remembers. 0.21.0 removed most of them; these are left.
* **What, worst first** (dB over the steady sound / dBFS, host):
  * NAM: another Capture 65 / -14, OUTPUT 20 / -30. A capture is swapped inside a block that plays (`audio/effects/nam/nam.c`): fade it out and in as a switch does.
  * Bassballs: Response 59 / -34, on/off 54 / -34. It is the envelope charging; a fix changes the sound ❓.
  * Reverse Echo's Time: its two turnaround fades break up while the piece's length moves; needs a new way to turn. Boss DM-2 with Trail on when switched -33 dBFS.
  * Cabinet 4:38 on/off 47 / -40 (**First find out** why this one), Butler Tube Driver Gain 51 / -45, Metal Zone High and on/off, Big Muff '74 Sustain 18 / -33.
  * Pattern Slicer's Duty (a step opens again before it has closed; a fix changes the sound at Duty near 100).
  * Looper and drums: a free loop has 5 ms of silence at each round (the factory's timing ❓), the seam of a synced loop +29 to +44 dB; starting, stopping or changing the source of the USB recording steps.
* **How to measure:** `render/clicks.py` (families 0 to 5), `render/clicklab.py` (6 to 8, user effects), `test_audio_binding.c` with `SHOW=1` (the engine), `tests/test_clicks.py` (the app). Not tried at all:
  the jack output by cable, a real expression pedal, two knobs at once, the app's sound on Windows.
* **Proof:** the same tools; emubench hashes the same while nothing is moved; the owner's ears.

## Sound

### T65 Two ways through a preset: two amps at once, split and mixed ❓ 🎧 L
* **Why:** (the owner, 2026-12-27: "maybe later branch even more, amps and so on") two amps side by side, a clean one under a distorted one, a dry middle with
  wet sides: what players of amp programs build big sounds from. AmpliTube 5 has four such layouts: one line, two ways, three ways (wet/dry/wet) and
  parallel stereo, with up to three amps with their cabinets, and a mixer for two microphones, room and DI. The second cabinet of 0.20.0 is the first step.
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

### T63 Heavier, more exact versions of drives and amps, chosen when the firmware is built ❓ 🎧 L
* **Waits** (the owner, 2026-12-27): cabinets change the sound more (done in 0.20.0), and two versions of every effect are more to look after. If it comes, then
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

## Speed and memory

### T78 Cheap speed in the firmware, what is left ❓ M
* **Why:** more effects fit into a preset, and a full one stands further from a click. The charges, the reverbs and the mono drives are done (0.21.0).
* **What** (paths below `sources/`), each measured by reading only (e):
  * Three passes over the input, the post biquad on two equal sides, twiddle 1+0j in the cabinet's FFT: 0.1 to 0.2 of a unit each.
  * `extra/pitch_track.c` `take()` rewrites 192 floats in SDRAM every 4th sample: Key Harmony and Mono Synth 5 to 10k cycles.
  * The mono drives show in `hwtest.py` only when it plays mono: copy the left side in `hw_bench.c` (`s_hwBenchAudio[i * 2u + 1u]`).
  * A limit above 76: at 80 one block in 1,641 knob moves is late. First find out which section with interrupts off it is (recurring-mistakes §3.24).
* **Not without the owner's yes** ❓: sound before the boot picture, about 6 s sooner (with T75); Gated and Ambience play their taps twice while a knob moves (a fix changes the sound of the move).
* **Proof:** equal emubench hashes, cycles from `hwtest.py` before and after, `test_patch_chain`, `fullchains.py`.

### T72 Real recordings of cabinets, beside the computed ones ❓ 🎧 S
* **Why:** (the owner, 2026-12-28) the 13 ready-made cabinets are computed (`.agent-kit/tools/cabmodel/cabmodel.py`): right in kind, about 3 dB from any one real cabinet. A recording is that cabinet.
* **What may be passed on** (licences read on the pages): Orange PPC212V by Darwin's Cat (CC BY 4.0, `darwinscat.com/felitronics/ir/orange-ppc212v`), a Behringer BG412S with V30 by jesterdyne (CC0,
  `freesound.org/people/jesterdyne/sounds/618897`), "Bristol" by mansardian (CC BY 4.0, `freesound.org/people/mansardian/sounds/648392`); Freesound needs a login. Not allowed: TONE3000, OwnHammer.
* **How:** the file into `src/gp100mods/data/cabs/`, a line in its `cabs.json`, the credit in `LICENSE.txt` and `docs/legal.md`; `app/ready_cabs.py` shows what is there. For cabinets nobody lets us pass on: a list of
  free packs with a button that opens the maker's page; the player downloads and loads the file.
* **Proof:** more than about 2 dB from the nearest of the 40 (what-works §1.22), `tests/test_slot_dialogs.py`, and the owner likes it. 🎧 The 13 computed ones have not been heard by the owner either.

## The pedal

### T19 Notice which jack is plugged in 🎧 M
* **Why:** Jacks and Phones would switch by themselves.
* **First find out whether a pin follows the jacks** (nobody knows; Valeton's firmware shows no sign of it): install a bench build (`hwtest.py NAME --worktree --only 0:0`), close the app,
  run `.agent-kit/tools/hwbench/pins.py --pull-up` in a terminal and plug headphones in and out as it says, about seven times. It ends with a verdict. Pins it cannot see: the screen's, the SDRAM's, the flash's.
* **How, if one does:** a `GP100_ApplicationServiceJack()` called from `GP100_ApplicationServicePass()` (`app/application.c`), 300 ms steady, only on a change, so that holding EXIT still wins. Compare with
  `gp100_settings_phones_active()`, then `gp100_settings_switch_output()` and the notice, as holding EXIT does (`ui/screens/play_screen.c`). An off switch in Global > I/O page 3 needs one more word in the
  settings record: ❓ that changes what is stored in the flash.

### T85 The pedal says itself that something changed ❓ M
* **Why:** (the human, 2026-12-29) what is done on the pedal shows in the app at once, without the app asking ten times a second.
* **How:** a new SysEx message, so a new protocol number: the app switches the notices on when it connects (nobody else gets them, a DAW least of all) and renews that every few
  seconds, so that they stop when the app is gone. The main loop sends a short "changed" (a counter, the preset's number) at most every 30 ms, never from the audio interrupt.
  The Editor's worker listens between its requests and reads the preset then. `poll_state` stays for older firmware and once a second as a safety net.
  First find out: `Midi.exchange` in `sources/tools/stock_usb_update.py` throws away what is no answer to its question, on Linux and on Windows; a notice that comes in the middle of an answer must be kept.
* **Proof:** C host tests of the message, `fake_og.py` that sends notices also between question and answer, and on the pedal the time from a press to the notice and `edit diag` without late blocks.

### T83 The pedal's own list without the two double cabinets ❓ S
* **Why:** (the owner, 2026-12-28) Bogner Uber Open 4x12 is the recording of Mesa Rectifier 4x12, Bad Cat Hot Cat 1x12 that of Mesa '80s 1x12. The app shows one of each (`Catalog.TWINS`), the pedal still shows both.
* **How:** leave 4:12 and 4:25 out of the picker's group only (`sources/ui/screens/effect_picker.c`), not out of the engine: presets that use them must sound on. Their two places in the bank could hold other
  cabinets, but then those presets change: ❓. Needs a firmware install.
* **Proof:** `livecheck.py`, and a preset with 4:12 plays as before.

### T71 A footswitch turns a knob to a second value M
* **Why:** (a player, the author's issue #48) one press makes the drive fatter or the reverb longer, the next one brings it back.
* **How:** first find out where a preset has room for it beside `footswitch_mask` (`sources/storage/patch_chain.h`); the expression pedal's assignments are the model.

### T21 Search and favorites in the pedal's effect list M
* **Why:** 46 amps are a long way to turn.
* **How:** `sources/ui/screens/effect_picker.c`: a group "Favorites" first, marked with a held button and stored in the settings; jump by first letter
  with Q2. The app's favorites could be sent over.

## The app

### T73 Genres and stories: what is left 🎧 M
* **Why:** (the owner, 2026-12-28) since 0.21.0 the app narrows amps, cabinets and drives by genre and tells what each sounds like, what it is known for and who played it. The other groups say what each effect sounds like (0.21.0.1), but who played it for a few only.
* **First:** the owner looks through the genres and the texts: they are our judgement (`src/gp100mods/data/effect_stories.json`, one line per effect).
* **How:** delays, reverbs and modulation get players in the same file. A band or an album only with a page that says so (`source`, checked by `tests/test_effect_names.py`); disputed ones stay out.
  Left out on 2026-12-28 for a weak source: Gilmour and the Tube Driver, Tommy Emmanuel and the Colourizer 2 (his was the first model), Mayer and the Klon.
* **On the pedal:** stories do not fit on 160 x 128 pixels. A genre filter in `sources/ui/screens/effect_picker.c` would be one bit mask per effect, but it is one more thing to turn past on the way to an amp:
  favorites (T21) help more. Do T21 first.

### T81 Hear an effect while choosing it 🎧 M
* **Why:** the window says how an effect sounds, but one wants to hear it: walk through the amps with the arrows and play.
* **How:** a switch in `app/add_effect_dialog.py`; `EditorPage._browse_effects` sends the chosen effect to the pedal as a change nobody saved and puts the old block back on Cancel (the way of *Compare*).
  Wait about 200 ms after the last arrow. Each step is a preset rebuild, so it has the short hole of a changed chain. What can go wrong: Cancel after the cable was pulled, the undo history (one step, not twenty).
* **Proof:** a test with `fake_og.py`: ten steps and Cancel leave the pedal's preset byte for byte as it was.

### T82 "Something like this" in the story of an effect S
* **Why:** one knows the Tube Screamer and looks for the next one; an amp that does not fit has a lighter sister.
* **How:** a line of links under `_story()` in `app/add_effect_dialog.py`. First find out what "like" is: by hand in `data/effect_stories.json` (best), or same group and genres, sorted by cost.
* **Proof:** `tests/test_effect_names.py`: every link leads to an effect that exists and is not the same one.

### T79 Save as and copy without the fixed wait S
* **Why:** after Save as and after each copy the app sleeps 0.4 s, whether the pedal needs it or not. Save and Match volume ask the pedal now (80 ms).
* **How:** `editor_worker.py`: `status()["modified"]` says nothing about another slot. The pedal needs an answer of its own for that, or the app reads the slot's name until it changes (not when it is the same one).
* **Proof:** copy, read the copy back, a hundred times on the pedal.
* **Still to look at** 🎧: the new way to change the theme was compared picture by picture on Linux only. Change it once on Windows with a dialog open.

## Project

### T37 The author's repository and this fork stay one project M
* **Why:** players of both get everything, and nobody has to choose.
* **How:** his `dev` into our `main`, and each topic as a PR to his `dev`, without the agent kit, plans and version numbers (AGENTS.md, *Between the
  fork and the author*; the human's decision, 2026-12-25). What a merge quietly takes back: recurring-mistakes §5.4, §5.8.
* **Done:** everything up to 0.19.0 is in his `dev` (PR #38 and #41), his commits up to f0edb84 are in our 0.20.0.
* **Left:** 0.20.0 is with him as PR #49 (branch `up-0.20`, sent 2026-12-27): answer what he asks, then merge his `dev` when he has taken it.
* **Proof:** host tests, pytest, a firmware build, emubench against our last tag, and a round on the pedal.

### T38 Old branches and one sentence ❓ S
* Delete `agent-kit` and `v0.9` on GitHub. In the text of release 0.9.0: "a cabinet takes 4 units" holds for the first cabinet only.

## Decided against

| Idea | Why |
| --- | --- |
| Different sound on jacks and headphones at the same moment | the pedal has one converter for all outputs |
| Two NAM captures in one preset | more than the whole processor, and not enough fast memory |
| Link-time optimization, denormals off, NAM at `-O3` | the output changes, nothing is gained, or there is no room (audit of 2026-12-21) |
| SDRAM that is cached on writing too, for faster delays and reverbs (was T15) | all effects together 0.04 % faster on the pedal (18.572 → 18.564 million cycles), and some much slower: Bloom +15 %, Gated +12 %, Swell +8.5 %, RE-201 +7.6 % (2026-12-27) |
| The first echo of the Multi-Tap Echo at a full Time (was T11) | no mistake: taps at 1/4 and 4/4 are heard and it repeats at half of Time, the same in the author's first version, which follows Valeton's (2026-12-27) |
| Your own Songsterr tabs in the app after signing in once (was T51) | their server gives other programs no notes, not even of your own tabs: only a list with links (`songsterr.com/ai.txt`, 2026-12-24). The way through the browser's download stays |
| Footswitches that act when pressed, not when released (was T40) | a press and the beginning of a hold are the same for 500 ms, and holding changes between presets and effects: the effect would switch and switch back every time (the owner, 2026-12-24) |
| NAM's buffers in fast memory (was T14) | an estimated 3 to 6 of 76 units for a new split of the memory, and a pedal that stays dark when it goes wrong (the owner, 2026-12-27) |
| A second cabinet in fast memory (was T16) | few put two cabinets into a preset (the owner, 2026-12-27) |
| Blocks of 32 samples (was T17) | 2 to 3 ms less delay for a new engine and dearer effects (the owner, 2026-12-27) |
| Cabinets recorded at several microphone positions (was T67) | the sound is good enough as it is (the owner, 2026-12-27) |
| The pedal's sound and Practice on macOS, the app's tests there (were T35, T47, T39) | no Mac to try them on (the owner, 2026-12-27) |
