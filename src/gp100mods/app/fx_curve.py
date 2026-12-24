"""Drawing curves for the effect builder: the picture inside a block and the window to draw it (points, bends, pencil, ready-made shapes)."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import QButtonGroup, QComboBox, QDialog, QHBoxLayout, QMenu, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from gp100mods.fxbuilder.compile import MAX_POINTS, normalise_points, points_at
from gp100mods.i18n import tr, trn

from . import theme
from .widgets import label

C = theme.C
STRAIGHT = [[0.0, 0.0], [1.0, 1.0]]
PENCIL_STEPS = 64                    # the pencil draws on this many steps, then the line is thinned out to at most MAX_POINTS

CURVE_SHAPES = {
    "Fall": [[0, 1], [1, 0]],
    "Rise": [[0, 0], [1, 1]],
    "Pluck": [[0, 0], [0.03, 1, -0.8], [1, 0]],
    "Swell": [[0, 0, 0.6], [0.7, 1], [1, 1]],
    "Pump": [[0, 0, -0.5], [0.6, 1], [1, 1]],
    "Triangle": [[0, 0], [0.5, 1], [1, 0]],
    "Chop": [[0, 1], [0.5, 1], [0.5, 0], [1, 0]],
    "Gallop": [[0, 1], [0.375, 1], [0.375, 0], [0.5, 0], [0.5, 1], [0.625, 1], [0.625, 0], [0.75, 0], [0.75, 1], [0.875, 1], [0.875, 0], [1, 0]],
    "Stairs": [[0, 0.25], [0.25, 0.25], [0.25, 0.5], [0.5, 0.5], [0.5, 0.75], [0.75, 0.75], [0.75, 1], [1, 1]],
}
SHAPER_SHAPES = {
    "Clean": STRAIGHT,
    "Soft clip": [[0, 0.05], [0.25, 0.1, 0.4], [0.5, 0.5, -0.4], [0.75, 0.9], [1, 0.95]],
    "Hard clip": [[0, 0.1], [0.35, 0.1], [0.65, 0.9], [1, 0.9]],
    "One-sided": [[0, 0.3], [0.4, 0.3], [0.5, 0.5], [0.8, 0.95, -0.4], [1, 1]],
    "Fold": [[0, 0.7], [0.2, 0.05], [0.35, 0.05], [0.65, 0.95], [0.8, 0.95], [1, 0.3]],
    "Dead zone": [[0, 0], [0.45, 0.5], [0.55, 0.5], [1, 1]],
    "Octave up": [[0, 1], [0.5, 0], [1, 1]],
    "Stairs": [[0, 0], [0.2, 0], [0.2, 0.25], [0.4, 0.25], [0.4, 0.5], [0.6, 0.5], [0.6, 0.75], [0.8, 0.75], [0.8, 1], [1, 1]],
}


def has_curve(node: dict) -> bool:
    """The block shows a drawn curve (a shaper only when it is set to "drawn")."""
    return node["type"] == "curve" or (node["type"] == "shaper" and int(round(node["params"].get("curve", 0))) == 3)


def points_of(node: dict) -> list:
    return [list(p) for p in (node.get("points") or STRAIGHT)]


def curve_path(points: list, r: QRectF) -> QPainterPath:
    stored = normalise_points(points, "curve")
    path = QPainterPath()
    xs = sorted({i / 120 for i in range(121)} | {p[0] / 65535 for p in stored})
    jumps = {a[0]: a[1] for a, b in zip(stored, stored[1:]) if a[0] == b[0]}      # draw the wall of a jump
    first = {}
    for x, y, _b in stored:
        first.setdefault(x, y)
    for k, x in enumerate(xs):
        at = int(x * 65535 + 0.5)
        ys = ([first[at] / 65535] if at in jumps else []) + [points_at(stored, x)]
        for y in ys:
            pt = QPointF(r.left() + x * r.width(), r.bottom() - y * r.height())
            path.moveTo(pt) if path.elementCount() == 0 else path.lineTo(pt)
    return path


def paint_curve(p: QPainter, r: QRectF, points: list, color: QColor, both_ways: bool, width=1.8):
    """The line and a soft fill; `both_ways` (a shaper) fills from the middle: up and down are plus and minus."""
    path = curve_path(points, r)
    base = r.center().y() if both_ways else r.bottom()
    area = QPainterPath(path)
    area.lineTo(r.right(), base)
    area.lineTo(r.left(), base)
    area.closeSubpath()
    fill = QColor(color)
    fill.setAlphaF(0.18)
    p.fillPath(area, fill)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPath(path)


def thin_out(points: list, limit: int = MAX_POINTS) -> list:
    """Fewest points that still look like the drawn line (Ramer-Douglas-Peucker, coarser until it fits)."""
    def keep(a, b, tol):
        (x0, y0), (x1, y1) = points[a][:2], points[b][:2]
        far, at = 0.0, None
        for i in range(a + 1, b):
            x, y = points[i][:2]
            d = abs(y - (y0 + (y1 - y0) * (x - x0) / (x1 - x0))) if x1 > x0 else 0.0
            if d > far:
                far, at = d, i
        return [] if at is None or far <= tol else keep(a, at, tol) + [at] + keep(at, b, tol)
    tol = 0.012
    while True:
        idx = [0] + keep(0, len(points) - 1, tol) + [len(points) - 1]
        if len(idx) <= limit:
            return [list(points[i][:2]) for i in idx]
        tol *= 1.4


class CurveCanvas(QWidget):
    """Points: drag to move, click the background to add, double-click or right-click to remove. The small ring on a line bends it."""
    edited = Signal(list, bool)            # points, True while a drag goes on
    released = Signal()

    PAD = 16

    def __init__(self, block: str, both_ways: bool):
        super().__init__()
        self.block, self.both_ways = block, both_ways
        self.points = [list(p) for p in STRAIGHT]
        self.snap = 0                      # grid steps from left to right, 0 = free
        self.pencil = False
        self._drag = None                  # ("point", i) | ("bend", i, y, bend) | ("pencil", samples, last)
        self._hover = None
        self.setMinimumSize(420, 240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

    @property
    def color(self) -> QColor:
        from .fx_graph_view import block_color
        return block_color(self.block)

    # ---- places
    def area(self) -> QRectF:
        return QRectF(self.rect()).adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)

    def to_px(self, x, y) -> QPointF:
        r = self.area()
        return QPointF(r.left() + x * r.width(), r.bottom() - y * r.height())

    def from_px(self, pos) -> tuple[float, float]:
        r = self.area()
        x = min(1.0, max(0.0, (pos.x() - r.left()) / r.width()))
        y = min(1.0, max(0.0, (r.bottom() - pos.y()) / r.height()))
        if self.snap and not self.pencil:
            x, y = round(x * self.snap) / self.snap, round(y * 8) / 8
        return round(x, 4), round(y, 4)

    def bend_px(self, i) -> QPointF | None:
        """Where the ring of the line from point i sits; None when the line is flat, a jump, or too short to grab."""
        a, b = self.points[i], self.points[i + 1]
        if (self.to_px(*b[:2]).x() - self.to_px(*a[:2]).x()) < 34 or abs(a[1] - b[1]) < 0.02:
            return None
        x = (a[0] + b[0]) / 2
        return self.to_px(x, points_at(normalise_points(self.points, "curve"), x))

    def hit(self, pos):
        best, found = 12.0, None
        for i, p in enumerate(self.points):
            d = self.to_px(*p[:2]) - pos
            dist = math.hypot(d.x(), d.y())
            if dist < best:
                best, found = dist, ("point", i)
        if found is None:
            for i in range(len(self.points) - 1):
                at = self.bend_px(i)
                if at is not None and math.hypot((at - pos).x(), (at - pos).y()) < 10:
                    return ("bend", i)
        return found

    def set_points(self, points: list):
        if self._drag is None:
            self.points = [list(p) for p in points]
            self.update()

    # ---- mouse
    def mousePressEvent(self, e):
        pos = e.position()
        found = None if self.pencil else self.hit(pos)
        if e.button() == Qt.RightButton:
            if found and found[0] == "point":
                self.remove(found[1])
            elif found:
                self._set_bend(found[1], 0.0, False)
            return
        if e.button() != Qt.LeftButton:
            return
        if self.pencil:
            stored = normalise_points(self.points, "curve")
            samples = [[i / PENCIL_STEPS, points_at(stored, i / PENCIL_STEPS)] for i in range(PENCIL_STEPS + 1)]
            self._drag = ("pencil", samples, None)
            self._stroke(pos)
        elif found and found[0] == "bend":
            i = found[1]
            self._drag = ("bend", i, pos.y(), self.points[i][2] if len(self.points[i]) > 2 else 0.0)
        elif found:
            self._drag = found
        elif len(self.points) < MAX_POINTS:
            x, y = self.from_px(pos)
            i = next((k for k, p in enumerate(self.points) if p[0] > x), len(self.points) - 1)
            self.points.insert(max(1, i), [x, y])
            self._drag = ("point", max(1, i))
            self.edited.emit(self.points, True)
        self.update()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._drag is None:
            self._hover = None if self.pencil else self.hit(pos)
            self.setCursor(Qt.CrossCursor if self.pencil or self._hover is None else Qt.SizeVerCursor if self._hover[0] == "bend" else Qt.PointingHandCursor)
            self.update()
        elif self._drag[0] == "pencil":
            self._stroke(pos)
        elif self._drag[0] == "bend":
            _, i, y0, bend = self._drag
            rising = self.points[i + 1][1] >= self.points[i][1]
            move = (pos.y() - y0) / max(1.0, self.area().height()) * 2.5
            self._set_bend(i, bend + (move if rising else -move), True)
        else:
            i = self._drag[1]
            x, y = self.from_px(pos)
            last = len(self.points) - 1
            x = 0.0 if i == 0 else 1.0 if i == last else min(max(x, self.points[i - 1][0]), self.points[i + 1][0])
            self.points[i][:2] = [x, y]
            self.edited.emit(self.points, True)
            self.update()

    def mouseReleaseEvent(self, e):
        if self._drag is None or e.button() != Qt.LeftButton:
            return
        if self._drag[0] == "pencil":
            self.points = thin_out(self._drag[1])
            self.edited.emit(self.points, True)
        self._drag = None
        self.released.emit()
        self.update()

    def mouseDoubleClickEvent(self, e):
        found = None if self.pencil else self.hit(e.position())
        if e.button() == Qt.LeftButton and found and found[0] == "point":
            self.remove(found[1])
        elif e.button() == Qt.LeftButton and found:
            self._set_bend(found[1], 0.0, False)
        else:
            self.mousePressEvent(e)

    def remove(self, i):
        if 0 < i < len(self.points) - 1:                    # the ends stay
            del self.points[i]
            self._hover = None
            self.edited.emit(self.points, False)
            self.update()

    def _set_bend(self, i, bend, dragging):
        bend = round(min(1.0, max(-1.0, bend)), 2)
        self.points[i][2:] = [bend] if bend else []
        self.edited.emit(self.points, dragging)
        self.update()

    def _stroke(self, pos):
        """Every step between the last mouse place and this one takes the line's height, however fast the mouse goes."""
        _, samples, last = self._drag
        x, y = self.from_px(pos)
        k = round(x * PENCIL_STEPS)
        k0, y0 = last if last else (k, y)
        for j in range(min(k0, k), max(k0, k) + 1):
            samples[j][1] = round(y if k == k0 else y0 + (y - y0) * (j - k0) / (k - k0), 4)
        self._drag = ("pencil", samples, (k, y))
        self.points = thin_out(samples)
        self.edited.emit(self.points, True)
        self.update()

    # ---- picture
    def paintEvent(self, _e):
        p = QPainter(self)
        from .fx_graph_view import ink
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(C["border"]), 1))
        p.setBrush(QColor(C["input"]))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        r = self.area()
        steps = self.snap or 8
        for i in range(steps + 1):
            p.setPen(QPen(ink(34 if i * 2 == steps or i in (0, steps) else 14), 1))
            p.drawLine(QPointF(r.left() + i * r.width() / steps, r.top()), QPointF(r.left() + i * r.width() / steps, r.bottom()))
        for i in range(9):
            p.setPen(QPen(ink(34 if i in (0, 4, 8) else 14), 1))
            p.drawLine(QPointF(r.left(), r.top() + i * r.height() / 8), QPointF(r.right(), r.top() + i * r.height() / 8))
        p.setPen(QColor(C["muted"]))
        across, up = (tr("input"), tr("output")) if self.both_ways else (tr("time"), tr("value"))
        p.drawText(r.adjusted(0, 0, -8, -6), Qt.AlignRight | Qt.AlignBottom, across + " →")
        p.drawText(r.adjusted(0, 6, -8, 0), Qt.AlignRight | Qt.AlignTop, up + " ↑")
        paint_curve(p, r, self.points, self.color, self.both_ways, 2.6)
        if self.pencil:
            return
        for i in range(len(self.points) - 1):
            at = self.bend_px(i)
            if at is not None:
                hot = self._hover == ("bend", i) or (self._drag and self._drag[:2] == ("bend", i))
                p.setPen(QPen(self.color, 1.6))
                p.setBrush(self.color if hot else QColor(C["input"]))
                p.drawEllipse(at, 4.5 if hot else 3.5, 4.5 if hot else 3.5)
        for i, pt in enumerate(self.points):
            hot = self._hover == ("point", i) or self._drag == ("point", i)
            p.setPen(QPen(QColor(C["bg"]), 2))
            p.setBrush(QColor(C["text"]) if hot else self.color)
            p.drawEllipse(self.to_px(*pt[:2]), 7.5 if hot else 6, 7.5 if hot else 6)


class CurveDialog(QDialog):
    """The drawing window. It stays open next to the canvas; every change is in the effect at once (Ctrl+Z undoes)."""

    def __init__(self, page, nid):
        super().__init__(page)
        self.page, self.nid = page, nid
        node = page.graph.node(nid)
        shaper = node["type"] == "shaper"
        self.setWindowTitle(tr("Draw the distortion") if shaper else tr("Draw the curve"))
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(640, 430)
        v = QVBoxLayout(self)
        v.setSpacing(8)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.tools = QButtonGroup(self)
        self.points_btn, self.pencil_btn = QPushButton(tr("Points")), QPushButton(tr("Pencil"))
        for b, tip in ((self.points_btn, tr("Click to add a point, drag to move it, double-click to remove it. Drag a small ring to bend the line.")),
                       (self.pencil_btn, tr("Draw the line freehand."))):
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setAutoDefault(False)
            b.setStyleSheet(f"QPushButton:checked {{ border: 1px solid {C['accent']}; color: {C['accent']}; }}")
            self.tools.addButton(b)
            bar.addWidget(b)
        self.points_btn.setChecked(True)
        bar.addStretch(1)
        self.snap_text = label(tr("Grid"), role="small", wrap=False)
        bar.addWidget(self.snap_text)
        self.snap = QComboBox()
        for n in (0, 4, 6, 8, 12, 16):
            self.snap.addItem(tr("Off") if n == 0 else trn(n, "{n} step", "{n} steps"), n)
        self.snap.setToolTip(tr("Points jump to the grid"))
        bar.addWidget(self.snap)
        self.shapes = SHAPER_SHAPES if shaper else CURVE_SHAPES
        shapes = QPushButton(tr("Shapes"))
        shapes.setAutoDefault(False)
        self.menu = QMenu(shapes)
        for name in self.shapes:
            self.menu.addAction(tr(name), lambda n=name: self.use_shape(n))
        self.menu.addSeparator()
        self.menu.addAction(tr("Flip left and right"), lambda: self.flip(True))
        self.menu.addAction(tr("Flip up and down"), lambda: self.flip(False))
        shapes.setMenu(self.menu)
        bar.addWidget(shapes)
        v.addLayout(bar)
        self.canvas = CurveCanvas(node["type"], shaper)
        v.addWidget(self.canvas, 1)
        foot = QHBoxLayout()
        self.hint = label("", role="small", wrap=False)
        foot.addWidget(self.hint, 1)
        close = QPushButton(tr("Close"))
        close.setAutoDefault(False)
        close.clicked.connect(self.close)
        foot.addWidget(close)
        v.addLayout(foot)
        self.snap.currentIndexChanged.connect(self._snapped)
        self.tools.buttonToggled.connect(lambda *_: self._tool())
        self.canvas.edited.connect(lambda pts, dragging: page.scene.set_points(nid, pts, dragging))
        self.canvas.released.connect(page.scene.end_drag)
        for key, fn in ((QKeySequence.Undo, page.undo), (QKeySequence.Redo, page.redo)):
            QShortcut(key, self, activated=fn)
        self._tool()
        self.refresh()

    def refresh(self):
        """After undo, or when the effect changed: show what the block has now, or close when the block is gone."""
        node = next((n for n in self.page.graph.nodes if n["id"] == self.nid), None)
        if node is None or not has_curve(node):
            self.close()
            return
        self.canvas.set_points(points_of(node))

    def _tool(self):
        self.canvas.pencil = self.pencil_btn.isChecked()
        self.hint.setText(tr("Draw with the mouse button held down.") if self.canvas.pencil else
                          tr("Click: new point. Double-click a point: remove. Drag a ring: bend."))
        self.snap.setEnabled(not self.canvas.pencil)
        self.canvas.update()

    def _snapped(self, _):
        self.canvas.snap = self.snap.currentData()
        self.canvas.update()

    def _use(self, points):
        self.page.scene.set_points(self.nid, points, False)
        self.refresh()

    def use_shape(self, name):
        self._use([[float(v) for v in p] for p in self.shapes[name]])

    def flip(self, sideways: bool):
        pts = self.canvas.points
        if sideways:
            out = [[round(1.0 - p[0], 5), p[1]] for p in reversed(pts)]
            for i in range(len(pts) - 1):                    # a bend belongs to the line, which now runs the other way
                old = pts[len(pts) - 2 - i]
                if len(old) > 2:
                    out[i].append(-old[2])
        else:
            out = [[p[0], round(1.0 - p[1], 5), *p[2:]] for p in pts]
        self._use(out)
