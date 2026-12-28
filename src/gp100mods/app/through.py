"""Plays a sound to the pedal, whose effects get it instead of the guitar (protocol.SET_INPUT), and records what comes back."""
from __future__ import annotations

import threading

import numpy as np

from gp100mods.i18n import tr
from gp100mods.music import audio, riff
from gp100mods.music.audio import RATE

from .workers import Cancelled

LATE_S = .35                                       # the way to the pedal and back: buffers of the system and of the player
STUCK_S = 5
TRY_S = 1.0
TRY_PEAK = .4


class NoSound(RuntimeError):
    """The sound did not get to the pedal, or did not come back."""


class Through:
    """`open` and `close` belong to the window's thread, `play` to a thread that may wait."""

    def __init__(self, studio):
        self.studio, self.player, self.error = studio, None, ""
        self.cancelled = threading.Event()
        self._blocks, self._keep = [], False

    def open(self):
        to = audio.pedal_device()
        if to is None:
            raise NoSound(tr("This computer does not see the pedal's sound card. Check the USB cable."))
        self.studio.listen(self, whole=self._take, pitch=False)
        self.player = self.studio.player_class(failed=self._failed, to=to)
        self.player.start()
        self._feeding(True)

    def _feeding(self, on: bool):
        if self.studio.computer is not None:
            self.studio.computer.set_feeding(on)

    def close(self):
        self.cancelled.set()
        self._feeding(False)
        self.studio.release(self)
        self._silence()

    def _silence(self):
        """Not only told to stop: once the pedal's effects have the guitar again, the rest of the sound would be heard without them."""
        if self.player is not None:
            self.player.stop()
            audio.settle()

    def _failed(self, text):
        self.error = text

    def _take(self, block):
        if self._keep:
            self._blocks.append(block.copy())

    def play(self, sound, gain: float = 1.0) -> np.ndarray:
        """Both recorded sides, from a moment before the sound arrives until a moment after it."""
        self._blocks, self._keep, written = [], True, threading.Event()
        try:
            self.player.add(np.asarray(sound) * gain, done=written.set)
            self._wait(written, len(sound) / RATE + STUCK_S)
            if self.cancelled.wait(LATE_S):
                raise Cancelled
        except (Cancelled, NoSound):
            self._silence()
            raise
        finally:
            self._keep = False
        if not self._blocks:
            raise NoSound(self.error or self.studio.error or tr("No sound came back from the pedal."))
        return np.concatenate(self._blocks)

    def _wait(self, event, seconds):
        for _ in range(int(seconds / .05)):
            if event.wait(.05):
                return
            if self.cancelled.is_set():
                raise Cancelled
            if self.error:
                break
        raise NoSound(self.error or tr("The sound did not get to the pedal."))

    def find_gain(self, sound, side: int, like: float = 1.0) -> float:
        """How loud `sound` must be played so that the effects get it as loud as it was recorded: the volume of the system, of the pedal's
        USB settings and of its recording are all in it. Needs a side that records without effects."""
        part = riff.busiest(sound, TRY_S)
        soft = min(1.0, TRY_PEAK / max(1e-6, float(np.abs(part).max())))
        gain = riff.gain_for(part * soft, self.play(part, soft)[:, side], like)
        if gain is None:
            raise NoSound(tr("The sound does not arrive in the pedal. Is the pedal muted in this computer's sound settings?"))
        return gain
