"""The bar below every page: something to play to, the tuner, the last minutes, and the sound button with every volume behind it."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from . import theme
from .last_minutes import LastMinutes, LastMinutesButton
from .look import nav_icon
from .volume import SoundPanel
from .widgets import label

SAID_MS = 9000
LEVELS = 6                                                    # how far its parts move together in a narrow window


class SoundBar(QWidget):
    """`editor` is the EditorPage, whose connection to the pedal the drums, the tuner and MASTER use; its tools move in here."""

    def __init__(self, editor, studio, last_minutes: LastMinutes):
        super().__init__()
        self.setObjectName("soundbar")
        self.setAttribute(Qt.WA_StyledBackground)
        self.beat, self.beat_panel, self.level = editor.beat, editor.beat_panel, None
        self.tools = editor.tools.layout()
        self.windows = [(b, b.text(), kind) for b, kind in ((editor.tuner_btn, "tuner"), (editor.looper_btn, "looper"))]
        for b, text, kind in self.windows:
            b.setAccessibleName(text)
        theme.changed.signal.connect(self._name_windows)
        self.volumes = SoundPanel(studio, self.beat, self.window())
        self.sound_btn = self.volumes.button
        self.sound_btn.resized.connect(self._again)
        self.volumes.light.resized.connect(self._again)
        self.volumes.opened.connect(self.beat_panel.hide)     # both lie over the page, and there is no room for two
        self.beat.name.clicked.connect(self.volumes.hide)
        self.volumes.pedalOutputs.connect(editor.output_btn.click)
        for signal in (self.volumes.opened, editor.masterChanged):
            signal.connect(lambda *_: self.volumes.outputs_btn.setEnabled(editor.output_btn.isEnabled()))
        self.volumes.masterMoved.connect(editor.set_master)
        editor.phonesPlay.connect(self.volumes.show_phones)
        editor.masterChanged.connect(self.volumes.show_master)
        self.remember = LastMinutesButton(last_minutes, lambda: editor.spectrum.preset)
        self.note = label("", role="small")
        self.note.hide()
        self.said = QTimer(self)
        self.said.setSingleShot(True)
        self.said.setInterval(SAID_MS)
        self.said.timeout.connect(self.note.hide)
        self.beat.say.connect(self.say)
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 8, 16, 8)
        column.setSpacing(6)
        for w in (editor.tools, self.beat.problem):
            editor.layout().removeWidget(w)
        column.addWidget(self.beat.problem)
        column.addWidget(self.beat.where_note)
        column.addWidget(self.note)
        self.row = QHBoxLayout()
        self.row.setSpacing(8)
        self.row.addWidget(editor.tools)
        self.row.addWidget(self.remember)
        self.row.addStretch(1)
        self.row.addWidget(self.volumes.light)
        self.row.addWidget(self.sound_btn)
        column.addLayout(self.row)

    def say(self, text: str):
        self.note.setText(text)
        self.note.setVisible(bool(text))
        self.said.start()

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())    # it makes itself smaller, see _fit

    def _fit(self):
        """The first of a few sizes that has room: a shorter name of the rhythm, shorter texts, then buttons without words or with less around them."""
        for level in range(LEVELS):
            if level != self.level:
                self.level = level
                self.beat.set_narrow(level > 0, level > 3)
                self.sound_btn.set_narrow(level > 0, level > 3)
                self.remember.set_short(level > 1)
                self.tools.setSpacing(8 if level > 3 else 12)
                self._name_windows()
                for w in (self.beat, self.beat.parentWidget()):      # else the row still counts with their sizes from before
                    w.layout().activate()
                    w.updateGeometry()
                self.row.invalidate()
            if self.row.minimumSize().width() + 32 <= self.width():
                break

    def _again(self):
        """The sound button's text has another length."""
        self.level = None
        self._fit()

    def _name_windows(self):
        """The buttons for the tuner and the Looper: their words, or an icon where there is no room for words."""
        for b, text, kind in self.windows:
            b.setText("" if self.level > 4 else text)
            b.setIcon(nav_icon(kind) if self.level > 4 else QIcon())
            b.setStyleSheet("padding-left: 6px; padding-right: 6px;" if self.level > 3 else "")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()
        self._place_panel()

    def moveEvent(self, e):
        super().moveEvent(e)
        self._place_panel()

    def _place_panel(self):
        for panel in (self.beat_panel, self.volumes):
            if panel.isVisible():
                panel.place()
