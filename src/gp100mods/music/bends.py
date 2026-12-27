"""Bends and vibrato: how far a string was bent, whether it arrived in tune, how fast and how even a vibrato is. No Qt.

`Watch` feeds on what `pitch.Tracker` hears and gives a result for every note that was bent or shaken. Everything is measured from the note as it was
played, not from a tuning fork: a guitar that is 10 cents flat as a whole bends in tune with itself.

The tracker looks at 20 ms of sound at once, for low notes at 55 to 80 ms, which flattens a fast vibrato (6 swings a second: to 84-69 % of its width
for the low ones). `flattening` knows by how much, so the widths here are those of the string."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .pitch import HOP, LOWEST, QUICK, QUICK_LOWEST, RATE, WINDOW, midi_of

STEP = HOP / RATE                              # seconds between two looks
NEAREST, TARGETS = 0, (100, 200, 300, 400)     # cents
IN_TUNE, CLOSE = 12.0, 25.0                    # cents beside the target
BEND = 60.0                                    # a string that moves less was not bent on purpose
JUMP = 120.0                                   # cents from one look to the next: another note, no finger bends that fast
GAP = 20                                       # looks without a pitch that end a note (0.23 s)
QUIET_DB = -56.0
SHORTEST, LONGEST = .15, 12.0                  # seconds of a note
RATES, NARROWEST = (2.5, 10.0), 10.0           # what counts as vibrato: swings a second; cents from top to bottom
EVEN, FAIR = .10, .18                          # how much the swings differ from each other (spread / mean)


@dataclass(frozen=True)
class Vibrato:
    rate: float                                # swings a second
    width: float                               # cents from the lowest to the highest point of a swing
    swings: float
    rate_spread: float                         # 0 = all swings take equally long
    width_spread: float                        # 0 = all are equally wide

    @property
    def even(self) -> bool:
        return max(self.rate_spread, self.width_spread) <= EVEN

    @property
    def uneven(self) -> bool:
        return max(self.rate_spread, self.width_spread) > FAIR


@dataclass(frozen=True)
class Bend:
    height: float                              # cents above the start, where it was held (the middle of a vibrato up there)
    target: int                                # cents
    seconds: float                             # from the start to the top
    over: float                                # cents it went above that height on the way
    held: float                                # seconds at the top
    steady: float                              # how much of them was within CLOSE of the height that was reached, 0 to 1
    released: bool                             # it came back to the start
    before: bool = False                       # bent before it was picked, and let down

    @property
    def error(self) -> float:
        return self.height - self.target

    @property
    def in_tune(self) -> bool:
        return abs(self.error) <= IN_TUNE


@dataclass(frozen=True)
class Result:
    """One note. Without a bend and without a vibrato: `sure` is False, it could not be heard well enough to say anything."""
    time: float
    start: float = 0.0                         # midi
    bend: Bend | None = None
    vibrato: Vibrato | None = None
    sure: bool = True

    @property
    def good(self) -> bool:
        return self.sure and (self.bend is None or self.bend.in_tune) and (self.vibrato is None or not self.vibrato.uneven)


def flattening(rate: float, lowest: float = LOWEST, quick: bool = False) -> float:
    """What the tracker leaves of a vibrato's width. A parabola over the window, fitted to made-up strings (tests/test_bends.py)."""
    look = QUICK + int(RATE / max(lowest, QUICK_LOWEST)) if quick else WINDOW + int(RATE / lowest)
    u = 1.2 * np.pi * rate * (look + 2) / RATE
    return float(max(.35, 3 * (np.sin(u) - u * np.cos(u)) / u ** 3)) if u > 1e-3 else 1.0


def turns(t: np.ndarray, c: np.ndarray, least: float) -> list:
    """The turning points (time, cents) of a curve; swings smaller than `least` are not one."""
    out, way, best = [], 0, 0
    for i in range(1, len(c)):
        if way == 0:
            low, high = int(np.argmin(c[:i + 1])), int(np.argmax(c[:i + 1]))
            if c[high] - c[low] >= least:
                way = 1 if high > low else -1
                out.append(low if way > 0 else high)
                best = i
        elif (c[i] - c[best]) * way >= 0:
            best = i
        elif (c[best] - c[i]) * way >= least:
            out.append(best)
            best, way = i, -way
    points = []
    for i in out:
        shift = 0.0
        if 0 < i < len(c) - 1 and abs(bend := c[i - 1] - 2 * c[i] + c[i + 1]) > 1e-6:          # the point lies between two looks
            shift = float(np.clip(.5 * (c[i - 1] - c[i + 1]) / bend, -.5, .5))
        points.append((t[i] + shift * STEP, float(c[i] - .25 * (c[max(0, i - 1)] - c[min(len(c) - 1, i + 1)]) * shift)))
    return points


def vibrato(t: np.ndarray, c: np.ndarray, lowest: float = LOWEST, quick: bool = False) -> Vibrato | None:
    if len(c) < 12:
        return None
    at = turns(t, c, max(5.0, .3 * float(np.percentile(c, 95) - np.percentile(c, 5))))[1:]     # the first one is where the shaking began
    if len(at) < 5:
        return None
    times, heights = np.array(at).T
    swings = times[2:] - times[:-2]                         # from top to top and from bottom to bottom
    rate = float(1 / swings.mean())
    if not RATES[0] <= rate <= RATES[1]:
        return None
    widths = np.abs(np.diff(heights)) / flattening(rate, lowest, quick)
    if np.median(widths) < NARROWEST:
        return None
    return Vibrato(rate, float(np.median(widths)), (len(at) - 1) / 2, float(swings.std() / swings.mean()), float(widths.std() / widths.mean()))


def _start(c: np.ndarray) -> float | None:
    """The level at the beginning of the curve, None if it already moves there."""
    if len(c) < 5 or np.ptp(c[:5]) > 8:
        return None
    n = 5
    while n < len(c) and abs(c[n] - np.median(c[:n])) < 8:
        n += 1
    return float(np.median(c[:n]))


def _begin(c: np.ndarray, tuning: float | None) -> float | None:
    """Like `_start`, also for a string that is bent as soon as it is picked: from the first looks if they are close together, else from the fret,
    when other notes have told how the guitar is tuned (`tuning`, cents beside the tuning fork)."""
    level = _start(c)
    if level is not None or len(c) < 3:
        return level
    if np.ptp(c[:3]) <= 9:
        return float(np.median(c[:3]))
    if tuning is None:
        return None
    fret = 100 * round((c[0] - tuning - 15) / 100) + tuning              # rather below than above: it is on its way up
    return float(fret) if -10 <= c[0] - fret <= 45 else None


def _nearest(height: float) -> int:
    return min(TARGETS, key=lambda x: abs(x - height))


def analyse(t: np.ndarray, midi: np.ndarray, target: int = NEAREST, lowest: float = LOWEST, tuning: float | None = None) -> Result | None:
    """One note: when, and its pitch at every look (nan = not clear). None = neither bent nor shaken, or too short."""
    known = np.flatnonzero(~np.isnan(midi))
    if len(known) < 2:
        return None
    t, midi = t[known[0]:known[-1] + 1], midi[known[0]:known[-1] + 1]
    if t[-1] - t[0] < SHORTEST:
        return None
    holes = np.isnan(midi)
    c = np.interp(t, t[~holes], midi[~holes]) * 100
    unclear = holes.mean() > .15
    begin = _begin(c, tuning)
    low, high = float(np.percentile(c, 2)), float(np.percentile(c, 98))
    quick = float(np.median(c)) / 100 > midi_of(QUICK_LOWEST)              # which of the tracker's two looks heard it
    shaken = vibrato(t, c, lowest, quick)
    if shaken is not None and (high - low < BEND or shaken.width * flattening(shaken.rate, lowest, quick) > .6 * (high - low)):       # not on top of a bend
        return Result(t[-1], float(np.median(c)) / 100, vibrato=shaken, sure=not unclear)
    if high - low < BEND:
        return None
    if begin is None:
        return Result(t[-1], c[0] / 100, sure=False)
    before = high - begin < BEND                             # nowhere to go but down
    base = _start(c[::-1]) if before else begin
    if base is None:
        return Result(t[-1], begin / 100, sure=False)
    c = c - base
    peak = float(c.max())
    near = c >= peak - max(CLOSE * 2, .4 * peak)
    if before:
        first, last = 0, int(np.flatnonzero(near)[-1])
    else:
        first = int(np.flatnonzero(c >= peak - max(15.0, .1 * peak))[0])
        last = int(np.flatnonzero(near)[-1])
    top = c[first:last + 1]
    shaken = vibrato(t[first:last + 1], top, lowest, quick)
    if shaken is not None:
        top = top[:max(1, round(max(1, int(len(top) * STEP * shaken.rate)) / shaken.rate / STEP))]     # whole swings, so that the middle is the middle
        height = float((np.percentile(top, 98) + np.percentile(top, 2)) / 2)
    else:
        height = float(np.median(top)) if len(top) >= 8 else float(np.percentile(c, 98))
    if height < BEND:
        return None
    rise = c[:last + 1]
    a, b = np.flatnonzero(rise >= .1 * height), np.flatnonzero(rise >= .9 * height)
    seconds = 0.0 if before or not len(a) or not len(b) else float(t[b[0]] - t[a[0]]) / .8
    n = max(1, round(1 / shaken.rate / STEP)) if shaken else 1
    even = np.convolve(top, np.ones(n) / n, "valid") if len(top) > n else top
    bend = Bend(height, target or _nearest(height), seconds, max(0.0, peak - height - (shaken.width / 2 if shaken else 0)), len(top) * STEP,
                float((np.abs(even - height) <= CLOSE).mean()), before or bool(np.median(c[-4:]) < .3 * height and last < len(c) - 4), before)
    return Result(t[-1], base / 100, bend, shaken, not unclear)


class Watch:
    """`feed` with every Heard; gives a Result when a note that was bent or shaken has ended, else None. `curve` is for the picture."""

    def __init__(self, target: int = NEAREST, lowest: float = LOWEST):
        self.target, self.lowest, self.notes = target, lowest, 0          # notes: how many have ended
        self._beside = []                                                 # cents beside the tuning fork, of the last steady notes
        self._new()

    def _new(self):
        self._t, self._midi, self._level = [], [], []
        self._odd, self._told = None, False                  # odd: one look that jumped, another note or a slip of the tracker

    @property
    def tuning(self) -> float | None:
        return float(np.median(self._beside)) if self._beside else None

    @property
    def now(self) -> float:
        """The pitch for the picture, nan when it is not clear or may already be another note."""
        return self._midi[-1] if self._midi else np.nan

    @property
    def start(self) -> float | None:
        """The note that sounds now, before it was bent."""
        c = np.array([m for m in self._midi[:40] if m == m]) * 100
        begin = _begin(c, self.tuning) if len(c) else None
        return None if begin is None else begin / 100

    def feed(self, h, shift: int = 0) -> Result | None:
        midi = (h.quick or h.midi) - shift if h.quick or h.midi else np.nan
        before = next((m for m in self._midi[:-GAP - 1:-1] if m == m), None)
        if h.level_db < QUIET_DB:
            return self._end()
        if h.attack and self._t and not self._goes_on(midi, before, h.level_db):
            out = self._end()
            self._keep(h, np.nan if before is not None and midi == midi and abs(midi - before) * 100 < JUMP else midi)       # it still rings
            return out
        if midi == midi and before is not None and abs(midi - before) * 100 > JUMP:
            if self._odd is None or abs(midi - self._odd) * 100 > JUMP:
                self._odd = midi
                self._keep(h, np.nan)
                return None
            out = self._end()
            self._keep(h, midi)
            return out
        self._odd = None if midi == midi else self._odd
        self._keep(h, midi)
        if midi != midi and before is None and any(m == m for m in self._midi):
            out = self._end()                                # the note is gone, something still hums
            self._told = True
            return out
        return None

    def _goes_on(self, midi, before, level) -> bool:
        """An attack that is none: a bent string changes its overtones."""
        return midi == midi and before is not None and abs(midi - before) * 100 < JUMP / 2 and level < max(self._level[-6:]) + 3

    def _keep(self, h, midi):
        self._t.append(h.time)
        self._midi.append(midi)
        self._level.append(h.level_db)
        if self._t[-1] - self._t[0] > LONGEST:
            for x in (self._t, self._midi, self._level):
                del x[0]

    def _end(self) -> Result | None:
        t, midi, told = np.array(self._t), np.array(self._midi, float), self._told
        self._new()
        self.notes += len(t) > 0
        if len(t) < 2:
            return None
        out = analyse(t, midi, self.target, self.lowest, self.tuning)
        level = None
        if out is None:
            level = _start(midi[~np.isnan(midi)] * 100)
        elif out.sure and out.bend and not out.bend.before:
            level = out.start * 100
        if level is not None:
            self._beside = (self._beside + [level - 100 * round(level / 100)])[-9:]
        if out is None and not told and t[-1] - t[0] > .5 and np.isnan(midi).mean() > .6:
            return Result(t[-1], sure=False)                 # a chord, or two strings at once
        return out

    def finish(self) -> Result | None:
        return self._end()
