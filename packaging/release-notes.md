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

## Installing

Give the app Valeton's V2.1 file, choose your options on the **OpenGP100** tab, click **Generate firmware**, and install the file on the
**Update pedal** tab. Back up your presets there first. The pedal's screen stays dark for about a minute during an install: don't unplug it.
Read [docs/recovery.md](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/recovery.md) before flashing.

**Tested:** installed on one pedal from Windows, with all effects and with 51 of them left out; presets and settings stayed as they were. The load of all
161 effects was measured on the pedal, and the output of the 130 older ones there is the same as in 0.19.0. The new effects, the cabinets,
the Looper and the tuner were played with a guitar, and presets were moved, also several at once. All automatic tests passed on Windows; the packages were started, but not used with a pedal.
**Not tested:** the automatic tests did not run on Linux for this version; macOS (no download; build it from source, see
the README), other pedals.

**Disclaimer:** unofficial, not affiliated with Valeton, provided as is without warranty. Flashing can leave the pedal unusable, and a
firmware update with the official GP-100 app can erase the presets on it.
**OpenGP100 replaces Valeton's firmware.** The official GP-100 app then only shows "Device Connected" and can't edit your patches: use this
app's **Editor** tab instead. To go back, restore Valeton's firmware on the **Update pedal** tab.
