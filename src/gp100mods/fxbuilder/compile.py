"""Recipe (.ogfx JSON) <-> binary blob for the pedal, plus validation and the DSP cost.

The firmware has the same rules in C (`audio/effects/builder/fx_builder.c`); `blocks.json` is the shared table.
Blob (little endian): 16-byte header `OGFX`, u16 format_version, u16 min_engine_version, u32 total_length, u32 CRC-32
(zlib, computed with the CRC field set to 0); then sections u8 tag, u8 flags (bit 0 = required), u16 length, payload.

A switch (engine 2) is a control with "options" instead of a range; each of its maps has curve "steps" and one value per
option. Such a JSON recipe says "format": 2, so that an older app refuses it instead of dropping the names.
"""
from __future__ import annotations

import json
import math
import struct
import zlib
import unicodedata
from functools import lru_cache
from pathlib import Path

from ..i18n import tr

FORMAT_VERSION = 1                  # of the blob, and of a JSON recipe without a switch
SWITCH_FORMAT = 2                   # of a JSON recipe with a switch
SWITCH_ENGINE = 2                   # the oldest engine that runs a switch
MIN_OPTIONS, MAX_OPTIONS, OPTION_MAX = 2, 8, 7       # options of a switch, letters of an option's name (the pedal's knob box)
MAX_BLOB = 4096                     # one slot sector on the pedal
MAX_BLOCKS = 24
MAX_BUFFERS = 16
MAX_CONTROLS = 10
MAX_MAPS = 32
MAX_CURVES = 4                      # drawn curves (blocks with "points")
MAX_POINTS = 32
PITCH_FRAMES = 2304                 # the pitch block's fixed ring (18 KB), not a power of two
STUTTER_FADE = 220
TANK_FRAMES = 11264                 # the tank block's fixed ring (88 KB), not a power of two
MEMORY_BUDGET = 512 * 1024          # bytes of delay rings (delay, diffuse, multitap) one effect may use
RING_MIN_FRAMES = 256
RING_MAX_FRAMES = MEMORY_BUDGET // 8
NOTE_BEATS = [0, 4, 2, 3, 1, 1.5, 2 / 3, 0.5, 0.75, 1 / 3, 0.25, 1 / 6, 0.125]   # sync 1..12 in beats (1/1 .. 1/32)
NO_BUFFER = 0xFF
F32_MAX = (2 - 2 ** -23) * 2.0 ** 127
NAME_MAX = 12
SHORT_MAX = 6
CONTROL_NAME_MAX = 7

TAG_META, TAG_CONTROLS, TAG_BLOCKS, TAG_MAPS, TAG_CURVES, TAG_SWITCHES = 1, 2, 3, 4, 5, 6
CURVES = {"linear": 0, "exp": 1, "direct": 2, "steps": 3}
AUDIO, CONTROL = 1, 2


class Said(str):
    """An English text that can also say itself in the app's language. As a string it is English: for a chatbot, the command line, a log.
    The screen shows `shown(text)`. Values may be such texts too."""

    def __new__(cls, text: str, **values):
        if isinstance(text, Said) and not values:
            return text
        self = super().__new__(cls, text.format(**values) if values else text)
        self.text, self.values, self.parts = str(text), values, ()
        return self

    @classmethod
    def all(cls, *parts, between=" "):
        """Sentences one after the other."""
        self = cls(between.join(p for p in parts if p))
        self.parts, self.between = [p for p in parts if p], between
        return self

    @classmethod
    def named(cls, name: str, title: str):
        """`name` in English, the translated `title` on the screen."""
        self = cls(name)
        self.text = title
        return self

    def shown(self) -> str:
        return self.between.join(map(shown, self.parts)) if self.parts else tr(self.text, **{k: shown(v) for k, v in self.values.items()})


def shown(what) -> str:
    """A text, or what an error says, in the app's language."""
    if isinstance(what, BaseException):
        what = what.args[0] if what.args and isinstance(what.args[0], Said) else str(what) or type(what).__name__
    return what.shown() if isinstance(what, Said) else str(what)


def why_not(error) -> str:
    """Why a file did not open, for the screen. What Python itself says about a damaged file means nothing to a player on its own."""
    if isinstance(error, (RecipeError, OSError)):
        return shown(error)
    return tr("This is not an effect file, or it is damaged ({error}).", error=shown(error))


class RecipeError(ValueError):
    """The recipe is wrong; the message says what and where."""

    def __init__(self, text: str = "", **values):
        super().__init__(Said(text, **values))


# The pedal's font has no Cyrillic: names are spelled in Latin letters before they are stored
LATIN = {cyrillic: latin.strip("-") for cyrillic, latin in zip(
    "абвгдеёжзийклмнопрстуфхцчшщъыьэюяіїєґў",
    "a b v g d e yo zh z i y k l m n o p r s t u f h ts ch sh sch - y - e yu ya i yi ye g u".split(), strict=True)}
SIGNS = str.maketrans({"–": "-", "—": "-", "’": "'", "‘": "'", "“": '"', "”": '"', "«": '"', "»": '"'})


def plain_text(text: str) -> str:
    """The text as the pedal can show it: "Мой фузз" -> "Moy fuzz", "Höhen" -> "Hohen"; what has no Latin letters is left out."""
    text = unicodedata.normalize("NFC", str(text)).translate(SIGNS)
    out = []
    for i, ch in enumerate(text):
        latin = LATIN.get(ch.lower())
        if latin and ch.isupper():
            latin = latin.upper() if text[i - 1:i].isupper() or text[i + 1:i + 2].isupper() else latin.capitalize()
        out.append(ch if latin is None else latin)
    return "".join(ch for ch in unicodedata.normalize("NFKD", "".join(out)) if 0x20 <= ord(ch) < 0x7F).strip()


def effect_name(text: str) -> str:
    return plain_text(text)[:NAME_MAX].rstrip() or "My FX"


def short_name(name: str) -> str:
    return plain_text(name)[:SHORT_MAX] or "MyFX"


@lru_cache(maxsize=1)
def table() -> dict:
    return json.loads((Path(__file__).with_name("blocks.json")).read_text(encoding="utf-8"))


def block_by_name(name: str) -> dict:
    for b in table()["blocks"]:
        if b["name"] == name:
            return b
    raise RecipeError("unknown block type {type}", type=repr(name))


def f32(v: float) -> float:
    """A number as the pedal sees it (the blob stores float32)."""
    return struct.unpack("<f", struct.pack("<f", v))[0]


def block_by_type(type_id: int) -> dict | None:
    for b in table()["blocks"]:
        if b["type"] == type_id:
            return b
    return None


def load_ogfx(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- JSON -> normalised recipe

def _num(value, what):
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise RecipeError("{what}: not a number", what=what) from None
    if not math.isfinite(v):
        raise RecipeError("{what}: not finite", what=what)
    if abs(v) > F32_MAX:
        raise RecipeError("{what}: too large", what=what)
    return v


def _index(value, what):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value not in range(NO_BUFFER):
        raise RecipeError("{what}: {value} is not a number from 0 to {n}", what=what, value=repr(value), n=NO_BUFFER - 1)
    return int(value)


def _printable(text: str) -> bool:
    return all(" " <= c <= "~" for c in text)


def _spans(lo: float, hi: float) -> bool:
    """Is the way from lo to hi a number on the pedal? (-3e38 to 3e38 is not: the knob would give NaN)"""
    return abs(f32(hi) - f32(lo)) <= F32_MAX


def normalise_points(raw, what: str) -> list | None:
    """A drawn curve [[x, y, bend], ...] as the pedal stores it: x and y 0..65535, bend -100..100. None = nothing drawn."""
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or not 2 <= len(raw) <= MAX_POINTS:
        raise RecipeError('{what}: "points" must be a list of 2..{n} points [x, y] or [x, y, bend]', what=what, n=MAX_POINTS)
    out = []
    for n, p in enumerate(raw):
        if not isinstance(p, (list, tuple)) or not 2 <= len(p) <= 3:
            raise RecipeError("{what}: point {n} must be [x, y] or [x, y, bend]", what=what, n=n)
        x, y = (_num(v, Said("{what} point {n}", what=what, n=n)) for v in p[:2])
        bend = _num(p[2], Said("{what} point {n} bend", what=what, n=n)) if len(p) > 2 else 0.0
        if not (0 <= x <= 1 and 0 <= y <= 1 and -1 <= bend <= 1):
            raise RecipeError("{what}: point {n} is out of range (x and y go from 0 to 1, bend from -1 to 1)", what=what, n=n)
        out.append((int(x * 65535 + 0.5), int(y * 65535 + 0.5), math.floor(bend * 100 + 0.5)))
    _check_points(out, what)
    return out


def _check_points(points: list, what: str) -> None:
    if points[0][0] != 0 or points[-1][0] != 65535:
        raise RecipeError("{what}: the first point must be at x = 0 and the last at x = 1", what=what)
    if any(b[0] < a[0] for a, b in zip(points, points[1:])):
        raise RecipeError("{what}: the points must go from left to right", what=what)


def points_to_json(points: list) -> list:
    return [[round(x / 65535, 5), round(y / 65535, 5)] + ([b / 100] if b else []) for x, y, b in points]


def points_at(points: list, x: float) -> float:
    """Value 0..1 of a drawn curve (stored form) at x 0..1, like the pedal (gp100_fxb_points_at)."""
    at = min(max(x, 0.0), 1.0) * 65535
    i = 0
    while i + 1 < len(points) and points[i + 1][0] <= at:
        i += 1
    a = points[i][1] / 65535
    if i + 1 >= len(points):
        return a
    b, t, k = points[i + 1][1] / 65535, (at - points[i][0]) / (points[i + 1][0] - points[i][0]), 0.0095 * points[i][2]
    return a + (b - a) * (t / (t + (1 - t) * (1 + k) / (1 - k)))


def normalise(doc: dict) -> dict:
    """Checks the JSON and returns a dict with everything explicit (numbers for names, defaults filled in)."""
    try:
        return _normalise(doc)
    except (TypeError, AttributeError, KeyError) as e:     # a number where a list belongs, a block that is a string ...
        raise RecipeError("the recipe is not built as it should be ({error})", error=e) from None


def reachable(param: dict, switch: bool) -> bool:
    """Can a control drive this block parameter? A fixed one (a count, a note value) cannot, but a switch may set a note value:
    the delay memory then holds the longest of its options."""
    return not param.get("fixed") or (switch and param["name"] == "sync")


def _options(raw, i: int) -> list:
    if not isinstance(raw, (list, tuple)) or not MIN_OPTIONS <= len(raw) <= MAX_OPTIONS:
        raise RecipeError('control {i}: "options" must be a list of {lo}..{hi} names', i=i, lo=MIN_OPTIONS, hi=MAX_OPTIONS)
    for o in raw:
        if not isinstance(o, str) or not o or len(o) > OPTION_MAX or not _printable(o):
            raise RecipeError("control {i}: every option is a name of 1..{n} ASCII characters", i=i, n=OPTION_MAX)
    if len(set(raw)) != len(raw):
        raise RecipeError("control {i}: two options have the same name", i=i)
    return list(raw)


def _normalise(doc: dict) -> dict:
    if doc.get("format", FORMAT_VERSION) not in (FORMAT_VERSION, SWITCH_FORMAT):
        raise RecipeError("unsupported recipe format {format}", format=doc.get("format"))
    name = str(doc.get("name", ""))
    if not _printable(name):          # a file from elsewhere, or a name typed in Russian
        name = effect_name(name)
    short = str(doc.get("short", name[:SHORT_MAX]))
    if not _printable(short):
        short = short_name(short)
    if not name or len(name) > NAME_MAX:
        raise RecipeError("name must be 1..{n} characters", n=NAME_MAX)
    if not short or len(short) > SHORT_MAX:
        raise RecipeError("short name must be 1..{n} characters", n=SHORT_MAX)
    groups = table()["groups"]
    group = doc.get("group", "modulation")
    if group not in groups:
        raise RecipeError("unknown group {group}", group=repr(group))
    controls = []
    for i, c in enumerate(doc.get("controls", [])):
        cname = str(c.get("name", ""))
        if not cname or len(cname) > CONTROL_NAME_MAX or not _printable(cname):
            raise RecipeError("control {i}: name must be 1..{n} ASCII characters", i=i, n=CONTROL_NAME_MAX)
        if c.get("options") is not None:       # a switch: its value is the option's number, "min"/"max"/"unit" mean nothing
            names = _options(c["options"], i)
            df = c.get("default", 0)
            df = _num(df, Said("control {i} default", i=i))
            if not (0 <= df <= len(names) - 1 and df == int(df)):
                raise RecipeError('control {i}: "default" is the number of an option, 0..{n}', i=i, n=len(names) - 1)
            controls.append({"name": cname, "unit": 0, "min": 0.0, "max": float(len(names) - 1), "default": float(int(df)),
                             "options": names})
            continue
        unit = c.get("unit", "")
        if unit not in table()["units"]:
            raise RecipeError("control {i}: unknown unit {unit}", i=i, unit=repr(unit))
        lo, hi = _num(c.get("min", 0), Said("control {i} min", i=i)), _num(c.get("max", 99), Said("control {i} max", i=i))
        df = _num(c.get("default", lo), Said("control {i} default", i=i))
        if not f32(hi) > f32(lo) or not lo <= df <= hi:
            raise RecipeError("control {i}: need min < max and min <= default <= max", i=i)
        if not _spans(lo, hi):
            raise RecipeError("control {i}: min and max are too far apart", i=i)
        controls.append({"name": cname, "unit": table()["units"].index(unit), "min": lo, "max": hi, "default": df})
    if len(controls) > MAX_CONTROLS:
        raise RecipeError("at most {n} controls", n=MAX_CONTROLS)
    blocks = []
    for i, b in enumerate(doc.get("blocks", [])):
        spec = block_by_name(b.get("type"))
        ins = list(b.get("in", [])) + [None] * 2
        outs = list(b.get("out", [])) + [None] * 2
        params = {}
        known = {p["name"]: p for p in spec["params"]}
        for k, v in (b.get("params") or {}).items():
            if k not in known:
                raise RecipeError("{block}: unknown parameter {name}", block=_block(i, spec), name=repr(k))
            p = known[k]
            params[p["id"]] = min(max(_num(v, Said("block {i} {name}", i=i, name=k)), p["min"]), p["max"])   # clamped like the firmware does
        points = normalise_points(b.get("points"), _block(i, spec))
        if points and not spec.get("points"):
            raise RecipeError("{block} cannot have a drawn curve", block=_block(i, spec))
        blocks.append({"spec": spec, "in": [NO_BUFFER if x is None else _index(x, Said("block {i} in", i=i)) for x in ins[:2]],
                       "out": [NO_BUFFER if x is None else _index(x, Said("block {i} out", i=i)) for x in outs[:2]], "params": params, "points": points})
    if not blocks:
        raise RecipeError("a recipe needs at least one block")
    if len(blocks) > MAX_BLOCKS:
        raise RecipeError("at most {n} blocks", n=MAX_BLOCKS)
    if sum(bool(b["points"]) for b in blocks) > MAX_CURVES:
        raise RecipeError("at most {n} drawn curves in one effect", n=MAX_CURVES)
    maps = []
    for i, m in enumerate(doc.get("maps", [])):
        ctl = m.get("control")
        if isinstance(ctl, str):
            names = [c["name"] for c in controls]
            if ctl not in names:
                raise RecipeError("map {i}: no control {name}", i=i, name=repr(ctl))
            ctl = names.index(ctl)
        ctl = _index(ctl, Said("map {i} control", i=i))
        bidx = _index(m.get("block", -1), Said("map {i} block", i=i))
        if bidx >= len(blocks):
            raise RecipeError("map {i}: no block {n}", i=i, n=bidx)
        pname = m.get("param")
        pid = next((p["id"] for p in blocks[bidx]["spec"]["params"] if p["name"] == pname), None)
        if pid is None:
            raise RecipeError("map {i}: block {n} has no parameter {name}", i=i, n=bidx, name=repr(pname))
        param = next(p for p in blocks[bidx]["spec"]["params"] if p["id"] == pid)
        options = controls[ctl].get("options") if ctl < len(controls) else None
        curve = m.get("curve", "steps" if options else "linear")
        if not reachable(param, curve == "steps"):
            raise RecipeError("map {i}: {name} of {block} is a count; a knob cannot drive it", i=i, name=repr(pname),
                              block=_block(bidx, blocks[bidx]["spec"]))
        if curve not in CURVES:
            raise RecipeError("map {i}: unknown curve {name}", i=i, name=repr(curve))
        if ctl < len(controls) and (curve == "steps") != bool(options):
            raise RecipeError('map {i}: a switch needs "curve": "steps", a knob any other curve', i=i)
        ranged = curve in ("linear", "exp")
        lo = _num(m.get("min", 0), Said("map {i} min", i=i)) if ranged else 0.0
        hi = _num(m.get("max", 1), Said("map {i} max", i=i)) if ranged else 0.0
        maps.append({"control": ctl, "block": bidx, "param": pid, "curve": CURVES[curve], "min": lo, "max": hi})
        if options:
            values = m.get("values")
            if not isinstance(values, (list, tuple)) or len(values) != len(options):
                raise RecipeError('map {i}: "values" must list one number for each of the {n} options', i=i, n=len(options))
            maps[-1]["values"] = [min(max(_num(v, Said("map {i} values", i=i)), param["min"]), param["max"]) for v in values]
    if len(maps) > MAX_MAPS:
        raise RecipeError("at most {n} maps", n=MAX_MAPS)
    return {"name": name, "short": short, "group": groups.index(group), "controls": controls, "blocks": blocks,
            "maps": maps}


def _block(i: int, spec: dict) -> Said:
    return Said("block {i} ({type})", i=i, type=spec["name"])


def _check_wiring(blocks: list[dict]) -> None:
    kind = [AUDIO] + [0] * (MAX_BUFFERS - 1)
    for i, b in enumerate(blocks):
        spec = b["spec"]
        tag = _block(i, spec)
        for n, port in enumerate(spec["in"]):
            buf = b["in"][n]
            if port is None:
                if buf != NO_BUFFER:
                    raise RecipeError("{block}: input {n} does not exist", block=tag, n=n)
                continue
            kind_id = table()["kinds"][port["kind"]]
            if buf == NO_BUFFER:
                if port.get("required"):
                    raise RecipeError("{block}: input {n} must be connected", block=tag, n=n)
                continue
            if not 0 <= buf < MAX_BUFFERS or kind[buf] == 0:
                raise RecipeError("{block}: input {n} reads buffer {buffer} before anything writes it", block=tag, n=n, buffer=buf)
            if kind[buf] != kind_id:
                names = Said("audio"), Said("control")
                raise RecipeError("{block}: input {n} wants {kind} but buffer {buffer} carries {other}", block=tag, n=n, buffer=buf,
                                  kind=names[kind_id != AUDIO], other=names[kind[buf] != AUDIO])
        if b["out"][0] != NO_BUFFER and b["out"][0] == b["out"][1]:
            raise RecipeError("{block}: both outputs write the same buffer", block=tag)
        for n, port in enumerate(spec["out"]):
            buf = b["out"][n]
            if port is None:
                if buf != NO_BUFFER:
                    raise RecipeError("{block}: output {n} does not exist", block=tag, n=n)
                continue
            if buf == NO_BUFFER:
                if port.get("required"):
                    raise RecipeError("{block}: output {n} must be connected", block=tag, n=n)
                continue
            kind_id = table()["kinds"][port["kind"]]
            if not 0 <= buf < MAX_BUFFERS:
                raise RecipeError("{block}: output {n} writes buffer {buffer} (0..{last})", block=tag, n=n, buffer=buf, last=MAX_BUFFERS - 1)
            if kind[buf] not in (0, kind_id):
                raise RecipeError("{block}: buffer {buffer} cannot carry both audio and control", block=tag, buffer=buf)
            kind[buf] = kind_id


def validate(doc: dict) -> dict:
    """Raises RecipeError. Returns the normalised recipe."""
    rec = normalise(doc)
    _check_wiring(rec["blocks"])
    _check_maps_and_memory(rec)
    return rec


def _check_maps_and_memory(rec: dict) -> None:
    for i, c in enumerate(rec["controls"]):
        n = len(c.get("options") or ())
        if n and not (c["unit"] == 0 and c["min"] == 0 and c["max"] == n - 1 and c["default"] == int(c["default"])):
            raise RecipeError("control {i}: a switch goes from 0 to {n}", i=i, n=n - 1)
    for i, m in enumerate(rec["maps"]):
        if m["control"] >= len(rec["controls"]):
            raise RecipeError("map {i}: no control {name}", i=i, name=m["control"])
        options = rec["controls"][m["control"]].get("options")
        if (m["curve"] == CURVES["steps"]) != bool(options):
            raise RecipeError('map {i}: a switch needs "curve": "steps", a knob any other curve', i=i)
        if options and (len(m.get("values") or ()) != len(options) or not all(map(math.isfinite, m["values"]))):
            raise RecipeError('map {i}: "values" must list one number for each of the {n} options', i=i, n=len(options))
        if m["curve"] == CURVES["exp"] and not (f32(m["min"]) > 0 and f32(m["max"]) > 0):
            raise RecipeError("map {i}: an exponential map needs min and max above 0", i=i)
        if not _spans(m["min"], m["max"]):
            raise RecipeError("map {i}: min and max are too far apart", i=i)
    used = memory_bytes(rec)
    if used > MEMORY_BUDGET:
        rings = [(i, b["spec"], ring_frames(rec, i) * 8 // 1024) for i, b in enumerate(rec["blocks"]) if ring_frames(rec, i)]
        raise RecipeError("the delays need {used} KB of memory, at most {limit} KB: {rings}", used=used // 1024, limit=MEMORY_BUDGET // 1024,
                          rings=Said.all(*(Said("{block} {n} KB", block=_block(i, spec), n=n) for i, spec, n in rings), between=", "))


def _value(b: dict, name: str) -> float:
    """The block's parameter by name as the pedal sees it (default filled in, float32)."""
    p = next(p for p in b["spec"]["params"] if p["name"] == name)
    return f32(b["params"].get(p["id"], p["default"]))


def _reach(rec: dict, bi: int, name: str) -> float:
    """Largest value a parameter can take: its own or any knob map on it, within the block's range (like the firmware)."""
    b = rec["blocks"][bi]
    p = next(p for p in b["spec"]["params"] if p["name"] == name)
    reach = _value(b, name)
    for m in rec["maps"]:
        if m["block"] == bi and m["param"] == p["id"] and m["control"] < len(rec["controls"]):
            if m["curve"] == CURVES["steps"]:
                reach = max([reach, *map(f32, m["values"])])
            else:
                reach = max(reach, f32(rec["controls"][m["control"]]["max"]) if m["curve"] == CURVES["direct"]
                            else max(f32(m["min"]), f32(m["max"])))
    return min(max(reach, f32(p["min"])), f32(p["max"]))


def _note_reach(rec: dict, bi: int) -> tuple:
    """(the longest note in beats the block's "sync" can ask for, 0 = none; whether it can also run free). A switch can put a note
    value on it that the block's own value does not show; for a knob the ring is sized as before (note_reach in fx_builder.c)."""
    b = rec["blocks"][bi]
    pid = next(p["id"] for p in b["spec"]["params"] if p["name"] == "sync")
    values = [_value(b, "sync")]
    for m in rec["maps"]:
        if m["block"] == bi and m["param"] == pid and m["curve"] == CURVES["steps"]:
            values = [f32(v) for v in m["values"]]          # the last map wins, as on the pedal
    notes = [int(min(max(v, 0), 12) + 0.5) for v in values]
    return max(NOTE_BEATS[n] for n in notes), 0 in notes


def _ring_round_up(need: int) -> int:
    frames = RING_MIN_FRAMES
    while frames < need and frames < RING_MAX_FRAMES * 2:
        frames <<= 1
    return frames


def ring_frames(rec: dict, bi: int) -> int:
    """Stereo frames of the block's delay ring (a power of two), 0 for a block without one. Same rule as the firmware
    (gp100_fxb_ring_frames): the longest time the block can reach, plus modulation; a synced delay reserves its note at 60 BPM."""
    b = rec["blocks"][bi]
    kind = b["spec"].get("ring")
    if kind == "delay":
        mod = math.ceil(_reach(rec, bi, "mod") * 44.1)
        beats, free = _note_reach(rec, bi)
        synced = 0
        if beats:
            need = math.ceil(beats * 44100.0) + mod + 2
            synced = RING_MAX_FRAMES if need > RING_MAX_FRAMES else _ring_round_up(need)
        if not free:
            return synced
        return max(synced, _ring_round_up(math.ceil(_reach(rec, bi, "time") * 44.1) + mod + 2))
    if kind == "diffuse":
        return _ring_round_up(math.ceil(_reach(rec, bi, "time") * 44.1) + math.ceil(_reach(rec, bi, "mod") * 44.1) + 2)
    if kind == "pitch":
        return PITCH_FRAMES
    if kind == "stutter":
        beats, free = _note_reach(rec, bi)
        need = math.ceil(beats * 44100.0) if beats else 0
        if free:
            need = max(need, math.ceil(_reach(rec, bi, "length") * 44.1))
        need += STUTTER_FADE + 2
        return RING_MAX_FRAMES if need > RING_MAX_FRAMES else _ring_round_up(need)
    if kind == "tank":
        return TANK_FRAMES
    if kind == "multitap":
        taps = int(min(max(_value(b, "taps") + 0.5, 1), 4))
        longest = max(_reach(rec, bi, f"time{t + 1}") for t in range(taps))
        return _ring_round_up(math.ceil(longest * (1.5 if b["in"][1] != NO_BUFFER else 1.0) * 44.1) + 2)
    return 0


def memory_bytes(rec: dict) -> int:
    """Bytes of delay rings the recipe needs on the pedal."""
    return sum(ring_frames(rec, i) for i in range(len(rec["blocks"]))) * 8


def cost_units(doc_or_rec: dict) -> int:
    """DSP cost in the pedal's charge units: the same table as the firmware (blocks.json, tenths of a unit), rounded up."""
    rec = doc_or_rec if "spec" in (doc_or_rec.get("blocks") or [{}])[0] else normalise(doc_or_rec)
    tenths = 0
    for b in rec["blocks"]:
        tenths += b["spec"]["cost"]
        per = b["spec"].get("cost_per")
        if per:
            tenths += per["tenths"] * max(0, int(_value(b, per["param"]) + 0.5))
    return max(1, -(-tenths // 10))


# ---------------------------------------------------------------- normalised -> blob

def _section(tag: int, payload: bytes, required: bool = True) -> bytes:
    return struct.pack("<BBH", tag, 1 if required else 0, len(payload)) + payload


def min_engine(rec: dict) -> int:
    """The oldest recipe engine that can run the recipe (the highest `min_engine` of its blocks, 2 with a switch; 1 = every engine)."""
    switch = [SWITCH_ENGINE] if any(c.get("options") for c in rec["controls"]) else []
    return max([b["spec"].get("min_engine", 1) for b in rec["blocks"]] + switch + [1])


def recipe_to_blob(rec: dict, min_engine_version: int | None = None) -> bytes:
    meta = bytes([rec["group"], len(rec["name"])]) + rec["name"].encode("ascii") + \
        bytes([len(rec["short"])]) + rec["short"].encode("ascii")
    ctl = bytes([len(rec["controls"])])
    for c in rec["controls"]:
        ctl += bytes([len(c["name"])]) + c["name"].encode("ascii") + bytes([c["unit"]]) + \
            struct.pack("<fff", c["min"], c["max"], c["default"])
    blk = bytes([len(rec["blocks"])])
    for b in rec["blocks"]:
        blk += bytes([b["spec"]["type"], b["spec"]["version"], *b["in"], *b["out"], 0])
        defaults = {p["id"]: f32(p["default"]) for p in b["spec"]["params"]}
        sent = [(pid, v) for pid, v in sorted(b["params"].items()) if f32(v) != defaults[pid]]   # a default is not written
        blk = blk[:-1] + bytes([len(sent)])
        for pid, v in sent:
            blk += struct.pack("<Bf", pid, v)
    mp = bytes([len(rec["maps"])])
    for m in rec["maps"]:
        mp += struct.pack("<BBBBff", m["control"], m["block"], m["param"], m["curve"], m["min"], m["max"])
    body = _section(TAG_META, meta) + _section(TAG_CONTROLS, ctl) + _section(TAG_BLOCKS, blk) + _section(TAG_MAPS, mp)
    drawn = [(i, b["points"]) for i, b in enumerate(rec["blocks"]) if b.get("points")]
    if drawn:                                                # only then: a recipe without a drawing is the same as ever
        body += _section(TAG_CURVES, bytes([len(drawn)]) + b"".join(
            bytes([i, len(pts)]) + b"".join(struct.pack("<HHb", *p) for p in pts) for i, pts in drawn))
    switches = [(i, c["options"]) for i, c in enumerate(rec["controls"]) if c.get("options")]
    if switches:                                             # the same: only a recipe with a switch has it
        sw = bytes([len(switches)])
        for i, names in switches:
            sw += bytes([i, len(names)]) + b"".join(bytes([len(o)]) + o.encode("ascii") for o in names)
        for m in rec["maps"]:
            if m["curve"] == CURVES["steps"]:
                sw += struct.pack(f"<{len(m['values'])}f", *m["values"])
        body += _section(TAG_SWITCHES, sw)
    total = 16 + len(body)
    if total > MAX_BLOB:
        raise RecipeError("recipe is too big ({n} bytes, at most {limit})", n=total, limit=MAX_BLOB)
    head = b"OGFX" + struct.pack("<HHII", FORMAT_VERSION, min_engine(rec) if min_engine_version is None else min_engine_version, total, 0)
    crc = zlib.crc32(head + body) & 0xFFFFFFFF
    return head[:12] + struct.pack("<I", crc) + body


def compile_recipe(doc: dict) -> bytes:
    """JSON recipe -> blob. Raises RecipeError."""
    rec = validate(doc)
    return recipe_to_blob(rec)


# ---------------------------------------------------------------- blob -> recipe (mirror of the C parser)

class BlobError(RecipeError):
    pass


def parse_blob(blob: bytes) -> dict:
    """Parses a blob like the firmware does and returns the normalised recipe (raises RecipeError with the firmware's reason)."""
    if len(blob) < 16 or blob[:4] != b"OGFX":
        raise BlobError("bad magic")
    ver, min_engine, total, crc = struct.unpack_from("<HHII", blob, 4)
    if ver != FORMAT_VERSION:
        raise BlobError("unknown format version")
    if min_engine > table()["engine_version"]:
        raise BlobError("needs newer firmware")
    if total != len(blob) or total > MAX_BLOB:
        raise BlobError("bad length")
    if zlib.crc32(blob[:12] + b"\0\0\0\0" + blob[16:]) & 0xFFFFFFFF != crc:
        raise BlobError("bad crc")
    pos = 16
    sections = {}
    while pos < total:
        if pos + 4 > total:
            raise BlobError("truncated section")
        tag, flags, n = struct.unpack_from("<BBH", blob, pos)
        pos += 4
        if pos + n > total:
            raise BlobError("truncated section")
        payload = blob[pos:pos + n]
        pos += n
        if tag in (TAG_META, TAG_CONTROLS, TAG_BLOCKS, TAG_MAPS, TAG_CURVES, TAG_SWITCHES):
            if tag in sections or not n:
                raise BlobError("duplicate or empty section")
            sections[tag] = payload
        elif flags & 1:
            raise BlobError("needs newer firmware (unknown required section)")
    for tag in (TAG_META, TAG_CONTROLS, TAG_BLOCKS, TAG_MAPS):
        if tag not in sections:
            raise BlobError("missing section")
    try:
        rec = _parse_sections(sections)
    except (struct.error, IndexError):
        raise BlobError("truncated section") from None
    _check_wiring(rec["blocks"])
    _check_maps_and_memory(rec)
    return rec


def _text(raw: bytes, n: int, max_len: int) -> str:
    if not 1 <= n <= max_len or len(raw) != n or any(not 0x20 <= c <= 0x7E for c in raw):
        raise BlobError("bad text")
    return raw.decode("ascii")


def _parse_switches(sw: bytes, controls: list, maps: list, blocks: list) -> None:
    """Section 6: puts "options" on the switches and "values" on their maps (parse_switches in fx_builder.c)."""
    count, pos = sw[0], 1
    if not 1 <= count <= len(controls):
        raise BlobError("bad switch")
    for _ in range(count):
        ctl, n = sw[pos], sw[pos + 1]
        pos += 2
        if ctl >= len(controls) or "options" in controls[ctl] or not MIN_OPTIONS <= n <= MAX_OPTIONS:
            raise BlobError("bad switch")
        names = []
        for _ in range(n):
            size = sw[pos]
            names.append(_text(sw[pos + 1:pos + 1 + size], size, OPTION_MAX))
            pos += 1 + size
        if len(set(names)) != n:
            raise BlobError("bad switch")
        controls[ctl]["options"] = names
    for m in maps:
        if m["curve"] != CURVES["steps"]:
            continue
        options = controls[m["control"]].get("options")
        if not options:
            raise BlobError("bad switch")
        values = struct.unpack_from(f"<{len(options)}f", sw, pos)
        pos += 4 * len(options)
        if not all(map(math.isfinite, values)):
            raise BlobError("bad number")
        param = next(p for p in blocks[m["block"]]["spec"]["params"] if p["id"] == m["param"])
        m["values"] = [min(max(v, param["min"]), param["max"]) for v in values]
    if pos != len(sw):
        raise BlobError("bad switch")


def _parse_sections(s: dict) -> dict:
    m = s[TAG_META]
    group, nl = m[0], m[1]
    name = _text(m[2:2 + nl], nl, NAME_MAX)
    sl = m[2 + nl]
    short = _text(m[3 + nl:3 + nl + sl], sl, SHORT_MAX)
    if group >= len(table()["groups"]):
        raise BlobError("bad meta")
    c = s[TAG_CONTROLS]
    count, pos, controls = c[0], 1, []
    if count > MAX_CONTROLS:
        raise BlobError("too many controls")
    for _ in range(count):
        n = c[pos]
        cname = _text(c[pos + 1:pos + 1 + n], n, CONTROL_NAME_MAX)
        pos += 1 + n
        unit = c[pos]
        lo, hi, df = struct.unpack_from("<fff", c, pos + 1)
        pos += 13
        if unit >= len(table()["units"]) or not all(map(math.isfinite, (lo, hi, df))) or \
                not (hi > lo and lo <= df <= hi and _spans(lo, hi)):
            raise BlobError("bad control")
        controls.append({"name": cname, "unit": unit, "min": lo, "max": hi, "default": df})
    b = s[TAG_BLOCKS]
    count, pos, blocks = b[0], 1, []
    if not 1 <= count <= MAX_BLOCKS:
        raise BlobError("bad block count")
    for _ in range(count):
        tid, tver = b[pos], b[pos + 1]
        spec = block_by_type(tid)
        if spec is None or tver > spec["version"]:
            raise BlobError("needs newer firmware (unknown block)")
        ins, outs, pc = list(b[pos + 2:pos + 4]), list(b[pos + 4:pos + 6]), b[pos + 6]
        pos += 7
        params = {}
        known = {p["id"]: p for p in spec["params"]}
        for _ in range(pc):
            pid = b[pos]
            (v,) = struct.unpack_from("<f", b, pos + 1)
            pos += 5
            if not math.isfinite(v):
                raise BlobError("bad number")
            if pid in known:
                params[pid] = min(max(v, known[pid]["min"]), known[pid]["max"])   # unknown ids of a newer engine are skipped
        blocks.append({"spec": spec, "in": ins, "out": outs, "params": params, "points": None})
    mp = s[TAG_MAPS]
    count, pos, maps = mp[0], 1, []
    if count > MAX_MAPS:
        raise BlobError("too many maps")
    for _ in range(count):
        ctl, blk, par, curve, lo, hi = struct.unpack_from("<BBBBff", mp, pos)
        pos += 12
        if ctl >= len(controls) or blk >= len(blocks) or curve not in CURVES.values() or \
                not (math.isfinite(lo) and math.isfinite(hi)) or \
                par not in {p["id"] for p in blocks[blk]["spec"]["params"] if reachable(p, curve == CURVES["steps"])} or \
                (curve == CURVES["exp"] and not (lo > 0 and hi > 0)):
            raise BlobError("bad map")
        maps.append({"control": ctl, "block": blk, "param": par, "curve": curve, "min": lo, "max": hi})
    if TAG_SWITCHES in s:
        _parse_switches(s[TAG_SWITCHES], controls, maps, blocks)
    cv = s.get(TAG_CURVES, b"\0")
    count, pos = cv[0], 1
    if count > MAX_CURVES:
        raise BlobError("too many curves")
    for _ in range(count):
        blk, n = cv[pos], cv[pos + 1]
        pos += 2
        if n > MAX_POINTS:
            raise BlobError("bad curve")
        points = [struct.unpack_from("<HHb", cv, pos + 5 * k) for k in range(n)]
        pos += 5 * n
        if blk >= len(blocks) or not blocks[blk]["spec"].get("points") or blocks[blk]["points"] or n < 2 or \
                any(abs(p[2]) > 100 for p in points):
            raise BlobError("bad curve")
        _check_points(points, f"block {blk}")
        blocks[blk]["points"] = points
    return {"name": name, "short": short, "group": group, "controls": controls, "blocks": blocks, "maps": maps}


def blob_to_recipe(blob: bytes) -> dict:
    """Blob -> JSON-style recipe (for reading a slot back from the pedal)."""
    rec = parse_blob(blob)
    t = table()
    names = {v: k for k, v in CURVES.items()}
    switched = any(c.get("options") for c in rec["controls"])
    out = {"format": SWITCH_FORMAT if switched else FORMAT_VERSION, "name": rec["name"], "short": rec["short"],
           "group": t["groups"][rec["group"]],
           "controls": [{"name": c["name"], "options": list(c["options"]), "default": int(c["default"])} if c.get("options") else
                        {"name": c["name"], "unit": t["units"][c["unit"]], "min": c["min"], "max": c["max"], "default": c["default"]}
                        for c in rec["controls"]],
           "blocks": [], "maps": []}
    for b in rec["blocks"]:
        pn = {p["id"]: p["name"] for p in b["spec"]["params"]}
        out["blocks"].append({"type": b["spec"]["name"], "in": [None if x == NO_BUFFER else x for x in b["in"]],
                              "out": [None if x == NO_BUFFER else x for x in b["out"]],
                              "params": {pn[k]: v for k, v in b["params"].items()}})
        if b["points"]:
            out["blocks"][-1]["points"] = points_to_json(b["points"])
    for m in rec["maps"]:
        pn = {p["id"]: p["name"] for p in rec["blocks"][m["block"]]["spec"]["params"]}
        d = {"control": m["control"], "block": m["block"], "param": pn[m["param"]], "curve": names[m["curve"]]}
        if m["curve"] == CURVES["steps"]:
            d["values"] = list(m["values"])
        elif m["curve"] != CURVES["direct"]:
            d.update(min=m["min"], max=m["max"])
        out["maps"].append(d)
    return out
