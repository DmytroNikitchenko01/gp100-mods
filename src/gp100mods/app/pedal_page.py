"""The pedal's Global menu, on the computer. Every change goes to the pedal at once and is kept there."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QRadioButton, QVBoxLayout, QWidget

from gp100mods.editor.protocol import DRY, EFFECT, SETTINGS
from gp100mods.i18n import tr

from .editor_worker import real_connector
from .learn_widgets import Segments, button, heading, scrolled
from .look import Dot, ToggleRow
from .pedal_link import PedalLink
from .theme import C
from .widgets import Card, NoWheelSlider, label

RECORDING = {"effects": (EFFECT, EFFECT), "dry": (DRY, DRY), "practice": (DRY, EFFECT)}


class SliderRow(QWidget):
    changed = Signal(int)

    def __init__(self, title: str, low: int, high: int, unit: str, about: str = ""):
        super().__init__()
        self.unit, self.signed = unit, low < 0
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(12)
        text = QVBoxLayout()
        text.setSpacing(1)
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
        self.value.setText(f"{value:+d} {self.unit}" if self.signed and value else f"{value} {self.unit}")
        if not self.signalsBlocked():
            self.changed.emit(value)

    def set(self, value: int):
        self.blockSignals(True)
        self.slider.setValue(value)
        self._moved(value)
        self.blockSignals(False)


class PedalPage(QWidget):
    def __init__(self, studio, connector=None):
        super().__init__()
        self.studio, self.values, self.can_change, self.waiting = studio, {}, False, {}
        self.link = PedalLink(connector or real_connector, self)
        self.link.loaded.connect(self._loaded)
        self.link.failed.connect(self._failed)
        self.rows = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)
        self.dot, self.state = Dot(C["muted"]), label("", role="small", wrap=False)
        outer.addLayout(heading(tr("Pedal settings"), self.dot, self.state))
        self.old = Card()
        self.old.set_warn(True)
        row = QHBoxLayout()
        row.addWidget(label(tr("The firmware on the pedal can show these settings but not change them from here. Update it to switch them from "
                               "the computer; until then use the Global menu on the pedal.")), 1)
        row.addWidget(button(tr("Update pedal…"), self._update))
        self.old.body.addLayout(row)
        self.old.hide()
        outer.addWidget(self.old)
        inner = QWidget()
        self.inner = inner
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 6, 0)
        v.setSpacing(14)

        card = Card(tr("What the computer records"))
        self.recording = {}
        for id_, title, about in (
                ("effects", tr("The guitar with effects"), tr("What you hear, in stereo. For recording a finished sound.")),
                ("dry", tr("The dry guitar"), tr("Straight from the input, before any effect, on both sides: the shortest way into the computer. For "
                                                 "amp plugins and for re-amping.")),
                ("practice", tr("Dry on the left, effects on the right"), tr("Best for practice here: the app hears single notes and chords most "
                                                                            "clearly in the dry signal."))):
            b = self.recording[id_] = QRadioButton(title)
            b.clicked.connect(lambda _=False, i=id_: self._send(usb_left=RECORDING[i][0], usb_right=RECORDING[i][1]))
            card.body.addWidget(b)
            text = label(about, role="small")
            text.setIndent(26)
            card.body.addWidget(text)
        self._slider(card, "usb_record_db", tr("Recording level"), "dB")
        self._slider(card, "usb_monitor_db", tr("Computer sound in the pedal"), "dB", tr("How loud the computer plays in the pedal's outputs"))
        v.addWidget(card)

        card = Card(tr("Playing"))
        self._slider(card, "input_db", tr("Input level"), "dB", tr("For the loudness of your pickups"))
        self._choice(card, "stomp", tr("Footswitches"), ((0, tr("Change presets")), (1, tr("Switch effects"))))
        v.addWidget(card)

        card = Card(tr("Tempo"))
        self._choice(card, "global_tempo", tr("Tempo comes from"), ((0, tr("The preset")), (1, tr("One tempo for all"))))
        self._slider(card, "global_bpm", tr("Tempo for all presets"), "BPM")
        self._toggle(card, "tap_pre", tr("Tap tempo sets effects before the amp"))
        self._toggle(card, "tap_mod", tr("Tap tempo sets modulation"))
        self._toggle(card, "tap_delay", tr("Tap tempo sets delay"))
        v.addWidget(card)

        card = Card(tr("Output limiter"))
        self._toggle(card, "limiter", tr("Limiter"), tr("Keeps sudden peaks away from the outputs"))
        self._slider(card, "limiter_threshold", tr("Threshold"), "dB")
        self._slider(card, "limiter_ceiling", tr("Ceiling"), "dB")
        self._slider(card, "limiter_release", tr("Release"), "dB/s")
        v.addWidget(card)

        card = Card(tr("Editing on the pedal"))
        self._toggle(card, "quick_remove", tr("Hold to remove an effect"), tr("Instead of choosing Remove in the menu"))
        self._toggle(card, "no_unsaved_warning", tr("No warning about unsaved changes"))
        v.addWidget(card)
        v.addWidget(label(tr("Outputs, the phones/jacks switch and the global EQ are on the Effects page, behind the output button."), role="small"))
        v.addStretch(1)
        outer.addWidget(scrolled(inner), 1)
        self.sender = QTimer(self)                       # a slider sends while it moves, but not every single step
        self.sender.setSingleShot(True)
        self.sender.setInterval(60)
        self.sender.timeout.connect(self._flush)
        self._failed("")

    # ---- rows
    def _add(self, card, name, widget):
        assert name in SETTINGS
        self.rows[name] = widget
        card.body.addWidget(widget)

    def _slider(self, card, name, title, unit, about=""):
        low, high, _ = SETTINGS[name]
        w = SliderRow(title, low, high, unit, about)
        w.changed.connect(lambda v: self._send(**{name: v}))
        self._add(card, name, w)

    def _toggle(self, card, name, title, about=""):
        w = ToggleRow(title, about)
        w.toggle.clicked.connect(lambda on: self._send(**{name: int(on)}))
        self._add(card, name, w)

    def _choice(self, card, name, title, choices):
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 2, 0, 2)
        row.addWidget(label(title, role="strong", wrap=False))
        row.addStretch(1)
        w.choice = Segments(choices)
        w.choice.changed.connect(lambda v: self._send(**{name: v}))
        row.addWidget(w.choice)
        self._add(card, name, w)

    # ---- to and from the pedal
    def _send(self, **values):
        self.waiting.update(values)
        if not self.sender.isActive():
            self.sender.start()

    def _flush(self):
        values, self.waiting = self.waiting, {}
        self.link.set(**values)

    def _loaded(self, values, can_change):
        self.values, self.can_change = values, can_change
        if self.studio.computer is not None:
            self.studio.computer.set_recording(values)
        self.dot.set_color(C["ok"])
        self.state.setText(tr("Connected"))
        self.old.setVisible(not can_change)
        self.inner.setEnabled(can_change)
        shown = {**values, **self.waiting}                 # what is on its way must not jump back
        sides = shown.get("usb_left"), shown.get("usb_right")
        for id_, b in self.recording.items():
            b.setAutoExclusive(False)
            b.setChecked(RECORDING[id_] == sides)
            b.setAutoExclusive(True)
        for name, w in self.rows.items():
            w.setVisible(name in shown)                    # older firmware does not tell all of them
            if name not in shown:
                continue
            if isinstance(w, SliderRow):
                if not w.slider.isSliderDown():
                    w.set(shown[name])
            elif isinstance(w, ToggleRow):
                w.setChecked(bool(shown[name]))
            else:
                w.choice.set_value(shown[name])
        if "global_bpm" in shown:
            self.rows["global_bpm"].setEnabled(bool(shown.get("global_tempo")))

    def _failed(self, text):
        self.dot.set_color(C["muted"])
        self.state.setText(text or tr("Looking for the pedal…"))
        self.inner.setEnabled(False)

    def _update(self):
        from .main import UPDATE_PAGE
        self.studio.window.show_page(UPDATE_PAGE)

    def showEvent(self, e):
        self.link.open()
        super().showEvent(e)

    def hideEvent(self, e):
        if self.waiting:
            self.sender.stop()
            self._flush()
        self.link.close()
        super().hideEvent(e)
