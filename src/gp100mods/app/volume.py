"""The volumes in the sidebar, on every page: the guitar on this computer, everything the app plays itself, and the pedal's own MASTER."""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QGridLayout, QPushButton, QWidget

from gp100mods.i18n import tr

from .widgets import NoWheelSlider, label

PEDAL_MS = 4            # from the string to the USB cable: converter, two blocks of 64 samples, the USB buffer. Computed, not measured


MASTER_SEND_MS = 60     # a moved MASTER slider: sent at most this often
MASTER_REST_S = 1.5     # after a move, answers of the pedal that may be older than it are not shown


class VolumePanel(QWidget):
    masterMoved = Signal(int)

    def __init__(self, studio):
        super().__init__()
        self.studio, self.computer = studio, studio.computer
        grid = QGridLayout(self)
        grid.setContentsMargins(12, 2, 6, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        self.here = QPushButton()
        self.here.setCheckable(True)
        self.here.setProperty("chip", True)
        self.here.setStyleSheet("padding: 5px 4px;")                    # the Russian text needs the width
        self.here.clicked.connect(self._switch)
        grid.addWidget(self.here, 0, 0, 1, 2)
        self.guitar = self._slider(tr("Volume of the guitar on this computer"), self.computer.volume, self.computer.set_volume)
        self.music = self._slider(tr("Volume of tabs, metronome and examples"), studio.percent(), studio.set_volume)
        self.guitar_name = label(tr("Guitar"), role="small", wrap=False)
        for row, (left, right) in enumerate(((self.guitar_name, self.guitar), (label(tr("Music"), role="small", wrap=False), self.music)), 2):
            grid.addWidget(left, row, 0)
            grid.addWidget(right, row, 1)
        self.master = self._slider(tr("MASTER of the pedal"), 0, self._master_moved)
        self.master.setRange(0, 99)
        self.master_name = label(tr("Pedal"), role="small", wrap=False)
        grid.addWidget(self.master_name, 4, 0)
        grid.addWidget(self.master, 4, 1)
        self.master_at = 0.0
        self.master_timer = QTimer(self)
        self.master_timer.setSingleShot(True)
        self.master_timer.setInterval(MASTER_SEND_MS)
        self.master_timer.timeout.connect(lambda: self.masterMoved.emit(self.master.value()))
        self.show_master(None)
        self.more = QPushButton(tr("Delay and buffers…") if self.computer.POSSIBLE else tr("Sound on this computer…"))
        self.more.setProperty("link", True)
        self.more.setToolTip(tr("How the guitar gets to this computer's headphones: how long it takes, and what you can change"))
        self.more.clicked.connect(self._open)
        grid.addWidget(self.more, 1, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        grid.setRowMinimumHeight(0, 34)
        for w in (self.here, self.guitar_name, self.guitar):
            w.setVisible(self.computer.POSSIBLE)
        self.computer.changed.connect(self._show)
        self.computer.volumeChanged.connect(self._show)
        studio.volumeChanged.connect(self._show)
        self._show()

    @staticmethod
    def _slider(name, value, moved):
        s = NoWheelSlider(Qt.Horizontal)
        s.setRange(0, 100)
        s.setMinimumWidth(60)
        s.setValue(value)
        s.setAccessibleName(name)
        s.setToolTip(name)
        s.valueChanged.connect(moved)
        return s

    def _master_moved(self, value):
        self.master_at = time.monotonic()
        self.master.setToolTip(self._master_tip(value))
        if not self.master_timer.isActive():
            self.master_timer.start()

    @staticmethod
    def _master_tip(value):
        if value is None:
            return tr("MASTER of the pedal. It can be moved while the pedal is connected on the Effects page.")
        return tr("MASTER of the pedal: {value}. For its own jacks and headphones; the guitar on this computer has the slider above.", value=value)

    def show_master(self, value):
        """What the pedal says: 0..99, None = not connected."""
        self.master.setEnabled(value is not None)
        self.master_name.setEnabled(value is not None)
        if value is None:
            self.master_timer.stop()
        elif self.master.isSliderDown() or self.master_timer.isActive() or time.monotonic() - self.master_at < MASTER_REST_S:
            return
        else:
            self.master.blockSignals(True)
            self.master.setValue(value)
            self.master.blockSignals(False)
        self.master.setToolTip(self._master_tip(value))

    def _switch(self, on):
        if on:
            self.computer.start()
        else:
            self.computer.stop()

    def _open(self):
        from .computer_sound import ComputerSoundDialog
        ComputerSoundDialog(self.computer, self.window()).exec()

    def _show(self):
        on, error = self.computer.on, "" if self.computer.on else self.computer.error
        self.here.setChecked(on)
        self.here.setText(tr("Sound did not start") if error else tr("Sound on computer"))
        ms = self.computer.delay()
        if ms is not None:
            self.more.setText(tr("Delay: about {ms} ms…", ms=ms + PEDAL_MS))
            self.more.setToolTip(tr("From the string to this computer's output: about {pedal} ms in the pedal and the cable (computed) and {here} ms in this "
                                    "computer (as its sound system reports it). Wireless headphones add their own delay, which no program can see.",
                                    pedal=PEDAL_MS, here=ms))
        elif self.computer.POSSIBLE:
            self.more.setText(tr("Delay and buffers…"))
            self.more.setToolTip(tr("How the guitar gets to this computer's headphones: how long it takes, and what you can change"))
        self.here.setToolTip(error or tr("Hear the guitar and everything else on this computer's headphones or speakers: on or off"))
        self.guitar.setEnabled(on)
        self.guitar_name.setEnabled(on)
        for slider, value in ((self.guitar, self.computer.volume), (self.music, self.studio.percent())):
            if slider.value() != value and not slider.isSliderDown():
                slider.blockSignals(True)
                slider.setValue(value)
                slider.blockSignals(False)
