"""Schema 2: schema 1 with P100, and P101 to P198 where Valeton keeps its factory presets (storage/flash_layout.h)."""

import user_data_v1 as v1
from user_data_v1 import PRESET_BYTES, SECTOR_BYTES, require


SCHEMA = 2
PRESET_STORE2 = 0x700000
# The order of storage/factory_reset_plan.c: the new sectors come between the user amps' table and the amps.
RANGES = v1.RANGES[:4] + ((0x6c0000, 1), (PRESET_STORE2, 50), (0x6c1000, 10), (0x7fe000, 1))
SECTORS = sum(count for _, count in RANGES)
IMAGE_BYTES = SECTORS * SECTOR_BYTES
PRESET_COUNT = 198
DEFAULT_ORDER = list(range(PRESET_COUNT))
_SPLIT = (sum(count for _, count in v1.RANGES[:4]) + 1) * SECTOR_BYTES
_STORE2_BYTES = 50 * SECTOR_BYTES
_GROUPS = 25                                    # per region, four presets each


def _divide(image):
    """The image as schema 1 has it, and the sectors that are new."""
    return bytes(image[:_SPLIT]) + bytes(image[_SPLIT + _STORE2_BYTES:]), bytes(image[_SPLIT:_SPLIT + _STORE2_BYTES])


def _group(old, new, group):
    return (v1.read(old, v1.PRESET_STORE + group * 8192, 8192) if group < _GROUPS
            else new[(group - _GROUPS) * 8192:(group - _GROUPS + 1) * 8192])


def _short(order):
    """99 places as long as the slots above keep theirs, as the firmware writes it: such a backup also fits schema 1."""
    return order[:v1.PRESET_COUNT] if order[v1.PRESET_COUNT:] == DEFAULT_ORDER[v1.PRESET_COUNT:] else order


def _decode_order(old):
    order = v1.latest_commit(v1.read(old, v1.PRESET_ORDER, 8192), 4096,
                             ((b"OGR1", v1.PRESET_COUNT), (b"OGR2", PRESET_COUNT)),
                             lambda candidate: sorted(candidate) == list(range(len(candidate))))
    return v1.DEFAULT_ORDER.copy() if order is None else _short(list(order))


def decode_image(image):
    require(len(image) == IMAGE_BYTES, "Incorrect schema 2 image size")
    old, new = _divide(image)
    state, assets = v1.decode_image(old)
    for slot in range(v1.PRESET_COUNT, PRESET_COUNT):
        records = v1.latest_commit(_group(old, new, slot // 4), 4096, ((b"OGP1", 4 * PRESET_BYTES),))
        if records is not None:
            offset = slot % 4 * PRESET_BYTES
            preset = v1.decode_preset(records[offset:offset + PRESET_BYTES], slot)
            if preset is not None:
                state["presets"].append(preset)
    state["preset_order"] = _decode_order(old)
    return state, assets


def encode_image(state, assets):
    presets = v1.indexed(state["presets"], PRESET_COUNT, "preset")
    order = state["preset_order"]
    require(len(order) in (v1.PRESET_COUNT, PRESET_COUNT) and sorted(order) == list(range(len(order))),
            "Backup contains an invalid preset order")
    old = bytearray(v1.encode_image({**state, "presets": [], "preset_order": v1.DEFAULT_ORDER}, assets))
    new = bytearray(b"\xff" * _STORE2_BYTES)
    for group in sorted({slot // 4 for slot in presets}):
        data = v1.committed(b"".join(v1.encode_preset(presets[slot]) if slot in presets else b"\xff" * PRESET_BYTES
                                     for slot in range(group * 4, (group + 1) * 4)), b"OGP1")
        if group < _GROUPS:
            v1.write(old, v1.PRESET_STORE + group * 8192, data)
        else:
            new[(group - _GROUPS) * 8192:(group - _GROUPS) * 8192 + len(data)] = data
    order = _short(order)
    if order != v1.DEFAULT_ORDER:
        v1.write(old, v1.PRESET_ORDER, v1.committed(bytes(order), b"OGR1" if len(order) == v1.PRESET_COUNT else b"OGR2"))
    return bytes(old[:_SPLIT] + new + old[_SPLIT:])
