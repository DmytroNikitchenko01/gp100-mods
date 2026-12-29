"""How loud the pedal sends the guitar to the computer, and where its tops are cut off: a bar as on a sound card."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QRectF, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from gp100mods.i18n import tr

from .theme import C

CUT = .98               # from here on the tops are cut off. Not 1: Windows holds a shared recording at 0.984
FLOOR, NEAR = -48.0, -6.0                                     # dB: the empty bar; from here on there is little room left
FALL = 24.0             # dB in a second
HOLD_S, CUT_S = 1.5, 2.0                                      # how long the highest mark and the lamp stay
LAMP, GAP = 7, 2


class LevelMeter(QWidget):
    cutChanged = Signal(bool)

    def __init__(self, cut_s: float = CUT_S):
        super().__init__()
        self.cut_s = cut_s
        self.setFixedHeight(6)
        self.setAccessibleName(tr("Level of the guitar from the pedal"))
        self.now = self.highest = FLOOR
        self.cut, self._at, self._high_at, self._cut_at = False, 0.0, 0.0, 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._fall)
        self._tip()

    def show_level(self, peak: float):
        """`peak`: 1 = the end, where the pedal cuts off."""
        now, db = time.monotonic(), max(FLOOR, 20 * math.log10(max(peak, 1e-6)))
        self._fall(now)
        self.now = max(self.now, min(0.0, db))
        if db >= self.highest:
            self.highest, self._high_at = min(0.0, db), now
        if peak >= CUT:
            self._cut_at = now
            self._set_cut(True)
        self.timer.start()
        self.update()

    def clear(self):
        self.timer.stop()
        self.now = self.highest = FLOOR
        self._set_cut(False)
        self.update()

    def _fall(self, now=None):
        now = now or time.monotonic()
        self.now = max(FLOOR, self.now - FALL * min(1.0, now - self._at))
        self._at = now
        if now - self._high_at > HOLD_S:
            self.highest = self.now
        if self.cut and now - self._cut_at > self.cut_s:
            self._set_cut(False)
        if self.now <= FLOOR and not self.cut:
            self.timer.stop()
        self.update()

    def _set_cut(self, cut: bool):
        if cut != self.cut:
            self.cut = cut
            self._tip()
            self.cutChanged.emit(cut)

    def _tip(self):
        self.setToolTip(tr("Too loud: the tops of the sound are cut off, and it crackles. Turn down the VOL of the cabinet or the volume of the preset (P-VOL), "
                           "then turn the guitar up on this computer.") if self.cut else
                        tr("How loud the guitar comes from the pedal. Yellow: little room left. The red lamp at the end: the tops are cut off, and it crackles. "
                           "It works while the guitar plays on this computer."))

    def paintEvent(self, _):
        p = QPainter(self)
        width, height = self.width() - LAMP - GAP, self.height()

        def at(db):
            return width * (db - FLOOR) / -FLOOR
        p.fillRect(QRectF(0, 0, width, height), QColor(C["border"]))
        p.fillRect(QRectF(0, 0, at(min(self.now, NEAR)), height), QColor(C["ok"]))
        if self.now > NEAR:
            p.fillRect(QRectF(at(NEAR), 0, at(self.now) - at(NEAR), height), QColor(C["warn"]))
        if self.highest > FLOOR:
            p.fillRect(QRectF(max(0.0, at(self.highest) - 2), 0, 2, height), QColor(C["text"]))
        p.fillRect(QRectF(width + GAP, 0, LAMP, height), QColor(C["danger"] if self.cut else C["border"]))
