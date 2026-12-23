"""What the Editor knows about a patch: the effect/parameter table (made from the firmware by
firmware/opengp100/sources/tools/dump_effect_catalog.c) and a reader for the pedal's 782-byte preset record."""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

USER_FX_FIRST, USER_FX_COUNT, MODULATION_FAMILY = 13, 16, 6     # user effects (effect builder): Modulation algorithms 13..28
RECORD_BYTES = 0x30E
NATIVE_MAGIC_AT = 0x308
BLOCK_START, BLOCK_SIZE, MAX_BLOCKS = 0x20, 68, 32
SHORT_CHAIN = 8                      # up to here one fixed BLOCK_SIZE place per block (chain version 1), else packed (2)
PACKED_START, PACKED_END = 0x10, 0x240
KNOB_FLOAT = 0xE000                  # packed knob: the exact float follows
PARAMS_PER_BLOCK = 15

# what switches a block on and off: bits for the two footswitches, or (only for the expression pedal's block) its toe switch
FS_NONE, FS_MINUS, FS_PLUS, FS_BOTH, FS_TOE = 0, 1, 2, 3, 4


@dataclass(frozen=True)
class Param:
    index: int           # what SET_PARAM takes
    slot: int            # where the value sits in the record
    name: str
    min: float
    max: float
    default: float
    choices: tuple = ()              # a switch or list on the pedal: its text for min, min+1, ... max (() = a knob)
    sync_slot: int | None = None     # a Sync switch in this slot turns the parameter into the note values below
    sync_choices: tuple = ()
    sync_default: float = 0.0

    def synced(self) -> "Param":
        """This parameter while its Sync switch is on: a list of note values."""
        return replace(self, min=0.0, max=float(len(self.sync_choices) - 1), default=self.sync_default,
                       choices=self.sync_choices)

    @property
    def step(self) -> float:
        whole = float(self.min).is_integer() and float(self.max).is_integer()
        return 1.0 if whole or (self.max - self.min) >= 20 else 0.1

    @property
    def decimals(self) -> int:
        return 0 if self.step >= 1 else 1


@dataclass(frozen=True)
class Effect:
    family: int
    index: int           # algorithm index inside its family (what REPLACE_BLOCK takes)
    id: int
    name: str
    params: tuple
    cost: int = 0        # what the pedal charges this effect against the chain's budget (see Catalog.cpu_budget)


def _param(p: dict) -> Param:
    sync = p.get("sync")
    extra = {} if sync is None else {"sync_slot": sync["slot"], "sync_choices": tuple(sync["choices"]),
                                     "sync_default": sync["default"]}
    return Param(p["index"], p["slot"], p["name"] or f"Param {p['index']}", p["min"], p["max"], p["default"],
                 tuple(p.get("choices", ())), **extra)


class Catalog:
    def __init__(self, data: dict):
        self.families = [f["name"] for f in data["families"]]
        self.cpu_budget = data.get("cpu_budget", 76)           # the pedal's limit for one chain, in the same units as Effect.cost
        self.cpu_budget_usb = data.get("cpu_budget_usb", self.cpu_budget)   # the lower limit while the computer streams audio
        self.default_limits = (self.cpu_budget, self.cpu_budget_usb)
        self.cpu_next_cabinet = data["cpu_next_cabinet"]        # every cabinet after a chain's first one
        self.cpu_ref = self.cpu_budget     # 100 % in every percentage shown to people: the recommended limit, fixed even if the user lowers the limits
        self.groups = [(g["name"], [(e["family"], e["index"]) for e in g["effects"]]) for g in data.get("groups", [])]
        self._by_index, self._by_id = {}, {}
        self.cab_names = {}              # user cab slot (1-20) -> name stored on the pedal; see label()
        for f in data["families"]:
            first_user = None
            for a in f["algorithms"]:
                if not a["available"] or (a["user_slot"] and f["name"] != "Cabinet"):
                    continue             # user amps (SnapTone) are not supported
                name = a["name"]
                if a["user_slot"]:       # user cab slot: "User 01".."User 20", like the pedal
                    first_user = a["index"] if first_user is None else first_user
                    name = f"User {a['index'] - first_user + 1:02d}"
                params = tuple(_param(p) for p in a["params"])
                e = Effect(f["id"], a["index"], a["id"], name, params, a.get("cost", 0))
                self._by_index[(f["id"], a["index"])] = e
                self._by_id[(f["id"], a["id"])] = e

    def set_user_fx(self, slots: dict):
        """The user effects stored on the pedal (effect builder): {slot 0-15: recipe dict from blob_to_recipe, or {"name": text} for
        a slot the pedal refuses, or None for an empty one}. Names and knob ranges come from the recipe, like the pedal does."""
        for i in range(USER_FX_COUNT):
            old = self._by_index.get((MODULATION_FAMILY, USER_FX_FIRST + i))
            if old is None:
                continue
            rec = slots.get(i)
            if rec is None:
                params, name = (Param(0, 0, "-", 0, 99, 0),), "(empty)"
            elif "controls" not in rec:
                params, name = (Param(0, 0, "-", 0, 99, 0),), rec.get("name") or "(bad FX)"
            else:
                params = tuple(Param(k, k, c["name"], c["min"], c["max"], c["default"]) for k, c in enumerate(rec["controls"]))
                name = rec["name"]
            cost = old.cost
            if rec is not None and "controls" in rec:
                from ..fxbuilder import cost_units
                cost = cost_units(rec)
            e = Effect(old.family, old.index, old.id, name, params, cost)
            self._by_index[(e.family, e.index)] = e
            self._by_id[(e.family, e.id)] = e

    def user_fx_effects(self) -> list:
        """The user effects (effect builder) stored on the pedal, filled slots only: they are Modulation algorithms 13..28."""
        return [e for e in self.effects(MODULATION_FAMILY) if e.index >= USER_FX_FIRST and not self.is_free_user_fx(e)]

    def is_free_user_fx(self, effect) -> bool:
        return effect.family == MODULATION_FAMILY and effect.index >= USER_FX_FIRST and effect.name in ("(empty)", "(bad FX)", "Newer FW", "Bad FX")

    def label(self, effect) -> str:
        """What to show for an effect: a user cab slot shows the name of the impulse response stored in it."""
        if effect.family == 4 and effect.name.startswith("User "):
            return self.cab_names.get(int(effect.name[5:])) or effect.name
        return effect.name

    def by_id(self, family: int, algorithm_id: int) -> Effect | None:
        return self._by_id.get((family, algorithm_id))

    def effects(self, family: int) -> list:
        return sorted((e for (f, _), e in self._by_index.items() if f == family), key=lambda e: e.index)

    def og_effects(self) -> list:
        """The pedal's OG100 group (OpenGP100's own effects), in the pedal's order. Shown to the user as "OpenGP100"."""
        group = next((members for name, members in self.groups if name == "OG100"), [])
        return [self._by_index[m] for m in group if m in self._by_index]

    def family_effects(self, family: int) -> list:
        """`effects(family)` without the ones that live in the OpenGP100 group only (NAM)."""
        others = {m for name, members in self.groups if name != "OG100" for m in members}
        og = {(e.family, e.index) for e in self.og_effects()}
        return [e for e in self.effects(family) if ((e.family, e.index) not in og or (e.family, e.index) in others) and not self.is_free_user_fx(e)]

    def percent(self, cost: int) -> int:
        """A cost as a share of the recommended limit, for people (100 = full at the recommended limit; stays put when the user lowers the limits)."""
        return round(100 * cost / self.cpu_ref) if self.cpu_ref else 0

    def block_costs(self, effects) -> list:
        """What the pedal charges for each effect of a chain (None = an unknown effect, charged nothing here).
        A second NAM is charged the whole budget, like the firmware does: only one NAM can run. Only the first cabinet
        runs from the pedal's fast memory, the next ones cost more."""
        costs, nam_seen, cabinet_seen = [], False, False
        for e in effects:
            is_nam = e is not None and e.family == 0 and e.name == "NAM"
            is_cabinet = e is not None and e.family == 4
            costs.append(0 if e is None else self.cpu_budget if is_nam and nam_seen
                         else self.cpu_next_cabinet if is_cabinet and cabinet_seen else e.cost)
            nam_seen |= is_nam
            cabinet_seen |= is_cabinet
        return costs

    def chain_cost(self, effects) -> int:
        """What the pedal charges for a chain of these effects."""
        return sum(self.block_costs(effects))


@lru_cache(maxsize=1)
def catalog() -> Catalog:
    path = Path(__file__).resolve().parent.parent / "data" / "opengp100_params.json"
    return Catalog(json.loads(path.read_text()))


@dataclass
class Block:
    id: int
    family: int
    algorithm_id: int
    enabled: bool
    values: list                       # 15 floats, by storage slot
    effect: Effect | None = None       # None = an effect this app does not know
    footswitch: int = FS_NONE

    def value(self, param: Param) -> float:
        return self.values[param.slot]

    def view(self, param: Param) -> Param:
        """The parameter as it behaves right now (its range depends on the Sync switch, if it has one). The switch is on
        from 0.5, as the firmware reads it (an expression pedal can leave 0.7 there)."""
        if param.sync_slot is not None and self.values[param.sync_slot] >= 0.5:
            return param.synced()
        return param

    def synced_by(self, param: Param) -> list:
        """The parameters that change their meaning when `param` (a Sync switch) is flipped."""
        return [p for p in self.effect.params if p.sync_slot == param.slot] if self.effect else []


EXP_START = BLOCK_START + SHORT_CHAIN * BLOCK_SIZE
EXP_TAG = 0xA1
EXP_TOE_SWITCH = 3          # in the expression record: 1 = the toe switch also switches the linked effect on and off


@dataclass
class Expression:
    block_id: int
    parameter: int        # parameter index (what SET_PARAM takes)
    heel: float
    toe: float


@dataclass
class Patch:
    name: str
    tempo: int
    level: int
    blocks: list = field(default_factory=list)      # in signal order
    expression: Expression | None = None


class NotNative(ValueError):
    pass


def _fixed_blocks(record: bytes):
    """(id, family, flags, algorithm id, 15 values) of each block of a version 1 chain, in signal order."""
    for block_id in record[16:16 + record[15]]:
        o = BLOCK_START + BLOCK_SIZE * block_id
        yield (block_id, record[o] - 1, record[o + 1], struct.unpack_from("<I", record, o + 4)[0],
               list(struct.unpack_from("<15f", record, o + 8)))


def knob_value(word: int) -> float:
    number = (word & 0x3FFF) - (0x4000 if word & 0x2000 else 0)
    scale = word >> 14
    value = number / (100.0, 10.0, 1.0)[scale] if scale < 3 else number * 10.0
    return struct.unpack("<f", struct.pack("<f", value))[0]          # what the pedal's float holds


def _packed_blocks(record: bytes):
    """The same for a version 2 chain (storage/patch_chain.c; tools/user_data_v1.py writes it too)."""
    o = PACKED_START
    try:
        for _ in range(record[15]):
            family, count = (record[o] & 15) - 1, record[o] >> 4
            flags, block_id = record[o + 1] & 7, record[o + 1] >> 3
            algorithm_id = struct.unpack_from("<I", record, o + 2)[0]
            o += 6
            values = [0.0] * PARAMS_PER_BLOCK
            for i in range(count):
                word = struct.unpack_from("<H", record, o)[0]
                o += 2
                if word == KNOB_FLOAT:
                    values[i] = struct.unpack_from("<f", record, o)[0]
                    o += 4
                else:
                    values[i] = knob_value(word)
            if family < 0 or o > PACKED_END:
                raise ValueError("unsupported chain")
            yield block_id, family, flags, algorithm_id, values
    except (IndexError, struct.error) as error:
        raise ValueError("unsupported chain") from error


def parse_record(record: bytes, cat: Catalog | None = None) -> Patch:
    cat = cat or catalog()
    if len(record) != RECORD_BYTES:
        raise ValueError("a preset record is 782 bytes")
    if record[NATIVE_MAGIC_AT:NATIVE_MAGIC_AT + 2] != b"OG":
        raise NotNative("This preset is not an OpenGP100 patch.")
    version, count = record[14], record[15]
    if not (version == 1 and count <= SHORT_CHAIN or version == 2 and SHORT_CHAIN < count <= MAX_BLOCKS):
        raise ValueError("unsupported chain")
    patch = Patch(record[2:14].split(b"\0")[0].decode("ascii", "replace"), *struct.unpack_from("<HH", record, 0x272))
    for block_id, family, flags, algorithm_id, values in (_packed_blocks if version == 2 else _fixed_blocks)(record):
        footswitch = flags >> 1
        if (footswitch == FS_NONE and record[EXP_START] == EXP_TAG and record[EXP_START + 1] == block_id
                and record[EXP_START + EXP_TOE_SWITCH] == 1):
            footswitch = FS_TOE                          # the same rule as the firmware's read_block()
        patch.blocks.append(Block(block_id, family, algorithm_id, bool(flags & 1), values, cat.by_id(family, algorithm_id),
                                  footswitch))
    if record[EXP_START] == EXP_TAG:
        heel, toe = struct.unpack_from("<ff", record, EXP_START + 4)
        patch.expression = Expression(record[EXP_START + 1], record[EXP_START + 2], heel, toe)
    return patch
