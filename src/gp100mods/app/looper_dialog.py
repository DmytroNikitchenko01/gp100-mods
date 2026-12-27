"""The pedal's Looper from the computer: its footswitches, its volumes and its LOOP + DRUMS options. The loop is on the pedal; the window only
shows it, and stays open beside the Editor."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from gp100mods.editor.protocol import (LOOP_CLEAR, LOOP_IDLE, LOOP_OVERDUB, LOOP_PLAY, LOOP_PRESS, LOOP_RATE, LOOP_RECORD, LOOP_STOP, LOOP_STOPPED, LOOP_UNDO,
                                       SETTINGS)
from gp100mods.i18n import tr

from .learn_widgets import Segments, button
from .look import ToggleRow
from .pedal_rows import SliderRow
from .theme import C, keyboard_focus
from .widgets import label

LOOPER = "looper"                      # who wants the connection
POLL_MS = 100
SEND_MS = 60


def clock(frames: int) -> str:
    tenths = frames * 10 // LOOP_RATE
    return f"{tenths // 600}:{tenths // 10 % 60:02d}.{tenths % 10}"


class LoopLine(QWidget):
    """How far the loop is. While the first take is recorded, how much of the room it has taken."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(14)
        self.part, self.color = 0.0, C["muted"]

    def show_part(self, part: float, color: str):
        if (part, color) != (self.part, self.color):
            self.part, self.color = part, color
            self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["track"]))
        p.drawRoundedRect(QRectF(0, 2, self.width(), 10), 5, 5)
        if self.part > 0:
            p.setBrush(QColor(self.color))
            p.drawRoundedRect(QRectF(0, 2, max(10.0, self.width() * min(self.part, 1.0)), 10), 5, 5)


class LooperDialog(QDialog):
    def __init__(self, page, parent=None):
        super().__init__(parent or page)
        self.page, self.state, self.values, self.waiting = page, None, {}, {}
        self.asked = self.answered = 0
        self.setWindowTitle(tr("Looper"))
        self.setMinimumWidth(480)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)
        top = QHBoxLayout()
        self.what = label("", role="h2", wrap=False)
        self.time = label("", wrap=False)
        top.addWidget(self.what, 1)
        top.addWidget(self.time)
        lay.addLayout(top)
        self.line = LoopLine()
        lay.addWidget(self.line)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.record = button("", lambda: self._press(LOOP_PRESS), primary=True, tip=tr("The − footswitch of the pedal's Looper screen"))
        self.stop = button(tr("Stop"), lambda: self._press(LOOP_STOP))
        self.clear = button(tr("Clear"), lambda: self._press(LOOP_CLEAR), tip=tr("Deletes the loop. It cannot be brought back"))
        self.undo = button(tr("Undo"), lambda: self._press(LOOP_UNDO),
                           tip=tr("Takes the last overdub back; pressed again, it comes back. Works while the loop plays or is stopped, if the loop "
                                  "fills no more than half of the room"))
        for b in (self.record, self.stop, self.undo, self.clear):
            b.setAutoDefault(False)
            row.addWidget(b, 2 if b is self.record else 1)
        lay.addLayout(row)
        lay.addSpacing(4)
        self.rows = {}
        self.options = QWidget()
        o = QVBoxLayout(self.options)
        o.setContentsMargins(0, 0, 0, 0)
        o.setSpacing(6)
        for name, title in (("loop_record", tr("Recording volume")), ("loop_play", tr("Loop volume"))):
            w = SliderRow(title, *SETTINGS[name][:2], "")
            w.changed.connect(lambda v, n=name: self._send(n, v))
            self._add(o, name, w)
        self._choice(o, "loop_before", tr("The loop is recorded"), ((1, tr("Before the effects")), (0, tr("After the effects"))),
                     tr("Before: you hear the loop through the effects of the preset that plays. Changing this clears the loop"))
        self._choice(o, "loop_dub", tr("After the first take"), ((0, tr("Play")), (1, tr("Overdub"))))
        self._choice(o, "loop_sync", tr("Loop length snaps to"), ((0, tr("Off")), (1, "1/4"), (2, "1/8"), (3, "1/16")),
                     tr("Only while the drums play with the loop"))
        self._toggle(o, "loop_no_drums", tr("Drums play with the loop"), inverted=True)
        self._toggle(o, "count_in", tr("Count in before a take"))
        lay.addWidget(self.options)
        self.note = label("", role="small")
        self.note.hide()
        lay.addWidget(self.note)
        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self._poll)
        self.sender = QTimer(self)
        self.sender.setSingleShot(True)
        self.sender.setInterval(SEND_MS)
        self.sender.timeout.connect(self._flush)
        w = page.worker
        self._signals = ((w.looperLoaded, self._loaded), (w.settingsLoaded, self._settings), (w.failed, self._failed),
                         (w.disconnected, self._lost), (w.connected, self._connected))
        for signal, slot in self._signals:
            signal.connect(slot)
        self.finished.connect(self._closed)
        keyboard_focus(self)
        page.want_connection(LOOPER, True)                    # it stays while another page is shown
        self._show()
        page.change_settings({})
        self._poll()
        self.timer.start()

    # ---- rows
    def _add(self, layout, name, widget):
        self.rows[name] = widget
        layout.addWidget(widget)

    def _choice(self, layout, name, title, choices, tip=""):
        w = QWidget()
        w.setToolTip(tip)
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 2, 0, 2)
        row.addWidget(label(title, role="strong", wrap=False))
        row.addStretch(1)
        w.choice = Segments(choices)
        w.choice.changed.connect(lambda v: self._send(name, v))
        row.addWidget(w.choice)
        self._add(layout, name, w)

    def _toggle(self, layout, name, title, inverted=False):
        w = ToggleRow(title, "")
        w.inverted = inverted
        w.toggle.clicked.connect(lambda on: self._send(name, int(on != inverted)))
        self._add(layout, name, w)

    # ---- to the pedal
    def _press(self, button_):
        self._say("")
        self.asked += 1
        self.page._looper.emit(self.asked, button_)

    def _poll(self):
        if self.page.connected_ok and self.asked == self.answered:
            self.asked += 1
            self.page._looper.emit(self.asked, None)

    def _send(self, name, value):
        self.waiting[name] = value
        if not self.sender.isActive():
            self.sender.start()

    def _flush(self):
        if self.waiting and self.page.connected_ok:
            values, self.waiting = self.waiting, {}
            self.page.change_settings(values)

    # ---- from the pedal
    def _connected(self, _hello):
        self.answered = self.asked
        self.page.change_settings({})

    def _loaded(self, state, number):
        self.answered = max(self.answered, number)
        if state is not None and number == self.asked:
            self.state = state
            self._show()

    def _settings(self, values, refused):
        if refused:
            self._say(refused)
        if values is None:
            return
        self.values = values
        shown = {**values, **self.waiting}                    # what is on its way must not jump back
        for name, w in self.rows.items():
            if name not in shown:
                continue
            if isinstance(w, SliderRow):
                if not w.slider.isSliderDown():
                    w.set(shown[name])
            elif isinstance(w, ToggleRow):
                w.setChecked(bool(shown[name]) != w.inverted)
            else:
                w.choice.set_value(shown[name])
        self._show()

    def _show(self):
        s = self.state
        self.options.setEnabled(s is not None and bool(self.values))
        for b in (self.record, self.stop, self.undo, self.clear):
            b.setEnabled(s is not None)
        if s is None:
            self.what.setText(tr("Looking for the pedal…"))
            self.record.setText(tr("Record"))
            self.time.setText("")
            self.line.show_part(0, C["muted"])
            return
        kind, length, at = s["state"], s["length"], s["at"]
        waits = kind == LOOP_RECORD and s["waits"]
        self.what.setText(tr("Counting in: {beat} of {beats}", beat=s["beat"], beats=s["beats"]) if waits and s["beat"] else
                          tr("Waiting for the first beat") if waits else
                          {LOOP_RECORD: tr("Recording"), LOOP_PLAY: tr("The loop plays"), LOOP_OVERDUB: tr("Overdubbing"), LOOP_STOPPED: tr("Stopped"),
                           LOOP_IDLE: tr("No loop yet")}.get(kind, ""))
        self.record.setText({LOOP_IDLE: tr("Record"), LOOP_RECORD: tr("Play"), LOOP_PLAY: tr("Overdub")}.get(kind, tr("Play")))
        self.stop.setEnabled(kind in (LOOP_RECORD, LOOP_PLAY, LOOP_OVERDUB))
        self.clear.setEnabled(kind != LOOP_IDLE)
        if s["left_out"]:
            self.what.setText(tr("Left out of this firmware"))
            for b in (self.record, self.stop, self.clear):
                b.setEnabled(False)
        self.undo.setEnabled(s["undo"])
        self.undo.setText(tr("Redo") if s["undone"] else tr("Undo"))
        color = C["danger"] if kind in (LOOP_RECORD, LOOP_OVERDUB) else C["accent"]
        if kind == LOOP_RECORD:
            self.time.setText(tr("{time} of {most}", time=clock(length), most=clock(s["room"])))
            self.line.show_part(length / s["room"] if s["room"] else 0, color)
        elif kind == LOOP_IDLE:
            self.time.setText(tr("Room for {time}", time=clock(s["room"])))
            self.line.show_part(0, color)
        else:
            self.time.setText(f"{clock(at)} / {clock(length)}")
            self.line.show_part(at / length if length else 0, color)

    def _say(self, text):
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def _failed(self, text):
        self._say(text)

    def _lost(self, why):
        self.answered, self.state = self.asked, None
        self._say(why.partition(". ")[0])
        self._show()

    def _closed(self, _result=0):
        self.timer.stop()
        self.sender.stop()
        self._flush()
        for signal, slot in self._signals:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self.page.want_connection(LOOPER, False)
