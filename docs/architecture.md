# Architecture

```
GIF / video / images --encode.py--> Animation (palette + indexed frames)
                                       |  format.py (GPBA bytes)
bundled OpenGP100 section 0 (bundle.py) + option switches
   + user's official Valeton parts (valeton.py) --update_file.compose--> new update file
                                       (guarded byte patches, animation area replaced, FRMW header re-sealed)
```

* **No compiler on the user's machine.** The firmware is built once (see `opengp100/build.py`); the app only edits a
  fixed data area in the finished update file.
* **OpenGP100 ships inside the app** (`data/firmware/`, section 0 only, with two Valeton-derived regions - drum samples and patterns - stored blank and restored from the user's official file by `update_file.compose`; hash-checked on every load). Valeton's parts do not: the user
  supplies the official V2.1 file once, `valeton.py` verifies it against hard-coded hashes and caches the parts per user. No other file
  can be fed in. Option switches are guarded byte patches declared in `manifest.json`.
* `update_file.inspect` (used by the maintainer tool and as a post-generation self-check) accepts a file only if it passes the FRMW checks (`frmw.py`) *and* contains the `GPBA` area header,
  which proves the firmware was built with the animation player.
* The original file is never overwritten.
* The app is PySide6 (Qt), packaged with PyInstaller. Releases are for Windows and Linux; macOS can be built from source
  (untested).

## UI

PySide6 with one stylesheet (`app/theme.py`, which holds the six themes and the colours of the effect groups; everything that draws looks a
colour up in `C` while it draws, so a theme can change while the app runs) and the bundled Inter
font, so the app looks the same on every system: a sidebar to switch pages (`app/sidebar_motion.py`), a bar with the sound controls below every page (`app/sound_bar.py`), cards, one primary button per page. Shared
pieces (switch rows, folding cards, step numbers) are in `app/look.py`; the Editor draws its own knobs and chain tiles
(`app/editor_widgets.py`). Everything has to fit the smallest window size without sideways scrolling. Pages live in
`app/pages.py`, `app/update_page.py`, `app/editor_page.py` and one file each for the learning pages, which are built when first shown; the shared animation picker (`MediaCard`) converts in a background job.

**Languages.** English is written in the code and is the key: `tr("Save")` (`i18n.py`). Russian is in `data/i18n/ru/*.json`; a text without one shows in
English, and the tests (`tests/test_i18n_*.py`) only warn about it (`GP100_STRICT_RU=1`: they fail).

**Who has the pedal.** Its MIDI port has one owner. The Editor's worker holds it on every page, since the bar needs the tuner, the drums and the pedal's volume;
it lets go for the Firmware pages and while an exercise borrows the recording side (`MainWindow._share_pedal`, `DryGuitar.busy`).

## Practice

`music/` knows nothing of Qt: `theory.py` (notes, scales, chords), `fretboard.py` (tunings, boxes, grips), `exercises.py`, `tabs.py` (ticks to
seconds), `synth.py` (plucked strings, clicks), `audio.py` (recorder and player, each with the time of its samples), `pitch.py` (single
notes, live), `score.py` (marking). `app/studio.py` is what the pages share: instruments, the one recorder, the history (`studio/` in the
user's data folder). `app/session.py` runs one session: sound out, guitar in, a verdict per note.

**Marking** does not transcribe the recording and compare afterwards. The expected notes are known, so it asks narrow questions: when was the
attack (matched in order, a delay common to all is taken out), does the sound there fit the expected notes or others better, and is that
sure? If not, the verdict is "not sure" and counts neither way.

Distortion holds the level, so the beginnings of notes are lost in it. While a session is marked, `app/dry_guitar.py` therefore sets the left
side of the pedal's USB recording to dry and sets it back afterwards (also after a crash: `practice/borrowed_side`); it does nothing if a side is
dry already. A song is what one hears, the dry side is what the fingers play: a Pitch Shifter in the preset lies between them, and
`Session.shift` takes it into account. `score.mark` doubts what was learned before: another delay (up to 350 ms) or the whole piece played some
semitones beside the tab are found out if much more of it is right that way.

**Bends and vibrato** (`music/bends.py`, `app/bend_page.py`) are read from the same live pitch, per note and relative to the note as it was picked. The
tracker's window flattens a fast vibrato by a known amount, which `flattening` gives back.

**One sound card, two listeners.** Only one program can read the pedal's sound card. While `gp100mods.listen` plays the pedal on the computer it
hands on what it records to a local socket (`listen.Tap`, `audio.SharedRecorder`); `Studio` changes between that and its own recorder. On Windows
several programs can record at once, so everyone opens the pedal itself.

**The last minutes** (`music/takes.py`, `app/last_minutes.py`) are one more listener of `Studio`, with `whole=` and without pitch. Off by default:
a pedal that sends its sound has less power for effects. It looks for the pedal again every 5 seconds and lets go of it during an update.
Every piece knows its preset: `EditorPage.presetPlays` tells it, on other pages than the Effects from a question once a second, so the news count from half a second before (`LATE`).
`app/clip_dialog.py` cuts a frozen `takes.Clip`; while it plays the memory pauses, because the pedal may send the sound back.

**Equal loudness** (`app/level_dialog.py`, `editor/loudness.py`): the preset's level first, 100 at most; what is missing comes from volume knobs of its effects, from the end of the
chain, and only from those with nothing behind them that hears the difference. `data/volume_knobs.json` knows which: measured by running a riff through every effect on a PC.
Is that not enough, `EditorWorker.try_knobs` turns up the other volume knobs without saving, listens (`loudness.explore`) and keeps what is louder and has the same character
(`riff.difference`, 1 dB at most): a clean amplifier takes 6 dB more from a compressor, a distorted one only distorts more, and that differs from preset to preset.

**The pedal's own menus on the computer** (live-edit protocol 15). `app/expression_dialog.py` asks for the position about twenty times a second and for the highest
one since the last question, so a short press on the toe switch is not missed; it sends the three values at the end, and the pedal refuses what it could not
use. `app/looper_dialog.py` presses the same buttons as the footswitches (`gp100_looper_screen_press`), so count-in and sync are the pedal's. A moved preset
changes only the order the pedal keeps (`preset_order.c`); `PresetMarks.moved` and `model.moved_position` move what the app remembers by slot. The
pedal stores calibration and order in its main loop, and the client waits until it reads them back.

**No clicks.** A step in a sound is heard as a click, so everything that plays ends, begins and changes its volume with a ramp of 5 to 12 ms: `audio.Player` (metronome,
exercises, jam, riff card), `listen.py` (`towards`, `Bridge`), the effect builder's `audition.Player`, the tabs. `Player.stop` returns at once and fades out behind the window's back;
`audio.settle` waits for it, which the pedal's effects need before they get the guitar back. `tests/test_clicks.py` measures the largest step at each such event.

**The computer instead of the guitar** (live-edit protocol 15, `SET_INPUT`). The firmware takes the left side of what the computer plays as the guitar,
before the looper, the volume pedal and the dry recording, and does not mix it to the outputs then. It lasts ten seconds unless it is asked for again,
and is never stored. `app/through.py` plays a sound that way and records the answer; the volume of the system and of the pedal's USB settings are unknown,
so it first plays a second of it, looks at the dry side how loud it came in, and corrects that. Two things use it: the riff card (`app/riff_card.py`) and
*Equal loudness* (`app/level_dialog.py`, `EditorWorker.measure_presets`, sums in `music/riff.py`). Everything else the computer plays to the pedal
goes through the effects as well while it is on.

**The sound card** is ALSA on Linux (`listen.Pcm`) and WASAPI in shared mode on Windows (`wasapi.Pcm`), both through `ctypes` and with the same
methods, so the resampler, the pace control, the recorder and the player are the same code. The fast way on Windows (`listen --fast`, `fast_windows.py`) has
the headphones exclusively (`wasapi.Exclusive`), the pedal's recording only when the player does not want to share it (`--share`), and is the mixer itself: it records what other programs play into the default
output and adds it before the resampler, because the pedal is that output then and has the guitar's clock. `ComputerSound` passes a file for the old
default output, so that it can be put back after a crash.

**Songsterr** has no way for other programs to read its tabs, and its terms forbid automated downloads. So `SongsterrCard` opens the browser and
waits for the file the player downloads there; the app itself sends nothing.

**Tabs** are drawn and played by alphaTab (`data/alphatab/`) in a web view (`app/tab_view.py`), which needs the optional `PySide6-WebEngine`: pip installs
it in a source checkout, `web_engine.py` downloads it from PyPI for the packaged app when the player clicks
**Download tab support**, and keeps it in the user's data folder for later versions of the app (same Qt version, fixed in `pyproject.toml`). The page
gets its files from the program under its own address scheme and can reach neither the disk nor the network. `data/alphatab/band.js` is appended to
alphaTab when it is served, because the synthesizer runs in a worker that loads that one file again. In
songs with distorted guitars it plays the recorded strokes of `band.sf3` (`tools/band_font.py`): every guitar track by two guitars, left and right,
through amplifiers and a cabinet, the bass split into a clean low end and a driven middle, drums mixed from their microphones. The balance was set
against the median spectrum of seven metal recordings. `data/alphatab/soft.js`, put before alphaTab, keeps pause, stop, jumps and
volumes from clicking, without moving a sample in time. The map of the song and the panel of instruments are in `app/song_parts.py`.

*Spectrum* in the Editor (`app/spectrum_card.py`, numbers in `music/spectrum.py`) takes both sides of the pedal's USB sound from `Studio.listen(whole=...)`,
only while the card is seen: 24ths of an octave (half a fret; long windows for low notes, short ones for high), a view that follows the fingers and an average of about five seconds of playing. Only the side with the
effects counts (`ComputerSound.set_recording`). A hint names a third of an octave that is 6 dB over the octaves below and above it.

Python's cycle collector runs in the main thread only (`collect_garbage_here` in `app/workers.py`): in another thread it could delete a Qt object there.

At the start (`app/main.py`, `run`) `app/scale.py` picks how large everything is drawn from the room on the screen; Qt takes that factor only before
the application exists, so the program restarts itself once when it was wrong. Then `MainWindow.prepare` builds the learning pages, the web engine and
the sounds behind a start picture, and the window is shown when they are ready (after 8 seconds at the latest).
