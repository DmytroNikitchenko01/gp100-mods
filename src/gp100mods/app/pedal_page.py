"""What is set once and stays on the pedal: its Global menu, USB audio with the effect limits, and a copy of its memory. Every change goes to
the pedal at once and is kept there. Uses the Editor's connection, which the page keeps while it is shown."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QMessageBox, QRadioButton, QVBoxLayout, QWidget

from gp100mods.editor.protocol import DRY, EFFECT, SETTINGS, SETTINGS_PROTOCOL, USB_AUDIO_PROTOCOL, REMOTE_PROTOCOL, MOMENTARY_PROTOCOL
from gp100mods.i18n import tr

from .editor_page import PEDAL_SETTINGS
from .learn_widgets import Segments, button, heading, scrolled
from .look import Dot, ToggleRow, hover_hint
from .memory_page import MemoryPage
from .pedal_rows import SliderRow
from .settings_dialog import UsbAudioCard
from .theme import C
from .widgets import Card, NoWheelComboBox, label, option

RECORDING = {"effects": (EFFECT, EFFECT), "dry": (DRY, DRY), "practice": (DRY, EFFECT)}
# The kit's sounds by their slot, as in data/drums/kit. Someone's own kit may hold other sounds there, so the number is shown too.
DRUM_SOUNDS = ("Kick (electronic)", "Kick", "Snare (electronic)", "High tom", "Mid tom", "Snare", "Closed hi-hat", "Hi-hat, other",
               "Open hi-hat", "Crash", "Ride", "Ride bell", "Side stick")


class SoundBox(NoWheelComboBox):
    """One of the drum kit's sounds; its value is the slot, 1 to 13."""
    changed = Signal(int)

    def __init__(self, value: int):
        super().__init__()
        self.addItems([f"{i + 1}  ·  {tr(name)}" for i, name in enumerate(DRUM_SOUNDS)])
        self.setFixedWidth(230)
        self.set_value(value)
        self.activated.connect(lambda i: self.changed.emit(i + 1))

    def set_value(self, value: int):
        self.setCurrentIndex(value - 1)


class PedalPage(QWidget):
    def __init__(self, studio, editor):
        super().__init__()
        self.studio, self.editor = studio, editor
        self.values, self.connected, self.waiting = {}, False, {}
        self.asked = False                               # the pedal has not answered the last change yet: what follows is collected
        self.rows, self.menu = {}, []                    # menu: the content of the cards of the Global menu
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
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 0, 0)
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
            card.body.addLayout(option(b, about))
        card.body.addSpacing(6)
        self._slider(card, "usb_record_db", tr("Recording level"), tr("dB"))
        self._slider(card, "usb_monitor_db", tr("Computer sound in the pedal"), tr("dB"), tr("How loud the computer plays in the pedal's outputs"))
        self._menu_card(v, card, "recording")

        self.usb = UsbAudioCard(editor.default_limits)
        self.usb.changed.connect(lambda: self.editor.change_usb_audio(self.usb.mode(), *self.usb.limits()))
        self.usb_old = label(tr("This pedal's firmware does not have these settings. Update it on Firmware → Update pedal."))
        self.usb_old.setStyleSheet(f"color:{C['warn']}")
        self.usb_old.hide()
        self.usb.body.insertWidget(0, self.usb_old)
        self._fold_card(v, self.usb, "usb")

        card = Card(tr("Playing"))
        self._slider(card, "input_db", tr("Input level"), tr("dB"), tr("For the loudness of your pickups"))
        self._choice(card, "stomp", tr("Footswitches"), ((0, tr("Change presets")), (1, tr("Switch effects")), (2, tr("Momentary"))))
        modes = self.rows["stomp"].choice.buttons
        self.momentary = modes[2]
        self.momentary_hint = tr("Like Switch effects, but you can also hold: the effects switch while your foot is down and switch back "
                                 "when you let go. A short tap leaves them switched. The pedal calls this MOMENTARY.")
        hover_hint(modes[0], tr("− and + go to the previous and next preset. The pedal calls this PATCH."))
        hover_hint(modes[1], tr("− and + switch the effects you gave them on and off: tap for on, tap again for off. The pedal calls this STOMP."))
        self.foot = QWidget()
        row = QHBoxLayout(self.foot)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(12)
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(label(tr("Expression pedal"), role="strong", wrap=False))
        text.addWidget(label(tr("When it does not reach both ends, or the toe switch acts too early or too late"), role="small"))
        row.addLayout(text, 1)
        row.addWidget(button(tr("Calibrate…"), self._calibrate))
        card.body.addWidget(self.foot)
        self._menu_card(v, card, "playing")

        card = Card(tr("Tempo"))
        self._choice(card, "global_tempo", tr("Tempo comes from"), ((0, tr("The preset")), (1, tr("One tempo for all"))))
        self._slider(card, "global_bpm", tr("Tempo for all presets"), "BPM")
        self._toggle(card, "tap_pre", tr("Tap tempo sets effects before the amp"))
        self._toggle(card, "tap_mod", tr("Tap tempo sets modulation"))
        self._toggle(card, "tap_delay", tr("Tap tempo sets delay"))
        self._toggle(card, "drums_follow", tr("Drums play at the preset's tempo"), tr("Off: the drums keep a tempo of their own"))
        self._menu_card(v, card, "tempo")

        card = Card(tr("Drums and looper"))
        self.drums_old = label(tr("This pedal's firmware does not have these settings. Update it on Firmware → Update pedal."))
        self.drums_old.setStyleSheet(f"color:{C['warn']}")
        self.drums_old.hide()
        card.body.addWidget(self.drums_old)
        self.drums = QWidget()                           # greyed on its own, so that the note above it stays readable
        rows = QVBoxLayout(self.drums)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(card.body.spacing())
        card.body.addWidget(self.drums)
        self._choice(rows, "count_in", tr("Count-in"), ((0, tr("Off")), (1, tr("1 bar"))), 1)
        self._sound(rows, "click_first", tr("Count-in: first beat"), 12)
        self._sound(rows, "click_other", tr("Count-in: other beats"), 7)
        self._slider(rows, "click_volume", tr("Click volume"), "%", tr("How loud the count-in is beside the drums"))
        self.rows["click_volume"].set(100)
        rows.addSpacing(6)
        self._choice(rows, "after_rec", tr("After recording"), ((0, tr("Play")), (1, tr("Overdub"))), 0)
        self._choice(rows, "loop_sync", tr("Sync the loop to the beat"), ((0, tr("Off")), (1, "1/4"), (2, "1/8"), (3, "1/16")), 1)
        self._fold_card(v, card, "drums")

        card = Card(tr("Output limiter"))
        self._toggle(card, "limiter", tr("Limiter"), tr("Keeps sudden peaks away from the outputs"))
        self._slider(card, "limiter_threshold", tr("Threshold"), tr("dB"))
        self._slider(card, "limiter_ceiling", tr("Ceiling"), tr("dB"))
        self._slider(card, "limiter_release", tr("Release"), tr("dB/s"))
        self._menu_card(v, card, "limiter")

        card = Card(tr("Editing on the pedal"))
        self._toggle(card, "no_unsaved_warning", tr("No warning about unsaved changes"))
        self._menu_card(v, card, "editing")
        v.addWidget(label(tr("Outputs, the phones/jacks switch and the global EQ are on the Effects page, behind the output button."), role="small"))
        card = Card(tr("Pedal memory"))
        card.body.addWidget(label(tr("Save a copy of the pedal's memory to a file, for example to send with a bug report. It only reads: nothing on "
                                     "the pedal changes."), role="small"))
        self.memory = MemoryPage(editor)
        card.body.addWidget(self.memory)
        self._fold_card(v, card, "memory", False)
        card = Card(tr("Factory reset"))
        card.body.addWidget(label(tr("Erases your presets, cabinets and settings on the pedal, as Global > Factory Reset does there."), role="small"))
        row = QHBoxLayout()
        reset = button(tr("Factory reset…"), self._reset)
        reset.setProperty("danger", True)
        row.addWidget(reset)
        row.addStretch(1)
        card.body.addLayout(row)
        card.setProperty("danger", True)
        self._fold_card(v, card, "reset", False)
        self.reset_part = card.part
        v.addStretch(1)
        outer.addWidget(scrolled(inner), 1)
        self.sender = QTimer(self)                       # a slider sends while it moves, but not every single step
        self.sender.setSingleShot(True)
        self.sender.setInterval(60)
        self.sender.timeout.connect(self._flush)
        editor.pedalState.connect(self._pedal_state)
        editor.worker.settingsLoaded.connect(self._loaded)
        editor.worker.failed.connect(self._refused)
        editor.dumpProgress.connect(self._enable)
        editor.dumpFinished.connect(self._enable)
        self._pedal_state(False, "")

    # ---- rows
    def _fold_card(self, layout, card, key, open_=True):
        card.make_foldable(f"pedal_settings/open/{key}", open_)
        layout.addWidget(card)

    def _menu_card(self, layout, card, key):
        self._fold_card(layout, card, key)
        self.menu.append(card.part)                       # greyed without its title, which still folds it

    def _add(self, card, name, widget):
        assert name in SETTINGS
        self.rows[name] = widget
        getattr(card, "body", card).addWidget(widget)     # a card, or the layout of a part of one

    def _slider(self, card, name, title, unit, about=""):
        low, high, _ = SETTINGS[name]
        w = SliderRow(title, low, high, unit, about)
        w.changed.connect(lambda v: self._send(**{name: v}))
        self._add(card, name, w)

    def _toggle(self, card, name, title, about=""):
        w = ToggleRow(title, about)
        w.toggle.clicked.connect(lambda on: self._send(**{name: int(on)}))
        self._add(card, name, w)

    def _choice(self, card, name, title, choices, current=None):
        self._picker(card, name, title, Segments(choices, current))

    def _sound(self, card, name, title, usual):
        self._picker(card, name, title, SoundBox(usual))

    def _picker(self, card, name, title, choice):
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 2, 0, 2)
        row.addWidget(label(title, role="strong", wrap=False))
        row.addStretch(1)
        w.choice = choice
        w.choice.changed.connect(lambda v: self._send(**{name: v}))
        row.addWidget(w.choice)
        self._add(card, name, w)

    # ---- to and from the pedal
    def _send(self, **values):
        self.waiting.update(values)
        if not self.sender.isActive():
            self.sender.start()

    def _flush(self):
        if self.waiting and not self.asked:
            values, self.waiting = self.waiting, {}
            self.asked = True
            self.editor.change_settings(values)

    def _pedal_state(self, connected, why):
        """The Editor found the pedal, or lost it."""
        self.connected, self.asked = connected, False
        self.waiting = {}
        if not connected:
            self.values = {}
        self.usb.forget()
        self.memory.set_connected(connected)
        self.dot.set_color(C["ok" if connected else "muted"])
        self.state.setText(tr("Connected") if connected else why or tr("Looking for the pedal…"))
        self.old.setVisible(connected and self.editor.protocol < SETTINGS_PROTOCOL)
        self.usb_old.setVisible(connected and self.editor.protocol < USB_AUDIO_PROTOCOL)
        self.drums_old.setVisible(connected and self.editor.protocol < REMOTE_PROTOCOL)
        if connected and self.isVisible():
            self.usb.show_values(self.editor.usb_mode(), self.editor.saved_limits())
            self.asked = True
            self.editor.change_settings({})
        self._enable()

    def _enable(self, *_):
        """Each part needs a firmware that has it; while the memory is read, everything else waits."""
        free = self.connected and not self.editor.dumping
        for part in self.menu:
            part.setEnabled(free and bool(self.values) and self.editor.protocol >= SETTINGS_PROTOCOL)
        self.drums.setEnabled(free and bool(self.values) and self.editor.protocol >= REMOTE_PROTOCOL)
        self.foot.setVisible(self.editor.protocol >= REMOTE_PROTOCOL)
        has_momentary = self.editor.protocol >= MOMENTARY_PROTOCOL
        self.momentary.setEnabled(has_momentary)
        hover_hint(self.momentary, self.momentary_hint if has_momentary else self.momentary_hint + "<br><br>" +
                   tr("This pedal's firmware does not have this yet. Update it on Firmware → Update pedal."))
        self.reset_part.setEnabled(free)
        for w in (self.usb.picker, self.usb.advanced):
            w.setEnabled(free and self.editor.protocol >= USB_AUDIO_PROTOCOL)

    def _refused(self, text):
        if self.connected and self.isVisible() and not self.editor.dumping:
            self.state.setText(text)

    def _loaded(self, values, refused):
        self.asked = False
        if self.connected:
            self.state.setText(refused or tr("Connected"))
        if values is not None:
            self._show(values)
        self._enable()
        if self.waiting and not self.sender.isActive():
            self.sender.start()

    def _show(self, values):
        self.values = values
        if self.studio.computer is not None:
            self.studio.computer.set_recording(values)
        shown = {**values, **self.waiting}                 # what is on its way must not jump back
        sides = shown.get("usb_left"), shown.get("usb_right")
        for id_, b in self.recording.items():
            b.setAutoExclusive(False)
            b.setChecked(RECORDING[id_] == sides)
            b.setAutoExclusive(True)
        for name, w in self.rows.items():
            if not self.drums.isAncestorOf(w) or self.editor.protocol >= REMOTE_PROTOCOL:      # else that card stays whole and says why it is greyed
                w.setVisible(name in shown)                # older firmware does not tell all of them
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

    def _calibrate(self):
        from .expression_dialog import ExpressionDialog
        ExpressionDialog(self.editor, self.window()).exec()

    def _reset(self):
        box = QMessageBox(QMessageBox.Warning, tr("Factory reset"), tr("Erase everything you have on the pedal?"), QMessageBox.NoButton, self)
        box.setInformativeText(tr("Your presets, cabinets and settings are gone afterwards. Only a backup brings them back. The firmware stays, and the "
                                  "pedal restarts: do not unplug it until it plays again."))
        backup = box.addButton(tr("Back up first…"), QMessageBox.AcceptRole)
        erase = box.addButton(tr("Erase everything"), QMessageBox.DestructiveRole)
        cancel = box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is backup:
            self._update()                               # that page makes backups
        elif box.clickedButton() is erase and self.connected:
            self.editor.factory_reset()

    def _update(self):
        from .main import UPDATE_PAGE
        self.studio.window.show_page(UPDATE_PAGE)

    def showEvent(self, e):
        super().showEvent(e)
        if not e.spontaneous():                          # spontaneous: only the window was minimized or came back
            self.editor.want_connection(PEDAL_SETTINGS, True)
            self._pedal_state(self.editor.connected_ok, self.editor.UPDATING if self.editor.blocked else "")

    def hideEvent(self, e):
        super().hideEvent(e)
        if e.spontaneous():
            return
        self.memory.cancel()
        self.sender.stop()
        self.usb.flush()
        if self.waiting and self.connected:              # what was changed last still reaches the pedal, before the Editor lets it go
            self.asked = False
            self._flush()
        self.editor.want_connection(PEDAL_SETTINGS, False)
