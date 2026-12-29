"""Sounds the app makes itself: a plucked string (Karplus-Strong), metronome clicks, and a whole exercise as one piece of audio."""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from .theory import frequency

RATE = 44100


@lru_cache(maxsize=256)
def _string(midi: float, seconds: float, seed: int = 1) -> np.ndarray:
    """One plucked string. The delay line is worked on a whole period at a time, which is what makes it fast enough in Python."""
    period = RATE / frequency(midi)
    whole = int(period - 0.5)
    part = period - 0.5 - whole                                 # the rest of the period: an interpolation between two samples
    n = int(RATE * seconds)
    rng = np.random.default_rng(seed)
    burst = rng.uniform(-1, 1, whole + 2)
    burst = np.convolve(np.concatenate((burst, burst)), np.ones(5) / 5, "same")[:whole + 2]                 # a softer pick
    pick = max(1, int(whole * .18))
    burst = burst - np.roll(burst, pick)                       # picked near the bridge: some overtones are missing
    y = np.zeros(n + whole + 2)
    y[:whole + 2] = burst - burst.mean()
    loss = 0.5 ** (period / RATE / (1.6 * 2 ** ((52 - midi) / 24)))        # low strings ring longer
    a, b, c = (1 - part) * .5, .5, part * .5
    at = whole + 2
    while at < len(y):
        k = min(whole, len(y) - at)
        i = np.arange(at, at + k) - whole
        y[at:at + k] = loss * (a * y[i] + b * y[i - 1] + c * y[i - 2])
        at += k
    y = y[:n] / (np.abs(y).max() + 1e-9)
    fade = min(n, int(.03 * RATE))
    y[-fade:] *= np.linspace(1, 0, fade)
    y.flags.writeable = False
    return y


def pluck(midi: float, seconds: float = 1.5, velocity: float = 1.0, seed: int = 1) -> np.ndarray:
    return (_string(round(float(midi), 3), round(seconds, 2), seed) * velocity).astype(np.float32)


@lru_cache(maxsize=4)
def click(accent: bool) -> np.ndarray:
    n = int(.045 * RATE)
    t = np.arange(n) / RATE
    x = np.sin(2 * np.pi * (1760 if accent else 1175) * t) * np.exp(-t * 95) * (1.0 if accent else .7)
    x[-200:] *= np.linspace(1, 0, 200)                          # it ended at 1 % of its loudness, a tick of its own
    return x.astype(np.float32)


ACCENT, BEAT, PART = range(3)


@lru_cache(maxsize=3)
def loud_click(kind: int) -> np.ndarray:
    """To be heard over a distorted guitar: as high as the sound goes, and with overtones above it."""
    t = np.arange(int(.045 * RATE)) / RATE
    x = np.tanh(3 * np.sin(2 * np.pi * (2637 if kind == ACCENT else 1760) * t)) * np.exp(-t * 70)
    x[-200:] *= np.linspace(1, 0, 200)
    return (x / np.abs(x).max() * (1.0, .8, .35)[kind]).astype(np.float32)


def mix(events, seconds: float) -> np.ndarray:
    """events: (time, samples, gain)."""
    out = np.zeros(int(seconds * RATE) + 1, np.float32)
    for time, x, gain in events:
        at = int(time * RATE)
        if 0 <= at < len(out):
            part = x[:len(out) - at]
            out[at:at + len(part)] += part * gain
    return out


def strum(pitches, seconds: float = 2.0, spread: float = .018) -> np.ndarray:
    pitches = list(pitches)
    y = mix([(i * spread, pluck(p, seconds, seed=i + 1), .8 / max(1, len(pitches)) ** .6) for i, p in enumerate(pitches)], seconds + .2)
    return y


def metronome(beats: int, bpm: float, per_bar: int = 4, start: float = 0.0, gain: float = .5) -> list:
    return [(start + i * 60 / bpm, click(i % per_bar == 0), gain) for i in range(beats)]
