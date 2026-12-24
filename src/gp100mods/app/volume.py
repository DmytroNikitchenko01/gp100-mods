"""The sound part of the sidebar, on every page: the guitar on this computer, everything the app plays itself, and the pedal's own volume."""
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
        grid.setContentsMargins(0, 0, 0, 0)                             # its buttons are as wide as those of the menu
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(0)
        self.title = label(tr("SOUND"), role="caps", wrap=False)
        self.title.setIndent(12)
        grid.addWidget(self.title, 0, 0, 1, 2)
        self.here = QPushButton()
        self.here.setCheckable(True)
        self.here.setProperty("side", True)
        self.here.setCursor(Qt.PointingHandCursor)
        self.here.clicked.connect(self._switch)
        grid.addWidget(self.here, 2, 0, 1, 2)
        self.guitar = self._slider(tr("Volume of the guitar on this computer"), self.computer.volume, self.computer.set_volume)
        self.music = self._slider(tr("Volume of tabs, practice and examples. The drums and the metronome above the effects have a volume of their own."), studio.percent(), studio.set_volume)
        self.guitar_name = label(tr("Guitar"), role="small", wrap=False)
        for row, (left, right) in enumerate(((self.guitar_name, self.guitar), (label(tr("Music"), role="small", wrap=False), self.music)), 6):
            left.setIndent(12)
            grid.addWidget(left, row, 0)
            grid.addWidget(right, row, 1)
        self.master = self._slider(tr("Master"), 0, self._master_moved)
        self.master.setRange(0, 99)
        self.master_name = label("", role="small", wrap=False)
        self.master_name.setIndent(12)
        self.phones = True
        width = self.master_name.fontMetrics().horizontalAdvance
        grid.setColumnMinimumWidth(0, 12 + max(width(tr("Master")), width(tr("Phones"))))       # no jump when the pedal changes between them
        grid.addWidget(self.master_name, 8, 0)
        grid.addWidget(self.master, 8, 1)
        self.master_at = 0.0
        self.master_timer = QTimer(self)
        self.master_timer.setSingleShot(True)
        self.master_timer.setInterval(MASTER_SEND_MS)
        self.master_timer.timeout.connect(lambda: self.masterMoved.emit(self.master.value()))
        self.show_phones(False)
        self.show_master(None)
        self.more = QPushButton(tr("Delay and buffers…") if self.computer.POSSIBLE else tr("Sound on this computer…"))
        self.more.setProperty("link", True)
        self.more.setToolTip(tr("How the guitar gets to this computer's headphones: how long it takes, and what you can change"))
        self.more.clicked.connect(self._open)
        self.more.setCursor(Qt.PointingHandCursor)
        self.more.setStyleSheet("padding: 4px 0 4px 12px;")             # close to its button, apart from the sliders
        grid.addWidget(self.more, 3, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        self.grid = grid
        self.set_tight(False)
        for w in (self.here, self.guitar_name, self.guitar):
            w.setVisible(self.computer.POSSIBLE)
        self.computer.changed.connect(self._show)
        self.computer.volumeChanged.connect(self._show)
        studio.volumeChanged.connect(self._show)
        self._show()

    def set_tight(self, tight: bool):
        """In a low window: no heading and smaller distances, or the buttons would be squeezed."""
        self.title.setVisible(not tight)
        for row, height in {1: 0 if tight else 4, 4: 0 if tight else 6, **dict.fromkeys((6, 7, 8), 20 if tight else 24), 9: 4 if tight else 10}.items():
            self.grid.setRowMinimumHeight(row, height)

    def add_button(self, button):
        """A button of the same kind below the sliders."""
        self.grid.addWidget(button, 10, 0, 1, 2)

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

    def _master_tip(self, value):
        if value is None:
            return tr("The pedal's own volume. It can be moved while the pedal is connected on the Effects page.")
        if self.phones:
            return tr("Phones on the pedal's screen: {value}. The volume of its headphone settings, which play now. The guitar on this computer has a "
                      "slider of its own.", value=value)
        return tr("Master on the pedal's screen: {value}. The volume of its jacks, whose settings play now. The guitar on this computer has a slider "
                  "of its own.", value=value)

    def show_phones(self, phones: bool):
        """The pedal keeps two volumes, for the jacks and for headphones; the slider moves the one that plays and has its name."""
        if phones == self.phones:
            return
        self.phones = phones
        self.master_name.setText(tr("Phones") if phones else tr("Master"))
        self.master.setAccessibleName(tr("Phones") if phones else tr("Master"))
        self.master_timer.stop()                                        # a move meant for the other volume
        self.master_at = 0.0
        self.master.setToolTip(self._master_tip(self.master.value() if self.master.isEnabled() else None))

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
