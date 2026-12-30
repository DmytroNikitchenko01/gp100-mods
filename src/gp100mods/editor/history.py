"""Steps back and forward through the states of one preset. No Qt and no pedal in it: the Editor tells what the preset is after each
change and asks which state to go to; EditorWorker.apply_patch makes the pedal play that one."""
from __future__ import annotations

import struct
from dataclasses import replace

LONGEST = 200


def copy(patch):
    return replace(patch, blocks=[replace(b, values=list(b.values)) for b in patch.blocks],
                   links=[replace(x) for x in patch.links])


def _number(v) -> float:
    return round(struct.unpack("<f", struct.pack("<f", v))[0], 2)          # as the pedal gives it back


def key(patch) -> tuple:
    """What makes two states the same: block ids do not count, nor does the order of the expression links, nor the knobs
    that the pedal moves all the time."""
    at = {b.id: i for i, b in enumerate(patch.blocks)}
    links = {(at[x.block_id], x.parameter): (_number(x.heel), _number(x.toe)) for x in patch.links if x.block_id in at}
    blocks = []
    for i, b in enumerate(patch.blocks):
        values = ([(p.slot, _number(b.value(p))) for p in b.effect.params if (i, p.index) not in links] if b.effect
                  else [_number(v) for v in b.values])
        blocks.append((b.family, b.algorithm_id, b.enabled, b.footswitch, b.midi_switch, tuple(values)))
    return patch.name, patch.level, patch.tempo, tuple(patch.pedal_volume), patch.volume_before, tuple(blocks), tuple(sorted(links.items()))


class History:
    def __init__(self):
        self.now, self.undo, self.redo = None, [], []

    def start(self, patch):
        """Another preset, or none."""
        self.now, self.undo, self.redo = copy(patch) if patch else None, [], []

    def note(self, patch) -> bool:
        """The preset is like this now. True = that is a new step."""
        if self.now is None:
            self.start(patch)
            return False
        changed = key(patch) != key(self.now)
        if changed:
            self.undo = [*self.undo, self.now][-LONGEST:]
            self.redo = []
        self.now = copy(patch)
        return changed

    def absorb(self, patch):
        """Something was changed on the pedal itself, mostly an effect switched with the foot. That is no step, and going back later
        must not turn it back: so it goes into the other states too."""
        old, self.now = self.now, copy(patch)
        if old is None or len(old.blocks) != len(patch.blocks):
            return
        states = self.undo + self.redo
        for name in ("name", "level", "tempo", "pedal_volume", "volume_before"):
            if getattr(old, name) != getattr(patch, name):
                for s in states:
                    setattr(s, name, getattr(patch, name))
        for a, b in zip(old.blocks, patch.blocks):
            slots = [i for i, (x, y) in enumerate(zip(a.values, b.values)) if x != y]
            if a.enabled == b.enabled and not slots:
                continue
            for s in states:
                same = next((c for c in s.blocks if (c.id, c.algorithm_id) == (b.id, b.algorithm_id)), None)
                if same is not None:
                    if a.enabled != b.enabled:
                        same.enabled = b.enabled
                    for i in slots:
                        same.values[i] = b.values[i]

    def went(self, back: bool, patch):
        """The pedal plays the state before (or after) the present one: `patch` is how it reads."""
        there, other = (self.undo, self.redo) if back else (self.redo, self.undo)
        other.append(self.now)
        self.now = there.pop()
        self.returned(patch)

    def returned(self, patch):
        """The pedal plays the present state again: `patch` is how it reads. An effect that was put back has another id than before, so
        the other states get that one too."""
        ids = {a.id: b.id for a, b in zip(self.now.blocks, patch.blocks) if a.id != b.id} if self.now else {}
        for s in self.undo + self.redo if ids else ():
            taken = {ids.get(b.id) for b in s.blocks}
            free = max([255, *(b.id for b in s.blocks), *ids.values()])      # the pedal never gives such an id: that effect is added anew
            new = {}
            for b in s.blocks:
                if b.id not in ids and b.id in taken:
                    free += 1
                new[b.id] = ids.get(b.id, free if b.id in taken else b.id)
            for b in s.blocks:
                b.id = new[b.id]
            for x in s.links:
                x.block_id = new.get(x.block_id, x.block_id)
        self.now = copy(patch)
