"""The Editor's list of the presets on the pedal. A click loads a preset; dragging one moves it to another slot."""
from __future__ import annotations

from PySide6.QtCore import QMimeData, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QPainter
from PySide6.QtWidgets import QAbstractItemView, QApplication, QListWidget

from .theme import C

KIND = "application/x-gp100-preset"


class PedalPresets(QListWidget):
    moveAsked = Signal(int, int)                              # from, to

    def __init__(self):
        super().__init__()
        self.setDragDropMode(QAbstractItemView.DropOnly)      # it starts the drag itself: Qt would load the preset first
        self.setDropIndicatorShown(False)
        self.may_move = False
        self.pressed = self.gap = None                        # (item, where) of a click that may become a drag; in front of which row it would drop

    # ---- a click counts when the button is let go: until then it can become a drag
    def mousePressEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        plain = event.button() == Qt.LeftButton and not event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)
        if not self.may_move or item is None or not plain:
            self.pressed = None
            super().mousePressEvent(event)
            return
        self.pressed = item, event.position().toPoint()
        self.setFocus(Qt.MouseFocusReason)

    def mouseMoveEvent(self, event):
        if self.pressed is None:
            super().mouseMoveEvent(event)
            return
        item, start = self.pressed
        if (event.position().toPoint() - start).manhattanLength() >= QApplication.startDragDistance():
            self.pressed = None
            self._drag(item, start)

    def mouseReleaseEvent(self, event):
        if self.pressed is None:
            super().mouseReleaseEvent(event)
            return
        (item, _), self.pressed = self.pressed, None
        self.setCurrentItem(item, self.selectionModel().SelectionFlag.ClearAndSelect)

    # ---- the drag
    def _drag(self, item, start):
        row = self.visualItemRect(item)
        data = QMimeData()
        data.setData(KIND, str(self.row(item)).encode())
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(self.viewport().grab(row))
        drag.setHotSpot(start - row.topLeft())
        drag.exec(Qt.MoveAction)
        self._show_gap(None)

    def gap_at(self, spot: QPoint) -> int:
        index = self.indexAt(spot)
        if index.isValid():
            return index.row() + (spot.y() >= self.visualRect(index).center().y())
        shown = [i for i in range(self.count()) if not self.isRowHidden(i)]
        return shown[-1] + 1 if shown else 0

    def _show_gap(self, gap):
        if gap != self.gap:
            self.gap = gap
            self.viewport().update()

    def _ours(self, event) -> bool:
        return self.may_move and event.source() is self and event.mimeData().hasFormat(KIND)

    def dragEnterEvent(self, event):
        event.setAccepted(self._ours(event))

    def dragMoveEvent(self, event):
        super().dragMoveEvent(event)                          # it scrolls near the edges
        event.setAccepted(self._ours(event))
        self._show_gap(self.gap_at(event.position().toPoint()) if event.isAccepted() else None)

    def dragLeaveEvent(self, event):
        super().dragLeaveEvent(event)
        self._show_gap(None)

    def dropEvent(self, event):
        self._show_gap(None)
        if not self._ours(event):
            event.ignore()
            return
        event.setDropAction(Qt.IgnoreAction)                  # the page shows the new order when the pedal has it
        event.accept()
        self.dropped(int(bytes(event.mimeData().data(KIND))), self.gap_at(event.position().toPoint()))

    def dropped(self, source: int, gap: int):
        target = gap - (gap > source)
        if target != source:
            self.moveAsked.emit(source, target)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.gap is None:
            return
        above = self.gap - 1 if self.gap and not self.isRowHidden(self.gap - 1) else None
        rect = self.visualItemRect(self.item(self.gap if above is None else above))
        y = rect.top() if above is None else rect.bottom()
        QPainter(self.viewport()).fillRect(4, max(0, y - 1), self.viewport().width() - 8, 2, QColor(C["accent"]))

    def keyPressEvent(self, event):
        """Alt + up or down: the preset that plays goes one slot up or down."""
        step = {Qt.Key_Up: -1, Qt.Key_Down: 1}.get(event.key())
        row = self.currentRow()
        if self.may_move and step and event.modifiers() & Qt.AltModifier and row >= 0:
            if 0 <= row + step < self.count():
                self.moveAsked.emit(row, row + step)
            event.accept()
            return
        super().keyPressEvent(event)
