"""The list of the presets that go into the update file, slot P01 first: dragged into another order, moved and removed by keys."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem

MOST_ROWS = 8                          # with more presets than this it scrolls


class PresetList(QListWidget):
    """It only shows the names and says what the user wants: the page has the presets, changes them and calls show_names."""
    moveAsked = Signal(list, int)      # these rows, in front of that one (the number of rows = to the end)
    removeAsked = Signal(list)

    def __init__(self):
        super().__init__()
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setUniformItemSizes(True)
        font = self.font()
        font.setFeature(QFont.Tag("tnum"), 1)              # digits of one width: the names stand in one line
        self.setFont(font)
        self.show_names([])

    def rows(self) -> list:
        return sorted(index.row() for index in self.selectedIndexes())

    def show_names(self, names, selected=()):
        """`names` in slot order. `selected`: the rows that are selected afterwards."""
        at = self.verticalScrollBar().value()
        self.clear()
        for i, name in enumerate(names, 1):
            item = QListWidgetItem(f"P{i:02d}   {name}")
            item.setFlags(item.flags() & ~Qt.ItemIsDropEnabled)          # a preset goes between two others, never onto one
            self.addItem(item)
        self.setVisible(bool(names))
        if names:
            self.setFixedHeight(min(len(names), MOST_ROWS) * self.sizeHintForRow(0) + 2 * self.frameWidth())
            self.verticalScrollBar().setValue(at)
        for row in selected:
            self.item(row).setSelected(True)
        if selected:
            self.setCurrentRow(selected[0], self.selectionModel().SelectionFlag.NoUpdate)
            self.scrollToItem(self.item(selected[-1]))
            self.scrollToItem(self.item(selected[0]))

    def dropEvent(self, event):
        """The rows are not moved here, but shown anew by the page. So Qt must not remove the dragged ones: for it nothing was moved."""
        spot = event.position().toPoint()
        index = self.indexAt(spot)
        row = index.row() + (spot.y() >= self.visualRect(index).center().y()) if index.isValid() else self.count()
        event.setDropAction(Qt.IgnoreAction)
        event.accept()
        self.moveAsked.emit(self.rows(), row)

    def keyPressEvent(self, event):
        rows, alt = self.rows(), event.modifiers() & Qt.AltModifier
        if rows and event.key() == Qt.Key_Delete:
            self.removeAsked.emit(rows)
        elif rows and alt and event.key() == Qt.Key_Up:
            self.moveAsked.emit(rows, max(0, rows[0] - 1))
        elif rows and alt and event.key() == Qt.Key_Down:
            self.moveAsked.emit(rows, min(self.count(), rows[-1] + 2))
        else:
            super().keyPressEvent(event)
