"""Playing freely over chords that go round and round: nothing is recorded and nothing is marked. The neck shows which notes of the scale belong
to the chord that sounds."""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QSpinBox, QVBoxLayout, QWidget

from gp100mods.i18n import tr, trn
from gp100mods.music import jam
from gp100mods.music.theory import SCALES, SHARPS

from .learn_widgets import InstrumentBox, RootBox, Segments, button, scrolled
from .neck import Neck, scale_marks
from .theme import changed
from .widgets import Card, NoWheelComboBox, NoWheelSlider, app_settings, label

AHEAD = 0.8                                    # seconds before its end the next bar is made: as late as is safe, so that a change is heard soon


def shown(name: str) -> str:
    return name.replace("#", "♯").replace("b", "♭")


class JamPage(QWidget):
    back = Signal()
    _starts = Signal(int, float)               # from the player's thread: which start of ours, and when the bar will be heard
    _failed = Signal(int, str)

    def __init__(self, studio):
        super().__init__()
        self.studio, self.player, self.run = studio, None, 0
        self.round, self.at = [], 0                                 # a chord for every bar; the one to be made next
        self.now, self.coming = None, None                          # the chord that sounds, and the one after it when it is made already
        s = app_settings()
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(button("‹ " + tr("All exercises"), self._leave, link=True))
        top.addStretch(1)
        top.addWidget(InstrumentBox(studio))
        v.addLayout(top)
        card = Card()
        card.body.addWidget(label(tr("Play over chords"), role="h1"))
        card.body.addWidget(label(tr("The chords go round and round, and you play what you like: nothing is marked. On the neck the notes of the chord "
                                     "that sounds are bright, the rest of the scale is pale."), muted=True))
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(label(tr("Root"), muted=True, wrap=False))
        self.root = RootBox(s.value("jam/root", "A", str))
        self.root.chosen.connect(lambda _: self._chosen())
        row.addWidget(self.root)
        row.addWidget(label(tr("Scale"), muted=True, wrap=False))
        self.scale = NoWheelComboBox()
        self.scale.setAccessibleName(tr("Scale"))
        for scale in SCALES.values():
            if jam.progressions(scale):
                self.scale.addItem(tr(scale.name), scale.id)
        self.scale.setCurrentIndex(max(0, self.scale.findData(s.value("jam/scale", "minor_pentatonic", str))))
        self.scale.activated.connect(lambda _: self._chosen())
        row.addWidget(self.scale)
        row.addWidget(label(tr("Chords"), muted=True, wrap=False))
        self.chords = NoWheelComboBox()
        self.chords.setAccessibleName(tr("Chords"))
        self.chords.activated.connect(lambda _: self._chosen())
        row.addWidget(self.chords, 1)
        card.body.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(label(tr("Tempo"), muted=True, wrap=False))
        self.tempo = NoWheelSlider(Qt.Horizontal)
        self.bpm = QSpinBox()
        for w in (self.tempo, self.bpm):
            w.setRange(40, 240)
            w.setValue(s.value("jam/bpm", 90, int))
            w.setAccessibleName(tr("Tempo"))
        self.bpm.setSuffix(" BPM")
        self.bpm.setAlignment(Qt.AlignCenter)
        self.bpm.setFixedWidth(100)
        self.tempo.valueChanged.connect(self.bpm.setValue)
        self.bpm.valueChanged.connect(self.tempo.setValue)
        self.bpm.valueChanged.connect(lambda n: app_settings().setValue("jam/bpm", n))
        row.addWidget(self.tempo, 1)
        row.addWidget(self.bpm)
        row.addSpacing(8)
        row.addWidget(label(tr("Bars per chord"), muted=True, wrap=False))
        self.bars = Segments([(1, "1"), (2, "2")], s.value("jam/bars", 1, int))
        self.bars.changed.connect(self._bars_chosen)
        row.addWidget(self.bars)
        row.addSpacing(8)
        self.click = QCheckBox(tr("Metronome"))
        self.click.setChecked(s.value("jam/metronome", True, bool))
        self.click.toggled.connect(lambda on: app_settings().setValue("jam/metronome", on))
        row.addWidget(self.click)
        card.body.addLayout(row)
        self.big, self.next = label("", role="ask", wrap=False), label("", role="h2", wrap=False)
        for w in (self.big, self.next):
            w.setAlignment(Qt.AlignCenter)
            card.body.addWidget(w)
        self.neck = Neck(studio.instrument)
        card.body.addWidget(self.neck)
        self.note = label("", muted=True)
        card.body.addWidget(self.note)
        row = QHBoxLayout()
        self.start_btn = button(tr("Start"), self.toggle, primary=True)
        row.addWidget(self.start_btn)
        row.addStretch(1)
        card.body.addLayout(row)
        v.addWidget(card)
        v.addStretch(1)
        out = QVBoxLayout(self)
        out.setContentsMargins(0, 0, 0, 0)
        out.addWidget(scrolled(inner))

        self._starts.connect(self._bar_starts)
        self._failed.connect(self._player_failed)
        self.feed, self.turn = QTimer(self), QTimer(self)          # the next bar must be made; the bar that was announced is heard
        for timer, call in ((self.feed, self._add), (self.turn, self._heard)):
            timer.setSingleShot(True)
            timer.setTimerType(Qt.PreciseTimer)
            timer.timeout.connect(call)
        studio.volumeChanged.connect(self._volume)
        studio.instrumentChanged.connect(self._instrument_changed)
        changed.signal.connect(self._draw)
        self._chosen(s.value("jam/chords", "", str))

    # ---- choosing: what plays follows with its next bar
    def open(self, root: str = ""):
        if root and root != self.root.root():
            self.root.set_root(root)
            self._chosen()

    def _chosen(self, progression: str | None = None):
        """Another key, scale or progression: it begins with its first chord."""
        scale, root = SCALES[self.scale.currentData()], self.root.root()
        wanted = self.chords.currentData() if progression is None else progression
        self.chords.clear()
        for p in jam.progressions(scale):
            names = [shown(c.name) for c in jam.line(scale, root, p)]
            text = (tr("12-bar blues: {chords}", chords=", ".join(dict.fromkeys(names))) if p == jam.BLUES else
                    tr("Only {chord}", chord=names[0]) if len(p) == 1 else " – ".join(names))
            self.chords.addItem(text, "-".join(map(str, p)))
        self.chords.setCurrentIndex(max(0, self.chords.findData(wanted)))
        s = app_settings()
        for key, value in (("root", root), ("scale", scale.id), ("chords", self.chords.currentData())):
            s.setValue(f"jam/{key}", value)
        self.at = 0
        self._new_round()

    def _bars_chosen(self, bars: int):
        before = app_settings().value("jam/bars", 1, int)
        app_settings().setValue("jam/bars", bars)
        self.at = self.at // before * bars                          # the chord that sounds is not begun anew
        self._new_round()

    def _progression(self) -> tuple:
        return tuple(map(int, self.chords.currentData().split("-")))

    def _new_round(self):
        progression = self._progression()
        self.bars.setEnabled(progression != jam.BLUES and len(progression) > 1)
        self.round = jam.line(SCALES[self.scale.currentData()], self.root.root(), progression, self.bars.value())
        self.at %= len(self.round)
        if self.player is None:
            self._wait()
        else:
            self._show()

    def _wait(self):
        """Nothing plays: show where it will begin."""
        self.now, self.coming, self.at = self.round[0], None, 1 % len(self.round)
        self._show()

    # ---- playing
    def toggle(self):
        if self.player is None:
            self.start()
        else:
            self.stop()

    def start(self):
        self.stop()
        self.studio.performs.emit()                                 # the app's own metronome and drums end
        self.studio.stop_playing()
        self.run += 1
        self.at, run = 0, self.run
        self.player = self.studio.player_class(lambda text: self._failed.emit(run, text), to=self.studio.output())
        self._volume()
        self.note.setText("")
        self.start_btn.setText(tr("Stop"))
        self._add()
        self.player.start()

    def _add(self):
        if self.player is None:
            return
        run, self.coming = self.run, self.round[self.at]
        self.at = (self.at + 1) % len(self.round)
        sound = jam.bar(self.coming, self.bpm.value(), self.click.isChecked())
        self.length = len(sound) / jam.RATE
        self.player.add(sound, lambda when: self._starts.emit(run, when))

    def _bar_starts(self, run, when):
        if run != self.run or self.player is None:                  # of a player that was stopped meanwhile
            return
        self.feed.start(round((self.length - min(AHEAD, self.length / 2)) * 1000))
        self.turn.start(max(0, round((when - time.perf_counter()) * 1000)))

    def _heard(self):
        self.now, self.coming = self.coming, None
        self._show()

    def _volume(self):
        if self.player is not None:
            self.player.gain = self.studio.volume()

    def _player_failed(self, run, text):
        if run == self.run and self.player is not None:
            self.stop()
            self.note.setText(tr(text))

    def stop(self):
        player, self.player = self.player, None
        if player is None:
            return
        self.feed.stop()
        self.turn.stop()
        player.stop()
        self.start_btn.setText(tr("Start"))
        self._wait()

    # ---- showing
    def _show(self):
        ahead = ([self.coming] if self.coming else []) + self.round[self.at:] + self.round[:self.at]
        then = next(((c, n) for n, c in enumerate(ahead, 1) if c != self.now), None)
        self.big.setText(shown(self.now.name))
        self.next.setText(trn(then[1], "{chord} in {n} bar", "{chord} in {n} bars", chord=shown(then[0].name)) if then else "")
        self._draw()

    def _draw(self):
        g = self.studio.instrument
        marks = scale_marks(g, self.root.root(), SCALES[self.scale.currentData()])
        for (string, fret), mark in marks.items():
            mark.dim = g.pitch(string, fret) % 12 not in self.now.classes
        self.neck.show_marks(marks)

    def _instrument_changed(self):
        self.neck.set_instrument(self.studio.instrument)
        self._draw()

    def _leave(self):
        self.stop()
        self.back.emit()

    def hideEvent(self, e):
        self.stop()
        super().hideEvent(e)
