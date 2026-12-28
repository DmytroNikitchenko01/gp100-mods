"""Presets with more than 8 effects: the packed chain of storage/patch_chain.c, read and written by the app and by the backup codec."""
import importlib
import struct
import zlib
from pathlib import Path

import pytest

from fake_og import FakeOg
from test_presets import make_prst
from gp100mods import presets
from gp100mods.editor import model
from gp100mods.editor import protocol as P

TOOLS = Path(__file__).resolve().parent.parent / "firmware/opengp100/sources/tools"
# Written by the firmware's own functions (gp100_patch_insert, _update, _expression_set) in a host build. Without its CRC.
FIRMWARE_RECORD = bytes.fromhex(
    "00004c6f6e6720636861696e0000020b14011b000000000021090000000064008813374921000004840332000000311321000001c80088138813121e"
    "0e0000002c0156213c000001082e000000000000000025292b00000a0000f401473508000004580232008813000098380300000bbc0288138853d007"
    "8813a04f00000000000069410900000c20038813881300000000000051510500474fe8038813881388138813").ljust(0x240, b"\0") + bytes.fromhex("a1090000000040400000e040").ljust(0x32, b"\0") + struct.pack("<HH", 120, 50)
FIRMWARE_RECORD = FIRMWARE_RECORD.ljust(0x308, b"\0") + b"OG" + bytes(4)
# The same kind of record from the fork's 0.17.0, whose packed blocks look different.
FORK_RECORD = bytes.fromhex(
    "00004c6f6e6720636861696e0000020b2014001b1027212100001a270429293703216a271527102762310121242704290429c312000e2e272456013c"
    "442510271027102710272525072b10274227a64703084c271527042910270798090356270429983ad8270429b03610271027102728690a0960270429"
    "04291027102710272a510c0574270429042904290429").ljust(0x240, b"\0") + bytes.fromhex("a1090000000040400000e040").ljust(0x32, b"\0") + struct.pack("<HH", 120, 50)
FORK_RECORD = FORK_RECORD.ljust(0x308, b"\0") + b"OG" + bytes(4)
# (block id, family, algorithm, on, footswitches, the values that are not 0)
FIRMWARE_CHAIN = [
    (0, 3, 0, True, 0, {}), (1, 0, 0, True, 0, {0: 1, 1: 50}), (9, 6, 8, True, 0, {0: 9, 1: 0.5}), (2, 0, 9, True, 1, {0: 2, 1: 50, 2: 50}),
    (3, 1, 18, False, 3, {0: 3}), (4, 5, 2, True, 0, {0: -46}), (5, 4, 10, True, 0, {1: 5}), (6, 6, 2, True, 2, {0: 6, 1: 0.5, 2: 50}),
    (7, 7, 11, False, 0, {0: 7, 1: 50, 2: 500, 3: 20, 4: 50, 5: 400}), (8, 8, 9, True, 0, {0: 8, 1: 50, 2: 50}),
    (10, 0, 19, True, 0, {0: 10, 1: 50, 2: 50, 3: 50, 4: 50})]
FORK_CHAIN = [
    (0, 3, 0, True, 0, {}), (1, 0, 0, True, 0, {0: 1, 1: 50}), (9, 6, 8, True, 0, {0: 9, 1: 0.5}), (2, 0, 9, True, 1, {0: 2, 1: 50, 2: 50}),
    (3, 1, 18, False, 3, {0: 3}), (4, 5, 2, True, 0, {0: -46}), (5, 4, 10, True, 0, {1: 5}), (6, 6, 2, True, 2, {0: 6, 1: 0.5, 2: 50}),
    (7, 7, 11, False, 0, {0: 7, 1: 50, 2: 500, 3: 20, 4: 50, 5: 400}), (8, 8, 9, True, 0, {0: 8, 1: 50, 2: 50}),
    (10, 0, 19, True, 0, {0: 10, 1: 50, 2: 50, 3: 50, 4: 50})]


@pytest.fixture
def codec(monkeypatch):
    monkeypatch.syspath_prepend(str(TOOLS))
    return importlib.import_module("user_data_v1")


def with_crc(record):
    return bytes(record[:0x30A]) + struct.pack("<I", zlib.crc32(record[:0x30A]))


def test_the_app_reads_and_writes_what_the_firmware_wrote():
    patch = model.parse_record(FIRMWARE_RECORD)
    assert (patch.name, patch.tempo, patch.level) == ("Long chain", 120, 50)
    assert [(b.id, b.family, b.effect.index, b.enabled, b.footswitch, {i: v for i, v in enumerate(b.values) if v})
            for b in patch.blocks] == FIRMWARE_CHAIN
    assert (patch.expression.block_id, patch.expression.heel, patch.expression.toe) == (9, 3.0, 7.0)
    record = bytearray(FIRMWARE_RECORD)
    record[14:0x240] = bytes(0x240 - 14)
    assert model.write_chain(record, patch.blocks) == {b.id: b.id for b in patch.blocks} and record[14:16] == bytes([2, 11])
    # the same chain; only knobs at the end that are 0 are left out (the firmware stores all an effect has)
    assert [vars(b) for b in model.read_chain(record)] == [vars(b) for b in model.read_chain(FIRMWARE_RECORD)]
    assert record[0x240:] == FIRMWARE_RECORD[0x240:]


def test_a_chain_that_fits_is_stored_as_earlier_versions_know_it():
    patch = model.parse_record(FIRMWARE_RECORD)
    record = bytearray(FIRMWARE_RECORD)
    ids = model.write_chain(record, patch.blocks[2:10])
    assert record[14:16] == bytes([1, 8]) and ids == {9: 0, 2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 7: 6, 8: 7}      # like the pedal
    assert [(b.algorithm_id, b.values, b.footswitch) for b in model.read_chain(record)] == [
        (b.algorithm_id, b.values, b.footswitch) for b in patch.blocks[2:10]]


def test_records_that_make_no_sense_are_refused():
    for at, value in ((14, 3), (15, 33), (15, 40), (0x10, 0x10)):                 # version, count, count, family 0
        record = bytearray(FIRMWARE_RECORD)
        record[at] = value
        with pytest.raises(ValueError):
            model.parse_record(bytes(record))
    blocks = model.parse_record(FIRMWARE_RECORD).blocks
    with pytest.raises(ValueError, match="too many"):
        model.write_chain(bytearray(FIRMWARE_RECORD), blocks * 3)
    delay = next(b for b in blocks if b.family == 7)
    many = [model.Block(i, 7, delay.algorithm_id, True, [1.0] * 15) for i in range(17)]
    with pytest.raises(ValueError, match="no room"):                                 # 17 x (6 + 30) bytes
        model.write_chain(bytearray(FIRMWARE_RECORD), many)


def test_an_effect_of_a_later_firmware_is_kept():
    record = bytearray(FIRMWARE_RECORD)
    record[0x12:0x16] = bytes([99, 0, 0, 3])                                         # an effect this app does not know
    block = model.parse_record(bytes(record)).blocks[0]
    assert block.effect is None and block.algorithm_id == 0x03000063


def test_a_backup_keeps_a_long_chain(codec):
    record = with_crc(FIRMWARE_RECORD)
    preset = codec.decode_preset(record, 4)
    assert len(preset["chain"]) == 11 and preset["expression"]["effect_position"] == 2
    assert [(e["family_id"], e["enabled"], e["footswitch_mask"]) for e in preset["chain"]] == [
        (family, on, switches) for _, family, _, on, switches, _ in FIRMWARE_CHAIN]
    back = codec.encode_preset(preset)
    assert len(back) == len(record) and back[14:16] == bytes([2, 11]) and codec.decode_preset(back, 4) == preset
    assert [b.values for b in model.read_chain(back)] == [b.values for b in model.read_chain(record)]
    short = dict(preset, chain=preset["chain"][:8])
    assert codec.encode_preset(short)[14:16] == bytes([1, 8])
    assert codec.decode_preset(codec.encode_preset(short), 4) == short


def test_effects_are_added_until_the_power_is_used_up():
    fake = FakeOg()
    fake.protocol, fake.power = 10, 76
    client = P.Client(fake)
    assert client.hello()["max_blocks"] == 32
    trem = min((e for f in range(9) for e in fake.cat.effects(f)), key=lambda e: e.cost)      # the cheapest effect
    used = fake.cat.chain_cost([b.effect for b in fake._chain()])
    while used + trem.cost <= 76:
        client.insert_block(1, trem.family, trem.index)
        used += trem.cost
        if len(client.chain()) == 32:
            break
    ids = client.chain()
    assert len(ids) == 32 and sorted(ids) == list(range(32))
    client.set_param(31, 0, 42.0)
    assert next(b for b in model.read_chain(client.read_patch()) if b.id == 31).values[0] == 42.0
    amp = fake.cat.effects(2)[0]
    client.remove_block(3)
    while True:
        try:
            client.insert_block(0, amp.family, amp.index)
        except P.PedalError as error:
            assert error.status in (5, 7)
            break
    # short again and saved: other firmware can load it
    while len(client.chain()) > 5:
        client.remove_block(5)
    assert fake.record[14] == 1 and max(client.chain()) < 8
    client.save()
    assert fake.stored[0][14:16] == bytes([1, 5])


def test_the_converter_keeps_all_nine_blocks_of_a_factory_preset(tmp_path):
    path = make_prst(tmp_path / "a.prst")
    path.write_text(path.read_text().replace('effectState="0"', 'effectState="1"'))
    (preset,) = presets.load_prst(path)
    blocks = model.read_chain(preset.record)
    assert len(blocks) == 9 and {b.family for b in blocks} == set(range(9)) and preset.record[14] == 2
    assert all(b.values == [5.0 * k for k in range(15)] for b in blocks)
    assert model.parse_record(preset.record).expression.block_id == next(b.id for b in blocks if b.family == 0)


def test_long_presets_of_the_fork_are_still_read(codec):
    """Preset files and backups made with 0.11 to 0.17 of DmytroNikitchenko's fork."""
    patch = model.parse_record(FORK_RECORD)
    assert [(b.id, b.family, b.effect.index, b.enabled, b.footswitch, {i: v for i, v in enumerate(b.values) if v})
            for b in patch.blocks] == [(*c[:5], {k: struct.unpack("<f", struct.pack("<f", v))[0] for k, v in c[5].items()}) for c in FORK_CHAIN]
    assert model._read_fork_chain(FIRMWARE_RECORD, 11) is None
    decoded = codec.decode_preset(with_crc(FORK_RECORD), 0)
    assert [(e["family_id"], e["enabled"], {int(k): v for k, v in e["parameters"].items() if v}) for e in decoded["chain"]] == [
        (b.family, b.enabled, {i: v for i, v in enumerate(b.values) if v}) for b in patch.blocks]


def test_three_expression_links_in_a_backup(codec):
    record = bytearray(FIRMWARE_RECORD)
    assert codec.decode_preset(with_crc(record), 0).get("expression_more") is None
    links = [model.Expression(9, 0, 3, 7), model.Expression(2, 1, 0, 50), model.Expression(9, 1, 0.5, 1)]
    model.write_links(record, links, 2)
    patch = model.parse_record(bytes(record) if len(record) == model.RECORD_BYTES else with_crc(record))
    assert patch.links == links and next(b for b in patch.blocks if b.id == 2).footswitch != model.FS_TOE       # it has a footswitch
    portable = codec.decode_preset(with_crc(record), 0)
    assert [x["toe_switch"] for x in (portable["expression"], *portable["expression_more"])] == [False, True, False]
    again = codec.encode_preset(portable)
    order = [b.id for b in patch.blocks]
    back = model.read_links(again)
    assert [(order[x.block_id], x.parameter, x.heel, x.toe) for x in back] == [(x.block_id, x.parameter, x.heel, x.toe) for x in links]
    assert again[model.EXP_START + model.EXP_TOE_SWITCH] == 2
    assert codec.decode_preset(again, 0) == portable


def test_the_tuner_settings_in_a_backup(codec):
    settings = {name: 0 for name in codec.SETTINGS_FIELDS.values() if name}
    settings.update(limiter_release_db_per_sec=15, global_eq={name: 0.0 for name in codec.EQ_FIELDS}, dsp_limits=[0, 0, 0], tempo=[0, 0], balance=0)

    def through(value):
        stored = codec.encode_settings(value)
        image = bytearray(b"\xff" * sum(count * codec.SECTOR_BYTES for _, count in codec.RANGES))
        codec.write(image, codec.SETTINGS_STORE, stored)
        return codec.decode_settings(image)
    assert "tuner_more" not in through(settings)
    settings["tuner_more"] = {"capo": 3, "view": 2, "own_tunings": [[], [24, 28, 34, 39]]}
    assert through(settings) == settings                              # and no second output set appears out of nothing
    settings["tuner_more"]["capo"] = 13
    with pytest.raises(ValueError):
        codec.encode_settings(settings)
