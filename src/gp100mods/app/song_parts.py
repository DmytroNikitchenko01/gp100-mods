"""Parts of the song player: the map of the song (sections, place, chosen bars) and the panel with its instruments."""
from __future__ import annotations

import re
from bisect import bisect_right

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QSizePolicy, QToolTip, QVBoxLayout, QWidget

from gp100mods.i18n import tr

from .learn_widgets import scrolled
from .theme import C
from .widgets import NoWheelSlider


def clock_text(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


class SongMap(QWidget):
    """The whole song in one line. Click: go there. Drag: choose bars. Double click: repeat that section."""
    seek = Signal(int)
    chosen = Signal(int, int)
    TIME = 92

    def __init__(self):
        super().__init__()
        self.starts, self.length, self.sections, self.at, self.range, self.speed, self._from, self._to = [], 0.0, [], 0.0, None, 1.0, None, None
        self.setFixedHeight(34)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setAccessibleName(tr("Map of the song"))

    def set_song(self, starts: list, length: float, sections: list):
        """starts: seconds of every bar as it is played; sections: (bar, name)."""
        self.starts, self.length = starts, max(length, .001)
        self.sections = [(n, name) for n, name in sections if n < len(starts)]
        if starts and (not self.sections or self.sections[0][0] > 0):
            self.sections.insert(0, (0, ""))
        self.at, self.range = 0.0, None
        self.update()

    def set_place(self, seconds: float):
        if int(self._x(seconds) * 2) != int(self._x(self.at) * 2) or int(seconds) != int(self.at):
            self.at = seconds
            self.update()
        self.at = seconds

    def set_range(self, bars):
        self.range = bars
        self.update()

    def set_speed(self, speed: float):
        self.speed = speed
        self.update()

    def bar(self) -> int:
        return max(0, bisect_right(self.starts, self.at + .02) - 1)

    def section_bars(self, bar: int) -> tuple[int, int]:
        k = max(0, bisect_right([n for n, _ in self.sections], bar) - 1)
        end = self.sections[k + 1][0] - 1 if k + 1 < len(self.sections) else len(self.starts) - 1
        return self.sections[k][0], end

    def _x(self, seconds):
        return seconds / (self.length or 1) * max(1, self.width() - self.TIME)

    def _bar_at(self, x) -> int:
        return max(0, min(len(self.starts) - 1, bisect_right(self.starts, x / max(1, self.width() - self.TIME) * self.length) - 1))

    def _end(self, bar) -> float:
        return self.starts[bar + 1] if bar + 1 < len(self.starts) else self.length

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.starts and e.position().x() <= self.width() - self.TIME:
            self._from = self._to = self._bar_at(e.position().x())
            self._press = e.position().x()

    def mouseMoveEvent(self, e):
        if not self.starts:
            return
        x = e.position().x()
        n = self._bar_at(x)
        if self._from is not None:
            self._to = n if abs(x - self._press) > 6 else self._from
            self.update()
        first, _ = self.section_bars(n)
        name = dict(self.sections).get(first, "")
        QToolTip.showText(e.globalPosition().toPoint(), (name + "\n" if name else "") + tr("Bar {n}", n=n + 1) + "  ·  " + clock_text(self.starts[n] / self.speed)
                          + "\n" + tr("Click: go there. Drag: choose bars. Double-click: repeat the section."), self)

    def mouseReleaseEvent(self, e):
        a, b, self._from = self._from, self._to, None
        if a is None:
            return
        if abs(e.position().x() - self._press) > 6 and a != b:
            self.chosen.emit(min(a, b), max(a, b))
        else:
            self.seek.emit(a)
        self.update()

    def mouseDoubleClickEvent(self, e):
        self._from = None
        if self.starts and e.position().x() <= self.width() - self.TIME:
            self.chosen.emit(*self.section_bars(self._bar_at(e.position().x())))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        font = self.font()
        font.setPixelSize(11)
        p.setFont(font)
        fm = QFontMetrics(font)
        for k, (n, name) in enumerate(self.sections):
            end = self.starts[self.sections[k + 1][0]] if k + 1 < len(self.sections) else self.length
            box = QRectF(self._x(self.starts[n]), 3, max(2, self._x(end) - self._x(self.starts[n]) - 2), h - 6)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["soft"] if self.starts[n] <= self.at + .02 < end else C["card"]))
            p.drawRoundedRect(box, 5, 5)
            if box.width() > 26:
                p.setPen(QColor(C["muted"]))
                p.drawText(box.adjusted(7, 0, -3, 0), Qt.AlignVCenter | Qt.AlignLeft, fm.elidedText(name, Qt.ElideRight, int(box.width() - 10)))
        bars = (min(self._from, self._to), max(self._from, self._to)) if self._from is not None and self._from != self._to else self.range
        if bars and self.starts:
            a, b = self._x(self.starts[bars[0]]), self._x(self._end(min(bars[1], len(self.starts) - 1)))
            c = QColor(C["accent"])
            p.setPen(c)
            c.setAlpha(45)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(a, 1.5, max(3, b - a - 1), h - 3), 5, 5)
        if self.starts:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["accent"]))
            p.drawRoundedRect(QRectF(min(self._x(self.at), self.width() - self.TIME - 3), 0, 3, h), 1.5, 1.5)
            p.setPen(QColor(C["muted"]))
            p.drawText(QRectF(self.width() - self.TIME, 0, self.TIME, h), Qt.AlignVCenter | Qt.AlignRight,
                       f"{clock_text(self.at / self.speed)} / {clock_text(self.length / self.speed)}")


def kind_of(track: dict) -> str:
    n = track.get("program", 0)
    if track["percussion"]:
        return tr("Drums")
    if re.search("vocal|voice|sing|вокал|голос", track["name"], re.I):
        return tr("Vocals")
    if 24 <= n <= 31:
        return tr("Guitar, distorted") if n in (29, 30) else tr("Guitar")
    return tr("Bass") if 32 <= n <= 39 else tr("Keys") if n < 24 else tr("Other")


class _Elided(QPushButton):
    """A button whose long text is cut instead of making the panel wide."""

    def __init__(self, text):
        super().__init__()
        self.whole = text
        self.setMinimumWidth(40)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.setText(self.fontMetrics().elidedText(self.whole, Qt.ElideRight, self.width() - 22).replace("&", "&&"))


class TrackPanel(QWidget):
    """Every instrument of the song: show it, silence it, hear it alone, how loud."""
    show_track = Signal(int)
    changed = Signal(int)
    sounds = Signal()

    def __init__(self):
        super().__init__()
        self.rows, self.mix = [], {}
        self.setFixedWidth(226)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)
        self.inside = QWidget()
        self.list = QVBoxLayout(self.inside)
        self.list.setContentsMargins(0, 0, 6, 0)
        self.list.setSpacing(6)
        outer.addWidget(scrolled(self.inside), 1)
        self.sound = QPushButton()
        self.sound.setProperty("link", True)
        self.sound.setFocusPolicy(Qt.TabFocus)
        self.sound.clicked.connect(self.sounds)
        outer.addWidget(self.sound, 0, Qt.AlignLeft)

    def set_tracks(self, tracks: list, mix: dict):
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        self.rows, self.mix = [], mix
        for i, t in enumerate(tracks):
            state = mix.setdefault(i, [False, False, 1.0])
            card = QFrame()
            card.setObjectName("card")
            v = QVBoxLayout(card)
            v.setContentsMargins(6, 6, 8, 8)
            v.setSpacing(3)
            name = _Elided(t["name"] or tr("Track"))
            name.setProperty("chip", True)
            name.setCheckable(True)
            name.setToolTip(name.whole + "\n" + kind_of(t) + "\n" + tr("Show its tab"))
            name.clicked.connect(lambda _=None, i=i: self.show_track.emit(i))
            v.addWidget(name)
            row = QHBoxLayout()
            row.setSpacing(5)
            volume = NoWheelSlider(Qt.Horizontal)
            volume.setRange(0, 150)
            volume.setValue(round(state[2] * 100))
            volume.setAccessibleName(tr("Volume of {track}", track=name.whole))
            volume.setToolTip(tr("Volume"))
            buttons = []
            for text, tip, on in (("M", tr("Mute track"), state[0]), ("S", tr("Solo"), state[1])):
                b = QPushButton(text)
                b.setProperty("chip", True)
                b.setCheckable(True)
                b.setChecked(on)
                b.setFixedWidth(34)
                b.setStyleSheet("padding: 3px 0; border-radius: 6px;")
                b.setToolTip(tip)
                b.setAccessibleName(f"{tip}: {name.whole}")
                b.toggled.connect(lambda _=None, i=i: self._changed(i))
                row.addWidget(b)
                buttons.append(b)
            row.addWidget(volume, 1)
            v.addLayout(row)
            volume.valueChanged.connect(lambda _=None, i=i: self._changed(i))
            for w in (name, volume, *buttons):
                w.setFocusPolicy(Qt.TabFocus)
            self.list.addWidget(card)
            self.rows.append((name, *buttons, volume))
        self.list.addStretch(1)

    def set_shown(self, i: int):
        for k, row in enumerate(self.rows):
            row[0].setChecked(k == i)

    def set_mute(self, i: int, on: bool):
        self.rows[i][1].setChecked(on)

    def _changed(self, i):
        _, mute, solo, volume = self.rows[i]
        self.mix[i] = [mute.isChecked(), solo.isChecked(), volume.value() / 100]
        self.changed.emit(i)
