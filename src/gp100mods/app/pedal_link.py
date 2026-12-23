"""One connection to the pedal for pages that only need a few commands: opened while such a page is visible, closed when it hides, so the
Editor and an update always find the port free. Everything runs in one thread of its own, in the order it was asked for."""
from __future__ import annotations

import queue
import threading

from PySide6.QtCore import QObject, Signal

from gp100mods.editor import protocol
from gp100mods.i18n import tr

from .editor_worker import NotReady, real_connector

RETRY_S = 1.5


class PedalLink(QObject):
    loaded = Signal(object, bool)          # settings (dict), True = this firmware can change them
    failed = Signal(str)                   # not connected, or the pedal refused: text for the user

    def __init__(self, connector=real_connector, parent=None):
        super().__init__(parent)
        self.connector, self.thread = connector, None
        self._jobs = queue.Queue()

    def open(self):
        if self.thread is None:
            self._jobs = queue.Queue()
            self.thread = threading.Thread(target=self._run, args=(self._jobs,), daemon=True)
            self.thread.start()

    def close(self, wait: float = 3.0):
        """What was asked for before is still done."""
        thread, self.thread = self.thread, None
        if thread is not None:
            self._jobs.put(None)
            thread.join(wait)

    def set(self, **values):
        """Change settings (protocol.SETTINGS); `loaded` tells what the pedal has then."""
        self._jobs.put(values)

    def _run(self, jobs):
        client = close = None
        try:
            while True:
                if client is None:
                    try:
                        client, close = self.connector()
                        can = client.hello()["protocol"] >= protocol.SETTINGS_PROTOCOL
                        from .dry_guitar import give_back
                        give_back(client)
                        self.loaded.emit(client.settings(), can)
                    except (ConnectionError, OSError, TimeoutError, RuntimeError, protocol.PedalError) as e:
                        if close:
                            close()
                        client = close = None
                        self.failed.emit(str(e) if isinstance(e, ConnectionError) else NotReady(tr("The pedal does not answer.")).args[0])
                        try:
                            if jobs.get(timeout=RETRY_S) is None:
                                return
                        except queue.Empty:
                            pass
                        continue
                values = jobs.get()
                if values is None:
                    return
                while not jobs.empty() and jobs.queue[0] is not None:        # a slider being moved: only the newest values matter
                    values = {**values, **jobs.get()}
                try:
                    for name, value in values.items():
                        client.set_setting(name, value)
                    self.loaded.emit(client.settings(), can)
                except protocol.PedalError as e:
                    self.failed.emit(tr("The pedal said: {error}.", error=e))
                except (OSError, TimeoutError, RuntimeError):
                    close()
                    client = close = None
        except RuntimeError:                                                  # the window is gone
            pass
        finally:
            if close:
                close()


def dry_side(settings: dict) -> int | None:
    """Which recorded channel is the guitar without effects: 0 left, 1 right, None = neither."""
    for side, name in enumerate(("usb_left", "usb_right")):
        if settings.get(name) == protocol.DRY:
            return side
    return None
