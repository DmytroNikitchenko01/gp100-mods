"""Says at once why the computer cannot play into the pedal, with a button where the app can cure it, and disappears when it is solved."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from gp100mods.i18n import tr
from gp100mods.music import audio

from .widgets import label

AGAIN_MS = 2000


def text_of(problem: str, who: str) -> str:
    if problem == audio.MUTED:
        return tr("The pedal is muted in this computer's sound settings.")
    if problem == audio.BUSY:
        return tr("{program} plays into the pedal and lets nobody else do it. Close it, this goes on by itself.", program=who or tr("Another program"))
    if audio.WINDOWS:
        return tr("Windows does not show the pedal as a sound output. Look at Settings > Sound > All sound devices: it must be there and allowed. "
                  "This goes on by itself.")
    return tr("The computer does not see the pedal's sound card. Check the USB cable and plug it straight into the computer, without a hub. "
              "This goes on by itself.")


class OutputProblem(QWidget):
    changed = Signal(bool)                                    # True = the computer can play into the pedal

    def __init__(self):
        super().__init__()
        self.good = True
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.text = label("", role="small")
        self.text.setObjectName("warning")
        row.addWidget(self.text, 1)
        self.cure = QPushButton(tr("Unmute"))
        self.cure.clicked.connect(self._cure)
        row.addWidget(self.cure)
        self.timer = QTimer(self)
        self.timer.setInterval(AGAIN_MS)
        self.timer.timeout.connect(self.check)
        self.hide()

    def check(self) -> bool:
        problem, who = audio.output_problem()
        before, self.good = self.good, not problem
        self.setVisible(bool(problem))
        if problem:
            self.text.setText(text_of(problem, who))
            self.cure.setVisible(problem == audio.MUTED)
            self.timer.start()
        else:
            self.timer.stop()
        if before != self.good:
            self.changed.emit(self.good)
        return self.good

    def leave(self):
        """Nobody looks any more."""
        self.timer.stop()

    def _cure(self):
        audio.unmute_pedal()
        self.check()
