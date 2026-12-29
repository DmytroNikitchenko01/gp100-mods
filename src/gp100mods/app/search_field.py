"""What every search in the app has in common: the field, the picture for "nothing found", and lists in which several things are ticked."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QLineEdit, QListWidget, QPushButton, QVBoxLayout, QWidget

from .widgets import label


class SearchField(QLineEdit):
    """× and the first Esc clear it (the next Esc closes a dialog), Ctrl+F goes to it. With a `list` the arrows move its choice while one goes on
    typing. Enter gives `entered`; where nobody listens it does nothing, above all it presses no OK button."""
    entered = Signal()
    MOVES = {Qt.Key_Down: 1, Qt.Key_Up: -1, Qt.Key_PageDown: 8, Qt.Key_PageUp: -8}

    def __init__(self, hint: str, name: str = "", owner: QWidget | None = None, entries: QListWidget | None = None, enter_passes: bool = False):
        super().__init__()
        self.setPlaceholderText(hint)
        self.setAccessibleName(name or hint)
        self.setClearButtonEnabled(True)
        self.entries, self.enter_passes = entries, enter_passes
        if owner is not None:
            QShortcut(QKeySequence.Find, owner, self.go, context=Qt.WidgetWithChildrenShortcut)

    def go(self):
        self.setFocus(Qt.ShortcutFocusReason)
        self.selectAll()

    def keyPressEvent(self, e):
        key = e.key()
        if key == Qt.Key_Escape and self.text():
            self.clear()
        elif key in self.MOVES and self.entries is not None and not e.modifiers() & Qt.ControlModifier:
            step(self.entries, self.MOVES[key])
        elif key in (Qt.Key_Return, Qt.Key_Enter) and not self.enter_passes:
            self.entered.emit()
        else:
            super().keyPressEvent(e)


def step(entries: QListWidget, by: int):
    """Move the choice by so many entries; headings and hidden ones do not count."""
    rows = [i for i in range(entries.count()) if entries.item(i).flags() & Qt.ItemIsSelectable and not entries.isRowHidden(i)]
    if rows:
        now = entries.currentRow()
        if now in rows and getattr(entries, "tiles", False):
            entries.step_by(by)
            entries.scrollToItem(entries.currentItem())
            return
        at = rows.index(now) + by if now in rows else 0
        entries.setCurrentRow(rows[min(max(at, 0), len(rows) - 1)])
        entries.scrollToItem(entries.currentItem())


class Nothing(QWidget):
    """What stands in the place of an empty list: why it is empty, and the buttons that change it."""

    def __init__(self):
        super().__init__()
        column = QVBoxLayout(self)
        column.addStretch(1)
        self.words = label("", muted=True)
        self.words.setAlignment(Qt.AlignCenter)
        column.addWidget(self.words)
        self.row = QHBoxLayout()
        self.row.setSpacing(8)
        self.row.addStretch(1)
        self.row.addStretch(1)
        column.addSpacing(8)
        column.addLayout(self.row)
        column.addStretch(2)

    def way_out(self, text: str, do) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: do())
        self.row.insertWidget(self.row.count() - 1, button)
        return button

    def text(self) -> str:
        return self.words.text()

    def setText(self, text: str):
        self.words.setText(text)


class TickList(QListWidget):
    """A list in which things are ticked. A click anywhere on a line ticks it, another one takes the tick away, with or without Ctrl. With Shift
    all lines from the last click to this one become like that one. Space does what a click does, Ctrl+A ticks all."""

    def __init__(self):
        super().__init__()
        self.setSelectionMode(QAbstractItemView.NoSelection)      # the ticks are the choice: a second marking beside them only confuses
        self.last = None                                          # the item clicked last: Shift goes from there

    def clear(self):
        self.last = None
        super().clear()

    def rows(self) -> list[int]:
        """The ones that can be ticked: no headings, nothing hidden or switched off."""
        need = Qt.ItemIsUserCheckable | Qt.ItemIsEnabled
        return [i for i in range(self.count()) if self.item(i).flags() & need == need and not self.isRowHidden(i)]

    def tick(self, rows, on: bool):
        for i in rows:
            self.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def click(self, row: int, shift: bool = False):
        rows = self.rows()
        if row not in rows:
            return
        if shift and self.last in rows:
            low, high = sorted((self.last, row))
            self.tick([i for i in rows if low <= i <= high], self.item(self.last).checkState() == Qt.Checked)
        else:
            self.tick([row], self.item(row).checkState() != Qt.Checked)
            self.last = row

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:                           # not to the list itself: it would tick the box a second time
            if item := self.itemAt(e.position().toPoint()):
                self.setCurrentItem(item)
                self.click(self.row(item), bool(e.modifiers() & Qt.ShiftModifier))

    mouseDoubleClickEvent = mousePressEvent

    def mouseReleaseEvent(self, e):
        pass

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.SelectAll):
            self.tick(self.rows(), True)
        elif e.key() == Qt.Key_Space:
            self.click(self.currentRow(), bool(e.modifiers() & Qt.ShiftModifier))
        else:
            super().keyPressEvent(e)
