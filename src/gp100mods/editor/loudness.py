"""More volume than a preset's own level can give: the effects' volume knobs that change nothing else. No Qt.

data/volume_knobs.json was measured for every effect (.agent-kit/tools/render/levels.py): does its volume knob only make it louder, whatever the other
knobs say, and does the effect treat a loud and a soft sound alike? A knob may be raised if everything behind it does: an amplifier, a compressor or
a tape echo would get more to chew on, and that is another sound.

Whether it really is one depends on the preset: a clean amplifier may take 6 dB more and sound the same, a distorted one only distorts more. So where
these knobs are not enough, `explore` turns up all others on the pedal, listens, and keeps what makes it louder and leaves its character alone."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from ..music import riff
from . import model

CABINET = 4
NAMES = ("VOL", "Volume", "Output", "Master")
SAME = 1.0                          # dB: a preset that differs less than this from itself (riff.difference) has kept its character
WORTH = .5                          # dB: no knob is turned for less
CLIPPED = .99                       # peaks up here: the output cuts them off
SMALLEST = .05                      # a knob that is nearly closed says little about how far it can be opened


@cache
def _table() -> dict:
    return json.loads((Path(__file__).resolve().parents[1] / "data" / "volume_knobs.json").read_text(encoding="utf-8"))


def _entry(block) -> dict:
    """An effect that is not in the table (a new one, one of the user's own): nothing is known about it, so nothing is touched before it."""
    return _table().get(str(CABINET) if block.family == CABINET else f"{block.family}:{block.effect.index}" if block.effect else "", {"linear": False})


@dataclass(frozen=True)
class Knob:
    block: object
    param: object
    gain: tuple                     # at 21 places of the knob, evenly from its lowest to its highest value

    def at(self, value: float) -> float:
        x = (value - self.param.min) / (self.param.max - self.param.min) * (len(self.gain) - 1)
        i = min(int(x), len(self.gain) - 2)
        a, b = self.gain[i], self.gain[i + 1]
        return a + (b - a) * (x - i)

    @property
    def now(self) -> float:
        return self.block.value(self.param)

    @property
    def room(self) -> float:
        return max(1.0, self.at(self.param.max) / self.at(self.now)) if self.at(self.now) > SMALLEST else 1.0


@dataclass(frozen=True)
class Raise:
    """One knob to turn: what it is on, and what it shall be."""
    block: int
    index: int
    before: float
    value: float
    effect: object
    name: str


class Knobs:
    """The volume knobs of a preset that may be raised, those at the end of the chain first."""

    def __init__(self, patch):
        self.knobs, switched = [], []
        link = patch.expression
        for block in reversed(patch.blocks):
            e = _entry(block)
            if block.enabled and "knob" in e and block.effect:
                p = next(p for p in block.effect.params if p.index == e["knob"])
                if not (link and (link.block_id, link.parameter) == (block.id, p.index)):      # else the foot decides
                    (self.knobs if block.footswitch == model.FS_NONE else switched).append(Knob(block, p, tuple(e["gain"])))
            if not e["linear"]:                                    # also one that is off: a footswitch may bring it back
                break
        self.knobs += switched                                     # one that a footswitch turns off takes the volume with it: only if need be

    @property
    def room(self) -> float:
        """How many times louder they can make the preset."""
        return math.prod(k.room for k in self.knobs)

    def louder(self, times: float) -> tuple[list, float]:
        """-> ([Raise], how many times louder that really is): as few knobs as possible, in whole steps, rather a little more than less."""
        out, done = [], 1.0
        for k in self.knobs:
            left, now = times / done, k.now
            if left <= 1.0005:
                break
            if k.room <= 1:
                continue
            value = now
            while value < k.param.max and k.at(value) < k.at(now) * left:
                value = min(k.param.max, round(value + k.param.step, 4))
            out.append(Raise(k.block.id, k.param.index, now, value, k.block.effect, k.param.name))
            done *= k.at(value) / k.at(now)
        return out, done


def candidates(patch) -> list:
    """[(block, param)]: every other volume knob, those at the end of the chain first. What it does in this preset, only the pedal knows."""
    sure = {(k.block.id, k.param.index) for k in Knobs(patch).knobs}
    link, out = patch.expression, []
    for block in reversed(patch.blocks):
        if not block.enabled or not block.effect or block.footswitch != model.FS_NONE:
            continue
        e = _entry(block)
        wanted = {e.get("knob"), *e["try"]} if "try" in e else {p.index for p in block.effect.params if p.name in NAMES}
        for p in block.effect.params:
            low, now = p.min + SMALLEST * (p.max - p.min), block.value(p)
            if p.index in wanted and (block.id, p.index) not in sure and low < now < p.max and not (
                    link and (link.block_id, link.parameter) == (block.id, p.index)):
                out.append((block, p))
    return out


@dataclass(frozen=True)
class Heard:
    loud: float
    peak: float
    character: object               # riff.Character


@dataclass(frozen=True)
class Found:
    """Knobs that were tried together on the pedal, and what came of it."""
    knobs: tuple                    # Raise
    louder: float                   # dB
    peak: float


def explore(patch, before: Heard, want: float, hear) -> list:
    """hear([Raise]) -> Heard or None: the preset with these knobs turned. -> [Found], from the softest to the loudest, at most `want` dB if one
    of them is enough. All at once first: before a distorted amplifier none of them does anything, and one try says so."""
    knobs, found, held, best = candidates(patch), [], [], 0.0

    def turned(block, p, part=1.0):
        now = block.value(p)
        return Raise(block.id, p.index, now, round(now + round((p.max - now) * part / p.step) * p.step, 4), block.effect, p.name)

    def try_it(raises):
        h = hear(raises)
        if h is None or h.loud - before.loud < best + WORTH:
            return 0.0, None                                   # no use, half of it neither
        good = h.peak < CLIPPED and riff.difference(before.character, h.character) <= SAME
        return h.loud - before.loud, Found(tuple(raises), h.loud - before.loud, h.peak) if good else None

    if not knobs:
        return []
    together = [turned(*k) for k in knobs]
    louder, all_ = try_it(together)
    if not louder:
        return []
    if all_ and len(knobs) == 1:
        return [all_]
    for k in knobs:
        for part in (1.0, .5):
            if len(knobs) == 1 and part == 1:
                continue                                       # that was all of them
            louder, one = try_it([*held, turned(*k, part)])
            if one:
                held.append(one.knobs[-1])
                best = louder
                found.append(one)
            if one or not louder:
                break
        if best >= want:
            break
    if all_ and best < min(want, all_.louder - WORTH):          # else one by one, so that a knob that does nothing stays where it is
        found.append(all_)
    return found


@dataclass(frozen=True)
class Change:
    level: int
    away: float                     # dB it is then away from the aim
    knobs: tuple = ()               # Raise


def _limits(m, found) -> tuple:
    """How many times louder the knobs can make it, and how many times louder its peaks allow."""
    loud, level, peak, patch = m
    return Knobs(patch).room * 10 ** (max((f.louder for f in found), default=0) / 20), riff.TOP / peak if peak > 0 else math.inf


def missing(measured: dict, like=None, found=None) -> dict:
    """{slot: dB}: the presets that cannot be as loud as is wished for by what is known already, and that have knobs nobody tried yet."""
    aim, out = measured[like][0] if like is not None else sum(m[0] for m in measured.values()) / len(measured), {}
    for slot, m in measured.items():
        if slot in (found or {}) or slot == like:
            continue
        room, peaks = _limits(m, ())
        reach, most = m[0] + 20 * math.log10(100 / m[1] * room), m[0] + 20 * math.log10(max(1, peaks))
        if min(aim, most) - reach > WORTH and candidates(m[3]):
            out[slot] = min(aim, most) - reach
    return out


def equal(measured: dict, like=None, found=None) -> tuple[dict, float]:
    """measured: {slot: (loudness, level, peak, Patch)}, found: {slot: [Found]} -> {slot: Change}, the aim. The preset's own level first; then the
    knobs that are sure to change nothing else, then those that were tried."""
    found = found or {}
    levels, aim = riff.new_levels({slot: m[:3] for slot, m in measured.items()}, like, {slot: _limits(m, found.get(slot, ()))[0] for slot, m in measured.items()})
    out = {}
    for slot, (level, more, away) in levels.items():
        _, before, peak, patch = measured[slot]
        raised = ()
        if more > 1:
            knobs, tried, times = Knobs(patch), (), 1.0
            for f in found.get(slot, ()):
                if knobs.room * times >= more * .9995:
                    break
                tried, times, peak = f.knobs, 10 ** (f.louder / 20), f.peak
            sure, real = knobs.louder(more / times)
            raised, real = (*tried, *sure), real * times
        if raised:
            exact = 100 * more / real                              # the knobs have steps: the level takes back what they gave too much
            most = riff.TOP / (peak * real / times) * before if peak > 0 else 100
            level = max(1, min(100, round(exact), int(most)))
            away += 20 * math.log10(level / exact)
        out[slot] = Change(level, away, tuple(raised))
    return out, aim
