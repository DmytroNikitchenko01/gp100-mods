GP-100 Firmware Builder for **Windows** and **Linux** with OpenGP100 **0.10.0**. Unzip and run; to update, unzip the new version and use it
instead of the old one. You need your own copy of Valeton's official GP-100 Firmware V2.1.

This is a fork of [JonSnow1337/gp100-mods](https://github.com/JonSnow1337/gp100-mods), whose last release was 0.5.4.

## New in 0.10.0

* **The tuner on the computer.** The Editor's **Tuner** button opens the pedal's tuner and shows the note, the strings and the tunings on the
  computer's screen.
* **The pedal on the computer's headphones** (Linux): the switch **This computer** in the Editor's **Output** window plays the guitar with its
  effects on the computer's own sound output, next to everything else that plays there.
* **Erasing the user data restarts the pedal again.** After *Erase all user data* or *Factory Reset* the pedal could stay dark until it was
  unplugged.
* **The Editor says how many effects a preset holds** ("8 of 8 effects") instead of only hiding the Add button.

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

**Tested:** this firmware was installed on one pedal, with the app from source on Ubuntu 24.04: install, backup and restore, the Editor, and USB
audio both ways. The Windows and Linux packages pass the automatic tests but were not used with a pedal.
**Not tested:** Windows with a pedal, macOS (no download; build it from source, see the README), other pedals.

**Disclaimer:** unofficial, not affiliated with Valeton, provided as is without warranty. Flashing can leave the pedal unusable, and a
firmware update with the official GP-100 app can erase the presets on it.
**OpenGP100 replaces Valeton's firmware.** The official GP-100 app then only shows "Device Connected" and can't edit your patches: use this
app's **Editor** tab instead. To go back, restore Valeton's firmware on the **Update pedal** tab.
