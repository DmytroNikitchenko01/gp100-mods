"""How the left bar moves between icons with names beside them and a narrow bar with small names below bigger icons."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QObject, QRectF, QSize, QVariantAnimation, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsOpacityEffect, QPushButton, QSizePolicy, QStyle

from .theme import C

MOVE_MS = 220
TEXT_FROM = .35         # the texts are gone before the bar is this far open, so that nobody sees them cut


class Motion(QObject):
    """Calls `place(openness)` from where the bar is to where it should be, 0 = narrow, 1 = wide."""

    def __init__(self, parent, place, arrived):
        super().__init__(parent)
        self.place, self.arrived, self.at = place, arrived, 1.0
        self.run = QVariantAnimation(self)
        self.run.setEasingCurve(QEasingCurve.OutCubic)
        self.run.valueChanged.connect(self._step)
        self.run.finished.connect(self._end)

    def _step(self, value):
        self.at = float(value)
        self.place(self.at)

    def _end(self):
        self.arrived()

    def go(self, to: float, widget):
        """From wherever it is now: a second press on the way turns it round."""
        self.run.stop()
        if not widget.isVisible() or not widget.style().styleHint(QStyle.SH_Widget_Animation_Duration, None, widget):
            return self.jump(to)                            # the system asks for no animations
        at = self.at
        self.run.blockSignals(True)     # setting up, Qt reports in-between values even while stopped: the bar would jump to them
        self.run.setDuration(max(1, round(MOVE_MS * abs(to - at))))
        self.run.setStartValue(at)
        self.run.setEndValue(float(to))
        self.run.blockSignals(False)
        self.run.start()

    def jump(self, to: float):
        self.run.stop()
        self._step(to)
        self._end()


def seen(openness: float) -> float:
    """Texts come after the room for them and leave before it goes."""
    return max(0.0, min(1.0, (openness - TEXT_FROM) / (1 - TEXT_FROM)))


def fade(widget, openness: float):
    if seen(openness) >= 1:
        if widget.graphicsEffect() is not None:
            widget.setGraphicsEffect(None)
        return
    effect = widget.graphicsEffect()
    if effect is None:
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
    effect.setOpacity(seen(openness))


class NavButton(QPushButton):
    """One place of the menu: its icon with the name beside it, or, in the narrow bar, a tile with a short name below the icon."""
    WIDE, TILE, LOW_TILE = 30, 60, 46                       # heights; the tiles move together in a low window

    def __init__(self, text: str, short: str = ""):
        super().__init__(text)
        self.short, self.openness, self.beside = short or text, 1.0, ()
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Maximum)

    def set_openness(self, openness: float):
        self.openness = openness
        self.updateGeometry()
        self.update()

    def _between(self, narrow, wide):
        return narrow + (wide - narrow) * self.openness

    def sizeHint(self):
        return QSize(60, round(self._between(self.TILE, self.WIDE)))

    def minimumSizeHint(self):
        return QSize(0, round(self._between(self.LOW_TILE, self.WIDE)))

    def _font(self, size: int) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(size)
        font.setWeight(QFont.DemiBold)
        return font

    def short_font(self, width: int) -> QFont:
        """As big as the tile allows: a long word in another language gets smaller, not cut, and the names `beside` it with it."""
        names = {self.short, *(b.short for b in self.beside)}
        for size in (12, 11, 10):
            font = self._font(size)
            if max(map(QFontMetrics(font).horizontalAdvance, names)) <= width:
                break
        return font

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h, on, over = self.width(), self.height(), self.isChecked(), self.underMouse() and self.isEnabled()
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0, 0, w, h), 8, 8)
        if on or over:
            p.fillPath(shape, QColor(C["raised" if on else "card"]))
        if on:
            p.save()
            p.setClipPath(shape)
            p.setOpacity(seen(self.openness))
            p.fillRect(QRectF(0, 0, 3, h), QColor(C["accent"]))
            p.restore()
        size = round(self._between(22, 20))
        x, y = self._between((w - size) / 2, 12), self._between(h / 2 - 19, (h - size) / 2)
        self.icon().paint(p, round(x), round(y), size, size, Qt.AlignCenter, QIcon.Normal if self.isEnabled() else QIcon.Disabled,
                          QIcon.On if on else QIcon.Off)
        p.setPen(QColor(C["disabled"] if not self.isEnabled() else C["text"] if on or over else C["muted"]))
        p.setOpacity(seen(self.openness))
        p.setFont(self._font(13))
        p.drawText(QRectF(x + size + 8, 0, 200, h), Qt.AlignVCenter | Qt.AlignLeft, self.text())
        p.setOpacity(max(0.0, 1 - self.openness / TEXT_FROM))
        p.setFont(self.short_font(w - 4))
        p.drawText(QRectF(0, y + size + 2, w, 18), Qt.AlignCenter, self.short)
        if self.hasFocus():
            p.setOpacity(1)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(C["accent"]), 2))
            p.drawRoundedRect(QRectF(1, 1, w - 2, h - 2), 7, 7)
