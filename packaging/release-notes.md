GP-100 Firmware Builder **0.22.1.1** for **Windows** and **Linux** with OpenGP100 **0.22.1**. Unzip and run; to update, unzip the new version and use it
instead of the old one. You need your own copy of Valeton's official GP-100 Firmware V2.1.

One project in two repositories: [JonSnow1337/gp100-mods](https://github.com/JonSnow1337/gp100-mods) and
[DmytroNikitchenko01/gp100-mods](https://github.com/DmytroNikitchenko01/gp100-mods). This version has everything of both.

## New in 0.22.1.1

A small fix of the app. **The firmware is the one of 0.22.1:** with that on the pedal there is nothing to install there, and your presets sound the same.

* **Fixed, on Windows:** the Effect builder stopped with "Windows Error 0xc000001d" on many computers, when it opened or when you played the riff. Its sound
  engine was built for newer processors than many people have. Now it is built for every 64-bit PC. Thanks to @agusabelkarim-lang for the report (#18).
* *Input Level* now says what it does and how to use it, in the window for adding an effect.

Coming from an older version? What else is new is in the notes of [0.22.1](https://github.com/DmytroNikitchenko01/gp100-mods/releases/tag/v0.22.1), also in
the app under *What's new*.

## Installing

Give the app Valeton's V2.1 file, choose your options on the **OpenGP100** tab, click **Generate firmware**, and install the file on the
**Update pedal** tab. Back up your presets there first. The pedal's screen stays dark for about a minute during an install: don't unplug it.
Read [docs/recovery.md](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/recovery.md) before flashing.

**Tested:** all automatic tests on Linux and Windows. The sound engine in the Windows package was taken apart: no instruction in it needs a newer processor.
**Not tested:** the Effect builder by hand on a PC that had the error, macOS (no download; build it from source, see the README).

**Disclaimer:** unofficial, not affiliated with Valeton, provided as is without warranty. Flashing can leave the pedal unusable, and a
firmware update with the official GP-100 app can erase the presets on it.
**OpenGP100 replaces Valeton's firmware.** The official GP-100 app then only shows "Device Connected" and can't edit your patches: use this
app's **Editor** tab instead. To go back, restore Valeton's firmware on the **Update pedal** tab.

Happy New Year, and loud guitars! 🎄🎸
