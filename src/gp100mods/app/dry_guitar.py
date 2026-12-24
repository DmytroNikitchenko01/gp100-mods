"""While a performance is marked the app wants the guitar as it is played, not what the effects make of it: distortion hides where a note
begins (a perfect performance through a high-gain chain was marked "missed" for two notes of five; dry, none). `DryGuitar` borrows one side of the
pedal's USB recording for that time, tells how far the Pitch Shifter moves the sound, and gives the side back."""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, Signal

from gp100mods.editor import model, protocol

from .editor_worker import NotReady, real_connector
from .widgets import app_settings

BORROWED = "practice/borrowed_side"           # in the app's settings while a side is dry only for us: a crash must not leave it so
PATIENCE_S = 2.5                              # the Editor lets go of the pedal a moment after its page was left
SETTLE_S = .65                                # the pedal stores a setting up to half a second later, and is silent for that moment


def give_back(client):
    """If a side is still borrowed (the app crashed, the cable came out), let it record the effects again."""
    name = app_settings().value(BORROWED, "", str)
    if name:
        if name in protocol.SETTINGS:
            client.set_setting(name, protocol.EFFECT)
        app_settings().remove(BORROWED)


def dry_side(settings: dict) -> int | None:
    """Which recorded channel is the guitar without effects: 0 left, 1 right, None = neither."""
    for side, name in enumerate(("usb_left", "usb_right")):
        if settings.get(name) == protocol.DRY:
            return side
    return None


def pitch_shift(patch) -> int:
    """Semitones between the string and what is heard, for a Pitch Shifter without its dry sound. With several voices, the loudest."""
    moved = 0
    for b in patch.blocks:
        if not b.enabled or b.effect is None or b.effect.name != "Pitch Shifter":
            continue
        v = {p.name: b.value(p) for p in b.effect.params}
        voices = [(v[f"{x}-Vol"], v[f"{x}-Pitch"]) for x in "LH"]
        volume, pitch = max(voices, key=lambda x: x[0])
        if volume > v["Dry"]:
            moved += round(pitch)
    return moved


class DryGuitar(QObject):
    ready = Signal(int, object, int)          # number of the request, the dry side (0 left, 1 right, None = effects on both), pitch_shift

    def __init__(self, studio, connector=real_connector):
        super().__init__(studio)
        self.studio, self.connector = studio, connector
        self.thread, self.done, self.number, self.before = None, None, 0, None      # before: the last thread, perhaps still giving back
        self.ready.connect(self._ready)
        self.then = None

    def borrow(self, then):
        """`then(side, shift)` is called in the window's thread, after a moment, also if there is no pedal."""
        self.release()
        self.number, self.then, self.done = self.number + 1, then, threading.Event()
        self.thread = threading.Thread(target=self._run, args=(self.number, self.done, self.before), daemon=True)
        self.thread.start()

    def release(self, wait: float = 0):
        self.then = None
        thread, self.thread = self.thread, None
        if thread is not None:
            self.before = thread
            self.done.set()
            self.studio.set_dry(None)
            if wait:
                thread.join(wait)

    def _ready(self, number, side, shift):
        if number == self.number and self.then:
            then, self.then = self.then, None
            self.studio.set_dry(side)
            then(side, shift)

    def _run(self, number, done, before):
        if before is not None:
            before.join()                                     # else it would give back the side that is borrowed here
        client = close = None
        side, shift = None, 0
        try:
            until = time.monotonic() + PATIENCE_S
            while client is None and not done.is_set():
                try:
                    client, close = self.connector()
                except NotReady:
                    if time.monotonic() > until:
                        break
                    done.wait(.25)
            if client is not None and not done.is_set():
                version = client.hello()["protocol"]
                give_back(client)
                settings = client.settings()
                try:
                    shift = pitch_shift(model.parse_record(client.read_patch()))
                except ValueError:
                    pass
                side = dry_side(settings)
                if side is None and version >= protocol.SETTINGS_PROTOCOL:
                    app_settings().setValue(BORROWED, "usb_left")
                    client.set_setting("usb_left", protocol.DRY)
                    side = 0
                    done.wait(SETTLE_S)
        except (ConnectionError, OSError, TimeoutError, RuntimeError, protocol.PedalError):
            side = 0 if app_settings().value(BORROWED, "", str) else side
        try:
            self.ready.emit(number, side, shift)
            done.wait()
            if client is not None:
                give_back(client)
        except (ConnectionError, OSError, TimeoutError, RuntimeError, protocol.PedalError):
            pass                                              # it stays noted: the next connection gives it back
        finally:
            if close:
                close()
