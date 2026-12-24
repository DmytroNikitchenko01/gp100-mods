"""Save a copy of the pedal's memory (pedal/memory_dump.py) to a .zip: a part of the Pedal settings page. Read only. Runs on the Editor's
connection (EditorPage.dump_memory)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QRadioButton, QVBoxLayout, QWidget

from gp100mods.i18n import tr
from gp100mods.pedal import memory_dump

from .widgets import app_settings

CHOICES = ((tr("Flash only"), tr("8 MB: firmware, sounds, presets, settings, user effects."), memory_dump.FLASH_ONLY),
           (tr("Flash and RAM"), tr("Also the working memory (40 MB in all). Slower."), memory_dump.EVERYTHING))


class MemoryPage(QWidget):
    READING = tr("Reading… The pedal keeps playing. Keep it connected and stay on this page.")

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(10)
        self.group = QButtonGroup(self)
        self.choices = []
        for i, (text, sub, names) in enumerate(CHOICES):
            card = QFrame()
            card.setObjectName("card")
            v = QVBoxLayout(card)
            v.setContentsMargins(14, 10, 14, 10)
            v.setSpacing(4)
            rb = QRadioButton(text)
            rb.setChecked(i == 0)
            self.group.addButton(rb)
            self.choices.append((rb, names))
            v.addWidget(rb)
            d = QLabel(sub)
            d.setProperty("role", "small")
            d.setContentsMargins(26, 0, 0, 0)
            v.addWidget(d)
            body.addWidget(card)
        row = QHBoxLayout()
        self.save_btn = QPushButton(tr("Save memory dump…"))
        self.save_btn.setProperty("primary", True)
        self.save_btn.clicked.connect(self.save)
        row.addWidget(self.save_btn)
        self.cancel_btn = QPushButton(tr("Cancel"))
        self.cancel_btn.clicked.connect(self.cancel)
        self.cancel_btn.hide()
        row.addWidget(self.cancel_btn)
        row.addStretch(1)
        body.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.bar.hide()
        body.addWidget(self.bar)
        self.note = QLabel(tr("The file is a .zip with one .bin per memory area."))
        self.note.setProperty("role", "small")
        self.note.setWordWrap(True)
        body.addWidget(self.note)
        self.path = None
        self.running = False
        self.connected = False
        editor.dumpProgress.connect(self._progress)
        editor.dumpFinished.connect(self._finished)

    def names(self):
        return next(names for rb, names in self.choices if rb.isChecked())

    def set_connected(self, ok: bool):
        self.connected = ok
        self._buttons()

    def _buttons(self):
        self.save_btn.setEnabled(self.connected and not self.running)
        self.cancel_btn.setVisible(self.running)
        for rb, _ in self.choices:
            rb.setEnabled(not self.running)

    def save(self):
        s = app_settings()
        start = Path(s.value("memory_dump_dir", str(Path.home()), type=str)) / f"OpenGP100-memory-{datetime.now():%Y-%m-%d}.zip"
        p, _ = QFileDialog.getSaveFileName(self, tr("Save memory dump"), str(start), tr("Memory dump (*.zip)"))
        if not p:
            return
        s.setValue("memory_dump_dir", str(Path(p).parent))
        self.path = Path(p)
        self.running = True
        self.bar.setValue(0)
        self.bar.show()
        self.note.setText(self.READING)
        self._buttons()
        self.editor.dump_memory(self.names())

    def cancel(self):
        if self.running:
            self.editor.cancel_dump()

    def _progress(self, _text, fraction):
        if self.running:
            self.bar.setValue(int(fraction * 1000))
            self.note.setText(f"{self.READING} {fraction:.0%}")

    def _finished(self, data: bytes, error: str):
        if not self.running:
            return
        self.running = False
        self._buttons()
        if data:
            try:
                self.path.write_bytes(data)
            except OSError as e:
                self.bar.hide()
                self.note.setText(tr("Could not save the file: {error}", error=e))
                return
            self.bar.setValue(1000)
            self.note.setText(tr("Saved {name}", name=self.path.name))
        else:
            self.bar.hide()
            self.note.setText(error or tr("Cancelled."))
