"""A riff that is played once and goes through the effects again and again, and how loud a preset makes it. No Qt."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .audio import RATE
from .synth import pluck

QUIET = 10 ** (-46 / 20)                       # below this nobody plays yet, or any more
PIECE = 256
BEFORE, AFTER, SEAM = int(.03 * RATE), int(.35 * RATE), int(.008 * RATE)
SHORTEST, LONGEST_S = int(.3 * RATE), 60
MEASURE_S = 6                                  # so much of a riff is enough to measure a preset, and fits the pedal's ten seconds
# K-weighting of ITU-R BS.1770 for 48 kHz (b0, b1, b2, a1, a2): only its frequency response is used, so any rate will do
WEIGHTS = ((1.53512485958697, -2.69169618940638, 1.19839281085285, -1.69065929318241, 0.73248077421585),
           (1.0, -2.0, 1.0, -1.99004745483398, 0.99007225036621))
TOP = 10 ** (-.3 / 20)                         # a level is not raised so far that the loudest peak comes above this
WORTH_A_KNOB = 1.06                            # half a dB: no effect is touched for less
LOWER_AT_MOST = 6                              # dB: how far the others may come down for one preset that cannot be loud enough


def cut(sound: np.ndarray) -> np.ndarray | None:
    """The riff without the silence around it, ready to be repeated. None = nobody played."""
    n = len(sound) // PIECE
    if not n:
        return None
    loud = np.flatnonzero(np.abs(sound[:n * PIECE]).reshape(n, PIECE).max(axis=1) > QUIET)
    if not len(loud) or (loud[-1] + 1 - loud[0]) * PIECE < SHORTEST:
        return None
    return soft_ends(sound[max(0, loud[0] * PIECE - BEFORE):(loud[-1] + 1) * PIECE + AFTER][:LONGEST_S * RATE])


def soft_ends(sound: np.ndarray) -> np.ndarray:
    """A piece cut out of a sound: it must not begin or end with a step, which is heard as a click."""
    x, ramp = np.array(sound, np.float32), np.linspace(0, 1, SEAM, dtype=np.float32)
    x[:SEAM] *= ramp
    x[-SEAM:] *= ramp[::-1]
    return x


def built_in() -> np.ndarray:
    """For players without a riff of their own: low single notes, power chords and a full chord, as loud as a guitar usually comes."""
    out = np.zeros(int(5.2 * RATE), np.float32)
    events = [(0, (40,), .35), (.3, (40,), .35), (.6, (43,), .35), (.9, (45,), .35), (1.2, (40, 47, 52), .9), (2.1, (45, 52, 57), .9),
              (3.0, (64,), .3), (3.3, (67,), .3), (3.6, (69,), .3), (3.9, (40, 47, 52, 56, 59, 64), 1.2)]
    for start, notes, seconds in events:
        for k, note in enumerate(notes):
            a = int((start + .008 * k) * RATE)
            x = pluck(note, seconds, 1 / math.sqrt(len(notes)))[:len(out) - a]
            out[a:a + len(x)] += x
    return out * (.25 / np.abs(out).max())


def busiest(sound: np.ndarray, seconds: float) -> np.ndarray:
    """The part of this length with the most sound in it."""
    n = int(seconds * RATE)
    if len(sound) <= n:
        return sound
    power = np.concatenate(([0], np.cumsum(np.asarray(sound, np.float64) ** 2)))
    a = int(np.argmax(power[n:] - power[:-n]))
    return soft_ends(sound[a:a + n])


def gain_for(played: np.ndarray, came_in: np.ndarray, like: float = 1.0) -> float | None:
    """How much louder `played` must be so that the pedal records it `like` times as loud as it is. None = nothing came in."""
    sent, got = (float(np.sum(np.asarray(x, np.float64) ** 2)) for x in (played, came_in))
    return like * math.sqrt(sent / got) if sent and got > sent * 1e-6 else None


def loudness(sound: np.ndarray) -> float | None:
    """Loudness of a stereo recording (samples, 2) after ITU-R BS.1770: weighted like an ear, pauses left out. In LUFS for two equal
    sides less 3 dB (their mean, so one side alone can be compared as well). None = silence."""
    x = np.asarray(sound, np.float64).reshape(len(sound), -1)
    size, step = int(.4 * RATE), int(.1 * RATE)
    if len(x) < size:
        return None
    f = np.exp(-2j * np.pi * np.fft.rfftfreq(len(x), 1 / RATE) / 48000)
    shape = np.ones(len(f))
    for b0, b1, b2, a1, a2 in WEIGHTS:
        shape = shape * np.abs((b0 + b1 * f + b2 * f * f) / (1 + a1 * f + a2 * f * f))
    y = np.fft.irfft(np.fft.rfft(x, axis=0) * shape[:, None], len(x), axis=0)
    power = np.concatenate(([0], np.cumsum((y ** 2).mean(axis=1))))
    starts = np.arange(0, len(x) - size + 1, step)
    blocks = (power[starts + size] - power[starts]) / size
    blocks = blocks[blocks > 10 ** ((-70 + .691) / 10)]
    if not len(blocks):
        return None
    blocks = blocks[blocks > blocks.mean() / 10]
    return -.691 + 10 * math.log10(blocks.mean())


THIRDS = 80 * 2 ** (np.arange(20) / 3)          # Hz: a guitar's sound in thirds of an octave
WINDOW, FRAME = 8192, int(.05 * RATE)


@dataclass(frozen=True)
class Character:
    """What a sound is like apart from its loudness."""
    bands: tuple                               # dB in each third of an octave
    spread: float                              # dB between its loud and its soft moments: what a compressor or an overdriven amplifier makes smaller


def character(sound: np.ndarray) -> Character | None:
    x = np.asarray(sound, np.float64).reshape(len(sound), -1).mean(axis=1)
    if len(x) < 2 * WINDOW or not np.any(x):
        return None
    hann = np.hanning(WINDOW)
    power = sum(np.abs(np.fft.rfft(x[i:i + WINDOW] * hann)) ** 2 for i in range(0, len(x) - WINDOW + 1, WINDOW // 2))
    f = np.fft.rfftfreq(WINDOW, 1 / RATE)
    bands = [10 * math.log10(power[(f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))].sum() + 1e-12) for c in THIRDS]
    n = len(x) // FRAME
    level = 10 * np.log10((x[:n * FRAME].reshape(n, FRAME) ** 2).mean(axis=1) + 1e-14)
    level = level[level > level.max() - 30]
    return Character(tuple(bands), float(np.percentile(level, 90) - np.percentile(level, 25)))


def difference(a: Character, b: Character) -> float:
    """How different two sounds are when both are equally loud, in dB: the third of an octave that changed most, or the spread."""
    one, two = np.array(a.bands), np.array(b.bands)
    heard = np.maximum(one - one.max(), two - two.max()) > -35
    change = (two - one)[heard]
    return float(max(np.abs(change - change.mean()).max(), abs(a.spread - b.spread)))


def new_levels(measured: dict, like=None, room=None) -> tuple[dict, float]:
    """measured: {key: (loudness, level 1..100, peak 0..1)}, `like`: the key of the preset the others shall be as loud as, None = their
    average, or less if one of them cannot be that loud. `room`: {key: how many times louder the volume knobs of its effects can make it}.
    Returns {key: (new level, times louder by the knobs, dB it is then away from the aim)}, the aim.

    The pedal multiplies the sound with level / 100 behind all effects (gp100_audio_output_level_apply), so it can be calculated."""
    room = {k: (room or {}).get(k, 1) for k in measured}
    peaks = {k: max(1, TOP / peak) if peak > 0 else math.inf for k, (_, _, peak) in measured.items()}       # the loudest peak has to stay below the end
    if like is not None:
        aim = measured[like][0]
    else:
        aim = sum(m[0] for m in measured.values()) / len(measured)
        reach = [loud + 20 * math.log10(min(100 / level * room[k], peaks[k])) for k, (loud, level, _) in measured.items()]
        aim = max(aim - LOWER_AT_MOST, min(aim, *reach))
    out = {}
    for k, (loud, level, _) in measured.items():
        times = 10 ** ((aim - loud) / 20)
        want = level * min(times, peaks[k])
        new = max(1, min(100, int(want) if times > peaks[k] else round(want)))
        more = min(room[k], max(1, want / 100))
        if more < WORTH_A_KNOB:
            more = 1
        if k == like:
            new, more = level, 1
        out[k] = new, more, loud + 20 * math.log10(new * more / level) - aim
    return out, aim
