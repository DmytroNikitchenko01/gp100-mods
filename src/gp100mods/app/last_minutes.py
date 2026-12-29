"""Remembers the last minutes the player played, and saves them when they were good. The button is in the bar below every page."""
from __future__ import annotations

import re
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMenu, QPushButton

from gp100mods import listen
from gp100mods.i18n import tr
from gp100mods.music import takes

from .widgets import app_settings
from .workers import Job

ON = "studio/remember_playing"
ALWAYS = "studio/remember_playing_always"          # setting: on at every start, also when it was switched off the last time
AGAIN_MS = 5000                                    # how often it looks for a pedal that was not there
SAID_MS = 4000
CHOICES = (30, 60, 120)                            # seconds, besides everything


def pedal_there() -> bool:
    """Whether trying makes sense, asked without waiting. Windows cannot tell that quickly: there it is simply tried."""
    return listen.WINDOWS or Path("/proc/asound/OpenGP100").exists()


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


class LastMinutes(QObject):
    """Off until the player wants it: while the pedal sends its sound it has less power for effects, and on Linux no other program can record it."""
    changed = Signal()
    saved = Signal(list)                           # the files
    failed = Signal(str)

    def __init__(self, studio, there=pedal_there, folder: Path | None = None):
        super().__init__(studio)
        self.studio, self.there, self.memory, self.blocked, self.saving = studio, there, takes.Memory(), False, False
        music = QStandardPaths.writableLocation(QStandardPaths.MusicLocation) or str(Path.home())
        self.folder = Path(folder) if folder else Path(music) / "GP-100"
        self.timer = QTimer(self)
        self.timer.setInterval(AGAIN_MS)
        self.timer.timeout.connect(self._listen)
        studio.listeningChanged.connect(self.changed)
        self.on = app_settings().value(ON, False, bool) or app_settings().value(ALWAYS, False, bool)
        if self.on:
            self.timer.start()
            QTimer.singleShot(0, self, self._listen)

    @property
    def listening(self) -> bool:
        return self in self.studio.owners

    def switch(self, on: bool):
        self.on = on
        app_settings().setValue(ON, on)
        if on:
            self.timer.start()
            self._listen()
        else:
            self.timer.stop()
            self.studio.release(self)
            self.memory.clear()
        self.changed.emit()

    def set_blocked(self, on: bool):
        """While the pedal is being updated nobody may touch it."""
        self.blocked = on
        if on:
            self.studio.release(self)
        self.changed.emit()

    def close(self):
        self.timer.stop()
        self.studio.release(self)

    def _listen(self):
        if self.on and not self.blocked and not self.listening and self.there():
            self.studio.listen(self, whole=self._heard, pitch=False)
            self.changed.emit()

    def _heard(self, block):
        """In the recording thread."""
        sound = self.studio.computer
        self.memory.feed(block, takes.BOTH if sound is None else takes.DRY if sound.all_dry else sound.sides)

    def save(self, seconds: float | None = None, preset: str = ""):
        heard, dry = self.memory.take(seconds)
        if heard is None or self.saving:
            return
        self.saving = True
        plain = re.sub(r"[^\w +#&-]", " ", preset)                         # not inside the f-string: Python 3.10 refuses a backslash there
        name = " ".join(f"{time.strftime('%Y-%m-%d %H-%M-%S')} {plain}".split())
        job = Job(0, lambda _progress: takes.save(self.folder, name, heard, dry), self)
        job.signals.done.connect(self._saved)
        job.signals.failed.connect(self._not_saved)
        job.start()

    def _saved(self, _id, files):
        self.saving = False
        self.saved.emit(files)

    def _not_saved(self, _id, text):
        self.saving = False
        self.failed.emit(text)


class LastMinutesButton(QPushButton):
    """One button, because the bar has no room for two: off, it switches the memory on; then it saves, and its menu switches it off."""

    def __init__(self, last: LastMinutes, preset=lambda: ""):
        super().__init__()
        self.last, self.preset = last, preset
        self.setCheckable(True)
        self.setProperty("side", True)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(self._pressed)
        self.said = QTimer(self)                                         # while it runs the button says what became of the file
        self.said.setSingleShot(True)
        self.said.setInterval(SAID_MS)
        self.said.timeout.connect(self._show)
        self.look = QTimer(self)
        self.look.setInterval(1000)
        self.look.timeout.connect(self._show)
        self.look.start()
        last.changed.connect(self._show)
        last.saved.connect(lambda files: self._say(tr("Saved"), "\n".join(map(str, files))))
        last.failed.connect(lambda text: self._say(tr("Could not save"), text))
        self.setVisible(listen.POSSIBLE)
        self.short = None
        self.set_short(False)

    def set_short(self, short: bool):
        """In a narrow window: the icon, and how much there is to save."""
        if short == self.short:
            return
        self.short = short
        sizes = []
        for text in ("15:00",) if short else (tr("Remember my playing"), tr("Save {time}…", time="15:00"), tr("Just play…"), tr("Waiting for the pedal"),
                                              tr("Could not save")):
            self.setText(text)
            sizes.append(self.sizeHint().width())
        self.setFixedWidth(max(sizes) + (24 if self.icon().isNull() else 0))              # nothing beside it moves
        self.setStyleSheet("text-align: center;" if short else "")
        self.said.stop()
        self._show()

    def _write(self, text, short=""):
        self.setText(short if self.short else text)
        self.setAccessibleName(text)

    def _show(self):
        last = self.last
        self.setChecked(last.on)                                         # a click has changed it already
        if self.said.isActive():
            return
        seconds = last.memory.seconds
        if not last.on:
            self._write(tr("Remember my playing"))
            self.setToolTip(tr("Remember my playing") + ". " + tr("Keeps the last {n} minutes you played in memory, without pauses, so that a good idea is not lost. Nothing is "
                               "written to the disk until you save it. While it is on the pedal has a little less power for effects, as always "
                               "when it sends its sound to the computer.", n=takes.MINUTES))
            return
        if seconds:
            self._write(tr("Save {time}…", time=clock(seconds)), clock(seconds))
        else:
            self._write(tr("Just play…") if last.listening else tr("Waiting for the pedal"), "…")
        self.setToolTip(tr("Saves what you just played as a sound file (WAV)") if last.listening else last.studio.error)

    def _pressed(self):
        if not self.last.on:
            self.last.switch(True)
            return
        self._show()
        menu = QMenu(self)
        self.fill(menu)
        menu.exec(self.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4)))
        menu.deleteLater()

    def fill(self, menu: QMenu):
        seconds = self.last.memory.seconds
        if seconds:
            for s in CHOICES:
                if s < seconds:
                    menu.addAction(tr("Save the last {time}", time=clock(s)), lambda s=s: self.last.save(s, self.preset()))
            menu.addAction(tr("Save everything ({time})", time=clock(seconds)), lambda: self.last.save(None, self.preset()))
            menu.addSeparator()
        menu.addAction(tr("Open the folder"), self._folder).setEnabled(self.last.folder.is_dir())
        menu.addAction(tr("Stop and forget"), lambda: self.last.switch(False))

    def _folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.last.folder)))

    def _say(self, text, tip):
        self._write(text, "✓" if text == tr("Saved") else "!")
        self.setToolTip(text + "\n" + tip)
        self.said.start()
