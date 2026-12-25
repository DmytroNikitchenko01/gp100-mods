"""Marking a performance against what should have been played.

The recording is not transcribed first and compared afterwards: the expected notes are known, so every question is a narrow one. For each
expected note or chord ("target"):

1. When? The attacks of the whole recording are found and matched to the targets in order. A delay that all of them share (sound card,
   reaction) is measured and taken out.
2. What? The sound from this attack to the next is explained as a sum of notes, with every note of the guitar as a candidate. The expected
   ones are the first guess, so a chord does not have to be recognised from nothing, but a semitone beside it still fits better if that
   was played.
3. Sure? If the evidence is weak (too quiet, too short, too distorted, contradicting), the verdict is UNSURE. That is not a mistake: it
   counts neither for nor against the player.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace

import numpy as np

from .pitch import midi_of, pitch

RATE = 22050                    # recordings are kept and analysed at this rate
HIT, WRONG, MISSED, UNSURE = "hit", "wrong", "missed", "unsure"
FFT, STEP = 1024, 220           # 10 ms
SQUASHED = 2.0                  # peak over mean level: a chord has 3 to 4, with heavy distortion 1.3
STEADY = 7.5                    # dB between the quiet and the loud moments of a guitar that sounds: dry 8 to 15, through a high-gain amplifier 3 to 6
BINS, LOW_MIDI, HIGH_MIDI = 3, 28, 100            # per semitone; the range of the note spectrum


@dataclass
class Target:
    """A note or a chord that should be played. `time` and `length` in seconds of the piece."""
    time: float
    pitches: tuple                                  # MIDI numbers
    length: float = .5
    id: int = 0
    bar: int = 0                                    # from 0
    places: tuple = ()                              # (string, fret) for every pitch, as the tab has it: for showing, never judged
    bend: float = 0.0                               # semitones up to which the note is bent
    slur: bool = False                              # hammer-on, pull-off, slide: there may be no attack
    muted: bool = False                             # a dead note: only the attack counts


@dataclass
class Verdict:
    target: Target
    result: str
    offset: float | None = None                     # seconds late (+) or early (-)
    timing: str = ""                                # "early", "late" or "" = in time
    heard: tuple = ()                               # the notes that were played instead, or more than asked for
    missing: tuple = ()                             # of a chord: the notes that did not sound
    cents: float | None = None                      # single notes: how far from the pitch
    held: float | None = None                       # part of the length for which it sounded, 0 to 1
    bent: float | None = None                       # of a bend: semitones that were reached
    confidence: float = 0.0
    distorted: bool = False                         # UNSURE because of distortion: the dry guitar would help


@dataclass
class Report:
    verdicts: list
    extras: list                                    # (time, midi or None): attacks nobody asked for
    delay: float = 0.0                              # seconds that everything came later, taken out of the timing
    tolerance: float = .06
    bars: dict = field(default_factory=dict)        # bar -> (right, judged)
    fresh: bool = False                             # `mark` found that the delay it was told is not true any more
    moved: int = 0                                  # semitones that everything was played above (+) or below the tab: taken out by `mark`

    def count(self, result: str) -> int:
        return sum(v.result == result for v in self.verdicts)

    @property
    def judged(self) -> int:
        return len(self.verdicts) - self.count(UNSURE)

    @property
    def notes(self) -> float | None:
        """0 to 1: how many of the judged targets were right. An extra note costs a third of one."""
        if not self.judged:
            return None
        return max(0.0, (self.count(HIT) - len(self.extras) / 3) / self.judged)

    @property
    def timing(self) -> float | None:
        """0 to 1: full marks inside half the tolerance, none from three times the tolerance on."""
        offs = [abs(v.offset) for v in self.verdicts if v.offset is not None and v.result == HIT]
        if not offs:
            return None
        return float(np.mean([np.clip((3 * self.tolerance - o) / (2.5 * self.tolerance), 0, 1) for o in offs]))

    @property
    def overall(self) -> float | None:
        if self.notes is None:
            return None
        return self.notes if self.timing is None else .7 * self.notes + .3 * self.timing

    @property
    def certainty(self) -> float:
        """How much of the piece could be judged."""
        return self.judged / len(self.verdicts) if self.verdicts else 0.0

    def worst_bars(self) -> tuple[int, int] | None:
        """(first, last) of the stretch with the most mistakes, None if there is none."""
        best, start, total, at = 0, None, 0.0, None
        for bar in range(min(self.bars, default=0), max(self.bars, default=-1) + 1):
            right, judged = self.bars.get(bar, (0, 0))
            value = (judged - right) - .25 * judged - .1
            if total <= 0:
                total, start = 0.0, bar
            total += value
            if total > best:
                best, at = total, (start, bar)
        return at

    def mistakes(self) -> list[tuple[str, int]]:
        """The kinds of mistakes, the most frequent first."""
        c = Counter()
        for v in self.verdicts:
            if v.result == MISSED:
                c["missed"] += 1
            elif v.result == WRONG:
                close = len(v.target.pitches) == 1 and v.heard and abs(v.heard[0] - v.target.pitches[0])
                c["chord incomplete" if v.missing and not v.heard else "a fret beside" if close == 1 else "wrong octave" if close == 12 else "wrong note"] += 1
            elif v.result == HIT:
                if v.timing:
                    c[v.timing] += 1
                if v.bent is not None and v.bent < v.target.bend - .5:
                    c["bend too low"] += 1
                elif v.bent is not None and v.bent > v.target.bend + .5:
                    c["bend too high"] += 1
                elif v.held is not None and v.held < .4:
                    c["cut short"] += 1
        if self.extras:
            c["extra"] = len(self.extras)
        return c.most_common()


# ---------------------------------------------------------------- when
def attacks(x: np.ndarray, rate: int = RATE) -> list[tuple[float, float]]:
    """(time, strength) of every attack: where many partials jump up at once."""
    if len(x) < 2 * FFT:
        return []
    x = np.concatenate((np.zeros(FFT // 2, np.float32), x))
    n = (len(x) - FFT) // STEP
    window = np.hanning(FFT).astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x, FFT)[::STEP][:n]
    flux, level, last = np.zeros(n), np.zeros(n), None
    for a in range(0, n, 2048):                                  # in pieces: a long song would need gigabytes at once
        part = frames[a:a + 2048]
        s = np.log1p(200 * np.abs(np.fft.rfft(part * window, axis=1))[:, 3:320])
        before = np.vstack((s[:1] if last is None else last, s))
        before2 = np.vstack((before[:1], before))[:-1]
        flux[a:a + len(s)] = np.maximum(s - np.maximum(before[:-1], before2[:-1]), 0).mean(axis=1)
        level[a:a + len(s)] = np.sqrt((part[:, FFT // 2:] ** 2).mean(axis=1))
        last = s[-1:]
    loud = max(np.percentile(level, 95), 1e-4)
    found, usual = [], np.array([np.median(flux[max(0, i - 25):i + 15]) for i in range(n)])
    for i in range(1, n - 1):
        near = flux[max(0, i - 3):i + 4]
        after = level[i:i + 6].max()
        if flux[i] == near.max() and flux[i] > .06 + 1.8 * usual[i] and after > .03 * loud:
            t = i * STEP / rate + .004
            if found and t - found[-1][0] < .045:
                if flux[i] > found[-1][1]:
                    found[-1] = (t, float(flux[i]))
            else:
                found.append((t, float(flux[i])))
    return found


def common_delay(targets, found, around: float = 0.0, reach: float = .3) -> float:
    """The delay that most attacks share, near `around`."""
    times = np.array([t for t, _ in found])
    if not len(times) or not targets:
        return around
    offsets = np.concatenate([times[np.abs(times - t.time - around) <= reach] - t.time for t in targets if not t.slur] or [times[:0]])
    if not len(offsets):
        return around
    grid = np.arange(around - reach, around + reach, .005)
    votes = np.exp(-.5 * ((grid[:, None] - offsets) / .022) ** 2).sum(axis=1) * (1 - .35 * np.abs(grid - around) / reach)
    best = grid[int(np.argmax(votes))]
    near = offsets[np.abs(offsets - best) < .06]
    return float(np.median(near)) if len(near) else float(best)


def possible_delays(targets, found, low: float = -.1, high: float = .35) -> list[float]:
    """Delays that many attacks share, the most likely first. Even eighth notes fit just as well one note later: only their pitches tell."""
    times = np.array([t for t, _ in found])
    offsets = np.concatenate([times[(times - t.time >= low) & (times - t.time <= high)] - t.time for t in targets if not t.slur] or [times[:0]])
    if not len(offsets):
        return []
    grid = np.arange(low, high, .005)
    votes, out = np.exp(-.5 * ((grid[:, None] - offsets) / .022) ** 2).sum(axis=1), []
    for i in np.argsort(votes)[::-1]:
        if votes[i] < .5 * votes.max() or len(out) == 3:
            break
        if all(abs(grid[i] - d) > .06 for d in out):
            out.append(float(grid[i]))
    return out


def match(targets, found, reach: float = .18) -> dict[int, int]:
    """target index -> attack index, in order, with the least total error. Not matching costs as much as being `reach` late."""
    n, m = len(targets), len(found)
    if not n or not m:
        return {}
    INF = 1e9
    cost = np.full((n + 1, m + 1), INF)
    cost[0] = np.arange(m + 1) * 0.0
    step = np.zeros((n + 1, m + 1), np.int8)
    step[0] = 2
    times = np.array([t for t, _ in found])
    strength = np.array([min(1.0, s / .4) for _, s in found])
    for i in range(1, n + 1):
        t = targets[i - 1]
        gap = min([abs(o.time - t.time) for o in targets[max(0, i - 2):i + 1] if o is not t] or [1.0])
        limit = float(np.clip(.65 * gap, .07, reach))
        skip = .5 if t.slur else 1.0
        off = np.abs(times - t.time) / limit
        for j in range(m + 1):
            best, how = cost[i - 1, j] + skip, 1
            if j:
                if cost[i, j - 1] < best:
                    best, how = cost[i, j - 1], 2
                if off[j - 1] <= 1 and cost[i - 1, j - 1] + .95 * off[j - 1] + .04 * (1 - strength[j - 1]) < best:
                    best, how = cost[i - 1, j - 1] + .95 * off[j - 1] + .04 * (1 - strength[j - 1]), 3
            cost[i, j], step[i, j] = best, how
    out, i, j = {}, n, m
    while i > 0:
        how = step[i, j]
        if how == 3:
            out[i - 1] = j - 1
            i, j = i - 1, j - 1
        elif how == 1:
            i -= 1
        else:
            j -= 1
    return out


# ---------------------------------------------------------------- what
_CENTRES = LOW_MIDI + np.arange((HIGH_MIDI - LOW_MIDI) * BINS + 1) / BINS
_CANDIDATES = np.arange(LOW_MIDI + 2, 89)


def _template(midi: float) -> np.ndarray:
    """Where the partials of a string show in the note spectrum. Strings are a little stiff: high partials lie sharp."""
    y = np.zeros(len(_CENTRES))
    for h in range(1, 13):
        at = midi + 12 * np.log2(h * np.sqrt(1 + 6e-5 * h * h))
        y += (.82 ** (h - 1)) * np.exp(-.5 * ((_CENTRES - at) / .28) ** 2)
    return y / np.linalg.norm(y)


_TEMPLATES = np.array([_template(m) for m in _CANDIDATES])


def note_spectrum(x: np.ndarray, rate: int = RATE) -> np.ndarray:
    n = 16384
    s = np.abs(np.fft.rfft(x * np.hanning(len(x)), n)) / max(1, len(x)) * 4
    hz = 440.0 * 2 ** ((_CENTRES - 69) / 12)
    edge = 2 ** (.5 / BINS / 12)
    lo, hi = np.floor(hz / edge * n / rate).astype(int), np.ceil(hz * edge * n / rate).astype(int) + 1
    return np.array([s[a:min(b, len(s))].max() if a < len(s) else 0.0 for a, b in zip(lo, hi)])


def explain(x: np.ndarray, expected=()) -> dict[int, float]:
    """How strongly each note takes part in this sound: {midi: 0 to 1}. The expected notes are only the first guess."""
    v = np.sqrt(note_spectrum(x))                               # the root makes quiet partials count
    if v.max() < 1e-4:
        return {}
    v = np.maximum(v / v.max() - .06, 0)
    w = _TEMPLATES
    h = np.full(len(_CANDIDATES), .12)
    for p in expected:
        if _CANDIDATES[0] <= p <= _CANDIDATES[-1]:
            h[p - _CANDIDATES[0]] = 1.0
    total = w.sum(axis=1)
    for _ in range(70):                                          # non-negative factorisation with fixed notes, Kullback-Leibler
        h *= (w @ (v / (h @ w + 1e-6))) / (total + .22)          # the added cost keeps notes at zero that are not needed
    h[h < .04 * h.max()] = 0
    return {int(m): float(a / h.max()) for m, a in zip(_CANDIDATES, h) if a > 0}


def _overtone(note: int, of) -> bool:
    return any(note - p in (0, 12, 19, 24, 28, 31, 34, 36) for p in of)


def _single(x, target: Target, rate) -> tuple[float, float]:
    """(midi with fraction, clarity): the middle one of several looks."""
    lowest = max(30.0, 440 * 2 ** ((min(target.pitches) - 69 - 7) / 12))
    size = 2048 + int(rate / lowest) + 2
    looks = []
    for end in np.linspace(min(size, len(x)), len(x), 5).astype(int):
        hz, clear = pitch(x[max(0, end - size):end], rate, lowest)
        if hz and clear > .7:
            looks.append((midi_of(hz), clear))
    if not looks:
        return 0.0, 0.0
    looks.sort()
    middle = looks[len(looks) // 2][0]
    agree = [c for m, c in looks if abs(m - middle) < .6]
    return float(middle), float(np.mean(agree) * len(agree) / len(looks))


def _squashed(x) -> bool:
    """Heavy distortion: hardly any peaks above the mean level."""
    return len(x) > 0 and float(np.abs(x).max()) < SQUASHED * float(np.sqrt(np.mean(x * x)))


def _steady(x, rate) -> bool:
    """Does the level hardly move while something sounds? Distortion and compression do that, and hide where a note begins."""
    n = rate // 100
    if len(x) < 50 * n:
        return False
    db = 10 * np.log10((x[:len(x) // n * n].reshape(-1, n) ** 2).mean(axis=1) + 1e-12)
    db = db[db > np.percentile(db, 95) - 30]
    return float(np.percentile(db, 90) - np.percentile(db, 10)) < STEADY


def _judge(x, target: Target, attacked: bool, rate) -> Verdict:
    """`x`: the sound that belongs to this target."""
    v = Verdict(target, UNSURE)
    if target.muted:
        v.result, v.confidence = (HIT, .7) if attacked else (MISSED, .6)
        return v
    if len(x) < .05 * rate or np.sqrt(np.mean(x * x)) < 2e-4:
        return v
    part = x[int(.012 * rate):int(.36 * rate)]                   # without the noise of the pick
    if len(part) < .04 * rate:
        part = x
    strengths = explain(part[:int(.3 * rate)], target.pitches)
    if not strengths:
        return v
    if len(target.pitches) == 1:
        want = target.pitches[0]
        midi, clear = _single(part, target, rate)
        up = target.bend + .6
        fits = lambda m: want - .6 <= m <= want + (up if target.bend else .6)               # noqa: E731
        share = max((a for n, a in strengths.items() if fits(n)), default=0.0)
        if clear >= .75:
            if fits(midi):
                v.result, v.confidence = HIT, clear
                if not target.bend:
                    v.cents = (midi - want) * 100
            elif abs(midi - want) in (12, 24) or abs(abs(midi - want) - 12) < .6 or abs(abs(midi - want) - 24) < .6:
                # An octave apart shares most partials. Only a clear absence of the expected one is a wrong octave.
                if share > .25:
                    v.result, v.confidence = HIT, .6
                elif share < .08 and clear > .9:
                    v.result, v.confidence, v.heard = WRONG, .7, (round(midi),)
            elif share > .6 and clear < .9:
                v.result, v.confidence = HIT, .6                 # another string rings along
            else:
                v.result, v.confidence, v.heard = WRONG, clear, (round(midi),)
        elif share > .55:
            v.result, v.confidence = HIT, .55 + .3 * share
        elif share < .1:
            loudest = max(strengths, key=strengths.get)
            if strengths[loudest] - share > .8 and not _overtone(loudest, target.pitches) and not _overtone(want, (loudest,)):
                v.result, v.confidence, v.heard = WRONG, .55, (loudest,)
        return v
    # a chord
    present = {p: strengths.get(p, 0.0) for p in target.pitches}
    sure, gone = [p for p, a in present.items() if a >= .14], []
    for p, a in present.items():
        if a < .05 and not _overtone(p, [q for q in target.pitches if q != p]):       # what others cover cannot be missed for sure
            gone.append(p)
    others = [n for n, a in strengths.items() if a >= .3 and min(target.pitches) - 12 <= n <= max(target.pitches) + 9      # above: overtones
              and n not in target.pitches and not _overtone(n, target.pitches)
              and not any(_overtone(p, (n,)) for p in target.pitches)
              and not any(abs(n - p) <= 2 and present[p] > a for p in sure)]              # a low string that is stopped soon smears into its neighbours
    part_sure = len(sure) / len(present)
    v.heard, v.missing = tuple(others), tuple(gone)
    if part_sure >= .6 and not others and len(gone) <= max(0, len(present) // 4):
        v.result, v.confidence = HIT, .5 + .5 * part_sure
        v.missing = tuple(gone)
    elif others and (gone or len(others) > 1) or len(gone) >= max(1, len(present) / 2) and part_sure < .75:
        v.result, v.confidence = WRONG, .6
    elif part_sure >= .75:
        v.result, v.confidence = HIT, .55
    if v.result == WRONG and _squashed(part):
        v.result, v.confidence, v.distorted = UNSURE, 0.0, True    # distortion makes new notes out of a chord: nobody could tell
    return v


def _curve(x, target, rate) -> np.ndarray:
    """The pitch over the length of a note, in semitones from the target (NaN where there is none)."""
    lowest = 440 * 2 ** ((target.pitches[0] - 69 - 3) / 12)
    size, out = 1024 + int(rate / lowest) + 2, []
    for end in range(size, len(x) + 1, int(.02 * rate)):
        hz, clear = pitch(x[end - size:end], rate, lowest)
        out.append(midi_of(hz) - target.pitches[0] if hz and clear > .75 else np.nan)
    return np.array(out)


def _around(x, at, end, rate) -> tuple[float, float]:
    """The level just before an attack, and after it when the noise of the pick is over."""
    def level(a, b):
        part = x[max(0, int(a * rate)):max(0, int(b * rate))]
        return float(np.sqrt(np.mean(part * part))) if len(part) else 0.0
    return level(at - .06, at - .01), level(min(at + .04, end - .03), min(at + .1, end))


def evaluate(x: np.ndarray, targets, *, rate: int = RATE, delay: float | None = None, tolerance: float = .06) -> Report:
    """`x`: the recording, starting at time 0 of the piece. `delay`: how late the sound arrives if that was measured before; only a small
    rest is then looked for. `tolerance`: seconds that count as in time."""
    x = np.asarray(x, np.float32)
    targets = sorted(targets, key=lambda t: t.time)
    found = attacks(x, rate)
    late = common_delay(targets, found, delay or 0.0, .08 if delay is not None else .3)
    shifted = [(t - late, s) for t, s in found]
    pairs = match(targets, shifted)
    used = set(pairs.values())
    level = np.sqrt(np.mean(x * x)) if len(x) else 0.0
    level_held = len(pairs) < .6 * len(targets) and _steady(x, rate)
    verdicts = []
    for i, target in enumerate(targets):
        at = shifted[pairs[i]][0] if i in pairs else target.time
        nexts = [t for t, _ in shifted if t > at + .05][:1]
        following = [t.time for t in targets[i + 1:i + 6] if t.time > target.time + .02][:1]
        end = min(nexts + [at + max(target.length, .12) + .1] + ([following[0] + .02] if following and i not in pairs else []))
        a, b = int((at + late) * rate), int((end + late) * rate)
        piece = x[max(0, a):max(0, b)]
        v = _judge(piece, target, i in pairs, rate)
        after = pairs[i] + 1 if i in pairs else len(shifted)
        if v.result != HIT and v.confidence < .7 and len(target.pitches) == 1 and after < len(shifted) and after not in used \
                and shifted[after][0] - at < .12:                 # a string that is stopped just before the stroke: the note is the next one
            start = shifted[after][0]
            stop = min([t for t, _ in shifted if t > start + .05][:1] + [start + max(target.length, .12) + .1])
            second = x[max(0, int((start + late) * rate)):max(0, int((stop + late) * rate))]
            if (w := _judge(second, target, True, rate)).result == HIT:
                used = used - {pairs[i]} | {after}
                pairs[i], v, at, a, piece = after, w, start, int((start + late) * rate), second
        if level_held and v.result == WRONG:
            v = Verdict(target, UNSURE, distorted=True)           # distortion adds notes of its own
        if i in pairs:
            v.offset = at - target.time
            if abs(v.offset) > tolerance and not target.slur:
                v.timing = "late" if v.offset > 0 else "early"
        else:
            loud = np.sqrt(np.mean(piece * piece)) if len(piece) else 0.0
            if target.slur and v.result == HIT:
                pass                                              # a slurred note without an attack is how it should be
            elif len(piece) < .05 * rate:
                v = Verdict(target, UNSURE)                       # the recording ended before
            elif loud >= max(3e-4, .06 * level) and (level_held or _squashed(piece)):
                v = Verdict(target, UNSURE, distorted=True)       # distortion holds the level: a stroke in it leaves no attack to find
            elif loud < max(3e-4, .06 * level) or v.result != HIT:
                v = Verdict(target, MISSED, confidence=.7)
            elif i and set(target.pitches) & set(targets[i - 1].pitches):
                v = Verdict(target, MISSED, confidence=.6)        # only the note before still rings
            else:
                v.result = UNSURE                                 # the note is there, but its attack was not found
        if len(target.pitches) == 1 and v.result == HIT and not target.muted:
            stop = min([shifted[pairs[k]][0] for k in range(i + 1, min(i + 4, len(targets))) if k in pairs] + [at + target.length])
            whole = x[max(0, a):int((stop + late) * rate)]        # a bend can look like an attack: only another target ends the note
            curve = _curve(whole, target, rate)
            if target.bend and np.isfinite(curve).any():
                v.bent = float(np.nanpercentile(curve, 97))
            if len(whole) and target.length > .25:
                blocks = whole[:len(whole) // 441 * 441].reshape(-1, 441)
                energy = np.sqrt((blocks ** 2).mean(axis=1))
                if len(energy):
                    v.held = float(min(1.0, (energy > .06 * energy.max()).sum() * 441 / rate / target.length))
        verdicts.append(v)
    first, last = (targets[0].time - .2, targets[-1].time + targets[-1].length + .2) if targets else (0, 0)
    extras = []
    usual_strength = float(np.median([shifted[k][1] for k in used])) if used else 0.0
    usual_level = float(np.median([_around(x, shifted[k][0] + late, shifted[k][0] + late + .3, rate)[1] for k in used])) if used else 0.0
    for j, (t, strength) in enumerate(shifted):
        if j in used or not first <= t <= last:
            continue
        near = min((abs(t - shifted[k][0]) for k in used), default=9)
        if near < .09 or strength < max(.18, .35 * usual_strength):
            continue                                              # the second stroke of a strum, a finger that lifts
        end = min([u for u, _ in shifted if u > t + .05][:1] + [t + .3])
        piece = x[int((t + late + .012) * rate):int((end + late) * rate)]
        if len(piece) < .06 * rate or np.sqrt(np.mean(piece * piece)) < .15 * level:
            continue                                              # a string that is stopped makes a sound too
        around = [tg for tg in targets if tg.time - .05 <= t <= tg.time + tg.length + .3]
        sounding = [p for tg in around for p in range(min(tg.pitches), max(tg.pitches) + 1)
                    if p in tg.pitches or len(tg.pitches) == 1 and p <= tg.pitches[0] + tg.bend + .5]
        sounding += [tg.pitches[0] + k for tg in around if tg.bend for k in range(1, int(tg.bend) + 2)]
        strengths = explain(piece[:int(.25 * rate)], sounding)
        new = [n for n in strengths if n not in sounding and not _overtone(n, sounding)]
        midi = max(new, key=strengths.get, default=None)
        # Fingers and the pick make small noises while the right note rings on: only a sound as loud as a stroke is one.
        before, after = _around(x, t + late, end + late, rate)
        rise = np.sqrt(max(after ** 2 - before ** 2, 0.0))
        if midi is not None and strengths[midi] >= .45:
            hz, clear = pitch(piece[-int(.12 * rate):], rate, 75.0 if midi > 40 else 30.0)
            if after < .3 * usual_level or not (clear > .75 and abs(midi_of(hz) - midi) < .8) and rise < .2 * usual_level:
                continue
        else:
            if strength < .5 or rise < .2 * usual_level or not sounding or any(tg.bend or len(tg.pitches) > 1 for tg in around):
                continue                                          # the same note goes on: vibrato, a bend, or a chord that beats
            midi = max(sounding, key=lambda n: strengths.get(n, 0))                             # struck once more
        extras.append((t, midi))
    report = Report(verdicts, extras, late, tolerance)
    for v in verdicts:
        if v.result != UNSURE:
            right, judged = report.bars.get(v.target.bar, (0, 0))
            report.bars[v.target.bar] = (right + (v.result == HIT and not v.timing), judged + 1)
    return report


def mark(x: np.ndarray, targets, *, rate: int = RATE, delay: float | None = None, tolerance: float = .06) -> Report:
    """`evaluate`, without trusting what is known from before: the delay may have changed (other headphones), and the guitar may be tuned
    otherwise than the tab says."""
    def look(delay):
        return _moved(x, targets, evaluate(x, targets, rate=rate, delay=delay, tolerance=tolerance), rate, tolerance)
    report = look(delay)
    if targets and report.count(HIT) < .9 * len(targets):
        others = [d for d in possible_delays(targets, attacks(np.asarray(x, np.float32), rate)) if abs(d - report.delay) > .02]
        fresh = max((look(d) for d in others), key=lambda r: r.count(HIT), default=report)
        if fresh.count(HIT) > max(report.count(HIT) + max(1, .1 * len(targets)), .5 * len(targets)):
            report, report.fresh = fresh, delay is not None
    return report


def _moved(x, targets, report, rate, tolerance) -> Report:
    """If nearly all notes are wrong by the same number of semitones, the instrument is tuned otherwise: that is no mistake of the player."""
    steps = Counter(v.heard[0] - v.target.pitches[0] for v in report.verdicts if v.result == WRONG and len(v.target.pitches) == 1 and len(v.heard) == 1)
    step, count = steps.most_common(1)[0] if steps else (0, 0)
    if not step or count < 8 or count < .6 * report.judged:
        return report
    moved = evaluate(x, [replace(t, pitches=tuple(p + step for p in t.pitches)) for t in targets], rate=rate, delay=report.delay, tolerance=tolerance)
    if moved.count(HIT) <= report.count(HIT) + count / 2:
        return report
    for v, t in zip(moved.verdicts, sorted(targets, key=lambda t: t.time)):
        v.target, v.heard, v.missing = t, tuple(h - step for h in v.heard), tuple(m - step for m in v.missing)
    moved.moved = step
    return moved
