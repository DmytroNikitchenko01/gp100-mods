# gp100-mods

An **all-in-one desktop app** for the Valeton GP-100 pedal: patch the firmware, update the pedal over USB and edit your
presets live. Valeton's bootloader and footswitch+PARA recovery stay untouched.

| In one app | What it does |
| --- | --- |
| **Patch the firmware** | Builds **OpenGP100** from your own copy of Valeton's official update file, with your presets and boot animation |
| **Update the pedal** | Installs OpenGP100 over USB, backs up and restores your user data, and goes back to Valeton's firmware |
| **Edit presets** | Turns knobs, swaps and reorders effects, loads your own NAM amp captures and saves presets on the pedal while you play (OpenGP100 only) |
| **Build your own effects** | Wires blocks into a new effect, plays it on a guitar riff and sends it to the pedal (OpenGP100 only) |

<p>
  <img src="docs/img/app-editor.png" width="100%" alt="The Effects page: preset list, signal chain, pedal power and load, and the knobs of an effect">
</p>
<p>
  <img src="docs/img/app-tabs.png" width="49%" alt="The Tabs page: a song as tablature, with the instruments and the fretboard">
  <img src="docs/img/app-scales.png" width="49%" alt="The Scales &amp; chords page: C major on the whole neck">
</p>

<p>
  <img src="docs/img/app-effect-builder.png" width="100%" alt="The app's Effect builder page: the block list, a reverb effect wired from blocks, its pedal knobs, and the processing power and memory it uses">
</p>

### OpenGP100 on the pedal

<p>
  <img src="docs/img/screen-play.png" height="200" alt="Play screen">
  <img src="docs/img/screen-looper.png" height="200" alt="Looper with drums">
  <img src="docs/img/screen-loop-drums-menu.png" height="200" alt="LOOP + DRUMS menu">
  <img src="docs/img/screen-effect-picker.png" height="200" alt="Effect list with live preview">
  <img src="docs/img/screen-signal-chain.png" height="200" alt="Signal chain editor">
</p>

> **Unofficial.** Not affiliated with Valeton. Flashing can leave a device unusable; read [docs/recovery.md](docs/recovery.md)
> first. A firmware update with the official GP-100 app can erase the presets on the pedal.

## Why OpenGP100

OpenGP100 is a community firmware written from scratch by Aleksey Khristolyubov (Reddit: Natural-Mechanic7484). Compared to
the original firmware it has the following:

* **A clearer pedal UI** with colored mode tags and a built-in guide (hold GLOBAL). See [pedal-ui](docs/pedal-ui.md).
* **Looper and drums that work together:** count-in, sync to the drums, drums that follow the loop.
* **A new tuner** with 12 tunings: the note shows within a twentieth of a second and is exact to a quarter of a cent.
  The Editor's **Tuner** button shows it on the computer.
* **NAM amp captures.** Load your own `.nam` captures from the app and play them before a cabinet. See [NAM](docs/nam.md).
* **A free signal chain.** Any effect in any position (even the same one twice), as many as the pedal's power allows, any preset in any slot.
* **Nine new effects** (Studio Comp, Limiter, EHX Big Muff '74, Analog Octaver, EHX Bassballs, MXR M82 Envelope, Vocal Wah, Rotary Speaker, Psyche delay) and a global output limiter, grouped under **OG100**. See [new effects](docs/new-effects.md).
* **Real names.** Every effect is called after the device it is modelled on: "Klon Centaur" instead of "Penesas", or keep the classic names (chosen when you build). See [effect names](docs/effect-names.md).
* **Effect builder.** Build your own effects from small blocks in the app, hear them right away, and send them to 16 user slots on the pedal. See [effect builder](docs/effect-builder.md).
* **Preset reordering** and separate left/right output routing.
* **USB updates and backups** from this app. You need Valeton firmware V2.1 installed first; get it from Valeton's site.
* **Live editing** on the app's **Effects** page, with a **Pedal power** bar showing how much of the pedal's processing power your chain uses.
* **Knob lock.** Hold PARA in Play.
* **Own settings for headphones:** volume, left/right balance, output sources, cabinet bypass and Global EQ, apart from those for the
  output jacks. Hold EXIT in Play to switch, or do it all from the Editor's **Output** window.
* **Hear the pedal on the computer's headphones** (Linux, Windows): the switch **This computer** in the same window.
* **Screen themes.** Eight color schemes to choose from when you build the firmware.
* **A sound card with a short delay** for playing through an amp program. See [playing through a computer](docs/usb-audio.md).

**Trade-off:** while OpenGP100 is installed, the official GP-100 app only shows "Device Connected" and can't edit patches.
Use this app's **Effects** page instead. To use the official app again, restore Valeton's firmware on **Firmware > Update pedal**,
or flash another firmware in **recovery mode** ([docs/recovery.md](docs/recovery.md)).

This app can convert your Valeton `.prst` presets and install them with OpenGP100.

## Practising

The app is also a practice room; the pedal is its sound card. Everything follows your own instrument: 4 to 9 strings, any tuning.

* **Tabs:** drop a Guitar Pro or MusicXML file on the window. It shows notes and tab, plays every instrument at any speed, repeats a part, and
  **Play along and mark me** listens and colors every note: right, early, late, wrong, missed, or not sure.
* **Songsterr:** paste a link or a name; the browser opens it, and the Guitar Pro file you download there (Songsterr Plus) opens in the app by itself.
* **In the tab player:** space bar plays, ← → go bar by bar, ↑ ↓ change the speed, R repeats, U speeds up every round, P mutes your part, M is the
  metronome, I shows the instruments, + and − zoom. On the map of the song: click to go there, drag to choose bars, double click to repeat a section.
* **Volumes** of the guitar on this computer and of everything the app plays are in the sidebar. The Effects page tells the delay from string to sound.
* **Practice:** exercises for the neck, technique, scales, chords and arpeggios, with a metronome and the same marks.
* **Fretboard** and **Scales & chords:** notes, intervals, positions, CAGED, grips, and what you are playing right now.
* **My progress:** how often, how well, and what goes wrong most.

Listening works on Linux and Windows. Tabs need one more part, about 170 MB: click **Download tab support** on the Tabs page, then start the app again. The app hears
best with **Pedal settings > Dry on the left, effects on the right**.

## Using the app

The colors, the language (English, Russian) and the size of the interface are in **App settings**. Building and installing the firmware is under **Firmware**.


Run the packaged **GP-100 Firmware Builder**, or from source: `pip install -e ".[app]"`, `python -m gp100mods.app`
(Python 3.10+).

Releases have packages for **Windows** and **Linux** (x86-64, built on Ubuntu 22.04). There is no macOS download: run the app
from source or [build it yourself](#building-the-app-on-macos). macOS is untested, and reports and fixes are welcome.

1. On first run, give it your copy of Valeton's official **GP-100 Firmware V2.1**. It checks
   the SHA-256, refuses anything else and keeps a local copy. Nothing is uploaded.
2. On the **Firmware > Build** page, pick your options (finer MASTER volume steps, live preview, new drum sounds, left-footswitch tap tempo) and
   the effect names and the colors of the pedal's screen, add `.prst` presets and choose a boot animation.
3. Click **Generate firmware**, then install the file (below).

## Updating the pedal

**Firmware > Update pedal** uses the updater by OpenGP100's author. Close the official GP-100 app and other MIDI software first.

| Action | Pedal must be running |
| --- | --- |
| Install an OpenGP100 file | Valeton's firmware, OpenGP100, or in recovery mode |
| Back up / restore user data (presets, settings, user cabinets and amps, expression calibration) | OpenGP100 |
| Restore Valeton's V2.1 (wipes all user data) | OpenGP100 |

* Installing keeps your presets and settings unless you tick **Erase all user data after updating**.
* The backup does not include your own effects or NAM captures: keep their files on your computer.
* If an install is interrupted, the pedal can stay in recovery. Run the install again. See [recovery](docs/recovery.md).
* The official GP-100 app also installs OpenGP100 files (recovery mode if OpenGP100 is already running), but can erase presets.
* Command line: `python -m gp100mods pedal --help`; `--list` shows the connected pedal.
* Linux uses the pedal's MIDI device directly (your user needs access to it; under WSL attach `84ef:0021` and `84ef:0022`).
  Windows and macOS use `python-rtmidi` (Python 3.10 to 3.12 when running from source).

**Tested** on Windows 11 and WSL with firmware V2.1 and GP-100 app 1.5.0, and on Ubuntu 24.04. macOS is untested; please report how it goes.

**Before you flash:** back up your presets, keep the pedal powered and the cable untouched, and know the [recovery](docs/recovery.md) steps.

## Editing presets

Connect the pedal by USB and open the **Effects** page. The pedal must run the OpenGP100 that comes with this app (install it on
**Firmware > Update pedal**; the app and its firmware share one version number). Valeton's update file is not needed.

* Pick a preset from the list, then change its name, level and tempo.
* **Find a preset** above the list filters it by name or number; a right click on the list hides the empty slots.
* **Delete a preset** with a right click on it: its effects, settings and name go, and the slot is empty. It asks first; there is no undo.
* Click an effect to turn its knobs and switches or swap it for another one (**Browse all...** opens the big list). The switch on its tile bypasses it.
* Add effects until the pedal's power is used up (at most 32), remove them, and drag them to reorder the chain.
  A preset with more than 8 needs version 0.5.5 or newer: older firmware cannot read it.
* The effect list searches every name an effect has: the device, its maker and Valeton's old name. It sorts by group, name or power, can hide
  what no longer fits, and keeps your favorites together.
* Link the expression pedal to a knob.
* Choose which footswitch switches an effect on and off in STOMP mode.
* **Captures...** loads your `.nam` files onto the pedal (ten slots); the NAM effect's Capture knob lists them by name.
* **Cab IRs...** loads your own cabinet impulse responses (`.wav`) into the 20 user cab slots. See [cab IRs](docs/user-irs.md).
* **Output...** changes the settings of the output jacks and of the headphones, and which of the two plays. These belong to the pedal,
  not to a preset, and are stored without **Save**.
* The **Pedal power** bar under the chain shows how full the pedal is, and the Add screen shows "uses X%" for every effect.

Changes play at once but are only stored when you press **Save**; **Discard** throws them away.
Changes made on the pedal show up by themselves (F5 reads everything again).

## How it works

An update file has a header and four sections. In a generated file, section 0 (the main program) is the bundled OpenGP100
build and everything else is from your official file.

* [`firmware/opengp100/`](firmware/opengp100/): OpenGP100 source with our changes (boot animation, your presets, finer MASTER).
* `src/gp100mods/data/firmware/`: the compiled OpenGP100 build. Valeton's drum samples and patterns are stored blank and restored
  from your official file when you generate (hash-checked, see `firmware/opengp100/valeton_fills.json`).
* `src/gp100mods/data/drums/`: the new drum sounds (CrocellKit, CC BY 4.0). See [drums](docs/drums.md).

More: [effect names](docs/effect-names.md), [NAM](docs/nam.md), [cab IRs](docs/user-irs.md), [new effects](docs/new-effects.md), [effect builder](docs/effect-builder.md), [pedal UI](docs/pedal-ui.md), [playing through a computer](docs/usb-audio.md), [drums](docs/drums.md), [architecture](docs/architecture.md), [memory](docs/memory.md), [boot chain](docs/boot-chain.md), [animation format](docs/boot-animation-format.md),
[OpenGP100 port](docs/opengp100-port.md), [recovery](docs/recovery.md), [legal](docs/legal.md).

## Building (developers)

To try firmware changes without a pedal, use the PC simulator: [opengp100-PCsim](https://github.com/JonSnow1337/opengp100-PCsim).

Needs your official V2.1 file, an Arm GNU toolchain (10.3), CMake and git. Paths must not contain spaces.

```sh
pip install -e .
python -m gp100mods opengp100-build --stock-fw GP-100-Firmware-V2.1.bin --fetch-deps \
    --out opengp100-update.bin --register-version 0.6.0 --register-notes "what changed"   # the number in sources/VERSION
```

On Windows put the toolchain's `bin` folder into `PATH` (CMake does not find it by `--toolchain` with a full path) and set
`CMAKE_GENERATOR=Ninja` (`pip install cmake ninja`); the result is the same, byte for byte.

This builds OpenGP100 as a Valeton update file, adds the app's reserved areas and (with `--register-version`) adds it to the bundle.
To add an existing update file: `python -m gp100mods firmware-add FILE --version 0.5 --fills firmware/opengp100/valeton_fills.json`.
The packaged app must be built on each OS (`packaging/build-windows.ps1`, or the steps in `.github/workflows/release.yml`).

Tests: `pip install -e ".[app,dev]" && pytest` (optional env vars: `GP100_V21_FILE`, `GP100_FW_TREE` = `firmware/opengp100`, `GP100_FW_LIB` = `libgp100_core.a` from `make host-check`).

### Building the app on macOS

This needs no V2.1 file or Arm toolchain: the compiled firmware is already in the repository. Use Python 3.10 to 3.12, from
the repository root:

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[app,dev]"
pytest -q
pyinstaller --noconfirm --windowed --name GP100FirmwareBuilder --collect-all imageio_ffmpeg \
    --add-data "src/gp100mods/data:gp100mods/data" --paths src \
    --paths firmware/opengp100/sources/tools --hidden-import stock_usb_update --exclude-module tkinter \
    --add-data "firmware/opengp100/sources/tools/*.py:opengp100/tools" \
    --add-data "firmware/opengp100/sources/storage/flash_layout.h:opengp100/storage" \
    packaging/entry.py
QT_QPA_PLATFORM=offscreen dist/GP100FirmwareBuilder.app/Contents/MacOS/GP100FirmwareBuilder --selftest
```

The app is then `dist/GP100FirmwareBuilder.app`.

## License

MIT for this repository's code. OpenGP100 is Aleksey Khristolyubov's work; OpenGP100, Valeton firmware and the NXP SDK have
their own terms: [docs/legal.md](docs/legal.md).

The NAM block uses [tone3000/embedded](https://github.com/tone-3000/embedded) (network code) and tools adapted from
[OpenGP5/NAM-Loader](https://github.com/OpenGP5/NAM-Loader) (capture converter), both MIT.
