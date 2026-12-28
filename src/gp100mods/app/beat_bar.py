"""Something to play to: a click or a drum rhythm, in the bar below every page.

Where it sounds is not the player's business. The pedal's own drum machine plays the rhythms when the guitar is heard from the pedal; that costs
no power for effects. They are not in what the pedal sends over USB, and they know no tempo but the preset's: so on the computer's headphones,
and with a tempo of one's own, the computer plays the same rhythms (music/beats.py)."""
from __future__ import annotations

import threading
import time

import numpy as np
from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QListView, QListWidget, QListWidgetItem, QPushButton, QSpinBox,
                               QStackedWidget, QVBoxLayout, QWidget)

from gp100mods.editor.protocol import GENRES, STYLES
from gp100mods.i18n import tr
from gp100mods.music import audio, beats, synth

from .output_problem import OutputProblem
from .studio import TO_PEDAL
from .theme import C
from .widgets import NoWheelSlider, app_settings, label

SLOWEST, FASTEST = 30, 250                                    # the pedal's drums end there too
TAPS, TAP_PAUSE_S = 5, 2.2
CLICK = -1                                                    # the source; from 0 on it is an index in STYLES
BARS, PARTS = range(1, 8), range(1, 5)
HERE, PEDAL = "here", "pedal"
SEND_MS = 100
LISTED = [genre for genre in GENRES if genre != "Metro"]      # the pedal's metronomes: the click does that better


class Clicks:
    """Beat after beat, each one made when the one before it ends: so every change is heard at the next beat."""

    def __init__(self, bpm: int, bar: int, parts: int):
        self.bpm, self.bar, self.parts = bpm, bar, parts
        self.beat, self.rest = 0, 0.0
        self.tail = np.zeros(0, np.float32)                   # what still rings of the rhythm before

    def next(self) -> np.ndarray:
        length = 60 / self.bpm * audio.RATE + self.rest
        whole = int(length)
        self.rest = length - whole                            # or it would drift away from the tempo
        parts = self.parts
        out = np.zeros(whole, np.float32)
        for i in range(parts):
            kind = synth.PART if i else synth.ACCENT if self.bar > 1 and self.beat % self.bar == 0 else synth.BEAT
            at = whole * i // parts
            x = synth.loud_click(kind)[:whole - at]
            out[at:at + len(x)] += x
        if len(self.tail):
            rings, self.tail = np.tanh(self.tail[:whole]), self.tail[whole:]
            out[:len(rings)] += rings
        self.beat += 1
        return out


class PlayButton(QPushButton):
    """A triangle, or a square while it plays."""

    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self.setFixedSize(40, 32)
        self.setAccessibleName(tr("Metronome and drums"))
        self.setToolTip(tr("Metronome and drums: play or stop (Space or Ctrl+M)"))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        p.setPen(QColor(C["text"] if self.hasFocus() else C["accent"]))
        p.setBrush(QColor(C["accent"] if on else C["accent_hover"] if self.underMouse() else C["soft"]))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 9, 9)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["on_accent"] if on or self.underMouse() else C["accent"]))
        x, y = self.width() // 2, self.height() // 2
        if on:
            p.drawRoundedRect(x - 5, y - 5, 10, 10, 2, 2)
        else:
            p.drawPolygon([QPoint(x - 4, y - 7), QPoint(x - 4, y + 7), QPoint(x + 7, y)])


def _chip(text, tip, width=0, checkable=False):
    b = QPushButton(text)
    b.setProperty("chip", True)
    b.setProperty("step", True)
    b.setCheckable(checkable)
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    if width:
        b.setFixedWidth(width)
        b.setStyleSheet("padding: 0 2px;")
    return b


class WhereNote(QWidget):
    """While the guitar is heard on the computer: says which side the drums come from. It goes when that is over, or with its button, and then it
    does not say the same again until the app starts anew."""

    def __init__(self):
        super().__init__()
        self.where, self.dismissed = None, set()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.text = label("", role="small", wrap=False)
        row.addWidget(self.text)
        self.close_btn = QPushButton(tr("Dismiss"))
        self.close_btn.setProperty("link", True)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setFocusPolicy(Qt.TabFocus)            # Space stays the beat's
        self.close_btn.clicked.connect(self._dismiss)
        row.addWidget(self.close_btn)
        row.addStretch(1)
        self.hide()

    def tell(self, where):
        """HERE, PEDAL or None = nothing out of the ordinary."""
        if where == self.where:                               # asked twice a second
            return
        self.where = where
        if where == HERE:
            name = audio.default_output_name()
            self.text.setText(tr("Metronome and drums play on this computer, where you hear the guitar: {output}.", output=name) if name else
                              tr("Metronome and drums play on this computer, where you hear the guitar."))
        elif where == PEDAL:
            self.text.setText(tr("The drums play on the pedal: they were started there."))
        self.setVisible(where is not None and where not in self.dismissed)

    def _dismiss(self):
        self.dismissed.add(self.where)
        self.hide()


class BeatBar(QWidget):
    begins = Signal()                                         # the computer plays now: nothing else may send its sound through the effects
    drums = Signal(object)                                    # EditorWorker.set_drums
    say = Signal(str)
    _broken = Signal(object, str)

    def __init__(self):
        super().__init__()
        s = app_settings()
        self.studio = self.player = self.sounds = None
        self.parts_of_valeton = lambda: None                  # valeton.Parts, for the patterns
        self._patterns = None
        self.on, self.where, self.paused = False, None, False
        self._making = threading.Lock()
        self.preset_bpm, self._taps, self._setting = 120, [], False
        self.pedal, self._pending, self._asked = None, {}, 0  # what the pedal said last; what it was not told yet; answers to come
        self.connected = self.by_foot = False                 # by_foot: the drums were started on the pedal
        read = lambda key, default, least, most: min(most, max(least, s.value(f"beat/{key}", default, int)))             # noqa: E731
        self.source = read("source", CLICK, CLICK, len(STYLES) - 1)
        self.style = read("style", 12, 0, len(STYLES) - 1)
        self.bar, self.parts = read("bar", 4, 1, 7), read("parts", 1, 1, 4)
        self.volumes = {True: read("click_volume", 80, 0, 100), False: read("drum_volume", 75, 0, 100)}                  # is it the click?

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        self.play = PlayButton()
        self.play.clicked.connect(self.toggle)
        self.bpm = QSpinBox()
        self.bpm.setRange(SLOWEST, FASTEST)
        self.bpm.setSuffix(tr(" BPM"))
        self.bpm.setFixedWidth(96)
        self.bpm.lineEdit().setTextMargins(8, 0, 0, 0)
        self.bpm.setValue(read("bpm", 120, SLOWEST, FASTEST))
        self.bpm.setAccessibleName(tr("Tempo of the metronome and drums"))
        self.bpm.setToolTip(tr("Tempo of the metronome and drums. The preset does not change (Ctrl+Up, Ctrl+Down: 5 faster or slower)"))
        self.bpm.valueChanged.connect(self._bpm_changed)
        self.bpm.lineEdit().returnPressed.connect(self.bpm.clearFocus)
        self.follow = _chip(tr("The preset's tempo"), tr("The same tempo as the preset, so delays go with the beat"), 0, True)      # in the list
        self.follow.setChecked(s.value("beat/follow", True, bool))
        self.follow.clicked.connect(self._update)
        self.tap = _chip(tr("Tap"), tr("Click it a few times in your tempo (Ctrl+T)"), 44)
        self.tap.pressed.connect(self.tapped)
        self.before = _chip("‹", tr("The rhythm before it (Ctrl+PgUp)"), 24)
        self.name = _chip("", tr("Choose a click or a rhythm"), 132, True)
        self.after = _chip("›", tr("The next rhythm (Ctrl+PgDn)"), 24)
        self.before.clicked.connect(lambda: self.step(-1))
        self.after.clicked.connect(lambda: self.step(1))
        self.volume, self.loud = NoWheelSlider(Qt.Horizontal), NoWheelSlider(Qt.Horizontal)       # in the list, and always in sight in the bar
        for s_ in (self.volume, self.loud):
            s_.setRange(0, 100)
            s_.setAccessibleName(tr("Volume of the metronome and drums"))
            s_.setToolTip(tr("Volume of the metronome and drums"))
            s_.valueChanged.connect(self._volume_changed)
        for w in (self.play, self.bpm, self.tap, self.before, self.name, self.after, self.loud):
            row.addWidget(w)
        self.problem = OutputProblem()                        # the bar shows it above the line
        self.problem.changed.connect(lambda good: good and self._update())
        self.where_note = WhereNote()                         # there too
        self._broken.connect(self._failed)
        self.sender = QTimer(self)
        self.sender.setSingleShot(True)
        self.sender.setInterval(SEND_MS)
        self.sender.timeout.connect(self._send)
        self._show()

    def set_studio(self, studio):
        self.studio = studio
        if studio.computer is not None:
            studio.computer.changed.connect(self._update)     # the guitar is heard somewhere else now: so is the beat

    def set_narrow(self, on: bool, tight: bool = False):
        self.name.setFixedWidth(96 if tight else 104 if on else 132)
        self.loud.setFixedWidth(46 if tight else 52 if on else 70)
        self._show()

    # ---- on and off
    def _begin(self) -> bool:
        """A click needs no pedal that answers, and neither does a rhythm the computer can play."""
        if self.studio is None:
            return False
        if self._engine() == PEDAL and not self.connected:
            self.say.emit(tr("The pedal plays this rhythm: connect it first. To hear the rhythms from this computer, choose Valeton's official update "
                             "file under Firmware: they are in it."))
            self._show()
            return False
        self.on = True
        return True

    def toggle(self, _checked=False):
        if self.on:
            self.stop()
        elif self._begin():
            self._update()

    def stop(self):
        self.on = self.paused = False
        self._update()
        self._send()                                          # at once: the connection may end now

    def let_go(self):
        """The app lets go of the pedal: what the computer plays goes on."""
        if self.where == PEDAL:
            self.leave()

    def leave(self):
        """Silence. Drums that were started with the foot are not the app's to stop."""
        if self.where == PEDAL and self.by_foot:
            self._pending = {}
            self.on, self.where = False, None
            self._show()
        else:
            self.stop()

    def pause(self):
        """The computer's sound goes through the effects now. The pedal's own drums may go on."""
        if self.on and self.where == HERE:
            self.paused = True
            self._update()

    def resume(self):
        if self.paused:
            self.paused = False
            self._update()

    def set_connected(self, on: bool):
        if self.connected and not on:                         # nobody can be told any more
            if self.where == PEDAL:
                self.on, self.where = False, None
            self.sender.stop()
            self.pedal, self._pending, self._asked = None, {}, 0
        self.connected = on
        self._show()

    # ---- who plays
    def patterns(self):
        if self._patterns is None:
            parts = self.parts_of_valeton()
            self._patterns = beats.patterns(parts.section0) if parts else None
        return self._patterns

    def _engine(self) -> str:
        if self.source == CLICK:
            return HERE
        if self.where == PEDAL and self.by_foot:              # started on the pedal: they stay there, also while the guitar is heard here
            return PEDAL
        computer = self.studio.computer
        fits = self.follow.isChecked() or self.pedal is not None and not self.pedal["from_preset"]
        if fits and self.connected and not (computer is not None and computer.on):
            return PEDAL
        return HERE if audio.POSSIBLE and self.patterns() else PEDAL

    def _update(self, _=None):
        """Make everything as it should be now."""
        if self.follow.isChecked() and self.bpm.value() != self.preset_bpm:
            self._setting = True
            self.bpm.setValue(self.preset_bpm)
            self._setting = False
        before, wanted = self.where, self._engine() if self.on and not self.paused else None
        self.where = wanted
        if before == PEDAL and wanted != PEDAL:
            self._tell(on=False)
        if wanted == HERE:
            self._play_here()
        else:
            self._silence()
            self.problem.leave()
            self.problem.hide()
        if wanted == PEDAL:
            tell = {"style": self.source, "volume": min(99, self.volumes[False])}
            if self.pedal is not None and not self.pedal["from_preset"]:
                tell["tempo"] = self.bpm.value()
            known = self.pedal or {}
            tell = {k: v for k, v in tell.items() if {**known, **self._pending}.get(k) != v}
            if before != PEDAL:
                tell["on"], self.by_foot = True, False
            if tell:
                self._tell(**tell)
            if before != PEDAL and self.studio.computer is not None and self.studio.computer.on:
                self.say.emit(tr("The drums play from the pedal's own outputs only. To hear them on this computer too, choose Valeton's official "
                                 "update file under Firmware: the rhythms are in it."))
        self._show()
        self._remember()

    # ---- the pedal's drum machine
    def _tell(self, **change):
        self._pending.update(change)
        if not self.sender.isActive():
            self.sender.start(0 if "on" in change else SEND_MS)
        elif "on" in change:
            self.sender.start(0)

    def _send(self):
        self.sender.stop()
        if self._pending and self.connected:
            change, self._pending = self._pending, {}
            if change.get("on") is False:
                change = {"on": False}                        # what it would play next time is nobody's wish
            self._asked += 1
            self.drums.emit(change)

    def ask(self):
        """Somebody may have used the pedal's own drum screen."""
        if self.connected and not self._asked and not self._pending:
            self._asked += 1
            self.drums.emit({})

    def pedal_said(self, now):
        """`now`: Client.drums(), None = no answer."""
        self._asked = max(0, self._asked - 1)
        if self._asked or self._pending or now is None or not self.connected:
            return                                            # older than what was changed since
        self.pedal = now
        if now["on"] and self.where != PEDAL:                 # started with the foot
            self._silence()
            self.on, self.paused, self.where, self.by_foot = True, False, PEDAL, True
        elif not now["on"] and self.where == PEDAL:
            self.on, self.where = False, None
        if self.where == PEDAL:
            self.source = self.style = now["style"]
            self.volumes[False] = now["volume"]
            if not now["from_preset"] and now["tempo"] != self.bpm.value() and now["tempo"] >= SLOWEST:
                self._setting = True
                self.follow.setChecked(False)
                self.bpm.setValue(now["tempo"])
                self._setting = False
            self._remember()
        self._show()

    # ---- this computer
    def _to_pedal(self) -> bool:
        computer = self.studio.computer
        return not (computer is not None and computer.on) and app_settings().value("practice/output", TO_PEDAL, str) == TO_PEDAL

    def _output(self):
        """Where the guitar is heard."""
        if self._to_pedal():
            return audio.pedal_device()
        computer = self.studio.computer
        return audio.default_output() if computer is not None and computer.on else None

    def _silence(self):
        player, self.player, self.sounds = self.player, None, None
        if player is not None:
            player.stop()

    def _make(self):
        with self._making:                                    # not while the player's thread computes the next beat
            before = self.sounds
            self._make_sounds()
            if before is not None and before is not self.sounds:
                self.sounds.tail = before.tail                # a cymbal of the rhythm before rings on: cut off, it clicks

    def _make_sounds(self):
        if self.source == CLICK:
            if not isinstance(self.sounds, Clicks):
                self.sounds = Clicks(self.bpm.value(), self.bar, self.parts)
            self.sounds.bar, self.sounds.parts = self.bar, self.parts
        else:
            pattern = self.patterns()[self.source]
            if not isinstance(self.sounds, beats.Groove) or self.sounds.pattern is not pattern:
                self.sounds = beats.Groove(pattern, self.bpm.value())
        self.sounds.bpm = self.bpm.value()

    def _play_here(self):
        running = self.player is not None
        # where the sound goes changes only with this switch; asking the system about it at every turn of a knob would be slow
        way = self._to_pedal(), self.studio.computer is not None and self.studio.computer.on
        if running and way == self.player.way:
            self._make()
            self.player.gain = self._gain()
            return
        self._silence()
        self.begins.emit()
        if self._to_pedal():
            if not self.problem.check():
                return                                        # it asks again by itself
        else:
            self.problem.leave()
            self.problem.hide()
            self.problem.good = True
        self._make()
        player = self.player = self.studio.player_class(lambda text: self._broken.emit(player, text), to=self._output())
        player.way, player.gain = way, self._gain()

        def more():
            with self._making:
                sound = self.sounds.next() if self.player is player and self.sounds is not None else None
            if sound is not None:
                player.add(sound, done=more)
        player.start()
        more()

    def _failed(self, player, text):
        if player is self.player:
            self.stop()
            self.say.emit(tr(text))

    def _gain(self) -> float:
        return (self.volumes[self.source == CLICK] / 100) ** 2

    # ---- what the player asks for
    def choose(self, source: int):
        """A click or a rhythm; it plays at once."""
        self.source = source
        if source != CLICK:
            self.style = source
        if self.on or self._begin():
            self._update()
        else:
            self._remember()

    def step(self, by: int):
        """The next one of its kind, also while nothing plays."""
        if self.source == CLICK:
            self.bar = (self.bar - 1 + by) % len(BARS) + 1
        else:
            kin = [i for i, (genre, _) in enumerate(STYLES) if genre == STYLES[self.source][0]]
            self.source = self.style = kin[(kin.index(self.source) + by) % len(kin)]
        self._update()

    def set_bar(self, bar: int, parts: int):
        self.bar, self.parts = bar, parts
        self._update()

    def set_preset_tempo(self, bpm: int):
        if bpm != self.preset_bpm:
            self.preset_bpm = bpm
            if self.follow.isChecked():
                self._update()

    def faster(self, by: int):
        self.bpm.setValue(self.bpm.value() + by)

    def _bpm_changed(self, _value):
        if not self._setting:                                 # by hand: its own tempo from now on
            self.follow.setChecked(False)
            if self.pedal is not None and self.pedal["from_preset"]:
                self.by_foot = False                          # the pedal cannot play another tempo than the preset's
            self._update()

    def tapped(self):
        now = time.monotonic()
        if self._taps and now - self._taps[-1] > TAP_PAUSE_S:
            self._taps = []
        self._taps = [*self._taps, now][-TAPS:]
        if len(self._taps) > 1:
            self.follow.setChecked(False)
            self.bpm.setValue(round(60 * (len(self._taps) - 1) / max(.01, now - self._taps[0])))
            self._update()

    def _volume_changed(self, value):
        if not self._setting:
            self.volumes[self.source == CLICK] = value
            self._update()

    # ---- how it looks
    def title(self) -> str:
        if self.source == CLICK:
            return tr("Click") + (f" {self.bar}/4" if self.bar > 1 else "") + (f" ×{self.parts}" if self.parts > 1 else "")
        genre, name = STYLES[self.source]
        return name if name.split()[0] == genre else f"{genre} · {name}"

    def _show(self):
        self.play.setChecked(self.on)
        computer = self.studio.computer if self.studio is not None else None
        odd = self.on and self.connected and computer is not None and computer.on
        self.where_note.tell(self.where if odd and (self.where == HERE or self.by_foot) else None)
        text = self.title()
        self.name.setText(self.name.fontMetrics().elidedText(text, Qt.ElideRight, self.name.width() - 14))
        self.name.setToolTip(text + "\n" + tr("Choose a click or a rhythm"))
        self._setting = True
        for s in (self.volume, self.loud):
            if not s.isSliderDown():
                s.setValue(self.volumes[self.source == CLICK])
        self._setting = False
        if getattr(self, "panel", None) is not None:
            self.panel.show_choice()

    def _remember(self):
        s = app_settings()
        for key, value in (("source", self.source), ("style", self.style), ("bar", self.bar), ("parts", self.parts), ("bpm", self.bpm.value()),
                           ("follow", self.follow.isChecked()), ("click_volume", self.volumes[True]), ("drum_volume", self.volumes[False])):
            if s.value(f"beat/{key}") != value:
                s.setValue(f"beat/{key}", value)


class BeatPanel(QFrame):
    """Clicks and rhythms to choose from, their volume, and whose tempo they have. It lies over the page and stays open: one click after the
    other, and the knobs go on working."""
    W, H = 500, 264

    def __init__(self, bar: BeatBar, page: QWidget):
        super().__init__(page)
        self.bar = bar
        bar.panel = self
        self.setObjectName("card")
        self.setFixedSize(self.W, self.H)
        column = QVBoxLayout(self)
        column.setContentsMargins(10, 10, 10, 10)
        column.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(8)
        column.addLayout(row, 1)
        self.kinds = QListWidget()
        self.kinds.setFixedWidth(118)
        self.kinds.setAccessibleName(tr("Kind of beat"))
        self.kinds.addItem(tr("Click"))
        for genre in LISTED:
            self.kinds.addItem(genre)
        self.kinds.setStyleSheet("QListWidget::item { padding: 3px 8px; }")
        row.addWidget(self.kinds)
        self.pages = QStackedWidget()
        row.addWidget(self.pages, 1)
        click = QWidget()
        lay = QVBoxLayout(click)
        lay.setContentsMargins(0, 2, 0, 0)
        self.groups = []
        for title, values, text in ((tr("Beats in a bar"), BARS, lambda n: "–" if n == 1 else str(n)), (tr("Clicks in a beat"), PARTS, str)):
            lay.addWidget(label(title, role="small", wrap=False))
            group, grid = QButtonGroup(self), QGridLayout()
            grid.setSpacing(5)
            for i, n in enumerate(values):
                b = _chip(text(n), tr("No accent") if values is BARS and n == 1 else f"{title}: {n}", 0, True)
                b.setStyleSheet("padding: 5px 2px;")
                group.addButton(b, n)
                grid.addWidget(b, 0, i)
            group.idClicked.connect(self._click_chosen)
            self.groups.append(group)
            lay.addLayout(grid)
            lay.addSpacing(6)
        lay.addStretch(1)
        self.pages.addWidget(click)
        self.lists = []
        for genre in LISTED:
            names = GENRES[genre]
            box = QListWidget()
            box.setAccessibleName(genre)
            box.setViewMode(QListView.IconMode)
            box.setMovement(QListView.Static)
            box.setResizeMode(QListView.Adjust)
            box.setUniformItemSizes(True)
            box.setGridSize(QSize(94, 29))
            box.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            box.setStyleSheet("QListWidget::item { padding: 3px 6px; }")
            first = next(i for i, (other, _) in enumerate(STYLES) if other == genre)
            for i, name in enumerate(names):
                item = QListWidgetItem(name)
                item.setData(Qt.UserRole, first + i)
                item.setSizeHint(QSize(90, 26))
                box.addItem(item)
            box.itemClicked.connect(lambda item: self.bar.choose(item.data(Qt.UserRole)))
            box.itemActivated.connect(lambda item: self.bar.source != item.data(Qt.UserRole) and self.bar.choose(item.data(Qt.UserRole)))
            self.lists.append(box)
            self.pages.addWidget(box)
        close = QPushButton("✕")
        close.setProperty("help", True)
        close.setToolTip(tr("Close"))
        close.setAccessibleName(tr("Close"))
        close.clicked.connect(self.hide)
        row.addWidget(close, 0, Qt.AlignTop)
        below = QHBoxLayout()
        below.setSpacing(10)
        below.addWidget(label(tr("Volume"), role="small", wrap=False))
        below.addWidget(bar.volume, 1)
        below.addSpacing(10)
        below.addWidget(bar.follow)
        column.addLayout(below)
        self.kinds.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.kinds.itemClicked.connect(lambda _i: self.kinds.currentRow() == 0 and self.bar.source != CLICK and self.bar.choose(CLICK))
        bar.name.clicked.connect(lambda on: self.setVisible(on))
        self.hide()
        self.show_choice()

    def showEvent(self, e):
        super().showEvent(e)
        source = self.bar.source
        genre = STYLES[source][0] if source != CLICK else None
        self.kinds.setCurrentRow(1 + LISTED.index(genre) if genre in LISTED else 0)
        self.place()
        self.raise_()
        self.kinds.setFocus()
        self.show_choice()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.bar.name.setChecked(False)

    def place(self):
        """Above its button if there is no room below."""
        name, over = self.bar.name, self.parentWidget()
        at = name.mapTo(over, QPoint(0, 0))
        y = at.y() + name.height() + 6
        if y + self.H > over.height():
            y = at.y() - self.H - 14
        self.move(max(0, min(at.x(), over.width() - self.W)), max(0, y))

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(e)

    def _click_chosen(self, _id):
        self.bar.set_bar(self.groups[0].checkedId(), self.groups[1].checkedId())
        if self.bar.source != CLICK or not self.bar.on:
            self.bar.choose(CLICK)

    def show_choice(self):
        """Mark what plays."""
        for group, n in zip(self.groups, (self.bar.bar, self.bar.parts)):
            group.button(n).setChecked(True)
        for box in self.lists:
            box.clearSelection()
            for i in range(box.count()):
                if box.item(i).data(Qt.UserRole) == self.bar.source:
                    box.setCurrentItem(box.item(i))
                    box.scrollToItem(box.item(i))
