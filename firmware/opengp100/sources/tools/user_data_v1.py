"""Translate the version 1 flash schema into portable OpenGP100 records."""

from math import isfinite
import struct
from zlib import crc32


SCHEMA = 1
SECTOR_BYTES = 4096
RANGES = (
    (0x6e0000, 32), (0x778000, 120), (0x7f0000, 9),
    (0x7f9000, 5), (0x6c0000, 11), (0x7fe000, 1),
)
SECTORS = sum(count for _, count in RANGES)
IMAGE_BYTES = SECTORS * SECTOR_BYTES
PRESET_COUNT = 99
PRESET_BYTES = 0x30e
PRESET_PAYLOAD = PRESET_BYTES - 4
PRESET_ORDER = 0x7e5000
PRESET_STORE = 0x78b000
SETTINGS_STORE = 0x7e7000
GENRE_STORE = 0x7f9000
CALIBRATION_STORE = 0x7fe000
CABINET_STORE = 0x6e0000
CABINET_BYTES = 0x1020
AMP_DESCRIPTOR_STORE = 0x6c0000
AMP_BLOB_STORE = 0x6c1000
AMP_BLOB_BYTES = 0x2000
DEFAULT_ORDER = list(range(PRESET_COUNT))
SETTINGS_FORMATS = ((b"OGS1", 0x84), (b"OGS2", 0x8c), (b"OGS3", 0x90), (b"OGS4", 0x93), (b"OGS5", 0x97),
                    (b"OGS6", 0x99), (b"OGS7", 0xe5), (b"OGS8", 0xeb), (b"OGS8", 0xf7), (b"OGS8", 0xfd))
# Two OGS8 are only read: 0xeb without the tuner, 0xf7 (the fork's 0.19.0 to 0.21.0) without the count-in's part before it
CLICK_OFFSET, CLICK_END = 0xe5, 0xeb                                  # the count-in's two sounds and volume
TUNER_OFFSET, OWN_TUNINGS, TUNER_STRINGS, TUNER_END = 0xeb, 2, 7, 0xfd
LEGACY_EQ_DEFAULTS = (
    0, 0x41980000, 0x469c4200, 0x42c80000, 0x3f35c28f, 0, 0x43fa0000,
    0x3f35c28f, 0, 0x447a0000, 0x3f35c28f, 0, 0x459c4000, 0x3f35c28f, 0,
)
SETTINGS_FIELDS = dict(enumerate((
    "current_preset_slot", "footswitch_mode", "drum_genre", "drum_style",
    "drum_style_in_genre", "drum_tempo", "drum_volume", "tuner_reference_hz",
    "tuner_mode", "language_index", "looper_position", "flag_16", "flag_18",
    "loop_record_volume", "loop_playback_volume", "master_volume", "input_level_db",
    "usb_monitor_level_db", "usb_record_source_left", "usb_record_source_right",
    None, "usb_record_level_db", None, "tap_sync_pre", "tap_sync_wah",
    "tap_sync_distortion", "tap_sync_amplifier", "tap_sync_noise_gate",
    "tap_sync_cabinet", "tap_sync_modulation", "tap_sync_delay", "tap_sync_reverb",
    "no_cab_left", "no_cab_right",
)))
SETTINGS_FIELDS.update(enumerate((
    "limiter_enabled", "limiter_threshold_db", "limiter_ceiling_db",
    "limiter_release_db_per_sec", "output_left", "output_right",
), 0x84 // 2))
EQ_FIELDS = ("enabled", "low_cut_hz", "high_cut_hz") + tuple(
    f"band_{band}_{field}" for band in range(1, 5) for field in ("frequency_hz", "q", "gain_db")
)
OTHER_OUTPUT_FIELDS = ("no_cab_left", "no_cab_right", "output_left", "output_right", "balance", "master_volume")
CONTROL_RANGES = ((0x29e, 0x2a2), (0x2a6, 0x2b2), (0x2aa, 0x2b6), (0x2ae, 0x2ba))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def image_offset(address, size):
    offset = 0
    for base, count in RANGES:
        length = count * SECTOR_BYTES
        if base <= address and address + size <= base + length:
            return offset + address - base
        offset += length
    raise ValueError("User-data address outside schema 1")


def read(image, address, size):
    offset = image_offset(address, size)
    return image[offset:offset + size]


def write(image, address, data):
    offset = image_offset(address, len(data))
    image[offset:offset + len(data)] = data


def erased(data):
    return data.count(0xff) == len(data)


def word(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def float_value(data, offset):
    value, = struct.unpack_from("<f", data, offset)
    return value if isfinite(value) else {"float32_bits": word(data, offset)}


def float_word(value):
    if isinstance(value, dict):
        return value["float32_bits"]
    require(type(value) in (float, int) and isfinite(value), "Invalid numeric backup field")
    return struct.unpack("<I", struct.pack("<f", value))[0]


def text(data):
    return data.split(b"\0", 1)[0].split(b"\xff", 1)[0].decode("latin-1")


def fixed_text(value, width):
    data = value.encode("latin-1")
    require(len(data) <= width and b"\0" not in data and b"\xff" not in data,
            "Backup contains an invalid text field")
    return data.ljust(width, b"\0")


def append_crc(payload):
    return bytes(payload) + struct.pack("<I", crc32(payload))


def committed(payload, tag):
    generation = 1
    checksum = crc32(payload)
    trailer = struct.pack("<4s4I", tag, generation, generation ^ 0xffffffff,
                          checksum, checksum ^ 0xffffffff)
    return bytes(payload).ljust((len(payload) + 255) & ~255, b"\xff") + trailer


def latest_commit(region, stride, formats, valid=None):
    latest = None
    generation = 0
    for offset in range(0, len(region), stride):
        for tag, size in formats:
            marker = offset + ((size + 255) & ~255)
            found, sequence, inverse, checksum, checksum_inverse = struct.unpack_from("<4s4I", region, marker)
            if found != tag or inverse != (sequence ^ 0xffffffff) or checksum_inverse != (checksum ^ 0xffffffff):
                continue
            payload = region[offset:offset + size]
            if crc32(payload) != checksum or (valid is not None and not valid(payload)):
                continue
            if latest is None or 0 < ((sequence - generation) & 0xffffffff) < 0x80000000:
                latest, generation = payload, sequence
    return latest


def latest_crc_record(region, size):
    for offset in range((len(region) // size - 1) * size, -1, -size):
        payload = region[offset:offset + size - 4]
        if crc32(payload) == word(region, offset + size - 4):
            return payload
    return None


# A chain of up to 8 effects has one fixed 68-byte place per effect (chain version 1). A longer one is stored as packed
# blocks in signal order (version 2, storage/patch_chain.c): [family + 1 | knobs << 4] [flags | id << 3] [effect id u32]
# [knobs]. A knob is a u16 (bits 14-15: scale /100, /10, x1, x10; bits 0-13: signed number) or, when no such word gives
# the exact value, KNOB_FLOAT followed by the float itself.
SHORT_CHAIN, MAX_CHAIN = 8, 32
PACKED_START, PACKED_END = 0x10, 0x240
KNOB_FLOAT = 0xe000


def _f32(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def knob_value(knob):
    number = knob & 0x3fff
    if number & 0x2000:
        number -= 0x4000
    scale = knob >> 14
    return _f32(number / (100.0, 10.0, 1.0)[scale]) if scale < 3 else float(number * 10)


def knob_word(bits):
    """The u16 that gives back exactly these float bits, or KNOB_FLOAT."""
    value, = struct.unpack("<f", struct.pack("<I", bits))
    if isfinite(value):
        for index, scale in enumerate((100.0, 10.0, 1.0, _f32(0.1))):
            scaled = value * scale
            if not -8191.5 <= scaled <= 8191.5:
                continue
            number = max(-8191, min(8191, int(scaled + (-0.5 if scaled < 0 else 0.5))))
            knob = index << 14 | number & 0x3fff
            if struct.unpack("<I", struct.pack("<f", knob_value(knob)))[0] == bits:
                return knob
    return KNOB_FLOAT


def pack_block(family, flags, block_id, effect_id, knobs):
    """One packed block; knobs = the float bits of all 15 slots (trailing zeros are not stored)."""
    count = max((i + 1 for i, bits in enumerate(knobs) if bits), default=0)
    out = bytearray(struct.pack("<2BI", family + 1 | count << 4, flags | block_id << 3, effect_id))
    for bits in knobs[:count]:
        knob = knob_word(bits)
        out += struct.pack("<H", knob)
        if knob == KNOB_FLOAT:
            out += struct.pack("<I", bits)
    return bytes(out)


def unpack_blocks(record):
    """The packed blocks of a version 2 record: (id, family, flags, effect id, 15 knob float bits) in signal order."""
    blocks, offset = [], PACKED_START
    for _ in range(record[15]):
        require(offset + 6 <= PACKED_END, "Invalid preset chain")
        family, count = (record[offset] & 15) - 1, record[offset] >> 4
        flags, block_id = record[offset + 1] & 7, record[offset + 1] >> 3
        require(0 <= family < 9 and count <= 15, "Invalid preset effect")
        effect_id = word(record, offset + 2)
        offset += 6
        knobs = [0] * 15
        for i in range(count):
            require(offset + 2 <= PACKED_END, "Invalid preset chain")
            knob = record[offset] | record[offset + 1] << 8
            offset += 2
            if knob == KNOB_FLOAT:
                require(offset + 4 <= PACKED_END, "Invalid preset chain")
                knobs[i] = word(record, offset)
                offset += 4
            else:
                knobs[i] = struct.unpack("<I", struct.pack("<f", knob_value(knob)))[0]
        blocks.append((block_id, family, flags, effect_id, knobs))
    require(not any(record[offset:PACKED_END]), "Invalid preset chain")
    return blocks


FORK_GROUPS = (0x00000000, 0x01000000, 0x03000000, 0x04000000, 0x05000000, 0x07000000, 0x08000000,
               0x0a000000, 0x0a100000, 0x0b000000, 0x0c000000, 0x0f000000, 0x4f470000)


def unpack_fork_blocks(record):
    """The same from a backup of 0.11 to 0.17 of DmytroNikitchenko's fork (storage/patch_chain.c, gp100_patch_import)."""
    blocks, offset = [], PACKED_START
    for _ in range(record[15]):
        require(offset + 4 <= PACKED_END, "Invalid preset chain")
        first, kind, group, low = record[offset:offset + 4]
        count = kind >> 4
        require(1 <= kind & 15 <= 9 and group < len(FORK_GROUPS) and offset + 4 + 2 * count <= PACKED_END, "Invalid preset chain")
        values = [_f32((value - 10000) / 10) for value in struct.unpack_from(f"<{count}H", record, offset + 4)]
        knobs = list(struct.unpack(f"<{count}I", struct.pack(f"<{count}f", *values))) + [0] * (15 - count)
        blocks.append((first & 31, (kind & 15) - 1, first >> 6 << 1 | first >> 5 & 1, FORK_GROUPS[group] | low, knobs))
        offset += 4 + 2 * count
    require(not any(record[offset:PACKED_END]), "Invalid preset chain")
    return blocks


EXPRESSION_MORE = (0x24c, 0x256)
MIDI_SWITCHES = 0x260                                       # 4 bits for each block id: which MIDI switch it is on, 0 = none


def decode_preset(record, slot):
    if record[0x308:0x30a] != b"OG" or word(record, PRESET_PAYLOAD) != crc32(record[:PRESET_PAYLOAD]):
        return None
    version, count = record[14], record[15]
    require((version == 1 and count <= SHORT_CHAIN) or (version == 2 and SHORT_CHAIN < count <= MAX_CHAIN),
            "Unsupported preset chain version")
    if version == 1:
        order = list(record[16:16 + count])
        require(len(set(order)) == len(order) and all(block < 8 for block in order), "Invalid preset chain order")
        blocks = []
        for block in order:
            offset = 0x20 + 68 * block
            family, flags = record[offset:offset + 2]
            require(family > 0 and flags <= 7, "Invalid preset effect")
            blocks.append((block, family - 1, flags, word(record, offset + 4),
                           [word(record, offset + 8 + i * 4) for i in range(15)]))
    else:
        try:
            blocks = unpack_blocks(record)
        except ValueError:
            blocks = unpack_fork_blocks(record)
        order = [block[0] for block in blocks]
        require(len(set(order)) == len(order), "Invalid preset chain order")
    chain = []
    for block_id, family, flags, effect_id, knobs in blocks:
        midi_switch = record[MIDI_SWITCHES + block_id // 2] >> block_id % 2 * 4 & 15
        chain.append({
            "family_id": family, "effect_id": effect_id,
            "enabled": bool(flags & 1), "footswitch_mask": flags >> 1,
            **({"midi_switch": midi_switch} if midi_switch else {}),
            # Each model's parameter IDs are its version 1 slots.
            "parameters": {str(i): float_value(struct.pack("<I", bits), 0) for i, bits in enumerate(knobs)},
        })
    links = []
    if record[0x240] == 0xa1:
        places = [(record[0x241], record[0x242], 0x244)]
        for offset in EXPRESSION_MORE:                      # the second and the third link of the expression pedal
            if not record[offset] & 0x80:
                break
            places.append((record[offset] & 0x7f, record[offset + 1], offset + 2))
        require(record[0x243] <= len(places), "Invalid expression assignment")
        for number, (target, parameter, offset) in enumerate(places, 1):
            require(target in order and parameter < 15, "Invalid expression assignment")
            links.append({
                "effect_position": order.index(target), "parameter_id": parameter, "toe_switch": record[0x243] == number,
                "heel": float_value(record, offset), "toe": float_value(record, offset + 4),
            })
    return {
        "slot": slot, "number": struct.unpack_from("<H", record)[0], "name": text(record[2:14]),
        "chain": chain, "expression": links[0] if links else None,
        **({"expression_more": links[1:]} if links[1:] else {}), "tempo_bpm": struct.unpack_from("<H", record, 0x272)[0],
        "level": struct.unpack_from("<H", record, 0x274)[0], "genre": struct.unpack_from("<H", record, 0x2c0)[0],
        "expression_mode": struct.unpack_from("<H", record, 0x282)[0],
        "volume_position": struct.unpack_from("<H", record, 0x284)[0],
        "control_ranges": [[float_value(record, start), float_value(record, end)] for start, end in CONTROL_RANGES],
        "midi_footswitch_families": list(struct.unpack_from("<6H", record, 0x276)),
        "midi_targets": [{"family_id": family, "effect_id": model, "parameter_id": parameter}
                         for family, model, parameter in zip(struct.unpack_from("<3H", record, 0x286),
                             struct.unpack_from("<3I", record, 0x28c), struct.unpack_from("<3H", record, 0x298))],
        "cabinet_reference": struct.unpack_from("<H", record, 0x2be)[0],
        "author": text(record[0x2c2:0x2d6]), "notes": text(record[0x2d6:0x308]),
    }


def encode_preset(preset):
    record = bytearray(PRESET_PAYLOAD)
    struct.pack_into("<H", record, 0, preset["number"])
    record[2:14] = fixed_text(preset["name"], 12)
    chain = preset["chain"]
    require(len(chain) <= MAX_CHAIN, "Preset has too many effects")
    short = len(chain) <= SHORT_CHAIN
    record[14:16] = bytes((1 if short else 2, len(chain)))
    if short:
        record[16:16 + len(chain)] = bytes(range(len(chain)))
    offset = PACKED_START
    for index, effect in enumerate(chain):
        enabled, footswitch = effect["enabled"], effect["footswitch_mask"]
        family = effect["family_id"]
        require(0 <= family < (255 if short else 9) and type(enabled) is bool and 0 <= footswitch <= 3,
                "Invalid portable effect")
        midi_switch = effect.get("midi_switch", 0)
        require(type(midi_switch) is int and 0 <= midi_switch <= 15, "Invalid portable effect")
        record[MIDI_SWITCHES + index // 2] |= midi_switch << index % 2 * 4
        parameters = effect["parameters"]
        require(set(parameters) == {str(i) for i in range(15)}, "Unsupported effect parameter IDs")
        knobs = [float_word(parameters[str(i)]) for i in range(15)]
        if short:
            struct.pack_into("<2B2xI15I", record, 0x20 + index * 68, family + 1, (footswitch << 1) | enabled,
                             effect["effect_id"], *knobs)
        else:
            data = pack_block(family, (footswitch << 1) | enabled, index, effect["effect_id"], knobs)
            require(offset + len(data) <= PACKED_END, "Preset has too many effects to fit")
            record[offset:offset + len(data)] = data
            offset += len(data)
    links = [link for link in (preset["expression"], *preset.get("expression_more", ())) if link is not None]
    require(len(links) <= 1 + len(EXPRESSION_MORE), "Invalid portable expression assignment")
    for number, assignment in enumerate(links):
        position, parameter = assignment["effect_position"], assignment["parameter_id"]
        require(0 <= position < len(chain) and 0 <= parameter < 15 and type(assignment["toe_switch"]) is bool,
                "Invalid portable expression assignment")
        ends = float_word(assignment["heel"]), float_word(assignment["toe"])
        if number == 0:
            struct.pack_into("<4B2I", record, 0x240, 0xa1, position, parameter, 0, *ends)
        else:
            struct.pack_into("<2B2I", record, EXPRESSION_MORE[number - 1], position | 0x80, parameter, *ends)
        if assignment["toe_switch"]:
            record[0x243] = number + 1
    struct.pack_into("<2H", record, 0x272, preset["tempo_bpm"], preset["level"])
    struct.pack_into("<6H", record, 0x276, *preset["midi_footswitch_families"])
    struct.pack_into("<2H", record, 0x282, preset["expression_mode"], preset["volume_position"])
    for index, target in enumerate(preset["midi_targets"]):
        require(index < 3, "Too many MIDI control targets")
        struct.pack_into("<H", record, 0x286 + 2 * index, target["family_id"])
        struct.pack_into("<I", record, 0x28c + 4 * index, target["effect_id"])
        struct.pack_into("<H", record, 0x298 + 2 * index, target["parameter_id"])
    require(len(preset["midi_targets"]) == 3 and len(preset["control_ranges"]) == 4,
            "Invalid number of preset controls")
    for (start, end), (minimum, maximum) in zip(CONTROL_RANGES, preset["control_ranges"]):
        struct.pack_into("<I", record, start, float_word(minimum))
        struct.pack_into("<I", record, end, float_word(maximum))
    struct.pack_into("<2H", record, 0x2be, preset["cabinet_reference"], preset["genre"])
    record[0x2c2:0x2d6] = fixed_text(preset["author"], 20)
    record[0x2d6:0x308] = fixed_text(preset["notes"], 50)
    record[0x308:0x30a] = b"OG"
    return append_crc(record)


def decode_settings(image):
    record = latest_commit(read(image, SETTINGS_STORE, 0x9000), 512, SETTINGS_FORMATS)
    if record is None:
        legacy = read(image, 0x7f0000, 0x9000)
        record = latest_crc_record(legacy, 0x84)
        if record is None:
            payload = latest_crc_record(legacy, 0x48) or latest_crc_record(legacy, 0x44)
            if payload is None:
                return None
            record = payload.ljust(0x44, b"\0") + struct.pack("<15I", *LEGACY_EQ_DEFAULTS)
    if len(record) == 0xf7:
        record = record[:CLICK_OFFSET] + bytes(CLICK_END - CLICK_OFFSET) + record[CLICK_OFFSET:]
    record = record.ljust(0x90, b"\0")
    settings = {name: struct.unpack_from("<h", record, 2 * index)[0]
                for index, name in SETTINGS_FIELDS.items() if name is not None}
    settings["limiter_release_db_per_sec"] = settings["limiter_release_db_per_sec"] or 15
    settings["global_eq"] = {name: float_value(record, 0x44 + 4 * index)
                             for index, name in enumerate(EQ_FIELDS)}
    if len(record) >= 0x93:
        settings["dsp_limits"] = list(record[0x90:0x93])
    if len(record) >= 0x97:
        settings["tempo"] = list(struct.unpack_from("<2H", record, 0x93))     # tempo source (0 patch, 1 global), global BPM
    if len(record) >= 0x99:
        settings["balance"] = struct.unpack_from("<h", record, 0x97)[0]        # half dB, positive = right louder
    if len(record) >= 0xe5 and struct.unpack_from("<H", record, 0x9b)[0]:       # the other output's settings, if it has any
        phones, _, *values = struct.unpack_from("<2H6h", record, 0x99)
        settings["other_output"] = {**dict(zip(OTHER_OUTPUT_FIELDS, values)), "is_jacks": bool(phones),
                                    "global_eq": {name: float_value(record, 0xa9 + 4 * index)
                                                  for index, name in enumerate(EQ_FIELDS)}}
    if len(record) >= CLICK_END and any(record[CLICK_OFFSET:CLICK_END]):        # count-in: first sound, other sound, volume; 0 = usual
        settings["count_in_clicks"] = list(struct.unpack_from("<3H", record, CLICK_OFFSET))
    if len(record) >= TUNER_END and any(record[TUNER_OFFSET:TUNER_END]):        # one OGS8 has both parts: the untouched one is not named
        own = [record[offset:offset + 1 + TUNER_STRINGS]
               for offset in range(TUNER_OFFSET + 2, TUNER_OFFSET + 2 + OWN_TUNINGS * (1 + TUNER_STRINGS), 1 + TUNER_STRINGS)]
        settings["tuner_more"] = {"capo": record[TUNER_OFFSET], "view": record[TUNER_OFFSET + 1],
                                  "own_tunings": [list(tuning[1:1 + tuning[0]]) for tuning in own]}       # [] = never set
    return settings


def encode_settings(settings):
    record = bytearray(0x90)
    for index, name in SETTINGS_FIELDS.items():
        if name is not None:
            value = settings[name]
            if name == "limiter_release_db_per_sec" and value == 15:
                value = 0
            struct.pack_into("<h", record, 2 * index, value)
    struct.pack_into("<H", record, 0x28, 0x0201)
    struct.pack_into("<H", record, 0x2c, 0x0012)
    struct.pack_into("<15I", record, 0x44, *(float_word(settings["global_eq"][name]) for name in EQ_FIELDS))
    struct.pack_into("<I", record, 0x80, crc32(record[:0x80]))
    clicks, more = settings.get("count_in_clicks"), settings.get("tuner_more")
    if clicks is not None and not (len(clicks) == 3 and all(0 <= v <= 13 for v in clicks[:2]) and (clicks[2] == 0 or 25 <= clicks[2] <= 200)):
        raise ValueError("Invalid count-in settings")
    if any(name in settings for name in ("dsp_limits", "tempo", "balance", "other_output", "count_in_clicks", "tuner_more")):
        normal, usb, full = settings.get("dsp_limits", (0, 0, 0))                 # all zero = not configured yet
        if (normal, usb, full) != (0, 0, 0) and not (8 <= usb <= normal <= 76 and full in (0, 1)):
            raise ValueError("Invalid DSP limits")
        record += bytes((normal, usb, full))
        if any(name in settings for name in ("tempo", "balance", "other_output", "count_in_clicks", "tuner_more")):
            source, bpm = settings.get("tempo", (0, 0))
            if source not in (0, 1) or not (bpm == 0 or 40 <= bpm <= 250):
                raise ValueError("Invalid global tempo")
            record += struct.pack("<2H", source, bpm)
            if any(name in settings for name in ("balance", "other_output", "count_in_clicks", "tuner_more")):
                other = settings.get("other_output")
                if not all(-40 <= values.get("balance", 0) <= 40 for values in (settings, other or {})):
                    raise ValueError("Invalid output balance")
                record += struct.pack("<h", settings.get("balance", 0))
                if other is None and clicks is None and more is None:
                    return committed(record, b"OGS6")
                if other is None:
                    record += bytes(CLICK_OFFSET - len(record))                 # no second output set
                else:
                    record += struct.pack("<2H6h", other["is_jacks"], 1, *(other[name] for name in OTHER_OUTPUT_FIELDS))
                    record += struct.pack("<15I", *(float_word(other["global_eq"][name]) for name in EQ_FIELDS))
                if clicks is None and more is None:
                    return committed(record, b"OGS7")
                record += struct.pack("<3H", *(clicks or (0, 0, 0)))
                own = (more or {}).get("own_tunings", [[]] * OWN_TUNINGS)
                capo, view = (more or {}).get("capo", 0), (more or {}).get("view", 0)
                require(0 <= capo <= 12 and view in (0, 1, 2) and len(own) == OWN_TUNINGS
                        and all(not notes or 4 <= len(notes) <= TUNER_STRINGS and all(7 <= note <= 60 for note in notes)
                                for notes in own), "Invalid tuner settings")
                record += bytes((capo, view))
                for notes in own:
                    record += bytes((len(notes), *notes)).ljust(1 + TUNER_STRINGS, b"\0")
                return committed(record, b"OGS8")
            return committed(record, b"OGS5")
        return committed(record, b"OGS4")
    return committed(record, b"OGS3")


def amp_descriptor(slot, present, metadata):
    require(type(present) is bool and len(metadata) == 32, "Invalid user amp metadata")
    header = struct.pack("<3I32s2I", 0x5a0000a5, slot, present, metadata,
                         AMP_DESCRIPTOR_STORE + slot * 0x38, AMP_BLOB_STORE + slot * AMP_BLOB_BYTES)
    return header + struct.pack("<I", sum(header))


def indexed(records, limit, what):
    entries = {}
    for item in records:
        slot = item["slot"]
        require(type(slot) is int and 0 <= slot < limit and slot not in entries,
                f"Invalid or duplicate {what} slot")
        entries[slot] = item
    return entries


def decode_image(image):
    require(len(image) == IMAGE_BYTES, "Incorrect schema 1 image size")
    order = latest_commit(read(image, PRESET_ORDER, 8192), 4096, ((b"OGR1", PRESET_COUNT),),
                          lambda candidate: sorted(candidate) == DEFAULT_ORDER)
    presets = []
    for group in range((PRESET_COUNT + 3) // 4):
        region = read(image, PRESET_STORE + group * 8192, 8192)
        records = latest_commit(region, 4096, ((b"OGP1", 4 * PRESET_BYTES),))
        for slot in range(group * 4, min((group + 1) * 4, PRESET_COUNT)):
            offset = (slot % 4) * PRESET_BYTES
            record = (records[offset:offset + PRESET_BYTES] if records is not None
                      else read(image, 0x778000 + slot * PRESET_BYTES, PRESET_BYTES))
            preset = decode_preset(record, slot)
            if preset is not None:
                presets.append(preset)

    genres = latest_crc_record(read(image, GENRE_STORE, 0x5000), 0x266)
    calibration = latest_crc_record(read(image, CALIBRATION_STORE, 4096), 10)
    cabinets, amps, assets = [], [], {}
    for slot in range(20):
        record = read(image, CABINET_STORE + slot * CABINET_BYTES, CABINET_BYTES)
        if not erased(record):
            cabinets.append({"slot": slot, "name": text(record[:16]), "metadata": record[16:32].hex()})
            assets[f"cabinets/{slot}.q23"] = bytes(record[32:])
    for slot in range(5):
        raw = read(image, AMP_DESCRIPTOR_STORE + slot * 0x38, 0x38)
        blob = read(image, AMP_BLOB_STORE + slot * AMP_BLOB_BYTES, AMP_BLOB_BYTES)
        present = word(raw, 8)
        has_descriptor = present <= 1 and raw == amp_descriptor(slot, bool(present), raw[12:44])
        has_blob = not erased(blob)
        if has_descriptor or has_blob:
            amps.append({"slot": slot, "descriptor": {
                "present": bool(present), "metadata": raw[12:44].hex(),
            } if has_descriptor else None})
            if has_blob:
                assets[f"amps/{slot}.model"] = bytes(blob)
    return {
        "presets": presets, "preset_order": DEFAULT_ORDER.copy() if order is None else list(order),
        "settings": decode_settings(image),
        "genre_names": None if genres is None else [text(genres[i:i + 10]) for i in range(0, len(genres), 10)],
        "expression_calibration": None if calibration is None else dict(
            zip(("heel", "toe", "trigger"), struct.unpack("<3H", calibration))),
        "cabinets": cabinets, "amps": amps,
    }, assets


def encode_image(state, assets):
    image = bytearray(b"\xff" * IMAGE_BYTES)
    presets = indexed(state["presets"], PRESET_COUNT, "preset")
    for group in sorted({slot // 4 for slot in presets}):
        records = b"".join(encode_preset(presets[slot]) if slot in presets else b"\xff" * PRESET_BYTES
                           for slot in range(group * 4, (group + 1) * 4))
        write(image, PRESET_STORE + group * 8192, committed(records, b"OGP1"))
    order = state["preset_order"]
    require(sorted(order) == DEFAULT_ORDER, "Backup contains an invalid preset order")
    if order != DEFAULT_ORDER:
        write(image, PRESET_ORDER, committed(bytes(order), b"OGR1"))
    if state["settings"] is not None:
        write(image, SETTINGS_STORE, encode_settings(state["settings"]))
    if state["genre_names"] is not None:
        require(len(state["genre_names"]) == 61, "Invalid number of genre names")
        write(image, GENRE_STORE, append_crc(b"".join(fixed_text(name, 10) for name in state["genre_names"])))
    calibration = state["expression_calibration"]
    if calibration is not None:
        write(image, CALIBRATION_STORE,
              append_crc(struct.pack("<3H", *(calibration[field] for field in ("heel", "toe", "trigger")))))
    remaining = dict(assets)
    for slot, cabinet in indexed(state["cabinets"], 20, "cabinet").items():
        taps = remaining.pop(f"cabinets/{slot}.q23", b"")
        metadata = bytes.fromhex(cabinet["metadata"])
        require(len(taps) == 4096 and len(metadata) == 16, "Invalid user cabinet")
        write(image, CABINET_STORE + slot * CABINET_BYTES, fixed_text(cabinet["name"], 16) + metadata + taps)
    for slot, amp in indexed(state["amps"], 5, "amp").items():
        model = remaining.pop(f"amps/{slot}.model", None)
        if model is not None:
            require(len(model) == AMP_BLOB_BYTES, "Invalid user amp model size")
            write(image, AMP_BLOB_STORE + slot * AMP_BLOB_BYTES, model)
        descriptor = amp["descriptor"]
        if descriptor is not None:
            record = amp_descriptor(slot, descriptor["present"], bytes.fromhex(descriptor["metadata"]))
            write(image, AMP_DESCRIPTOR_STORE + slot * 0x38, record)
    require(not remaining, "Backup contains unknown binary assets")
    return bytes(image)
