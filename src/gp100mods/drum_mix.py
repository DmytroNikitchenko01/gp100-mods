"""A drum kit put together from the sounds of others: a kit to start from, and for each of the 13 sounds another kit, a level or silence.
The player's own kits are such mixes, kept in the app's settings. No sound is stored, only where it comes from."""
from __future__ import annotations

import json
import struct
from dataclasses import asdict, dataclass, field
from functools import lru_cache

import numpy as np

from . import drums

OFFSET = 0x16874D                       # Valeton's drum sounds in the official file's section 0 (bundle.REGIONS_V21)
SLOT_NAMES = ("Kick 2", "Kick", "Snare 2", "Tom high", "Tom mid", "Snare", "Hat closed", "Hat pedal", "Hat open", "Crash", "Ride",
              "Ride bell", "Side stick")
CRASH = 9                               # no rhythm plays it: it gives way when a mix with long sounds is too big
MINE = "my/"                            # ids of the player's own kits
LOUDEST = 200                           # percent


@dataclass
class Mix:
    base: str = drums.USUAL
    name: str = ""
    sources: dict = field(default_factory=dict)          # slot 0..12 -> id of a ready kit
    levels: dict = field(default_factory=dict)           # slot -> percent
    muted: list = field(default_factory=list)

    def source(self, slot: int) -> str:
        return self.sources.get(slot, self.base)

    def level(self, slot: int) -> int:
        return 0 if slot in self.muted else self.levels.get(slot, 100)


def read_all(text: str) -> dict:
    """The own kits from the settings: {id: Mix}. What cannot be understood is left out."""
    try:
        data = json.loads(text or "{}")
        items = list(data.items())
    except (ValueError, AttributeError):
        return {}
    out = {}
    for id_, d in items:
        try:
            slots = lambda key: {int(k): v for k, v in d.get(key, {}).items() if 0 <= int(k) < drums.SLOTS}      # noqa: E731
            m = Mix(d["base"], str(d["name"]), {k: v for k, v in slots("sources").items() if v in drums.BY_ID},
                    {k: max(0, min(LOUDEST, int(v))) for k, v in slots("levels").items()},
                    [int(s) for s in d.get("muted", []) if 0 <= int(s) < drums.SLOTS])
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if id_.startswith(MINE) and m.base in drums.BY_ID:
            out[id_] = m
    return out


def write_all(mixes: dict) -> str:
    return json.dumps({id_: asdict(m) for id_, m in mixes.items()})


def _unpack(bank: bytes) -> list:
    out = []
    for i in range(drums.SLOTS):
        at, units = (struct.unpack_from("<I", bank, 4 * (1 + n))[0] for n in (i, drums.SLOTS + i))
        out.append(np.frombuffer(bank, "<i2", (units * 44 >> 6) * 64, at))
    return out


@lru_cache(maxsize=None)
def _ready(id_: str) -> list:
    return _unpack(drums.load_kit(id_).samples)


@lru_cache(maxsize=2)
def _valetons(section0: bytes) -> list:
    bank = section0[OFFSET:OFFSET + drums.SAMPLE_BANK_SIZE]
    drums.verify(bank)
    return _unpack(bank)


def sound(mix: Mix, slot: int, section0: bytes) -> np.ndarray:
    """One sound of the mix, 16 bit."""
    id_, level = mix.source(slot), mix.level(slot)
    x = (_valetons(section0) if id_ == drums.VALETON else _ready(id_))[slot]
    return x if level == 100 else np.clip(np.round(x * (level / 100)), -32767, 32767).astype("<i2")


def sounds(mix: Mix, section0: bytes) -> list:
    """All 13, short enough for the pedal together."""
    out = [sound(mix, slot, section0) for slot in range(drums.SLOTS)]
    room = drums.SAMPLE_BANK_SIZE - 4 * (1 + 2 * drums.SLOTS) - drums.SLOTS * 256       # 256: each is rounded up to whole blocks
    over = sum(2 * len(x) for x in out) - room
    if over > 0:
        x = out[CRASH][:max(4410, len(out[CRASH]) - (over + 1) // 2)].astype(float)
        fade = len(x) // 2
        x[-fade:] *= np.cos(np.linspace(0, np.pi / 2, fade)) ** 2
        out[CRASH] = np.round(x).astype("<i2")
    return out


def build(mix: Mix, section0: bytes) -> drums.Kit:
    samples = drums.pack_samples([x.astype("<i2").tobytes() for x in sounds(mix, section0)])
    used = len(samples)
    samples = samples.ljust(drums.SAMPLE_BANK_SIZE, b"\0")
    drums.verify(samples)
    return drums.Kit(samples, used)


class Kits:
    """The ready kits, the player's own ones and which of them goes into the firmware."""
    CHOSEN, OWN, OLD = "options/drum_kit", "options/my_drum_kits", "options/new_drums"      # OLD: the switch up to 0.6.1, off = Valeton's sounds

    def __init__(self, settings):
        self.settings = settings
        self.own = read_all(settings.value(self.OWN, "", str))
        self.id = settings.value(self.CHOSEN, drums.USUAL if settings.value(self.OLD, True, type=bool) else drums.VALETON, str)
        if self.id not in self.own and self.id not in drums.BY_ID:
            self.id = drums.USUAL

    def mix(self, id_: str | None = None) -> Mix:
        id_ = id_ or self.id
        return self.own[id_] if id_ in self.own else Mix(id_)

    def name(self) -> str:
        return self.own[self.id].name if self.id in self.own else drums.BY_ID[self.id].name

    def state(self) -> list:
        """[name, what it is made of]: two of them tell whether a firmware file has the kit chosen now."""
        return [self.name(), json.dumps(asdict(Mix(**{**asdict(self.mix()), "name": ""})), sort_keys=True)]

    def save(self):
        self.settings.setValue(self.OWN, write_all(self.own))
        self.settings.setValue(self.CHOSEN, self.id)

    def choose(self, id_: str):
        self.id = id_
        self.save()

    def copy(self, name: str) -> str:
        """A new kit of one's own that starts as the chosen one, and is chosen now."""
        now, n = self.mix(), 1
        while f"{MINE}{n}" in self.own:
            n += 1
        self.own[f"{MINE}{n}"] = Mix(now.base, name, dict(now.sources), dict(now.levels), list(now.muted))
        self.choose(f"{MINE}{n}")
        return self.id

    def delete(self):
        """The chosen one, if it is the player's own; the kit it started from is chosen then."""
        gone = self.own.pop(self.id, None)
        if gone is not None:
            self.choose(gone.base)
