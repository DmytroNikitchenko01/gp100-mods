"""A setting of the pedal as a slider, for the pages and windows that change them."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .widgets import NoWheelSlider, label


class SliderRow(QWidget):
    changed = Signal(int)

    def __init__(self, title: str, low: int, high: int, unit: str, about: str = ""):
        super().__init__()
        self.unit, self.signed = unit, low < 0
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(12)
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(label(title, role="strong", wrap=False))
        if about:
            text.addWidget(label(about, role="small"))
        row.addLayout(text, 3)
        self.slider = NoWheelSlider(Qt.Horizontal)
        self.slider.setRange(low, high)
        self.slider.setAccessibleName(title)
        self.slider.valueChanged.connect(self._moved)
        row.addWidget(self.slider, 2)
        self.value = label("", wrap=False)
        self.value.setFixedWidth(64)
        self.value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row.addWidget(self.value)

    def _moved(self, value):
        self.value.setText((f"{value:+d} {self.unit}" if self.signed and value else f"{value} {self.unit}").strip())
        if not self.signalsBlocked():
            self.changed.emit(value)

    def set(self, value: int):
        self.blockSignals(True)
        self.slider.setValue(value)
        self._moved(value)
        self.blockSignals(False)
