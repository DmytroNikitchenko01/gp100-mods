# For developers

[AGENTS.md](../AGENTS.md) is the map of the source, with the commands, the facts about the hardware and the rules; `.agent-kit/` has the
benches (effects in an emulator and on the pedal) and what was learned so far. [TODO.md](../TODO.md) has the open ideas.

## Running from source

Python 3.10+: `pip install -e ".[app]"`, then `python -m gp100mods.app`.

Updating the pedal from the command line: `python -m gp100mods pedal --help`; `--list` shows the connected pedal.

### Trying changes without restarting

`python tools/hot_app.py` runs the app and loads your new code while it stays open, in a few seconds. When a change is ready, run
`date > .reload` in the top folder of the repository.

With a coding agent, tell it: "When an app change works, run `date > .reload`. Not with half-done code."

New dependencies, and changes to the effect builder's engine (C code), need a restart or a build as usual.

## How it works

An update file has a header and four sections. In a generated file, section 0 (the main program) is the bundled OpenGP100
build and everything else is from your official file.

* [`firmware/opengp100/`](../firmware/opengp100/): OpenGP100 source with our changes (boot animation, your presets, finer MASTER).
* `src/gp100mods/data/firmware/`: the compiled OpenGP100 build. Valeton's drum samples and patterns are stored blank and restored
  from your official file when you generate (hash-checked, see `firmware/opengp100/valeton_fills.json`).
* `src/gp100mods/data/drums/`: the drum kits (licences: `CREDITS.md` there). See [drums](drums.md).

More: [compared to Valeton's firmware](compared-to-valeton.md), [the effects one by one](effects-review.md), [memory](memory.md), [effect names](effect-names.md), [NAM](nam.md), [cab IRs](user-irs.md), [new effects](new-effects.md), [effect builder](effect-builder.md), [pedal UI](pedal-ui.md), [playing through a computer](usb-audio.md), [drums](drums.md), [architecture](architecture.md), [boot chain](boot-chain.md), [animation format](boot-animation-format.md),
[OpenGP100 port](opengp100-port.md), [recovery](recovery.md), [legal](legal.md).

## Building the firmware

To try firmware changes without a pedal, use the PC simulator: [opengp100-PCsim](https://github.com/JonSnow1337/opengp100-PCsim).

Needs your official V2.1 file, an Arm GNU toolchain (10.3), CMake and git. Paths must not contain spaces.

```sh
pip install -e .
python -m gp100mods opengp100-build --stock-fw GP-100-Firmware-V2.1.bin --fetch-deps \
    --out opengp100-update.bin --register-version 0.6.1 --register-notes "what changed"   # the number in sources/VERSION
```

On Windows put the toolchain's `bin` folder into `PATH` (CMake does not find it by `--toolchain` with a full path) and set
`CMAKE_GENERATOR=Ninja` (`pip install cmake ninja`); the result is the same, byte for byte.

This builds OpenGP100 as a Valeton update file, adds the app's reserved areas and (with `--register-version`) adds it to the bundle.
To add an existing update file: `python -m gp100mods firmware-add FILE --version 0.5 --fills firmware/opengp100/valeton_fills.json`.
The packaged app must be built on each OS (`packaging/build-windows.ps1`, or the steps in `.github/workflows/release.yml`).

Tests: `pip install -e ".[app,dev]" && pytest` (optional env vars: `GP100_V21_FILE`, `GP100_FW_TREE` = `firmware/opengp100`, `GP100_FW_LIB` = `libgp100_core.a` from `make host-check`). A full run waits until another one on the same computer has ended; `GP100_NO_TEST_LOCK=1` switches that off.

### Building the app on macOS

This needs no V2.1 file or Arm toolchain: the compiled firmware is already in the repository. Use Python 3.10 to 3.12
(`python-rtmidi` has no ready-made package for newer ones), from the repository root:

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
