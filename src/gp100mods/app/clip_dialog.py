"""The window "Cut and save": the moment that was good, out of the last minutes."""
from __future__ import annotations

import re
import time
from collections import deque

import numpy as np
from PySide6.QtCore import QEvent, QLocale, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QValidator
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QVBoxLayout

from gp100mods.i18n import tr
from gp100mods.music import takes

from .clip_view import LEFT, MOVE, RIGHT, ClipView, fine, short
from .learn_widgets import button
from .theme import C
from .widgets import NoWheelDoubleSpinBox, app_settings, label

END = 3.0                                            # seconds of "Hear the end"
PIECE = 1.0                                          # so much sound goes to the player at once
FRAME_MS = 33
AFTER_MS = 300                                       # the last sound is still on its way through the pedal


class TimeBox(NoWheelDoubleSpinBox):
    """1:23.4"""

    def __init__(self, top: float):
        super().__init__()
        self.setLocale(QLocale.c())
        self.setDecimals(1)
        self.setSingleStep(.1)
        self.setRange(0, round(top + .05, 1))
        self.setKeyboardTracking(False)
        self.setFixedWidth(104)

    def textFromValue(self, value):
        return fine(value)

    def valueFromText(self, text):
        minutes, _, seconds = text.strip().replace(",", ".").rpartition(":")
        try:
            return float(minutes or 0) * 60 + float(seconds or 0)
        except ValueError:
            return self.value()

    def validate(self, text, pos):
        good = re.fullmatch(r"\s*(\d{1,3}:)?\d{0,4}([.,]\d?)?\s*", text)
        return (QValidator.Acceptable if good and text.strip() else QValidator.Intermediate if good else QValidator.Invalid), text, pos


class Elided(QLabel):
    """One line, shortened in the middle; the whole of it is the tip."""

    def __init__(self):
        super().__init__()
        self.whole = ""
        self.setProperty("role", "small")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    def show_text(self, text):
        self.whole = text
        self.setToolTip(text)
        self._fit()

    def _fit(self):
        self.setText(self.fontMetrics().elidedText(self.whole, Qt.ElideMiddle, max(20, self.width())))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()


class ClipDialog(QDialog):
    """`last` is LastMinutes. It works on a copy, so what is played meanwhile changes nothing here."""
    _cannot_play = Signal(object, str)

    def __init__(self, last, parent=None):
        super().__init__(parent)
        self.last, self.studio, self.clip, self.when = last, last.studio, last.memory.clip(), time.strftime(takes.STAMP)
        self.setWindowTitle(tr("Cut and save"))
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.player, self.span, self.starts, self.only_end = None, (0.0, 0.0), deque(), False
        self.written = None                                      # the piece and name that are on the disk
        self.typed = self.looping = False
        self.saving_now = None                                   # the same of the one that is being written
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label(tr("Cut and save"), role="h2", wrap=False))
        about = tr("{time} in memory, long pauses are left out") if self.clip.gaps() else tr("{time} in memory")
        top.addWidget(label(about.format(time=short(self.clip.seconds)), role="small", wrap=False), 0, Qt.AlignBottom)
        top.addStretch(1)
        self.view = ClipView(self.clip)
        for text, tip, call in (("−", tr("Zoom out"), lambda: self.view.zoom(2)), ("+", tr("Zoom in"), lambda: self.view.zoom(.5)),
                                (tr("Show all"), "", self.view.show_all)):
            b = self._chip(text, tip)
            b.clicked.connect(lambda _=False, call=call: call())
            top.addWidget(b)
        lay.addLayout(top)
        lay.addWidget(self.view, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.play_btn = button(tr("▶ Play"), self.toggle)
        self._widest(self.play_btn, tr("▶ Play"), tr("■ Stop"))
        self.end_btn = button(tr("Hear the end"), self.hear_end, tip=tr("Plays the last 3 seconds before the cut"))
        self.repeat = self._chip(tr("Repeat"))
        self.repeat.setCheckable(True)
        self._widest(self.repeat, "✓ " + tr("Repeat"))
        self.repeat.toggled.connect(self._repeat)
        self.repeat.setChecked(app_settings().value("studio/clip_repeat", False, bool))
        for w in (self.play_btn, self.end_btn, self.repeat):
            row.addWidget(w)
        row.addStretch(1)
        self.from_box, self.to_box = TimeBox(self.clip.seconds), TimeBox(self.clip.seconds)
        self.from_box.setAccessibleName(tr("Start of the piece"))
        self.to_box.setAccessibleName(tr("End of the piece"))
        self.from_box.valueChanged.connect(lambda v: self._typed_time(LEFT, v))
        self.to_box.valueChanged.connect(lambda v: self._typed_time(RIGHT, v))
        for text, w in ((tr("From"), self.from_box), (tr("to"), self.to_box)):
            row.addWidget(label(text, muted=True, wrap=False))
            row.addWidget(w)
        lay.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(label(tr("Name"), muted=True, wrap=False))
        self.name = QLineEdit()
        self.name.setAccessibleName(tr("Name"))
        self.name.setMaxLength(80)
        self.name.textEdited.connect(self._typed_name)
        row.addWidget(self.name, 1)
        lay.addLayout(row)
        self.path = Elided()
        lay.addWidget(self.path)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.status = label("", role="small")
        self.status.setTextFormat(Qt.PlainText)
        row.addWidget(self.status, 1)
        self.folder_btn = button(tr("Open the folder"), last.open_folder, link=True)
        self.folder_btn.hide()
        row.addWidget(self.folder_btn)
        self.save_btn = button("", self.save, primary=True)
        self._widest(self.save_btn, tr("Save {time}", time="30:00"))
        self.save_btn.setDefault(True)
        row.addWidget(self.save_btn)
        row.addWidget(button(tr("Close"), self.close))
        lay.addLayout(row)

        self.tick = QTimer(self)
        self.tick.setInterval(FRAME_MS)
        self.tick.timeout.connect(self._tick)
        self.view.changed.connect(self._show)
        self.view.moved.connect(self._moved)
        self.view.play.connect(self._play_from)
        self._cannot_play.connect(self._no_sound)
        last.saved.connect(self._saved)
        last.failed.connect(self._not_saved)
        for keys, call in (((Qt.Key_Space,), self.toggle), (("E", "У"), self.hear_end), (("R", "К"), self.repeat.toggle)):
            for key in keys:                                     # by the place of the key, also with a Russian layout
                QShortcut(QKeySequence(key), self, call)
        self.setMinimumSize(760, 490)
        self.resize(920, 560)
        size = app_settings().value("studio/clip_size")
        if size is not None and hasattr(size, "isValid") and size.isValid():
            self.resize(size)
        self._show()
        self.view.setFocus()
        QTimer.singleShot(0, self.view, lambda: self.view.choose_part(MOVE))       # a dialog that opens says "Tab" to what has the focus

    def _chip(self, text, tip="") -> QPushButton:
        b = QPushButton(text)
        b.setProperty("chip", True)
        b.setCursor(Qt.PointingHandCursor)
        b.setAutoDefault(False)
        if tip:
            b.setToolTip(tip)
            b.setAccessibleName(tip)
        return b

    @staticmethod
    def _widest(b: QPushButton, *texts):
        before, sizes = b.text(), []
        for t in texts:
            b.setText(t)
            sizes.append(b.sizeHint().width())
        b.setMinimumWidth(max(sizes))
        b.setText(before)

    # ---- the piece
    def _show(self):
        a, b = self.view.a, self.view.b
        for box, value in ((self.from_box, a), (self.to_box, b)):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        if not self.typed:
            preset = self.clip.main_preset(a, b)
            self.name.setText(preset[1] if preset else "")
        self.save_btn.setText(tr("Save {time}", time=short(b - a)))
        file = str(self.last.folder / (takes.file_name(self.when, self.name.text()) + ".wav"))
        self.path.show_text(tr("{path}, and the dry guitar beside it", path=file) if self.clip.has_dry else file)
        self._can_save()

    def _can_save(self):
        self.save_btn.setEnabled(not self.last.saving and self.written != self._what())

    def _what(self) -> tuple:
        return round(self.view.a, 3), round(self.view.b, 3), self.name.text()

    def _typed_name(self):
        self.typed = True
        self._show()

    def _typed_time(self, part, value):
        self.view.move_edge(part, value)
        self.view.show_span(self.view.a, self.view.b)
        self._show()
        self._moved("")

    def _moved(self, part: str):
        """An edge was moved while it plays: play what tells whether it is right. The keys do not start it anew at every step."""
        if self.player is not None and part:
            self._play_end() if part == RIGHT else self._start(self.view.a, self.view.b)

    # ---- listening
    def toggle(self):
        if self.player is not None:
            self.stop()
        else:
            self._start(self.view.a, self.view.b)

    def hear_end(self):
        self._play_end()

    def _play_end(self):
        self._start(max(self.view.a, self.view.b - END), self.view.b)

    def _play_from(self, t: float):
        a, b = self.view.a, self.view.b
        to = b if a <= t < b - .05 else self.clip.seconds
        if to - t > .05:
            self._start(t, to)

    def _start(self, a: float, b: float):
        self.stop()
        self.last.hush(self, True)
        self.span, self.starts = (a, b), deque()
        starts, at, state = self.starts, [a], {"live": True}
        self.state = state
        n = takes.SOFT

        def following():
            """In the player's thread: the next second, from the beginning again when it repeats."""
            begin = None
            if at[0] >= b - 1e-6:
                if not self.looping or not state["live"]:
                    return None
                at[0] = a
            x, y = at[0], min(b, at[0] + PIECE)
            if b - y < .1:
                y = b
            at[0] = y
            sound = takes.unpack(self.clip.heard(x, y)).astype(np.float32)
            if x == a:
                sound[:n] *= np.linspace(0, 1, len(sound[:n]), dtype=np.float32)[:, None]
                begin = starts.append
            if y == b:
                sound[-n:] *= np.linspace(1, 0, len(sound[-n:]), dtype=np.float32)[:, None]
            return sound, begin
        self.player = self.studio.play(*following(), more=following, failed=lambda text: self._cannot_play.emit(state, text))
        self.play_btn.setText(tr("■ Stop"))
        self.began = time.perf_counter()
        self.tick.start()
        self._say(tr("What you play now is not remembered until this stops"))

    def stop(self):
        if self.player is None:
            return
        self.state["live"] = False
        if self.studio.plays(self.player):
            self.studio.stop_playing()
        self._ended()

    def _ended(self):
        self.player = None
        self.tick.stop()
        self.view.show_playing(None)
        self.play_btn.setText(tr("▶ Play"))
        self._say("")
        self.last.hush(self, False)

    def _tick(self):
        if self.player is None:
            return
        if not self.studio.plays(self.player):                    # another page plays something
            return self._ended()
        now = time.perf_counter()
        while len(self.starts) > 1 and self.starts[1] <= now:
            self.starts.popleft()
        if not self.starts:
            return
        at = self.span[0] + max(0.0, now - self.starts[0])
        if at >= self.span[1]:
            if not self.looping:
                return self.stop()
            at = self.span[1]
        self.view.show_playing(at)

    def _repeat(self, on: bool):
        self.looping = on
        self.repeat.setText(("✓ " if on else "") + tr("Repeat"))
        app_settings().setValue("studio/clip_repeat", on)

    def _no_sound(self, state, text):
        if self.player is not None and state is self.state:
            self.stop()
            self._say("! " + tr("Cannot play: {error}", error=tr(text)), "danger")

    # ---- saving
    def save(self):
        if not self.save_btn.isEnabled():
            return
        self.saving_now = self._what()
        self.last.write(self.clip, self.view.a, self.view.b, self.when, self.name.text())
        self._say(tr("Saving…"))
        self._can_save()

    def _saved(self, files):
        if self.saving_now is None:
            return self._can_save()                               # one from the menu
        self.written, self.saving_now = self.saving_now, None
        self.view.saved.append(self.written[:2])
        self.view.update()
        self._say("✓ " + tr("Saved: {file}", file=files[0].name), "ok", str(files[0]))
        self.folder_btn.show()
        self._can_save()

    def _not_saved(self, text):
        if self.saving_now is not None:
            self.saving_now = None
            self._say("! " + tr("Could not save: {error}. Nothing is lost, try again.", error=text.rstrip(".")), "danger")
        self._can_save()

    def _say(self, text, color="muted", tip=""):
        if not text and self.status.property("stays"):
            return
        self.status.setProperty("stays", color != "muted")
        self.status.setStyleSheet(f"color: {C[color]}")
        self.status.setText(text)
        self.status.setToolTip(tip)

    # ---- the window
    def reject(self):
        """Esc: first what plays, then the window."""
        if self.player is not None:
            self.stop()
        else:
            self.close()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.WindowStateChange and self.isMinimized():
            self.stop()

    def closeEvent(self, e):
        self.stop()
        app_settings().setValue("studio/clip_size", self.size())
        e.accept()                                                # QDialog's own asks reject(), which would ask close() again: it stayed open
