"""The cabinets that come with the app: tick some, and they go into the empty slots of the pedal."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QDialog, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout

from gp100mods.i18n import language, tr

from .widgets import label

FOLDER = Path(__file__).resolve().parents[1] / "data/cabs"
GROUPS = {"guitar": tr("For guitar"), "bass": tr("For bass")}


def ready_cabs() -> list[dict]:
    """name (on the pedal), file, for (guitar or bass), about (in every language)."""
    return json.loads((FOLDER / "cabs.json").read_text(encoding="utf-8"))


class ReadyCabsDialog(QDialog):
    def __init__(self, slots, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Ready-made cabinets"))
        there = {s["name"] for s in slots if s}
        self.free = sum(s is None for s in slots)
        lay = QVBoxLayout(self)
        lay.addWidget(label(tr("Cabinets the 40 of the pedal do not have. They are computed, not recorded from one real cabinet. "
                               "Each takes one of the 20 places for your own cabinets.")))
        self.list = QListWidget()
        self.list.setMinimumHeight(430)
        self.list.setToolTip(tr("Shift and a click: all lines up to there. Ctrl+A: all"))
        group = ""
        for cab in ready_cabs():
            if cab["for"] != group:
                group = cab["for"]
                head = QListWidgetItem(GROUPS[group])
                head.setFlags(Qt.NoItemFlags)
                self.list.addItem(head)
            on_pedal = cab["name"] in there
            item = QListWidgetItem(f"{cab['name']}   {tr('is on the pedal') if on_pedal else cab['about'][language()]}")
            item.setData(Qt.UserRole, cab)
            item.setFlags(Qt.NoItemFlags if on_pedal else Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if on_pedal else Qt.Unchecked)
            self.list.addItem(item)
        self.list.itemChanged.connect(lambda _item: self._count())
        self.list.setSelectionMode(QListWidget.NoSelection)  # the ticks are the choice: a second marking beside them only confuses
        self.last = None                                     # the row ticked last: Shift goes from there
        self.list.viewport().installEventFilter(self)
        self.list.installEventFilter(self)
        lay.addWidget(self.list)
        self.status = label("")
        self.all_btn = QPushButton()
        self.all_btn.setProperty("link", True)
        self.all_btn.setAutoDefault(False)
        self.all_btn.clicked.connect(self._all_or_none)
        under = QHBoxLayout()
        under.addWidget(self.status, 1)
        under.addWidget(self.all_btn)
        lay.addLayout(under)
        lay.addWidget(label("IR: Darwin's Cat, darwinscat.com (CC BY 4.0)", muted=True))
        row = QHBoxLayout()
        self.ok = QPushButton(tr("Put on the pedal"))
        self.ok.setProperty("primary", True)
        self.ok.clicked.connect(self.accept)
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.setMinimumSize(520, lay.heightForWidth(520))    # the texts wrap, so the height follows from the width
        self._count()

    def _rows(self) -> list[int]:
        """The rows that can be ticked: no headings, nothing that is on the pedal already."""
        return [i for i in range(self.list.count()) if self.list.item(i).flags() & Qt.ItemIsUserCheckable]

    def _tick(self, rows, on: bool):
        for i in rows:
            self.list.item(i).setCheckState(Qt.Checked if on else Qt.Unchecked)

    def click(self, row: int, shift: bool = False):
        """A click anywhere on a line ticks it, another one takes the tick away, with or without Ctrl. With Shift all lines from the last
        click to this one become like that one."""
        rows = self._rows()
        if row not in rows:
            return
        if shift and self.last is not None:
            low, high = sorted((self.last, row))
            self._tick([i for i in rows if low <= i <= high], self.list.item(self.last).checkState() == Qt.Checked)
        else:
            self._tick([row], self.list.item(row).checkState() != Qt.Checked)
            self.last = row

    def _all_or_none(self):
        self._tick(self._rows(), not self.chosen())
        self.last = None

    def eventFilter(self, watched, event):
        if watched is self.list.viewport() and event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and event.button() == Qt.LeftButton:
            item = self.list.itemAt(event.position().toPoint())
            if item:
                self.list.setCurrentItem(item)
                self.click(self.list.row(item), bool(event.modifiers() & Qt.ShiftModifier))
            self.list.setFocus()
            return True                                      # the list itself would tick the box a second time
        if watched is self.list.viewport() and event.type() == QEvent.MouseButtonRelease:
            return True
        if watched is self.list and event.type() == QEvent.KeyPress:
            if event.matches(QKeySequence.SelectAll):
                self._tick(self._rows(), True)
                return True
            if event.key() == Qt.Key_Space:
                self.click(self.list.currentRow(), bool(event.modifiers() & Qt.ShiftModifier))
                return True
        return super().eventFilter(watched, event)

    def chosen(self) -> list[dict]:
        items = (self.list.item(i) for i in range(self.list.count()))
        return [i.data(Qt.UserRole) for i in items if i.flags() & Qt.ItemIsUserCheckable and i.checkState() == Qt.Checked]

    def _count(self):
        n = len(self.chosen())
        text = tr("Chosen: {n}. Empty places on the pedal: {free}.", n=n, free=self.free)
        self.status.setText(text + (" " + tr("Untick {n}.", n=n - self.free) if n > self.free else ""))
        self.all_btn.setText(tr("Untick all") if n else tr("Tick all"))
        self.all_btn.setVisible(bool(self._rows()))
        self.ok.setEnabled(0 < n <= self.free)
