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


class Part(QWidget):
    """One line below the bar: color, name, how much it is now, and in plain words what it does."""

    def __init__(self, name: str, what: str, color: str):
        super().__init__()
        self.name, self.color = name, color
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.head = label("", role="small", wrap=False)
        self.head.setTextFormat(Qt.RichText)
        self.head.setFixedWidth(270)
        row.addWidget(self.head, 0, Qt.AlignTop)
        self.what = label(what, role="small")
        row.addWidget(self.what, 1)
        self.show_now()

    def show_now(self, ms: float | None = None, frames: int | None = None):
        now = "" if ms is None else f": <b>{ms:.1f} " + tr("ms") + "</b>"
        if frames is not None:
            now += " · " + tr("{n} samples", n=frames)
        self.head.setText(f'<span style="color:{C[self.color]}">■</span> {self.name}{now}')


class BuffersView(QWidget):
    """The choice, what it means, and what the buffers are at the moment. `sound` is the ComputerSound."""
    MEANS = {
        AUTO: tr("The app chooses. After a click it keeps more in reserve, and goes back by itself when the computer is calm. Right for most."),
        SHORTEST: tr("Less delay than automatic. When the computer is busy you may hear clicks: then choose Automatic."),
        BY_HAND: tr("What you choose stays. Clicks in the guitar: a larger reserve. Clicks in other programs: a larger system buffer."),
    }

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
        self.buffer, self.reserve = NoWheelComboBox(), NoWheelComboBox()
        for box, sizes in ((self.buffer, listen.BUFFERS), (self.reserve, listen.RESERVES)):
            for n in sizes:
                box.addItem(f"{n}  ·  {self._ms(n):.1f} " + tr("ms"), n)
        self.buffer.setAccessibleName(tr("System buffer"))
        self.reserve.setAccessibleName(tr("Reserve"))
        row.addWidget(label(tr("Buffers"), role="small", wrap=False))
        row.addWidget(self.mode)
        self.hand = QWidget()                                # the numbers to choose are there only when they count
        inner = QHBoxLayout(self.hand)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        for name, box in ((tr("Reserve"), self.reserve), (tr("System buffer"), self.buffer)):
            inner.addWidget(label(name, role="small", wrap=False))
            inner.addWidget(box)
        keep = self.hand.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self.hand.setSizePolicy(keep)
        row.addWidget(self.hand)
        row.addStretch(1)
        lay.addLayout(row)
        self.means = label("", role="small")
        lay.addWidget(self.means)
        self.bar = BufferBar()
        lay.addWidget(self.bar)
        self.pieces = Part(tr("Pieces from the pedal"), tr("The pedal sends the sound in small pieces, and the app waits for each one."), "ok")
        self.kept = Part(tr("Reserve"), tr("Sound kept ready for moments when the computer is late. Smaller: less delay, but clicks. Larger: no clicks, "
                                           "but the guitar comes later."), "accent")
        self.system = Part(tr("System buffer"), tr("How much sound the computer works on at a time, for all programs. Smaller: less delay, but more work "
                                                   "for the processor."), "warn")
        self.rest = Part(tr("Sound system and output"), tr("What the computer's sound system and the headphones' driver add. The app cannot change it."),
                         "muted")
        for part in (self.pieces, self.kept, self.system, self.rest):
            lay.addWidget(part)
        self.text = label("", role="small")
        self.text.setMinimumHeight(2 * self.text.fontMetrics().lineSpacing() + 4)       # the window does not jump when the text gets longer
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
        for box, n in zip((self.buffer, self.reserve), choice.by_hand):
            box.setCurrentIndex(box.findData(n))
        self.hand.setVisible(choice.mode == BY_HAND)
        self.means.setText(self.MEANS[choice.mode])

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
        elif "system" in s:                                  # Windows: the process that plays knows it
            self.graph = tuple(s["system"])
        if "spare" not in s:
            self.bar.show_parts([])
            for part in (self.pieces, self.kept, self.system, self.rest):
                part.show_now()
            self.text.setText(tr("Switch the sound on to see how long each part takes right now."))
            return
        spare, least = s["spare"], s.get("least", s["spare"])
        now = [(self.pieces, self._ms(s.get("block", listen.BLOCK)), s.get("block", listen.BLOCK)), (self.kept, self._ms(spare), spare)]
        if self.graph:
            now.append((self.system, self._ms(*self.graph), self.graph[0]))
        else:
            self.system.show_now()
        now.append((self.rest, max(0.0, s["delay_ms"] - sum(ms for _, ms, _ in now)), None))
        for part, ms, frames in now:
            part.show_now(ms, frames)
        self.bar.show_parts([(part.name, ms, C[part.color]) for part, ms, _ in now if ms > 0.05])
        gaps = s.get("gaps", 0)
        notes = [tr("No clicks since it was switched on.") if not gaps else tr("Clicks since it was switched on: {n}.", n=gaps)]
        if spare > least:
            notes.append(tr("The reserve is larger for a while because of a click, and goes back by itself."))
        if self.graph and self.sound.buffers.mode == BY_HAND and self.graph[0] != self.sound.buffers.by_hand[0]:
            notes.append(tr("This output does not offer the buffer you chose, the system uses the nearest one.") if "system" in s else
                         tr("The system does not use the buffer you chose: another program decides."))
        self.text.setText(" ".join(notes))
