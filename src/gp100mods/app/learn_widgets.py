"""Pieces the learning pages share: choosing a key and an instrument, the running tab, the tuner-like needle, chord grips, results."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget)

from gp100mods.i18n import tr, trn
from gp100mods.music import score
from gp100mods.music.fretboard import FRETS, STRINGS, TUNINGS, Instrument
from gp100mods.music.theory import ROOTS, note_name, parse_note

from .look import ToggleRow
from .neck import on
from .theme import C
from .widgets import Card, NoWheelComboBox, label


def heading(title: str, *right) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(10)
    name = label(title, role="h1", wrap=False)
    name.setMinimumHeight(32)                                 # as high as a list to choose from beside it: the page below starts at the same place
    row.addWidget(name)
    row.addStretch(1)
    for w in right:
        row.addWidget(w)
    return row


def scrolled(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setWidget(widget)
    bar_with_gap(area)
    return area


def bar_with_gap(area):
    """The gap beside the cards belongs to the scroll bar: without a bar they reach the edge of the page."""
    area.verticalScrollBar().setStyleSheet("QScrollBar:vertical { width: 14px; margin: 0 0 0 6px; }")


def button(text: str, call=None, primary=False, link=False, tip="") -> QPushButton:
    b = QPushButton(text)
    if primary:
        b.setProperty("primary", True)
    if link:
        b.setProperty("link", True)
    if tip:
        b.setToolTip(tip)
    b.setCursor(Qt.PointingHandCursor)
    if call:
        b.clicked.connect(lambda *_: call())
    return b


class Segments(QWidget):
    """A few choices side by side, one is on."""
    changed = Signal(object)

    def __init__(self, choices, current=None):
        super().__init__()
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(5)
        self.group, self.buttons = QButtonGroup(self), {}
        self.set_choices(choices, current)

    def set_choices(self, choices, current=None):
        """choices: [(value, text)]."""
        for b in self.buttons.values():
            self.group.removeButton(b)
            self.row.removeWidget(b)
            b.hide()
            b.deleteLater()
        self.buttons = {}
        for value, text in choices:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setProperty("chip", True)
            b.setFocusPolicy(Qt.TabFocus)
            b.clicked.connect(lambda _=False, v=value: self.changed.emit(v))
            self.group.addButton(b)
            self.row.addWidget(b)
            self.buttons[value] = b
        if choices:
            self.set_value(current if current in self.buttons else choices[0][0])

    def value(self):
        return next((v for v, b in self.buttons.items() if b.isChecked()), None)

    def set_value(self, value):
        if value in self.buttons:
            self.buttons[value].setChecked(True)


class RootBox(NoWheelComboBox):
    chosen = Signal(str)

    def __init__(self, root="A"):
        super().__init__()
        self.setAccessibleName(tr("Root note"))
        for r in ROOTS:
            self.addItem(r.replace("#", "♯").replace("b", "♭"), r)
        self.setFixedWidth(74)
        self.set_root(root)
        self.activated.connect(lambda _: self.chosen.emit(self.root()))

    def root(self) -> str:
        return self.currentData()

    def set_root(self, root: str):
        self.setCurrentIndex(max(0, self.findData(root)))


class InstrumentBox(QWidget):
    """Which instrument is in the player's hands; the same everywhere in the app."""

    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.box = NoWheelComboBox()
        self.box.setAccessibleName(tr("Instrument"))
        self.box.setMinimumWidth(210)
        self.box.activated.connect(self._chosen)
        row.addWidget(self.box)
        studio.instrumentChanged.connect(self.fill)
        self.fill()

    def fill(self):
        self.box.clear()
        for i in self.studio.instruments:
            self.box.addItem(f"{i.name}  ·  {i.tuning_notes}")
        self.box.insertSeparator(self.box.count())
        self.box.addItem(tr("Instruments and tunings…"))
        self.box.setCurrentIndex(self.studio.index)

    def _chosen(self, i):
        if i < len(self.studio.instruments):
            self.studio.choose(i)
            return
        self.box.setCurrentIndex(self.studio.index)
        InstrumentDialog(self.studio, self.window()).exec()


class InstrumentDialog(QDialog):
    def __init__(self, studio, parent=None):
        super().__init__(parent)
        self.studio = studio
        self.instruments, self.index = list(studio.instruments), studio.index
        self.setWindowTitle(tr("Instruments and tunings"))
        self.resize(620, 480)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(12)
        top = QHBoxLayout()
        self.which = QComboBox()
        self.which.activated.connect(self._pick)
        top.addWidget(self.which, 1)
        top.addWidget(button(tr("New"), self._new))
        self.remove = button(tr("Remove"), self._remove)
        top.addWidget(self.remove)
        v.addLayout(top)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        self.name = QLineEdit()
        self.name.setMaxLength(40)
        self.strings, self.frets = QSpinBox(), QSpinBox()
        self.strings.setRange(STRINGS[0], STRINGS[-1])
        self.frets.setRange(FRETS[0], FRETS[-1])
        self.tuning = NoWheelComboBox()
        for row, (text, w) in enumerate(((tr("Name"), self.name), (tr("Strings"), self.strings), (tr("Frets"), self.frets), (tr("Tuning"), self.tuning))):
            grid.addWidget(label(text, muted=True, wrap=False), row, 0)
            grid.addWidget(w, row, 1)
        grid.setColumnStretch(1, 1)
        v.addLayout(grid)
        v.addWidget(label(tr("Every string, from the lowest. Type a note and its octave, such as E2 or Bb1:"), role="small"))
        self.notes_row = QHBoxLayout()
        self.notes_row.setSpacing(6)
        v.addLayout(self.notes_row)
        self.boxes = []
        self.left = ToggleRow(tr("Left-handed"), tr("Shows the neck mirrored."))
        v.addWidget(self.left)
        self.problem = label("", role="small")
        v.addWidget(self.problem)
        v.addStretch(1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(button(tr("Cancel"), self.reject))
        self.ok = button(tr("Save"), self._save, primary=True)
        foot.addWidget(self.ok)
        v.addLayout(foot)
        self.name.textEdited.connect(self._edited)
        self.strings.valueChanged.connect(self._strings_changed)
        self.frets.valueChanged.connect(self._edited)
        self.tuning.activated.connect(self._tuning_chosen)
        self.left.toggle.clicked.connect(self._edited)
        self._show()

    def _show(self):
        i = self.instruments[self.index]
        self.which.clear()
        self.which.addItems([x.name for x in self.instruments])
        self.which.setCurrentIndex(self.index)
        self.remove.setEnabled(len(self.instruments) > 1)
        for w in (self.strings, self.frets):
            w.blockSignals(True)
        self.name.setText(i.name)
        self.strings.setValue(len(i.strings))
        self.frets.setValue(i.frets)
        for w in (self.strings, self.frets):
            w.blockSignals(False)
        self.left.setChecked(i.left_handed)
        self._show_notes(i.strings)

    def _show_notes(self, notes):
        for b in self.boxes:
            self.notes_row.removeWidget(b)
            b.deleteLater()
        self.boxes = []
        for k, n in enumerate(notes):
            b = QLineEdit(note_name(n))
            b.setMaxLength(4)
            b.setAlignment(Qt.AlignCenter)
            b.setAccessibleName(tr("String {number}", number=len(notes) - k))
            b.textEdited.connect(self._edited)
            self.notes_row.addWidget(b)
            self.boxes.append(b)
        self._show_tuning(tuple(notes))
        self._edited()

    def _show_tuning(self, notes):
        self.tuning.clear()
        known = TUNINGS.get(len(notes), {})
        for name in known:
            self.tuning.addItem(tr(name), name)
        self.tuning.addItem(tr("Own tuning"), "")
        name = next((n for n, t in known.items() if t == notes), "")
        self.tuning.setCurrentIndex(self.tuning.findData(name))

    def _strings_changed(self, n):
        self._show_notes(next(iter(TUNINGS[n].values())))

    def _tuning_chosen(self, _):
        notes = TUNINGS.get(self.strings.value(), {}).get(self.tuning.currentData())
        if notes:
            self._show_notes(notes)

    def _edited(self, *_):
        try:
            notes = tuple(parse_note(b.text()) for b in self.boxes)
            made = Instrument(self.name.text().strip() or tr("Guitar"), notes, self.frets.value(), self.left.isChecked())
        except ValueError:
            self.problem.setText(tr("A string has no valid note. Examples: E2, A2, Bb1, F#1."))
            self.ok.setEnabled(False)
            self.which.setEnabled(False)
            return
        self.problem.setText("")
        self.ok.setEnabled(True)
        self.which.setEnabled(True)
        self.instruments[self.index] = made
        self.which.setItemText(self.index, made.name)
        self._show_tuning(notes)

    def _pick(self, i):
        self.index = i
        self._show()

    def _new(self):
        self.instruments.append(Instrument(tr("Guitar {number}", number=len(self.instruments) + 1)))
        self.index = len(self.instruments) - 1
        self._show()

    def _remove(self):
        del self.instruments[self.index]
        self.index = max(0, self.index - 1)
        self._show()

    def _save(self):
        self.studio.set_instruments(self.instruments, self.index)
        self.accept()


class Needle(QWidget):
    """What the pedal hears: the note, how far from its pitch, how sure."""

    def __init__(self):
        super().__init__()
        self.heard = None
        self.setFixedHeight(64)
        self.setMinimumWidth(260)

    def show_heard(self, heard):
        self.heard = heard
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h, w = self.heard, self.width()
        font = QFont(self.font())
        font.setPixelSize(34)
        font.setBold(True)
        p.setFont(font)
        sounds = h is not None and h.midi
        p.setPen(QColor(C["text"] if sounds else C["off"]))
        p.drawText(QRectF(0, 0, 92, 64), Qt.AlignVCenter | Qt.AlignLeft, note_name(h.note) if sounds else "–")
        a, b, y = 100.0, w - 12.0, 32.0
        middle = (a + b) / 2
        p.setPen(QPen(QColor(C["track"]), 4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(a, y), QPointF(b, y))
        p.setPen(QPen(QColor(C["muted"]), 2))
        p.drawLine(QPointF(middle, y - 9), QPointF(middle, y + 9))
        if not sounds:
            return
        good = abs(h.cents) <= 10
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["ok"] if good else C["warn"]))
        p.drawEllipse(QPointF(middle + h.cents / 50 * (b - a) / 2, y), 7, 7)
        font.setPixelSize(12)
        font.setBold(False)
        p.setFont(font)
        p.setPen(QColor(C["muted"]))
        p.drawText(QRectF(a, 44, b - a, 20), Qt.AlignCenter, tr("{cents} cents  ·  {sure}% sure", cents=f"{h.cents:+.0f}", sure=round(100 * h.clarity)))


def verdict_color(v) -> str:
    if v is None:
        return ""
    if v.result == score.HIT:
        return C["warn"] if v.timing else C["ok"]
    return C["muted"] if v.result == score.UNSURE else C["danger"]


class TabStrip(QWidget):
    """The notes of an exercise as a tab that runs under a fixed line. Marked notes take the colour of their verdict."""
    BEAT, LINE = 74, 17

    def __init__(self):
        super().__init__()
        self.instrument, self.targets, self.verdicts, self.tempos, self.at = Instrument(), [], {}, [(0, 80)], 0.0
        self._show()

    def _show(self):
        self.setFixedHeight(self.LINE * len(self.instrument.strings) + 26)

    def show_targets(self, instrument, targets, tempos):
        self.instrument, self.targets, self.tempos, self.verdicts, self.at = instrument, targets, tempos or [(0, 80)], {}, 0.0
        self._show()
        self.update()

    def set_verdict(self, id_, verdict):
        self.verdicts[id_] = verdict
        self.update()

    def set_position(self, at: float):
        self.at = at
        self.update()

    def _beat(self, time: float) -> float:
        """Time in beats: repeats at another tempo must look the same."""
        beat = 0.0
        for i, (start, bpm) in enumerate(self.tempos):
            end = self.tempos[i + 1][0] if i + 1 < len(self.tempos) else float("inf")
            beat += (min(time, end) - start) * bpm / 60
            if time <= end:
                break
        return beat

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        n, now, x0 = len(self.instrument.strings), self._beat(self.at), min(180.0, self.width() * .22)
        y = lambda s: 13 + self.LINE * (n - 1 - s)                                           # noqa: E731
        p.setPen(QPen(QColor(C["border"]), 1))
        for s in range(n):
            p.drawLine(QPointF(0, y(s)), QPointF(self.width(), y(s)))
        first = int(now - x0 / self.BEAT) - 1
        for beat in range(max(0, first), first + int(self.width() / self.BEAT) + 4):
            x = x0 + (beat - now) * self.BEAT - 15
            p.setPen(QPen(QColor(C["muted"] if beat % 4 == 0 else C["border"]), 1))
            if beat % 4 == 0:
                p.drawLine(QPointF(x, y(n - 1)), QPointF(x, y(0)))
        p.setPen(QPen(QColor(C["accent"]), 2))
        p.drawLine(QPointF(x0, 2), QPointF(x0, y(0) + 11))
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setBold(True)
        p.setFont(font)
        for t in self.targets:
            x = x0 + (self._beat(t.time) - now) * self.BEAT
            if not -20 < x < self.width() + 20:
                continue
            v = self.verdicts.get(t.id)
            color = verdict_color(v)
            sounding = t.time <= self.at < t.time + t.length
            for s, f in t.places:
                box = QRectF(x - 10, y(s) - 8, 20, 16)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(color or (C["accent"] if sounding else C["card"])))
                p.drawRoundedRect(box, 5, 5)
                p.setPen(QColor(on(color or C["accent"]) if color or sounding else C["text"]))
                p.drawText(box, Qt.AlignCenter, str(f))
            if v is not None:                                   # a sign too, for who does not see the colours
                sign = {score.MISSED: "×", score.WRONG: "×", score.UNSURE: "?"}.get(v.result, {"early": "‹", "late": "›"}.get(v.timing, ""))
                p.setPen(QColor(color))
                p.drawText(QRectF(x - 10, y(0) + 8, 20, 14), Qt.AlignCenter, sign)


class Grip(QWidget):
    """A chord diagram."""
    clicked = Signal(object)

    def __init__(self, instrument, shape, root_class: int):
        super().__init__()
        self.instrument, self.shape, self.root_class, self.current = instrument, shape, root_class, False
        n = len(instrument.strings)
        self.setFixedSize(QSize(34 + 14 * (n - 1), 108))
        self.setCursor(Qt.PointingHandCursor)
        frets = dict(shape.places)
        self.setAccessibleName(tr("Chord grip {frets}", frets=" ".join(str(frets.get(s, "x")) for s in range(n))))
        self.setToolTip(" ".join(str(frets.get(s, "x")) for s in range(n)))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.shape)

    def set_current(self, on_):
        self.current = on_
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        n, frets = len(self.instrument.strings), dict(self.shape.places)
        used = [f for f in frets.values() if f]
        base = 1 if not used or max(used) <= 4 else min(used)
        if self.current:
            p.setPen(QPen(QColor(C["accent"]), 1.5))
            p.setBrush(QColor(C["soft"]))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        x = lambda s: 22 + 14 * (n - 1 - s if self.instrument.left_handed else s)            # noqa: E731
        y = lambda f: 24 + 17 * f                                                            # noqa: E731
        p.setPen(QPen(QColor(C["string"]), 1))
        for s in range(n):
            p.drawLine(QPointF(x(s), y(0)), QPointF(x(s), y(4)))
        for f in range(5):
            p.setPen(QPen(QColor(C["text"] if f == 0 and base == 1 else C["string"]), 3 if f == 0 and base == 1 else 1))
            p.drawLine(QPointF(22, y(f)), QPointF(22 + 14 * (n - 1), y(f)))
        font = QFont(self.font())
        font.setPixelSize(10)
        p.setFont(font)
        p.setPen(QColor(C["muted"]))
        if base > 1:
            p.drawText(QRectF(0, y(0), 16, 17), Qt.AlignRight | Qt.AlignVCenter, str(base))
        for s in range(n):
            f = frets.get(s)
            if not f:
                p.setPen(QColor(C["muted"]))
                p.drawText(QRectF(x(s) - 7, 6, 14, 14), Qt.AlignCenter, "×" if f is None else "○")
                continue
            root = self.instrument.pitch(s, f) % 12 == self.root_class
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["accent"] if root else C["text"]))
            p.drawEllipse(QPointF(x(s), y(f - base + .5)), 5.2, 5.2)


MISTAKES = {"missed": "Missed", "a fret beside": "A fret beside", "wrong octave": "Wrong octave", "wrong note": "Wrong note",
            "chord incomplete": "Chord incomplete", "early": "Too early", "late": "Too late", "bend too low": "Bend too low",
            "bend too high": "Bend too high", "cut short": "Cut short", "extra": "Extra notes"}
MISTAKE_TEXTS = [tr("Missed"), tr("A fret beside"), tr("Wrong octave"), tr("Wrong note"), tr("Chord incomplete"), tr("Too early"), tr("Too late"),
                 tr("Bend too low"), tr("Bend too high"), tr("Cut short"), tr("Extra notes")]


def percent(value) -> str:
    return "–" if value is None else f"{round(100 * value)}%"


def bars_text(first: int, last: int) -> str:
    return tr("bar {bar}", bar=first + 1) if first == last else tr("bars {first} to {last}", first=first + 1, last=last + 1)


class Number(QWidget):
    def __init__(self, title: str, tip: str = ""):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.value = label("–", wrap=False)
        self.value.setProperty("role", "number")
        v.addWidget(self.value)
        v.addWidget(label(title, role="small", wrap=False))
        self.setToolTip(tip)

    def set(self, text: str):
        self.value.setText(text)


class ResultCard(Card):
    """What came out of a session: the numbers, what went wrong most, and what to do about it. The buttons belong to the page."""

    def __init__(self):
        super().__init__(tr("Result"))
        row = QHBoxLayout()
        row.setSpacing(28)
        self.numbers = {"overall": Number(tr("Overall"), tr("Seven parts notes, three parts timing")),
                        "notes": Number(tr("Right notes"), tr("Of the notes that could be judged. An extra note costs a third of one.")),
                        "timing": Number(tr("Timing"), tr("The delay of the equipment is measured and taken out")),
                        "missed": Number(tr("Missed")), "wrong": Number(tr("Wrong")), "unsure": Number(tr("Not sure"), tr(
                            "Notes the app could not hear clearly enough. They count neither for nor against you."))}
        for w in self.numbers.values():
            row.addWidget(w)
        row.addStretch(1)
        self.body.addLayout(row)
        self.text = label("")
        self.body.addWidget(self.text)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(8)
        self.body.addLayout(self.buttons)

    def show_report(self, r, bars=True):
        for key in ("overall", "notes", "timing"):
            self.numbers[key].set(percent(getattr(r, key)))
        for key in ("missed", "wrong", "unsure"):
            self.numbers[key].set(str(r.count(key)))
        lines = []
        if r.moved:
            n = abs(r.moved)
            lines.append(trn(n, "You played everything {n} semitone higher than written; that was not counted as a mistake.",
                             "You played everything {n} semitones higher than written; that was not counted as a mistake.") if r.moved > 0 else
                         trn(n, "You played everything {n} semitone lower than written; that was not counted as a mistake.",
                             "You played everything {n} semitones lower than written; that was not counted as a mistake."))
        found = r.mistakes()
        if found:
            lines.append(tr("Most frequent: {what}.", what=", ".join(f"{tr(MISTAKES[k]).lower()} ({n})" for k, n in found[:3])))
        worst = r.worst_bars()
        if bars and worst and len(r.bars) > 2:
            lines.append(tr("Hardest place: {bars}.", bars=bars_text(*worst)))
        if r.overall is not None and r.overall > .95 and not found:
            lines.append(tr("Clean. Time for more speed."))
        if r.count(score.UNSURE) > len(r.verdicts) / 4:
            distorted = any(v.distorted for v in r.verdicts)
            lines.append(tr("A quarter or more could not be judged. For chords with distortion, let the computer record one side of the pedal dry "
                            "(Pedal settings).") if distorted else tr("A quarter or more could not be judged. Is the guitar loud enough?"))
        if not r.judged:
            lines = [tr("Nothing could be judged. Does the pedal hear the guitar?")]
        self.text.setText(" ".join(lines) or trn(len(r.verdicts), "{n} note judged.", "{n} notes judged."))
