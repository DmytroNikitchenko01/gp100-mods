"""Tooltips that are never in the way.

Qt's own tooltip is a window that lies right under the mouse: it covers what one is about to press and swallows the click, more so the larger
the interface is scaled, and while one was shown a moment ago the next comes without any delay. These come only when the mouse rests, stand
beside the control instead of on it, let every click through, go away as soon as the mouse moves on, and after a click stay away until
the mouse has left the control."""
from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QAbstractItemView, QApplication, QLabel, QWidget
from shiboken6 import isValid

from .theme import C

REST_MS, STAY_MS = 600, 9000                                  # since the mouse stopped. Qt asks after 700, or at once when it follows another tip
MOVED, GAP, WIDEST = 10, 8, 360                               # pixels
USES = (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.Wheel)
LOOK_MS = 60


def place(size, control: QRect, window: QRect) -> QPoint:
    """Above the control: the hand usually goes on downwards. Else below, else beside it; inside the window if it has the room."""
    x = max(window.left() + 4, min(control.center().x() - size.width() // 2, window.right() - 4 - size.width()))
    if control.top() - GAP - size.height() >= window.top():
        return QPoint(x, control.top() - GAP - size.height())
    if control.bottom() + GAP + size.height() <= window.bottom():
        return QPoint(x, control.bottom() + GAP)
    y = max(window.top(), min(control.center().y() - size.height() // 2, window.bottom() - size.height()))
    left = control.left() - GAP - size.width()
    return QPoint(left if left >= window.left() else control.right() + GAP, y)


class Tips(QObject):
    """Installed on the application. Tooltips are given with setToolTip() as everywhere."""

    def __init__(self, app: QApplication):
        super().__init__(app)
        self.label = QLabel(None, Qt.ToolTip | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus | Qt.FramelessWindowHint)
        self.label.setAttribute(Qt.WA_ShowWithoutActivating)
        self.label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.label.setObjectName("tip")
        self.owner = self.area = self.at = None               # the widget, its part with this tip (global), where the mouse was
        self.text, self.used, self.used_area = "", set(), QRect()       # used: what was clicked, until the mouse leaves used_area
        self.rest = QTimer(self, singleShot=True)
        self.after, self.stopped = REST_MS, 0.0               # when the mouse was last seen somewhere else
        self.rest.timeout.connect(self.show)
        self.stay = QTimer(self, singleShot=True, interval=STAY_MS)
        self.stay.timeout.connect(self.hide)
        self.last = self.under = None
        self.eyes = QTimer(self, interval=LOOK_MS)
        self.eyes.timeout.connect(self.look)
        self.eyes.start()

    def look(self):
        """Watch what lies under the mouse. Not with an event filter on the application: that one also gets the events of objects that the web
        engine has only half built, and PySide dies of asking them what they are."""
        at = QCursor.pos()
        if self.owner is not None and (not self.area.contains(at) or (at - self.at).manhattanLength() > MOVED
                                       or QApplication.activeWindow() is None):
            self.hide()
        if self.used and not self.used_area.contains(at):
            self.used.clear()
        if at == self.last:
            return
        self.last, self.stopped = at, time.monotonic()
        w = QApplication.widgetAt(at)
        if w is None or w is self.under:
            return
        self.under = w
        try:
            self.watch(w.window())
        except RuntimeError:                                  # it was deleted meanwhile: look again when the mouse moves
            self.under = None

    def watch(self, window: QWidget):
        for w in window.findChildren(QWidget):                # a second time does no harm
            if w.toolTip() or isinstance(w, QAbstractItemView):
                (w.viewport() if isinstance(w, QAbstractItemView) else w).installEventFilter(self)

    def eventFilter(self, obj, e):
        if not isValid(self.label):                           # the app is closing
            return False
        kind = e.type()
        if kind == QEvent.ToolTip:
            return isinstance(obj, QWidget) and self._asked(obj, e)
        if kind in (QEvent.Hide, QEvent.Leave) and obj is self.owner:
            self.hide()
        elif kind in USES and isinstance(obj, QWidget):
            text = self.text if self.owner is not None else obj.toolTip()
            if text and obj.isEnabled() and not obj.property("help"):
                self.used = {text}
                self.used_area = QRect(self.area) if self.owner is not None else QRect(obj.mapToGlobal(QPoint(0, 0)), obj.size())
            self.hide()
        return False

    def _asked(self, w, e) -> bool:
        area, text = QRect(w.mapToGlobal(QPoint(0, 0)), w.size()), w.toolTip()
        view = w.parent()
        if isinstance(view, QAbstractItemView) and view.viewport() is w:
            index = view.indexAt(e.pos())
            text = index.data(Qt.ToolTipRole) or text if index.isValid() else text
            if index.isValid():
                part = view.visualRect(index)
                area = QRect(w.mapToGlobal(part.topLeft()), part.size())
        if not text or w.property("help"):
            return False                                      # a parent's; a "?" shows its own
        if (self.owner is not w or self.text != text) and (w.isEnabled() is False or text not in self.used):
            self.hide()
            self.owner, self.text, self.area, self.at = w, text, area, e.globalPos()
            self.wait()
        return True

    def wait(self):
        """Show it when the mouse has rested long enough, counted from when it stopped and not from when Qt asked."""
        self.rest.start(max(1, round(self.after - (time.monotonic() - self.stopped) * 1000)))

    def show(self):
        w = self.owner
        try:
            if w is None or not w.isVisible() or not self.area.contains(QCursor.pos()) or QApplication.mouseButtons() != Qt.NoButton:
                return self.hide()
            window = w.window()
        except RuntimeError:                                  # it was deleted meanwhile
            return self.hide()
        self.label.setStyleSheet(f"QLabel {{ background: {C['raised']}; color: {C['text']}; border: 1px solid {C['border']}; padding: 6px 8px; }}")
        self.label.setMinimumSize(0, 0)                       # the last tip's size
        self.label.setMaximumSize(WIDEST, 16777215)
        self.label.setWordWrap(False)
        self.label.setText(self.text)
        size = self.label.sizeHint()
        if size.width() > WIDEST:
            self.label.setWordWrap(True)
            size = QSize(WIDEST, self.label.heightForWidth(WIDEST))
        self.label.setFixedSize(size)
        self.label.move(place(self.label.size(), self.area, QRect(window.mapToGlobal(QPoint(0, 0)), window.size())))
        self.label.show()
        self.label.raise_()
        self.stay.start()

    def hide(self):
        self.rest.stop()
        self.stay.stop()
        self.owner = None
        self.label.hide()
