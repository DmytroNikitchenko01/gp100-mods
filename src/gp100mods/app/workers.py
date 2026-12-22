"""Background jobs so the window stays responsive."""
from __future__ import annotations

import threading

from PySide6.QtCore import QCoreApplication, QObject, QThreadPool, Signal
from shiboken6 import isValid


class Cancelled(Exception):
    """Raised inside a job's function, by its progress callback, once nobody wants the result any more."""


def error_text(exc: Exception) -> str:
    """What to show for an error. The errors this app and its libraries raise on purpose explain themselves; the text of any other
    one can be as short as "'x'", so it gets its type."""
    text = str(exc)
    return text if text and isinstance(exc, (OSError, ValueError, RuntimeError)) else f"{type(exc).__name__}: {text}".rstrip(": ")


class _Signals(QObject):
    done = Signal(int, object)         # job id, result (whatever the job function returned)
    failed = Signal(int, str)
    progress = Signal(int, str, float)


class Job:
    """Runs fn(progress_callback) on the thread pool.

    Not a QRunnable: the pool deletes those from its own thread while Python may still hold them, which now and then freed one twice.
    The pool gets a plain function, and `signals` belongs to the application, so only the main thread ever deletes it, after
    everything it sent has arrived. A job may outlive the window that started it."""

    def __init__(self, job_id, fn):
        self.job_id, self.fn = job_id, fn
        self.signals = _Signals(QCoreApplication.instance())
        self._cancelled = threading.Event()

    def start(self):
        QThreadPool.globalInstance().start(self.run)

    def cancel(self):
        """The result is not wanted any more: the job ends at its next progress report and says nothing."""
        self._cancelled.set()

    def _send(self, signal, *what):
        try:
            getattr(self.signals, signal).emit(self.job_id, *what)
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
