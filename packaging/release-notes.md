Standalone GP-100 Firmware Builder for Windows and Linux. Unzip and run. You need your own copy of Valeton's official GP-100 Firmware V2.1.

**New in 0.6.0.1**, by [DmytroNikitchenko](https://github.com/DmytroNikitchenko01):
* Every effect gone through: cleaner amps and drives, new noise gates and compressors, denser reverbs, clearer delays
* The app: metronome and drums above the effects, a riff that repeats while you turn knobs, Equal loudness, bends and vibrato, several presets
  at once, "Remember my playing"
* A Home page, a shorter menu, and one bar with the metronome, tuner and sound below every page: one button for where you listen, the
  output and every volume
* Windows: about half the delay when you play through the computer's headphones
* The firmware takes much less room in the pedal, so there is space for new effects

**Fixed:** no sound at all on pedals with another hardware revision (#53; not tried on such a pedal yet, reports are welcome);
the pedal could stop answering over USB, and the app on Windows froze then (#39); the expression pedal can leave a preset's volume
alone (#40)

**Your presets can sound a little different:** some dB louder or quieter, brighter or darker. Back them up first. Afterwards you can choose
presets, right click, **Equal loudness**.

**macOS:** there is no download. You can build the app from source (see docs/developers.md); it is untested, and reports and fixes are welcome.

**Disclaimer:** unofficial, not affiliated with Valeton, provided as is without warranty. Flashing can leave the pedal unusable, and a firmware
update with the official GP-100 app can erase the presets on it.
**OpenGP100:** it replaces Valeton's firmware, and the official GP-100 app stops working with the pedal. It will only show "Device Connected" and
can't edit your effect patches: use this app's **Effects** page instead. The official app works again only when the pedal is in recovery mode, and
then only to install a firmware update (for example to go back to Valeton's firmware).

**Recommendations:** back up your presets first, don't unplug the pedal or USB cable during the update, and read
[docs/recovery.md](https://github.com/JonSnow1337/gp100-mods/blob/main/docs/recovery.md) before flashing.
