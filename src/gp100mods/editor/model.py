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

from gp100mods.fxbuilder.compile import block_by_name
from gp100mods import finding
from gp100mods.i18n import language, tr

CABINET_FAMILY, FACTORY_CABINETS, SECOND_CABINET = 4, 40, 5     # its knob "Cab 2": 0 = off, 1..40 factory, 41..60 the user's
V15_PROTOCOL = 15            # everything new after 0.6.0
CABINET_PROTOCOL = V15_PROTOCOL    # the first protocol whose cabinets have more knobs than VOL
USER_FX_FIRST, USER_FX_COUNT, MODULATION_FAMILY = 13, 16, 6     # user effects (effect builder): Modulation algorithms 13..28
AMP_FAMILY = 2
RECORD_BYTES = 0x30E
EMPTY_NAME = "Empty"                # what the pedal calls a slot nobody has used, and what a deleted preset leaves behind
NATIVE_MAGIC_AT = 0x308
PARAMS_PER_BLOCK = 15

# How a chain is stored (storage/patch_chain.c): version 1 has 8 places of 68 bytes, version 2 packs up to 32 effects one after
# another. Up to 8 effects are always version 1.
CHAIN_AT, CHAIN_FIXED, CHAIN_PACKED = 0x0E, 1, 2
FIXED_BLOCKS, MAX_BLOCKS = 8, 32
BLOCK_START, BLOCK_SIZE = 0x20, 68
PACKED_START, CHAIN_END = 0x10, 0x240
KNOB_FLOAT = 0xE000                 # packed knob: the exact float follows

# what switches a block on and off: bits for the two footswitches, or (only for the expression pedal's block) its toe switch
FS_NONE, FS_MINUS, FS_PLUS, FS_BOTH, FS_TOE = 0, 1, 2, 3, 4
# The MIDI switches: an effect can be on one of them, 0 = none. Stored as 4 bits by block id, the even ids in the lower half.
MIDI_SWITCHES, MIDI_SWITCH_CC = 15, 102          # switch 1 is CC 102
FAMILY_CC = 48                                   # CC 48 to 56 switch all effects of one family (midi_cc.c)
MIDI_SWITCH_AT, MIDI_SWITCH_BYTES = 0x260, MAX_BLOCKS // 2


def moved_position(position: int, source: int, target: int) -> int:
    """Where the preset at `position` is after the one at `source` was moved to `target`."""
    if position == source:
        return target
    return position - (source < position <= target) + (target <= position < source)


def moves_together(count: int, rows, start: int) -> list:
    """The presets at `rows` go to `start` and the places after it, in the order they have. As few single moves (from, to) as possible: the pedal
    writes its flash for each, and where 30 presets go up by one, moving the other one does the same."""
    rows = sorted(set(rows))
    others = [i for i in range(count) if i not in set(rows)]
    wanted = others[:start] + rows + others[start:]
    best = []                                            # for each: (how many up to it can stay where they are, which one is before it)
    for i, x in enumerate(wanted):
        best.append(max(((best[j][0] + 1, j) for j in range(i) if wanted[j] < x), default=(1, None)))
    at, stay = max(range(count), key=lambda i: best[i][0], default=None), set()
    while at is not None:
        stay.add(wanted[at])
        at = best[at][1]
    now, moves = list(range(count)), []
    for before, x in zip([None, *wanted], wanted):
        if x not in stay:
            source = now.index(x)
            now.pop(source)
            target = now.index(before) + 1 if before is not None else 0
            now.insert(target, x)
            moves.append((source, target))
    return moves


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
    fixed_step: float = 0.0          # user effect knobs: knob_step()
    texts: tuple = ()                # a knob whose number says little: what the pedal shows for min, min+1, ... max
    linkable: bool = True            # the expression pedal may move it

    def synced(self) -> "Param":
        """This parameter while its Sync switch is on: a list of note values."""
        return replace(self, min=0.0, max=float(len(self.sync_choices) - 1), default=self.sync_default,
                       choices=self.sync_choices)

    @property
    def step(self) -> float:
        if self.fixed_step:
            return self.fixed_step
        whole = float(self.min).is_integer() and float(self.max).is_integer()
        return 1.0 if whole or (self.max - self.min) >= 20 else 0.1

    @property
    def decimals(self) -> int:
        return 0 if self.step >= 1 else 1 if self.step >= 0.1 else 2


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
    old_name: str = ""   # what it was called until 0.5.5: Valeton's name for Valeton's effects
    extra: bool = False  # one of our own effects that firmware older than protocol 15 does not have


def knob_step(recipe: dict, index: int) -> float:
    """One click of a user effect's knob, as on the pedal (fx_slots.c, knob_steps)."""
    c = recipe["controls"][index]
    if c.get("options"):
        return 1.0
    for m in recipe.get("maps", ()):
        if m["control"] == index and m["curve"] == "direct":
            block = block_by_name(recipe["blocks"][m["block"]]["type"])
            if any(p["name"] == m["param"] and p["unit"][:1].isdigit() for p in block["params"]):
                return 1.0          # the knob picks from a list (off/on, a shape)
    span = c["max"] - c["min"]
    whole = float(c["min"]).is_integer() and float(c["max"]).is_integer()
    return 0.01 if span <= 2 else 0.1 if span <= 20 and not whole else 1.0


def _param(p: dict) -> Param:
    sync = p.get("sync")
    extra = {} if sync is None else {"sync_slot": sync["slot"], "sync_choices": tuple(sync["choices"]),
                                     "sync_default": sync["default"]}
    return Param(p["index"], p["slot"], p["name"] or f"Param {p['index']}", p["min"], p["max"], p["default"],
                 tuple(p.get("choices", ())), texts=tuple(p.get("texts", ())), **extra)


# Knob -> hertz, from 1 to 99 (cabinet_shape.c: gp100_cabinet_low_cut_hz, gp100_cabinet_high_cut_hz)
CABINET_CUTS = {"Low Cut": lambda knob: 20 * 25 ** (knob / 99), "Hi Cut": lambda knob: 20000 * .05 ** (knob / 99)}


def cabinet_cuts(blocks) -> list:
    """[(knob's name, hertz, what the knob shows)] of the cabinets that are on, each once."""
    found = {}
    for b in blocks:
        if b.family == CABINET_FAMILY and b.enabled and b.effect:
            for p in b.effect.params:
                if p.name in CABINET_CUTS and b.value(p) > 0:
                    found[p.name, CABINET_CUTS[p.name](b.value(p)), p.texts[min(len(p.texts) - 1, round(b.value(p)))] if p.texts else ""] = True
    return list(found)


def second_cabinet(block) -> int:
    """What a cabinet block has under Cab 2 (0 = nothing, or no cabinet)."""
    if block.effect is None or block.family != CABINET_FAMILY or len(block.effect.params) <= SECOND_CABINET:
        return 0
    return round(block.value(block.effect.params[SECOND_CABINET]))


def is_user_fx(effect) -> bool:
    """One of the 16 places for effects from the Effect builder. Our own effects come behind them."""
    return effect.family == MODULATION_FAMILY and USER_FX_FIRST <= effect.index < USER_FX_FIRST + USER_FX_COUNT


class Catalog:
    def __init__(self, data: dict, origins: dict | None = None, stories: dict | None = None, popularity: dict | None = None):
        self._popularity = {tuple(map(int, place.split(":"))): i / len(places) for places in (popularity or {}).values() for i, place in enumerate(places)}
        stories = stories or {"genres": {}, "effects": {}}
        self.genres = {k: names[language()] for k, names in stories["genres"].items()}
        self.genre_names = stories["genres"]
        self.stories = {tuple(map(int, k.split(":"))): s for k, s in stories["effects"].items()}      # see story()
        self.families = [f["name"] for f in data["families"]]
        self.cpu_budget = data.get("cpu_budget", 76)           # the pedal's limit for one chain, in the same units as Effect.cost
        self.cpu_budget_usb = data.get("cpu_budget_usb", self.cpu_budget)   # the lower limit while the computer streams audio
        self.default_limits = (self.cpu_budget, self.cpu_budget_usb)
        self.cpu_next_cabinet = data["cpu_next_cabinet"]        # every cabinet after a chain's first one
        self.cpu_cabinet_knobs = [(tuple(k["slots"]), k["cost"]) for k in data.get("cpu_cabinet_knobs", ())]    # see block_costs()
        self.cpu_ref = self.cpu_budget     # 100 % in every percentage shown to people: the recommended limit, fixed even if the user lowers the limits
        self.groups = [(g["name"], [(e["family"], e["index"]) for e in g["effects"]]) for g in data.get("groups", [])]
        self._by_index, self._by_id = {}, {}
        self._group_names = {}           # (family, index) -> the titles of the groups it is in
        self.cab_names = {}              # user cab slot (1-20) -> name stored on the pedal; see label()
        self.on_pedal = None             # {(family, index)} of the effects in the connected pedal's firmware, None = not known
        self.classic = False             # the pedal shows the names until 0.5.5: so does label()
        for f in data["families"]:
            first_user = None
            for a in f["algorithms"]:
                if not a["available"] or (a["user_slot"] and f["name"] != "Cabinet"):
                    continue             # user amps (SnapTone) are not supported
                name = a["name"]
                if a["user_slot"]:       # user cab slot: "User 01".."User 20", like the pedal
                    first_user = a["index"] if first_user is None else first_user
                    name = f"User {a['index'] - first_user + 1:02d}"
                params = tuple(_param(p) for p in (f["algorithms"][0] if f["id"] == CABINET_FAMILY else a)["params"])
                if f["id"] == CABINET_FAMILY:      # each step of Cab 2 loads another cabinet: the pedal does not link it
                    params = tuple(replace(p, linkable=False) if p.index == SECOND_CABINET else p for p in params)
                origin = (origins or {}).get(f"{f['id']}:{a['index']}", {})
                e = Effect(f["id"], a["index"], a["id"], name, params, a.get("cost", 0), a.get("short") or name,
                           origin.get("gear", ""), origin.get("described", False), origin.get("stock", ""), a.get("extra", False))
                self._by_index[(f["id"], a["index"])] = e
                self._by_id[(f["id"], a["id"])] = e
        self._cabinets = {place: e for place, e in self._by_index.items() if e.family == CABINET_FAMILY}
        self.cabinet_knobs = next((e.params[1:] for e in self._cabinets.values()), ())      # behind VOL; also for a pedal with VOL alone
        for title, members in self.shelves():
            for e in members:
                self._group_names[(e.family, e.index)] = (*self._group_names.get((e.family, e.index), ()), title)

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
                params = tuple(Param(k, k, c["name"], 0.0, float(len(c["options"]) - 1), c["default"], choices=tuple(c["options"]), fixed_step=1.0)
                               if c.get("options") else Param(k, k, c["name"], c["min"], c["max"], c["default"], fixed_step=knob_step(rec, k))
                               for k, c in enumerate(rec["controls"]))
                name = rec["name"]
            cost = old.cost
            if rec is not None and "controls" in rec:
                from ..fxbuilder import cost_units
                cost = cost_units(rec)
            e = Effect(old.family, old.index, old.id, name, params, cost)
            self._by_index[(e.family, e.index)] = e
            self._by_id[(e.family, e.id)] = e

    def set_pedal(self, present, protocol: int):
        """What the connected pedal has: its answer (protocol 15), or everything but the effects that came with that protocol."""
        self.on_pedal = set(present) if present is not None else None if protocol >= V15_PROTOCOL else \
            {place for place, e in self._by_index.items() if not e.extra}
        self._cabinet_knobs(protocol >= CABINET_PROTOCOL)

    def _cabinet_knobs(self, all_of_them: bool):
        """Before protocol 15 a cabinet had VOL alone."""
        for place, full in self._cabinets.items():
            e = full if all_of_them else replace(full, params=full.params[:1])
            self._by_index[place] = self._by_id[(e.family, e.id)] = e

    def missing(self, effect) -> bool:
        """The connected pedal's firmware was made without this effect: a block with it lets the sound through."""
        return effect is not None and self.on_pedal is not None and (effect.family, effect.index) not in self.on_pedal

    # Cabinets that are one recording under two names in Valeton's bank (docs/user-irs.md): {the one the lists leave out: the one they show}.
    # Which name is the true one the file does not tell; the better known one stays.
    TWINS = {(4, 12): (4, 18), (4, 25): (4, 27)}

    def is_twin(self, effect) -> bool:
        """Another name for a sound that is in the list already. Presets with it keep it."""
        other = self._by_index.get(self.TWINS.get((effect.family, effect.index)))
        return other is not None and not self.missing(other)

    def user_fx_effects(self) -> list:
        """The user effects (effect builder) stored on the pedal, filled slots only: they are Modulation algorithms 13..28."""
        return [e for e in self.effects(MODULATION_FAMILY) if is_user_fx(e) and not self.is_free_user_fx(e)]

    def is_free_user_fx(self, effect) -> bool:
        return is_user_fx(effect) and effect.name in ("(empty)", "(bad FX)", "Newer FW", "Bad FX")

    def label(self, effect) -> str:
        """What to show for an effect: a user cab slot shows the name of the impulse response stored in it."""
        if effect.family == 4 and effect.name.startswith("User "):
            return self.cab_names.get(int(effect.name[5:])) or effect.name
        return effect.old_name if self.classic and effect.old_name else effect.name

    def short_label(self, effect) -> str:
        """Up to five characters, like the card in the pedal's chain."""
        if not (self.classic and effect.old_name):
            return effect.short
        name = effect.old_name
        if len(name) > 5 and (name[-1].isdigit() or name[-2].isdigit()):
            return name[:3] + name[-2:]
        return name[:5]

    def about(self, effect) -> str:
        """One or two sentences: what the effect is modelled on, and its name until 0.5.5."""
        text = []
        if effect.described:
            text.append(tr("Modelled on: {gear}, as far as Valeton's description tells.", gear=effect.gear))
        elif effect.gear:
            text.append(tr("Modelled on: {gear}.", gear=effect.gear))
        if effect.old_name and self.classic:
            text.append(tr("Its other name: {name}.", name=effect.name))
        elif effect.old_name:
            own = (effect.family, effect.index) in {(e.family, e.index) for e in self.og_effects()}
            text.append(tr("Its old name: {name}.", name=effect.old_name) if own else tr("Valeton calls it: {name}.", name=effect.old_name))
        return " ".join(text)

    def story(self, effect) -> dict:
        """What there is to tell about an effect (data/effect_stories.json): "genres" (keys of `genres`), "sound" and "use" (a hint) are our own words, "known" and "heard"
        (who played the original, on which album) have a source each. In "heard", "like" is an example of that kind of sound for
        an effect without a named original, and "with" the device when it was another one than the effect is modelled on. Two channels of one amplifier share the last two. {} for one without a story."""
        own = self.stories.get((effect.family, effect.index), {}) if effect else {}
        other = self.stories.get(tuple(map(int, own["same_as"].split(":"))), {}) if "same_as" in own else {}
        return {**{k: v for k, v in other.items() if k in ("known", "heard")}, **own}

    def _searchable(self, effect) -> list:
        """[(weight, what it is, text)] for finding.find()."""
        story = self.story(effect)
        out = [(100, "name", self.label(effect)), (100, "name", effect.name), (95, "name", effect.old_name), (70, "name", effect.gear), (60, "name", effect.short)]
        out += [(96, "group", g) for g in self._group_names.get((effect.family, effect.index), ())]
        out += [(45, "artist", f"{h['who']} {h['on']}") for h in story.get("heard", ())]
        out += [(40, "genre", name) for g in story.get("genres", ()) for name in self.genre_names.get(g, {}).values()]
        out += [(25, "sound", text) for text in story.get("sound", {}).values()]
        return [x for x in out if x[2]]

    def search(self, effects, query: str) -> finding.Found:
        """The effects a query means, the best first; `Hit.key` is the effect. By any of its names, new or old, its group, who played the original, a
        genre or a word about its sound. Of what an artist played the amplifiers come first, and those with a song or an album. Who writes the name of an
        effect does not mean a player or a song with that word: "NAM" is not "My Name Is Jonas"."""
        found = finding.find([(e, self._searchable(e)) for e in effects], query)
        artist_order = {AMP_FAMILY: 0, 1: 1}
        if any(h.kind == "name" and h.points >= 95 for h in found.hits):
            found.hits[:] = [h for h in found.hits if h.kind != "artist"]
        found.hits.sort(key=lambda h: (-round(h.points), *((artist_order.get(h.key.family, 2), h.text.endswith(" ")) if h.kind == "artist" else (0, 0))))
        return found

    def matches(self, effect, query: str) -> bool:
        return bool(finding.find([(effect, self._searchable(effect))], query, guess=False).hits)

    def listed(self, effect) -> bool:
        """Is it in one of the pedal's groups? Two boosters are in two families, and the groups have each of them once."""
        return (effect.family, effect.index) in self._group_names

    def popularity(self, effect) -> float:
        """0 = what most guitarists use in its group, 1 = hardly anybody (data/effect_popularity.json); one's own effects and cabinets come last."""
        return self._popularity.get((effect.family, effect.index), 2)

    def group(self, effect) -> str:
        """The title of the group an effect belongs to. OpenGP100's own effects are in two: this is the one named after what they do."""
        titles = [title for title, members in self.shelves() if effect in members]
        return next((t for t in titles if t != "OpenGP100"), titles[0] if titles else self.families[effect.family])

    # The groups as the signal usually runs through them. OpenGP100 is no stage of a chain, so it comes last.
    USER_FX = tr("User effects")             # made in the effect builder; always listed, so people find where their own effects go
    CHAIN_ORDER = ("Dynamics", "Wah", "Pitch", "Drive", "Amp", "Cabinet", "Tone", "Modulation", "Delay", "Reverb", "OpenGP100")

    def shelves(self) -> list:
        """[(title, [Effect])]: the groups of the pedal's own effect list, in the order of a usual chain (a group this app does not
        know comes at the end)."""
        titles = {"OG100": "OpenGP100", "AMP": "Amp", "Cab": "Cabinet"}
        place = {title: i for i, title in enumerate(self.CHAIN_ORDER)}
        shelves = [(titles.get(name, name), [self._by_index[m] for m in members if m in self._by_index])
                   for name, members in self.groups if name != "User"]
        if self.classic:                                      # the pedal sorts its list by the names it shows
            shelves = [(title, sorted(effects, key=lambda e: self.label(e).lower())) for title, effects in shelves]
        return sorted(shelves, key=lambda shelf: place.get(shelf[0], len(place))) + [(self.USER_FX, self.user_fx_effects())]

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

    def cabinet_knobs_cost(self, block, links=()) -> int:
        """What a cabinet costs more with its other knobs in use. A knob on the expression pedal counts also while it is at 0."""
        moved = {p.slot for p in block.effect.params for link in links if (link.block_id, link.parameter) == (block.id, p.index)}
        return sum(cost for slots, cost in self.cpu_cabinet_knobs if any(block.values[s] or s in moved for s in slots))

    def block_costs(self, chain, links=()) -> list:
        """What the pedal charges for each effect of a chain (None = an unknown effect, charged nothing here). `chain`: effects, or
        Blocks: then the knobs of their cabinets count too. `links`: the preset's expression links.
        A second NAM is charged the whole budget, like the firmware does: only one NAM can run. Only the first cabinet
        runs from the pedal's fast memory, the next ones cost more."""
        costs, nam_seen, cabinet_seen = [], False, False
        for item in chain:
            e = item.effect if isinstance(item, Block) else item
            is_nam = e is not None and e.family == 0 and e.name == "NAM"
            is_cabinet = e is not None and e.family == 4
            costs.append(0 if e is None or self.missing(e) else self.cpu_budget if is_nam and nam_seen
                         else self.cpu_next_cabinet if is_cabinet and cabinet_seen else e.cost)
            if is_cabinet and costs[-1] and isinstance(item, Block):
                costs[-1] += self.cabinet_knobs_cost(item, links)
            nam_seen |= is_nam
            cabinet_seen |= is_cabinet
        return costs

    def chain_cost(self, chain, links=()) -> int:
        """What the pedal charges for a chain of these effects or Blocks."""
        return sum(self.block_costs(chain, links))


@lru_cache(maxsize=1)
def catalog() -> Catalog:
    data = Path(__file__).resolve().parent.parent / "data"
    return Catalog(json.loads((data / "opengp100_params.json").read_text(encoding="utf-8")),
                   json.loads((data / "effect_origins.json").read_text(encoding="utf-8")),
                   json.loads((data / "effect_stories.json").read_text(encoding="utf-8")),
                   json.loads((data / "effect_popularity.json").read_text(encoding="utf-8")))


@dataclass
class Block:
    id: int
    family: int
    algorithm_id: int
    enabled: bool
    values: list                       # 15 floats, by storage slot
    effect: Effect | None = None       # None = an effect this app does not know
    footswitch: int = FS_NONE
    midi_switch: int = 0               # 1 to MIDI_SWITCHES, 0 = none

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


def _float32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]          # what the pedal's float holds


def knob_value(word: int) -> float:
    number = (word & 0x3FFF) - (0x4000 if word & 0x2000 else 0)
    scale = word >> 14
    return _float32(number / (100.0, 10.0, 1.0)[scale]) if scale < 3 else number * 10.0


def _pack_knob(value: float) -> bytes:
    """Two bytes when they give back exactly this float, else KNOB_FLOAT and the float (user_data_v1.py: knob_word)."""
    bits = struct.pack("<f", value)
    if math.isfinite(value):
        for index, scale in enumerate((100.0, 10.0, 1.0, 0.1)):
            scaled = _float32(value) * scale
            if abs(scaled) > 8191.5:
                continue
            number = max(-8191, min(8191, int(scaled + (-0.5 if scaled < 0 else 0.5))))
            word = index << 14 | number & 0x3FFF
            if struct.pack("<f", knob_value(word)) == bits:
                return struct.pack("<H", word)
    return struct.pack("<H", KNOB_FLOAT) + bits


FORK_GROUPS = (0x00000000, 0x01000000, 0x03000000, 0x04000000, 0x05000000, 0x07000000, 0x08000000,
               0x0A000000, 0x0A100000, 0x0B000000, 0x0C000000, 0x0F000000, 0x4F470000)


@lru_cache(maxsize=1)
def _algorithm_ids() -> frozenset:
    return frozenset(catalog()._by_id)


def _read_fork_chain(record, count) -> list | None:
    """A chain of more than 8 effects from a preset file or backup of 0.11 to 0.17 of DmytroNikitchenko's fork (patch_chain.c,
    gp100_patch_import). None = it is not one: every algorithm id must exist, so the two forms cannot be mixed up."""
    o, blocks, known = PACKED_START, [], _algorithm_ids()
    for _ in range(count):
        flags, kind, group, low = record[o:o + 4]
        n = kind >> 4
        if group >= len(FORK_GROUPS) or o + 4 + 2 * n > CHAIN_END or ((kind & 15) - 1, FORK_GROUPS[group] | low) not in known:
            return None
        values = [_float32((v - 10000) / 10) for v in struct.unpack_from(f"<{n}H", record, o + 4)]
        blocks.append(Block(flags & 31, (kind & 15) - 1, FORK_GROUPS[group] | low, bool(flags & 32),
                            values + [0.0] * (PARAMS_PER_BLOCK - n), None, flags >> 6))
        o += 4 + 2 * n
    return blocks if not any(record[o:CHAIN_END]) and len({b.id for b in blocks}) == count else None


def read_chain(record) -> list:
    """The effects of a record in signal order, as Blocks without their Effect. ValueError = not a chain."""
    blocks = _stored_chain(record)
    for block in blocks:
        block.midi_switch = record[MIDI_SWITCH_AT + block.id // 2] >> block.id % 2 * 4 & 15
        if block.family == CABINET_FAMILY:
            drop_cabinet_leftovers(block.values)
    return blocks


def drop_cabinet_leftovers(values: list):
    """A cabinet's places behind VOL can hold anything in presets from before it had more knobs (converted Valeton files: 65535 and the
    like), some of it possible by chance. One value that no knob can have gives it away: then none of them counts. As the pedal reads it."""
    knobs = catalog().cabinet_knobs
    if any(not k.min <= values[k.slot] <= k.max for k in knobs):
        for k in knobs:
            values[k.slot] = 0.0


def _stored_chain(record) -> list:
    """read_chain() as the record says."""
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
    if version != CHAIN_PACKED or not FIXED_BLOCKS < count <= MAX_BLOCKS:
        raise ValueError(tr("unsupported chain"))
    if (old := _read_fork_chain(record, count)) is not None:
        return old
    o = PACKED_START
    try:
        for _ in range(count):
            kind, flags, algorithm_id = struct.unpack_from("<2BI", record, o)
            o += 6
            values = [0.0] * PARAMS_PER_BLOCK
            for i in range(kind >> 4):
                word = struct.unpack_from("<H", record, o)[0]
                o += 2
                if word == KNOB_FLOAT:
                    values[i] = struct.unpack_from("<f", record, o)[0]
                    o += 4
                else:
                    values[i] = knob_value(word)
            if not kind & 15 or o > CHAIN_END:
                raise ValueError(tr("unsupported chain"))
            blocks.append(Block(flags >> 3, (kind & 15) - 1, algorithm_id, bool(flags & 1), values, None, flags >> 1 & 3))
    except struct.error as error:
        raise ValueError(tr("unsupported chain")) from error
    if len({b.id for b in blocks}) != count:
        raise ValueError(tr("unsupported chain"))
    return blocks


def write_chain(record: bytearray, blocks) -> dict:
    """Store these Blocks in a record like the pedal does: up to 8 of them in their fixed places (they keep their ids, unless the chain
    was packed or an id does not fit: then they become 0, 1, 2 ...), more of them packed. -> {id: the id it got}. ValueError = no room."""
    if len(blocks) > MAX_BLOCKS or len({b.id for b in blocks}) != len(blocks):
        raise ValueError("too many effects")
    area = bytearray(CHAIN_END - PACKED_START)
    ids = {b.id: b.id for b in blocks}
    packed = len(blocks) > FIXED_BLOCKS
    if not packed:
        if record[CHAIN_AT] == CHAIN_PACKED or any(b.id >= FIXED_BLOCKS for b in blocks):
            ids = {b.id: i for i, b in enumerate(blocks)}
        for position, b in enumerate(blocks):
            area[position] = ids[b.id]
            struct.pack_into("<2B2xI15f", area, BLOCK_START - PACKED_START + BLOCK_SIZE * ids[b.id], b.family + 1,
                             (b.footswitch & 3) << 1 | int(b.enabled), b.algorithm_id, *b.values)
    else:
        data = bytearray()
        for b in blocks:
            count = max((i + 1 for i, v in enumerate(b.values) if struct.pack("<f", v) != bytes(4)), default=0)
            data += struct.pack("<2BI", b.family + 1 | count << 4, int(b.enabled) | (b.footswitch & 3) << 1 | b.id << 3, b.algorithm_id)
            for v in b.values[:count]:
                data += _pack_knob(v)
        if len(data) > len(area):
            raise ValueError("no room in this preset")
        area[:len(data)] = data
    record[CHAIN_AT:CHAIN_AT + 2] = bytes([CHAIN_PACKED if packed else CHAIN_FIXED, len(blocks)])
    record[PACKED_START:CHAIN_END] = area
    record[MIDI_SWITCH_AT:MIDI_SWITCH_AT + MIDI_SWITCH_BYTES] = bytes(MIDI_SWITCH_BYTES)
    for b in blocks:
        record[MIDI_SWITCH_AT + ids[b.id] // 2] |= b.midi_switch << ids[b.id] % 2 * 4
    return ids


EXP_START = CHAIN_END
EXP_TAG = 0xA1
EXP_BYTES = 12
EXP_TOE_SWITCH = 3          # in the expression record: number + 1 of the link whose effect the toe switch also switches on and off, 0 = none
EXPRESSION_LINKS = 3        # knobs the pedal can move at once (protocol 15; before that 1)
EXP_MORE_START, EXP_MORE_BYTES, EXP_MORE_LINKED = EXP_START + EXP_BYTES, 10, 0x80      # the other links: block id | 0x80, knob, heel, toe


@dataclass
class Expression:
    block_id: int
    parameter: int        # parameter index (what SET_PARAM takes)
    heel: float
    toe: float


PEDAL_VOLUME_AT, PEDAL_MOVES_VOLUME, PEDAL_LEAVES_VOLUME = 0x29E, (0.0, 99.0), (99.0, 99.0)       # Global > EXP Setting > VOL Range
PEDAL_MOVES_AT = 0x282                              # 0 = the volume, 1 = the linked knobs: a hard press on the toe goes from one to the other
VOLUME_BEFORE_AT = 0x284                            # Global > EXP Setting > Position: 1 = Pre


@dataclass
class Patch:
    name: str
    tempo: int
    level: int
    blocks: list = field(default_factory=list)      # in signal order
    links: list = field(default_factory=list)       # Expression: the knobs the expression pedal moves
    pedal_volume: tuple = (0.0, 99.0)               # the volume with the expression pedal's heel down, and with its toe down
    volume_before: bool = False                     # that volume is before the effects, like the guitar's own, not behind them
    pedal_on_knobs: bool = False                    # the pedal moves the linked knobs now, not the volume

    @property
    def expression(self) -> Expression | None:
        """The first link, for what knows only one."""
        return self.links[0] if self.links else None

    def links_of(self, block_id: int) -> list:
        return [x for x in self.links if x.block_id == block_id]

    def link_number(self, block_id: int, parameter: int) -> int | None:
        """Which link moves this knob, None = no one."""
        return next((i for i, x in enumerate(self.links) if (x.block_id, x.parameter) == (block_id, parameter)), None)

    @property
    def pedal_moves_volume(self) -> bool:
        return self.pedal_volume != PEDAL_LEAVES_VOLUME


def pedal_way(stands: dict) -> float | None:
    """How far the expression pedal is down, 0 = heel, 1 = toe, from Client.pedal(): the firmware's gp100_expression_runtime_normalize_adc()."""
    heel, toe = stands["heel"] + 3, stands["toe"]
    if heel >= toe:
        return None
    return (min(max(stands["now"], heel), toe) - heel) * 255 // (toe - heel) / 255


def pedal_value(link: Expression, way: float, param) -> float:
    """Where the pedal holds a linked knob: the firmware's apply_link()."""
    value = link.heel + (link.toe - link.heel) * way
    if param.min == 0 and param.max <= 10:
        value = float(int(value + .5))
    return min(max(value, param.min), param.max)


class NotNative(ValueError):
    pass


def read_links(record) -> list:
    """The Expression links of a record, like the firmware's gp100_patch_expression_at()."""
    if record[EXP_START] != EXP_TAG:
        return []
    links = [Expression(record[EXP_START + 1], record[EXP_START + 2], *struct.unpack_from("<ff", record, EXP_START + 4))]
    for o in range(EXP_MORE_START, EXP_MORE_START + EXP_MORE_BYTES * (EXPRESSION_LINKS - 1), EXP_MORE_BYTES):
        if not record[o] & EXP_MORE_LINKED:
            break
        links.append(Expression(record[o] & ~EXP_MORE_LINKED, record[o + 1], *struct.unpack_from("<ff", record, o + 2)))
    return links


def write_links(record: bytearray, links, toe_block=None):
    """Store up to EXPRESSION_LINKS links. `toe_block`: the id of the effect that the toe switch switches, None = none."""
    if len(links) > EXPRESSION_LINKS:
        raise ValueError("too many expression links")
    record[EXP_START:EXP_MORE_START + EXP_MORE_BYTES * (EXPRESSION_LINKS - 1)] = bytes(EXP_BYTES + EXP_MORE_BYTES * (EXPRESSION_LINKS - 1))
    for i, x in enumerate(links):
        if i == 0:
            struct.pack_into("<4B2f", record, EXP_START, EXP_TAG, x.block_id, x.parameter, 0, x.heel, x.toe)
        else:
            struct.pack_into("<2B2f", record, EXP_MORE_START + EXP_MORE_BYTES * (i - 1), x.block_id | EXP_MORE_LINKED, x.parameter, x.heel, x.toe)
    record[EXP_START + EXP_TOE_SWITCH] = next((i + 1 for i, x in enumerate(links) if x.block_id == toe_block), 0)


def parse_record(record: bytes, cat: Catalog | None = None) -> Patch:
    cat = cat or catalog()
    if len(record) != RECORD_BYTES:
        raise ValueError(tr("a preset record is 782 bytes"))
    if record[NATIVE_MAGIC_AT:NATIVE_MAGIC_AT + 2] != b"OG":
        raise NotNative(tr("This is not an OpenGP100 preset."))
    blocks = read_chain(record)
    patch = Patch(record[2:14].split(b"\0")[0].decode("ascii", "replace"), *struct.unpack_from("<HH", record, 0x272))
    patch.pedal_volume = struct.unpack_from("<ff", record, PEDAL_VOLUME_AT)
    patch.volume_before = struct.unpack_from("<H", record, VOLUME_BEFORE_AT)[0] == 1
    patch.links = read_links(record)
    patch.pedal_on_knobs = bool(patch.links) and struct.unpack_from("<H", record, PEDAL_MOVES_AT)[0] == 1
    switched = record[EXP_START + EXP_TOE_SWITCH]
    toe_block = patch.links[switched - 1].block_id if 0 < switched <= len(patch.links) else None
    for block in blocks:
        block.effect = cat.by_id(block.family, block.algorithm_id)
        if block.footswitch == FS_NONE and block.id == toe_block:
            block.footswitch = FS_TOE                    # the same rule as the firmware's read_block()
        patch.blocks.append(block)
    return patch
