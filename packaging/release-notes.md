Standalone GP-100 Firmware Builder for Windows and Linux. Unzip and run. You need your own copy of Valeton's official GP-100 Firmware V2.1.

## New

* **31 new effects,** among them Key Harmony, Mono Synth, Talk Box, Boss HM-2, Fulltone OCD, Roland RE-201 and EHX Freeze. [What each one does](https://github.com/JonSnow1337/gp100-mods/blob/v0.6.1/docs/new-effects.md).
* **Choose the effects** that go on the pedal when you build the firmware.
* **Cabinets:** mix two in one block, and shape each with Low Cut, Hi Cut, Mic, Distance and Room.
* **Expression pedal:** moves up to three knobs, can leave the preset's volume alone (#40), and is calibrated from the app.
* **Effect builder:** switches with named options (#43), and effects as JSON (#46).
* **Looper on the computer,** and count-in sounds with their own volume (#45).
* **Tuner:** strobe view, capo and two tunings of your own.
* **Riff:** play something once, and it repeats through the effects while you turn the knobs.
* **Equal loudness:** the app sets the levels of the presets you choose.
* **Practice:** bends and vibrato, CAGED and three-notes-per-string shapes, and saving the last 5 minutes you played.
* **The app:** a Home page, a left menu you can reorder and shorten (#42), presets you can drag to other slots, and one button for where you listen and every volume.

## Better

* Cleaner amps and drives, new noise gates and compressors, denser reverbs, clearer delays.
* Windows: about half the delay when you play through the computer's headphones (choose **Fast** under Delay and buffers).
* The pedal's screen is faster, and pressing a button no longer waits for it.

## Fixed

* **No sound at all on some pedals** (#53). They have another hardware revision.
* The pedal could stop answering over USB, and the app on Windows froze then (#39).
* Skips in the sound when changing presets.
* Save right after a footswitch stored the wrong preset, and your changes were lost.
* Your own effect was shown as "(empty)" after connecting.

## Good to know

* **Your presets can sound a little different:** some dB louder or quieter, brighter or darker. Afterwards you can choose presets, right click, **Equal loudness**.
* Install the new firmware too: many of the new things need it.
* The app's backup does not include your own effects. Save them in the app too.

Most of this release is the work of [DmytroNikitchenko](https://github.com/DmytroNikitchenko01). Thank you!

Build the firmware on **Firmware > Build** and install it from **Firmware > Update pedal**.

**macOS:** there is no download. You can build the app from source (see docs/developers.md); it is untested, and reports and fixes are welcome.

**Disclaimer:** unofficial, not affiliated with Valeton, provided as is without warranty. Flashing can leave the pedal unusable, and a firmware
update with the official GP-100 app can erase the presets on it.
**OpenGP100:** it replaces Valeton's firmware, and the official GP-100 app stops working with the pedal. It will only show "Device Connected" and
can't edit your effect patches: use this app's **Effects** page instead. The official app works again only when the pedal is in recovery mode, and
then only to install a firmware update (for example to go back to Valeton's firmware).

**Recommendations:** back up your presets first, don't unplug the pedal or USB cable during the update, and read
[docs/recovery.md](https://github.com/JonSnow1337/gp100-mods/blob/v0.6.1/docs/recovery.md) before flashing.
