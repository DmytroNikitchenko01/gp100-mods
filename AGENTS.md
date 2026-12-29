# Agent guide: gp100-mods

gp100-mods is a desktop app (Python, PySide6) that builds and installs **OpenGP100**, a community firmware for the Valeton
GP-100 guitar pedal, and live-edits presets on the pedal. Two repositories work on it like two branches of one project: the author's,
JonSnow1337/gp100-mods, and the fork DmytroNikitchenko01/gp100-mods. The fork has everything of his and, only here, this file, `.agent-kit/`
(lesson files, bench tools, a Bash hook: the **agent kit**), `TODO.md` and the big documents. "The human" is the fork's owner.
Paths below are from the repository root.

## Before you change anything

1. Read the sections of `.agent-kit/docs/recurring-mistakes.md` and `.agent-kit/docs/what-works.md` for the area you touch
   (table below). When a command fails, search both by the exact error text; the Bash hook (once per clone:
   `.agent-kit/install.sh`) already does that and prints `matches recurring-mistakes.md §x.y` when it finds one.
2. Say what you will change and how you will prove it (which test, which bench, bit-exact or a new sound) before coding.
3. Ask the human first for: flashing the pedal, a push or a PR, anything that changes how a preset sounds, a new dependency,
   a change to the update file format or the flash layout (`storage/flash_layout.h`), a new SysEx command.

| You touch | Read first |
|---|---|
| DSP, effects, `audio/`, compiler flags, performance | recurring-mistakes §1, §2; what-works §1 |
| the pedal: flashing, USB, MIDI, live edit | recurring-mistakes §3; what-works §2 |
| app, update files, presets, Editor | recurring-mistakes §4; what-works §3 |
| git, PRs, the fork | recurring-mistakes §5; what-works §4 |

## Map

| Path | What |
|---|---|
| `src/gp100mods/app/` | the Qt app: `main.py` (`run`), `pages.py` (firmware builder), `update_page.py`, `editor_*.py`, `settings_dialog.py`, `power.py` |
| `src/gp100mods/app/studio.py`, `session.py`, `*_page.py` | playing and learning: `studio.py` (instruments, recorder, history), `session.py` (one marked session), `tab_view.py` + `data/alphatab/page.js` (tabs), `pedal_link.py` + `pedal_page.py` (the Global menu) |
| `src/gp100mods/music/` | notes, neck, exercises, sound card, pitch, marking: no Qt in it (`docs/architecture.md`, *Practice*) |
| `src/gp100mods/i18n.py`, `data/i18n/ru/` | `tr("English text")`; a new text needs its Russian line, `tests/test_i18n_*.py` only warn without (the author's rule), fail with `GP100_STRICT_RU=1`: set it, our CI does |
| `src/gp100mods/editor/` | live-edit protocol (`protocol.py`: SysEx client), preset model (`model.py`: `cpu_ref` = 76, `percent()`) |
| `src/gp100mods/pedal/` | install, backup, restore over USB; wraps the author's `sources/tools/stock_usb_update.py` |
| `src/gp100mods/update_file.py`, `bundle.py`, `valeton.py`, `features.py`, `frmw.py` | composing an update file from the bundled section 0, the user's official V2.1 parts and option flags |
| `src/gp100mods/presets.py`, `nam/`, `cab/`, `drums.py`, `bootanim/` | converters for presets, NAM captures, cabinet IRs, drum kits, boot animations |
| `src/gp100mods/data/` | the bundled OpenGP100 build (`firmware/*.sec0`, Valeton regions blanked) and `opengp100_params.json` |
| `firmware/opengp100/sources/` | OpenGP100 C sources with our changes on top (no patch files): `audio/effects/` (effects), `audio/engine/`, `storage/patch_chain.c` (CPU charges, limits), `protocol/midi/sysex/` (live edit), `app/application.c` (main loop), `board/`, `linker/`, `tests/` (C host tests) |
| `firmware/opengp100/README.md`, `UPSTREAM.md` | what we changed in his tree; what is left out (Valeton data) |
| `tests/` | pytest: app, update files, protocol (with `fake_og.py`), converters |
| `docs/` | user and design docs (`architecture.md`, `memory.md`, `recovery.md`, `nam.md`, `legal.md` ...) |
| `.agent-kit/tools/` | `emubench/` (all effects in an emulator), `hwbench/` (all effects on the pedal), `render/` (host render to WAV), `memreport.py` (what fills each memory), `synth_flash.py`, `common.py` |

Outside the repository, in `../gp100-deps` (`GP100_DEPS`): the Arm toolchain, the NXP SDK, the official V2.1 file
(`valeton/`), bench results (`emu/`, `hw/bench/`) and pedal backups (`hw/backup/`). See `.agent-kit/tools/common.py`.

## Commands

| What | Command | Time |
|---|---|---|
| set up | `python3 -m venv .venv && .venv/bin/pip install -e ".[app,tabs,dev]"` | |
| Python tests | `.venv/bin/pytest -q` (2130 tests with `GP100_V21_FILE` set; 58 skip on Windows, some need `GP100_FW_LIB`: README) | 3 min; about 1 min as 6 processes with a part of the files each and a `--basetemp` of their own |
| the tests on GitHub | `PYTEST_SHARDS` in `.github/workflows/app.yml`: so many machines for each system. After many new or slower tests: `.venv/bin/pytest -q --store-durations --durations-path tests/.test_durations` | 1-2 min |
| the app | `.venv/bin/python -m gp100mods.app` | |
| the app, taking your changes while it runs (the author's tool) | `.venv/bin/python tools/hot_app.py`, then `date > .reload` in the top folder after each change | 1-2 s |
| CLI | `.venv/bin/python -m gp100mods --help` (`info`, `opengp100-build`, `firmware-add`, `pedal`, `edit` ...) | |
| C host tests | `make -C firmware/opengp100/sources host-check REFERENCE_FLASH=<dump>`: what-works §1.3 | |
| effects in the emulator | `.venv/bin/python .agent-kit/tools/emubench/emubench.py NAME --ref REF \| --worktree [--vs main]` | 1 min |
| the cabinets in the emulator, which the line above leaves out | `.venv/bin/python .agent-kit/tools/emubench/emubench.py NAME --worktree --cabinets` | 20 s |
| effects on the pedal | `.venv/bin/python .agent-kit/tools/hwbench/hwtest.py NAME --ref REF \| --worktree [--vs main] [--only 0:10]` | 1-2 min |
| USB audio: delay, dropouts | after an `hwtest.py` install: `.venv/bin/python .agent-kit/tools/hwbench/usbloop.py` (`usbfill.py`: the buffer block by block; `pwloop.py`: through PipeWire): what-works §2.4 | 1-3 min |
| MIDI while the computer plays and records (Windows) | `.venv\Scripts\python .agent-kit\tools\hwbench\midiload.py both 180`: what-works §2.10 | 3 min |
| each effect alone, all others removed from the firmware | `.venv/bin/python .agent-kit/tools/emubench/alone.py FIRMWARE_BUILD EMU_NAME`: what-works §1.21 | 1 min |
| does the installed firmware have its effects, do our own ones run | `.venv/bin/python .agent-kit/tools/hwbench/livecheck.py [LEFT_OUT ...]` | 30 s |
| the tuner, on made-up strings | after an `hwtest.py` install: `.venv/bin/python .agent-kit/tools/hwbench/tunertest.py`: what-works §2.6 | 30 s |
| all strings at once, on made-up strums, against the same C code on the computer | after an `hwtest.py` install: `strums.py STRUMS.npz`, then `.venv/bin/python .agent-kit/tools/hwbench/strumtest.py STRUMS.npz` | 1 min |
| a preset change by footswitch and by SysEx next to a heavy chain: late blocks | after an `hwtest.py` install: `.venv/bin/python .agent-kit/tools/hwbench/footpress.py`: recurring-mistakes §3.23 | 40 s |
| the hole in the sound at a preset change (Linux) | `.venv/bin/python .agent-kit/tools/hwbench/presetgap.py [--series]`: what-works §2.14 | 30 s |
| is the DSP limit honest: random full presets, knobs moving, late blocks (Linux) | `.venv/bin/python .agent-kit/tools/hwbench/fullchains.py standalone\|usb LIMIT ...`: recurring-mistakes §3.24 | 1 min |
| what a block of a user effect costs on the pedal, beside its charge | `.venv/bin/python .agent-kit/tools/hwbench/fxcost.py [shaper:curve=3 ...]` | 30 s |
| compute the app's ready-made cabinets again | `.venv/bin/python .agent-kit/tools/cabmodel/cabmodel.py` (its speakers' curves: `speakers.json` beside it) | 2 s |
| room left in every memory | `python3 .agent-kit/tools/memreport.py NAME --build DIR --vs 0.14.0` (DIR has `gp100_stock_slot.elf` and `.map`) | seconds |
| effects that push themselves out of the cache | `python3 .agent-kit/tools/icache.py BUILD_DIR`: what-works §1.18, after every firmware build | seconds |
| does a build start: its own start-up code in the emulator, also with a damaged flash | `.venv/bin/python .agent-kit/tools/loadtest.py BUILD_DIR` (`cmake-build` of an `opengp100-build --workdir`) | 1 min |
| one effect, every block | `.venv/bin/python .agent-kit/tools/emubench/emubench.py NAME --worktree --blocks 0:10 [--glide]`, then `profile.py`: what-works §1.6 | 1 min |
| render / listen | `.venv/bin/python .agent-kit/tools/render/render.py build NAME --worktree`, `render.py run ...`, `pitchlab.py NAME`: what-works §1.5 | seconds |
| release-style firmware | `python -m gp100mods opengp100-build --stock-fw <V2.1> --fetch-deps --out <file>` (README, *Building*) | |
| effect catalog JSON | `tools/dump_effect_catalog.c` (header comment), after a host build; writes `src/gp100mods/data/opengp100_params.json` | |

## Firmware facts

* i.MX RT1052, Cortex-M7 at 600 MHz. Audio: 44.1 kHz in 64-frame blocks, so one block has 870,748 cycles. The chain limit
  counts in units of 10,000 cycles: 87 per block, of which `CPU_BUDGET_STANDALONE` = 76 (70 with USB audio in Auto mode) may be charged
  (`storage/patch_chain.c`, `cpu_cost()`). Charges are a static table, not a measurement; the Editor's "uses X %" is the
  charge over 76.
* Memory, free in 0.22.0: flash for code **240 of 719 KB** (compressed, `tools/pack_code.py`), ITCM (hot code, `.ram_function`) 14 of 128, DTCM (engine data, first cabinet, stack) **23 of
  128**, cached OCRAM (NAM, the first cabinet's extras) 44 of 192, OCRAM for DMA 59 of 64, SDRAM **0.6 of 32 MB** (looper 15.3, effect state 14: a bump allocator from
  `__effect_state_start__`). What fills each, by release, and the map of the flash chip: [`docs/memory.md`](docs/memory.md). Look there before you add
  a table, a buffer or an effect. The D-cache makes SDRAM-heavy effects (delays, reverbs) vary from run to run.
* The emulator bench and the pedal give the same output hash for every algorithm (258 of 258 checked), so a change that
  keeps every emubench hash is bit-exact on the pedal. A change that is meant to sound different says so in the PR.
* MIDI requests run in the main loop with interrupts off: a slow handler stops audio. Live edit is SysEx at
  `0x4F47xxxx` (read 0x11, write 0x12); every SysEx data byte is 7-bit.
* Arm GCC 10.3, newlib-nano, `-mfpu=fpv5-d16 -mfloat-abi=hard`. The effects (`gp100_core`) build at `-O3 -fno-math-errno` with GCC's
  default `-ffp-contract=fast`, except the files `cmake/core.cmake` lists with `-ffp-contract=off`; the NAM kernel builds
  at `-O2 -ffast-math`. Moving float arithmetic can change the output: recurring-mistakes §1.

## The pedal

* Flash only when the human has said yes in this session. An install takes about a minute: never stop, kill or time out
  the process doing it, and never unplug. Recovery: [`docs/recovery.md`](docs/recovery.md).
* Back up the user's data before the first install of a session (`python -m gp100mods pedal --help`).
* One program at a time owns the USB MIDI port: close the app before a script talks to the pedal.
* `hw/bench/installed.json` in `GP100_DEPS` says which build `hwtest.py` installed last. Tell the human what the pedal runs
  when you finish.

## Git, PRs and data

* In a clone of the fork `origin` is the fork, `upstream` the author's repository (push disabled: `git remote add --no-tags upstream
  https://github.com/JonSnow1337/gp100-mods.git && git remote set-url --push upstream DISABLED-use-a-pull-request`).
* **The fork** releases from its own `main`, with its own version numbers, as *With every release* says. Work goes on branches from `origin/main`,
  one topic each; what the author should get too starts from `upstream/dev` instead (next section).
* Commit subjects: `OpenGP100: ...` for firmware, `App: ...` for the app (the author's own commits are named after releases); the body says why,
  what was measured, and that the output is bit-identical (or how it changes).
* Commit with the repository-local identity (the fork account's GitHub noreply address); the hook refuses a commit when
  `git config --local user.email` is empty.
* No trace of an AI in commits, tags, PRs and releases: no `Co-Authored-By`, no session links, no "generated with" (the human's decision, 2026-12-23;
  the history was rewritten for it, so hashes from before are gone).
* Push, open or update a PR only when the human asks. PR text is English, in the author's plain style, with numbers. In the fork it follows
  `.github/pull_request_template.md` (`gh pr create --body` skips it, so fill it in by hand); a PR that waits for long gets *On hold* ticked.
* Never commit Valeton's data or user data: `*.bin`, `*.frmw`, `*.ogpbackup`, `sources/assets/cabinets|rhythm/*.wav`,
  flash dumps. They are git-ignored; never `git add -f` them.
* Kit changes (`AGENTS.md`, `.agent-kit/`) are commits of their own, `Kit: ...`.

### Between the fork and the author (the human's decision, 2026-12-25)

His rules are in [`CONTRIBUTING.md`](CONTRIBUTING.md); they hold for what goes to him, not for the fork. His `main` has released versions only.

**To him: a PR to `dev`, never to `main`.**
* Start the topic's branch from `upstream/dev`, open the PR with base `dev`, and merge the same branch into our `main`: one set of commits, no copies.
  A PR from our `main` would bring him everything he leaves out.
* **His version number stays as it is** in `dev`: `VERSION`, `pyproject.toml`, `__init__.py`, the firmware's `manifest.json` and `.sec0`. He sets it at his
  release; if one is needed, raise only the last number (0.6.0 -> 0.6.0.1). The fork's numbers (0.18.0 ...) never go to him. New lines of
  `whats_new.json` go into his newest entry without a date.
* Not in it: `AGENTS.md`, `CLAUDE.md`, `.agent-kit/`, `TODO.md`, `docs/memory.md`, `docs/effects-review.*`, `docs/compared-to-valeton.md` and their tests.
  Before the PR: `git diff --stat upstream/dev...HEAD`.
* Do not hide, move or turn off a feature that is there (the Effect builder stays in the menu). Docs short, no measurement tables.
  Say what was tested and on what: a real pedal, Windows or Linux.

**From him:** `git fetch upstream && git merge --no-ff --no-commit upstream/dev` on a branch from `origin/main`. What stays ours, whatever he did to it: the
files of the list above, the version and the firmware package, `README.md`, `packaging/release-notes.md`, the versions in `whats_new.json` (his news go into
our next one). Then read what the merge took back (recurring-mistakes §5.4, §5.8) and run the tests.

## What is left, what is done

* [`docs/effects-review.md`](docs/effects-review.md): every effect, whether it is written anew, fixed, only checked or not looked at. After you touch an
  effect, change its line in `docs/effects-review.json` and run `python3 .agent-kit/tools/effects_ledger.py --write`; without `--write` it lists what is open.
* [`TODO.md`](TODO.md) holds every open idea and job. **When the human mentions an idea, also in passing, write it there at once**, in the same
  session, whether or not you build it now. For people: a title and *Why*, what the player gets. For the one who builds it: *How*
  (files, functions, approach, what can go wrong, "First find out" where it is open) and *Proof* (which test or bench). Look the files up,
  do not guess them. Mark what needs the human's yes (❓) or ears and hands (🎧). Give it the next free number; numbers are never reused.
* Before you start a job, read its entry, and correct the plan there when it turns out differently.
* When it ships, delete the entry and add its line to [`docs/compared-to-valeton.md`](docs/compared-to-valeton.md) on the same branch: what a player
  notices, the number with what it was measured against, the version.

## With every release

Keep the build (`opengp100-build --workdir $GP100_DEPS/release-VERSION`), then, on the release branch:

1. `python3 .agent-kit/tools/memreport.py VERSION --write` adds the row to `docs/memory.md` and lists what fills each memory
   (`tests/test_memory_record.py` fails without it). A number that jumps gets a line under *What the big steps were*.
2. Correct the numbers in the *Memory* line above, and the flash map and the processor table in `docs/memory.md` if they changed. Processor numbers are
   measured on the pedal, never estimated.
3. Give the version its date in `src/gp100mods/data/whats_new.json` (the app's *What's new*): what a player notices, for the app and the firmware apart, in
   English and Russian. Add the lines with the feature, not at the release; `tests/test_whats_new.py` fails when the running version is missing.
   `packaging/release-notes.md`, the text of the release on GitHub, is about this version only; the app's window lists every version (the human, 2026-12-28).
4. Tell the human what got tighter.
5. Merge the release's pull request, then tag the commit that `main` has now (`git tag vVERSION origin/main && git push origin vVERSION`): `release.yml` waits for
   the commit's `app` run and publishes the packages it made. Merge nothing else until the release is out: a newer push to `main` cancels that run.
   Tests run in pull requests only (the human, 2026-12-28), a push to `main` just makes the packages: nothing goes to `main` without a pull request.
   A tag whose commit has no packages is tested and built from scratch.

## Learn from the last agent, teach the next one

Before you finish, add to `.agent-kit/docs/recurring-mistakes.md` a mistake whose symptom pointed somewhere else, and to
`.agent-kit/docs/what-works.md` an approach that turned a guess into a check; fix or delete an entry that proved wrong.
Search first, stay under ten lines, give evidence (commit, file:line, bench result). Each file ends with *How to add an
entry*. Commit the entry in the same session.
