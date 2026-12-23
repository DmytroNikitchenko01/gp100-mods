"""The Editor's settings window (gear button) and the first-time setup card. "USB audio" chooses how the pedal behaves while the
computer plays sound through it; "Advanced" sets the two effect limits. Protocol 9 pedals remember both settings."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QListWidget, QPushButton, QRadioButton, QSlider,
                               QStackedWidget, QVBoxLayout, QWidget)

from gp100mods.i18n import tr

from .theme import C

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
        self.slider = QSlider(Qt.Horizontal)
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


class SettingsDialog(QDialog):
    """A list of pages on the left: USB audio, Advanced and, for a window of the Editor, Pedal memory.

    `limits` = (standalone, usb) in pedal units, `default_limits` = the recommended ones; 100 % = default_limits[0]."""

    def __init__(self, mode: str, limits=(76, 65), default_limits=(76, 65), parent=None, editor=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Settings"))
        self.resize(780, 660)
        self.default_limits = tuple(default_limits)
        ref = self.default_limits[0]
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.pages = QListWidget()
        self.pages.setFixedWidth(190)
        self.pages.addItems([tr("USB audio"), tr("Advanced")] + ([tr("Pedal memory")] if editor is not None else []))
        row.addWidget(self.pages)
        right = QVBoxLayout()
        right.setContentsMargins(24, 20, 24, 18)
        right.setSpacing(10)
        row.addLayout(right, 1)
        self.stack = QStackedWidget()
        right.addWidget(self.stack, 1)
        self.pages.currentRowChanged.connect(self.stack.setCurrentIndex)
        # page 1: USB audio
        page, body = self._page(tr("USB audio"), WHY + " " + tr("Choose what the pedal should do about that."))
        self.offline_notes = [self._offline_note(body)]
        self.picker = ModePicker(mode)
        body.addWidget(self.picker)
        body.addStretch(1)
        self.stack.addWidget(page)
        # page 2: Advanced
        page, body = self._page(tr("Advanced"), tr(
            "How much effect load the pedal accepts. 100% is the recommended limit. Change this only if you have a "
            "reason: a limit that is too high makes the sound crackle or the screen slow, so 100% is the most you can set."))
        self.offline_notes.append(self._offline_note(body))
        rec_usb = round(100 * self.default_limits[1] / ref)
        usb_pct = round(100 * limits[1] / ref)
        self.normal = LimitCard(tr("Normal limit"), tr("How full a preset may get when the pedal is on its own."),
                                60, 100, min(100, round(100 * limits[0] / ref)), 100, ref, "")
        self.usb = LimitCard(tr("Limit while the computer plays sound through the pedal"),
                             tr("Effects past this line switch off while USB audio plays, and come back when it stops. Never above the normal "
                                "limit. Only used in Auto mode."), 20, 100, min(usb_pct, 100), rec_usb, ref, "")
        self.normal.slider.valueChanged.connect(self._clamp)
        self.usb.slider.valueChanged.connect(self._warn)
        body.addWidget(self.normal)
        body.addWidget(self.usb)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.warning.setStyleSheet(f"color:{C['warn']}")
        body.addWidget(self.warning)
        body.addStretch(1)
        self.stack.addWidget(page)
        self._clamp()
        self.memory = None
        if editor is not None:                              # page 3: Pedal memory
            from .memory_page import MemoryPage
            page, body = self._page(tr("Pedal memory"), tr("Save a copy of the pedal's memory to a file, for example to send with a "
                                                           "bug report. It only reads: nothing on the pedal changes."))
            self.memory = MemoryPage(editor)
            body.addWidget(self.memory)
            body.addStretch(1)
            self.stack.addWidget(page)
        self.settings_ok = True
        foot = QHBoxLayout()
        foot.addStretch(1)
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        foot.addWidget(cancel)
        save = QPushButton(tr("Save"))
        save.setProperty("primary", True)
        save.clicked.connect(self.accept)
        foot.addWidget(save)
        right.addLayout(foot)
        self.pages.setCurrentRow(0)

    @staticmethod
    def _offline_note(body):
        note = QLabel()
        note.setWordWrap(True)
        note.setStyleSheet(f"color:{C['warn']}")
        note.hide()
        body.addWidget(note)
        return note

    def set_pedal(self, connected: bool, settings_ok: bool, why: str = ""):
        """USB audio and Advanced are stored on the pedal: only with a pedal that has them. Pedal memory needs a connection."""
        self.settings_ok = settings_ok
        if settings_ok:
            text = ""
        elif connected:
            text = tr("This pedal's firmware does not have these settings. Update it on the Update pedal tab.")
        else:
            text = why or tr("Connecting to the pedal\u2026 These settings are stored on the pedal.")
        for note in self.offline_notes:
            note.setText(text)
            note.setVisible(bool(text))
        for w in (self.picker, self.normal, self.usb):
            w.setEnabled(settings_ok)
        if self.memory is not None:
            self.memory.set_connected(connected)

    @staticmethod
    def _page(title: str, sub: str):
        page = QWidget()
        body = QVBoxLayout(page)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)
        t = QLabel(title)
        t.setProperty("role", "h2")
        body.addWidget(t)
        s = QLabel(sub)
        s.setProperty("role", "small")
        s.setWordWrap(True)
        body.addWidget(s)
        return page, body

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
        note = QLabel(tr("You can change this any time with the ⚙ button."))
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
