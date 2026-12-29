"""Errors nobody caught: write them to a file and tell the user, instead of doing nothing. The packaged app has no console."""
from __future__ import annotations

import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox

from gp100mods import __version__, valeton
from gp100mods.i18n import tr

MAX_LOG_BYTES = 256 * 1024


def log_file() -> Path:
    return valeton.user_data_dir() / "errors.log"


class ErrorReporter(QObject):
    """install() makes this the place where uncaught errors go, from every thread."""
    _caught = Signal(str)

    def __init__(self, path: Path | None = None):
        super().__init__()
        self.path = path or log_file()
        self.report_problem = None                # opens the report window with this title (the main window sets it)
        self._open = False
        self._shown = set()                       # the same error can come back with every timer tick: one message is enough
        self._caught.connect(self._show)

    def install(self):
        sys.excepthook = self.report
        threading.excepthook = lambda a: self.report(a.exc_type, a.exc_value, a.exc_traceback)

    @staticmethod
    def remove():
        sys.excepthook, threading.excepthook = sys.__excepthook__, threading.__excepthook__

    def report(self, kind, value, trace):
        if issubclass(kind, KeyboardInterrupt):
            sys.__excepthook__(kind, value, trace)
            return
        text = "".join(traceback.format_exception(kind, value, trace))
        if sys.stderr is not None:                # None in a packaged Windows app
            sys.stderr.write(text)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            mode = "w" if self.path.exists() and self.path.stat().st_size > MAX_LOG_BYTES else "a"
            with open(self.path, mode, encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  version {__version__}\n{text}\n")
        except OSError:
            pass
        self._caught.emit(text)                   # the message box belongs to the window's thread

    def _show(self, text):
        if self._open or text in self._shown:
            return
        self._open = True
        self._shown.add(text)
        try:
            box = QMessageBox(QMessageBox.Warning, tr("Something went wrong"),
                              tr("The last action did not work. If it happens again, please report it."),
                              QMessageBox.Close, QApplication.activeWindow())
            copy = box.addButton(tr("Copy details"), QMessageBox.ActionRole)
            report = box.addButton(tr("Report…"), QMessageBox.ActionRole) if self.report_problem else None
            box.setDetailedText(tr("Version {version}", version=__version__) + f"\n{text}\n" + tr("Log file: {path}", path=self.path))
            box.exec()
            if box.clickedButton() is copy:
                QApplication.clipboard().setText(box.detailedText())
            elif report is not None and box.clickedButton() is report:
                from .report_dialog import without_home             # it imports this module
                title = without_home(text.strip().splitlines()[-1])[:120]
                app = QApplication.instance()
                QTimer.singleShot(0, app, lambda: self.report_problem(title))
        finally:
            self._open = False
