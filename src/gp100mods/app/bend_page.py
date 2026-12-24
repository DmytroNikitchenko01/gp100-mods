"""Bends and vibrato: the pitch of the string as a line that runs, where it should arrive, and in words what the last one was like."""
from __future__ import annotations

import time
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from gp100mods.i18n import tr, trn
from gp100mods.music import bends
from gp100mods.music.theory import note_name

from .learn_widgets import InstrumentBox, Segments, button, scrolled
from .theme import C, changed
from .widgets import Card, app_settings, label

TARGET = "practice/bend_target"
SECONDS = 6.0                                  # how much of the past the picture shows
BOTTOM = -75                                   # cents
SHOWN = 6                                      # results in the list
ENOUGH = 4                                     # judged notes that make a session worth remembering


def names() -> dict:
    return {100: tr("half tone"), 200: tr("whole tone"), 300: tr("one and a half"), 400: tr("two tones")}


class Curve(QWidget):
    """Time runs to the right; 0 is the note as it was played, so every note starts on the same line."""

    def __init__(self):
        super().__init__()
        self.points = deque(maxlen=round(SECONDS / bends.STEP))        # (time, midi or nan, number of the note)
        self.starts, self.target = {}, bends.NEAREST
        self.setFixedHeight(230)
        self.setAccessibleName(tr("Pitch of the string"))

    def clear(self):
        self.points.clear()
        self.starts.clear()
        self.update()

    def add(self, when, midi, note, start):
        self.points.append((when, midi, note))
        if start is not None:
            self.starts[note] = start
        elif midi == midi:
            self.starts.setdefault(note, midi)
        first = self.points[0][2]
        for n in [n for n in self.starts if n < first]:
            del self.starts[n]
        self.update()

    def area(self) -> QRectF:
        return QRectF(112, 6, self.width() - 118, self.height() - 12)

    def top(self) -> int:
        return 475 if self.target in (bends.NEAREST, 400) else self.target + 150

    def y_of(self, cents) -> float:
        a = self.area()
        return a.bottom() - a.height() * (cents - BOTTOM) / (self.top() - BOTTOM)

    def paintEvent(self, _e):
        p, a = QPainter(self), self.area()
        p.setRenderHint(QPainter.Antialiasing)
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        for cents, name in ((0, tr("the note")), *names().items()):
            if cents > self.top():
                continue
            wanted = cents and cents == self.target
            y = self.y_of(cents)
            if wanted or cents and self.target == bends.NEAREST:
                band = QColor(C["ok"])
                band.setAlphaF(.30 if wanted else .13)
                p.fillRect(QRectF(a.left(), self.y_of(cents + bends.IN_TUNE), a.width(), self.y_of(cents - bends.IN_TUNE) - self.y_of(cents + bends.IN_TUNE)), band)
            p.setPen(QPen(QColor(C["ok"] if wanted else C["border"]), 1.4 if wanted else 1))
            p.drawLine(QPointF(a.left(), y), QPointF(a.right(), y))
            p.setPen(QColor(C["text"] if wanted or not cents else C["muted"]))
            p.drawText(QRectF(0, y - 9, a.left() - 8, 18), Qt.AlignRight | Qt.AlignVCenter, name)
        if not self.points:
            return
        p.setClipRect(a)
        end, path, before = self.points[-1][0], QPainterPath(), None
        for when, midi, note in self.points:
            if midi != midi:
                before = None
                continue
            at = QPointF(a.right() - 6 - (end - when) / SECONDS * a.width(), self.y_of((midi - self.starts[note]) * 100))
            path.lineTo(at) if before == note else path.moveTo(at)
            before = note
        p.setPen(QPen(QColor(C["accent"]), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(path)


def cents(n: float) -> str:
    return trn(round(abs(n)), "{n} cent", "{n} cents")


def seconds(s: float) -> str:
    return tr("{n} s", n=f"{s:.1f}")


def verdict(r: bends.Result) -> tuple:
    """(a few words, the colour's name)."""
    if not r.sure:
        return tr("Not sure"), "muted"
    if r.bend is not None:
        if r.bend.in_tune:
            return tr("Spot on"), "ok"
        text = tr("Too low by {cents}", cents=cents(r.bend.error)) if r.bend.error < 0 else tr("Too high by {cents}", cents=cents(r.bend.error))
        return text, "warn" if abs(r.bend.error) <= bends.CLOSE else "danger"
    return (tr("Even vibrato"), "ok") if r.vibrato.even else (tr("Uneven vibrato"), "danger") if r.vibrato.uneven else (tr("Fairly even vibrato"), "warn")


def details(r: bends.Result) -> list:
    if r.bend is None and r.vibrato is None:
        return [tr("Play one string alone, let the note ring for a moment, then bend it.")]
    out, b, v = [], r.bend, r.vibrato
    if b is not None:
        out.append(tr("{note}, bent by {cents}. The target was a bend of {target}: {name}.", note=note_name(round(r.start)), cents=cents(b.height),
                      target=b.target, name=names()[b.target]))
        if b.before:
            out.append(tr("Bent before the pick and let down."))
        elif b.seconds:
            out.append(tr("Up in {time}.", time=seconds(b.seconds)))
        if b.over > bends.CLOSE:
            out.append(tr("It went {cents} too far first.", cents=cents(b.over)))
        if b.held >= .4:
            out.append(tr("Held steadily for {time}.", time=seconds(b.held)) if b.steady > .85 else tr("It did not stay up there: the pitch moved while you held it."))
    if v is not None:
        out.append(tr("Vibrato: {rate} swings a second, {cents} wide.", rate=f"{v.rate:.1f}", cents=cents(v.width)))
        if v.rate_spread > bends.FAIR:
            out.append(tr("Some swings are faster than others."))
        if v.width_spread > bends.FAIR:
            out.append(tr("Some swings are wider than others."))
    return out


class BendPage(QWidget):
    back = Signal()

    def __init__(self, studio):
        super().__init__()
        self.studio, self.exercise, self.running, self.begun = studio, None, False, False
        self.watch, self.shift, self.results, self.began = None, 0, [], 0.0
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 6, 0)
        v.setSpacing(14)
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(button("‹ " + tr("All exercises"), self._leave, link=True))
        top.addStretch(1)
        top.addWidget(InstrumentBox(studio))
        v.addLayout(top)
        card = Card()
        self.title = label("", role="h1")
        card.body.addWidget(self.title)
        self.about = label("", muted=True)
        card.body.addWidget(self.about)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(label(tr("Bend to"), muted=True, wrap=False))
        target = app_settings().value(TARGET, bends.NEAREST, int)
        self.target = Segments([(bends.NEAREST, tr("the nearest"))] + list(names().items()), target if target in bends.TARGETS else bends.NEAREST)
        self.target.changed.connect(self._target_chosen)
        row.addWidget(self.target)
        row.addStretch(1)
        card.body.addLayout(row)
        self.curve = Curve()
        self.curve.target = self.target.value()
        card.body.addWidget(self.curve)
        self.word = label("", role="h2")
        card.body.addWidget(self.word)
        self.text = label("", muted=True)
        card.body.addWidget(self.text)
        row = QHBoxLayout()
        self.start_btn = button(tr("Start"), self.toggle, primary=True)
        row.addWidget(self.start_btn)
        row.addStretch(1)
        card.body.addLayout(row)
        v.addWidget(card)
        self.before = Card(tr("The last ones"))
        self.lines = []
        for _ in range(SHOWN):
            line = label("", wrap=False)
            line.setTextFormat(Qt.PlainText)
            self.lines.append(line)
            self.before.body.addWidget(line)
        self.before.hide()
        v.addWidget(self.before)
        v.addStretch(1)
        out = QVBoxLayout(self)
        out.setContentsMargins(0, 0, 0, 0)
        out.addWidget(scrolled(inner))
        studio.instrumentChanged.connect(self.stop)
        changed.signal.connect(self._show)

    def open(self, exercise):
        self.stop()
        self.exercise, self.results = exercise, []
        self.title.setText(tr(exercise.title))
        self.about.setText(tr(exercise.about))
        self.curve.clear()
        self.text.setText("")
        self._show()

    def _target_chosen(self, target):
        app_settings().setValue(TARGET, target)
        self.curve.target = target
        self.curve.update()
        if self.watch is not None:
            self.watch.target = target

    # ---- listening
    def toggle(self):
        if self.running:
            self.stop()
        else:
            self.start()

    def start(self):
        self.running, self.begun, self.results, self.began = True, False, [], time.time()
        self.studio.stop_playing()
        self.curve.clear()
        self._show()
        if self.studio.ear is None:
            self._go(None, 0)
        else:
            self.text.setText(tr("Asking the pedal for the dry guitar…"))
            self.studio.ear.borrow(self._go)

    def _go(self, side, shift):
        if not self.running or self.begun:
            return
        self.begun, self.shift = True, shift if side is None else 0
        self.text.setText(tr("Play a note and bend it, or shake it."))
        self.studio.listen(self)
        self.watch = bends.Watch(self.target.value(), self.studio._tracker.lowest)
        self.studio.heard.connect(self._heard)
        self.studio.listeningChanged.connect(self._lost)
        self._lost()                                                   # it may have failed already

    def _lost(self):
        if self.running and self not in self.studio.owners:
            self.stop()
            self.text.setText(self.studio.error)

    def _heard(self, h):
        if not self.running or self.watch is None:                     # still on its way when it was stopped
            return
        result = self.watch.feed(h, self.shift)
        self.curve.add(h.time, h.midi - self.shift if h.midi else float("nan"), self.watch.notes, self.watch.start)
        if result is not None:
            self._judged(result)

    def _judged(self, result):
        self.results.append(result)
        self.text.setText(" ".join(details(result)))
        self._show()

    def stop(self):
        if not self.running:
            return
        self.running = False
        last = self.watch.finish() if self.watch is not None else None
        self.watch = None
        if self.begun:
            self.studio.heard.disconnect(self._heard)
            self.studio.listeningChanged.disconnect(self._lost)
            self.studio.release(self)
        if self.studio.ear is not None:
            self.studio.ear.release()
        self.text.setText("")
        if last is not None:
            self._judged(last)
        elif self.results:
            self.text.setText(" ".join(details(self.results[-1])))
        self._show()
        sure = [r for r in self.results if r.sure]
        if len(sure) >= ENOUGH:
            good = round(sum(r.good for r in sure) / len(sure), 4)
            self.studio.remember({"kind": "exercise", "id": self.exercise.id, "title": self.exercise.title, "seconds": round(time.time() - self.began),
                                  "overall": good, "notes": good, "timing": None, "targets": len(sure)})

    # ---- showing
    def _show(self):
        self.start_btn.setText(tr("Stop") if self.running else tr("Start"))
        word, colour = verdict(self.results[-1]) if self.results else ("", "text")
        self.word.setText(word)
        self.word.setStyleSheet(f"color:{C[colour]}")
        old = self.results[-2:-2 - SHOWN:-1]
        self.before.setVisible(bool(old))
        for line, r in zip(self.lines, old + [None] * SHOWN):
            line.setVisible(r is not None)
            if r is None:
                continue
            word, colour = verdict(r)
            what = [note_name(round(r.start))] if r.start and r.sure else []
            if r.bend is not None and r.sure:
                what.append(names()[r.bend.target])
            line.setText("  ·  ".join([*what, word]))
            line.setStyleSheet(f"color:{C[colour]}")
        self.curve.update()

    def _leave(self):
        self.stop()
        self.back.emit()

    def hideEvent(self, e):
        self.stop()
        super().hideEvent(e)
