"""The window for the pedal's two sets of output settings (protocol 10): one for the output jacks, one for headphones. It shows the
set that plays; choosing the other one lets that one play. Every change is heard at once and stored by the pedal itself."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import (QAbstractSpinBox, QButtonGroup, QDialog, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QSpinBox,
                               QVBoxLayout, QWidget)

from gp100mods.editor.protocol import (EQ_BANDS, EQ_ENABLED, EQ_FLAT, EQ_HIGH_CUT, EQ_LOW_CUT, JACKS, OUT_BALANCE, OUT_LEFT, OUT_NO_CAB_LEFT,
                                       OUT_NO_CAB_RIGHT, OUT_RIGHT, OUT_VOLUME, PHONES)
from gp100mods.i18n import tr

from .computer_sound import ComputerCard
from .editor_widgets import Control, Knob, ListControl, Switch, SwitchControl
from .theme import C, keyboard_focus
from .widgets import Card, label

SEND_MS = 40           # changes are merged and sent at most this often
POLL_MS = 500          # how often the set is read again: the pedal's own knobs and its EXIT button change it too


class BalanceKnob(Knob):
    """In dB, positive = the right side is louder; written like on the pedal's screen."""

    def text(self, value: float | None = None) -> str:
        v = self.value() if value is None else value
        return tr("Center") if v == 0 else f"{'R' if v > 0 else 'L'}+{abs(v):g}"


class CutBox(QSpinBox):
    """A cut-off frequency. One end of its range, just outside what can be heard, means Off."""

    def __init__(self, low: int, high: int, off: int):
        super().__init__()
        self.off = off
        self.setRange(low, high)
        self.setStepType(QAbstractSpinBox.AdaptiveDecimalStepType)

    def textFromValue(self, value: int) -> str:
        return tr("Off") if value == self.off else f"{value} {tr('Hz')}"

    @staticmethod
    def _typed(text: str) -> str:
        return text.lower().removesuffix("hz").removesuffix(tr("Hz").lower()).strip()

    def valueFromText(self, text: str) -> int:
        number = self._typed(text)
        return int(number) if number.isdecimal() else self.off

    def validate(self, text: str, pos: int):
        word = self._typed(text)
        if word.isdecimal():
            state = QValidator.Acceptable if self.minimum() <= int(word) <= self.maximum() else QValidator.Intermediate
        else:
            offs = "off", tr("Off").lower()
            state = (QValidator.Acceptable if word in offs else
                     QValidator.Intermediate if any(off.startswith(word) for off in offs) else QValidator.Invalid)
        return state, text, pos

    def stepBy(self, steps: int):
        if self.value() == self.off:                 # the first step from Off is the end of what can be heard
            self.setValue(self.off + (1 if steps > 0 else -1))
        else:
            super().stepBy(steps)


class OutputsDialog(QDialog):
    """`page` is the EditorPage: its signals reach the pedal's thread, its worker answers with `outputLoaded`."""
    SETS = ((JACKS, tr("Output jacks"), tr("For an amp, a PA or an audio interface on the big 6.3 mm jacks.")),
            (PHONES, tr("Headphones"), tr("For the small headphones jack. Starts as a copy of the settings for the jacks, with the "
                                          "cabinet on.")))
    SOURCES = (tr("All"), tr("FX only"), tr("Drums"))

    def __init__(self, page, parent=None):
        super().__init__(parent or page)
        self.page = page
        self.setWindowTitle(tr("Output settings"))
        self.which = None                            # the set the window shows (None = not read yet)
        self.pending = {}                            # value number -> value: changes that are not sent yet
        self.asked = self.answered = 0               # questions and changes sent / the last one the pedal answered
        self.controls = {}                           # value number -> (control, from the pedal's value, to the pedal's value)
        self._showing = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)
        lay.addWidget(label(tr("The pedal keeps two sets of these settings and plays one of them, on all outputs at the same time. Choose the "
                               "one for what you listen on. On the pedal: hold EXIT in Play."), role="small"))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.group = QButtonGroup(self)
        for which, name, _ in self.SETS:
            b = QPushButton(name)
            b.setCheckable(True)
            b.setProperty("segment", True)
            self.group.addButton(b, which)
            row.addWidget(b, 1)
        self.group.idClicked.connect(self._select)
        lay.addLayout(row)
        self.status = label(tr("Reading the pedal…"), role="small")
        lay.addWidget(self.status)
        self.content = QWidget()
        body = QVBoxLayout(self.content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)
        body.addWidget(self._levels())
        body.addWidget(self._equalizer())
        lay.addWidget(self.content)
        self.computer = ComputerCard(page.computer)
        lay.addWidget(self.computer)
        foot = QHBoxLayout()
        foot.addWidget(label(tr("The pedal stores every change by itself. These settings are not part of a preset."), role="small"), 1)
        self.close_btn = QPushButton(tr("Close"))
        self.close_btn.clicked.connect(self.accept)
        foot.addWidget(self.close_btn)
        lay.addLayout(foot)

        self.send_timer = QTimer(self)
        self.send_timer.setSingleShot(True)
        self.send_timer.setInterval(SEND_MS)
        self.send_timer.timeout.connect(self._send)
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(POLL_MS)
        self.poll_timer.timeout.connect(self._poll)
        w = page.worker
        self._signals = ((w.outputLoaded, self._loaded), (w.failed, self._failed), (w.disconnected, self._lost))
        for signal, slot in self._signals:
            signal.connect(slot)
        self.finished.connect(self._closed)
        self._enable(False)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)                  # Enter ends typing a number, it does not press a button
        keyboard_focus(self)
        width = max(760, self.sizeHint().width())    # the texts wrap, so the height a window needs follows from its width
        self.setMinimumSize(width, lay.heightForWidth(width))
        self.poll_timer.start()
        self._poll()

    # ---- the controls
    def _bind(self, index, control, show=lambda v: v, send=lambda v: v):
        self.controls[index] = (control, show, send)
        signal = control.toggled if isinstance(control, Switch) else control.valueChanged
        signal.connect(lambda v: self._changed(index, send(v)))
        return control

    def _levels(self) -> QWidget:
        card = Card()
        card.layout().setContentsMargins(14, 10, 14, 4)
        row = QHBoxLayout()
        row.setSpacing(2)
        row.addWidget(self._bind(OUT_VOLUME, Knob(tr("Volume"), 0, 99, 1, 0, 50)))
        balance = BalanceKnob(tr("Balance"), -20, 20, 0.5, 1, 0)
        balance.setToolTip(tr("Which side is louder, and by how many dB. The other side gets quieter by that much.") + "\n" + balance.toolTip())
        row.addWidget(self._bind(OUT_BALANCE, balance, lambda v: v / 2, lambda v: v * 2))
        for index, name in ((OUT_LEFT, tr("Left plays")), (OUT_RIGHT, tr("Right plays"))):
            source = ListControl(name, self.SOURCES, 0, 0)
            source.setToolTip(tr("What this side plays: the preset and the drums (All), only the preset, or only the drums"))
            row.addWidget(self._bind(index, source))
        for index, name in ((OUT_NO_CAB_LEFT, tr("Cabinet left")), (OUT_NO_CAB_RIGHT, tr("Cabinet right"))):
            cab = SwitchControl(name, (tr("Off"), tr("On")), 0, 1)
            cab.setToolTip(tr("Off = this side plays without the preset's cabinet: for a guitar amp or a cabinet of your own.") + "\n"
                           + cab.toolTip())
            row.addWidget(self._bind(index, cab, lambda v: 1 - v, lambda v: 1 - v))
        card.body.addLayout(row)
        return card

    def _equalizer(self) -> QWidget:
        card = Card()
        card.layout().setContentsMargins(14, 12, 14, 12)
        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel(tr("GLOBAL EQ"))
        title.setObjectName("cardTitle")
        head.addWidget(title)
        switch = Switch()
        switch.setAccessibleName(tr("Global EQ"))
        head.addWidget(self._bind(EQ_ENABLED, switch, bool, float))
        self.flat_btn = QPushButton(tr("Flat"))
        self.flat_btn.setToolTip(tr("Set all bands to 0 dB and both cuts to Off"))
        self.flat_btn.clicked.connect(self._flat)
        head.addStretch(1)
        for index, name, box in ((EQ_LOW_CUT, tr("Low cut"), CutBox(19, 20000, 19)), (EQ_HIGH_CUT, tr("High cut"), CutBox(20, 20001, 20001))):
            head.addWidget(label(name, role="small", wrap=False))
            head.addWidget(self._box(index, box, name))
            head.addSpacing(6)
        head.addWidget(self.flat_btn)
        card.body.addLayout(head)
        bands = QHBoxLayout()
        bands.setSpacing(12)
        for n in range(4):
            first = EQ_BANDS + 3 * n
            column = QVBoxLayout()
            column.setSpacing(8)
            column.addWidget(self._bind(first + 2, Knob(tr("Band {n}, dB", n=n + 1), -20, 20, 1, 0, 0)), 0, Qt.AlignHCenter)
            frequency = QSpinBox()
            frequency.setRange(20, 20000)
            frequency.setSuffix(" " + tr("Hz"))
            frequency.setStepType(QAbstractSpinBox.AdaptiveDecimalStepType)
            column.addWidget(self._box(first, frequency, tr("Band {n} frequency", n=n + 1)))
            q = QDoubleSpinBox()
            q.setRange(0.1, 10)
            q.setSingleStep(0.1)
            q.setPrefix("Q ")
            column.addWidget(self._box(first + 1, q, tr("Band {n} Q", n=n + 1)))
            q.setToolTip(tr("Width of the band: a high Q changes only the sound close to the frequency"))
            bands.addLayout(column, 1)
        card.body.addLayout(bands)
        return card

    def _box(self, index, box, name):
        box.setAccessibleName(name)
        box.setKeyboardTracking(False)               # a number counts when it is complete
        box.setMinimumWidth(110)
        box.lineEdit().setTextMargins(8, 0, 0, 0)
        return self._bind(index, box, (lambda v: round(v, 2)) if isinstance(box, QDoubleSpinBox) else round, float)

    # ---- to the pedal
    def _changed(self, index, value):
        if self._showing or self.which is None:
            return
        self.pending[index] = float(value)
        if not self.send_timer.isActive():
            self.send_timer.start()

    def _next(self) -> int:
        self.asked += 1
        return self.asked

    def _send(self):
        self.send_timer.stop()
        if self.pending and self.which is not None:
            changes, self.pending = list(self.pending.items()), {}
            self.page._setOutput.emit(self._next(), self.which, changes)

    def _poll(self):
        if self.page.connected_ok and self.asked == self.answered and not self.pending:
            self.page._loadOutput.emit(self._next())

    def _select(self, which):
        if which != self.which:
            self._send()                             # what was turned a moment ago belongs to the set before
            self.page._selectOutput.emit(self._next(), which)

    def _flat(self):
        for index, value in EQ_FLAT.items():
            self._put(index, value)
            self.pending[index] = value
        self._send()

    # ---- from the pedal
    def _put(self, index, value):
        control, show, _ = self.controls[index]
        self._showing = True
        try:
            if isinstance(control, Control):
                control.set_value(show(value))
            elif isinstance(control, Switch):
                control.setChecked(show(value))
            elif control.value() != show(value):     # a number that is being typed stays
                control.setValue(show(value))
        finally:
            self._showing = False

    def _loaded(self, state, number):
        self.answered = max(self.answered, number)
        if state is None or number != self.asked or self.pending:
            return                                   # refused, or older than what was changed since
        switched, self.which = self.which != state["set"], state["set"]
        self.group.button(self.which).setChecked(True)
        for index, value in enumerate(state["values"]):
            control = self.controls[index][0]
            if switched or not (isinstance(control, Control) and control.busy()):
                self._put(index, value)
        self._enable(True)
        if switched:
            self._say(next(text for which, _, text in self.SETS if which == self.which))

    def _failed(self, text):
        self._say(text, bad=True)
        if self.which is not None:
            self.group.button(self.which).setChecked(True)

    def _lost(self, why):
        """The Editor looks for the pedal again by itself; the next poll goes on from there."""
        self.which, self.answered = None, self.asked
        self.pending.clear()
        self._enable(False)
        self._say(why or tr("Not connected."), bad=True)

    def _say(self, text, bad=False):
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{C['danger']}" if bad else "")

    def _enable(self, on):
        self.content.setEnabled(on)
        for b in self.group.buttons():
            b.setEnabled(on)

    def _closed(self, _result=0):
        self._send()
        self.poll_timer.stop()
        for signal, slot in self._signals:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
