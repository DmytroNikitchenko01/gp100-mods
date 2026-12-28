"""The Editor's list of the presets on the pedal. A click loads a preset; dragging one moves it to another slot, together with
the others that are chosen."""
from __future__ import annotations

import json

from PySide6.QtCore import QMimeData, QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QPainter
from PySide6.QtWidgets import QAbstractItemView, QApplication, QListWidget

from .theme import C

KIND = "application/x-gp100-preset"


class PedalPresets(QListWidget):
    moveAsked = Signal(list, int)                             # these rows, to this place and those after it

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

    def together(self, row: int) -> list:
        """The chosen rows if this one is among them, or it alone. Hidden rows stay where they are."""
        rows = sorted(self.row(i) for i in self.selectedItems() if not i.isHidden())
        return rows if row in rows else [row]

    # ---- the drag
    def _drag(self, item, start):
        row, rows = self.visualItemRect(item), self.together(self.row(item))
        data = QMimeData()
        data.setData(KIND, json.dumps(rows).encode())
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(self._picture(row, len(rows)))
        drag.setHotSpot(start - row.topLeft())
        drag.exec(Qt.MoveAction)
        self._show_gap(None)

    def _picture(self, row, many: int):
        """What hangs on the mouse: the row, with the number of presets if there are several."""
        picture = self.viewport().grab(row)
        if many > 1:
            p = QPainter(picture)
            p.setRenderHint(QPainter.Antialiasing)
            badge = QRectF(row.width() - 38, (row.height() - 20) / 2, 32, 20)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["accent"]))
            p.drawRoundedRect(badge, 10, 10)
            p.setPen(QColor(C["on_accent"]))
            p.drawText(badge, Qt.AlignCenter, str(many))
            p.end()
        return picture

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
        self.dropped(json.loads(bytes(event.mimeData().data(KIND))), self.gap_at(event.position().toPoint()))

    def dropped(self, rows: list, gap: int):
        start = gap - sum(row < gap for row in rows)
        if rows != list(range(start, start + len(rows))):
            self.moveAsked.emit(rows, start)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.gap is None:
            return
        above = self.gap - 1 if self.gap and not self.isRowHidden(self.gap - 1) else None
        rect = self.visualItemRect(self.item(self.gap if above is None else above))
        y = rect.top() if above is None else rect.bottom()
        QPainter(self.viewport()).fillRect(4, max(0, y - 1), self.viewport().width() - 8, 2, QColor(C["accent"]))

    def keyPressEvent(self, event):
        """Alt + up or down: the preset that plays goes one slot up or down, with the others that are chosen."""
        step = {Qt.Key_Up: -1, Qt.Key_Down: 1}.get(event.key())
        row = self.currentRow()
        if self.may_move and step and event.modifiers() & Qt.AltModifier and row >= 0:
            rows = self.together(row)
            self.dropped(rows, max(0, rows[0] - 1) if step < 0 else min(self.count(), rows[-1] + 2))
            event.accept()
            return
        super().keyPressEvent(event)
