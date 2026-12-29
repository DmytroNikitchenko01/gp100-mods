"""The frequencies of the pedal's sound behind all effects, live under the signal chain, to build presets with eyes and ears."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from gp100mods.i18n import tr
from gp100mods.music import spectrum
from gp100mods.music.spectrum import CENTRES, HIGH, LOW, ZONES, Spectrum, decibels

from .level_meter import CUT
from .theme import C
from .widgets import Card, app_settings, label

PICTURES_MS = 40
LOW_CARD, HIGH_CARD = 150, 320                     # pixels: beside the knobs, or to look closely
OCTAVES = np.log2(CENTRES / LOW)                 # where each point lies from the left
SPAN = 60                                        # dB from top to bottom
NAMES = {"rumble": tr("Rumble"), "low": tr("Low end"), "mud": tr("Mud"), "middle": tr("Mids"), "bite": tr("Bite"), "harsh": tr("Harshness"), "fizz": tr("Fizz")}
ADVICE = {
    "rumble": tr("Try a low cut in the EQ."),
    "low": tr("Try less bass on the amp."),
    "mud": tr("Try less low mids in the EQ, or less gain."),
    "middle": tr("Try less mids on the amp."),
    "bite": tr("Try less treble or presence on the amp."),
    "harsh": tr("Try a high cut in the EQ, or another cabinet."),
    "fizz": tr("Try a high cut in the EQ, or less gain."),
}


def hertz(f: float) -> str:
    return tr("{n} kHz", n=f"{f / 1000:.1f}") if f >= 1000 else tr("{n} Hz", n=int(round(f, -1)) if f >= 100 else round(f))


class Curves(QWidget):
    """A point for every 24th of an octave. Filled: now. Line: the last seconds. Dashed: the held sound. Upright lines: where a cabinet cuts."""

    def __init__(self):
        super().__init__()
        self.now = self.average = self.held = None                  # power per band
        self.top, self.at = -10, None
        self.cuts = []                                              # (name, hertz, text) of a cabinet's Low Cut and Hi Cut
        self.setFixedHeight(LOW_CARD)
        self.setMouseTracking(True)
        self.setAccessibleName(tr("Spectrum of the sound"))

    def show_curves(self, now, average, held):
        self.now, self.average, self.held = now, average, held
        loudest = max((float(decibels(c).max()) for c in (now, average, held) if c is not None), default=-10)
        if loudest > self.top - 3 or loudest < self.top - 25:
            self.top = max(-60, int(np.ceil((loudest + 5) / 10) * 10))
        self.update()

    def show_cuts(self, cuts):
        if cuts != self.cuts:
            self.cuts = cuts
            self.update()

    def cut_lines(self) -> list:
        """(x, where its words go, the words): on the side that is taken away, or on the other one where that is too narrow."""
        a, words, rows, lines = self.area(), self.fontMetrics(), {}, []
        for name, f, text in self.cuts:
            if LOW <= f <= HIGH:
                x, wide, row = self.x_of(f), words.horizontalAdvance(f"{name} {text}") + 10, rows.get(name, 0)
                rows[name] = row + 1
                left = x - wide if name == "Low Cut" and x - wide >= a.left() or x + wide > a.right() else x
                lines.append((x, QRectF(left, a.bottom() - 17 * (row + 1), wide, 16), f"{name} {text}"))
        return lines

    def area(self) -> QRectF:
        return QRectF(34, 19, self.width() - 40, self.height() - 37)

    def x_of(self, f):
        a = self.area()
        return a.left() + a.width() * np.log2(f / LOW) / np.log2(HIGH / LOW)

    def y_of(self, db):
        a = self.area()
        return a.top() + a.height() * min(1.0, max(0.0, (self.top - db) / SPAN))

    def mouseMoveEvent(self, e):
        self.at = e.position().x()
        self.update()

    def leaveEvent(self, _e):
        self.at = None
        self.update()

    def _path(self, power) -> QPainterPath:
        a, path = self.area(), QPainterPath()
        across = a.left() + a.width() * OCTAVES / np.log2(HIGH / LOW)                            # x_of and y_of for all points at once
        down = a.top() + a.height() * np.clip((self.top - decibels(power)) / SPAN, 0.0, 1.0)
        points = list(zip(across.tolist(), down.tolist()))
        path.moveTo(*points[0])
        for x, y in points[1:]:
            path.lineTo(x, y)
        return path

    def paintEvent(self, _e):
        p, a = QPainter(self), self.area()
        p.setRenderHint(QPainter.Antialiasing)
        font = p.font()
        font.setPixelSize(11)
        p.setFont(font)
        muted, grid = QColor(C["muted"]), QColor(C["border"])
        for i, (name, low, high) in enumerate(ZONES):
            box = QRectF(self.x_of(low), a.top(), self.x_of(high) - self.x_of(low), a.height())
            if i % 2:
                p.fillRect(box, QColor(C["raised"]))
            p.setPen(muted)
            p.drawText(QRectF(box.left() - 10, 0, box.width() + 20, 18), Qt.AlignCenter, NAMES[name])
        for db in range(self.top, self.top - SPAN - 1, -20):
            p.setPen(grid)
            p.drawLine(QPointF(a.left(), self.y_of(db)), QPointF(a.right(), self.y_of(db)))
            p.setPen(muted)
            p.drawText(QRectF(0, self.y_of(db) - 8, 29, 16), Qt.AlignRight | Qt.AlignVCenter, str(db))
        for f in (50, 100, 200, 500, 1000, 2000, 5000, 10000):
            p.drawText(QRectF(self.x_of(f) - 25, a.bottom() + 2, 50, 16), Qt.AlignCenter, f"{f // 1000}k" if f >= 1000 else str(f))
        p.setClipRect(a)
        if self.now is not None:
            path = self._path(self.now)
            path.lineTo(self.x_of(CENTRES[-1]), a.bottom())
            path.lineTo(self.x_of(CENTRES[0]), a.bottom())
            fill = QColor(C["accent"])
            fill.setAlphaF(.28)
            p.fillPath(path, fill)
        lines = self.average, self.held
        if self.held is not None:                                   # two lines full of peaks cannot be compared: the shape of the sound instead
            lines = tuple(None if x is None else spectrum.smooth(x) for x in lines)
        for power, pen in ((lines[1], QPen(QColor(C["text"]), 1.6, Qt.DashLine)), (lines[0], QPen(QColor(C["accent"]), 2))):
            if power is not None:
                p.setPen(pen)
                p.drawPath(self._path(power))
        for x, box, text in self.cut_lines():
            p.setPen(QPen(QColor(C["warn"]), 1.4))
            p.drawLine(QPointF(x, a.top()), QPointF(x, a.bottom()))
            p.drawText(box, Qt.AlignCenter, text)
        if self.at is not None and a.left() <= self.at <= a.right():
            f = LOW * 2 ** ((self.at - a.left()) / a.width() * np.log2(HIGH / LOW))
            i = int(np.abs(CENTRES - f).argmin())
            text = [hertz(CENTRES[i])]
            for name, power in ((tr("on average"), lines[0]), (tr("held"), lines[1])):
                if power is not None:
                    text.append(tr("{name} {n} dB", name=name, n=f"{decibels(power[i]):.0f}"))
            p.setPen(muted)
            p.drawLine(QPointF(self.at, a.top()), QPointF(self.at, a.bottom()))
            text = "  ·  ".join(text)
            wide = p.fontMetrics().horizontalAdvance(text) + 16
            box = QRectF(min(self.at + 8, a.right() - wide) if self.at < a.center().x() else max(a.left(), self.at - 8 - wide), a.top() + 4, wide, 20)
            p.fillRect(box, QColor(C["card"]))
            p.setPen(QColor(C["text"]))
            p.drawText(box, Qt.AlignCenter, text)


class SpectrumCard(Card):
    """Listens only while it is open and seen: a pedal that sends its sound has less power for effects."""

    def __init__(self, sound):
        super().__init__()
        self.sound, self.studio, self.position, self.preset = sound, None, -1, ""      # sound: ComputerSound, which knows the side with the effects
        self.cuts = lambda: []                       # asked for every picture: so no way to turn a knob can be forgotten
        self.spectrum, self.held, self.held_name = Spectrum(), None, ""
        self.layout().setContentsMargins(14, 8, 14, 8)
        self.body.setSpacing(4)
        self.curves = Curves()
        self.body.addWidget(self.curves)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.text = label("", role="small")
        row.addWidget(self.text, 1)
        self.level = label("", role="small", wrap=False)
        self.level.setToolTip(tr("The loudest peak that the pedal sends to the computer. 0 dB is the end: above it the sound breaks up"))
        self.level.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.level.setMinimumWidth(84)
        row.addWidget(self.level)
        self.hold = QPushButton()
        self.hold.setToolTip(tr("Keeps this curve as a dashed line: then turn a knob or choose another preset and see the difference"))
        self.hold.clicked.connect(self._hold)
        row.addWidget(self.hold)
        self.larger = QPushButton()
        self.larger.setCheckable(True)
        self.larger.toggled.connect(self._size)
        self.larger.setChecked(app_settings().value("editor/large_frequencies", False, type=bool))
        self._size(self.larger.isChecked())
        row.addWidget(self.larger)
        self.body.addLayout(row)
        self.timer = QTimer(self)
        self.timer.setInterval(PICTURES_MS)
        self.timer.timeout.connect(self._look)
        self.hide()
        self._words()

    def _size(self, large):
        app_settings().setValue("editor/large_frequencies", large)
        self.curves.setFixedHeight(HIGH_CARD if large else LOW_CARD)
        self.larger.setText(tr("Smaller") if large else tr("Larger"))

    def set_studio(self, studio):
        self.studio = studio
        studio.listeningChanged.connect(self._words)

    def set_open(self, on: bool):
        self.setVisible(on)

    def set_preset(self, position: int, name: str):
        if position != self.position:
            self.position = position
            self.spectrum.reset()
        self.preset = f"P{position + 1:02d} {name}".strip()

    # ---- listening
    def showEvent(self, e):
        super().showEvent(e)
        if self.studio is not None and self not in self.studio.owners:
            self.spectrum = Spectrum()
            self.studio.listen(self, whole=self.spectrum.feed, pitch=False)
            self.timer.start()
            self._words()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.stop()

    def stop(self):
        self.timer.stop()
        if self.studio is not None:
            self.studio.release(self)

    def _look(self):
        s = self.spectrum
        self.curves.show_cuts(self.cuts())
        s.side = self.sound.sides
        if s.look():
            self.curves.show_curves(s.now, s.average, self.held)
            self._words()

    # ---- the held sound
    def _hold(self):
        if self.held is not None:
            self.held, self.held_name = None, ""
        elif self.spectrum.average is not None:
            self.held, self.held_name = self.spectrum.average, self.preset
            self.spectrum.reset()
        self.curves.show_curves(self.spectrum.now, self.spectrum.average, self.held)
        self._words()

    # ---- in words
    def _words(self):
        s, bad = self.spectrum, self.studio is not None and bool(self.studio.error) and self not in self.studio.owners
        self.hold.setText(tr("Hold") if self.held is None else tr("Let go"))
        self.hold.setEnabled(self.held is not None or s.average is not None)
        self.text.setText(self.studio.error if bad else self.words())
        self.text.setStyleSheet(f"color:{C['danger']}" if bad else "")
        peak, cut = float(20 * np.log10(max(s.peak / self.sound.ceiling, 1e-4))), s.peak / self.sound.ceiling >= CUT
        self.level.setText(tr("Too loud: turn the preset volume down") if cut else tr("Peak {n} dB", n=round(peak)) if s.peak > .001 else "")
        self.level.setStyleSheet(f"color:{C['danger']}" if cut else "")

    def words(self) -> str:
        s = self.spectrum
        if self.sound.all_dry:
            return tr("The pedal sends the guitar without effects. Choose “The guitar with effects” under Pedal settings to see the preset.")
        if not s.settled:
            return tr("Play for a few seconds, the way you want to use this sound.")
        if self.held is None:
            found = spectrum.stands_out(s.average)
            if found is None:
                return tr("Balanced: nothing stands out in what you play.")
            zone = ZONES[spectrum.zone_of(found[0])][0]
            return tr("{where} stands out by {n} dB ({zone}).", where=hertz(found[0]), n=round(found[1]), zone=NAMES[zone]) + " " + ADVICE[zone]
        louder, zones = spectrum.compare(s.average, self.held)
        parts = [tr("{n} dB louder", n=round(louder)) if louder > 0 else tr("{n} dB quieter", n=round(-louder))] if abs(louder) >= 1 else []
        parts += [tr("{name} {n} dB", name=NAMES[z[0]], n=f"{d:+.0f}") for z, d, much in zip(ZONES, zones, spectrum.decibels(spectrum.zone_powers(s.average)))
                  if abs(d) >= 1.5 and much > spectrum.decibels(s.average.sum()) - 35]
        name = self.held_name or tr("the held sound")
        return tr("Against {name}: {what}.", name=name, what=", ".join(parts) if parts else tr("the same"))
