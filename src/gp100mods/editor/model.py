"""What the Editor knows about a patch: the effect/parameter table (made from the firmware by
firmware/opengp100/sources/tools/dump_effect_catalog.c), what each effect is modelled on (data/effect_origins.json, from
Valeton's manuals) and a reader for the pedal's 782-byte preset record."""
from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

from gp100mods.i18n import tr

RECORD_BYTES = 0x30E
EMPTY_NAME = "Empty"                # what the pedal calls a slot nobody has used, and what a deleted preset leaves behind
NATIVE_MAGIC_AT = 0x308
PARAMS_PER_BLOCK = 15

# How a chain is stored (storage/patch_chain.c explains it): version 1 has 8 places of 68 bytes, version 2 packs up to 32
# effects one after another. A chain that fits version 1 is stored as version 1, so firmware before 0.11.0 can load it.
CHAIN_AT, CHAIN_FIXED, CHAIN_PACKED = 0x0E, 1, 2
FIXED_BLOCKS, MAX_BLOCKS = 8, 32
BLOCK_START, BLOCK_SIZE = 0x20, 68
PACKED_START, CHAIN_END = 0x10, 0x240
PACKED_ZERO = 10000                 # a value is stored as 10 x value + this
ALGORITHM_GROUPS = (0x00000000, 0x01000000, 0x03000000, 0x04000000, 0x05000000, 0x07000000, 0x08000000,
                    0x0A000000, 0x0A100000, 0x0B000000, 0x0C000000, 0x0F000000, 0x4F470000)
UNKNOWN_ALGORITHM = 0xFFFFFFFF      # stored by a later firmware with a group this app does not know

# what switches a block on and off: bits for the two footswitches, or (only for the expression pedal's block) its toe switch
FS_NONE, FS_MINUS, FS_PLUS, FS_BOTH, FS_TOE = 0, 1, 2, 3, 4


def is_empty_name(name: str) -> bool:
    """Does a slot with this name look unused? The pedal sends "" for a slot without a stored preset."""
    return name in ("", EMPTY_NAME)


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
    short: str = ""      # its name in the pedal's chain
    gear: str = ""       # the device it is modelled on, in full
    described: bool = False     # that device is not named in Valeton's manual, only described
    old_name: str = ""   # what it was called before 0.11.0: Valeton's name for Valeton's effects


def _param(p: dict) -> Param:
    sync = p.get("sync")
    extra = {} if sync is None else {"sync_slot": sync["slot"], "sync_choices": tuple(sync["choices"]),
                                     "sync_default": sync["default"]}
    return Param(p["index"], p["slot"], p["name"] or f"Param {p['index']}", p["min"], p["max"], p["default"],
                 tuple(p.get("choices", ())), **extra)


def _squeeze(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalnum())


class Catalog:
    def __init__(self, data: dict, origins: dict | None = None):
        self.families = [f["name"] for f in data["families"]]
        self.cpu_budget = data.get("cpu_budget", 76)           # the pedal's limit for one chain, in the same units as Effect.cost
        self.cpu_budget_usb = data.get("cpu_budget_usb", self.cpu_budget)   # the lower limit while the computer streams audio
        self.default_limits = (self.cpu_budget, self.cpu_budget_usb)
        self.cpu_next_cabinet = data["cpu_next_cabinet"]        # every cabinet after a chain's first one
        self.cpu_ref = self.cpu_budget     # 100 % in every percentage shown to people: the recommended limit, fixed even if the user lowers the limits
        self.groups = [(g["name"], [(e["family"], e["index"]) for e in g["effects"]]) for g in data.get("groups", [])]
        self._by_index, self._by_id = {}, {}
        self._group_names = {}           # (family, index) -> the groups it is in, squeezed: "amp"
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
                origin = (origins or {}).get(f"{f['id']}:{a['index']}", {})
                e = Effect(f["id"], a["index"], a["id"], name, params, a.get("cost", 0), a.get("short") or name,
                           origin.get("gear", ""), origin.get("described", False), origin.get("stock", ""))
                self._by_index[(f["id"], a["index"])] = e
                self._by_id[(f["id"], a["id"])] = e
        for title, members in self.shelves():
            for e in members:
                self._group_names[(e.family, e.index)] = self._group_names.get((e.family, e.index), "") + " " + _squeeze(title)

    def label(self, effect) -> str:
        """What to show for an effect: a user cab slot shows the name of the impulse response stored in it."""
        if effect.family == 4 and effect.name.startswith("User "):
            return self.cab_names.get(int(effect.name[5:])) or effect.name
        return effect.name

    def about(self, effect) -> str:
        """One or two sentences: what the effect is modelled on, and its name before 0.11.0."""
        text = []
        if effect.described:
            text.append(tr("Modelled on: {gear}, as far as Valeton's description tells.", gear=effect.gear))
        elif effect.gear:
            text.append(tr("Modelled on: {gear}.", gear=effect.gear))
        if effect.old_name:
            own = (effect.family, effect.index) in {(e.family, e.index) for e in self.og_effects()}
            text.append(tr("Its old name: {name}.", name=effect.old_name) if own else tr("Valeton calls it: {name}.", name=effect.old_name))
        return " ".join(text)

    def matches(self, effect, query: str) -> bool:
        """Every word of the query is in one of the effect's names, new or old, or starts the name of its group. Case, spaces and signs do not count: "ts 808",
        "TS808" and "ts-808" are the same."""
        names = [_squeeze(n) for n in (self.label(effect), effect.name, effect.short, effect.gear, effect.old_name)]
        groups = self._group_names.get((effect.family, effect.index), "").split()
        return all(any(word in n for n in names) or any(g.startswith(word) for g in groups) for word in map(_squeeze, query.split()))

    def listed(self, effect) -> bool:
        """Is it in one of the pedal's groups? Two boosters are in two families, and the groups have each of them once."""
        return (effect.family, effect.index) in self._group_names

    def group(self, effect) -> str:
        """The title of the group an effect belongs to. OpenGP100's own effects are in two: this is the one named after what they do."""
        titles = [title for title, members in self.shelves() if effect in members]
        return next((t for t in titles if t != "OpenGP100"), titles[0] if titles else self.families[effect.family])

    # The groups as the signal usually runs through them. OpenGP100 is no stage of a chain, so it comes last.
    CHAIN_ORDER = ("Dynamics", "Wah", "Pitch", "Drive", "Amp", "Cabinet", "Tone", "Modulation", "Delay", "Reverb", "OpenGP100")

    def shelves(self) -> list:
        """[(title, [Effect])]: the groups of the pedal's own effect list, in the order of a usual chain (a group this app does not
        know comes at the end)."""
        titles = {"OG100": "OpenGP100", "AMP": "Amp", "Cab": "Cabinet"}
        place = {title: i for i, title in enumerate(self.CHAIN_ORDER)}
        return sorted(((titles.get(name, name), [self._by_index[m] for m in members if m in self._by_index])
                       for name, members in self.groups), key=lambda shelf: place.get(shelf[0], len(place)))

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
        return [e for e in self.effects(family) if (e.family, e.index) not in og or (e.family, e.index) in others]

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
    data = Path(__file__).resolve().parent.parent / "data"
    return Catalog(json.loads((data / "opengp100_params.json").read_text(encoding="utf-8")),
                   json.loads((data / "effect_origins.json").read_text(encoding="utf-8")))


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


def read_chain(record) -> list:
    """The effects of a record in signal order, as Blocks without their Effect. ValueError = not a chain."""
    version, count = record[CHAIN_AT], record[CHAIN_AT + 1]
    blocks = []
    if version == CHAIN_FIXED and count <= FIXED_BLOCKS:
        for block_id in record[PACKED_START:PACKED_START + count]:
            if block_id >= FIXED_BLOCKS:
                raise ValueError(tr("unsupported chain"))
            o = BLOCK_START + BLOCK_SIZE * block_id
            flags, algorithm_id = record[o + 1], struct.unpack_from("<I", record, o + 4)[0]
            blocks.append(Block(block_id, record[o] - 1, algorithm_id, bool(flags & 1),
                                list(struct.unpack_from("<15f", record, o + 8)), None, flags >> 1))
        return blocks
    if version != CHAIN_PACKED or count > MAX_BLOCKS:
        raise ValueError(tr("unsupported chain"))
    o = PACKED_START
    for _ in range(count):
        flags, kind, group, low = record[o:o + 4]
        n = kind >> 4
        if not kind & 15 or o + 4 + 2 * n > CHAIN_END:
            raise ValueError(tr("unsupported chain"))
        # the pedal counts in binary32: the nearest one to the decimal, as in the firmware
        values = struct.unpack(f"<{n}f", struct.pack(f"<{n}f", *((v - PACKED_ZERO) / 10 for v in struct.unpack_from(f"<{n}H", record, o + 4))))
        blocks.append(Block(flags & 31, (kind & 15) - 1,
                            ALGORITHM_GROUPS[group] | low if group < len(ALGORITHM_GROUPS) else UNKNOWN_ALGORITHM,
                            bool(flags & 32), list(values) + [0.0] * (PARAMS_PER_BLOCK - n), None, flags >> 6))
        o += 4 + 2 * n
    if len({b.id for b in blocks}) != count:
        raise ValueError(tr("unsupported chain"))
    return blocks


def write_chain(record: bytearray, blocks, packed: bool | None = None) -> dict:
    """Store these Blocks in a record like the pedal's flash holds them: version 1 when they fit. `packed` = True: version 2 for
    any number. -> {id: the id it got}: version 1 has no ids above 7. ValueError = no room, or an effect that cannot be stored."""
    packed = len(blocks) > FIXED_BLOCKS if packed is None else packed
    if len(blocks) > MAX_BLOCKS or len({b.id for b in blocks}) != len(blocks):
        raise ValueError("too many effects")
    area = bytearray(CHAIN_END - PACKED_START)
    ids = {b.id: b.id for b in blocks}
    if not packed:
        for b in blocks:
            if b.id >= FIXED_BLOCKS:
                ids[b.id] = next(i for i in range(FIXED_BLOCKS) if i not in ids.values())
        for position, b in enumerate(blocks):
            area[position] = ids[b.id]
            struct.pack_into("<2B2xI15f", area, BLOCK_START - PACKED_START + BLOCK_SIZE * ids[b.id], b.family + 1,
                             (b.footswitch & 3) << 1 | int(b.enabled), b.algorithm_id, *b.values)
    else:
        data = bytearray()
        for b in blocks:
            group, low = b.algorithm_id & ~0xFF, b.algorithm_id & 0xFF
            if group not in ALGORITHM_GROUPS or b.id >= MAX_BLOCKS:
                raise ValueError("this effect cannot be stored in a preset with more than 8 effects")
            n = max([i + 1 for i, v in enumerate(b.values) if v] + [p.slot + 1 for p in (b.effect.params if b.effect else ())], default=0)
            data += bytes([b.id | int(b.enabled) << 5 | (b.footswitch & 3) << 6, (b.family + 1) | n << 4,
                             ALGORITHM_GROUPS.index(group), low])
            data += struct.pack(f"<{n}H", *(max(0, min(0xFFFF, math.floor(v * 10 + 0.5) + PACKED_ZERO)) for v in b.values[:n]))
        if len(data) > len(area):
            raise ValueError("no room in this preset")
        area[:len(data)] = data
    record[CHAIN_AT:CHAIN_AT + 2] = bytes([CHAIN_PACKED if packed else CHAIN_FIXED, len(blocks)])
    record[PACKED_START:CHAIN_END] = area
    return ids


EXP_START = CHAIN_END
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


def parse_record(record: bytes, cat: Catalog | None = None) -> Patch:
    cat = cat or catalog()
    if len(record) != RECORD_BYTES:
        raise ValueError(tr("a preset record is 782 bytes"))
    if record[NATIVE_MAGIC_AT:NATIVE_MAGIC_AT + 2] != b"OG":
        raise NotNative(tr("This preset is not an OpenGP100 patch."))
    blocks = read_chain(record)
    patch = Patch(record[2:14].split(b"\0")[0].decode("ascii", "replace"), *struct.unpack_from("<HH", record, 0x272))
    for block in blocks:
        block.effect = cat.by_id(block.family, block.algorithm_id)
        if (block.footswitch == FS_NONE and record[EXP_START] == EXP_TAG and record[EXP_START + 1] == block.id
                and record[EXP_START + EXP_TOE_SWITCH] == 1):
            block.footswitch = FS_TOE                    # the same rule as the firmware's read_block()
        patch.blocks.append(block)
    if record[EXP_START] == EXP_TAG:
        heel, toe = struct.unpack_from("<ff", record, EXP_START + 4)
        patch.expression = Expression(record[EXP_START + 1], record[EXP_START + 2], heel, toe)
    return patch
