"""Background jobs so the window stays responsive."""
from __future__ import annotations

import gc
import re
import threading

from PySide6.QtCore import QCoreApplication, QObject, QThreadPool, QTimer, Signal
from shiboken6 import isValid

from gp100mods.i18n import tr


def collect_garbage_here(app):
    """Python's cycle collector, but only in this, the main thread. By itself it runs in whichever thread allocates something, and may delete a
    Qt object there at the moment when the main thread hands that object an event: the program dies, once in a hundred starts."""
    if getattr(app, "garbage", None) is not None:
        return
    limits = gc.get_threshold()
    gc.disable()

    def look():
        full = [n for n, (count, most) in enumerate(zip(gc.get_count(), limits)) if count > most]
        if full:
            gc.collect(full[-1])
    app.garbage = QTimer(app)
    app.garbage.timeout.connect(look)
    app.garbage.start(200)


class Cancelled(Exception):
    """Raised inside a job's function, by its progress callback, once nobody wants the result any more."""


def error_text(exc: Exception) -> str:
    """What to show for an error. The errors this app and its libraries raise on purpose explain themselves; the text of any other
    one can be as short as "'x'", so it gets its type."""
    text = str(exc)
    return text if text and isinstance(exc, (OSError, ValueError, RuntimeError)) else f"{type(exc).__name__}: {text}".rstrip(": ")


def tr_foreign(text: str, templates=()) -> str:
    """The translation of a text from a program that only speaks English (the USB updater, the process that plays the sound).
    `templates`: its texts that have something of their own in them, like "Saved user data to {path}"."""
    for template in templates:
        found = re.fullmatch(re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>.+)", re.escape(template)), text, re.S)
        if found:
            return tr(template, **found.groupdict())
    return tr(text)


class _Signals(QObject):
    done = Signal(int, object)         # job id, result (whatever the job function returned)
    failed = Signal(int, str)
    progress = Signal(int, str, float)
    _arrived = Signal(str, tuple)      # from the job's thread

    def __init__(self, job):
        super().__init__(QCoreApplication.instance())
        self.job = job
        self._arrived.connect(self._deliver)

    def _deliver(self, signal, what):
        """In the main thread: the owner may have gone, or have cancelled, after the job sent this."""
        if self.job.wanted():
            getattr(self, signal).emit(self.job.job_id, *what)


class Job:
    """Runs fn(progress_callback) on the thread pool.

    Not a QRunnable: the pool deletes those from its own thread while Python may still hold them, which now and then freed one twice.
    The pool gets a plain function, and `signals` belongs to the application, so only the main thread ever deletes it, after
    everything it sent has arrived. A job may outlive its `owner`, the widget that wants the result: then nothing is reported."""

    def __init__(self, job_id, fn, owner):
        self.job_id, self.fn, self.owner = job_id, fn, owner
        self._cancelled = threading.Event()
        self.signals = _Signals(self)

    def start(self):
        QThreadPool.globalInstance().start(self.run)

    def cancel(self):
        """The result is not wanted any more: the job ends at its next progress report and says nothing."""
        self._cancelled.set()

    def wanted(self):
        return not self._cancelled.is_set() and isValid(self.owner)

    def _send(self, signal, *what):
        try:
            self.signals._arrived.emit(signal, what)
        except RuntimeError:                      # the application has ended meanwhile: there is nobody to tell
            if isValid(self.signals):
                raise

    def _progress(self, message, part):
        if self._cancelled.is_set():
            raise Cancelled
        self._send("progress", message, part)

    def run(self):
        try:
            if not self._cancelled.is_set():
                self._send("done", self.fn(self._progress))
        except Cancelled:
            pass
        except Exception as exc:                  # noqa: BLE001 - shown to the user
            self._send("failed", error_text(exc))
        finally:
            if isValid(self.signals):
                self.signals.deleteLater()
