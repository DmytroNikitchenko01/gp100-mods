GP-100 Firmware Builder **0.22.1** for **Windows** and **Linux** with OpenGP100 **0.22.1**. Unzip and run; to update, unzip the new version and use it
instead of the old one. You need your own copy of Valeton's official GP-100 Firmware V2.1.

One project in two repositories: [JonSnow1337/gp100-mods](https://github.com/JonSnow1337/gp100-mods) and
[DmytroNikitchenko01/gp100-mods](https://github.com/DmytroNikitchenko01/gp100-mods). This version has everything of both.

## New in 0.22.1

* **Fixed, in the firmware:** once in a while the pedal started without any sound after an update, until it was switched off and on. Now it tries again by itself.
  Install the firmware 0.22.1 for it. The sound of effects and presets is the same as in 0.22.0.

Everything of 0.22.0 is in it, and if you skipped that one:

## 🎄 New in 0.22.0

The New Year release 🎅: the pedal and the app now show the same thing at the same moment. **Both are new:** install the firmware 0.22.0 too.

**The pedal and the app together** ✨

* **What you do on the pedal shows in the app at once:** footswitches, knobs, effects. The pedal tells the app itself.
* **The expression pedal on the screen:** its knob turns while your foot moves, and beside it stands what the pedal moves now.
* **Under the signal chain** you see and change what the footswitches do (change presets, switch effects, momentary) and what the expression pedal
  moves (the volume or its knobs).
* **Turned back is not changed:** put a knob back to where it was, and neither the pedal nor the app asks you to save.

**In the app** 🎁

* A new effect goes behind the one you have chosen, and the effect window opens in the group you were in last time.
* *Cut and save* divides your playing into takes at the pauses. The guitar's level is in the bar on every page, with a red CLIP light.
* 11 drum kits to choose from in *Firmware → Build*, or mix your own.
* Effect builder: a guide with six short missions, plain words for every block, switches with named options, an effect as JSON.
* One button for all sound, a menu on the left in your own order, cards that fold, *Report a problem*.
* **Fixed:** Save stores the preset it was clicked for, also when the pedal has just switched. The window of *Cut and save* can be closed again. On Linux
  outputs with Cyrillic names are no longer called (null).

**In the firmware** ❄️

* **Sound on pedals of the other hardware revision,** which were silent with OpenGP100.
* **Momentary footswitches:** the effects switch while your foot is down.
* **The expression pedal** switches between volume and knob with every hard press on the toe. Before, it had to be moved back first.
* *Input Level*: the input gain as an effect, so a preset can have its own. *Test Drive*: learn the expression pedal with a car.
* The count-in has other sounds and its own volume.

Much of this is by JonSnow1337: the sound fix, momentary footswitches, Input Level, Test Drive, the drum kits, the guide of the Effect builder and more.

## Installing

Give the app Valeton's V2.1 file, choose your options on the **OpenGP100** tab, click **Generate firmware**, and install the file on the
**Update pedal** tab. Back up your presets there first. The pedal's screen stays dark for about a minute during an install: don't unplug it.
Read [docs/recovery.md](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/recovery.md) before flashing.

**Tested:** all automatic tests on Linux and Windows, and the firmware on one real pedal: no late sound blocks, the presets stay as they were, a change on the
pedal reaches the computer in about 4 ms, ten hard presses on the toe switched ten times.
**Not tested:** the start without sound came twice in all and has not come again since the fix; it was tried with a fault made on purpose. the sound fix for the other hardware revision on a pedal of ours (its author had it tested), the 11 drum kits by ear, the CLIP light with a real guitar,
the new windows by hand on Windows, macOS (no download; build it from source, see the README). Very quick presses on the toe, two a second, can still be missed.

**Disclaimer:** unofficial, not affiliated with Valeton, provided as is without warranty. Flashing can leave the pedal unusable, and a
firmware update with the official GP-100 app can erase the presets on it.
**OpenGP100 replaces Valeton's firmware.** The official GP-100 app then only shows "Device Connected" and can't edit your patches: use this
app's **Editor** tab instead. To go back, restore Valeton's firmware on the **Update pedal** tab.

Happy New Year, and loud guitars! 🎄🎸
