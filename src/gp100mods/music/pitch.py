"""Hearing single notes as they are played: the pitch of a short piece of sound, and a tracker that turns a stream into notes.

The pitch comes from the normalized square difference (McLeod): it also tells how periodic the sound is, which is the confidence. A chord or
noise has a low one and is reported as "not a single note", not as a wrong note."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from statistics import median

import numpy as np

RATE = 44100
HOP = 512                       # one look at the sound every 11.6 ms
LOWEST, HIGHEST = 38.0, 1500.0  # Hz: below the low E of an eight-string in drop tuning, above the 24th fret
WINDOW = 2048                   # what is compared with itself (46 ms), besides the longest period
QUICK, QUICK_LOWEST = 600, 180.0  # the quick look (20 to 25 ms): the same for notes from F#3 on, for a string that moves fast
CLEAR = 0.86                    # from this clarity on it is a single note
SILENCE_DB = -62.0


def midi_of(hz: float) -> float:
    return 69 + 12 * np.log2(hz / 440.0)


@lru_cache(maxsize=None)
def fft_size(least: int) -> int:
    """The next even length that the FFT is quick with: only 2, 3 and 5 in it."""
    n = least + least % 2
    while True:
        rest = n
        for p in (2, 3, 5):
            while rest % p == 0:
                rest //= p
        if rest == 1:
            return n
        n += 2


def pitch(x: np.ndarray, rate: int = RATE, lowest: float = LOWEST, highest: float = HIGHEST, window: int = WINDOW) -> tuple[float, float]:
    """(Hz, clarity 0 to 1) of the end of `x`; (0, clarity) when there is no pitch."""
    longest = int(rate / lowest) + 2
    x = np.asarray(x[-(window + longest):], np.float64)
    if len(x) < longest * 2:
        return 0.0, 0.0
    x = x - x.mean()
    n = len(x)
    size = fft_size(n + longest - 1)                           # what wraps around falls on lags that nobody looks at
    spectrum = np.fft.rfft(x, size)
    r = np.fft.irfft(spectrum.real ** 2 + spectrum.imag ** 2, size)[:longest]
    total = np.concatenate(([0.0], np.cumsum(x * x)))
    lags = np.arange(longest)
    m = total[n - lags] + total[n] - total[lags]
    if m[0] < 1e-9:
        return 0.0, 0.0
    nsdf = 2 * r / np.maximum(m, 1e-12)
    start = int(np.argmax(nsdf < 0))                           # behind the first zero: the peak at lag 0 is no period
    if start == 0 and nsdf[0] >= 0 and not (nsdf < 0).any():
        return 0.0, 0.0
    start = max(start, int(rate / highest))
    inner = nsdf[start:-1]
    peaks = start + 1 + np.flatnonzero((inner[1:-1] > inner[:-2]) & (inner[1:-1] >= inner[2:]) & (inner[1:-1] > 0))
    if not len(peaks):
        return 0.0, 0.0
    best = nsdf[peaks].max()
    k = int(peaks[np.argmax(nsdf[peaks] >= 0.93 * best)])      # the first of the highest ones: the others are its multiples
    a, b, c = nsdf[k - 1], nsdf[k], nsdf[k + 1]
    bend = a - 2 * b + c
    shift = 0.5 * (a - c) / bend if bend else 0.0
    return rate / (k + shift), float(min(1.0, b - 0.25 * (a - c) * shift))


@dataclass
class Heard:
    """What sounds now."""
    time: float
    level_db: float
    midi: float = 0.0           # with its fraction: 57.1 = A3 and 10 cents. 0 = no single note
    clarity: float = 0.0
    attack: bool = False        # a new note starts here
    quick: float = 0.0          # midi as well, from a shorter look: follows a fast bend, in which `midi` finds nothing. `midi` for low notes,
                                # and when nobody asked for the quick look

    @property
    def note(self) -> int:
        return round(self.midi)

    @property
    def cents(self) -> float:
        return (self.midi - self.note) * 100


@dataclass
class Tracker:
    """Feeds on blocks of sound of any length; returns a Heard for every hop. Keeps only what it needs of the past."""
    rate: int = RATE
    lowest: float = LOWEST
    _x: np.ndarray = field(default_factory=lambda: np.zeros(0, np.float32))
    _at: int = 0                                                # frames already looked at
    _band: np.ndarray | None = None
    _flux: list = field(default_factory=list)
    _since: int = 99                                            # hops since the last attack
    _recent: list = field(default_factory=list)
    _quick: float = 0.0                                         # what the last quick look found

    def feed(self, block: np.ndarray, time: float = 0.0, quick: bool = True) -> list[Heard]:
        """`time` = when the last frame of `block` was recorded. `quick`: somebody reads Heard.quick, which costs a second look."""
        self._x = np.concatenate((self._x, np.asarray(block, np.float32)))
        keep = WINDOW + int(self.rate / self.lowest) + 2
        out = []
        ends = range(HOP, len(self._x) - self._at + 1, HOP)
        for e in ends:
            end = self._at + e
            out.append(self._look(self._x[max(0, end - keep):end], time - (len(self._x) - end) / self.rate, quick))
        self._at += len(ends) * HOP
        drop = max(0, self._at - keep)
        self._x, self._at = self._x[drop:], self._at - drop
        return out

    def _look(self, x, time, quick) -> Heard:
        level = 10 * np.log10(float(np.mean(x[-HOP:] ** 2)) + 1e-12)
        heard = Heard(time, level)
        tail = x[-1024:]
        if len(tail) == 1024:
            bands = np.log1p(1000 * np.abs(np.fft.rfft(tail * _HANN))[4:372])
            if self._band is not None:
                flux = float(np.maximum(bands - self._band, 0).mean())
                usual = median(self._flux) if self._flux else flux
                self._since += 1
                if level > SILENCE_DB + 8 and flux > 0.22 + 1.9 * usual and self._since > 4:
                    heard.attack, self._since = True, 0
                self._flux = (self._flux + [flux])[-24:]
            self._band = bands
        if level > SILENCE_DB:
            hz, clarity = pitch(x, self.rate, self.lowest)
            heard.clarity = clarity
            if hz and clarity >= CLEAR:
                midi = midi_of(hz)
                self._recent = (self._recent + [midi])[-3:]
                if len(self._recent) >= 2 and abs(self._recent[-1] - self._recent[-2]) < 0.6:      # two looks agree: no slip at the attack
                    heard.midi = float(midi)
            else:
                self._recent = []
            if quick:
                heard.quick = self._look_quickly(x, heard.midi)
            else:
                heard.quick, self._quick = heard.midi, 0.0
        else:
            self._recent, self._quick = [], 0.0
        return heard

    def _look_quickly(self, x, slow) -> float:
        hz, clarity = pitch(x, self.rate, max(self.lowest, QUICK_LOWEST), window=QUICK)
        before, self._quick = self._quick, float(midi_of(hz)) if hz and clarity >= CLEAR else 0.0
        if self._quick and (not slow or abs(self._quick - slow) < 3):              # further away: an overtone of a low note
            return self._quick if abs(self._quick - before) < 1 else 0.0
        return slow


_HANN = np.hanning(1024).astype(np.float32)
