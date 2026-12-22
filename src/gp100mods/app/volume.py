"""The two volumes in the sidebar, on every page: the guitar on this computer, and everything the app plays itself."""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QGridLayout, QPushButton, QWidget

from gp100mods.i18n import tr

from .widgets import NoWheelSlider, label

PEDAL_MS = 4            # from the string to the USB cable: converter, two blocks of 64 samples, the USB buffer. Computed, not measured


class VolumePanel(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio, self.computer = studio, studio.computer
        grid = QGridLayout(self)
        grid.setContentsMargins(12, 2, 6, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        self.guitar_btn = QPushButton(tr("Guitar"))
        self.guitar_btn.setCheckable(True)
        self.guitar_btn.setProperty("chip", True)
        self.guitar_btn.setToolTip(tr("Hear the pedal on this computer: on or off"))
        self.guitar_btn.clicked.connect(lambda on: self.computer.start() if on else self.computer.stop())
        self.guitar = self._slider(tr("Volume of the guitar on this computer"), self.computer.volume, self.computer.set_volume)
        self.music = self._slider(tr("Volume of tabs, metronome and examples"), studio.percent(), studio.set_volume)
        name = label(tr("Music"), wrap=False)
        name.setAlignment(Qt.AlignCenter)
        for row, (left, right) in enumerate(((self.guitar_btn, self.guitar), (name, self.music))):
            grid.addWidget(left, row, 0)
            grid.addWidget(right, row, 1)
        if not self.computer.POSSIBLE:
            self.guitar_btn.hide()
            self.guitar.hide()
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

    def _show(self):
        self.guitar_btn.setChecked(self.computer.on)
        for slider, value in ((self.guitar, self.computer.volume), (self.music, self.studio.percent())):
            if slider.value() != value and not slider.isSliderDown():
                slider.blockSignals(True)
                slider.setValue(value)
                slider.blockSignals(False)


class DelayText(QObject):
    """Shows in a label how long a note takes from the string to this computer's output."""

    def __init__(self, text, computer):
        super().__init__(text)
        self.text, self.computer, self.seen = text, computer, []
        computer.changed.connect(self.show)
        self.show()

    def show(self):
        ms = self.computer.state.get("delay_ms") if self.computer.on else None
        if ms is None:
            self.seen = []
            self.text.hide()
            return
        self.seen = (self.seen + [ms])[-6:]                           # three seconds: it moves a little all the time
        here = sum(self.seen) / len(self.seen)
        self.text.setText(tr("String to sound: about {ms} ms", ms=round(here + PEDAL_MS)))
        self.text.setToolTip(tr("From the string to this computer's output: about {pedal} ms in the pedal and the cable (computed) and {here} ms in this "
                                "computer (as its sound system reports it). Wireless headphones add their own delay, which no program can see.",
                                pedal=PEDAL_MS, here=round(here)))
        self.text.show()
