"""What the learning pages share: the player's instruments, what the pedal hears, where practice sounds go, and the record of what was
practised. One object for the whole window; the pages know it, not each other."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from gp100mods import valeton
from gp100mods.editor import protocol
from gp100mods.i18n import tr
from gp100mods.music import audio
from gp100mods.music.fretboard import Instrument
from gp100mods.music.pitch import Tracker

from .widgets import app_settings

TAB_FILES = (".gp", ".gp3", ".gp4", ".gp5", ".gpx", ".xml", ".musicxml", ".mxl", ".atex", ".alphatex", ".mid", ".midi")
TO_PEDAL, TO_SYSTEM = "pedal", "system"
CLOSE_TO = .5


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, data):
    """Through a second file: a crash never leaves half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_suffix(".new")
    new.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    new.replace(path)


class Studio(QObject):
    instrumentChanged = Signal()
    heard = Signal(object)                 # pitch.Heard, about 86 times a second while listening
    listeningChanged = Signal()
    historyChanged = Signal()
    volumeChanged = Signal()
    practise = Signal(str, str)            # exercise id, root: another page asks the Practice page to open it
    performs = Signal()                                    # a song or an exercise begins: it has a beat of its own
    showScale = Signal(str, str)           # scale id, root: the same for the Fretboard page

    _failed = Signal(str)

    def __init__(self, window=None, directory: Path | None = None, recorder=audio.Recorder, player=audio.Player,
                 shared=audio.SharedRecorder):
        super().__init__(window)
        self.window = window
        self.directory = Path(directory) if directory else valeton.user_data_dir() / "studio"
        self.recorder_class, self.player_class, self.shared_class = recorder, player, shared
        saved = read_json(self.directory / "instruments.json", {})
        self.instruments = []
        for d in saved.get("instruments", []):
            try:
                self.instruments.append(Instrument.from_json(d))
            except (KeyError, ValueError, TypeError):
                pass
        self.instruments = self.instruments or [Instrument(tr("Guitar"))]
        self.index = min(max(0, int(saved.get("current", 0))), len(self.instruments) - 1)
        self.history = self._read_history()
        self.recorder, self.taps, self.owners, self.error = None, [], set(), ""
        self.wholes, self.deaf, self.bends, self._pitch = [], set(), set(), False
        self._new_tracker()
        self._failed.connect(self._recorder_failed)
        self.channel, self.dry, self.ear = None, None, None            # dry: the side a DryGuitar has borrowed (0 or 1)
        self.shared = False                                          # True = the recorder gets its sound from `computer`
        self.computer = getattr(getattr(window, "editor_page", None), "computer", None)
        if self.computer is not None:                                # it plays the pedal here, and only one can have the pedal's sound card
            self.computer.starting.connect(self._make_room)
            self.computer.changed.connect(self._computer_changed)

    # ---- instruments
    @property
    def instrument(self) -> Instrument:
        return self.instruments[self.index]

    def set_instruments(self, instruments, index: int):
        self.instruments, self.index = list(instruments), index
        write_json(self.directory / "instruments.json", {"current": index, "instruments": [i.to_json() for i in self.instruments]})
        self._new_tracker()
        self.instrumentChanged.emit()

    def choose(self, index: int):
        if index != self.index:
            self.set_instruments(self.instruments, index)

    # ---- listening
    @property
    def listening(self) -> bool:
        return self.recorder is not None

    def listen(self, owner, tap=None, whole=None, pitch=True, quick=False) -> None:
        """Start listening for `owner`; `tap(block, end)` gets the raw sound, in the recording thread, `whole(block)` both sides of it.
        Without `pitch` nobody has to find out the notes; with `quick` Heard.quick follows a bend. `release` ends it."""
        self.owners.add(owner)
        if whole:
            self.wholes.append((owner, whole))
        if not pitch:
            self.deaf.add(owner)
        if quick:
            self.bends.add(owner)
        before, self._pitch = self._pitch, bool(self.owners - self.deaf)
        if self._pitch and not before:
            self._new_tracker()                                      # the old one stopped in the middle of another sound
        if tap:
            self.taps.append((owner, tap))
        if self.recorder is None:
            self.error, taps = "", self.taps

            def heard(block, end):
                for _, t in list(taps):
                    t(block, end)
                if self._pitch:
                    for h in self._tracker.feed(block, end, quick=bool(self.bends)):
                        self.heard.emit(h)

            self._feed = heard
            self._record()
            self.listeningChanged.emit()

    def _new_tracker(self):
        """For the lowest string of the instrument: somebody may listen for hours while the player takes another guitar."""
        self._tracker = Tracker(lowest=max(30.0, 440 * 2 ** ((self.instrument.strings[0] - 69 - 2) / 12)))

    def _record(self):
        channel = self.channel = audio.Channel(self._side())
        self.shared = self.computer is not None and self.computer.on
        if self.shared:
            self.recorder = self.shared_class(self._feed, self._failed.emit, self.computer.tap, channel=channel)
        else:
            self.recorder = self.recorder_class(self._feed, self._failed.emit, channel=channel)
        self.recorder.whole = self._whole
        self.recorder.start()

    def _side(self) -> str:
        return app_settings().value("practice/channel", audio.AUTO, str) if self.dry is None else (audio.LEFT, audio.RIGHT)[self.dry]

    def set_dry(self, side):
        """The pedal records the guitar without effects on this side now (0, 1), or as its settings say (None)."""
        if side is None and self.dry is None:
            return
        self.dry, before = side, self.dry
        if self.channel is not None:
            self.channel.choice = self._side()
        if self.computer is None:
            return
        if before is None:
            self._sides = self.computer.recording
        self.computer.set_recording(self._sides if side is None else                            # only the other side is played on this computer
                                    {n: protocol.DRY if i == side else protocol.EFFECT for i, n in enumerate(("usb_left", "usb_right"))})

    def _whole(self, block):
        for _, w in list(self.wholes):
            w(block)

    def _make_room(self):
        if self.recorder is not None:
            self.recorder.stop()

    def _computer_changed(self):
        """Its switch was used while the app listens: go on listening the other way."""
        if self.recorder is not None and self.shared != self.computer.on:
            self.recorder.stop()
            self._record()

    def release(self, owner):
        self.owners.discard(owner)
        self.deaf.discard(owner)
        self.bends.discard(owner)
        self._pitch = bool(self.owners - self.deaf)
        for hooks in (self.taps, self.wholes):
            hooks[:] = [t for t in hooks if t[0] is not owner]
        if not self.owners and self.recorder is not None:
            recorder, self.recorder = self.recorder, None
            recorder.stop()
            self.listeningChanged.emit()

    def _recorder_failed(self, text):
        if self.recorder is None:
            return
        self.recorder, self.error = None, tr(text)
        self.owners.clear()
        self.taps.clear()
        self.wholes.clear()
        self.deaf.clear()
        self.listeningChanged.emit()

    # ---- playing
    def output(self) -> str | None:
        """The system's name of the output for practice sounds, None = the system's own choice."""
        if self.computer is not None and self.computer.on:           # the guitar is heard there, so everything else belongs there
            return audio.default_output()
        return audio.pedal_output() if app_settings().value("practice/output", TO_PEDAL, str) == TO_PEDAL else None

    def play(self, sound, starts=None, more=None, failed=None):
        """A short example. A new one replaces the one that still plays. For a long one `more()` gives (the next piece, its `starts`), or None at the
        end; it is called in the player's thread, `failed(text)` too. The player."""
        self.stop_playing()
        player = self._player = self.player_class(failed, to=self.output()) if failed else self.player_class(to=self.output())

        def done():
            following = more()
            if following is not None:
                player.add(*following, done)
        player.gain = self.volume()
        player.start()
        player.add(sound, starts, done if more else None)
        player.finish()
        return player

    def plays(self, player) -> bool:
        """Nothing else has taken its place."""
        return player is not None and getattr(self, "_player", None) is player

    def stop_playing(self):
        player, self._player = getattr(self, "_player", None), None
        if player is not None:
            player.stop()

    @staticmethod
    def percent() -> int:
        return max(0, min(100, app_settings().value("practice/volume", 40, int)))

    def volume(self) -> float:
        return (self.percent() / 100) ** 2

    def set_volume(self, percent: int):
        """At once, also for what plays now."""
        app_settings().setValue("practice/volume", percent)
        if getattr(self, "_player", None) is not None:
            self._player.gain = self.volume()
        self.volumeChanged.emit()

    # ---- what was practised: a line for every session, so that nothing old is ever rewritten
    def _read_history(self) -> list:
        try:
            lines = (self.directory / "history.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                entry = json.loads(line)
                if isinstance(entry, dict) and "when" in entry and "id" in entry:
                    out.append(entry)
            except ValueError:
                pass
        return out

    def remember(self, entry: dict):
        entry = {"when": time.time(), **entry}
        self.history.append(entry)
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / "history.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self.historyChanged.emit()

    def close(self):
        self.stop_playing()
        if self.ear is not None:
            self.ear.release(wait=2)
        self.owners.clear()
        self.taps.clear()
        self.wholes.clear()
        self.deaf.clear()
        self.release(None)


def report_entry(kind: str, id_: str, title: str, report, seconds: float, bpm: float, **more) -> dict:
    """What is remembered of a marked session."""
    worst = report.worst_bars()
    r = lambda v: None if v is None else round(v, 4)                                         # noqa: E731
    return {"kind": kind, "id": id_, "title": title, "seconds": round(seconds), "bpm": round(bpm), "notes": r(report.notes), "timing": r(report.timing),
            "overall": r(report.overall), "certainty": r(report.certainty), "targets": len(report.verdicts), "missed": report.count("missed"),
            "wrong": report.count("wrong"), "unsure": report.count("unsure"), "extra": len(report.extras), "mistakes": dict(report.mistakes()),
            "worst": list(worst) if worst else None, **more}
