"""How loud the sound is at every pitch, for the picture under the signal chain (app/spectrum_card.py). No Qt.

Bands of a 24th of an octave (half a fret), each with the whole power inside it: noise that sounds even (pink) is a level line. The hints use sixths. 0 dB = the loudest square wave
the pedal can send. Two views: `now` follows the fingers, `average` the sound of the last seconds; silence changes neither."""
from __future__ import annotations

import threading

import numpy as np

RATE = 44100
PARTS = ((16384, 350.0), (8192, 2500.0), (4096, 1e9))    # samples for the bands up to this frequency: long to tell low notes apart, short to be quick
SIZE = PARTS[0][0]
LOW, HIGH, PER_OCTAVE, FINE = 40.0, 16000.0, 24, 4      # FINE: bands in a sixth of an octave
BANDS = int(np.ceil(np.log2(HIGH / LOW) * PER_OCTAVE / FINE)) * FINE
CENTRES = LOW * 2 ** ((np.arange(BANDS) + .5) / PER_OCTAVE)
SIXTHS = LOW * 2 ** ((np.arange(BANDS // FINE) + .5) * FINE / PER_OCTAVE)
SILENT, FLOOR = -65.0, -120.0                    # below SILENT (dB) nobody plays
NOW, AVERAGE, ENOUGH = .12, 5.0, 5.0             # seconds: how slowly the two views move; how much playing an average needs
STANDS_OUT = 6.0                                 # dB over its surroundings
ZONES = (("rumble", LOW, 90), ("low", 90, 220), ("mud", 220, 500), ("middle", 500, 1200), ("bite", 1200, 3500), ("harsh", 3500, 7000), ("fizz", 7000, HIGH))


def _plan():
    edges, first = LOW * 2 ** (np.arange(BANDS + 1) / PER_OCTAVE), 0
    for size, until in PARTS:
        last = int(np.searchsorted(CENTRES, until))
        window = np.hanning(size)
        yield size, window, 2 / (size * (window ** 2).sum()), edges[first:last + 1] / (RATE / size) + .5      # all bins together: the mean square
        first = last


_PLAN = tuple(_plan())


def decibels(power):
    return 10 * np.log10(np.maximum(power, 1e-12))


def bands(x: np.ndarray) -> np.ndarray:
    """The power in every band of SIZE samples."""
    out = []
    for size, window, scale, edges in _PLAN:
        total = np.concatenate(([0], np.cumsum(np.abs(np.fft.rfft(x[-size:] * window)) ** 2 * scale)))
        out.append(np.diff(np.interp(edges, np.arange(len(total)), total)))          # the lowest bands are narrower than a bin: a part of it
    return np.concatenate(out)


def sixths(power: np.ndarray) -> np.ndarray:
    return power.reshape(-1, FINE).sum(axis=1)


class Spectrum:
    """`feed` in the recording thread, `look` in the window's."""

    def __init__(self):
        self._lock, self._ring, self._new = threading.Lock(), np.zeros((SIZE, 2), np.float32), 0
        self._top = 0.0
        self.side = "both"                       # or "left", "right": where the effects are
        self.reset()

    def reset(self):
        """Another sound begins: a new average."""
        self.now, self._sum, self.played, self.peak = np.zeros(BANDS), np.zeros(BANDS), 0.0, 0.0

    def feed(self, block: np.ndarray):
        x = block[-SIZE:]
        with self._lock:
            self._ring = np.concatenate((self._ring[len(x):], x))
            self._new += len(block)
            self._top = max(self._top, float(np.abs(block).max(initial=0)))

    def look(self) -> bool:
        """Takes in what came since the last look. False = nothing new to show."""
        with self._lock:
            ring, new, top, self._new, self._top = self._ring, self._new, self._top, 0, 0.0
        if not new:
            return False
        seconds = min(new, SIZE) / RATE
        self.peak = max(top, self.peak * .1 ** (seconds / 1.5))
        sides = {"left": (0,), "right": (1,)}.get(self.side, (0, 1))
        power = sum(bands(ring[:, s]) for s in sides) / len(sides)
        self.now += (power - self.now) * (1 - np.exp(-seconds / NOW))
        if decibels(power.sum()) > SILENT:
            self.played += seconds
            self._sum += (power - self._sum) * max(1 - np.exp(-seconds / AVERAGE), seconds / self.played)     # the first seconds count alike
        return True

    @property
    def average(self) -> np.ndarray | None:
        return self._sum.copy() if self.played > .3 else None

    @property
    def settled(self) -> bool:
        return self.played >= ENOUGH


def smooth(power: np.ndarray) -> np.ndarray:
    """The mean over a third of an octave around every band: the shape without the single notes."""
    n = 2 * FINE + 1
    return np.convolve(power, np.ones(n), "same") / np.convolve(np.ones(len(power)), np.ones(n), "same")


def zone_powers(power: np.ndarray) -> np.ndarray:
    return np.array([power[(CENTRES >= a) & (CENTRES < b)].sum() for _, a, b in ZONES])


def zone_of(frequency: float) -> int:
    return next((i for i, (_, _, b) in enumerate(ZONES) if frequency < b), len(ZONES) - 1)


def compare(power: np.ndarray, other: np.ndarray) -> tuple:
    """(how much louder than `other`, for every zone how much more of it there is at the same loudness), in dB."""
    louder = float(decibels(power.sum()) - decibels(other.sum()))
    return louder, decibels(zone_powers(power)) - decibels(zone_powers(other)) - louder


def stands_out(power: np.ndarray) -> tuple | None:
    """(frequency, dB) of the third of an octave that is a peak against the octave below and the one above, if it matters. Against both: where a
    cabinet ends, everything is louder than what comes after."""
    power = sixths(power)
    third = decibels(np.convolve(power, np.ones(2), "valid"))            # third octaves, one starting at every band
    best = None
    for i, level in enumerate(third):
        sides = [third[max(0, i - 7):max(0, i - 2)], third[i + 3:i + 8]]
        above = level - max(float(np.mean(s)) for s in sides if len(s))
        if level > third.max() - 20 and above >= STANDS_OUT and (best is None or above > best[1]):
            best = float((SIXTHS * power)[i:i + 2].sum() / power[i:i + 2].sum()), above
    return best
