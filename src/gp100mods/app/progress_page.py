"""What was practised: time, results, what goes wrong most, and every session with a way to repeat it."""
from __future__ import annotations

import time
from collections import Counter
from datetime import date, timedelta

from PySide6.QtCore import QDate, QLocale, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QToolTip, QVBoxLayout, QWidget

from gp100mods.i18n import language, tr
from gp100mods.music.exercises import BY_ID

from .learn_widgets import MISTAKES, bars_text, button, heading, percent, scrolled
from .theme import C, changed
from .widgets import Card, NoWheelComboBox, label

DAYS, SESSIONS_SHOWN = 14, 30


def day_of(entry) -> date:
    return date.fromtimestamp(entry["when"])


def day_text(d: date, long=False) -> str:
    return QLocale(language()).toString(QDate(d.year, d.month, d.day), "d MMMM" if long else "d MMM")


def duration(seconds: float) -> str:
    minutes = round(seconds / 60)
    return tr("{h} h {m} min", h=minutes // 60, m=minutes % 60) if minutes >= 60 else tr("{m} min", m=minutes)


def streak(history, today: date) -> int:
    """Days in a row up to today; a day that has only just begun does not end it."""
    days, at, n = {day_of(h) for h in history}, today, 0
    if at not in days:
        at -= timedelta(days=1)
    while at in days:
        n, at = n + 1, at - timedelta(days=1)
    return n


class Chart(QWidget):
    """What both charts share: the plot's place, the grid, and a tip for the mark under the mouse."""
    LEFT, BOTTOM, TOP = 38, 22, 10

    def __init__(self, name: str):
        super().__init__()
        self.points, self.top, self.at = [], 1.0, None          # points: (label under the axis or "", value, tip)
        self.setFixedHeight(170)
        self.setMouseTracking(True)
        self.setAccessibleName(name)

    def show_points(self, points, top: float):
        self.points, self.top, self.at = points, top, None
        self.setAccessibleDescription("; ".join(tip for _, _, tip in points[-10:]))
        self.update()

    def plot(self) -> QRectF:
        return QRectF(self.LEFT, self.TOP, self.width() - self.LEFT - 8, self.height() - self.TOP - self.BOTTOM)

    def x(self, i: int) -> float:
        r = self.plot()
        return r.left() + (i + .5) * r.width() / max(1, len(self.points))

    def y(self, value: float) -> float:
        r = self.plot()
        return r.bottom() - value / self.top * r.height()

    def mouseMoveEvent(self, e):
        r = self.plot()
        i = int((e.position().x() - r.left()) / r.width() * len(self.points)) if self.points else -1
        at = i if 0 <= i < len(self.points) and r.left() <= e.position().x() else None
        if at != self.at:
            self.at = at
            self.update()
        if at is None:
            QToolTip.hideText()
        else:
            QToolTip.showText(e.globalPosition().toPoint(), self.points[at][2], self)

    def leaveEvent(self, _):
        self.at = None
        self.update()

    def grid(self, p, ticks):
        r, font = self.plot(), QFont(self.font())
        font.setPixelSize(11)
        p.setFont(font)
        for value, text in ticks:
            p.setPen(QPen(QColor(C["border"]), 1))
            p.drawLine(QPointF(r.left(), self.y(value)), QPointF(r.right(), self.y(value)))
            p.setPen(QColor(C["muted"]))
            p.drawText(QRectF(0, self.y(value) - 8, self.LEFT - 8, 16), Qt.AlignRight | Qt.AlignVCenter, text)
        for i, (text, _, _) in enumerate(self.points):
            if text:
                p.drawText(QRectF(self.x(i) - 40, r.bottom() + 4, 80, 16), Qt.AlignCenter, text)


class DaysChart(Chart):
    """Minutes per day."""

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self.grid(p, [(0, "0"), (self.top / 2, f"{self.top / 2:g}"), (self.top, f"{self.top:g}")])
        width, base = min(24.0, self.plot().width() / max(1, len(self.points)) - 2), self.y(0)
        for i, (_, value, _) in enumerate(self.points):
            if value <= 0:
                continue
            x, y = self.x(i) - width / 2, min(self.y(value), base - 3)
            radius, path = min(4.0, base - y), QPainterPath()
            path.moveTo(x, base)
            path.lineTo(x, y + radius)
            path.quadTo(x, y, x + radius, y)
            path.lineTo(x + width - radius, y)
            path.quadTo(x + width, y, x + width, y + radius)
            path.lineTo(x + width, base)
            p.fillPath(path, QColor(C["accent_hover"] if i == self.at else C["accent"]))


class ResultsChart(Chart):
    """The results of one exercise or song, one session after the other."""

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self.grid(p, [(0, "0%"), (.5, "50%"), (1, "100%")])
        dots = [QPointF(self.x(i), self.y(v)) for i, (_, v, _) in enumerate(self.points)]
        if self.at is not None:
            p.setPen(QPen(QColor(C["muted"]), 1))
            p.drawLine(QPointF(dots[self.at].x(), self.plot().top()), QPointF(dots[self.at].x(), self.plot().bottom()))
        p.setPen(QPen(QColor(C["accent"]), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPolyline(dots)
        p.setPen(QPen(QColor(C["card"]), 2))
        p.setBrush(QColor(C["accent"]))
        for i, d in enumerate(dots):
            if len(dots) <= 30 or i in (0, len(dots) - 1, self.at):
                p.drawEllipse(d, 5, 5)
        if dots:
            font = QFont(self.font())
            font.setPixelSize(12)
            font.setBold(True)
            p.setFont(font)
            p.setPen(QColor(C["text"]))
            below = dots[-1].y() < 28
            p.drawText(QRectF(dots[-1].x() - 60, dots[-1].y() + (8 if below else -24), 66, 16), Qt.AlignRight, percent(self.points[-1][1]))


class Bars(QWidget):
    """Names with bars, the longest first."""

    def __init__(self):
        super().__init__()
        self.rows = []

    def show_rows(self, rows):
        self.rows = rows
        self.setFixedHeight(max(1, 28 * len(rows)))
        self.setAccessibleDescription("; ".join(f"{t} {n}" for t, n in rows))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        most, left = max((n for _, n in self.rows), default=1), 150.0
        room = self.width() - left - 44
        for i, (text, n) in enumerate(self.rows):
            y = 28 * i
            p.setPen(QColor(C["text"]))
            p.drawText(QRectF(0, y, left - 10, 24), Qt.AlignVCenter | Qt.AlignLeft, text)
            width = max(4.0, room * n / most)
            path = QPainterPath()
            path.moveTo(left, y + 6)
            path.lineTo(left + width - 4, y + 6)
            path.quadTo(left + width, y + 6, left + width, y + 10)
            path.lineTo(left + width, y + 14)
            path.quadTo(left + width, y + 18, left + width - 4, y + 18)
            path.lineTo(left, y + 18)
            p.fillPath(path, QColor(C["accent"]))
            p.drawText(QRectF(left + width + 8, y, 40, 24), Qt.AlignVCenter | Qt.AlignLeft, str(n))


class Tile(QFrame):
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("card")
        v = QVBoxLayout(self)
        v.setContentsMargins(16, 12, 16, 12)
        v.setSpacing(2)
        v.addWidget(label(title, role="small", wrap=False))
        self.value = label("", role="number", wrap=False)
        v.addWidget(self.value)
        self.more = label("", role="small", wrap=False)
        v.addWidget(self.more)

    def set(self, value: str, more: str = ""):
        self.value.setText(value)
        self.more.setText(more)


class SessionRow(QWidget):
    repeat = Signal(object)

    def __init__(self, entry):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 3, 0, 3)
        row.setSpacing(14)
        when = label(f"{day_text(day_of(entry))}, {time.strftime('%H:%M', time.localtime(entry['when']))}", role="small", wrap=False)
        when.setFixedWidth(100)
        row.addWidget(when)
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(label(title_of(entry), role="strong"))
        details = [duration(entry.get("seconds", 0))] if entry.get("seconds", 0) >= 60 else []
        if entry.get("bpm"):
            details.append(f"{entry['bpm']} BPM")
        if entry.get("worst"):
            details.append(tr("hardest: {bars}", bars=bars_text(*entry["worst"])))
        text.addWidget(label("  ·  ".join(details), role="small"))
        row.addLayout(text, 1)
        row.addWidget(label(percent(entry.get("overall")), role="strong", wrap=False))
        row.addWidget(button(tr("Again"), lambda: self.repeat.emit(entry)))


def title_of(entry) -> str:
    return tr(entry.get("title", "")) if entry.get("kind") == "exercise" else entry.get("title", "")


class ProgressPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 6, 0)
        v.setSpacing(14)
        v.addLayout(heading(tr("My progress")))
        self.empty = Card()
        self.empty.body.addWidget(label(tr("Nothing practised yet"), role="h2"))
        self.empty.body.addWidget(label(tr("After the first exercise or song that you play along to, you see here how often you practise, how your results "
                                           "change and what to work on."), muted=True))
        self.empty.body.addWidget(button(tr("Go to Practice"), lambda: self._go("PRACTICE_PAGE"), primary=True), 0, Qt.AlignLeft)
        v.addWidget(self.empty)
        self.full = QWidget()
        fv = QVBoxLayout(self.full)
        fv.setContentsMargins(0, 0, 0, 0)
        fv.setSpacing(14)
        tiles = QHBoxLayout()
        tiles.setSpacing(14)
        self.week, self.row_, self.result = Tile(tr("This week")), Tile(tr("Days in a row")), Tile(tr("Average result this week"))
        for t in (self.week, self.row_, self.result):
            tiles.addWidget(t, 1)
        fv.addLayout(tiles)
        pair = QHBoxLayout()
        pair.setSpacing(14)
        card = Card(tr("Minutes per day"))
        self.days = DaysChart(tr("Minutes per day"))
        card.body.addWidget(self.days)
        pair.addWidget(card, 1)
        card = Card(tr("Results"))
        self.which = NoWheelComboBox()
        self.which.setAccessibleName(tr("Exercise or song"))
        self.which.activated.connect(self._show_results)
        card.body.addWidget(self.which)
        self.results = ResultsChart(tr("Results"))
        self.results.setFixedHeight(132)
        card.body.addWidget(self.results)
        pair.addWidget(card, 1)
        fv.addLayout(pair)
        self.mistakes_card = Card(tr("What went wrong most, last 10 sessions"))
        self.mistakes = Bars()
        self.mistakes_card.body.addWidget(self.mistakes)
        fv.addWidget(self.mistakes_card)
        card = Card(tr("Sessions"))
        self.list = QVBoxLayout()
        self.list.setSpacing(2)
        card.body.addLayout(self.list)
        fv.addWidget(card)
        v.addWidget(self.full)
        v.addStretch(1)
        out = QVBoxLayout(self)
        out.setContentsMargins(0, 0, 0, 0)
        out.addWidget(scrolled(inner))
        studio.historyChanged.connect(self.refresh)
        changed.signal.connect(self.update)
        self.refresh()

    def refresh(self):
        history, today = self.studio.history, date.today()
        self.empty.setVisible(not history)
        self.full.setVisible(bool(history))
        if not history:
            return
        monday = today - timedelta(days=today.weekday())
        week = [h for h in history if day_of(h) >= monday]
        before = [h for h in history if monday - timedelta(days=7) <= day_of(h) < monday]
        self.week.set(duration(sum(h.get("seconds", 0) for h in week)), tr("last week {time}", time=duration(sum(h.get("seconds", 0) for h in before))))
        self.row_.set(str(streak(history, today)), "" if any(day_of(h) == today for h in history) else tr("nothing yet today"))
        mean = lambda hs: (lambda r: sum(r) / len(r) if r else None)([h["overall"] for h in hs if h.get("overall") is not None])     # noqa: E731
        self.result.set(percent(mean(week)), tr("last week {result}", result=percent(mean(before))))
        minutes = Counter()
        for h in history:
            minutes[day_of(h)] += h.get("seconds", 0) / 60
        days = [today - timedelta(days=DAYS - 1 - i) for i in range(DAYS)]
        most = max(minutes[d] for d in days)
        top = next(t for t in (10, 20, 30, 60, 90, 120, 180, 240, 480, 1440) if t >= most)
        self.days.show_points([(day_text(d) if i % 4 == 1 else "", minutes[d], f"{day_text(d, True)}: {duration(minutes[d] * 60)}") for i, d in enumerate(days)], top)
        names, now = {}, self.which.currentData()
        for h in reversed(history):
            if h.get("overall") is not None:
                names.setdefault(h["id"], title_of(h))
        self.which.clear()
        for id_, name in names.items():
            self.which.addItem(name, id_)
        self.which.setCurrentIndex(max(0, self.which.findData(now)))
        self._show_results()
        wrong = Counter()
        for h in history[-10:]:
            wrong.update(h.get("mistakes") or {})
        self.mistakes.show_rows([(tr(MISTAKES.get(k, k)), n) for k, n in wrong.most_common(6)])
        self.mistakes_card.setVisible(bool(wrong))
        while self.list.count():
            w = self.list.takeAt(0).widget()
            w.hide()
            w.deleteLater()
        for h in reversed(history[-SESSIONS_SHOWN:]):
            row = SessionRow(h)
            row.repeat.connect(self._repeat)
            self.list.addWidget(row)

    def _show_results(self, *_):
        entries = [h for h in self.studio.history if h["id"] == self.which.currentData() and h.get("overall") is not None][-40:]
        ends = {0, len(entries) - 1}
        self.results.show_points([(day_text(day_of(h)) if i in ends else "", h["overall"],
                                   f"{day_text(day_of(h), True)}: {percent(h['overall'])}" + (f", {h['bpm']} BPM" if h.get("bpm") else ""))
                                  for i, h in enumerate(entries)], 1.0)

    def _go(self, page: str):
        from . import main
        self.studio.window.show_page(getattr(main, page))

    def _repeat(self, entry):
        if entry.get("kind") == "exercise" and entry["id"] in BY_ID:
            self._go("PRACTICE_PAGE")
            self.studio.practise.emit(entry["id"], entry.get("root", ""))
        else:
            self._go("TABS_PAGE")
            self.studio.window.made[self.studio.window.stack.currentIndex()].open_again(entry)
