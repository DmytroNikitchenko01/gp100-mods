"""The buffers between the pedal and this computer's headphones: chosen by the app or by hand, and drawn as they are right now."""
from __future__ import annotations

import re
import shutil

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QMessageBox, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from gp100mods import listen
from gp100mods.i18n import tr

from . import short_output
from .theme import C
from .widgets import NoWheelComboBox, NoWheelSlider, app_settings, label
from .workers import Job

MODE, BUFFER, RESERVE = "editor/computer_buffers", "editor/computer_buffer", "editor/computer_reserve"
HEADPHONES, OTHERS, SHARE = "editor/computer_headphones", "editor/computer_others", "editor/computer_share"
AUTO, SHORTEST, BY_HAND, FAST = "auto", "shortest", "manual", "fast"
MODES = (FAST, AUTO) if listen.WINDOWS else (AUTO, SHORTEST, BY_HAND)          # the first one is chosen at the start. Smaller buffers save 2 ms of 30 on Windows
LOOK_MS = 3000


class Choice:
    """What the player chose, kept between starts; the frames that belong to it, and how gp100mods.listen is told."""

    def __init__(self):
        s = app_settings()
        old = SHORTEST if s.value("editor/computer_shortest", False, type=bool) else MODES[0]  # the switch of 0.14.0
        self.mode = s.value(MODE, old)
        if self.mode not in MODES:
            self.mode = MODES[0]
        self.by_hand = [self._known(s.value(BUFFER, listen.PERIOD), listen.BUFFERS, listen.PERIOD),
                        self._known(s.value(RESERVE, listen.SPARE), listen.RESERVES, listen.SPARE)]
        self.others = max(0, min(100, s.value(OTHERS, 50, int)))                                     # for FAST: the other programs; 50 = as they are
        self.share = s.value(SHARE, True, type=bool)         # for FAST: other programs may record the pedal. Without it they are refused, and do not say why
        self.headphones = s.value(HEADPHONES, "", str)       # for FAST: the system's id of an output, "" = the app finds them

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
        if self.mode == FAST:
            return ["--fast", "--others", str(self.others_gain()), *(["--share"] if self.share else []), *(["--headphones", self.headphones] if self.headphones else [])]
        return ["--shortest"] if self.mode == SHORTEST else []

    def others_gain(self) -> float:
        return round((self.others / 50) ** 2, 4)             # up to 12 dB louder

    def store(self):
        s = app_settings()
        for key, value in ((MODE, self.mode), (BUFFER, self.by_hand[0]), (RESERVE, self.by_hand[1]),
                           (HEADPHONES, self.headphones), (OTHERS, self.others), (SHARE, self.share)):
            s.setValue(key, value)


def outputs() -> list:
    """[(id, name)] of what the fast way can play on."""
    if not listen.WINDOWS:
        return []
    from gp100mods import fast_windows
    try:
        return [(device, name) for device, name, virtual in fast_windows.outputs() if not virtual]
    except OSError:
        return []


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
    seen = Signal(object)                                    # what `read` makes of the answer: (frames, rate) or None

    def __init__(self, parent=None, command=("pw-top", "-b", "-n", "2"), read=read_graph):
        super().__init__(parent)
        self.command, self.read, self.process = command, read, None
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
        self.seen.emit(self.read(bytes(p.readAllStandardOutput().data()).decode(errors="replace")))
        p.deleteLater()

    def close(self):
        self.timer.stop()
        p, self.process = self.process, None
        if p is not None:
            p.kill()
            p.waitForFinished(500)


class OtherMusic(QWidget):
    """Offers the short delay for headphones that another program opened with a long buffer, and to take that back (short_output)."""

    def __init__(self, sound, watch: GraphWatch | None = None):
        super().__init__()
        self.sound, self.output, self.job, self.error = sound, None, None, ""
        self.possible = None                                 # not asked yet
        self.watch = watch or GraphWatch(self, short_output.LOOK, short_output.read_output)
        self.watch.seen.connect(self._seen)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.text = label("", role="small")
        row.addWidget(self.text, 1)
        self.button = QPushButton()
        self.button.setAutoDefault(False)
        self.button.clicked.connect(self._clicked)
        row.addWidget(self.button, 0, Qt.AlignTop)
        self.show_state()

    def look(self, on: bool):
        if on and self.possible is None:
            self.possible = short_output.possible()
        self.watch.watch(bool(on and self.possible))
        self.show_state()

    def _seen(self, output):
        self.output = output
        self.show_state()

    def _long(self) -> bool:
        return bool(self.sound.on and self.output and self.output[1] > short_output.LONG and self.output[0] not in short_output.with_rule())

    def show_state(self):
        there = bool(self.possible and short_output.with_rule())
        long = bool(self.possible and self._long())
        self.setVisible(bool(self.job or self.error or there or long))
        self.button.setEnabled(self.job is None)
        self.button.setVisible(there or long)
        self.button.setText(tr("Shorten…") if long else tr("Undo…"))
        self.text.setText(tr("The sound system starts again…") if self.job else self.error or (
            tr("Another program opened the headphones first, with a long buffer. The guitar comes about 10 ms later.") if long else
            tr("The headphones keep a short buffer, also while other music plays.")))

    def _clicked(self):
        on = self._long()
        name = self.output[0] if on else short_output.with_rule()[0]
        text = tr("The app writes a small settings file for these headphones and starts the computer's sound system again. All sound stops for a moment, "
                  "and some programs have to be started again. You can undo it here.") if on else tr(
            "The app deletes its settings file and starts the computer's sound system again. All sound stops for a moment.")
        if QMessageBox.question(self, tr("Short delay while other music plays"), text) != QMessageBox.Yes:
            return
        again = self.sound.on
        self.sound.stop()
        self.error, self.output = "", None
        self.job = job = Job(0, lambda _progress: short_output.change(name, on), self)
        job.signals.done.connect(lambda *_: self._changed("", again))
        job.signals.failed.connect(lambda _id, why: self._changed(why, again))
        self.show_state()
        job.start()

    def _changed(self, error: str, again: bool):
        self.job, self.error = None, error
        if again:
            self.sound.start()
        self.show_state()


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
        AUTO: tr("Through Windows' own mixer: twice the delay, which you feel when you play. For when another program needs the headphones too, or you want to "
                 "hear what Windows or a virtual mixer adds to the sound.") if listen.WINDOWS else
        tr("The app chooses. After a click it keeps more in reserve, and goes back by itself when the computer is calm. Right for most."),
        SHORTEST: tr("Less delay than automatic. When the computer is busy you may hear clicks: then choose Automatic."),
        FAST: tr("About half the delay. The app has the headphones for itself and plays the sound of all other programs too, a moment later. "
                 "A program that was told to use these headphones, not the system's default, is silent meanwhile. Windows' volume keys then change the "
                 "other programs, the guitar has its own slider."),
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
        names = {FAST: tr("Fast"), AUTO: tr("Usual") if listen.WINDOWS else tr("Automatic"), SHORTEST: tr("Shortest delay"), BY_HAND: tr("By hand")}
        for mode in MODES:
            self.mode.addItem(names[mode], mode)
        title = tr("Way") if listen.WINDOWS else tr("Buffers")
        self.mode.setAccessibleName(title)
        self.buffer, self.reserve = NoWheelComboBox(), NoWheelComboBox()
        for box, sizes in ((self.buffer, listen.BUFFERS), (self.reserve, listen.RESERVES)):
            for n in sizes:
                box.addItem(f"{n}  ·  {self._ms(n):.1f} " + tr("ms"), n)
        self.buffer.setAccessibleName(tr("System buffer"))
        self.reserve.setAccessibleName(tr("Reserve"))
        row.addWidget(label(title, role="small", wrap=False))
        row.addWidget(self.mode)
        self.headphones = NoWheelComboBox()
        self.headphones.setAccessibleName(tr("Headphones"))
        self.headphones.setSizeAdjustPolicy(NoWheelComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.headphones.setMinimumContentsLength(30)
        row.addWidget(self.headphones)
        self.hand = QWidget()                                # the numbers to choose are there only when they count
        inner = QHBoxLayout(self.hand)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        for name, box in ((tr("Reserve"), self.reserve), (tr("System buffer"), self.buffer)):
            inner.addWidget(label(name, role="small", wrap=False))
            inner.addWidget(box)
        keep = self.hand.sizePolicy()
        keep.setRetainSizeWhenHidden(BY_HAND in MODES)
        self.hand.setSizePolicy(keep)
        row.addWidget(self.hand)
        row.addStretch(1)
        lay.addLayout(row)
        self.others = QWidget()
        inner = QHBoxLayout(self.others)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        inner.addWidget(label(tr("Other programs"), role="small", wrap=False))
        self.others_volume = NoWheelSlider(Qt.Horizontal)
        self.others_volume.setRange(0, 100)
        self.others_volume.setFixedWidth(170)
        self.others_volume.setAccessibleName(tr("Volume of the other programs"))
        self.others_volume.setToolTip(tr("Volume of the other programs. In the middle: as they are, all the way right: 12 dB louder."))
        self.others_volume.setValue(sound.buffers.others)
        self.others_volume.valueChanged.connect(sound.set_others)
        inner.addWidget(self.others_volume)
        inner.addStretch(1)
        lay.addWidget(self.others)
        self.share = QCheckBox(tr("Other programs may record the pedal"))
        self.share.setToolTip(tr("For voice messages and calls with the pedal as the microphone. Off: some ms less delay, but no other program can record it "
                                 "while the guitar plays here."))
        self.share.setChecked(sound.buffers.share)
        self.share.clicked.connect(lambda _: self._chosen())
        lay.addWidget(self.share)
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
        self.music = OtherMusic(sound)
        lay.addWidget(self.music)
        self.mode.activated.connect(lambda _: self._chosen())
        self.buffer.activated.connect(lambda _: self._chosen())
        self.reserve.activated.connect(lambda _: self._chosen())
        self.headphones.activated.connect(lambda _: self._chosen())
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
        self.headphones.setVisible(choice.mode == FAST)
        self.others.setVisible(choice.mode == FAST)
        self.share.setVisible(choice.mode == FAST)
        if choice.mode == FAST:
            self._list_headphones()
        self.hand.setVisible(choice.mode == BY_HAND)
        self.means.setText(self.MEANS[choice.mode])

    def _list_headphones(self):
        self.headphones.clear()
        self.headphones.addItem(tr("Headphones: found by the app"), "")
        for device, name in outputs():
            self.headphones.addItem(name, device)
        if self.sound.buffers.headphones and self.headphones.findData(self.sound.buffers.headphones) < 0:
            self.headphones.addItem(tr("Headphones that are not plugged in"), self.sound.buffers.headphones)
        self.headphones.setCurrentIndex(self.headphones.findData(self.sound.buffers.headphones))

    def _chosen(self):
        choice = self.sound.buffers
        before = choice.mode, list(choice.by_hand), choice.headphones, choice.share
        choice.mode = self.mode.currentData()
        if before[0] == FAST == choice.mode:
            choice.headphones, choice.share = self.headphones.currentData(), self.share.isChecked()
        if before[0] == BY_HAND == choice.mode:
            choice.by_hand = [self.buffer.currentData(), self.reserve.currentData()]
        self._show_choice()
        if before != (choice.mode, choice.by_hand, choice.headphones, choice.share):
            self.graph = None
            self.sound.buffers_changed()

    def _graph_seen(self, graph):
        self.graph = graph
        self.show_state()

    def showEvent(self, e):
        super().showEvent(e)
        self.watch.watch(self.sound.on)
        self.music.look(True)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.watch.watch(False)
        self.music.look(False)

    def show_state(self):
        s = self.sound.state if self.sound.on else {}
        self.watch.watch(self.sound.on and self.isVisible())
        self.music.show_state()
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
        if s.get("fast") == "no" and s.get("why") == listen.SLOW:
            notes.append(tr("In the fast way these headphones took the sound too slowly and it crackled, so it takes the usual one now."))
        elif s.get("fast") == "no":
            notes.append(tr("The fast way is not possible with these headphones, so the sound takes the usual one. Windows says: {why}.", why=s.get("why", "")))
        elif s.get("fast") == "output":
            notes.append(tr("Another program records the pedal, so about 3 ms cannot be saved."))
        if s.get("filters"):
            notes.append(tr("Equalizer APO: its balance is heard here, its filters are not."))
        if spare > least:
            notes.append(tr("The reserve is larger for a while because of a click, and goes back by itself."))
        if self.graph and self.sound.buffers.mode == BY_HAND and self.graph[0] != self.sound.buffers.by_hand[0]:
            notes.append(tr("This output does not offer the buffer you chose, the system uses the nearest one.") if "system" in s else
                         tr("The system does not use the buffer you chose: another program decides."))
        self.text.setText(" ".join(notes))
