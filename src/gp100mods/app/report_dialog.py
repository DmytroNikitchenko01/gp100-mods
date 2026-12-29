""""Report a problem" (left bar, and the message after an error): what the player writes, the app's error log and a dump of the pedal's memory in one .zip,
ready to drag into a GitHub issue. Nothing is sent by the app itself."""
from __future__ import annotations

import io
import platform
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit, QPlainTextEdit, QProgressBar, QVBoxLayout

from gp100mods import __version__, i18n
from gp100mods.i18n import tr
from gp100mods.pedal import memory_dump
from gp100mods.update_check import REPOSITORY

from . import errors
from .learn_widgets import button
from .widgets import app_settings, label, option

REPORT = "report"                      # in EditorPage._wanted_by
FOLDER = "report_dir"                  # setting
MAX_URL = 1900                         # Windows cuts longer addresses


def without_home(text: str) -> str:
    """The report becomes public: the home folder (it holds the user's name) turns into ~."""
    home = str(Path.home())
    if len(home) < 4:
        return text
    for form in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        text = re.sub(re.escape(form), "~", text, flags=re.IGNORECASE)
    return text


def issue_text(what: str, facts: list) -> str:
    return f"{what.strip()}\n\n---\n" + "\n".join(f"- {f}" for f in facts) + "\n"


def issue_url(title: str, body: str) -> str:
    return f"https://github.com/{REPOSITORY}/issues/new?title={quote(title)}&body={quote(body)}"


def make_zip(text: str, log: str, dump: bytes = b"") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("report.md", text)
        z.writestr("errors.log", without_home(log) or "No errors were logged.\n")
        if dump:
            z.writestr("pedal-memory.zip", dump)
    return buf.getvalue()


class ReportDialog(QDialog):
    READING = tr("Reading the pedal…")

    def __init__(self, editor, parent=None, title=""):
        super().__init__(parent)
        self.editor, self.path, self.info, self.running = editor, None, None, False
        self.setWindowTitle(tr("Report a problem"))
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)
        lay.addWidget(label(tr("What is wrong, in a few words"), role="strong"))
        self.title = QLineEdit(title)
        self.title.textChanged.connect(self._buttons)
        lay.addWidget(self.title)
        lay.addWidget(label(tr("What did you do, what happened, and what should have happened?"), role="strong"))
        self.what = QPlainTextEdit()
        self.what.setTabChangesFocus(True)
        self.what.setMinimumHeight(150)
        lay.addWidget(self.what)
        self.memory = QCheckBox(tr("Add a memory dump of the pedal"))
        self.memory.setChecked(True)
        lay.addLayout(option(self.memory, tr("Your presets and settings, so that the problem can be tried out.")))
        self.pedal = label("", role="small")
        lay.addWidget(self.pedal)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.bar.hide()
        lay.addWidget(self.bar)
        self.note = label(tr("The app's error log is added too."),
                          role="small")
        lay.addWidget(self.note)
        row = QHBoxLayout()
        self.make = button(tr("Save report…"), self._start, primary=True)
        self.github = button(tr("Open GitHub"), self._github, primary=True)
        self.folder = button(tr("Open the folder"), self._folder)
        self.close_btn = button(tr("Close"), self.reject)
        for b in (self.make, self.github, self.folder):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.close_btn)
        for b in (self.make, self.github, self.folder, self.close_btn):
            b.setAutoDefault(False)
        self.github.hide()
        self.folder.hide()
        lay.addLayout(row)
        editor.pedalState.connect(self._pedal)
        editor.dumpProgress.connect(self._progress)
        editor.dumpFinished.connect(self._dumped)
        editor.worker.diagnosticsLoaded.connect(self._diagnostics)
        self.finished.connect(self._leave)
        editor.want_connection(REPORT, True)
        self._pedal()

    def _leave(self, *_):
        if self.running:
            self.running = False
            self.editor.cancel_dump()
        self.editor.pedalState.disconnect(self._pedal)
        self.editor.dumpProgress.disconnect(self._progress)
        self.editor.dumpFinished.disconnect(self._dumped)
        self.editor.worker.diagnosticsLoaded.disconnect(self._diagnostics)
        self.editor.want_connection(REPORT, False)

    def _pedal(self, *_):
        self.pedal.setText(tr("The pedal is connected.") if self.editor.connected_ok else
                           tr("The pedal is not connected."))
        self._buttons()

    def _diagnostics(self, info):
        self.info = info or self.info

    def _buttons(self, *_):
        self.make.setEnabled(bool(self.title.text().strip()) and not self.running)
        self.memory.setEnabled(self.editor.connected_ok and not self.running)
        for w in (self.title, self.what):
            w.setReadOnly(self.running)

    def _facts(self):
        facts = [f"App {__version__} ({'packaged' if getattr(sys, 'frozen', False) else 'from source'}, {i18n.language()})",
                 f"{platform.platform()}, Python {platform.python_version()}"]
        if self.editor.connected_ok:
            facts.append(f"Pedal: OpenGP100, editing protocol {self.editor.protocol}")
            if self.info:
                facts.append("Pedal load: " + ", ".join(f"{k}={v}" for k, v in self.info.items()))
        else:
            facts.append("Pedal: not connected")
        return facts

    def _start(self):
        start = Path(app_settings().value(FOLDER, str(Path.home()), str)) / f"OpenGP100-report-{datetime.now():%Y-%m-%d-%H%M}.zip"
        p, _ = QFileDialog.getSaveFileName(self, tr("Save report"), str(start), tr("Report (*.zip)"))
        if not p:
            return
        self.path = Path(p)
        app_settings().setValue(FOLDER, str(self.path.parent))
        self.facts = self._facts()
        if self.memory.isChecked() and self.editor.connected_ok and not self.editor.dumping:
            self.running = True
            self._buttons()
            self.bar.setValue(0)
            self.bar.show()
            self.note.setText(self.READING)
            self.editor.dump_memory(memory_dump.FLASH_ONLY)
        else:
            self._write(b"")

    def _progress(self, _text, fraction):
        if self.running:
            self.bar.setValue(int(fraction * 1000))
            self.note.setText(f"{self.READING} {fraction:.0%}")

    def _dumped(self, data, error):
        if not self.running:
            return
        self.running = False
        if not data:
            self.facts.append(f"The pedal's memory could not be read: {error or 'no answer'}")
        self._write(bytes(data))

    def _write(self, dump):
        self.bar.hide()
        self._buttons()
        try:
            log = errors.log_file().read_text(encoding="utf-8", errors="replace")
        except OSError:
            log = ""
        self.text = without_home(issue_text(self.what.toPlainText(), self.facts))
        try:
            self.path.write_bytes(make_zip(f"# {self.title.text().strip()}\n\n{self.text}", log, dump))
        except OSError as e:
            self.note.setText(tr("Could not save the file: {error}", error=e))
            return
        saved = tr("Saved {name}", name=self.path.name)
        if self.memory.isChecked() and not dump:
            saved += " " + tr("(without the memory dump)")
        self.note.setText(saved + ". " + tr("Now open GitHub, drag the file into the text there and press Create. You need a GitHub account."))
        self.make.hide()
        self.github.show()
        self.folder.show()
        for w in (self.title, self.what):
            w.setReadOnly(True)
        self.memory.setEnabled(False)

    def _github(self):
        title = without_home(self.title.text().strip())
        hint = "(Drag the report .zip here)\n"
        url = issue_url(title, f"{self.text}\n{hint}")
        if len(url) > MAX_URL:
            QApplication.clipboard().setText(f"{self.text}\n{hint}")
            url = issue_url(title[:60], "(Paste the text here, then drag the report .zip here)")
            self.note.setText(tr("Your text is too long for the link, so it was copied: paste it on GitHub, then drag {name} there.", name=self.path.name))
        QDesktopServices.openUrl(QUrl.fromEncoded(url.encode("ascii")))

    def _folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.path.parent)))
