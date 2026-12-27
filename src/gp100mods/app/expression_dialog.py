"""The expression pedal's calibration, step by step, as Global > EXP Setting > Calibrate on the pedal: heel down, toe down, press hard."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from gp100mods.editor.protocol import PEDAL_LEAST_WAY, PEDAL_RANGE
from gp100mods.i18n import tr

from .learn_widgets import button
from .theme import C, keyboard_focus
from .widgets import label

POLL_MS = 50
HEEL, TOE, PRESS, SAVING, DONE = range(5)


class Travel(QWidget):
    """Where the pedal stands now, and the places that are known already."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(46)
        self.now, self.marks = None, []                       # marks: [(position, name)]

    def show_now(self, now, marks):
        self.now, self.marks = now, marks
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        width = self.width() - 2

        def x(position):
            return 1 + width * min(position, PEDAL_RANGE) / PEDAL_RANGE
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["track"]))
        p.drawRoundedRect(QRectF(1, 4, width, 14), 7, 7)
        if self.now is not None:
            p.setBrush(QColor(C["accent"]))
            p.drawRoundedRect(QRectF(1, 4, max(14.0, x(self.now) - 1), 14), 7, 7)
        for position, name in self.marks:
            p.fillRect(QRectF(x(position) - 1, 1, 2, 20), QColor(C["text"]))
            p.setPen(QColor(C["muted"]))
            text = p.fontMetrics().horizontalAdvance(name)
            p.drawText(int(max(0, min(x(position) - text / 2, self.width() - text))), 38, name)
            p.setPen(Qt.NoPen)


class ExpressionDialog(QDialog):
    def __init__(self, page, parent=None):
        super().__init__(parent or page)
        self.page, self.step, self.taken = page, HEEL, []
        self.asked = self.answered = 0
        self.state = None                                     # Client.pedal()
        self.setWindowTitle(tr("Expression pedal"))
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)
        self.title = label("", role="h2")
        self.about = label("")
        self.about.setMinimumHeight(44)
        self.about.setAlignment(Qt.AlignTop)
        self.travel = Travel()
        self.note = label("", role="small")
        for w in (self.title, self.about, self.travel, self.note):
            lay.addWidget(w)
        foot = QHBoxLayout()
        self.again = button(tr("Start again"), self._start)
        foot.addWidget(self.again)
        foot.addStretch(1)
        self.cancel = button(tr("Cancel"), self.reject)
        self.next = button("", self._next, primary=True)
        for b in (self.again, self.cancel, self.next):
            b.setAutoDefault(b is self.next)
        foot.addWidget(self.cancel)
        foot.addWidget(self.next)
        lay.addLayout(foot)
        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self._poll)
        self._signals = ((page.worker.pedalLoaded, self._loaded), (page.worker.failed, self._failed), (page.worker.disconnected, self._lost))
        for signal, slot in self._signals:
            signal.connect(slot)
        self.finished.connect(self._closed)
        keyboard_focus(self)
        self._start()
        self._poll()
        self.timer.start()

    TEXTS = {HEEL: (tr("1 of 3: heel down"), tr("Press the heel of the pedal all the way down and hold it there.")),
             TOE: (tr("2 of 3: toe down"), tr("Push the toe down until it stops, but do not press through to the click of the switch.")),
             PRESS: (tr("3 of 3: press hard"), tr("Press the toe hard, until the switch clicks. You can let go then.")),
             SAVING: (tr("Saving…"), ""),
             DONE: (tr("Done"), tr("The pedal is calibrated: heel and toe reach both ends, and the switch acts where you pressed."))}

    def _start(self):
        self.step, self.taken, self.peak = HEEL, [], 0        # peak: the highest position since the last step began
        self.note.setText("")
        self._show()

    def _show(self):
        title, about = self.TEXTS[self.step]
        self.title.setText(title)
        self.about.setText(about)
        self.next.setText(tr("Close") if self.step == DONE else tr("Save") if self.step == PRESS else tr("Next"))
        self.next.setEnabled(self.state is not None and self.step != SAVING)
        self.again.setVisible(self.step not in (HEEL, SAVING))
        self.cancel.setVisible(self.step != DONE)
        self._show_travel()

    def _show_travel(self):
        s = self.state
        if s is None:
            self.travel.show_now(None, [])
            return
        known = [s["heel"], s["toe"]] if self.step == DONE else self.taken
        self.travel.show_now(self.peak if self.step == PRESS else s["now"], list(zip(known, (tr("Heel"), tr("Toe")))))

    def _next(self):
        if self.step == DONE:
            self.accept()
            return
        if self.state is None or self.step == SAVING:
            return
        if self.step == PRESS:
            if self.peak <= self.taken[1]:
                self.note.setText(tr("The pedal did not go further than before. Press harder, until it clicks."))
                return
            self.step = SAVING
            self._show()
            self._ask((*self.taken, self.peak))
            return
        now = self.state["now"]
        if self.step == TOE and now < self.taken[0] + PEDAL_LEAST_WAY:
            self.note.setText(tr("The pedal has hardly moved since the heel was down. Push the toe down first."))
            return
        self.taken.append(now)
        self.peak = 0
        self.note.setText("")
        self.step += 1
        self._show()

    def _poll(self):
        if self.page.connected_ok and self.asked == self.answered:
            self._ask(None)

    def _ask(self, values):
        self.asked += 1
        self.page._expression.emit(self.asked, values)

    def _loaded(self, state, number):
        self.answered = max(self.answered, number)
        if state is None:
            if self.step == SAVING and number == self.asked:
                self.step = PRESS                             # `failed` said why
                self._show()
            return
        first, self.state = self.state is None, state
        if self.step == PRESS:                                # the pedal counts its highest position from one question to the next
            self.peak = max(self.peak, state["peak"])
        if self.step == SAVING and number == self.asked:
            self.step = DONE
            self._show()
        elif first:
            self._show()
        else:
            self._show_travel()

    def _failed(self, text):
        self.note.setText(text)

    def _lost(self, why):
        self.answered, self.state = self.asked, None
        self.note.setText(why.partition(". ")[0] or tr("Not connected"))
        if self.step == SAVING:
            self.step = PRESS
        self._show()

    def _closed(self, _result=0):
        self.timer.stop()
        for signal, slot in self._signals:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
