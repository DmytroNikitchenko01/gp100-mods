"""More volume than a preset's own level can give: the effects' volume knobs that change nothing else. No Qt.

data/volume_knobs.json was measured for every effect (.agent-kit/tools/render/levels.py): does its volume knob only make it louder, whatever the other
knobs say, and does the effect treat a loud and a soft sound alike? A knob may be raised if everything behind it does: an amplifier, a compressor or
a tape echo would get more to chew on, and that is another sound."""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from ..music import riff
from . import model

CABINET = 4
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


@dataclass(frozen=True)
class Change:
    level: int
    away: float                     # dB it is then away from the aim
    knobs: tuple = ()               # Raise


def equal(measured: dict, like=None) -> tuple[dict, float]:
    """measured: {slot: (loudness, level, peak, Patch)} -> {slot: Change}, the aim. The preset's own level first; the knobs for what is missing then."""
    knobs = {slot: Knobs(m[3]) for slot, m in measured.items()}
    levels, aim = riff.new_levels({slot: m[:3] for slot, m in measured.items()}, like, {slot: k.room for slot, k in knobs.items()})
    out = {}
    for slot, (level, more, away) in levels.items():
        raised, real = knobs[slot].louder(more) if more > 1 else ((), 1)
        if raised:
            exact = 100 * more / real                              # the knobs have steps: the level takes back what they gave too much
            level = min(100, round(exact))
            away += 20 * math.log10(level / exact)
        out[slot] = Change(level, away, tuple(raised))
    return out, aim
