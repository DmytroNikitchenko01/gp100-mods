"""The picture of the window "Cut and save": the whole memory, which preset played when, and the wave with the piece that is chosen."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from gp100mods.i18n import tr
from gp100mods.music import takes

from . import theme
from .theme import C, FAMILY, mix

SHORTEST = 1.0                                       # seconds of a piece
VISIT = 2.0                                          # a preset for less than this was only passed on the way
CLOSEST = 5.0                                        # seconds across the window when zoomed in fully
GRAB, SNAP, DRAG = 8, 6, 6                           # pixels
SIDE = 7                                             # room for the handles at both ends
OVER, BAND, TAKES, GRIP, RULER = (0, 32), (38, 64), (68, 88), (94, 110), 20           # from, to; the wave takes the rest
LEFT, RIGHT, MOVE = "left", "right", "move"
STEPS = (.5, 1, 2, 5, 10, 30, 60, 120, 300)
FLOOR = 48                                           # dB below full that can still be seen


def fine(seconds: float) -> str:
    tenths = round(seconds * 10)
    return f"{tenths // 600}:{tenths // 10 % 60:02d}.{tenths % 10}"


def short(seconds: float) -> str:
    return f"{int(seconds + 1e-6) // 60}:{int(seconds + 1e-6) % 60:02d}"


def preset_text(preset) -> str:
    return tr("Preset not known") if preset is None else f"{preset[0] + 1:02d}  {preset[1]}".strip()


class ClipView(QWidget):
    changed = Signal()                               # the piece is another one
    moved = Signal(str)                              # ... and the hand let go of this part of it
    play = Signal(float)                             # listen from here

    def __init__(self, clip: takes.Clip):
        super().__init__()
        self.clip, self.seconds = clip, clip.seconds
        self.stretches, self.gaps, self.takes = clip.stretches(), clip.gaps(), clip.takes()
        self.level = np.clip(20 * np.log10(np.maximum(clip.peaks(), 1e-6)) / FLOOR + 1, 0, 1)
        self.hues = self._hues()
        self.a, self.b = self._last_phrase()
        self.v0, self.v1 = 0.0, self.seconds
        if self.seconds > 60:
            self.v1 = min(self.seconds, self.b + 2)
            self.v0 = max(0.0, min(self.a - (self.b - self.a) / 2, self.v1 - 60))
        self.part, self.at, self.saved = MOVE, None, []          # what the arrow keys move; where it plays; what is on the disk already
        self.drag = self.snapped = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(GRIP[1] + 4 + 150 + RULER)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        theme.changed.signal.connect(self.update)
        self._name()

    def _hues(self) -> dict:
        out, before = {}, None
        for _, _, preset in self.stretches:
            if preset is not None and preset not in out:
                k = len(out) % 9
                out[preset] = (k + 1) % 9 if k == before else k
            before = out.get(preset)
        return out

    def _last_phrase(self) -> tuple:
        if self.takes and 5 <= self.takes[-1][1] - self.takes[-1][0] <= 60:
            return self.takes[-1]
        a = self.gaps[-1] if self.gaps else 0
        if not 5 <= self.seconds - a <= 60:
            a = self.seconds - 30
        return max(0.0, a), self.seconds

    # ---- where things are
    @property
    def wave(self) -> QRectF:
        return QRectF(0, GRIP[1] + 4, self.width(), self.height() - GRIP[1] - 4 - RULER)

    def _x(self, t: float) -> float:
        return SIDE + (t - self.v0) / max(1e-9, self.v1 - self.v0) * (self.width() - 2 * SIDE)

    def _t(self, x: float) -> float:
        return self.v0 + (x - SIDE) / max(1, self.width() - 2 * SIDE) * (self.v1 - self.v0)

    def _whole_x(self, t: float) -> float:
        return SIDE + t / max(1e-9, self.seconds) * (self.width() - 2 * SIDE)

    def _whole_t(self, x: float) -> float:
        return (x - SIDE) / max(1, self.width() - 2 * SIDE) * self.seconds

    def _stretch(self, t: float):
        return next((s for s in self.stretches if s[0] <= t < s[1]), self.stretches[-1])

    def _take(self, t: float):
        """The number of the take at this moment, or None in a rest."""
        return next((i for i, (a, b) in enumerate(self.takes) if a <= t < b), None)

    # ---- the piece
    def select(self, a: float, b: float, show=True):
        """At least a second long, and inside."""
        least = min(SHORTEST, self.seconds)
        a = min(max(0.0, a), self.seconds - least)
        b = max(a + least, min(b, self.seconds))
        if (a, b) != (self.a, self.b):
            self.a, self.b = a, b
            self._name()
            self.changed.emit()
        if show:
            self.show_span(self.a, self.b)
        self.update()

    def move_edge(self, part: str, to: float):
        """An edge stops a second before the other one."""
        least = min(SHORTEST, self.seconds)
        if part == LEFT:
            self.select(min(to, self.b - least), self.b, show=False)
        elif part == RIGHT:
            self.select(self.a, max(to, self.a + least), show=False)
        else:
            long = self.b - self.a
            a = max(0.0, min(to, self.seconds - long))
            self.select(a, a + long, show=False)

    def step_stretch(self, by: int, takes=False):
        """The next or the last preset that was really played, or take."""
        long = self.takes if takes else [s for s in self.stretches if s[1] - s[0] >= VISIT]
        if by > 0:
            new = next((s for s in long if s[0] > self.a + .05), None)
        else:
            new = next((s for s in reversed(long) if s[0] < self.a - .05), None)
        if new:
            self.select(new[0], new[1])

    # ---- what is in view
    def look_at(self, v0: float, v1: float):
        wide = min(self.seconds, max(min(CLOSEST, self.seconds), v1 - v0))
        self.v0 = max(0.0, min(v0, self.seconds - wide))
        self.v1 = self.v0 + wide
        self.update()

    def show_span(self, a: float, b: float):
        if a < self.v0 - 1e-6 or b > self.v1 + 1e-6:
            wide = max(self.v1 - self.v0, (b - a) * 1.15)
            self.look_at((a + b - wide) / 2, (a + b + wide) / 2)

    def zoom(self, times: float, around: float | None = None):
        t = (self.a + self.b) / 2 if around is None else around
        if around is None and not self.v0 <= t <= self.v1:
            t = (self.v0 + self.v1) / 2
        part, wide = (t - self.v0) / (self.v1 - self.v0), (self.v1 - self.v0) * times
        wide = min(self.seconds, max(min(CLOSEST, self.seconds), wide))
        self.look_at(t - part * wide, t + (1 - part) * wide)

    def show_all(self):
        self.look_at(0, self.seconds)

    def show_playing(self, at: float | None):
        if at is not None and self.drag is None and self.at is not None and not self.v0 <= at <= self.v1:
            wide = self.v1 - self.v0
            self.look_at(at - wide * .05, at + wide * .95)
        if at != self.at:
            self.at = at
            self.update()

    # ---- the mouse
    def _place(self, pos) -> str:
        x, y = pos.x(), pos.y()
        if y < OVER[1] + 3:
            return "over"
        if y < BAND[1] + 3:
            return "band"
        if y < TAKES[1] + 3:
            return "takes" if self._take(self._t(x)) is not None else ""
        left, right = abs(x - self._x(self.a)), abs(x - self._x(self.b))
        if y < self.height() - RULER and min(left, right) <= GRAB:
            return LEFT if left < right else RIGHT
        if y < GRIP[1] + 2:
            a, b = self._x(self.a), self._x(self.b)
            more = max(0, 28 - (b - a)) / 2
            return MOVE if a - more <= x <= b + more else ""
        return "wave" if y < self.height() - RULER else ""

    def _snap(self, t: float, event) -> float:
        self.snapped = None
        if event.modifiers() & Qt.AltModifier:
            return t
        near = SNAP / max(1, self.width() - 2 * SIDE) * (self.v1 - self.v0)
        lines = [0.0, self.seconds, *self.gaps, *(s[0] for s in self.stretches), *(t for take in self.takes for t in take)]
        best = min(lines, key=lambda x: abs(x - t))
        if abs(best - t) <= near:
            self.snapped = best
            return best
        return t

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        place, x = self._place(e.position()), e.position().x()
        if place in (LEFT, RIGHT, MOVE):
            self.part = place
            self.drag = (place, self._t(x) - (self.b if place == RIGHT else self.a))
            if place == MOVE:
                self.setCursor(Qt.ClosedHandCursor)
        elif place == "wave":
            self.drag = ("press", x)
        elif place == "over":
            self.drag = ("over", 0)
            self._view_to(x)
        elif place == "band":
            a, b, _ = self._stretch(self._t(x))
            if b - a >= VISIT or len(self.stretches) == 1:
                self.select(a, b)
                self.moved.emit(LEFT)
        elif place == "takes":
            self.select(*self.takes[self._take(self._t(x))])
            self.moved.emit(LEFT)
        self.update()

    def _view_to(self, x: float):
        half = (self.v1 - self.v0) / 2
        self.look_at(self._whole_t(x) - half, self._whole_t(x) + half)

    def mouseMoveEvent(self, e):
        x = e.position().x()
        if self.drag is None:
            place = self._place(e.position())
            self.setCursor({LEFT: Qt.SizeHorCursor, RIGHT: Qt.SizeHorCursor, MOVE: Qt.OpenHandCursor}.get(place, Qt.PointingHandCursor if place else Qt.ArrowCursor))
            tip = self._tip(place, x)
            if tip:
                QToolTip.showText(e.globalPosition().toPoint(), tip, self)
            else:
                QToolTip.hideText()
            return
        kind, value = self.drag
        if kind in ("press", "new") or kind in (LEFT, RIGHT, MOVE):
            if x < 0 or x > self.width():                                      # past the side: the picture comes along
                by = (x if x < 0 else x - self.width()) / self.width() * (self.v1 - self.v0) * .2
                self.look_at(self.v0 + by, self.v1 + by)
                x = min(max(x, 0), self.width())
        if kind == "over":
            self._view_to(x)
        elif kind == "press":
            if abs(x - value) > DRAG:
                self.setCursor(Qt.IBeamCursor)
                self.drag = ("new", self._snap(self._t(value), e))
                kind, value = self.drag
        elif kind in (LEFT, RIGHT):
            self.move_edge(kind, self._snap(self._t(x) - value, e))
        elif kind == MOVE:
            a, long = self._t(x) - value, self.b - self.a
            to = self._snap(a, e)
            if self.snapped is None:
                to = self._snap(a + long, e) - long
            self.move_edge(MOVE, to)
        if kind == "new":
            t = self._snap(self._t(x), e)
            if t >= value:
                self.select(value, t, show=False)
            else:
                self.select(min(t, value - min(SHORTEST, value)), value, show=False)
            self.part = MOVE
        self.update()

    def mouseReleaseEvent(self, e):
        drag, self.drag, self.snapped = self.drag, None, None
        if drag is None or e.button() != Qt.LeftButton:
            return
        if drag[0] == "press":
            self.play.emit(max(0.0, min(self._t(drag[1]), self.seconds)))
        elif drag[0] in (LEFT, RIGHT, MOVE):
            self.moved.emit(drag[0])
        elif drag[0] == "new":
            self.moved.emit(LEFT)
        self.unsetCursor()
        self.update()

    def wheelEvent(self, e):
        by = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.ControlModifier:
            self.zoom(.8 ** (by / 120), self._t(e.position().x()))
        else:
            step = -by / 120 * (self.v1 - self.v0) * .12
            self.look_at(self.v0 + step, self.v1 + step)
        e.accept()

    def _tip(self, place: str, x: float) -> str:
        t = self._t(x)
        if place not in ("band", "takes", "wave") or not 0 <= t <= self.seconds:
            return ""
        if place == "takes":
            i = self._take(t)
            return f"{tr('Take {n}', n=i + 1)}, {short(self.takes[i][1] - self.takes[i][0])}\n" + tr("What you played between two pauses. Click: choose it.")
        a, b, preset = self._stretch(t)
        if place == "band":
            if preset is None:
                return tr("The Editor was not connected to the pedal then")
            return preset_text(preset) + (", " + tr("{n} s", n=round(b - a, 1)) if b - a < VISIT else f", {short(b - a)}")
        if any(abs(self._x(g) - x) < 4 for g in self.gaps):
            return tr("A long pause was left out here")
        return f"{fine(t)}   {preset_text(preset)}\n" + tr("Click: listen from here. Drag: choose a piece.")

    # ---- the keys
    def focusNextPrevChild(self, forward: bool) -> bool:
        order = (LEFT, RIGHT, MOVE)
        i = order.index(self.part) + (1 if forward else -1)
        if 0 <= i < 3:
            self.choose_part(order[i])
            return True
        return super().focusNextPrevChild(forward)

    def choose_part(self, part: str):
        self.part = part
        self._name()
        self.update()

    def focusInEvent(self, e):
        if e.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason):
            self.part = LEFT if e.reason() == Qt.TabFocusReason else MOVE
        super().focusInEvent(e)
        self._name()
        self.update()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.update()

    def keyPressEvent(self, e):
        key, by = e.key(), 1.0 if e.modifiers() & Qt.ShiftModifier else .1
        if key in (Qt.Key_Left, Qt.Key_Right):
            now = self.b if self.part == RIGHT else self.a
            self.move_edge(self.part, now + (by if key == Qt.Key_Right else -by))
            edge = self.b if self.part == RIGHT else self.a
            self.show_span(edge, edge)
            self.moved.emit("")
        elif key in (Qt.Key_PageUp, Qt.Key_PageDown):
            self.step_stretch(1 if key == Qt.Key_PageDown else -1, takes=bool(e.modifiers() & Qt.ShiftModifier))
        elif key == Qt.Key_Home:
            self.select(0, self.b)
        elif key == Qt.Key_End:
            self.select(self.a, self.seconds)
        elif key in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoom(.5)
        elif key == Qt.Key_Minus:
            self.zoom(2)
        elif key == Qt.Key_0:
            self.show_all()
        else:
            super().keyPressEvent(e)

    def _name(self):
        part = {LEFT: tr("Start of the piece"), RIGHT: tr("End of the piece"), MOVE: tr("The whole piece")}[self.part]
        self.setAccessibleName(f"{part}: {fine(self.a)} - {fine(self.b)}")

    # ---- drawing
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self._draw_overview(p)
        self._draw_band(p)
        self._draw_takes(p)
        self._draw_wave(p)
        self._draw_grip(p)
        self._draw_ruler(p)

    def _columns(self, t0: float, t1: float, count: int) -> np.ndarray:
        """The level at each pixel."""
        at = np.linspace(t0, t1, count + 1)[:-1] * takes.RATE / takes.STEP
        at = np.clip(at.astype(int), 0, len(self.level) - 1)
        last = min(len(self.level), int(np.ceil(t1 * takes.RATE / takes.STEP)) + 1)
        return np.maximum.reduceat(self.level[:last], np.minimum(at, last - 1))

    def _lines(self, box: QRectF, t0: float, t1: float) -> list:
        n = max(1, int(self.width() - 2 * SIDE))
        middle, half = box.center().y(), box.height() / 2 - 3
        return [QLineF(SIDE + i + .5, middle - max(.5, h * half), SIDE + i + .5, middle + max(.5, h * half)) for i, h in enumerate(self._columns(t0, t1, n))]

    def _draw_overview(self, p):
        box = QRectF(0, OVER[0], self.width(), OVER[1] - OVER[0])
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["input"]))
        p.drawRoundedRect(box, 6, 6)
        for a, b, preset in self.stretches:
            if preset is not None:
                p.fillRect(QRectF(self._whole_x(a), 0, max(1.0, self._whole_x(b) - self._whole_x(a) - .5), 4), QColor(FAMILY[self.hues[preset]]))
        wave, lines = box.adjusted(0, 4, 0, 0), None
        lines = self._lines(wave, 0, self.seconds)
        p.setPen(QPen(QColor(C["led_off"]), 1))
        p.drawLines(lines)
        a, b = self._whole_x(self.a), self._whole_x(self.b)
        p.save()
        p.setClipRect(QRectF(a, 4, max(3, b - a), OVER[1] - 4))
        p.fillRect(wave, QColor(C["soft"]))
        p.setPen(QPen(QColor(C["accent"]), 1))
        p.drawLines(lines)
        p.restore()
        if self.v1 - self.v0 < self.seconds - 1e-6:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(C["text"]), 1.5))
            p.drawRoundedRect(QRectF(self._whole_x(self.v0), 1, max(4, self._whole_x(self.v1) - self._whole_x(self.v0)), OVER[1] - 2), 4, 4)
        if self.at is not None:
            p.fillRect(QRectF(self._whole_x(self.at) - 1, 0, 2, OVER[1]), QColor(C["text"]))

    def _draw_band(self, p):
        font = QFont(self.font())
        font.setPixelSize(12)
        p.setFont(font)
        fm, top, high = QFontMetricsF(font), BAND[0], BAND[1] - BAND[0]
        p.save()
        p.setClipRect(QRectF(SIDE, top - 1, self.width() - 2 * SIDE, high + 2))
        for a, b, preset in self.stretches:
            if b < self.v0 or a > self.v1:
                continue
            x, wide = self._x(a), max(2.0, self._x(b) - self._x(a) - 1)
            box = QRectF(x, top, wide, high)
            hue = None if preset is None else FAMILY[self.hues[preset]]
            exact = abs(a - self.a) < .06 and abs(b - self.b) < .06
            p.setPen(QPen(QColor(C["accent"]), 1) if exact else Qt.NoPen)
            p.setBrush(QColor(C["raised"] if hue is None else mix(C["card"], hue, .28)))
            p.drawRoundedRect(box, min(5, wide / 2), min(5, wide / 2))
            if hue is not None:
                p.fillRect(QRectF(x, top, wide, 3), QColor(hue))
            left, right = max(x, SIDE), min(x + wide, self.width() - SIDE)
            room = right - left
            if b - a >= VISIT and room >= 24:
                full = preset_text(preset)
                text = full if room >= 60 or preset is None else f"{preset[0] + 1:02d}"
                p.setPen(QColor(C["muted"] if preset is None else C["text"]))
                p.drawText(QRectF(left + 7, top + 2, room - 10, high - 2), Qt.AlignVCenter | Qt.AlignLeft, fm.elidedText(text, Qt.ElideRight, room - 10))
        p.restore()

    def _draw_takes(self, p):
        """One box for what was played in one go; the rests between them stay empty."""
        font = QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        fm, top, high = QFontMetricsF(font), TAKES[0], TAKES[1] - TAKES[0]
        p.save()
        p.setClipRect(QRectF(SIDE, top - 1, self.width() - 2 * SIDE, high + 2))
        for i, (a, b) in enumerate(self.takes):
            if b < self.v0 or a > self.v1:
                continue
            x, wide = self._x(a), max(3.0, self._x(b) - self._x(a))
            chosen = abs(a - self.a) < .06 and abs(b - self.b) < .06
            p.setPen(QPen(QColor(C["accent" if chosen else "border"]), 1))
            p.setBrush(QColor(C["soft" if chosen else "raised"]))
            p.drawRoundedRect(QRectF(x, top + .5, wide, high - 1), min(5, wide / 2), min(5, wide / 2))
            left, right = max(x, SIDE), min(x + wide, self.width() - SIDE)
            for text in (f"{tr('Take {n}', n=i + 1)}  ·  {short(b - a)}", tr("Take {n}", n=i + 1), str(i + 1)):
                if fm.horizontalAdvance(text) <= right - left - 6:
                    p.setPen(QColor(C["text" if chosen else "muted"]))
                    p.drawText(QRectF(left, top, right - left, high), Qt.AlignCenter, text)
                    break
        p.restore()

    def _draw_wave(self, p):
        box = self.wave
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["input"]))
        p.drawRoundedRect(box, 8, 8)
        inside = QRectF(SIDE, box.top(), self.width() - 2 * SIDE, box.height())
        a, b = self._x(self.a), self._x(self.b)
        chosen = QRectF(a, box.top(), b - a, box.height()).intersected(inside)
        p.fillRect(chosen, QColor(C["soft"]))
        lines = self._lines(box, self.v0, self.v1)
        p.setPen(QPen(QColor(C["led_off"]), 1))
        p.drawLines(lines)
        p.save()
        p.setClipRect(chosen)
        p.fillRect(chosen, QColor(C["soft"]))
        p.setPen(QPen(QColor(C["accent"]), 1))
        p.drawLines(lines)
        p.restore()
        for s in self.stretches[1:]:
            if self.v0 < s[0] < self.v1:
                p.setPen(QPen(QColor(C["accent" if self.snapped == s[0] else "border"]), 1))
                p.drawLine(QPointF(self._x(s[0]), box.top()), QPointF(self._x(s[0]), box.bottom()))
        for g in self.gaps:
            if self.v0 < g < self.v1:
                p.setPen(QPen(QColor(C["accent" if self.snapped == g else "muted"]), 1, Qt.DashLine))
                p.drawLine(QPointF(self._x(g), box.top() + 12), QPointF(self._x(g), box.bottom()))
                p.drawText(QRectF(self._x(g) - 10, box.top() - 4, 20, 16), Qt.AlignCenter, "⋯")
        for part, t in ((LEFT, self.a), (RIGHT, self.b)):
            if self.v0 - 1e-6 <= t <= self.v1 + 1e-6:
                x = self._x(t)
                p.fillRect(QRectF(x - 1, GRIP[0], 2, box.bottom() - GRIP[0]), QColor(C["accent"]))
                tab = QRectF(x - 5, box.center().y() - 11, 10, 22)
                p.setPen(QPen(QColor(C["text"]), 2) if self.hasFocus() and self.part == part else Qt.NoPen)
                p.setBrush(QColor(C["accent"]))
                p.drawRoundedRect(tab, 4, 4)
                p.setPen(QPen(QColor(C["on_accent"]), 1))
                for dx in (-1.5, 1.5):
                    p.drawLine(QPointF(x + dx, tab.top() + 7), QPointF(x + dx, tab.bottom() - 7))
        if self.at is not None and self.v0 <= self.at <= self.v1:
            p.fillRect(QRectF(self._x(self.at) - 1, box.top(), 2, box.height()), QColor(C["text"]))

    def _draw_grip(self, p):
        a, b = max(self._x(self.a), SIDE), min(self._x(self.b), self.width() - SIDE)
        if b - a < 2:
            return
        text = fine(self.b - self.a)
        named = b - a >= 60
        box = QRectF(a, GRIP[0], b - a, 16) if named else QRectF(a, GRIP[0] + 3, b - a, 10)
        p.setPen(QPen(QColor(C["text"]), 2) if self.hasFocus() and self.part == MOVE else Qt.NoPen)
        p.setBrush(QColor(C["accent"]))
        p.drawRoundedRect(box, 4, 4)
        if named:
            font = QFont(self.font())
            font.setPixelSize(11)
            font.setBold(True)
            p.setFont(font)
            p.setPen(QColor(C["on_accent"]))
            p.drawText(box, Qt.AlignCenter, text)

    def _draw_ruler(self, p):
        top = self.height() - RULER
        for a, b in self.saved:
            x, y = max(self._x(a), SIDE), min(self._x(b), self.width() - SIDE)
            if y > x:
                p.fillRect(QRectF(x, top + 1, y - x, 4), QColor(C["ok"]))
        font = QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        p.setPen(QColor(C["muted"]))
        room = (self.v1 - self.v0) / max(1, self.width() - 2 * SIDE) * 70
        step = next((s for s in STEPS if s >= room), STEPS[-1])
        t = np.ceil(self.v0 / step) * step
        while t <= self.v1:
            x = self._x(t)
            text = fine(t) if step < 1 else short(t)
            wide = p.fontMetrics().horizontalAdvance(text)
            p.drawText(QPointF(min(max(x - wide / 2, 0), self.width() - wide), self.height() - 3), text)
            t += step
        for a, b in self.saved:                                                 # above the numbers
            x, y = max(self._x(a), SIDE), min(self._x(b), self.width() - SIDE)
            if y - x > 14:
                spot = QRectF((x + y) / 2 - 7, top - 3, 14, 13)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(C["ok"]))
                p.drawRoundedRect(spot, 5, 5)
                p.setPen(QColor(C["bg"]))
                p.drawText(spot, Qt.AlignCenter, "✓")
