"""Starts and stops the process that plays the pedal's sound on the computer (gp100mods.listen), and the card that controls it."""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from gp100mods import listen, valeton
from gp100mods.editor import protocol
from gp100mods.i18n import tr

from .editor_widgets import Switch
from .sound_buffers import FAST, BuffersView, Choice
from .theme import C, keyboard_focus
from .widgets import Card, NoWheelSlider, app_settings, label
from .volume import PEDAL_MS
from .workers import tr_foreign

VOLUME = "editor/computer_volume"
# What gp100mods.listen says with something of its own in it (it speaks English only); its other texts are looked up as they are
FROM_LISTEN = (
    "The pedal does not send its sound. Is its USB sound card switched off in the Editor's settings? ({reason})",
    "The computer's sound output does not work: {reason}.", "{name} has none of the sample formats this program knows",
)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ComputerSound(QObject):
    """Off when the app starts: nobody wants to be surprised by a loud guitar."""
    changed = Signal()
    volumeChanged = Signal()
    level = Signal(float)                                    # how loud the pedal sends the guitar; 1 = where it cuts off
    starting = Signal()                                      # the pedal's sound card must be free now
    POSSIBLE = listen.POSSIBLE

    def __init__(self, parent=None, command=None):
        super().__init__(parent)
        self.command = command or self._command()
        self.process, self.state, self.error, self.sides = None, {}, "", "both"
        self._delays = []                                    # of the last three seconds: it moves a little all the time
        self.recording = {}                                  # what the pedal's two USB sides are set to
        self.ceiling = 1.0                                   # as loud as the recording can get: its level on the pedal may be turned down
        self.all_dry = False                                 # the pedal records the guitar without its effects on both sides
        self._room = tempfile.TemporaryDirectory(prefix="gp100-", ignore_cleanup_errors=True)
        self.tap = str(free_port() if listen.WINDOWS else Path(self._room.name) / "tap")       # here the process hands on what it records
        self.note = valeton.user_data_dir() / "default_output.json"                             # the output before the fast way changed it
        self._put_back()                                     # the computer or the app may have crashed
        self.volume = max(0, min(100, app_settings().value(VOLUME, 40, type=int)))
        self.buffers = Choice()

    @staticmethod
    def _command() -> list:
        return [sys.executable, "--listen"] if getattr(sys, "frozen", False) else [sys.executable, "-m", "gp100mods.listen"]

    def _put_back(self):
        """The process does it itself, unless it was killed."""
        if listen.WINDOWS and self.note.exists():
            from gp100mods import fast_windows
            fast_windows.put_back(self.note)

    @property
    def on(self) -> bool:
        return self.process is not None

    def delay(self) -> int | None:
        """Milliseconds this computer adds: the one number every place in the app shows. None = not known yet."""
        return round(sum(self._delays) / len(self._delays)) if self.on and self._delays else None

    def gain(self) -> float:
        return round((self.volume / 100) ** 2, 4)            # an ear hears equal steps rather this way

    def start(self):
        if self.on:
            return
        self.state, self.error, self._delays = {}, "", []
        self.starting.emit()
        p = self.process = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        if getattr(sys, "frozen", False):                    # the system's sound libraries must find the system's other libraries
            env.remove("LD_LIBRARY_PATH")
            if env.contains("LD_LIBRARY_PATH_ORIG"):
                env.insert("LD_LIBRARY_PATH", env.value("LD_LIBRARY_PATH_ORIG"))
        else:
            source = str(Path(__file__).resolve().parents[2])
            env.insert("PYTHONPATH", os.pathsep.join(x for x in (source, env.value("PYTHONPATH")) if x))
        p.setProcessEnvironment(env)
        p.readyReadStandardOutput.connect(lambda: self._read(p))
        p.finished.connect(lambda *_: self._ended(p))
        p.errorOccurred.connect(lambda what: what == QProcess.FailedToStart and self._ended(p))
        p.start(self.command[0], [*self.command[1:], "--volume", str(self.gain()), "--sides", self.sides,
                                     "--tap", self.tap, *self.buffers.arguments(), *(["--note", str(self.note)] if self.buffers.mode == FAST else [])])
        self.changed.emit()

    def stop(self):
        p, self.process = self.process, None
        if p is None:
            return
        p.closeWriteChannel()                                # the process ends by itself when nobody talks to it any more
        if not p.waitForFinished(3000):
            p.kill()
            p.waitForFinished(1000)
        p.deleteLater()
        self._put_back()
        self.state = {}
        self.changed.emit()

    def set_volume(self, percent: int):
        self.volume = percent
        app_settings().setValue(VOLUME, percent)
        self.volumeChanged.emit()
        if self.on:
            self.process.write(f"volume {self.gain()}\n".encode())

    def set_others(self, percent: int):
        """How loud the fast way plays the other programs."""
        self.buffers.others = percent
        self.buffers.store()
        if self.on and self.buffers.mode == FAST:
            self.process.write(f"others {self.buffers.others_gain()}\n".encode())

    def set_feeding(self, on: bool):
        """The app plays into the pedal's effects: the fast way must not play the same sound a second time, without them."""
        if self.on and self.buffers.mode == FAST:
            self.process.write(f"feeding {int(on)}\n".encode())

    def buffers_changed(self):
        self.buffers.store()
        if self.on:                                          # the process reads it when it starts
            self.stop()
            self.start()

    def set_recording(self, settings: dict):
        """What the pedal records (its settings): with one side dry, only the side with the effects is played, in both ears."""
        self.recording = {s: settings.get(s) for s in ("usb_left", "usb_right")}
        if settings.get("usb_record_db") is not None:
            self.ceiling = min(1.0, 10 ** (settings["usb_record_db"] / 20))     # the pedal cuts off first and turns down then
        dry = [v == protocol.DRY for v in self.recording.values()]
        self.all_dry = all(dry)
        sides = "right" if dry == [True, False] else "left" if dry == [False, True] else "both"
        if sides != self.sides:
            self.sides = sides
            if self.on:
                self.process.write(f"sides {sides}\n".encode())

    def _read(self, p):
        while p is self.process and p.canReadLine():
            try:
                line = json.loads(bytes(p.readLine().data()))
            except ValueError:
                continue
            if "level" in line:
                self.level.emit(line["level"] / self.ceiling)
                continue
            if "error" in line:
                self.error = tr_foreign(line["error"], FROM_LISTEN)
            else:
                self.state = line
                if "delay_ms" in line:
                    self._delays = [*self._delays, line["delay_ms"]][-6:]
            self.changed.emit()

    def _ended(self, p):
        if p is not self.process:
            return                                           # stopped by us
        self._read(p)
        self.process, self.state = None, {}
        self._put_back()
        self.error = self.error or tr("The sound on this computer stopped.")
        p.deleteLater()
        self.changed.emit()


class ComputerCard(Card):
    WHAT = tr("Hear the guitar with its effects on this computer's own headphones or speakers.")
    NOT_HERE = tr("Works on Linux and Windows only so far.")

    def __init__(self, sound: ComputerSound):
        super().__init__()
        self.sound = sound
        self.layout().setContentsMargins(14, 12, 14, 12)
        row = QHBoxLayout()
        row.setSpacing(10)
        title = QLabel(tr("THIS COMPUTER"))
        title.setObjectName("cardTitle")
        row.addWidget(title)
        self.switch = Switch()
        self.switch.setAccessibleName(tr("Play on this computer"))
        self.switch.setToolTip(tr("Plays what the pedal records over USB. For the sound with effects, both recording sides on the pedal must be "
                                  "Effect (Global > USB Audio)"))
        self.switch.clicked.connect(lambda on: sound.start() if on else sound.stop())
        row.addWidget(self.switch)
        self.text = label("", role="small")
        row.addWidget(self.text, 1)
        self.slider = NoWheelSlider(Qt.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setFixedWidth(170)
        self.slider.setAccessibleName(tr("Volume on this computer"))
        self.slider.setToolTip(tr("Volume on this computer only"))
        self.slider.setValue(sound.volume)
        self.slider.valueChanged.connect(sound.set_volume)
        sound.volumeChanged.connect(lambda: self.slider.setValue(sound.volume))
        row.addWidget(label(tr("Volume"), role="small", wrap=False))
        row.addWidget(self.slider)
        self.body.addLayout(row)
        self.buffers = BuffersView(sound)
        self.body.addWidget(self.buffers)
        self.buffers.setVisible(sound.POSSIBLE)
        self.setEnabled(sound.POSSIBLE)
        sound.changed.connect(self.show_state)
        self.show_state()

    def show_state(self):
        s = self.sound
        self.switch.setChecked(s.on)
        bad = not s.on and bool(s.error)
        if not s.POSSIBLE:
            text = self.NOT_HERE
        elif bad:
            text = s.error
        elif not s.on:
            text = self.WHAT
        elif s.delay() is None:
            text = tr("Starting…")
        else:
            text = tr("From the string to the sound about {all} ms: pedal {pedal} + computer {here}.", all=PEDAL_MS + s.delay(), pedal=PEDAL_MS,
                      here=s.delay())
        self.text.setText(text)
        self.text.setStyleSheet(f"color:{C['danger']}" if bad else "")


class ComputerSoundDialog(QDialog):
    """The window for how this computer plays the guitar. The pedal's own output settings are another one: outputs_dialog."""

    def __init__(self, sound: ComputerSound, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Sound on this computer"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)
        lay.addWidget(label(tr("How the guitar gets to this computer's headphones, and how long it takes. Nothing here changes the pedal or its jacks."),
                            role="small"))
        self.card = ComputerCard(sound)
        lay.addWidget(self.card)
        foot = QHBoxLayout()
        foot.addWidget(label(tr("Wireless headphones add their own delay, which no program can see."), role="small"), 1)
        self.close_btn = QPushButton(tr("Close"))
        self.close_btn.clicked.connect(self.accept)
        foot.addWidget(self.close_btn)
        lay.addLayout(foot)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        keyboard_focus(self)
        width = max(800, self.sizeHint().width())            # the texts wrap, so the height a window needs follows from its width
        self.setMinimumSize(width, lay.heightForWidth(width))
        self.finished.connect(lambda _: (self.card.buffers.watch.close(), self.card.buffers.music.watch.close()))
