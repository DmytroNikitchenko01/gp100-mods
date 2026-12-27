"""How much of the pedal's processing power effects use: the little bar under each effect in the Add screen, and the
"Pedal power" strip of the Editor (what the chain is expected to use, and what the pedal really measures)."""
from __future__ import annotations

from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from gp100mods.i18n import tr, trn

from .look import help_button
from .theme import C, family_color

MEASURED_HELP = tr("This is how hard the pedal is really working. It is not the same as the box on the left, "
                   "so the numbers can be different.")
USB_ON_HELP = tr("Your computer is playing sound through the pedal, so the pedal has less room for effects. The effects marked "
                 "USB: off come back when the sound stops. You can change this on the Pedal settings page.")
USB_HELP = tr("While your computer plays audio through the pedal (USB audio), the pedal has less room for effects. "
              "A preset above the USB line still works when the pedal is used on its own. If it is played over USB audio, "
              "the pedal switches off some effects (shown as USB -1 on its screen) so the sound stays clean. "
              "Nothing is lost: they come back when USB audio stops.")


def usage_color(percent: int) -> str:
    return C["ok"] if percent < 20 else C["warn"] if percent < 45 else C["accent"]


def weight_word(percent: int) -> str:
    return tr("light") if percent < 15 else tr("medium") if percent < 35 else tr("heavy")


def usage_pixmap(base: QPixmap, percent: int, width: int = 104) -> QPixmap:
    """The effect's picture with a small bar and "uses X%" under it."""
    out = QPixmap(width, base.height() + 24)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.drawPixmap((width - base.width()) // 2, 0, base)
    y = base.height() + 4
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(C["input"]))
    p.drawRoundedRect(QRectF(14, y, width - 28, 6), 3, 3)
    p.setBrush(QColor(usage_color(percent)))
    p.drawRoundedRect(QRectF(14, y, max(6.0, (width - 28) * min(percent, 100) / 100), 6), 3, 3)
    font = QFont()
    font.setPointSize(8)
    p.setFont(font)
    p.setPen(QColor(C["muted"]))
    p.drawText(QRectF(0, y + 7, width, 14), Qt.AlignHCenter, f"{weight_word(percent)}  ·  {percent}%")
    p.end()
    return out


class SegmentBar(QWidget):
    """One bar for the whole chain, in percent (100 = the pedal is full): a coloured piece per effect. The part of the chain past
    the USB audio line is hatched: it switches off while the computer plays audio through the pedal. Both limits are plain ticks."""

    BAR = 16

    def __init__(self):
        super().__init__()
        self.segments, self.budget, self.usb_budget, self.ref = [], 76, 76, 76           # [((name, short name), cost, colour)]
        self.setFixedHeight(40)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_segments(self, segments, budget, usb_budget=None, ref=None):
        """`ref`: what 100 % means (the recommended limit); `budget` may be lower if the user lowered the limit."""
        self.segments, self.budget = list(segments), max(1, budget)
        self.ref = max(self.budget, ref or self.budget)
        self.usb_budget = min(self.budget, usb_budget) if usb_budget else self.budget
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        total = sum(c for _, c, _ in self.segments)
        scale = max(self.ref, total)                   # over the limit: the bar still shows everything, the ticks move left
        w, h = self.width() - 2, self.BAR
        xu, xb, x100 = (w * v / scale for v in (self.usb_budget, self.budget, self.ref))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["input"]))
        p.drawRoundedRect(QRectF(0, 0, max(x100, w if total > self.ref else x100), h), 4, 4)
        x = 0.0
        font = QFont()
        font.setPixelSize(9)
        p.setFont(font)
        text_width = QFontMetrics(font).horizontalAdvance
        for names, cost, colour in self.segments:
            sw = w * cost / scale
            if sw < 1:
                continue
            p.setBrush(QColor(colour))
            p.drawRoundedRect(QRectF(x, 1, max(2.0, sw - 2), h - 2), 3, 3)
            name = next((n for n in names if text_width(n) + 6 <= sw), None)         # the longest one that fits, or none
            if name:
                p.setPen(QColor(C["input"]))
                p.drawText(QRectF(x, 0, sw - 2, h), Qt.AlignCenter, name)
                p.setPen(Qt.NoPen)
            x += sw
        has_usb_line = self.usb_budget < self.budget
        if has_usb_line and x > xu:                    # what goes off while USB audio plays
            p.save()
            p.setClipRect(QRectF(xu, 0, x - xu, h))
            p.setBrush(QBrush(QColor(0, 0, 0, 170), Qt.BDiagPattern))
            p.drawRect(QRectF(xu, 0, x - xu, h))
            p.restore()
        lowered = self.budget < self.ref
        if lowered:                                    # the user lowered the limit: the part above it cannot be used
            p.setBrush(QColor(0, 0, 0, 120))
            p.drawRect(QRectF(xb, 0, x100 - xb, h))
        label_font = QFont()
        label_font.setPixelSize(11)
        p.setFont(label_font)
        fm = QFontMetrics(label_font)
        usb_pct = round(100 * self.usb_budget / self.ref)
        used_pct = round(100 * total / self.ref)
        limit_pct = round(100 * self.budget / self.ref)
        full = (xb, (tr("100%  full"), "100%") if not lowered else (tr("{percent}%  limit", percent=limit_pct), f"{limit_pct}%"))     # (tick position, longest text ... shortest text)
        usb = (xu, (tr("{percent}%  with USB audio", percent=usb_pct), tr("{percent}%  USB audio", percent=usb_pct), tr("{percent}%  USB", percent=usb_pct), f"{usb_pct}%")) if has_usb_line else None
        width = self.width()
        for level in range(4):                                                        # shorten the texts until nothing overlaps
            boxes = []                                                                # (x0, x1, text) in the order: preset, usb, full
            left = tr("this preset: {percent}%", percent=used_pct) if level < 3 else f"{used_pct}%"        # just the number when it is tight
            boxes.append([0.0, float(fm.horizontalAdvance(left)), left, False])
            if usb:
                t = usb[1][min(level, len(usb[1]) - 1)]
                wd = fm.horizontalAdvance(t)
                boxes.append([min(max(xu - wd / 2, 0), width - wd), min(max(xu - wd / 2, 0), width - wd) + wd, t, True])    # centred on its tick
            t = full[1][0 if level < 2 else 1]
            wd = fm.horizontalAdvance(t)
            if lowered:
                x0 = min(max(xb - wd / 2, 0), width - wd)
                boxes.append([x0, x0 + wd, t, True])                                                                  # centred on its tick
            else:
                boxes.append([width - wd - 2, float(width - 2), t, True])                                           # ends at the bar's end
            if all(boxes[i][1] + 8 <= boxes[i + 1][0] for i in range(len(boxes) - 1)):
                break
        for xx in [xb] + ([xu] if usb else []):
            p.setPen(QPen(QColor(C["text"]), 2))
            p.drawLine(int(xx), -2, int(xx), h + 5)
        for x0, x1, t, tick in boxes:
            p.setPen(QColor(C["text"] if tick else (C["danger"] if total > self.budget else C["muted"])))
            p.drawText(QRectF(x0, h + 6, x1 - x0 + 2, 14), Qt.AlignLeft, t)
        p.end()


class LoadGraph(QWidget):
    """The pedal's measured load: one point per second (the busiest audio block of that second), the newest at the right edge, the last
    minute. Before a minute exists the left part stays empty, so the time scale never changes. Amber band: USB audio was on."""

    WINDOW = 60

    def __init__(self):
        super().__init__()
        self.samples = []                              # [(percent, usb audio on)], oldest first
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(64)

    def set_samples(self, samples):
        self.samples = list(samples)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        left, right, top, bottom = 34, w - 8, 6, h - 16
        y = lambda v: bottom - (bottom - top) * min(v, 120) / 120
        n = len(self.samples)
        x = lambda age: right - (right - left) * age / (self.WINDOW - 1)             # age 0 = the newest
        font = QFont()
        font.setPixelSize(10)
        p.setFont(font)
        if 0 < n < self.WINDOW:
            p.setPen(QPen(QColor(C["border"]), 1, Qt.DotLine))
            p.drawLine(int(left), int(y(0)), int(x(n - 1)), int(y(0)))
            p.setPen(QColor(C["muted"]))
            p.drawText(QRectF(left, y(25) - 7, x(n - 1) - left, 14), Qt.AlignCenter, tr("waiting for data"))     # between two grid lines
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(224, 166, 64, 38))
        i = 0
        while i < n:
            if self.samples[i][1]:
                j = i
                while j + 1 < n and self.samples[j + 1][1]:
                    j += 1
                a, b = max(x(n - 1 - i) - 3, left), min(x(n - 1 - j) + 3, right + 3)
                p.drawRect(QRectF(a, top, b - a, bottom - top))
                i = j + 1
            else:
                i += 1
        for v in (0, 50, 100):
            p.setPen(QPen(QColor(C["muted"]) if v == 100 else QColor(C["border"]), 1, Qt.DashLine if v == 100 else Qt.SolidLine))
            p.drawLine(left, int(y(v)), right, int(y(v)))
            p.setPen(QColor(C["muted"]))
            p.drawText(QRectF(0, y(v) - 7, left - 6, 14), Qt.AlignRight | Qt.AlignVCenter, f"{v}%")
        p.setPen(QColor(C["muted"]))
        p.drawText(QRectF(left, y(100) - 14, 160, 12), Qt.AlignLeft, tr("pedal full"))
        for at, side, text in ((left, Qt.AlignLeft, tr("1 min")), (x(30) - 30, Qt.AlignHCenter, tr("30 s")), (right - 60, Qt.AlignRight, tr("now"))):
            p.drawText(QRectF(at, bottom + 3, 60, 13), side | Qt.AlignVCenter, text)
        if n:
            pts = [QPointF(x(n - 1 - i), y(v)) for i, (v, _u) in enumerate(self.samples)]
            if n > 1:
                p.setPen(QPen(QColor(C["ok"]), 2))
                p.drawPolyline(QPolygonF(pts))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["ok"]))
            p.drawEllipse(pts[-1], 3.5, 3.5)
        p.end()


class PowerCard(QFrame):
    """"Pedal power": the chain's expected share of the pedal's budget, and the load the pedal measures itself."""

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 14, 8)
        lay.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(10)
        title = QLabel(tr("PEDAL POWER"))
        title.setObjectName("cardTitle")
        top.addWidget(title)
        self.chip = QLabel(tr("●  USB audio ON"))                      # shown while the computer streams audio through the pedal
        self.chip.setObjectName("pill")
        self.chip.setStyleSheet(f"color:{C['warn']}; border-color:{C['warn']}; font-weight:600")
        self.chip.setToolTip(USB_ON_HELP)
        self.chip.hide()
        top.addWidget(self.chip)
        top.addStretch(1)
        left.addLayout(top)
        self.bar = SegmentBar()
        left.addWidget(self.bar)
        usb = QHBoxLayout()
        usb.setSpacing(6)
        self.usb_note = QLabel("")
        self.usb_note.setProperty("role", "small")
        self.usb_note.setWordWrap(True)                            # two lines in a small window
        usb.addWidget(self.usb_note, 1)
        usb.addWidget(help_button(USB_HELP), 0, Qt.AlignTop)
        left.addLayout(usb)
        self.cost, self.usb_limit, self.usb_on, self.shed, self.refused = 0, 0, False, 0, False
        lay.addLayout(left, 60)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel(tr("PEDAL LOAD"))
        title.setObjectName("cardTitle")
        head.addWidget(title)
        self.summary = QLabel("")
        self.summary.setProperty("role", "small")
        head.addWidget(self.summary)
        head.addStretch(1)
        self.shaded = QLabel(tr("shaded: USB audio on"))
        self.shaded.setProperty("role", "small")
        head.addWidget(self.shaded)
        self.measured_help = help_button(MEASURED_HELP)
        head.addWidget(self.measured_help)
        right.addLayout(head)
        self.graph = LoadGraph()
        right.addWidget(self.graph, 1)
        self.measured = QWidget()
        self.measured.setLayout(right)
        lay.addWidget(self.measured, 40)
        self.measured.hide()                           # until the pedal has told us (older firmware never does)
        self.history = deque(maxlen=LoadGraph.WINDOW)
        self.highest = 0.0
        self.mode = "auto"
        self._blocks = self._cat = None
        self._links = ()

    def set_chain(self, blocks, cat, links=()):
        """`blocks`: the patch's blocks (Block objects), `links`: its expression links."""
        costs = cat.block_costs(blocks, links)
        segments = [((cat.label(b.effect), cat.short_label(b.effect)) if b.effect else ("?",), c, family_color(b.family)) for b, c in zip(blocks, costs)]
        cost = sum(costs)
        percent = cat.percent(cost)
        self.percent_used = percent                    # shown by the bar ("this preset: NN%")
        self._blocks, self._cat, self._links = blocks, cat, links
        usb_line = cat.cpu_budget_usb if self.mode == "auto" else None          # the line is only meaningful in Auto
        self.bar.set_segments(segments, cat.cpu_budget, usb_line, cat.cpu_ref)
        self.cost, self.usb_limit = cost, (cat.cpu_budget_usb if self.mode == "auto" else 0)
        self._usb_note()

    def set_mode(self, mode):
        """auto / fullpower (the settings window): what the bar and the notes say about USB audio."""
        self.mode = mode
        if self._blocks is not None:
            self.set_chain(self._blocks, self._cat, self._links)
        self._usb_note()

    def _usb_note(self):
        muted = f"color:{C['muted']}"
        if self.refused:
            text, style = tr("USB audio is off: the pedal keeps its full limit"), muted
        elif self.mode == "fullpower":
            text, style = tr("Full power: nothing is switched off, a heavy preset can crackle over USB audio"), muted
        elif self.usb_on and self.shed:
            text = trn(self.shed, "USB audio is on: {n} effect is switched off on the pedal",
                       "USB audio is on: {n} effects are switched off on the pedal")
            style = f"color:{C['warn']}"
        elif self.usb_limit and self.cost > self.usb_limit:
            text, style = tr("Too heavy for USB audio: some effects will switch off"), f"color:{C['warn']}"
        else:
            text, style = (tr("OK with USB audio") if self.usb_limit else ""), muted
        self.usb_note.setText(text)
        self.usb_note.setStyleSheet(style)

    def set_measured(self, info):
        """`info`: the pedal's diagnostics asked with "reset peaks", so `cpu_peak` is the busiest block since the last question
        (percent of one audio block), or None."""
        if not info:
            self.measured.hide()
            self.usb_on, self.shed, self.refused = False, 0, False
            self.chip.hide()
            self.history.clear()
            self.highest = 0.0
            self._usb_note()
            return
        self.usb_on, self.shed = bool(info.get("usb_audio")), info.get("usb_shed", 0)
        self.chip.setVisible(self.usb_on)
        self.refused = bool(info.get("usb_refused")) and not self.usb_on
        self._usb_note()
        if self.measured.isHidden():                    # the first answer covers the time since the pedal's last reset: not one second
            self.measured.show()
            self.summary.setText("")
            return
        peak = float(info["cpu_peak"])
        self.history.append((peak, self.usb_on))
        self.highest = max(self.highest, peak)
        self.graph.set_samples(self.history)
        self.summary.setText(tr("{now}% now  ·  highest {highest}%", now=f"{peak:.0f}", highest=f"{self.highest:.0f}"))
        self.shaded.setVisible(any(u for _, u in self.history))
