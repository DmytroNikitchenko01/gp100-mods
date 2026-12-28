"""Leave effects out of an OpenGP100 update file.

The effects' code is one compressed stream in the firmware (firmware/opengp100/sources/tools/pack_code.py), which the pedal unpacks into
its working memory at every start. Beside a bundled firmware lies a map (sources/tools/effect_map.py) that says which bytes of the
unpacked code only certain effects need. For the effects the player does not want these bytes are overwritten and the effects' bits
in the firmware's own list are cleared, then the code is packed again. No address changes, and what was overwritten packs to nothing, so
the flash it took is free. A preset that uses such an effect keeps it with all its settings; the block just lets the sound pass until the
effect is installed again.

Effects are named "family:index", as in data/opengp100_params.json."""
from __future__ import annotations

import json
import lzma
import struct
import zlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

HEADER = struct.Struct("<5I")                    # magic, SDRAM bytes, ITCM bytes, packed bytes, CRC-32 of the unpacked code
MAGIC = 0x4B50474F
FILTERS = [{"id": lzma.FILTER_ARMTHUMB},         # the same as in pack_code.py: the pedal's decoder knows only these settings
           {"id": lzma.FILTER_LZMA1, "dict_size": 1 << 20, "lc": 0, "lp": 1, "pb": 1, "mode": lzma.MODE_NORMAL,
            "nice_len": 273, "mf": lzma.MF_BT4, "depth": 1000}]
CODE_START, CODE_END = 0x1000, 0xB3DDC           # of section 0: the firmware image, up to Valeton's drum samples
CODE_BYTES = CODE_END - CODE_START
GONE = b"\xde"                                   # 0xDEDE is an instruction that stops the processor: running into it is a fault, not noise
FAMILIES = 9
SHARE = 0.55                                     # how small code packs, for a first guess


class ChoiceError(ValueError):
    pass


@dataclass(frozen=True)
class EffectMap:
    header: int                                  # offset of the packed code's header in section 0
    installed: int                               # offset of the list of effects in the unpacked code
    raw_size: int
    effects: dict                                # "family:index" -> bytes that only this effect needs
    groups: tuple                                # ((frozenset of effects, ((offset, size), ...)), ...)

    @staticmethod
    def load(path) -> "EffectMap":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        if d.get("format") != 1:
            raise ChoiceError("unknown effect map")
        return EffectMap(d["header"], d["installed"], d["raw_size"], d["effects"],
                         tuple((frozenset(g["effects"]), tuple(map(tuple, g["ranges"]))) for g in d["groups"]))

    def ranges(self, left_out) -> list:
        """What nobody needs any more without these effects."""
        left_out = frozenset(left_out)
        return [r for users, ranges in self.groups if users <= left_out for r in ranges]

    def guess(self, left_out) -> int:
        """About how much flash that frees. For the first moment: apply() knows it exactly."""
        return int(SHARE * sum(size for _, size in self.ranges(left_out)))


def _unpack(section0: bytes, at: int) -> tuple:
    """-> (header fields, unpacked code)"""
    fields = HEADER.unpack_from(section0, at)
    magic, sdram, itcm, size, crc = fields
    if magic != MAGIC or at + HEADER.size + size > CODE_END:
        raise ChoiceError("the effect map does not belong to this firmware")
    try:
        raw = lzma.decompress(section0[at + HEADER.size:at + HEADER.size + size], lzma.FORMAT_RAW, filters=FILTERS)
    except lzma.LZMAError as error:
        raise ChoiceError("the firmware's code is damaged") from error
    if len(raw) != sdram + itcm or zlib.crc32(raw) != crc:
        raise ChoiceError("the firmware's code is damaged")
    return fields, raw


def free_bytes(section0: bytes, effect_map: EffectMap) -> int:
    """The flash that is left for code."""
    size = HEADER.unpack_from(section0, effect_map.header)[3]
    return CODE_END - (effect_map.header + HEADER.size + size)


@lru_cache(maxsize=16)
def _pack(raw: bytes) -> bytes:
    return lzma.compress(raw, lzma.FORMAT_RAW, filters=FILTERS)


def apply(section0: bytes, effect_map: EffectMap, left_out) -> bytes:
    """Section 0 without these effects. Takes a second or two. Without any it comes back as it is."""
    left_out = frozenset(left_out)
    if not left_out:
        return section0
    unknown = left_out - set(effect_map.effects)
    if unknown:
        raise ChoiceError(f"not in this firmware: {', '.join(sorted(unknown))}")
    at = effect_map.header
    (magic, sdram, itcm, size, _), raw = _unpack(section0, at)
    if len(raw) != effect_map.raw_size:
        raise ChoiceError("the effect map does not belong to this firmware")
    raw = bytearray(raw)
    masks = list(struct.unpack_from(f"<{FAMILIES}Q", raw, effect_map.installed))
    if any(m != 0xFFFFFFFFFFFFFFFF for m in masks):
        raise ChoiceError("the effect map does not belong to this firmware")
    for start, length in effect_map.ranges(left_out):
        raw[start:start + length] = GONE * length
    for name in left_out:
        family, index = map(int, name.split(":"))
        masks[family] &= ~(1 << index)
    struct.pack_into(f"<{FAMILIES}Q", raw, effect_map.installed, *masks)
    raw = bytes(raw)
    stream = _pack(raw)
    end, old_end = at + HEADER.size + len(stream), at + HEADER.size + size
    if end > CODE_END:
        raise ChoiceError("the firmware's code does not fit")
    out = bytearray(section0)
    out[at:end] = HEADER.pack(magic, sdram, itcm, len(stream), zlib.crc32(raw)) + stream
    if end < old_end:
        out[end:old_end] = b"\xff" * (old_end - end)
    out = bytes(out)
    if _unpack(out, at)[1] != raw:
        raise ChoiceError("the packed code does not unpack to the original")
    return out


def installed(section0: bytes, effect_map: EffectMap) -> set:
    """The effects of the map that this section 0 has."""
    masks = struct.unpack_from(f"<{FAMILIES}Q", _unpack(section0, effect_map.header)[1], effect_map.installed)
    return {name for name in effect_map.effects if masks[int(name.split(":")[0])] >> int(name.split(":")[1]) & 1}
