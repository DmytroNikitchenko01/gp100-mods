"""The bar below every page: something to play to, the tuner, the last minutes, and every volume."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .last_minutes import LastMinutes, LastMinutesButton
from .volume import VolumePanel
from .widgets import label

SAID_MS = 9000
LEVELS = 5                                                    # how far its parts move together in a narrow window


class SoundBar(QWidget):
    """`editor` is the EditorPage, whose connection to the pedal the drums, the tuner and MASTER use; its tools move in here."""

    def __init__(self, editor, studio, last_minutes: LastMinutes):
        super().__init__()
        self.setObjectName("soundbar")
        self.setAttribute(Qt.WA_StyledBackground)
        self.beat, self.beat_panel, self.level = editor.beat, editor.beat_panel, None
        self.volumes = VolumePanel(studio)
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
        self.row.addWidget(self.volumes)
        column.addLayout(self.row)

    def say(self, text: str):
        self.note.setText(text)
        self.note.setVisible(bool(text))
        self.said.start()

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())    # it makes itself smaller, see _fit

    def _fit(self):
        """The first of a few sizes that has room: thinner sliders, a shorter name of the rhythm, then buttons without words."""
        for level in range(LEVELS):
            if level != self.level:
                self.level = level
                self.beat.set_narrow(level > 0, level > 3)
                self.volumes.set_narrow(level > 0, level > 2, level > 3)
                self.remember.set_short(level > 1)
                for w in (self.beat, self.beat.parentWidget(), self.volumes):      # else the row still counts with their sizes from before
                    w.layout().activate()
                    w.updateGeometry()
                self.row.invalidate()
            if self.row.minimumSize().width() + 32 <= self.width():
                break

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()
        self._place_panel()

    def moveEvent(self, e):
        super().moveEvent(e)
        self._place_panel()

    def _place_panel(self):
        if self.beat_panel.isVisible():
            self.beat_panel.place()
