"""The cabinets that come with the app: tick some, and they go into the empty slots of the pedal."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QListWidgetItem, QPushButton, QVBoxLayout

from gp100mods.i18n import language, tr

from .search_field import TickList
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
        lay.addWidget(label(tr("Famous cabinets the 40 of the pedal do not have. They are computed from the speaker makers' own curves, so they come close to the real ones "
                               "but are not recordings of them. "
                               "Each takes one of the 20 places for your own cabinets.")))
        self.list = TickList()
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
        self.setMinimumSize(620, lay.heightForWidth(620))    # the texts wrap, so the height follows from the width
        self._count()

    def _all_or_none(self):
        self.list.tick(self.list.rows(), not self.chosen())
        self.list.last = None

    def chosen(self) -> list[dict]:
        items = (self.list.item(i) for i in range(self.list.count()))
        return [i.data(Qt.UserRole) for i in items if i.flags() & Qt.ItemIsUserCheckable and i.checkState() == Qt.Checked]

    def _count(self):
        n = len(self.chosen())
        text = tr("Chosen: {n}. Empty places on the pedal: {free}.", n=n, free=self.free)
        self.status.setText(text + (" " + tr("Untick {n}.", n=n - self.free) if n > self.free else ""))
        self.all_btn.setText(tr("Untick all") if n else tr("Tick all"))
        self.all_btn.setVisible(bool(self.list.rows()))
        self.ok.setEnabled(0 < n <= self.free)
