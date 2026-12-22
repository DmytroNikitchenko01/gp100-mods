"""From a tab to what has to be played: the player's page gives ticks (960 to a quarter), the marking needs seconds."""
from __future__ import annotations

from .score import Target

QUARTER = 960


class Clock:
    """Ticks to seconds at the speed that is played, counted from `start`."""

    def __init__(self, tempo, speed: float = 1.0, start: int = 0):
        changes = sorted({int(t): float(b) for t, b in tempo if b > 0}.items()) or [(0, 120.0)]
        self.speed, self.parts, at = speed, [], 0.0
        changes[0] = (0, changes[0][1])
        for i, (tick, bpm) in enumerate(changes):
            if i:
                at += (tick - changes[i - 1][0]) * 60 / changes[i - 1][1] / QUARTER
            self.parts.append((tick, at, 60 / bpm / QUARTER))
        self.zero = 0.0
        self.zero = self.seconds(start) * speed

    def seconds(self, tick: float) -> float:
        first, at, per_tick = next((p for p in reversed(self.parts) if p[0] <= tick), self.parts[0])
        return (at + (tick - first) * per_tick - self.zero) / self.speed


def section(data: dict, first: int, last: int, speed: float = 1.0) -> tuple[list[Target], float, Clock]:
    """The targets of the bars `first` to `last` (as they are played), how long that lasts, and its clock."""
    bars = data["bars"]
    start, end = bars[first][0], bars[last][1]
    clock, out = Clock(data["tempo"], speed, start), []
    for t in data["targets"]:
        if not start <= t["tick"] < end:
            continue
        at, places = clock.seconds(t["tick"]), [p for p in t["places"] if p]
        out.append(Target(at, tuple(t["pitches"]), clock.seconds(t["tick"] + t["length"]) - at, t["id"], bars[t["bar"]][2],
                          tuple(map(tuple, places)), t["bend"] if t["bend"] > .4 else 0.0, t["slur"], t["dead"]))
    # two voices, or two tracks on one line, that strike together are one chord
    out.sort(key=lambda t: (t.time, t.id))
    merged = []
    for t in out:
        if merged and t.time - merged[-1].time < .004 and not t.muted and not merged[-1].muted:
            m = merged[-1]
            m.pitches, m.places, m.length = tuple(dict.fromkeys(m.pitches + t.pitches)), m.places + t.places, max(m.length, t.length)
            m.bend, m.slur = (0.0, False) if len(m.pitches) > 1 else (m.bend, m.slur)
        else:
            merged.append(t)
    return merged, clock.seconds(end), clock
