"""Recipe (.ogfx JSON) <-> binary blob for the pedal, plus validation and the DSP cost.

The firmware has the same rules in C (`audio/effects/builder/fx_builder.c`); `blocks.json` is the shared table.
Blob (little endian): 16-byte header `OGFX`, u16 format_version, u16 min_engine_version, u32 total_length, u32 CRC-32
(zlib, computed with the CRC field set to 0); then sections u8 tag, u8 flags (bit 0 = required), u16 length, payload.
"""
from __future__ import annotations

import json
import math
import struct
import zlib
from functools import lru_cache
from pathlib import Path

FORMAT_VERSION = 1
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

TAG_META, TAG_CONTROLS, TAG_BLOCKS, TAG_MAPS, TAG_CURVES = 1, 2, 3, 4, 5
CURVES = {"linear": 0, "exp": 1, "direct": 2}
AUDIO, CONTROL = 1, 2


class RecipeError(ValueError):
    """The recipe is wrong; the message says what and where."""


@lru_cache(maxsize=1)
def table() -> dict:
    return json.loads((Path(__file__).with_name("blocks.json")).read_text(encoding="utf-8"))


def block_by_name(name: str) -> dict:
    for b in table()["blocks"]:
        if b["name"] == name:
            return b
    raise RecipeError(f"unknown block type {name!r}")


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
        raise RecipeError(f"{what}: not a number") from None
    if not math.isfinite(v):
        raise RecipeError(f"{what}: not finite")
    if abs(v) > F32_MAX:
        raise RecipeError(f"{what}: too large")
    return v


def _index(value, what):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value not in range(NO_BUFFER):
        raise RecipeError(f"{what}: {value!r} is not a number from 0 to {NO_BUFFER - 1}")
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
        raise RecipeError(f'{what}: "points" must be a list of 2..{MAX_POINTS} points [x, y] or [x, y, bend]')
    out = []
    for n, p in enumerate(raw):
        if not isinstance(p, (list, tuple)) or not 2 <= len(p) <= 3:
            raise RecipeError(f"{what}: point {n} must be [x, y] or [x, y, bend]")
        x, y = (_num(v, f"{what} point {n}") for v in p[:2])
        bend = _num(p[2], f"{what} point {n} bend") if len(p) > 2 else 0.0
        if not (0 <= x <= 1 and 0 <= y <= 1 and -1 <= bend <= 1):
            raise RecipeError(f"{what}: point {n} is out of range (x and y go from 0 to 1, bend from -1 to 1)")
        out.append((int(x * 65535 + 0.5), int(y * 65535 + 0.5), math.floor(bend * 100 + 0.5)))
    _check_points(out, what)
    return out


def _check_points(points: list, what: str) -> None:
    if points[0][0] != 0 or points[-1][0] != 65535:
        raise RecipeError(f"{what}: the first point must be at x = 0 and the last at x = 1")
    if any(b[0] < a[0] for a, b in zip(points, points[1:])):
        raise RecipeError(f"{what}: the points must go from left to right")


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
        raise RecipeError(f"the recipe is not built as it should be ({e})") from None


def _normalise(doc: dict) -> dict:
    if doc.get("format", FORMAT_VERSION) != FORMAT_VERSION:
        raise RecipeError(f"unsupported recipe format {doc.get('format')}")
    name = str(doc.get("name", ""))
    short = str(doc.get("short", name[:SHORT_MAX]))
    if not name or len(name) > NAME_MAX or not _printable(name):
        raise RecipeError(f"name must be 1..{NAME_MAX} ASCII characters")
    if not short or len(short) > SHORT_MAX or not _printable(short):
        raise RecipeError(f"short name must be 1..{SHORT_MAX} ASCII characters")
    groups = table()["groups"]
    group = doc.get("group", "modulation")
    if group not in groups:
        raise RecipeError(f"unknown group {group!r}")
    controls = []
    for i, c in enumerate(doc.get("controls", [])):
        cname = str(c.get("name", ""))
        if not cname or len(cname) > CONTROL_NAME_MAX or not _printable(cname):
            raise RecipeError(f"control {i}: name must be 1..{CONTROL_NAME_MAX} ASCII characters")
        unit = c.get("unit", "")
        if unit not in table()["units"]:
            raise RecipeError(f"control {i}: unknown unit {unit!r}")
        lo, hi = _num(c.get("min", 0), f"control {i} min"), _num(c.get("max", 99), f"control {i} max")
        df = _num(c.get("default", lo), f"control {i} default")
        if not f32(hi) > f32(lo) or not lo <= df <= hi:
            raise RecipeError(f"control {i}: need min < max and min <= default <= max")
        if not _spans(lo, hi):
            raise RecipeError(f"control {i}: min and max are too far apart")
        controls.append({"name": cname, "unit": table()["units"].index(unit), "min": lo, "max": hi, "default": df})
    if len(controls) > MAX_CONTROLS:
        raise RecipeError(f"at most {MAX_CONTROLS} controls")
    blocks = []
    for i, b in enumerate(doc.get("blocks", [])):
        spec = block_by_name(b.get("type"))
        ins = list(b.get("in", [])) + [None] * 2
        outs = list(b.get("out", [])) + [None] * 2
        params = {}
        known = {p["name"]: p for p in spec["params"]}
        for k, v in (b.get("params") or {}).items():
            if k not in known:
                raise RecipeError(f"block {i} ({spec['name']}): unknown parameter {k!r}")
            p = known[k]
            params[p["id"]] = min(max(_num(v, f"block {i} {k}"), p["min"]), p["max"])   # clamped like the firmware does
        points = normalise_points(b.get("points"), f"block {i} ({spec['name']})")
        if points and not spec.get("points"):
            raise RecipeError(f"block {i} ({spec['name']}) cannot have a drawn curve")
        blocks.append({"spec": spec, "in": [NO_BUFFER if x is None else _index(x, f"block {i} in") for x in ins[:2]],
                       "out": [NO_BUFFER if x is None else _index(x, f"block {i} out") for x in outs[:2]], "params": params, "points": points})
    if not blocks:
        raise RecipeError("a recipe needs at least one block")
    if len(blocks) > MAX_BLOCKS:
        raise RecipeError(f"at most {MAX_BLOCKS} blocks")
    if sum(bool(b["points"]) for b in blocks) > MAX_CURVES:
        raise RecipeError(f"at most {MAX_CURVES} drawn curves in one effect")
    maps = []
    for i, m in enumerate(doc.get("maps", [])):
        ctl = m.get("control")
        if isinstance(ctl, str):
            names = [c["name"] for c in controls]
            if ctl not in names:
                raise RecipeError(f"map {i}: no control {ctl!r}")
            ctl = names.index(ctl)
        ctl = _index(ctl, f"map {i} control")
        bidx = _index(m.get("block", -1), f"map {i} block")
        if bidx >= len(blocks):
            raise RecipeError(f"map {i}: no block {bidx}")
        pname = m.get("param")
        pid = next((p["id"] for p in blocks[bidx]["spec"]["params"] if p["name"] == pname), None)
        if pid is None:
            raise RecipeError(f"map {i}: block {bidx} has no parameter {pname!r}")
        if next(p for p in blocks[bidx]["spec"]["params"] if p["id"] == pid).get("fixed"):
            raise RecipeError(f"map {i}: {pname!r} of block {bidx} ({blocks[bidx]['spec']['name']}) is a count; a knob cannot drive it")
        curve = m.get("curve", "linear")
        if curve not in CURVES:
            raise RecipeError(f"map {i}: unknown curve {curve!r}")
        lo = _num(m.get("min", 0), f"map {i} min") if curve != "direct" else 0.0
        hi = _num(m.get("max", 1), f"map {i} max") if curve != "direct" else 0.0
        maps.append({"control": ctl, "block": bidx, "param": pid, "curve": CURVES[curve], "min": lo, "max": hi})
    if len(maps) > MAX_MAPS:
        raise RecipeError(f"at most {MAX_MAPS} maps")
    return {"name": name, "short": short, "group": groups.index(group), "controls": controls, "blocks": blocks,
            "maps": maps}


def _check_wiring(blocks: list[dict]) -> None:
    kind = [AUDIO] + [0] * (MAX_BUFFERS - 1)
    for i, b in enumerate(blocks):
        spec = b["spec"]
        tag = f"block {i} ({spec['name']})"
        for n, port in enumerate(spec["in"]):
            buf = b["in"][n]
            if port is None:
                if buf != NO_BUFFER:
                    raise RecipeError(f"{tag}: input {n} does not exist")
                continue
            kind_id = table()["kinds"][port["kind"]]
            if buf == NO_BUFFER:
                if port.get("required"):
                    raise RecipeError(f"{tag}: input {n} must be connected")
                continue
            if not 0 <= buf < MAX_BUFFERS or kind[buf] == 0:
                raise RecipeError(f"{tag}: input {n} reads buffer {buf} before anything writes it")
            if kind[buf] != kind_id:
                raise RecipeError(f"{tag}: input {n} wants {port['kind']} but buffer {buf} carries "
                                  f"{'audio' if kind[buf] == AUDIO else 'control'}")
        if b["out"][0] != NO_BUFFER and b["out"][0] == b["out"][1]:
            raise RecipeError(f"{tag}: both outputs write the same buffer")
        for n, port in enumerate(spec["out"]):
            buf = b["out"][n]
            if port is None:
                if buf != NO_BUFFER:
                    raise RecipeError(f"{tag}: output {n} does not exist")
                continue
            if buf == NO_BUFFER:
                if port.get("required"):
                    raise RecipeError(f"{tag}: output {n} must be connected")
                continue
            kind_id = table()["kinds"][port["kind"]]
            if not 0 <= buf < MAX_BUFFERS:
                raise RecipeError(f"{tag}: output {n} writes buffer {buf} (0..{MAX_BUFFERS - 1})")
            if kind[buf] not in (0, kind_id):
                raise RecipeError(f"{tag}: buffer {buf} cannot carry both audio and control")
            kind[buf] = kind_id


def validate(doc: dict) -> dict:
    """Raises RecipeError. Returns the normalised recipe."""
    rec = normalise(doc)
    _check_wiring(rec["blocks"])
    _check_maps_and_memory(rec)
    return rec


def _check_maps_and_memory(rec: dict) -> None:
    for i, m in enumerate(rec["maps"]):
        if m["control"] >= len(rec["controls"]):
            raise RecipeError(f"map {i}: no control {m['control']}")
        if m["curve"] == CURVES["exp"] and not (f32(m["min"]) > 0 and f32(m["max"]) > 0):
            raise RecipeError(f"map {i}: an exponential map needs min and max above 0")
        if not _spans(m["min"], m["max"]):
            raise RecipeError(f"map {i}: min and max are too far apart")
    used = memory_bytes(rec)
    if used > MEMORY_BUDGET:
        rings = ", ".join(f"block {i} ({b['spec']['name']}) {ring_frames(rec, i) * 8 // 1024} KB"
                          for i, b in enumerate(rec["blocks"]) if ring_frames(rec, i))
        raise RecipeError(f"the delays need {used // 1024} KB of memory, at most {MEMORY_BUDGET // 1024} KB: {rings}")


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
            reach = max(reach, f32(rec["controls"][m["control"]]["max"]) if m["curve"] == CURVES["direct"]
                        else max(f32(m["min"]), f32(m["max"])))
    return min(max(reach, f32(p["min"])), f32(p["max"]))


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
        sync = int(min(max(_value(b, "sync"), 0), 12) + 0.5)
        if sync:
            need = math.ceil(NOTE_BEATS[sync] * 44100.0) + mod + 2
            return RING_MAX_FRAMES if need > RING_MAX_FRAMES else _ring_round_up(need)
        return _ring_round_up(math.ceil(_reach(rec, bi, "time") * 44.1) + mod + 2)
    if kind == "diffuse":
        return _ring_round_up(math.ceil(_reach(rec, bi, "time") * 44.1) + math.ceil(_reach(rec, bi, "mod") * 44.1) + 2)
    if kind == "pitch":
        return PITCH_FRAMES
    if kind == "stutter":
        sync = int(min(max(_value(b, "sync"), 0), 12) + 0.5)
        need = (math.ceil(NOTE_BEATS[sync] * 44100.0) if sync else math.ceil(_reach(rec, bi, "length") * 44.1)) + STUTTER_FADE + 2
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
    """The oldest recipe engine that can run the recipe (the highest `min_engine` of its blocks; 1 = every engine)."""
    return max([b["spec"].get("min_engine", 1) for b in rec["blocks"]] + [1])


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
    total = 16 + len(body)
    if total > MAX_BLOB:
        raise RecipeError(f"recipe is too big ({total} bytes, at most {MAX_BLOB})")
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
        if tag in (TAG_META, TAG_CONTROLS, TAG_BLOCKS, TAG_MAPS, TAG_CURVES):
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
                par not in {p["id"] for p in blocks[blk]["spec"]["params"] if not p.get("fixed")} or \
                (curve == CURVES["exp"] and not (lo > 0 and hi > 0)):
            raise BlobError("bad map")
        maps.append({"control": ctl, "block": blk, "param": par, "curve": curve, "min": lo, "max": hi})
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
    out = {"format": FORMAT_VERSION, "name": rec["name"], "short": rec["short"], "group": t["groups"][rec["group"]],
           "controls": [{"name": c["name"], "unit": t["units"][c["unit"]], "min": c["min"], "max": c["max"],
                         "default": c["default"]} for c in rec["controls"]],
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
        if m["curve"] != CURVES["direct"]:
            d.update(min=m["min"], max=m["max"])
        out["maps"].append(d)
    return out
