"""The pedal's own tuner on the computer's screen (protocol 11). Opening this window opens the tuner on the pedal, closing it goes back to
Play; leaving the tuner on the pedal closes the window. The pedal listens and decides what it hears, the window only shows it."""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QButtonGroup, QDialog, QHBoxLayout, QPushButton, QSpinBox, QVBoxLayout, QWidget

from gp100mods.editor.protocol import (TUNER_CAPO, TUNER_CAPO_MAX, TUNER_DRY, TUNER_EFFECTS, TUNER_MORE_PROTOCOL, TUNER_MUTE, TUNER_NEAREST, TUNER_OPEN,
                                       TUNER_OUTPUT, TUNER_OWN, TUNER_OWN_NOTE, TUNER_OWN_NOTES, TUNER_OWN_STRINGS, TUNER_REFERENCE,
                                       TUNER_STRING, TUNER_STRUM_PROTOCOL, TUNER_TUNING, TUNER_VIEW, note_name)
from gp100mods.i18n import tr, trn

from .theme import C, keyboard_focus
from .widgets import NoWheelComboBox, label

POLL_MS = 40           # pause between two readings; the pedal draws its own screen about as often
IN_TUNE_CENTS = 3      # as on the pedal (tuner_model.h: GP100_TUNER_IN_TUNE_CENTS)
SCALE_CENTS = 50
NEEDLE, STROBE, STRUM = range(3)      # what the tuner shows: gp100_tuner_view_t
STROBE_SPEED, STROBE_FINE, STROBE_FASTEST = 0.5, 4, 7.0      # bar pairs per second and cent, and so on: as on the pedal (tuner_model.h)


def spell(note: int) -> str:
    return "{}{}".format(*note_name(note))


class NoteBox(QSpinBox):
    """A note, a semitone per step."""

    def __init__(self, note):
        super().__init__()
        self.setRange(*TUNER_OWN_NOTES)
        self.setKeyboardTracking(False)
        self.setMinimumWidth(70)
        self.lineEdit().setTextMargins(6, 0, 0, 0)
        self.lineEdit().setReadOnly(True)
        self.setValue(note)

    def textFromValue(self, value):
        return spell(value)

    def valueFromText(self, _text):                  # the box is read only: a note is never typed
        return self.value()


class Meter(QWidget):
    """The note, and a needle on a scale of 50 cents to both sides."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(460, 210)
        self.note = self.cents = None                # cents None = nothing sounds
        self.hint = ""
        self.strum = []                              # (name of the string, cents or None) of the last strum: shown instead of one note
        self.strobe, self.phase, self._shown = False, 0.0, 0.0      # bars instead of the needle, how far they have moved, and when

    def show_reading(self, note, cents, hint):
        now, before = time.monotonic(), self._shown
        self._shown = now
        if self.strobe and cents is not None:
            speed = max(-STROBE_FASTEST, min(STROBE_FASTEST, cents * STROBE_SPEED))
            self.phase = (self.phase + speed * min(now - before, 0.2)) % 1
            self.update()
        if (note, cents, hint) != (self.note, self.cents, self.hint):
            self.note, self.cents, self.hint = note, cents, hint
            self.setAccessibleName(f"{spell(note)}, {hint}" if note is not None else hint)
            self.update()

    def show_strum(self, strings):
        if strings != self.strum:
            self.strum = strings
            self.setAccessibleName(", ".join(f"{name} {'–' if cents is None else f'{cents:+.0f}'}" for name, cents in strings))
            self.update()

    def color(self, cents=None) -> str:
        cents = self.cents if cents is None else cents
        if cents is None:
            return C["muted"]
        return C["ok"] if abs(cents) <= IN_TUNE_CENTS else C["accent"]

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, middle, color = self.width(), self.width() / 2, QColor(self.color())

        def font(size, bold=False):
            f = QFont(self.font())
            f.setPixelSize(size)
            f.setBold(bold)
            p.setFont(f)
            return p.fontMetrics()

        if self.strum:
            self._paint_strum(p, font)
            p.end()
            return
        if self.note is not None:
            name, octave = note_name(self.note)
            letters = font(84, True).horizontalAdvance(name)
            p.setPen(color)
            p.drawText(QRectF(middle - letters / 2, 0, letters + 4, 104), Qt.AlignLeft | Qt.AlignVCenter, name)
            font(26, True)
            p.drawText(QRectF(middle + letters / 2 + 6, 58, 40, 34), Qt.AlignLeft | Qt.AlignVCenter, str(octave))

        left, right, y = 28.0, w - 28.0, 138.0
        if self.strobe:
            self._paint_bars(p, QRectF(left, y - 22, right - left, 52))
            font(14, True)
            p.setPen(color)
            p.drawText(QRectF(0, y + 40, w, 26), Qt.AlignCenter, self.hint)
            p.end()
            return
        at = lambda cents: middle + (right - left) / 2 * max(-1.0, min(1.0, cents / SCALE_CENTS))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["track"]))
        p.drawRoundedRect(QRectF(left, y - 3, right - left, 6), 3, 3)
        p.setBrush(QColor(C["ok"]))
        p.drawRoundedRect(QRectF(at(-IN_TUNE_CENTS), y - 3, at(IN_TUNE_CENTS) - at(-IN_TUNE_CENTS), 6), 3, 3)
        font(11)
        for cents in range(-SCALE_CENTS, SCALE_CENTS + 1, 10):
            x = at(cents)
            p.setPen(QPen(QColor(C["muted"] if cents % 50 == 0 else C["off"]), 1.5))
            p.drawLine(QPointF(x, y + 9), QPointF(x, y + (17 if cents % 50 == 0 else 13)))
            if cents % 50 == 0:
                p.setPen(QColor(C["muted"]))
                p.drawText(QRectF(x - 30, y + 18, 60, 16), Qt.AlignCenter, f"{cents:+d}" if cents else "0")
        if self.cents is not None:
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(at(self.cents) - 3, y - 18, 6, 36), 3, 3)
        font(14, True)
        p.setPen(color)
        p.drawText(QRectF(0, y + 40, w, 26), Qt.AlignCenter, self.hint)
        p.end()

    def _paint_strum(self, p, font):
        """A column per string: up = too high, down = too low."""
        if all(cents is None for _name, cents in self.strum):
            font(18, True)
            p.setPen(QColor(C["muted"]))
            p.drawText(QRectF(0, 90, self.width(), 30), Qt.AlignCenter, tr("Strum all strings"))
            return
        middle, reach, pitch = 104.0, 62.0, (self.width() - 40) / len(self.strum)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["ok"]))
        p.setOpacity(.25)
        zone = reach * IN_TUNE_CENTS / SCALE_CENTS
        p.drawRect(QRectF(20, middle - zone, self.width() - 40, 2 * zone))
        p.setOpacity(1)
        for i, (name, cents) in enumerate(self.strum):
            x, color = 20 + (i + .5) * pitch, QColor(C["muted"] if cents is None else self.color(cents))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["track"]))
            p.drawRoundedRect(QRectF(x - 2, middle - reach, 4, 2 * reach), 2, 2)
            if cents is not None:
                y = middle - reach * max(-1.0, min(1.0, cents / SCALE_CENTS))
                p.setBrush(color)
                p.drawRect(QRectF(x - 2, min(y, middle), 4, abs(y - middle)))
                p.drawRoundedRect(QRectF(x - 14, y - 4, 28, 8), 3, 3)
            p.setPen(color)
            font(16, True)
            p.drawText(QRectF(x - pitch / 2, 6, pitch, 24), Qt.AlignCenter, "–" if cents is None else f"{cents:+.0f}" if round(cents) else "0")
            p.drawText(QRectF(x - pitch / 2, middle + reach + 8, pitch, 26), Qt.AlignCenter, name)

    def _paint_bars(self, p, area):
        """Two rows of bars: to the right = too high, to the left = too low, still = in tune. The lower row is four times as fine."""
        period, height = area.width() / 6, area.height() / 2 - 2
        p.setPen(Qt.NoPen)
        p.save()
        p.setClipRect(area)
        for row, speed in enumerate((1, STROBE_FINE)):
            moving = self.cents is not None and (row == 0 or abs(self.cents) * speed * STROBE_SPEED <= STROBE_FASTEST)
            top = area.top() + row * (height + 4)
            p.setBrush(QColor(C["track"]))
            p.drawRect(QRectF(area.left(), top, area.width(), height))
            p.setBrush(QColor(self.color() if moving else C["off"]))
            shift = self.phase * speed % 1 if moving else 0.0
            for i in range(-1, 7):
                p.drawRect(QRectF(area.left() + (i + shift) * period, top, period / 2, height))
        p.restore()


class TunerDialog(QDialog):
    """`page` is the EditorPage: its signals reach the pedal's thread, its worker answers with `tunerLoaded` and `tuningsLoaded`."""
    SOUNDS = ((TUNER_MUTE, tr("Mute"), tr("Nothing plays while you tune")),
              (TUNER_EFFECTS, tr("Thru"), tr("The preset goes on playing")),
              (TUNER_DRY, tr("Bypass"), tr("The guitar without any effect")))

    def __init__(self, page, parent=None):
        super().__init__(parent or page)
        self.page = page
        self.setWindowTitle(tr("Tuner"))
        self.asked = self.answered = 0               # questions and changes sent / the last one the pedal answered
        self.tunings = []
        self.state = None                            # the last reading, None = not read yet
        self.nearest_btn, self.strings = None, []    # the buttons of the tuning: follow the played string, or one of them
        self._showing = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        self.meter = Meter()
        self.meter.show_reading(None, None, tr("Opening the tuner on the pedal…"))
        lay.addWidget(self.meter, 1)
        self.string_box = QWidget()
        self.string_row = QHBoxLayout(self.string_box)
        self.string_row.setContentsMargins(0, 0, 0, 0)
        self.string_row.setSpacing(6)
        lay.addWidget(self.string_box)
        self.own_box = QWidget()                     # only for one of the player's own tunings
        self.own_row = QHBoxLayout(self.own_box)
        self.own_row.setContentsMargins(0, 0, 0, 0)
        self.own_row.setSpacing(6)
        self.own_notes, self.own_count = [], None
        self.own_box.hide()
        lay.addWidget(self.own_box)

        self.controls = QWidget()
        row = QHBoxLayout(self.controls)
        row.setContentsMargins(0, 4, 0, 0)
        row.setSpacing(8)
        self.tuning_box = NoWheelComboBox()
        self.tuning_box.setAccessibleName(tr("Tuning"))
        self.tuning_box.setMinimumWidth(130)
        self.tuning_box.activated.connect(lambda i: self._set(TUNER_TUNING, i))
        row.addWidget(label(tr("Tuning"), role="small", wrap=False))
        row.addWidget(self.tuning_box)
        self.reference = QSpinBox()
        self.reference.setRange(435, 445)
        self.reference.setSuffix(tr(" Hz"))
        self.reference.setAccessibleName(tr("Reference pitch A4"))
        self.reference.setToolTip(tr("The pitch of A4. 440 Hz unless the others are tuned differently"))
        self.reference.setKeyboardTracking(False)
        self.reference.setMinimumWidth(100)
        self.reference.lineEdit().setTextMargins(8, 0, 0, 0)
        self.reference.valueChanged.connect(lambda hz: self._set(TUNER_REFERENCE, hz))
        row.addSpacing(8)
        row.addWidget(label("A4", role="small", wrap=False))
        row.addWidget(self.reference)
        self.more = page.protocol >= TUNER_MORE_PROTOCOL
        self.capo = QSpinBox()
        self.capo.setRange(0, TUNER_CAPO_MAX)
        self.capo.setSpecialValueText(tr("None"))
        self.capo.setAccessibleName(tr("Capo"))
        self.capo.setToolTip(tr("The fret the capo is on: every string is tuned that much higher. In Chromatic this chooses Standard, too"))
        self.capo.setKeyboardTracking(False)
        self.capo.setMinimumWidth(80)
        self.capo.lineEdit().setTextMargins(8, 0, 0, 0)
        self.capo.valueChanged.connect(self._set_capo)
        self.view = NoWheelComboBox()
        self.view.setAccessibleName(tr("Tuner view"))
        self.view.addItems([tr("Needle"), tr("Peterson Strobe")] + ([tr("All strings")] if page.protocol >= TUNER_STRUM_PROTOCOL else []))
        self.view.setToolTip(tr("Peterson Strobe: bars that stand still when the string is in tune. All strings: strum once and see every string"))
        self.view.activated.connect(self._set_view)
        self.capo_label = label(tr("Capo"), role="small", wrap=False)
        for w in (self.capo_label, self.capo, self.view):
            w.setVisible(self.more)
            row.addWidget(w)
        row.addSpacing(8)
        row.addStretch(1)
        self.sound = QButtonGroup(self)
        for value, name, tip in self.SOUNDS:
            b = self._segment(name, tip)
            self.sound.addButton(b, value)
            row.addWidget(b)
        self.sound.idClicked.connect(lambda value: self._set(TUNER_OUTPUT, value))
        lay.addWidget(self.controls)
        foot = QHBoxLayout()
        foot.addWidget(label(tr("This is the pedal's own tuner. It closes together with this window."), role="small"), 1)
        self.close_btn = QPushButton(tr("Close"))
        self.close_btn.setAutoDefault(False)
        self.close_btn.clicked.connect(self.accept)
        foot.addWidget(self.close_btn)
        lay.addLayout(foot)

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(POLL_MS)
        self.poll_timer.timeout.connect(self._poll)
        w = page.worker
        self._signals = ((w.tunerLoaded, self._loaded), (w.tuningsLoaded, self._tunings_loaded), (w.failed, self._failed),
                         (w.disconnected, self._lost))
        for signal, slot in self._signals:
            signal.connect(slot)
        self.finished.connect(self._closed)
        keyboard_focus(self)
        self.controls.setEnabled(False)
        page._loadTunings.emit()
        self._set(TUNER_OPEN, 1)
        self.poll_timer.start()

    @staticmethod
    def _segment(name, tip="") -> QPushButton:
        b = QPushButton(name)
        b.setCheckable(True)
        b.setAutoDefault(False)
        b.setProperty("segment", True)
        b.setToolTip(tip)
        return b

    # ---- to the pedal
    def _set(self, what, value):
        if not self._showing:
            self.asked += 1
            self.page._tuner.emit(self.asked, [(what, value)])

    def _set_capo(self, fret):
        """A capo needs strings that it can make higher, and Chromatic has none: choosing a fret there chooses Standard, too."""
        if self._showing or self.state is None:
            return
        self._with_strings((TUNER_CAPO, fret))

    def _set_view(self, view):
        if view == STRUM and self.state is not None:
            self._with_strings((TUNER_VIEW, view))
        else:
            self._set(TUNER_VIEW, view)

    def _with_strings(self, change):
        changes = [change]
        if not self.tunings[self.state["tuning"]][1]:
            changes.insert(0, (TUNER_TUNING, next(i for i, (_, notes) in enumerate(self.tunings) if notes)))
        self.asked += 1
        self.page._tuner.emit(self.asked, changes)

    def _poll(self):
        if self.page.connected_ok and self.asked == self.answered:
            self.asked += 1
            self.page._tuner.emit(self.asked, [])

    # ---- from the pedal
    def _tunings_loaded(self, tunings):
        self.tunings = tunings
        self.tuning_box.clear()
        self.tuning_box.addItems([name for name, _ in tunings])
        if self.state is not None:                   # one's own tuning was changed
            self.tuning_box.setCurrentIndex(self.state["tuning"])
            self._show_tuning(self.state)
            self._show_strings(self.state)

    def _loaded(self, state, number):
        self.answered = max(self.answered, number)
        if state is None or number != self.asked or not self.tunings:
            return                                   # refused, or older than what was changed since
        if not state["open"]:                        # left on the pedal, with a footswitch or a button
            self.reject()
            return
        before, self.state = self.state, state
        self._showing = True
        try:
            if before is None or before["tuning"] != state["tuning"]:
                self.tuning_box.setCurrentIndex(state["tuning"])
                self._show_tuning(state)
            elif before["capo"] != state["capo"]:
                self._build_strings(self._notes(state))
            self.capo.setValue(state["capo"] if self.tunings[state["tuning"]][1] else 0)      # without strings it does nothing
            if not self.view.view().isVisible():
                self.view.setCurrentIndex(min(state["view"], self.view.count() - 1))
            self.meter.strobe = state["view"] == STROBE
            if before is None or before["reference"] != state["reference"]:
                self.reference.setValue(state["reference"])
            button = self.sound.button(state["output"])
            if button is not None:
                button.setChecked(True)
            self.controls.setEnabled(True)
            self.string_box.setEnabled(True)
        finally:
            self._showing = False
        self._show_strings(state)
        self._show_pitch(state)

    def _show_pitch(self, state):
        notes = self._notes(state)
        self.meter.show_strum([(spell(n), cents) for n, cents in zip(notes, state["strum"] or [None] * len(notes))] if state["view"] == STRUM else [])
        fixed = bool(self.strings) and state["chosen"] is not None
        if not state["sounds"]:
            self.meter.show_reading(state["target"] if fixed else None, None,
                                    tr("Play the {note} string", note=spell(state["target"])) if fixed else tr("Strum all strings") if state["view"] == STRUM and notes else tr("Play a string"))
            return
        cents = round(state["cents"])
        if abs(state["cents"]) <= IN_TUNE_CENTS:
            hint = tr("In tune")
        else:
            hint = (trn(cents, "{n} cents too high: loosen the string", "{n} cents too high: loosen the string") if cents > 0 else
                    trn(-cents, "{n} cents too low: tighten the string", "{n} cents too low: tighten the string"))
            if abs(cents) > SCALE_CENTS:
                hint = tr("{hint} (it sounds like {note})", hint=hint, note=spell(state["note"]))
        self.meter.show_reading(state["target"], round(state["cents"], 1), hint)

    def _notes(self, state) -> list:
        """What the strings are tuned to, with the capo."""
        return [note + state["capo"] for note in self.tunings[state["tuning"]][1]]

    def _show_tuning(self, state):
        self._build_strings(self._notes(state))
        own = self.more and state["tuning"] >= len(self.tunings) - TUNER_OWN
        self.own_box.setVisible(own)
        if own:
            self._build_own(self.tunings[state["tuning"]][1])

    def _build_own(self, notes):
        """A box per string to change this tuning with. The same boxes stay when only a note changed: one of them is in use."""
        if len(notes) != len(self.own_notes):
            while self.own_row.count():
                item = self.own_row.takeAt(0)
                if item.widget():
                    item.widget().hide()
                    item.widget().deleteLater()
            self.own_row.addWidget(label(tr("Strings:"), role="small", wrap=False))
            self.own_count = QSpinBox()
            self.own_count.setRange(4, 7)
            self.own_count.setValue(len(notes))
            self.own_count.lineEdit().setTextMargins(8, 0, 0, 0)
            self.own_count.setAccessibleName(tr("Strings:"))
            self.own_count.valueChanged.connect(lambda n: self._set_own(TUNER_OWN_STRINGS, n))
            self.own_row.addWidget(self.own_count)
            self.own_notes = []
            for i, note in enumerate(notes):
                box = NoteBox(note)
                box.setAccessibleName(tr("String {n}", n=i + 1))
                box.setToolTip(tr("What this string is tuned to, without the capo"))
                box.valueChanged.connect(lambda value, i=i: self._set_own(TUNER_OWN_NOTE, i << 8 | value))
                self.own_notes.append(box)
                self.own_row.addWidget(box, 1)
        for box, note in zip(self.own_notes, notes):
            box.blockSignals(True)
            box.setValue(note)
            box.blockSignals(False)

    def _set_own(self, what, value):
        self._set(what, value)
        self.page._loadTunings.emit()

    def _build_strings(self, notes):
        while self.string_row.count():
            item = self.string_row.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.nearest_btn, self.strings = None, []
        if not notes:
            return
        self.nearest_btn = self._segment(tr("Auto"), tr("Follow the string that is played"))
        self.nearest_btn.clicked.connect(lambda: self._set(TUNER_STRING, TUNER_NEAREST))
        self.string_row.addWidget(self.nearest_btn)
        for i, note in enumerate(notes):
            b = self._segment(spell(note), tr("Tune only this string"))
            b.clicked.connect(lambda _checked=False, i=i: self._set(TUNER_STRING, i))
            self.strings.append(b)
            self.string_row.addWidget(b, 1)
        keyboard_focus(self)

    def _show_strings(self, state):
        if self.nearest_btn is not None:
            self.nearest_btn.setChecked(state["chosen"] is None)
        for i, b in enumerate(self.strings):
            tuned = i in state["tuned"]
            b.setChecked(state["string"] == i and (state["sounds"] or state["chosen"] is not None))
            name = spell(self._notes(state)[i]) + (" ✓" if tuned else "")
            if b.text() != name:
                b.setText(name)
                b.setStyleSheet(f"color:{C['ok']}" if tuned else "")

    def _failed(self, text):
        self.meter.show_reading(None, None, text)

    def _lost(self, why):
        """The Editor looks for the pedal again by itself; the next poll goes on from there, or closes the window if the pedal has
        restarted and is not in the tuner any more."""
        self.answered = self.asked
        self.controls.setEnabled(False)
        self.string_box.setEnabled(False)
        self.meter.show_reading(None, None, why.partition(". ")[0] or tr("Not connected"))

    def _closed(self, _result=0):
        self.poll_timer.stop()
        self._set(TUNER_OPEN, 0)                     # changes nothing if the pedal has left the tuner already
        for signal, slot in self._signals:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
