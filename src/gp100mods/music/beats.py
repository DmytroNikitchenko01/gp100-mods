"""The pedal's 100 rhythms, played by the computer: when the guitar is heard there, the pedal's own drums are not, and they know no tempo but
the preset's. The patterns are Valeton's, from the user's official file; the sounds are the app's own kit. The rules are those of the
firmware's rhythm/rhythm_player.c."""
from __future__ import annotations

import struct
from functools import lru_cache

import numpy as np

from gp100mods import drums

RATE = 44100
COUNT, WORDS, QUARTER = 100, 200, 120
OFFSET, SIZE = 0x1FBD85, 0x447E                       # of the pattern bank in the official file's section 0 (bundle.REGIONS_V21)
METRONOMES = 90                                       # from this style on
ACCENT, BELL, BELL_GAIN = 2, 11, 110                  # beat 1 of a metronome: the ride bell instead of the electronic snare
LOUDEST = .6


def patterns(section0: bytes) -> list | None:
    """For every style: ([(tick, slot, gain 0..127)], its length in ticks). None = these are not the patterns."""
    bank = section0[OFFSET:OFFSET + SIZE]
    if len(bank) != SIZE or struct.unpack_from("<I", bank)[0] != COUNT:
        return None
    out = []
    for at in struct.unpack_from(f"<{COUNT}I", bank, 4):
        if at + 2 * WORDS > SIZE:
            return None
        hits, tick = [], 0
        for word in struct.unpack_from(f"<{WORDS}H", bank, at):
            if word == 0xFFFF:
                break
            if word < 0x8000:
                tick += word
            elif word < 0xF000:
                slot, gain = word >> 8 & 0x7F, word & 0x7F
                if len(out) >= METRONOMES and slot == ACCENT:
                    slot, gain = BELL, BELL_GAIN
                if slot >= drums.SLOTS:
                    return None
                hits.append((tick, slot, gain))
        if not tick or not hits:
            return None
        out.append((hits, tick))
    return out


@lru_cache(maxsize=1)
def kit() -> list:
    bank, out = drums.load_kit().samples, []
    for i in range(drums.SLOTS):
        at, units = (struct.unpack_from("<I", bank, 4 * (1 + n))[0] for n in (i, drums.SLOTS + i))
        out.append(np.frombuffer(bank, "<i2", (units * 44 >> 6) * 64, at).astype(np.float32) / 32768)
    return out


class Groove:
    """Goes on for ever, a sixteenth at a time, so that a new tempo is heard at once."""
    STEP = QUARTER // 4

    def __init__(self, pattern, bpm: int, sounds: list | None = None):
        self.pattern, self.bpm, self.sounds = pattern, bpm, sounds or kit()
        self.tick, self.rest = 0, 0.0
        self.tail = np.zeros(0, np.float32)

    def add(self, sound: np.ndarray):
        """One more sound, at once."""
        tail = np.zeros(max(len(self.tail), len(sound)), np.float32)
        tail[:len(self.tail)] = self.tail
        tail[:len(sound)] += sound
        self.tail = tail

    def next(self) -> np.ndarray:
        hits, length = self.pattern
        per_tick = 60 * RATE / self.bpm / QUARTER
        exact = self.STEP * per_tick + self.rest
        whole = int(exact)
        self.rest = exact - whole
        starts, sounds = [], self.sounds
        turn = self.tick // length
        while turn * length < self.tick + self.STEP:
            starts += [(turn * length + t - self.tick, slot, gain) for t, slot, gain in hits
                       if self.tick <= turn * length + t < self.tick + self.STEP]
            turn += 1
        end = max([whole, len(self.tail)] + [int(t * per_tick) + len(sounds[slot]) for t, slot, _ in starts])
        out = np.zeros(end, np.float32)
        out[:len(self.tail)] = self.tail
        for t, slot, gain in starts:
            at = int(t * per_tick)
            out[at:at + len(sounds[slot])] += sounds[slot] * (gain / 127 * LOUDEST)
        self.tick += self.STEP
        self.tail = out[whole:].copy()
        return np.tanh(out[:whole])                   # several drums at once stay below full scale
