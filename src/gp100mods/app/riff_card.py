"""Play a riff once, then turn knobs with both hands: the computer plays it through the pedal's effects again and again."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton

from gp100mods.editor import protocol
from gp100mods.i18n import tr
from gp100mods.music import audio, riff
from gp100mods.music.audio import RATE

from .output_problem import OutputProblem
from .through import NoSound, Through
from .widgets import Card, label

IDLE, WAITING, RECORDING, STARTING, PLAYING = range(5)
AGAIN_MS = protocol.INPUT_S * 1000 // 4                       # the pedal goes back to the guitar when nobody asks again
TOO_SOFT_DB = 1.5


class RiffCard(Card):
    borrowSide = Signal(bool)                                 # EditorWorker.borrow_side: a side that records the guitar without effects
    findGain = Signal(object, object)                         # EditorWorker.find_gain
    begins = Signal()                                         # the computer's sound goes through the effects now: no other sound, please
    ends = Signal()                                           # and now it does not
    setInput = Signal(bool)                                   # EditorWorker.set_input

    def __init__(self):
        super().__init__()
        self.studio, self.sound, self.gain, self.state = None, None, None, IDLE
        self.through = self.player = None
        self._blocks, self._side = [], 0
        self.layout().setContentsMargins(14, 8, 14, 8)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.record_btn, self.play_btn = QPushButton(), QPushButton()
        self.record_btn.clicked.connect(self._record_clicked)
        self.play_btn.clicked.connect(self._play_clicked)
        row.addWidget(self.record_btn)
        row.addWidget(self.play_btn)
        self.text = label("", role="small")
        row.addWidget(self.text, 1)
        self.body.addLayout(row)
        self.problem = OutputProblem()
        self.problem.changed.connect(lambda _good: self._show())
        self.body.addWidget(self.problem)
        self.again = QTimer(self)
        self.again.setInterval(AGAIN_MS)
        self.again.timeout.connect(lambda: self.setInput.emit(True))
        self.end = QTimer(self)
        self.end.setSingleShot(True)
        self.end.setInterval(riff.LONGEST_S * 1000)
        self.end.timeout.connect(self._finish_recording)
        self.hide()
        self._show()

    def set_studio(self, studio):
        self.studio = studio
        try:
            self.sound = np.load(self._file(), allow_pickle=False).astype(np.float32)
        except (OSError, ValueError):
            self.sound = None
        self._show()

    def _file(self):
        return self.studio.directory / "riff.npy"

    def set_open(self, on: bool):
        if on:
            self.problem.check()
        else:
            self.stop()
            self.problem.leave()
        self.setVisible(on)

    # ---- what the buttons do
    def _record_clicked(self):
        if self.state == RECORDING:
            return self._finish_recording()
        self.stop()
        if not self.problem.check():
            return                                            # better now than after a riff well played
        self._set(WAITING, tr("One moment…"))
        self.borrowSide.emit(True)

    def _play_clicked(self):
        if self.state in (STARTING, PLAYING):
            return self.stop()
        if self.problem.check():
            self._start()

    def make_room(self):
        """Something else wants to play into the pedal."""
        if self.state in (STARTING, PLAYING):
            self.stop()

    def stop(self, say: str = "", connected: bool = True):
        """Whatever it does: the guitar is back."""
        before, self.state = self.state, IDLE
        self.again.stop()
        self.end.stop()
        if self.studio is not None:
            self.studio.release(self)
        for thing in (self.through, self.player):
            if thing is not None:
                thing.close() if thing is self.through else thing.stop()
        if before in (STARTING, PLAYING):
            audio.settle()                                    # the pedal would play the last tenth of a second without its effects
        self.through = self.player = None
        if before != IDLE:
            if self.studio is not None:
                self.studio.set_dry(None)
                if self.studio.computer is not None:
                    self.studio.computer.set_feeding(False)
            if connected:
                self.setInput.emit(False)
                self.borrowSide.emit(False)
        self._set(IDLE, say)
        if before in (STARTING, PLAYING):
            self.ends.emit()

    # ---- recording
    def side_ready(self, side, error: str):
        """The pedal records the guitar without effects on this side now (None: it cannot)."""
        if self.state != WAITING:
            return
        if side is None:
            return self.stop(error)
        self._side, self._blocks = side, []
        self.studio.set_dry(side)
        self.studio.listen(self, whole=self._hear, pitch=False)
        self.end.start()
        self._set(RECORDING, tr("Play your riff, then press Done. The silence around it is cut off."))

    def _hear(self, block):
        self._blocks.append(block[:, self._side].copy())

    def _finish_recording(self):
        if self.state != RECORDING:
            return
        self.end.stop()
        self.studio.release(self)
        sound = riff.cut(np.concatenate(self._blocks)) if self._blocks else None
        error, self._blocks = self.studio.error, []
        if sound is None:
            return self.stop(error or tr("Nothing was heard. Is the guitar plugged in and turned up?"))
        self.sound, self.gain = sound, None
        try:
            self.studio.directory.mkdir(parents=True, exist_ok=True)
            np.save(self._file(), sound, allow_pickle=False)
        except OSError:
            pass                                              # then it is gone when the app closes
        self._start()

    # ---- playing
    def _start(self):
        self.begins.emit()
        audio.settle()                                        # the end of a metronome that made room does not belong into the effects
        if self.gain is not None:
            return self._loop()
        self._set(STARTING, tr("Finding the right volume…"))
        self.through = Through(self.studio)
        try:
            self.through.open()
        except NoSound as e:
            return self.stop(str(e))
        self.findGain.emit(self.through, self.sound)

    def gain_ready(self, through, gain, error: str):
        if through is not self.through or self.state != STARTING:
            return
        self.through = None
        through.close()
        self.studio.set_dry(None)
        if gain is None:
            return self.stop(error)
        self.gain = gain
        self._loop()

    def _loop(self):
        to = audio.pedal_device()
        if to is None:
            return self.stop(tr("This computer does not see the pedal's sound card. Check the USB cable."))
        most = 1 / max(1e-6, float(np.abs(self.sound).max()))
        soft = 20 * np.log10(max(1.0, self.gain / most))
        player = self.player = self.studio.player_class(to=to)
        player.gain = min(self.gain, most)

        def again():
            player.add(self.sound, done=again)
        self.setInput.emit(True)
        if self.studio.computer is not None:
            self.studio.computer.set_feeding(True)
        player.start()
        again()
        self.again.start()
        self._set(PLAYING, tr("Turn up the pedal's volume in this computer's sound settings: your riff reaches the effects {db} dB too soft.",
                              db=round(soft)) if soft > TOO_SOFT_DB else
                  tr("Your riff plays through the effects. The guitar is silent until you press Stop."))

    # ---- what it shows
    def _set(self, state, text=""):
        self.state = state
        self._show(text)

    def _show(self, text=""):
        s, have = self.state, self.sound is not None
        self.record_btn.setText(tr("Done") if s == RECORDING else tr("Record a new riff") if have else tr("Record a riff"))
        good = self.problem.good
        self.record_btn.setEnabled(s == RECORDING or good and s not in (WAITING, STARTING))
        self.play_btn.setEnabled(good or s in (STARTING, PLAYING))
        self.text.setVisible(good or s != IDLE or bool(text))
        self.play_btn.setText(tr("Stop") if s in (STARTING, PLAYING) else tr("Play the riff"))
        self.play_btn.setVisible(have and s not in (WAITING, RECORDING))
        self.text.setText(text or (tr("{n} s recorded. It repeats while you turn the knobs.", n=round(len(self.sound) / RATE)) if have else
                                   tr("Play something once. The computer repeats it through the effects while you turn the knobs.")))
