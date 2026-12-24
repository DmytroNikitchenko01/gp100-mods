"""How the left bar moves between names and icons only, and the names beside its icons while it is narrow."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QTimer, Qt, QVariantAnimation
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QStyle, QToolTip

MOVE_MS = 220
NAME_MS = 90            # the system waits 0.7 s before it shows a tooltip: too long for icons one is looking for
TEXT_FROM = .35         # the texts are gone before the bar is this far open, so that nobody sees them cut


class Motion(QObject):
    """Calls `place(openness)` from where the bar is to where it should be, 0 = icons only, 1 = with names."""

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
        self.run.setDuration(max(1, round(MOVE_MS * abs(to - self.at))))
        self.run.setStartValue(self.at)
        self.run.setEndValue(float(to))
        self.run.start()

    def jump(self, to: float):
        self.run.stop()
        self._step(to)
        self._end()


def fade(widget, openness: float):
    """Texts come after the room for them and leave before it goes."""
    seen = max(0.0, min(1.0, (openness - TEXT_FROM) / (1 - TEXT_FROM)))
    if seen >= 1:
        if widget.graphicsEffect() is not None:
            widget.setGraphicsEffect(None)
        return
    effect = widget.graphicsEffect()
    if effect is None:
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
    effect.setOpacity(seen)


class Names(QObject):
    """The name of an icon right beside it, at once instead of after the system's pause. `narrow()` tells whether it is needed."""

    def __init__(self, parent, narrow):
        super().__init__(parent)
        self.narrow, self.button = narrow, None
        self.wait = QTimer(self)
        self.wait.setSingleShot(True)
        self.wait.timeout.connect(self._show)

    def add(self, button):
        button.installEventFilter(self)

    def eventFilter(self, button, e):
        kind = e.type()
        if kind == QEvent.Enter and self.narrow():
            self.button = button
            self.wait.start(0 if QToolTip.isVisible() else NAME_MS)     # from one icon to the next without any pause
        elif kind in (QEvent.Leave, QEvent.MouseButtonPress):
            self.wait.stop()
            if self.button is button:
                self.button = None
                QToolTip.hideText()
        elif kind == QEvent.ToolTip and self.narrow():
            return True                                     # it is there already
        return False

    def _show(self):
        b = self.button
        if b is not None and b.toolTip() and self.narrow():
            QToolTip.showText(b.mapToGlobal(QPoint(b.width() + 6, 0)), b.toolTip(), b)
            tip = next((w for w in QApplication.topLevelWidgets() if w.metaObject().className() == "QTipLabel" and w.isVisible()), None)
            if tip is not None:                             # Qt puts it below the point: move it beside the middle of the icon
                tip.move(tip.x(), b.mapToGlobal(QPoint(0, b.height() // 2)).y() - tip.height() // 2)
