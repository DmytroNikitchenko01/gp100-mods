"""Background jobs so the window stays responsive."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QRunnable, Signal, Slot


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


class Job(QRunnable):
    """Runs fn(progress_callback) on the thread pool."""

    def __init__(self, job_id, fn):
        super().__init__()
        self.job_id, self.fn = job_id, fn
        self.signals = _Signals()
        self._cancelled = threading.Event()

    def cancel(self):
        """The result is not wanted any more: the job ends at its next progress report and says nothing."""
        self._cancelled.set()

    def _progress(self, message, part):
        if self._cancelled.is_set():
            raise Cancelled
        self.signals.progress.emit(self.job_id, message, part)

    @Slot()
    def run(self):
        if self._cancelled.is_set():
            return
        try:
            self.signals.done.emit(self.job_id, self.fn(self._progress))
        except Cancelled:
            pass
        except Exception as exc:                  # noqa: BLE001 - shown to the user
            self.signals.failed.emit(self.job_id, error_text(exc))
