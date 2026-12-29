"""The order of the pages in the left menu: what is stored, and the rows of App settings that are dragged to change it."""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from gp100mods.i18n import tr

from .theme import C

ORDER = "menu/order"                 # setting: the keys of the movable pages, with commas between them
GRIP_WIDTH = 18


def clean(stored, pages) -> list:
    """`pages` in the stored order. Whatever was stored, each of them comes out exactly once: unknown and doubled ones are dropped,
    missing ones go after the others."""
    if isinstance(stored, str):
        stored = stored.split(",")
    known = [key for key in dict.fromkeys(stored or ()) if key in pages]
    return known + [key for key in pages if key not in known]


class Grip(QWidget):
    """Six dots. Holding them and moving takes the row along."""

    def __init__(self, rows: "MenuRows", key: str):
        super().__init__()
        self.rows, self.key, self.held = rows, key, False
        self.setFixedSize(GRIP_WIDTH, 24)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip(tr("Drag to move (or Alt+Up and Alt+Down)"))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._hold(True)

    def mouseMoveEvent(self, e):                       # not passed on: the page must not scroll with it
        if self.held:
            self.rows.drag(self.key, e.globalPosition().toPoint())

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._hold(False)

    def hideEvent(self, e):
        self._hold(False)                              # the page was left while the button was down
        super().hideEvent(e)

    def _hold(self, on: bool):
        self.held = on
        self.setCursor(Qt.ClosedHandCursor if on else Qt.OpenHandCursor)
        self.rows.mark(self.key, on)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["accent" if self.held else "muted"]))
        for x in (6, 12):
            for y in (6, 12, 18):
                p.drawEllipse(QPointF(x, y), 1.8, 1.8)


class MenuRows(QWidget):
    """A row with a tick box for each page of the menu; the movable ones have a grip and come first."""
    moved = Signal(list)                               # the new order of the movable pages

    def __init__(self, names: dict, order: list):
        """`names`: {key: name of the page}; the keys in `order` are movable."""
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(2)
        self.rows, self.boxes = {}, {}
        for key, name in names.items():
            row = self.rows[key] = QFrame()
            row.setObjectName("menuRow")
            row.setFixedWidth(280)
            h = QHBoxLayout(row)
            h.setContentsMargins(6, 3, 10, 3)
            h.setSpacing(10)
            if key in order:
                h.addWidget(Grip(self, key))
                for keys, step in (("Alt+Up", -1), ("Alt+Down", 1)):
                    QShortcut(QKeySequence(keys), row, context=Qt.WidgetWithChildrenShortcut,
                              activated=lambda key=key, step=step: self.move_row(key, self.order.index(key) + step))
            else:
                h.addSpacing(GRIP_WIDTH + h.spacing())          # its box stays under the others
            box = self.boxes[key] = QCheckBox(name)
            box.setMinimumHeight(24)
            h.addWidget(box)
            h.addStretch(1)                                     # only the box and its name take a click
            self.lay.addWidget(row)
            self.mark(key, False)
        self.order = [key for key in names if key in order]
        self.set_order(order)

    def set_order(self, order: list):
        self.order = list(order)
        for i, key in enumerate(self.order):
            self.lay.removeWidget(self.rows[key])
            self.lay.insertWidget(i, self.rows[key])
        self.lay.activate()                                     # the next move of a drag asks where the rows are
        for above, below in zip(self.order, self.order[1:]):
            QWidget.setTabOrder(self.boxes[above], self.boxes[below])

    def move_row(self, key: str, to: int):
        order = [k for k in self.order if k != key]
        order.insert(max(0, min(to, len(order))), key)
        if order != self.order:
            self.set_order(order)
            self.moved.emit(order)

    def drag(self, key: str, at):
        """The pointer, on the screen, holds this row: it goes after every other row whose middle it has passed."""
        y = self.mapFromGlobal(at).y()
        self.move_row(key, sum(1 for k in self.order if k != key and y > self.rows[k].geometry().center().y()))

    def mark(self, key: str, on: bool):
        self.rows[key].setStyleSheet(f"#menuRow {{ border: 1px solid {C['accent'] if on else 'transparent'}; border-radius: 8px; "
                                     f"background: {C['raised'] if on else 'transparent'}; }}")
