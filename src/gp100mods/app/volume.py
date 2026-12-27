"""The volumes in the bar below every page: the guitar on this computer, everything the app plays itself, and the pedal's own."""
from __future__ import annotations

import time

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from gp100mods.i18n import tr

from .level_meter import LevelMeter
from .theme import C
from .widgets import NoWheelSlider, label

PEDAL_MS = 4            # from the string to the USB cable: converter, two blocks of 64 samples, the USB buffer. Computed, not measured


MASTER_SEND_MS = 60     # a moved MASTER slider: sent at most this often
MASTER_REST_S = 1.5     # after a move, answers of the pedal that may be older than it are not shown


class VolumePanel(QWidget):
    masterMoved = Signal(int)

    def __init__(self, studio):
        super().__init__()
        self.studio, self.computer = studio, studio.computer
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        self.guitar = self._slider(tr("Volume of the guitar on this computer"), self.computer.volume, self.computer.set_volume)
        self.music = self._slider(tr("Volume of tabs, practice and examples. The metronome and the drums have a volume of their own, in their list."),
                                  studio.percent(), studio.set_volume)
        self.guitar_name, self.music_name = (label(t, role="small", wrap=False) for t in (tr("Guitar"), tr("Music")))
        self.master = self._slider(tr("Master"), 0, self._master_moved)
        self.master.setRange(0, 99)
        self.master_name = label("", role="small", wrap=False)
        self.master_name.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.phones = True
        width = self.master_name.fontMetrics().horizontalAdvance
        self.master_name.setMinimumWidth(max(width(tr("Master")), width(tr("Phones"))) + 2)     # no jump when the pedal changes between them
        self.master_at = 0.0
        self.master_timer = QTimer(self)
        self.master_timer.setSingleShot(True)
        self.master_timer.setInterval(MASTER_SEND_MS)
        self.master_timer.timeout.connect(lambda: self.masterMoved.emit(self.master.value()))
        self.show_phones(False)
        self.show_master(None)
        self.here = QPushButton()
        self.here.setCheckable(True)
        self.here.setProperty("side", True)
        self.here.setCursor(Qt.PointingHandCursor)
        self.here.clicked.connect(self._switch)
        self.more = QPushButton("…")
        self.more.setProperty("link", True)
        self.more.setAccessibleName(tr("Delay and buffers…") if self.computer.POSSIBLE else tr("Sound on this computer…"))
        self.more.clicked.connect(self._open)
        self.more.setCursor(Qt.PointingHandCursor)
        self.more.setStyleSheet("padding: 0; text-align: center;")
        self.more.setFixedWidth(width("000 ms") + 8)
        self.guitar_name.setMinimumWidth(max(width(tr("Guitar")), width(tr("CLIP"))))
        self.meter = LevelMeter()
        self.meter.cutChanged.connect(self._show_cut)
        self.computer.level.connect(self.meter.show_level)
        guitar = QVBoxLayout()                                # the level below the name and the slider: no wider than they are
        guitar.setSpacing(2)
        above = QHBoxLayout()
        above.setSpacing(5)
        above.addWidget(self.guitar_name)
        above.addWidget(self.guitar)
        guitar.addStretch(1)
        guitar.addLayout(above)
        guitar.addWidget(self.meter)
        guitar.addStretch(1)
        row.addLayout(guitar)
        row.addSpacing(5)
        for w in (self.music_name, self.music, self.master_name, self.master, self.here, self.more):
            row.addWidget(w)
            if w in (self.music, self.master):
                row.addSpacing(7)                             # a name belongs to the slider behind it
        self.wordless = None
        self.set_narrow(False, False)
        for w in (self.here, self.guitar_name, self.guitar, self.meter):
            w.setVisible(self.computer.POSSIBLE)
        self.computer.changed.connect(self._show)
        self.computer.volumeChanged.connect(self._show)
        studio.volumeChanged.connect(self._show)
        self._show()

    def set_narrow(self, thin: bool, wordless: bool, tight: bool = False):
        """In a narrow window: shorter sliders, then the switch as an icon only."""
        for s in (self.guitar, self.music, self.master):
            s.setFixedWidth(46 if tight else 52 if thin else 70)
        if wordless != self.wordless:
            self.wordless = wordless
            sizes = []
            for text in (tr("Sound did not start"), tr("Sound on computer")):       # as wide for both: nothing beside it moves
                self.here.setText("" if wordless else text)
                sizes.append(self.here.sizeHint().width())
            self.here.setFixedWidth(max(sizes) + (24 if self.here.icon().isNull() else 0))         # and its icon, which comes later
            self.here.setStyleSheet("text-align: center;" if wordless else "")

    @staticmethod
    def _slider(name, value, moved):
        s = NoWheelSlider(Qt.Horizontal)
        s.setRange(0, 100)
        s.setValue(value)
        s.setAccessibleName(name)
        s.setToolTip(name)
        s.valueChanged.connect(moved)
        return s

    def _show_cut(self, cut: bool):
        self.guitar_name.setText(tr("CLIP") if cut else tr("Guitar"))
        self.guitar_name.setStyleSheet(f"color:{C['danger']}" if cut else "")

    def _master_moved(self, value):
        self.master_at = time.monotonic()
        self.master.setToolTip(self._master_tip(value))
        if not self.master_timer.isActive():
            self.master_timer.start()

    def _master_tip(self, value):
        if value is None:
            return tr("The pedal's own volume. It can be moved while the pedal is connected.")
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
        text = tr("Sound did not start") if error else tr("Sound on computer")
        self.here.setText("" if self.wordless else text)
        self.here.setAccessibleName(text)
        ms = self.computer.delay()
        if ms is not None:
            self.more.setText(tr("{ms} ms", ms=ms + PEDAL_MS))
            self.more.setToolTip(tr("From the string to this computer's output: about {pedal} ms in the pedal and the cable (computed) and {here} ms in this "
                                    "computer (as its sound system reports it). Wireless headphones add their own delay, which no program can see.",
                                    pedal=PEDAL_MS, here=ms))
        else:
            self.more.setText("…")
            self.more.setToolTip(tr("Delay and buffers: how the guitar gets to this computer's headphones, how long it takes, and what you can change"))
        self.here.setToolTip(error or tr("Hear the guitar and everything else on this computer's headphones or speakers: on or off"))
        self.guitar.setEnabled(on)
        self.guitar_name.setEnabled(on)
        if not on:
            self.meter.clear()
        for slider, value in ((self.guitar, self.computer.volume), (self.music, self.studio.percent())):
            if slider.value() != value and not slider.isSliderDown():
                slider.blockSignals(True)
                slider.setValue(value)
                slider.blockSignals(False)
