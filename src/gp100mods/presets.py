"""Valeton editor presets (.prst) -> OpenGP100 factory presets.

A .prst file is XML: one <presets> element per preset, each with nine <Effect> elements (one per effect family) plus the
footswitch and expression-pedal assignments. OpenGP100 has its own preset format (storage/patch_chain.c in its source): a
0x30E-byte record holding up to 32 blocks in any order. Switched-off blocks that no footswitch can turn on are left out; if a
preset needs more processing power than the pedal has, the least audible blocks are dropped and reported as warnings.

The converted records travel inside the update file as a "GPPR" block (app/factory_presets.h in the firmware) placed right
after the boot-animation area. A slot shows its factory preset until you save something there.
"""
from __future__ import annotations

import functools
import json
import re
import struct
import zlib
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from .editor import model
from .i18n import tr, trn

RECORD_SIZE = 0x30E
CRC_OFFSET = 0x30A
HEADER_BYTES = 0x20
MAX_PRESETS = 99
NAME_BYTES, AUTHOR_BYTES, NOTES_BYTES = 12, 20, 50
MAGIC, VERSION = b"GPPR", 1

FAMILIES = ("PRE", "DST", "AMP", "NR", "CAB", "EQ", "MOD", "DLY", "RVB")      # record order
NONE = 0xFFFF


class PresetError(ValueError):
    pass


@dataclass
class Preset:
    name: str
    record: bytes
    author: str = ""
    warnings: list = field(default_factory=list)


def _num(el, key, default=0.0):
    v = el.get(key)
    if v is None or v == "":
        return default
    try:
        return float(v)
    except ValueError:
        raise PresetError(tr("{key}={value} is not a number", key=key, value=repr(v))) from None


def _text(s: str, size: int) -> bytes:
    """ASCII, at most size-1 bytes (the field is NUL-terminated)."""
    return s.encode("ascii", "replace")[:size - 1]


# ---- OpenGP100's own preset ("patch") format -------------------------------------------------------------------------
# Instead of Valeton's fixed nine-slot chain, an OpenGP100 preset is a list of blocks in any order (storage/patch_chain.c).
# The numbers below mirror that file.
CHAIN_HEADER, MAX_BLOCKS, EXP_START = model.CHAIN_AT, model.MAX_BLOCKS, model.EXP_START
COMMON_START = 0x272
DSP_BYTES = 14 * 1024 * 1024
FOOTSWITCH_BITS = (1, 2)                       # FS1, FS2: a block with that bit is toggled by the footswitch

# When a preset does not fit, blocks are given up in this order (least audible first).
_DROP_ORDER = (5, 3, 0, 6, 8, 7, 1)             # EQ, NR, PRE, MOD, RVB, DLY, DST


@functools.lru_cache(maxsize=1)
def catalog() -> dict:
    return json.loads((Path(__file__).resolve().parent / "data" / "opengp100_catalog.json").read_text())


# A block the pedal refuses whatever else the preset holds (patch_chain.c: CPU_NEVER_FITS).
_NEVER_FITS = 255


@functools.lru_cache(maxsize=1)
def _cpu_table() -> tuple:
    """The standalone CPU limit and the charge of each (family, algorithm index), in the firmware's units (10,000 cycles
    per 64-frame block). Read from the table the firmware itself dumps (opengp100_params.json, written by
    tools/dump_effect_catalog.c from storage/patch_chain.c), so the two cannot drift apart."""
    data = json.loads((Path(__file__).resolve().parent / "data" / "opengp100_params.json").read_text())
    costs = {(f["id"], a["index"]): a["cost"] for f in data["families"] for a in f["algorithms"]}
    return data["cpu_budget"], costs, data["cpu_next_cabinet"]


def _cost(fam, alg):
    costs = _cpu_table()[1]
    if fam == 4:
        return costs[(4, 0)]                    # one cabinet charge, whatever the IR
    if fam == 2 and alg >= sum(1 for f, _ in costs if f == 2):
        return 35                               # amp profiles past the table
    return costs.get((fam, alg), _NEVER_FITS)


def _chain_cost(blocks) -> int:
    """What the pedal charges for these blocks: only the first cabinet runs from its fast memory."""
    cabinets = sum(b["fam"] == 4 for b in blocks)
    extra = max(0, cabinets - 1) * (_cpu_table()[2] - _cost(4, 0))
    return sum(_cost(b["fam"], b["alg"]) for b in blocks) + extra


def _fits(blocks) -> bool:
    cat = catalog()
    return (len(blocks) <= MAX_BLOCKS
            and sum(cat["state_bytes"][b["fam"]] for b in blocks) <= DSP_BYTES
            and _chain_cost(blocks) <= _cpu_table()[0])


def convert_preset(el: ET.Element) -> Preset:
    """One <presets> element -> an OpenGP100 preset record (with a valid CRC)."""
    cat = catalog()
    rec = bytearray(bytes.fromhex(cat["template"]))
    warnings = []
    name = el.get("ppName", "").strip() or "Preset"

    def w16(off, v): struct.pack_into("<H", rec, off, max(0, min(0xFFFF, int(round(v)))))
    def wf(off, v): struct.pack_into("<f", rec, off, float(v))

    ctrl = el.find("ppCtrl")
    fs_of = {}                                                             # family -> footswitch bits
    for i, k in enumerate(("c11", "c12", "c13", "c21", "c22", "c23")):
        v = _num(ctrl, k, NONE) if ctrl is not None else NONE
        if 0 <= v < 9:
            fs_of[int(v)] = fs_of.get(int(v), 0) | FOOTSWITCH_BITS[i // 3]
    exp = el.find("ppEXP1")
    exp_targets = []                                                       # the parameters the expression pedal moves: up to three
    if exp is not None and _num(exp, "expTarget") == 1:
        for t in range(3):
            node = exp.find(f"ppEXP1_{t}")
            if node is not None and 0 <= _num(node, "expMId", NONE) < 9:
                target = (int(_num(node, "expMId")), int(_num(node, "expIndex")), _num(node, "expMin", 0), _num(node, "expMax", 99))
                if target[:2] not in [t[:2] for t in exp_targets]:
                    exp_targets.append(target)

    blocks, seen = [], set()
    for e in el.findall("Effect"):
        mod = e.get("effectModuleName", "")
        if mod not in FAMILIES:
            warnings.append(tr("unknown effect block {name} ignored", name=repr(mod)))
            continue
        fam = FAMILIES.index(mod)
        if fam in seen:
            raise PresetError(tr("{preset}: two {kind} blocks", preset=name, kind=mod))
        seen.add(fam)
        code = int(_num(e, "effectCode"))
        alg = next((i for i, a in enumerate(cat["families"][fam]) if a["id"] == code), None)
        on = bool(_num(e, "effectState"))
        linked = any(target[0] == fam for target in exp_targets)
        if not (on or fs_of.get(fam) or linked):
            continue                                                       # a switched-off block nobody can turn on adds nothing
        if alg is None:
            warnings.append(tr("{effect} is not available in OpenGP100; left out", effect=e.get("effectName", mod)))
            continue
        params = [_num(e, f"params_{i}") for i in range(15)]
        if fam == model.CABINET_FAMILY:                # Valeton's cabinet has VOL alone: its other places hold leftovers (65535), ours are knobs
            model.drop_cabinet_leftovers(params)
        blocks.append({"fam": fam, "alg": alg, "on": on, "fs": fs_of.get(fam, 0), "pos": _num(e, "x"), "params": params})
    if len(seen) != len(FAMILIES):
        raise PresetError(tr("{preset}: has {n} of 9 effect blocks", preset=name, n=len(seen)))
    blocks.sort(key=lambda b: b["pos"])
    for fam in _DROP_ORDER:
        if _fits(blocks):
            break
        drop = [b for b in blocks if b["fam"] == fam and not any(target[0] == fam for target in exp_targets)]
        if drop:
            blocks.remove(drop[0])
            warnings.append(tr("too much for the pedal's processor: {effect} left out",
                               effect=cat["families"][fam][drop[0]["alg"]]["name"]))
    if not _fits(blocks):
        raise PresetError(tr("{preset}: does not fit the pedal's processor even after dropping blocks", preset=name))

    rec[2:2 + NAME_BYTES] = _text(name, NAME_BYTES).ljust(NAME_BYTES, b"\0")
    rec[CHAIN_HEADER:COMMON_START] = bytes(COMMON_START - CHAIN_HEADER)
    model.write_chain(rec, [model.Block(i, b["fam"], cat["families"][b["fam"]][b["alg"]]["id"], b["on"], b["params"],
                                        footswitch=b["fs"]) for i, b in enumerate(blocks)])
    links = []
    for fam, slot, lo, hi in exp_targets:
        bi = next((i for i, b in enumerate(blocks) if b["fam"] == fam), None)
        if bi is None:
            continue
        params = cat["families"][fam][blocks[bi]["alg"]]["params"]
        idx = next((i for i, p in enumerate(params) if p[0] == slot), None)
        if idx is None:
            warnings.append(tr("the expression-pedal parameter does not exist in OpenGP100; pedal set to volume") if len(exp_targets) == 1
                            else tr("one of the expression-pedal parameters does not exist in OpenGP100; left out"))
            continue
        _, pmin, pmax = params[idx]
        links.append(model.Expression(bi, idx, *(pmin + min(99, max(0, v)) * (pmax - pmin) / 99 for v in (lo, hi))))
    if links:
        model.write_links(rec, links)
        w16(0x282, 1)
    w16(0x272, min(250, max(40, _num(el, "ppBPM", 120))))
    w16(0x274, min(100, max(0, _num(el, "ppVolume", 50))))
    if rec[EXP_START] != 0xA1:
        w16(0x282, 0)
    w16(0x284, _num(exp, "expVolume") if exp is not None else 0)
    if exp is not None:
        wf(0x29E, min(99, max(0, _num(exp, "expVolumeMin", 0))))
        wf(0x2A2, min(99, max(0, _num(exp, "expVolumeMax", 99))))
    genre = _num(el, "ppType")
    w16(0x2C0, genre if 0 <= genre < 61 else 0)
    rec[0x2C2:0x2C2 + AUTHOR_BYTES] = bytes(AUTHOR_BYTES)
    rec[0x2D6:0x2D6 + NOTES_BYTES] = bytes(NOTES_BYTES)
    author, notes = _text(el.get("ppAuthor", ""), AUTHOR_BYTES), _text(el.get("ppNotes", ""), NOTES_BYTES)
    rec[0x2C2:0x2C2 + len(author)] = author
    rec[0x2D6:0x2D6 + len(notes)] = notes
    struct.pack_into("<I", rec, CRC_OFFSET, zlib.crc32(bytes(rec[:CRC_OFFSET])))
    return Preset(name, bytes(rec), el.get("ppAuthor", ""), warnings)


def _parse_xml(data: bytes) -> ET.Element:
    try:
        return ET.fromstring(data)
    except (ValueError, LookupError):             # Python's XML parser does not know encodings such as gb2312
        declared = re.match(rb"""<\?xml[^>]*encoding=["']([\w.:-]+)["']""", data)
        if not declared:
            raise
        encoding = declared[1].decode("ascii").lower()
        return ET.fromstring(data.decode("gb18030" if encoding in ("gb2312", "gbk") else encoding))


def read_prst(path) -> tuple:
    """-> (the presets of a .prst file in slot order, one line for each preset that could not be converted).
    Raises PresetError if the file as a whole is not usable."""
    try:
        root = _parse_xml(Path(path).read_bytes())
    except (ET.ParseError, OSError, ValueError, LookupError) as e:
        raise PresetError(tr("{file}: not a readable preset file ({error})", file=Path(path).name, error=e)) from None
    els = root.findall("presets")
    if not els:
        raise PresetError(tr("{file}: contains no presets", file=Path(path).name))

    def slot(p):
        try:
            return _num(p, "ppBank"), _num(p, "ppID")
        except PresetError:
            return float("inf"), 0.0                      # a damaged number: after the others
    presets, problems = [], []
    for el in sorted(els, key=slot):
        try:
            presets.append(convert_preset(el))
        except (ValueError, OverflowError) as e:          # PresetError starts with the preset's name most of the time
            name = el.get("ppName", "").strip() or "Preset"
            problems.append(str(e) if str(e).startswith(f"{name}: ") else f"{name}: {e}")
    return presets, problems


def load_prst(path) -> list:
    """All presets in a .prst file (in slot order), as `Preset`. Raises PresetError if one of them cannot be converted."""
    presets, problems = read_prst(path)
    if problems:
        raise PresetError(problems[0])
    return presets


def build_block(records) -> bytes:
    """The GPPR block for `records` (bytes or None for an empty slot), slot P01 first. Not padded."""
    records = list(records)
    if len(records) > MAX_PRESETS:
        raise PresetError(trn(MAX_PRESETS, "at most {n} presets fit, got {count}", "at most {n} presets fit, got {count}", count=len(records)))
    for r in records:
        if r is not None and len(r) != RECORD_SIZE:
            raise PresetError("bad record size")
    head = MAGIC + struct.pack("<HHHH", VERSION, HEADER_BYTES, len(records), RECORD_SIZE).ljust(HEADER_BYTES - 4, b"\xff")
    return head + b"".join(r if r is not None else b"\xff" * RECORD_SIZE for r in records)


def parse_block(block: bytes) -> list:
    """Inverse of build_block (validates like the firmware): list of record bytes or None. Raises PresetError."""
    if len(block) < HEADER_BYTES or block[:4] != MAGIC:
        raise PresetError("no GPPR header")
    ver, hsz, count, rsz = struct.unpack_from("<HHHH", block, 4)
    if ver != VERSION or hsz != HEADER_BYTES or rsz != RECORD_SIZE or not 0 <= count <= MAX_PRESETS:
        raise PresetError("bad GPPR header")
    if len(block) < HEADER_BYTES + count * RECORD_SIZE:
        raise PresetError("GPPR block is truncated")
    out = []
    for i in range(count):
        r = block[HEADER_BYTES + i * RECORD_SIZE:HEADER_BYTES + (i + 1) * RECORD_SIZE]
        if r == b"\xff" * RECORD_SIZE:
            out.append(None)
        elif struct.unpack_from("<I", r, CRC_OFFSET)[0] == zlib.crc32(r[:CRC_OFFSET]):
            out.append(r)
        else:
            out.append(None)
    return out
