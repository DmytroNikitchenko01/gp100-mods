"""The buffers between the pedal and this computer's headphones: chosen by the app or by hand, and drawn as they are right now."""
from __future__ import annotations

import re
import shutil

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from gp100mods import listen
from gp100mods.i18n import tr

from .theme import C
from .widgets import NoWheelComboBox, app_settings, label

MODE, BUFFER, RESERVE = "editor/computer_buffers", "editor/computer_buffer", "editor/computer_reserve"
AUTO, SHORTEST, BY_HAND = "auto", "shortest", "manual"
LOOK_MS = 3000


class Choice:
    """What the player chose, kept between starts; the frames that belong to it, and how gp100mods.listen is told."""

    def __init__(self):
        s = app_settings()
        old = SHORTEST if s.value("editor/computer_shortest", False, type=bool) else AUTO      # the switch of 0.14.0
        self.mode = s.value(MODE, old)
        if self.mode not in (AUTO, SHORTEST, BY_HAND):
            self.mode = AUTO
        self.by_hand = [self._known(s.value(BUFFER, listen.PERIOD), listen.BUFFERS, listen.PERIOD),
                        self._known(s.value(RESERVE, listen.SPARE), listen.RESERVES, listen.SPARE)]

    @staticmethod
    def _known(value, allowed, otherwise) -> int:
        try:
            return int(value) if int(value) in allowed else otherwise
        except (TypeError, ValueError):
            return otherwise

    def frames(self) -> tuple:
        """(system buffer, reserve)."""
        return {AUTO: (listen.PERIOD, listen.SPARE), SHORTEST: listen.SHORTEST}.get(self.mode, tuple(self.by_hand))

    def arguments(self) -> list:
        if self.mode == BY_HAND:
            return ["--buffer", str(self.by_hand[0]), "--reserve", str(self.by_hand[1])]
        return ["--shortest"] if self.mode == SHORTEST else []

    def store(self):
        s = app_settings()
        for key, value in ((MODE, self.mode), (BUFFER, self.by_hand[0]), (RESERVE, self.by_hand[1])):
            s.setValue(key, value)


def read_graph(text: str) -> tuple | None:
    """(frames, rate) PipeWire really works with, from `pw-top -b`: the numbers of the output our sound goes to."""
    driver = found = None
    for line in text.splitlines():
        m = re.match(r"\s*[A-Z!]\s+\d+\s+(\d+)\s+(\d+)\s", line)
        if not m:
            continue
        if " + " not in line:
            driver = int(m[1]), int(m[2])
        elif line.rstrip().endswith(listen.NODE) and driver and all(driver):
            found = driver
    return found


class GraphWatch(QObject):
    """Asks PipeWire now and then, in a process of its own, while somebody looks at it."""
    seen = Signal(object)                                    # (frames, rate) or None

    def __init__(self, parent=None, command=("pw-top", "-b", "-n", "2")):
        super().__init__(parent)
        self.command, self.process = command, None
        self.timer = QTimer(self)
        self.timer.setInterval(LOOK_MS)
        self.timer.timeout.connect(self.ask)

    def watch(self, on: bool):
        if on and not self.timer.isActive() and shutil.which(self.command[0]):
            self.timer.start()
            self.ask()
        elif not on:
            self.timer.stop()

    def ask(self):
        if self.process is not None:
            return
        p = self.process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("LC_ALL", "C")
        env.remove("LD_LIBRARY_PATH")                        # of the packaged app: not for the system's programs
        p.setProcessEnvironment(env)
        p.finished.connect(self._answered)
        p.errorOccurred.connect(lambda what: what == QProcess.FailedToStart and self._answered())
        p.start(self.command[0], list(self.command[1:]))

    def _answered(self, *_):
        p, self.process = self.process, None
        if p is None:
            return
        self.seen.emit(read_graph(bytes(p.readAllStandardOutput().data()).decode(errors="replace")))
        p.deleteLater()

    def close(self):
        self.timer.stop()
        p, self.process = self.process, None
        if p is not None:
            p.kill()
            p.waitForFinished(500)


class BufferBar(QWidget):
    """One bar for the whole delay on this computer, each part as long as the time it takes."""
    HEIGHT = 22

    def __init__(self):
        super().__init__()
        self.parts = []                                      # (name, ms, color)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def show_parts(self, parts: list):
        self.parts = parts
        self.setAccessibleName(", ".join(f"{name} {ms:.1f}" for name, ms, _ in parts))
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), 6, 6)
        p.fillPath(shape, QColor(C["track"]))
        p.setClipPath(shape)
        total, x = sum(ms for _, ms, _ in self.parts), 0.0
        for _, ms, color in self.parts:
            width = self.width() * ms / total
            p.fillRect(QRectF(x, 0, max(0.0, width - 2), self.height()), QColor(color))
            p.setPen(QColor(C["on_accent"]))
            text = f"{ms:.1f}"
            if p.fontMetrics().horizontalAdvance(text) + 6 < width:
                p.drawText(QRectF(x, 0, width - 2, self.height()), Qt.AlignCenter, text)
            x += width


class BuffersView(QWidget):
    """The choice, and below it what the buffers are at the moment. `sound` is the ComputerSound."""

    def __init__(self, sound, watch: GraphWatch | None = None):
        super().__init__()
        self.sound, self.graph = sound, None
        self.watch = watch or GraphWatch(self)
        self.watch.seen.connect(self._graph_seen)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.mode = NoWheelComboBox()
        for name, mode in ((tr("Automatic"), AUTO), (tr("Shortest delay"), SHORTEST), (tr("By hand"), BY_HAND)):
            self.mode.addItem(name, mode)
        self.mode.setAccessibleName(tr("Buffers"))
        self.mode.setToolTip(tr("Automatic: short, and the reserve grows after a gap and goes back by itself. Shortest delay: about 3 ms less, may "
                                "crackle on a busy computer. By hand: what you choose stays"))
        self.buffer, self.reserve = NoWheelComboBox(), NoWheelComboBox()
        for box, sizes in ((self.buffer, listen.BUFFERS), (self.reserve, listen.RESERVES)):
            for n in sizes:
                box.addItem(f"{n}  ·  {self._ms(n):.1f} " + tr("ms"), n)
        self.buffer.setAccessibleName(tr("System buffer"))
        self.buffer.setToolTip(tr("How much sound the computer's sound system (PipeWire) works on at a time. By hand it holds for all programs "
                                  "while the guitar plays here. Too small: other programs crackle"))
        self.reserve.setAccessibleName(tr("Reserve"))
        self.reserve.setToolTip(tr("Sound the app keeps ready for moments when the computer is late. Too small: the guitar crackles"))
        for name, box in ((tr("Buffers"), self.mode), (tr("System buffer"), self.buffer), (tr("Reserve"), self.reserve)):
            row.addWidget(label(name, role="small", wrap=False))
            row.addWidget(box)
        row.addStretch(1)
        lay.addLayout(row)
        self.bar = BufferBar()
        lay.addWidget(self.bar)
        self.text = label("", role="small")
        self.text.setTextFormat(Qt.RichText)
        self.text.setMinimumHeight(3 * self.text.fontMetrics().lineSpacing() + 4)       # the window does not jump when the text gets longer
        lay.addWidget(self.text)
        self.mode.activated.connect(lambda _: self._chosen())
        self.buffer.activated.connect(lambda _: self._chosen())
        self.reserve.activated.connect(lambda _: self._chosen())
        sound.changed.connect(self.show_state)
        self._show_choice()
        self.show_state()

    @staticmethod
    def _ms(frames: float, rate: int = listen.RATE) -> float:
        return frames / rate * 1000

    def _show_choice(self):
        choice = self.sound.buffers
        self.mode.setCurrentIndex(self.mode.findData(choice.mode))
        for box, n in zip((self.buffer, self.reserve), choice.frames()):
            box.setCurrentIndex(box.findData(n))
            box.setEnabled(choice.mode == BY_HAND)

    def _chosen(self):
        choice = self.sound.buffers
        before = choice.mode, list(choice.by_hand)
        choice.mode = self.mode.currentData()
        if before[0] == BY_HAND == choice.mode:
            choice.by_hand = [self.buffer.currentData(), self.reserve.currentData()]
        self._show_choice()
        if before != (choice.mode, choice.by_hand):
            self.graph = None
            self.sound.buffers_changed()

    def _graph_seen(self, graph):
        self.graph = graph
        self.show_state()

    def showEvent(self, e):
        super().showEvent(e)
        self.watch.watch(self.sound.on)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.watch.watch(False)

    def show_state(self):
        s = self.sound.state if self.sound.on else {}
        self.watch.watch(self.sound.on and self.isVisible())
        if not self.sound.on:
            self.graph = None
        if "spare" not in s:
            self.bar.show_parts([])
            self.text.setText(tr("Switch the sound on to see the buffers as they are."))
            return
        block, spare, least = s.get("block", listen.BLOCK), s["spare"], s.get("least", s["spare"])
        parts = [(tr("Pieces from the pedal"), block, listen.RATE, C["ok"]), (tr("Reserve"), spare, listen.RATE, C["accent"])]
        if self.graph:
            parts.append((tr("System buffer"), *self.graph, C["warn"]))
        shown = [(name, self._ms(n, rate), color) for name, n, rate, color in parts]
        rest = s["delay_ms"] - sum(ms for _, ms, _ in shown)
        texts = [f'<span style="color:{color}">■</span> {name}: <b>{n}</b>' for name, n, _, color in parts]
        if rest > 0.05:
            shown.append((tr("Sound system and output"), rest, C["muted"]))
            texts.append(f'<span style="color:{C["muted"]}">■</span> ' + tr("Sound system and output: {ms} ms", ms=f"{rest:.1f}"))
        self.bar.show_parts(shown)
        notes = [tr("Gaps since it was switched on: {n}", n=s.get("gaps", 0))]
        if spare > least:
            notes.append(tr("The reserve grew from {least} after a gap and goes back by itself", least=least))
        asked = self.sound.buffers.frames()[0]
        if self.graph and abs(self._ms(*self.graph) - self._ms(asked)) > 0.35 * self._ms(asked):
            notes.append(tr("The system uses {n} instead of {asked}: its own settings or another program decide", n=self.graph[0], asked=asked))
        self.text.setText("&nbsp;&nbsp; ".join(texts) + "<br>" + ". ".join(notes))
