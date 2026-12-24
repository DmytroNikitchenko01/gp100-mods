"""How the pedal behaves while the computer plays sound through it, and the two effect limits: a card of the Pedal settings page, and the
first-time setup card. Protocol 9 pedals remember both settings."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QRadioButton, QVBoxLayout, QWidget)

from gp100mods.i18n import tr

from .theme import C
from .widgets import Card, NoWheelSlider, label

AUTO, FULLPOWER = "auto", "fullpower"
DEFAULT_MODE = FULLPOWER
WHY = tr("When your computer plays sound through the pedal (music, videos, calls), the pedal has to receive and send that sound over USB. "
         "That uses part of its processing power, so there is less room for effects.")
MODES = [
    (FULLPOWER, tr("Full power"), tr("Recommended"),
     tr("No effects are ever switched off and your computer's sound plays through the pedal. A heavy preset can make the sound crackle "
        "while it does. If that happens, use Auto.")),
    (AUTO, tr("Auto"), "",
     tr("While your computer plays sound through the pedal, effects that no longer fit are switched off, then come back when the sound "
        "stops. The Editor and the pedal's screen tell you.")),
]
class ModePicker(QFrame):
    """Radio cards, one per mode."""

    def __init__(self, mode: str):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for key, name, tag, text in MODES:
            card = QFrame()
            card.setObjectName("card")
            v = QVBoxLayout(card)
            v.setContentsMargins(14, 10, 14, 10)
            v.setSpacing(4)
            row = QHBoxLayout()
            rb = QRadioButton(name)
            rb.setChecked(key == mode)
            self.group.addButton(rb)
            self.buttons[key] = rb
            row.addWidget(rb)
            if tag:
                badge = QLabel(tag)
                badge.setStyleSheet(f"color:{C['ok']}; font-weight:600")
                row.addWidget(badge)
            row.addStretch(1)
            v.addLayout(row)
            desc = QLabel(text)
            desc.setProperty("role", "small")
            desc.setWordWrap(True)
            desc.setContentsMargins(26, 0, 0, 0)
            v.addWidget(desc)
            lay.addWidget(card)

    def set_mode(self, mode: str):
        self.buttons[mode].setChecked(True)

    def mode(self) -> str:
        return next((k for k, b in self.buttons.items() if b.isChecked()), DEFAULT_MODE)


class LimitCard(QFrame):
    """One limit as a slider in percent. 100 % = the recommended standalone limit (`ref` units); the units are shown below."""

    def __init__(self, title: str, text: str, lo: int, hi: int, pct: int, rec: int, ref: int, note: str):
        super().__init__()
        self.setObjectName("card")
        self.ref, self.rec, self.note = ref, rec, note
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 10, 14, 12)
        v.setSpacing(4)
        head = QHBoxLayout()
        t = QLabel(title)
        t.setStyleSheet("font-weight:600")
        head.addWidget(t)
        head.addStretch(1)
        self.value = QLabel()
        self.value.setStyleSheet("font-weight:600; font-size:15px")
        head.addWidget(self.value)
        v.addLayout(head)
        d = QLabel(text)
        d.setProperty("role", "small")
        d.setWordWrap(True)
        v.addWidget(d)
        row = QHBoxLayout()
        self.slider = NoWheelSlider(Qt.Horizontal)
        self.slider.setRange(lo, hi)
        self.slider.setValue(pct)
        row.addWidget(self.slider, 1)
        self.reset = QPushButton(tr("Recommended: {percent}%", percent=rec))
        self.reset.clicked.connect(lambda: self.slider.setValue(self.rec))
        row.addWidget(self.reset)
        v.addLayout(row)
        self.units = QLabel()
        self.units.setProperty("role", "small")
        v.addWidget(self.units)
        self.slider.valueChanged.connect(self._show)
        self._show()

    def _show(self):
        self.value.setText(f"{self.slider.value()}%")
        self.units.setText(tr("= {units} of the pedal's {all} units. {note}", units=self.units_value(), all=self.ref,
                              note=self.note).strip())

    def units_value(self) -> int:
        return round(self.slider.value() * self.ref / 100)


class UsbAudioCard(Card):
    """The mode, and behind "Advanced" the two limits. A change is told at once (`changed`), a slider's when it rests.

    `default_limits` = the recommended (standalone, usb) in pedal units; 100 % = default_limits[0]."""
    changed = Signal()

    def __init__(self, default_limits=(76, 65)):
        super().__init__(tr("USB audio"))
        self.default_limits = tuple(default_limits)
        ref = self.default_limits[0]
        self.body.addWidget(label(WHY + " " + tr("Choose what the pedal should do about that."), role="small"))
        self.picker = ModePicker(DEFAULT_MODE)
        self.picker.group.buttonClicked.connect(self._changed_now)
        self.body.addWidget(self.picker)
        row = QHBoxLayout()
        self.more = QPushButton(tr("Advanced"))
        self.more.setCheckable(True)
        self.more.toggled.connect(self._open)
        row.addWidget(self.more)
        row.addStretch(1)
        self.body.addLayout(row)
        self.advanced = QWidget()
        body = QVBoxLayout(self.advanced)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)
        body.addWidget(label(tr("How much effect load the pedal accepts. 100% is the recommended limit. Change this only if you have a "
                                "reason: a limit that is too high makes the sound crackle or the screen slow, so 100% is the most you can set."),
                             role="small"))
        self.normal = LimitCard(tr("Normal limit"), tr("How full a preset may get when the pedal is on its own."), 60, 100, 100, 100, ref, "")
        rec_usb = round(100 * self.default_limits[1] / ref)
        self.usb = LimitCard(tr("Limit while the computer plays sound through the pedal"),
                             tr("Effects past this line switch off while USB audio plays, and come back when it stops. Never above the normal "
                                "limit. Only used in Auto mode."), 20, 100, rec_usb, rec_usb, ref, "")
        body.addWidget(self.normal)
        body.addWidget(self.usb)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet(f"color:{C['warn']}")
        body.addWidget(self.warning)
        self.advanced.hide()
        self.body.addWidget(self.advanced)
        self._rest = QTimer(self)
        self._rest.setSingleShot(True)
        self._rest.setInterval(400)
        self._rest.timeout.connect(self.changed)
        self.normal.slider.valueChanged.connect(self._clamp)
        self.usb.slider.valueChanged.connect(self._warn)
        for card in (self.normal, self.usb):
            card.slider.valueChanged.connect(self._rest.start)
        self._clamp()

    def show_values(self, mode: str, limits):
        """What the pedal has: nothing to tell."""
        ref = self.default_limits[0]
        self.picker.set_mode(mode)
        self.normal.slider.setValue(min(100, round(100 * limits[0] / ref)))
        self.usb.slider.setValue(round(100 * limits[1] / ref))
        self._rest.stop()

    def waiting(self) -> bool:
        return self._rest.isActive()

    def forget(self):
        self._rest.stop()

    def _changed_now(self, *_):
        self._rest.stop()                                    # the limits go along
        self.changed.emit()

    def flush(self):
        """The page closes: a slider that was moved a moment ago still counts."""
        if self.waiting():
            self._changed_now()

    def _open(self, on):
        self.advanced.setVisible(on)

    def _clamp(self):
        """The USB limit can never be above the normal one (the pedal refuses that)."""
        self.usb.slider.setMaximum(self.normal.slider.value())
        self._warn()

    def _warn(self):
        rec = self.usb.rec
        self.warning.setText(tr("Above the recommended: with {percent}% the sound can crackle while USB audio plays. "
                                "The recommended limit is {recommended}%.", percent=self.usb.slider.value(), recommended=rec)
                             if self.usb.slider.value() > rec else
                             tr("Below the recommended: {percent}% leaves less room for effects.", percent=self.normal.slider.value())
                             if self.normal.slider.value() < 100 else "")
        self.warning.setVisible(bool(self.warning.text()))

    def mode(self) -> str:
        return self.picker.mode()

    def limits(self):
        """(standalone, usb) in pedal units. The recommended percentages give exactly the recommended units."""
        def units(card, default):
            return default if card.slider.value() == card.rec else min(card.units_value(), self.default_limits[0])
        standalone = units(self.normal, self.default_limits[0])
        return standalone, min(units(self.usb, self.default_limits[1]), standalone)


class FirstRunDialog(QDialog):
    """Shown once, the first time the Editor connects to a pedal that can do it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Welcome"))
        self.resize(640, 500)
        body = QVBoxLayout(self)
        body.setContentsMargins(30, 26, 30, 22)
        body.setSpacing(10)
        step = QLabel(tr("FIRST TIME SETUP"))
        step.setProperty("role", "caps")
        body.addWidget(step)
        title = QLabel(tr("Your pedal can also be your computer's sound card"))
        title.setProperty("role", "h2")
        title.setWordWrap(True)
        body.addWidget(title)
        sub = QLabel(WHY + " " + tr("Choose what it should do about that."))
        sub.setProperty("role", "small")
        sub.setWordWrap(True)
        body.addWidget(sub)
        self.picker = ModePicker(DEFAULT_MODE)
        body.addWidget(self.picker)
        body.addStretch(1)
        foot = QHBoxLayout()
        note = QLabel(tr("You can change this any time on the Pedal settings page."))
        note.setProperty("role", "small")
        foot.addWidget(note)
        foot.addStretch(1)
        go = QPushButton(tr("Continue"))
        go.setProperty("primary", True)
        go.clicked.connect(self.accept)
        foot.addWidget(go)
        body.addLayout(foot)

    def mode(self) -> str:
        return self.picker.mode()
