# gp100-mods

**OpenGP100** is a community firmware for the Valeton GP-100 guitar pedal. This desktop app (Windows and Linux) installs it, edits
your presets live and helps you practise.

[**Download the latest release**](https://github.com/JonSnow1337/gp100-mods/releases/latest)

> **Unofficial.** Not affiliated with Valeton. Flashing can leave a device unusable: read [Recovery](#recovery) first.

## What OpenGP100 does

<p>
  <img src="docs/img/screen-play.png" height="200" alt="Play screen">
  <img src="docs/img/screen-looper.png" height="200" alt="Looper with drums">
  <img src="docs/img/screen-signal-chain.png" height="200" alt="Signal chain editor">
</p>

* **Every effect gone through by ear and by measurement:** amps, drives, compressors, gates, delays and reverbs with less hash, hum and
  clicks than the originals, and more in tune. [What changed, with numbers](docs/compared-to-valeton.md).
* **A free signal chain:** any effect in any position, as many as the pedal's power allows. 198 presets.
* **Effects named after real gear**, or the classic names if you prefer.
* **Forty-one new effects:** [what each one does](docs/new-effects.md).
  * Dynamics: Studio Comp, Limiter, Opto Comp, Slow Swell, Input Level.
  * Wah and pitch: EHX Bassballs, MXR M82 Envelope, Vocal Wah, Mu-Tron III, Talk Box, Analog Octaver, Key Harmony, Mono Synth.
  * Drive: EHX Big Muff '74, Foxx Tone Machine, Marshall Bluesbreaker, Fulltone OCD, Dallas Rangemaster, Boss HM-2 Heavy Metal, Boss MT-2 Metal Zone.
  * Tone: Parametric EQ, Tilt EQ.
  * Modulation: Rotary Speaker, Harmonic Trem, Pattern Slicer, EHX Small Stone, Electric Mistress, Roland Dimension D, String Ensemble, Lo-Fi Player.
  * Delay: Psyche, Lo-Fi Delay, Ducking Delay, EHX Memory Man, Roland RE-201, Grain Delay.
  * Reverb: Gated Reverb, Ambience, Swell Reverb, Bloom Reverb, EHX Freeze.
* **You choose which effects are in the firmware:** untick what you do not need and see at once how much memory that gives back.
* **NAM amp captures:** load your own.
* **Your own effects:** wire them from blocks in the app.
* **Looper and drums that work together:** count-in, sync, drums that follow the loop.
* **A clearer screen** with a built-in guide (hold GLOBAL), eight color themes and a new tuner with 12 tunings, exact to a quarter of a cent.
* **Separate settings for headphones** and the output jacks.
* **A USB sound card with a short delay**.

**Trade-off:** the official GP-100 app cannot edit a pedal that runs OpenGP100. Use this app instead.

## Edit your presets

<img src="docs/img/app-editor.png" width="100%" alt="The Effects page: preset list, signal chain, pedal power and load, and the knobs of an effect">

Turn knobs, swap and reorder effects and load cabinet impulse responses while you play. Changes are stored when you press **Save**.
Record a riff once and let it play through the effects while you turn the knobs, with drums under it, or make all presets equally loud with it.

* **Riff:** play something once, and it repeats through the effects while you turn the knobs.
* **Equal loudness:** the app measures the presets you choose and sets their levels.

## Build your own effects

<img src="docs/img/app-effect-builder.png" width="100%" alt="The Effect builder page: the block list, a reverb wired from blocks, its pedal knobs, and the power and memory it uses">

Hear them on a guitar riff, then send them to one of 16 slots on the pedal.

## Practise

<img src="docs/img/app-tabs.png" width="100%" alt="The Tabs page: a song as tablature, with the instruments and the fretboard">

* **Tabs:** open a Guitar Pro or MusicXML file, play it at any speed and get your playing marked.
* **Exercises** for scales, chords and technique, bends and vibrato, a fretboard reference and a record of your progress.
* **Any instrument** with 4 to 9 strings, in any tuning. The app is in English and Russian.

<img src="docs/img/app-scales.png" width="100%" alt="The Scales &amp; chords page: C major on the whole neck">

## Install

You need the official **GP-100 Firmware V2.1** from Valeton's site, on the pedal and as a file.

1. Download the app, unzip it and run it.
2. On **Firmware > Build**, give it the V2.1 file, choose your options and click **Generate firmware**.
3. Connect the pedal by USB, close the official GP-100 app, and on **Firmware > Update pedal** click **Install on pedal**.

**Back up your presets first**, and do not unplug anything during the update. Updating OpenGP100 later keeps your presets and
settings. The app's backup does not include your own effects or NAM captures, so keep those files.

There is no macOS download; you can [run it from source](docs/developers.md) (untested).

## Recovery

Valeton's bootloader is never touched, so you can always get back:

1. Unplug the power adapter and leave the USB cable connected.
2. Open the official GP-100 app.
3. Hold **both footswitches and the PARA knob**, and plug the power back in.
4. In the GP-100 app, install the official V2.1 file.

To go back to Valeton's firmware from a working pedal, use **Firmware > Update pedal** (this wipes all user data).
The official app can erase your presets.

## See more

* [App guide: editing presets and practising](docs/app-guide.md)
* [Effect names](docs/effect-names.md) · [new effects](docs/new-effects.md) · [effect builder](docs/effect-builder.md)
* [NAM captures](docs/nam.md) · [cabinet IRs](docs/user-irs.md) · [playing through a computer](docs/usb-audio.md)
* [Pedal screens](docs/pedal-ui.md) · [recovery](docs/recovery.md)
* [Compared to Valeton's firmware](docs/compared-to-valeton.md) · [the effects one by one](docs/effects-review.md) ·
  [what fills the memory](docs/memory.md) · [ideas and plans](TODO.md)
* [Developers](docs/developers.md) · [guide for coding agents](AGENTS.md) · [legal and licenses](docs/legal.md) (this repository's code is MIT)

OpenGP100 was written by Aleksey Khristolyubov (Reddit: Natural-Mechanic7484). The effect builder is by
[JonSnow1337](https://github.com/JonSnow1337), who keeps this project; the practice pages, the sound work and much of 0.6 and later are by
[DmytroNikitchenko](https://github.com/DmytroNikitchenko01).
