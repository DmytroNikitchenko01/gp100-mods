"""The guitar's neck, drawn. It shows what it is given (marks with a text and a colour, notes that sound now) and says which place was
clicked; what the marks mean is up to the page."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from gp100mods.i18n import tr
from gp100mods.music.fretboard import Instrument
from gp100mods.music.theory import note_name, split

from .theme import C, FAMILY

DOTS = (3, 5, 7, 9, 15, 17, 19, 21, 27, 29)
NOTES, INTERVALS, DEGREES, NOTHING = "notes", "intervals", "degrees", "none"


def interval_color(interval: str) -> str:
    """Thirds, fifths and sevenths keep their colour in every scale and chord; the root has the app's own."""
    degree = (split(interval)[0] - 1) % 7 + 1
    return C["accent"] if degree == 1 else FAMILY[{2: 3, 3: 5, 4: 2, 5: 0, 6: 7, 7: 8}[degree]]


def on(color: str) -> str:
    c = QColor(color)
    return "#101216" if c.red() * .3 + c.green() * .59 + c.blue() * .11 > 140 else "#ffffff"


@dataclass
class Mark:
    text: str = ""
    color: str = ""                  # "" = the accent colour
    root: bool = False               # drawn as a rounded square, so it is found without the colour too
    dim: bool = False                # belongs to the scale but not to the shape that is shown


class Neck(QWidget):
    clicked = Signal(int, int)

    def __init__(self, instrument: Instrument):
        super().__init__()
        self.marks, self.sounding, self.selected = {}, {}, set()
        self.set_instrument(instrument)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_instrument(self, instrument: Instrument):
        self.instrument = instrument
        self.marks, self.sounding, self.selected = {}, {}, set()
        self.setFixedHeight(17 + 31 * len(instrument.strings))
        self.setAccessibleName(tr("Fretboard, tuning {tuning}", tuning=instrument.tuning_notes))
        self.update()

    def sizeHint(self):
        return QSize(900, self.height())

    def show_marks(self, marks: dict):
        self.marks = marks
        self.update()

    def show_sounding(self, places: dict):
        """{(string, fret): 0 to 1}: where the note that sounds now can have been played. 1 = the only place, less = one of several."""
        if places != self.sounding:
            self.sounding = places
            self.update()

    # ---- where things are, for a right-handed neck; `_x` mirrors it
    def _edges(self) -> list[float]:
        """The x of the nut and of every fret. Real frets get closer by a 17th each; that far they would be too narrow to read, so half."""
        n, left, right = self.instrument.frets, 58.0, self.width() - 14.0
        widths = [.972 ** i for i in range(n)]
        scale, x, out = (right - left) / sum(widths), left, [left]
        for w in widths:
            x += w * scale
            out.append(x)
        return out

    def _x(self, x: float) -> float:
        return self.width() - x if self.instrument.left_handed else x

    def _y(self, string: int) -> float:
        return 18 + 31 * (len(self.instrument.strings) - 1 - string)            # the lowest string is at the bottom, as in a tab

    def _place(self, string: int, fret: int, edges) -> QPointF:
        x = 34.0 if fret == 0 else (edges[fret - 1] + edges[fret]) / 2
        return QPointF(self._x(x), self._y(string))

    def _at(self, pos) -> tuple[int, int] | None:
        edges, x = self._edges(), self._x(pos.x())
        string = len(self.instrument.strings) - 1 - round((pos.y() - 18) / 31)
        if not 0 <= string < len(self.instrument.strings) or x > edges[-1]:
            return None
        return string, 0 if x < edges[0] - 6 else max(1, next((f for f, e in enumerate(edges) if x <= e), 1))

    def mousePressEvent(self, e):
        place = self._at(e.position())
        if place and e.button() == Qt.LeftButton:
            self.clicked.emit(*place)

    def mouseMoveEvent(self, e):
        place = self._at(e.position())
        self.setCursor(Qt.PointingHandCursor if place else Qt.ArrowCursor)
        if place:
            midi = self.instrument.pitch(*place)
            QToolTip.showText(e.globalPosition().toPoint(), tr("{note}, string {string}, fret {fret}", note=note_name(midi),
                              string=len(self.instrument.strings) - place[0], fret=place[1]), self)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        g, edges = self.instrument, self._edges()
        n = len(g.strings)
        top, bottom = self._y(n - 1) - 14, self._y(0) + 14
        a, b = sorted((self._x(edges[0]), self._x(edges[-1])))
        wood = QLinearGradient(0, top, 0, bottom)
        wood.setColorAt(0, QColor(C["raised"]))
        wood.setColorAt(1, QColor(C["wood"]))
        p.setPen(Qt.NoPen)
        p.setBrush(wood)
        p.drawRoundedRect(QRectF(a, top, b - a, bottom - top), 4, 4)
        p.setBrush(QColor(C["off"]))
        middle = (top + bottom) / 2
        for f in range(1, g.frets + 1):
            x = self._x((edges[f - 1] + edges[f]) / 2)
            if f % 12 == 0:
                for y in (middle - 31, middle + 31):
                    p.drawEllipse(QPointF(x, y), 4.5, 4.5)
            elif f in DOTS:
                p.drawEllipse(QPointF(x, middle), 4.5, 4.5)
        for f, x in enumerate(edges):
            p.setPen(QPen(QColor(C["muted"] if f == 0 else C["fret"]), 5 if f == 0 else 1.6))
            p.drawLine(QPointF(self._x(x), top + 1), QPointF(self._x(x), bottom - 1))
        small = QFont(self.font())
        small.setPixelSize(10)
        p.setFont(small)
        for s in range(n):
            p.setPen(QPen(QColor(C["string"]), 1 + 2.0 * (n - 1 - s) / max(1, n - 1)))
            y = self._y(s)
            p.drawLine(QPointF(self._x(edges[0] - 8), y), QPointF(self._x(edges[-1]), y))
            p.setPen(QColor(C["muted"]))
            p.drawText(QRectF(self._x(9) - 12, y - 8, 24, 16), Qt.AlignCenter, note_name(g.strings[s], False))
        p.setPen(QColor(C["muted"]))
        for f in range(1, g.frets + 1):
            if f in DOTS or f % 12 == 0 or f == 1:
                p.drawText(QRectF(self._x((edges[f - 1] + edges[f]) / 2) - 15, bottom + 2, 30, 13), Qt.AlignCenter, str(f))
        r = min(11.5, (edges[-1] - edges[-2]) / 2 - 1)
        font = QFont(self.font())
        font.setBold(True)
        for place, m in self.marks.items():
            if place[0] >= n or place[1] > g.frets:
                continue
            at, color = self._place(*place, edges), QColor(m.color or C["accent"])
            if m.dim:
                color.setAlpha(60)
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            box = QRectF(at.x() - r, at.y() - r, 2 * r, 2 * r)
            p.drawRoundedRect(box, 5 if m.root else r, 5 if m.root else r)
            if m.text:
                font.setPixelSize(11 if len(m.text) < 3 and r > 9 else 9)
                p.setFont(font)
                p.setPen(QColor(C["muted"] if m.dim else on(m.color or C["accent"])))
                p.drawText(box.adjusted(-3, 0, 3, 0), Qt.AlignCenter, m.text)
        p.setBrush(Qt.NoBrush)
        for place in self.selected:
            p.setPen(QPen(QColor(C["text"]), 2))
            p.drawEllipse(self._place(*place, edges), r + 2.5, r + 2.5)
        for place, part in self.sounding.items():
            color = QColor(C["ok"])
            glow = QColor(color)
            glow.setAlpha(int(110 * part))
            at = self._place(*place, edges)
            p.setPen(QPen(color, 2.5 if part > .9 else 1.8, Qt.SolidLine if part > .9 else Qt.DashLine))
            p.setBrush(glow)
            p.drawEllipse(at, r + 3, r + 3)


def scale_marks(instrument: Instrument, root: str, notes, labels: str = NOTES, colors: bool = True, shape=None) -> dict:
    """The marks for a scale or chord on the whole neck; with a `shape`, everything outside it is dimmed."""
    names, out = notes.by_pitch(root), {}
    inside = set(shape.places) if shape else None
    for s, open_note in enumerate(instrument.strings):
        for f in range(instrument.frets + 1):
            found = names.get((open_note + f) % 12)
            if not found:
                continue
            interval, note = found
            is_root = split(interval) == (1, 0)
            text = {NOTES: note, INTERVALS: "R" if is_root else interval, DEGREES: str(notes.intervals.index(interval) + 1)}.get(labels, "")
            color = interval_color(interval) if colors or is_root else C["muted"]
            out[(s, f)] = Mark(text, color, is_root, inside is not None and (s, f) not in inside)
    return out
