GP-100 Firmware Builder **0.20.0** for **Windows** and **Linux** with OpenGP100 **0.20.0**. Unzip and run; to update, unzip the new version and use it
instead of the old one. You need your own copy of Valeton's official GP-100 Firmware V2.1.

One project in two repositories: [JonSnow1337/gp100-mods](https://github.com/JonSnow1337/gp100-mods) and
[DmytroNikitchenko01/gp100-mods](https://github.com/DmytroNikitchenko01/gp100-mods). This version has everything of both.

## New in 0.20.0

App and firmware are new, and the new parts need both. **Every older effect and every preset sounds exactly as in 0.19.0.**

* **Choose which effects go on the pedal:** *Firmware → Build → Effects*. Untick what you do not need, Valeton's own effects too, and see at once how much of
  the pedal's memory gets free. Build the file, install it with **Update pedal**. To bring an effect back, tick it and build again.
* **31 new effects,** each modelled on known gear or a known idea: [the list, and what each knob does](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/new-effects.md).
  * Dynamics and tone: Opto Comp, Slow Swell, Parametric EQ, Tilt EQ
  * Wah and pitch: Mu-Tron III, Talk Box, Key Harmony, Mono Synth
  * Drive: Foxx Tone Machine, Marshall Bluesbreaker, Fulltone OCD, Dallas Rangemaster, Boss HM-2, Boss MT-2
  * Modulation: Harmonic Trem, Pattern Slicer, EHX Small Stone, Electric Mistress, Roland Dimension D, String Ensemble, Lo-Fi Player
  * Delay: Lo-Fi, Ducking, EHX Memory Man, Roland RE-201, Grain
  * Reverb: Gated, Ambience, Swell, Bloom, EHX Freeze
* **A preset with an effect that you left out** still loads: that block passes the sound on unchanged, and its settings are kept for the day it is back.
  The Editor marks it and offers only the effects your pedal has.
* **Two cabinets in one block:** *Cab 2* adds a second one, built-in or your own. The pedal puts both in phase and makes them equally loud, so any two can be
  paired. *Blend* mixes them, *Spread* moves them apart in stereo.
* **Every cabinet can be shaped:** *Low Cut*, *Hi Cut*, *Mic* (from the edge of the speaker to its middle), *Distance*, and *Room*, a small studio in stereo.
* What each knob does, and what it costs: [cabinets](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/cabinets.md).
* **The expression pedal moves up to three knobs**, also of different effects; presets of Valeton's bring all three along.
* **Tuner:** a Peterson Strobe, a capo and two tunings of your own, on the pedal and in the app.
* **More of the pedal from the computer:** calibrate the expression pedal in three steps, run the Looper with all its settings, drag presets into another
  order, several at once too, put the pedal's volume before the effects, let the drums follow the preset's tempo, reset to factory settings (after a warning that offers a backup).
* **Is it too loud?** The level of the guitar stands below its volume on every page, with a red CLIP lamp when the tops of the sound are cut off.
* **A/B** no longer clicks when only knobs differ, and the button stays under the mouse.
* **Frequencies** show where a cabinet's *Low Cut* and *Hi Cut* begin.
* **Windows:** headphones that got stuck after a busy moment and crackled from then on are opened again by themselves.
* **Tooltips** come in half the time.
* **Fretboard:** *Practise it* opens the exercise of the shape you see. **Bends** in a fast lick are followed and judged. By JonSnow1337.
* **Faster to play:** a press no longer waits for the screen, and changing presets no longer makes the sound skip now and then.
* **Making the update file:** the presets are a list to drag and to tidy, and the space bar counts them together with the boot animation.
* **Your own cabinets** are as loud as the built-in ones, and a slot can be emptied. A `.nam` file that does not work is explained in plain words.

## New in 0.19.0

App and firmware are new. **Every effect sounds exactly as in 0.18.0.** For the points marked with (firmware) install it with **Update pedal**.

* **The pedal no longer goes silent for the app when *Sound on computer* is switched on** beside certain USB devices (firmware). It turns its USB inputs
  on again by itself.
* **The expression pedal can leave the volume of a preset alone** (firmware): in the Editor, *Expression pedal → Pedal changes the volume of this preset*.
* **Equal loudness goes on where a preset's own level ends:** it tries the volume knobs of all its effects on the pedal, uses only those that leave the
  sound as it is, and shows them before you save.
* **A Home page:** what the app can do, where you left off, and your pedal. The app starts there the first time, afterwards on the page used last.
* **One bar below every page:** metronome and drums, tuner, *Remember my playing*, all volumes. The pedal stays connected on every page but Firmware.
  The metronome's volume is a slider right beside the rhythm.
* **A shorter menu:** the pages for learning are together under Learn; the narrow menu (Ctrl+B) has a word below each icon. The Effect builder is in it again.
* **Windows: about half the delay** on the computer's headphones (16 ms instead of 30 on the PC we measured), together with Discord and all other sound.
  Other programs can record the pedal at the same time.
* **Windows:** evenly shaped letters, tidier gaps and heights on all pages.
* **Windows:** the app no longer freezes when the pedal stops answering over USB.
* **CAGED scales** in five positions or three notes per string, on the neck and as exercises. By JonSnow1337.
* **Practice marks more fairly:** small noises while a note rings are no extra notes.
* A/B in the Editor is Ctrl+Shift+B now; Ctrl+B is the menu everywhere.

## New in 0.18.0

* **Build your own effects.** In the **Effect builder** (Effects → add an effect → *Make your own effect…*) you wire blocks into an effect, hear it on
  a riff and send it to one of 16 slots on the pedal, where it is an effect like any other. 28 examples to start from. By JonSnow1337; in Russian too
  since this version.
* **Effect names:** real gear, or the classic ones, chosen when the firmware is built.
* **Tabs in the packaged app:** their support is downloaded from the Tabs page when you want it.
* **Room for new effects:** the firmware lies compressed in the pedal, and effects share their code. 323 KB are free for code instead of 36.
* **The pedal's screen** shows values with a decimal point: Rate in Hz, the Ratio of Studio Comp and values of your own effects were blank.
* **The left bar** folds up smoothly (Ctrl+B) and tells the names of its icons at once; its sound block has real buttons, and the pedal's volume is
  called Master or Phones as on the pedal's screen.
* The effects of 0.17.0 sound exactly the same. For the new firmware's part install it with **Update pedal**.

## New in 0.17.0

The sound changes: **presets can be some dB louder or quieter than before and a little brighter or darker.** Back them up, install the firmware, then
choose your presets, right click, **Equal loudness**.

* **Amps:** the clean ones are clean, high gain and high notes lose the off-key hash, the Supro no longer hums under every note.
* **Drives:** the Klon Centaur is rebuilt after its circuit; RAT, DS-1, Tube Screamer, Fuzz Face, Guv'nor, ODB-3 and others are cleaner on high notes.
* **New noise gates and compressors:** no flutter when a note dies, quiet notes are held up, low notes stay clean.
* **Denser reverbs, clearer delays:** no metallic ringing, no howl at high FdBk; tape echoes get darker with every repeat.
* **Poly Octaver** plays a clean octave in tune. Touch Wah, Step Filter and Demeter Tremulator are repaired. All cabinets are about equally loud.
* **The pedal's knobs** go one step per click, however fast you turn them.
* **In the app:** a metronome and the pedal's drums above the effects; **Riff** repeats what you played while you turn the knobs; **Equal loudness** for
  chosen presets; **bends and vibrato** as an exercise; the last five minutes of your playing as a file; the pedal's MASTER in the sidebar; delete, copy or
  save several presets at once.
* [Which effects were gone through](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/effects-review.md) and
  [the measurements](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/compared-to-valeton.md).

## New in 0.16.0

* **Windows can do what Linux could:** the pedal's sound on the computer's headphones, the tuner, exercises, tabs through the pedal, marking and the
  frequency display. The computer adds about 30 ms with a USB headset. Tried on one PC with Windows 11, not yet with somebody playing.
* **The pedal goes on answering while the computer plays to it.** On Windows it could stop within a second, until the USB cable was unplugged: a fault
  of its processor that a USB hub, mouse or keyboard beside it sets off. For this part install the firmware. The effects sound the same.

## New in 0.15.0

* **198 presets of your own instead of 99.** The new slots are stored where Valeton keeps its factory presets, which OpenGP100 never showed. The
  presets you have stay where they are. For this part install the firmware, with **Update pedal** in this app: Valeton's own app would write its
  factory presets over the slots from P101 on. The app 0.14.0 and older does not connect to a pedal with this firmware.
* **Copy effects** from one preset to another, one or several: Ctrl+C, Ctrl+V.
* **Presets as files:** save one to keep or share, open one from a file, also Valeton's `.prst`.
* **Undo, redo and compare:** Ctrl+Z, Ctrl+Shift+Z, and one button (A/B) between the saved preset and your changes.
* **Favorites and tags** for presets.
* **Marking works with high gain and with the Pitch Shifter:** the app listens to the dry guitar while it marks (Linux). Measured with a song played by
  the computer; no player has tried it yet.
* **The sound buffers of the computer** are drawn as they are, chosen by the app or by you (Linux).
* **What's new:** a click on the version in the menu shows what every version brought.

## New in 0.14.0

* **The pedal's sound reaches the computer sooner.** With **Effects > Output > This computer** (Linux) the computer adds about 9 ms instead of 15,
  measured on one PC. **Shortest delay** beside it makes that about 6 ms; a busy computer can then make it crackle. When another program was
  already playing on the same headphones it is 20 ms instead of 23: the system then keeps a larger buffer of its own.
* **The delay goes back down.** After a busy moment the computer keeps more sound in reserve; it now gives that back within a minute or so
  instead of keeping it until you switch the sound off.
* **The pedal keeps only what the preset needs** when it sends its sound with effects: up to 1 ms less delay for light presets, nothing for the
  heaviest ones. The sound itself is the same. For this part install the firmware.

## New in 0.13.0.1

Only the app was new, the firmware was still 0.13.0.

* **Frequencies, four times finer:** every note of a chord is a peak of its own, and **Larger** makes the picture twice as high. With a held curve
  both lines are smoothed, so that two sounds can be compared (Linux).

## New in 0.13.0

* **A practice room:** tabs that play along and mark what you play, exercises, the fretboard, scales and chords for 4 to 9 strings in any
  tuning, and your progress. Listening works on Linux only so far; the packaged app cannot show tabs yet, the app from source can.
* **The pedal's Global menu in the app,** first of all what it records over USB: with effects, dry, or one side of each.
* **The tab player:** a map of the song, instruments at the side, repeats that get faster, keys, zoom, and a recorded metal band for songs with distorted guitars.
* **Frequencies** in the effect editor: see live, behind all effects, where the sound is muddy, harsh or thin; hold a curve and compare knobs and presets (Linux).
* **The interface grows with the screen** (or as you choose under App settings), and everything loads at the start.
* **Volumes of guitar and music on every page,** and the delay from the string to the computer's sound beside the preset.
* **Six color themes, English and Russian.**

## New in 0.12.0

* **Pitch Shifter: clean power chords and chords.** Tuned down seven semitones, the noise beside the notes of a power chord falls from -7 to
  -26 dB, and a picked note is heard after 2 ms instead of 14. Presets with Pitch Shifter sound different; the power it needs stays the same.
* **NAM captures sound as they were made.** The pedal now runs them at 48 kHz, the rate they are trained at, instead of 44.1, where
  everything in them sat 8 % too low. They need no new conversion, but 37 units of power instead of 35: a preset that was full with NAM
  may need a lighter effect.
* **The pedal's screen keeps up with fast knobs:** it draws with a fifth of the work, and a quickly turned knob is heard before it is drawn.
* **Delete a preset** with a right click in the Editor's list.
* **The effect groups are in the order of a signal chain:** Dynamics, Wah, Pitch, Drive, Amp, Cabinet and so on.

## New in 0.11.0

* **As many effects in a preset as the pedal's power allows,** at most 32. Until now eight were the end, however much power was left. A preset
  with more than eight cannot be loaded by earlier versions.
* **Real names.** Every effect is called after the device it is modelled on: "Klon Centaur" instead of "Penesas", "Marshall JCM800"
  instead of "UK 800". [The whole list](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/effect-names.md). Your presets and
  their sound stay the same.
* **Find effects.** The effect list searches the device, its maker and Valeton's old name, sorts by name or power, can hide what no longer
  fits, and keeps your favorites. **Browse all...** changes an effect for any other one in place.
* **Find presets** by name or number, and hide the empty slots.
* [What is better than in Valeton's firmware](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/compared-to-valeton.md), with
  measurements, and [what is planned](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/TODO.md).

## New in 0.10.0

* **The tuner on the computer.** The Editor's **Tuner** button opens the pedal's tuner and shows the note, the strings and the tunings on the
  computer's screen.
* **The pedal on the computer's headphones** (Linux): the switch **This computer** in the Editor's **Output** window plays the guitar with its
  effects on the computer's own sound output, next to everything else that plays there.
* **Erasing the user data restarts the pedal again.** After *Erase all user data* or *Factory Reset* the pedal could stay dark until it was
  unplugged.

## New since 0.5.4

* **Own settings for headphones.** Volume, left/right balance, cabinet, what each side plays and Global EQ, apart from those for the 6.3 mm
  jacks. Switch by holding **EXIT** in Play, or change everything from the Editor's **Output** window. The pedal has one
  converter for all outputs, so one set plays at a time.
* **More effects fit into a preset.** The effects were rewritten to need less processing power: the first cabinet takes 4 of the pedal's 76
  units instead of 17 (every further one 14), a typical amp 10 instead of 16, a typical distortion 8 instead of 13.
* **Cleaner sound.** Knobs move without clicks and steps, effects fade when switched, stereo stays stereo through gates and EQs, and several
  effects no longer run away or start at the wrong setting. A preset can sound slightly different from 0.5.4.
* **A new tuner** that shows the note within a twentieth of a second.
* **Shorter delay with a computer**, for playing through an amp program: see
  [playing through a computer](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/usb-audio.md).
* **Eight color themes** for the pedal's screen.
* **The sound no longer breaks up while you turn a global knob** (master volume, balance, Global EQ): the pedal used to store the setting at every
  step, and each time the sound stopped for some milliseconds. Now it stores once, half a second after you stop.
* **A dark, silent pedal after switching on** can no longer be caused by one refused transfer to the screen.
* **A more reliable app:** the Editor follows the pedal and asks before something is lost, an install has the pedal for itself, and it no
  longer reports a failure when the pedal has already started the new firmware.

## Installing

Give the app Valeton's V2.1 file, choose your options on the **OpenGP100** tab, click **Generate firmware**, and install the file on the
**Update pedal** tab. Back up your presets there first. The pedal's screen stays dark for about a minute during an install: don't unplug it.
Read [docs/recovery.md](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/recovery.md) before flashing.

**Tested:** installed on one pedal from Windows, with all effects and with 51 of them left out; presets and settings stayed as they were. The load of all
161 effects was measured on the pedal, and the output of the 130 older ones there is the same as in 0.19.0. The new effects, the cabinets,
the Looper and the tuner were played with a guitar. All automatic tests passed on Windows; the packages were started, but not used with a pedal.
**Not tested:** the automatic tests did not run on Linux for this version; moving several presets at once was tried only without a pedal; macOS (no download; build it from source, see
the README), other pedals.

**Disclaimer:** unofficial, not affiliated with Valeton, provided as is without warranty. Flashing can leave the pedal unusable, and a
firmware update with the official GP-100 app can erase the presets on it.
**OpenGP100 replaces Valeton's firmware.** The official GP-100 app then only shows "Device Connected" and can't edit your patches: use this
app's **Editor** tab instead. To go back, restore Valeton's firmware on the **Update pedal** tab.
