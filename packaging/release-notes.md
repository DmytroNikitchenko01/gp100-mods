GP-100 Firmware Builder **0.21.0** for **Windows** and **Linux** with OpenGP100 **0.21.0**. Unzip and run; to update, unzip the new version and use it
instead of the old one. You need your own copy of Valeton's official GP-100 Firmware V2.1.

One project in two repositories: [JonSnow1337/gp100-mods](https://github.com/JonSnow1337/gp100-mods) and
[DmytroNikitchenko01/gp100-mods](https://github.com/DmytroNikitchenko01/gp100-mods). This version has everything of both.

## New in 0.21.0

App and firmware are new, and the new parts need both. **Two things sound different in your presets:** Pre Delay of Room, Hall, Church, Mod Verb and Shimmer
moves the whole reverb now (at 50 it comes 50 ms later), and the built-in cabinets are closer in loudness, by at most 1.5 dB.

**The pedal**

* **Changing presets** no longer leaves a hole in the sound: 4 ms instead of 19, with a NAM capture 5 to 8 instead of 65 to 75. The Looper and the drums play on.
  The pedal stores such a change when it is quiet: stop the loop and the drums and let the strings fall silent for a second before you pull the plug.
* **Far fewer clicks:** turning knobs, starting, stopping and overdubbing a loop, the tuner, the drums, Global EQ, the limiter, the outputs.
* **More effects fit into a preset:** 44 of them take less, for example the RE-201 12 instead of 15 of 76 units. With USB audio on, 70 units are allowed instead
  of 65. 15 effects are counted higher, as measured (the Klon Centaur 14 instead of 12, the others by one). A preset that was full to the last unit with
  them can lose one effect: the pedal switches it off, and the Editor shows the preset as too heavy.
* **Tuner, all strings:** one strum shows which string is off. On the pedal: EDIT in the tuner, *View*. In the app too.

**The app**

* **Choosing an effect:** buttons for genres, and what an amp, cabinet or drive sounds like, what it is known for and who played it.
* **16 ready-made cabinets,** 10 for guitar and 6 for bass: *Effects → Cab IRs → Ready-made*.
* **Practice → Play over chords:** choose a key, a scale and a progression and improvise. The notes of the chord that sounds are bright on the neck.
* **Tabs** open MIDI files too. **Click *Download tab support* once more after this update:** the app has a newer Qt. It is about 130 MB instead of 170.
* **Looper:** Undo takes the last overdub away and brings it back, a loud count-in, and a firmware can be made without the Looper or the drum machine.
* **Several NAM captures or cabinets at once** go into the free slots.
* **Linux:** the guitar in the headphones came about 10 ms later when another program already played. *Sound on this computer* offers to shorten that.
* **Faster:** another colour theme, Undo, Redo, Save and the comparison with the saved preset wait less.
* No more clicks when tabs, the metronome, drums, exercises or your guitar on the computer start, stop or change their volume.

## Installing

Give the app Valeton's V2.1 file, choose your options on the **OpenGP100** tab, click **Generate firmware**, and install the file on the
**Update pedal** tab. Back up your presets there first. The pedal's screen stays dark for about a minute during an install: don't unplug it.
Read [docs/recovery.md](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/recovery.md) before flashing.

**Tested:** all automatic tests on Linux and Windows. Installed on one pedal from Linux; presets and settings stayed as they were. On that pedal, measured
with a test build of the same code: over a hundred preset changes by footswitch and 71 full presets with drums on and knobs moving, with and without USB
audio, and no block of sound came late. The packages for Windows and
Linux were started and downloaded the tab support, but were not used with a pedal.
**Not tested:** nobody has judged the new Pre Delay, the 16 cabinets and the tuner for all strings with a guitar yet; macOS (no download; build it from source,
see the README), other pedals.

**Disclaimer:** unofficial, not affiliated with Valeton, provided as is without warranty. Flashing can leave the pedal unusable, and a
firmware update with the official GP-100 app can erase the presets on it.
**OpenGP100 replaces Valeton's firmware.** The official GP-100 app then only shows "Device Connected" and can't edit your patches: use this
app's **Editor** tab instead. To go back, restore Valeton's firmware on the **Update pedal** tab.
