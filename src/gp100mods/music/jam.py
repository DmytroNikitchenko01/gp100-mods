"""Chords to improvise over: progressions that fit a scale, and the sound of one bar of a strummed chord. The bars follow each other without a
gap, so a loop never has to be computed as a whole and may change from one bar to the next."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import synth
from .theory import CHORDS, SCALES, pitch_class, triads_in

RATE = synth.RATE
BEATS = 4                                                         # in a bar
BLUES = (1, 1, 1, 1, 4, 4, 1, 1, 5, 4, 1, 5)                      # twelve bars, whatever "bars per chord" says
PROGRESSIONS = ((1, 6, 4, 5), (1, 5, 6, 4), (1, 4, 5, 1), (1, 6, 3, 7), (1, 7, 6, 7), (2, 5, 1, 1), (1, 4, 1, 4),
                (1, 2, 1, 2),                                     # what makes a mode sound like itself: Lydian C D, Phrygian Em F
                BLUES, (1,))
PARENTS = {"minor_pentatonic": "minor", "blues": "minor", "major_pentatonic": "major", "major_blues": "major"}      # whose chords they are played over
STRUMS = ((0, 1.0, False), (1, .7, False), (2, .85, False), (2.5, .5, True), (3, .75, False))                       # (beat, loudness, upwards)
RINGS = 1.6                                                       # seconds a string is computed for: longer than a beat at 40 BPM
LEVEL, CLICK = .8, .4


@dataclass(frozen=True)
class Chord:
    """A major or minor triad."""
    root: str
    minor: bool

    @property
    def name(self) -> str:
        return self.root + ("m" if self.minor else "")

    @property
    def classes(self) -> frozenset:
        return frozenset(CHORDS["min" if self.minor else "maj"].by_pitch(self.root))

    @property
    def pitches(self) -> tuple:
        """Root, fifth and octave between E2 and D#4, the third and the fifth above: open enough to stay clear below a solo."""
        low = 40 + (pitch_class(self.root) - 40) % 12
        return low, low + 7, low + 12, low + (15 if self.minor else 16), low + 19


def chords(scale, root: str) -> list:
    """The chord on every note of the scale (or of the scale a pentatonic belongs to), None where it is neither major nor minor."""
    names = triads_in(SCALES[PARENTS.get(scale.id, scale.id)], root)
    return [None if n.endswith(("dim", "aug", "?")) else Chord(n.removesuffix("m"), n.endswith("m")) for n in names]


def progressions(scale) -> list[tuple]:
    """Those that need no diminished or augmented chord in this scale. Empty for a scale that has no such chords to play over."""
    there = chords(scale, "C")
    return [p for p in PROGRESSIONS if there and all(there[degree - 1] for degree in p)]


def line(scale, root: str, progression, bars: int = 1) -> list[Chord]:
    """One round: the chord of every bar."""
    there = chords(scale, root)
    return [there[degree - 1] for degree in progression for _ in range(1 if progression == BLUES else bars)]


def bar_length(bpm: float) -> int:
    """Samples."""
    return round(BEATS * 60 / bpm * RATE)


def bar(chord: Chord, bpm: float, clicks: bool = False) -> np.ndarray:
    """One bar of the chord. Every strum rings until the next one and is damped just before it, as the pick does it: the bar begins and ends
    with silence of one sample, so any other bar can follow."""
    out = np.zeros(bar_length(bpm), np.float32)
    starts = [round(beat * 60 / bpm * RATE) for beat, *_ in STRUMS] + [len(out)]
    for (_, loud, up), a, b in zip(STRUMS, starts, starts[1:]):
        x = synth.strum(chord.pitches[:1:-1] if up else chord.pitches, RINGS, .008 if up else .012)[:b - a] * (loud * LEVEL)
        x[:32] *= np.linspace(0, 1, 32)
        x[-500:] *= np.linspace(1, 0, 500)
        out[a:a + len(x)] = x
    if clicks:
        for beat in range(BEATS):
            a, x = round(beat * 60 / bpm * RATE), synth.click(beat == 0)
            out[a:a + len(x)] += x * CLICK
    return out
