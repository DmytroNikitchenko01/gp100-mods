GP-100 Firmware Builder **0.21.0.1** for **Windows** and **Linux** with OpenGP100 **0.21.0**. Unzip and run; to update, unzip the new version and use it
instead of the old one. You need your own copy of Valeton's official GP-100 Firmware V2.1.

One project in two repositories: [JonSnow1337/gp100-mods](https://github.com/JonSnow1337/gp100-mods) and
[DmytroNikitchenko01/gp100-mods](https://github.com/DmytroNikitchenko01/gp100-mods). This version has everything of both.

## New in 0.21.0.1

A new app. **The firmware is the one of 0.21.0:** with that on the pedal there is nothing to install there, and your presets sound the same.

* **Cut out the good moment.** *Remember my playing* now has *Cut and save…*: a window with the sound and which preset was played when. Click a preset or drag over
  the wave, listen, save, take the next piece. How much is remembered is your choice: 2, 5, 10, 15 or 30 minutes, about 16 MB of memory a minute.
* **A new window to choose an effect:** a list or tiles, the most used ones first, and with each what it sounds like and how much power it takes.
* **Who played it:** up to five players or bands for 175 effects, nearly half of the 597 names with a song or an album. The search finds them too.
* **13 famous cabinets** instead of 16 without a name, *Effects → Cab IRs → Ready-made*: Vox AC30, Fender Tweed Deluxe, Deluxe Reverb and Vibroverb, Marshall with
  G12H-30 and G12-65, Mesa Rectifier, Ampeg B-15 and others. They are computed from the speaker makers' curves, not recorded. What you loaded before stays.
* Two built-in cabinets that are the same recording as another one (Bogner Uber Open 4x12, Bad Cat Hot Cat 1x12) are not offered any more. Presets with them stay.
* **Remove several cabinets or NAM captures at once** with Shift, Ctrl or Ctrl+A.
* **One search everywhere:** it forgives typing mistakes and finds Russian words. Ctrl+F opens it, Esc clears it.
* **Side panels** can be dragged wider, and lists with ticks know Shift and Ctrl+A.
* **Fixed:** the app could crash some time after a window was closed. The buttons of the windows for cabinets and captures were cut off.

## Installing

Give the app Valeton's V2.1 file, choose your options on the **OpenGP100** tab, click **Generate firmware**, and install the file on the
**Update pedal** tab. Back up your presets there first. The pedal's screen stays dark for about a minute during an install: don't unplug it.
Read [docs/recovery.md](https://github.com/DmytroNikitchenko01/gp100-mods/blob/main/docs/recovery.md) before flashing.

**Tested:** all automatic tests on Linux and Windows. The new cabinets were measured against 36 of the pedal's own: as loud, and most of them inside the range of
the real ones. The Ampeg B-15 and the Mesa EV 2x15 are much darker than the others.
**Not tested:** nobody has judged the 13 cabinets by ear yet, and cutting and removing several at once were tried with a simulated pedal only. macOS (no download;
build it from source, see the README), other pedals.

**Disclaimer:** unofficial, not affiliated with Valeton, provided as is without warranty. Flashing can leave the pedal unusable, and a
firmware update with the official GP-100 app can erase the presets on it.
**OpenGP100 replaces Valeton's firmware.** The official GP-100 app then only shows "Device Connected" and can't edit your patches: use this
app's **Editor** tab instead. To go back, restore Valeton's firmware on the **Update pedal** tab.
