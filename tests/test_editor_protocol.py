"""The live-edit client against a fake pedal that follows the same byte protocol as vendor_sysex_og_edit.c."""
import struct

import pytest

from gp100mods.editor import protocol as P


def nib(raw):                       # same coding the firmware uses
    return b"".join(bytes([b >> 4, b & 15]) for b in raw)


class FakeOg:
    def __init__(self):
        self.record = bytearray(range(256)) * 3 + bytearray(14)          # 782 bytes
        self.record = self.record[:0x30e]
        self.params = {(0, 1): 5.0}
        self.modified, self.enabled, self.saved, self.calls = False, {0: True}, 0, []
        self.names = [f"P{i:02d}" for i in range(99)]

    def exchange(self, address, cls, raw):
        self.calls.append((address, cls, bytes(raw)))
        if address == P.HELLO:
            assert cls == P.READ and raw == b""
            return bytes([0, 1, 8, 96, 9]) + struct.pack("<H", 0x30e)
        if address == P.STATUS:
            return bytes([0]) + struct.pack("<H", 3) + bytes([int(self.modified), 1])
        if address == P.READ_PATCH:
            c = raw[0]
            if c >= 9:
                return bytes([1])
            return bytes([0, c]) + bytes(self.record[c * 96:(c + 1) * 96])
        if address == P.READ_NAMES:
            s, n = raw
            return bytes([0, s, n]) + b"".join(self.names[s + i].encode().ljust(12, b"\0") for i in range(n))
        if address == P.SET_PARAM:
            assert cls == P.WRITE and len(raw) == 6
            block, idx = raw[0], raw[1]
            if block != 0:
                return bytes([3])
            value = max(0.0, min(99.0, struct.unpack("<f", raw[2:])[0]))
            self.params[(block, idx)] = value
            self.modified = True
            return bytes([0]) + struct.pack("<f", value)
        if address == P.SET_ENABLED:
            self.enabled[raw[0]] = bool(raw[1]); return bytes([0])
        if address == P.REPLACE_BLOCK:
            return bytes([5]) if struct.unpack("<H", raw[2:])[0] > 100 else bytes([0])
        if address == P.SAVE:
            self.saved += 1; self.modified = False; return bytes([0])
        if address == P.RECALL:
            self.modified = False; return bytes([0])
        raise AssertionError(hex(address))


def test_reads():
    fake = FakeOg(); c = P.Client(fake)
    assert c.hello() == {"protocol": 1, "max_blocks": 8, "chunk_bytes": 96, "chunks": 9, "record_bytes": 0x30e}
    assert c.status() == {"position": 3, "modified": False, "blocks": 1, "output": None}
    assert c.read_patch() == bytes(fake.record)
    assert c.names(0, 20) == [f"P{i:02d}" for i in range(20)]       # chunks of at most 8
    assert all(len(raw) == 2 and raw[1] <= 8 for a, _, raw in fake.calls if a == P.READ_NAMES)


def test_writes_and_errors():
    fake = FakeOg(); c = P.Client(fake)
    assert c.set_param(0, 1, 42.5) == 42.5
    assert c.set_param(0, 1, 500.0) == 99.0                          # the pedal clamps, the client reports it
    with pytest.raises(P.PedalError, match="no such block"):
        c.set_param(5, 0, 1.0)
    c.set_enabled(0, False); assert fake.enabled[0] is False
    c.replace_block(0, 0, 3)
    with pytest.raises(P.PedalError, match="processing power"):
        c.replace_block(0, 0, 500)
    c.save(); assert fake.saved == 1
    c.recall(3)
    c.hello()
    classes = {a: cl for a, cl, _ in fake.calls}
    assert classes[P.SAVE] == P.WRITE and classes[P.HELLO] == P.READ


def test_addresses_are_midi_safe():
    for a in (P.HELLO, P.STATUS, P.READ_PATCH, P.READ_NAMES, P.SET_PARAM, P.SET_ENABLED, P.REPLACE_BLOCK, P.SAVE, P.RECALL):
        assert all(b < 0x80 for b in a.to_bytes(4, "big"))
        assert a != 0x12002000                                          # never the stock "enter recovery" address


def test_set_fields_and_refusals():
    from fake_og import FakeOg
    fake = FakeOg()
    c = P.Client(fake)
    c.set_fields("My Tone", 55, 100)
    assert bytes(fake.record[2:9]) == b"My Tone" and fake.modified
    with pytest.raises(P.PedalError):
        c.set_fields("x", 101, 100)
    with pytest.raises(ValueError):
        c.set_fields("twelve chars", 50, 100)


def test_footswitch_assignment_and_the_toe_switch_rule():
    from fake_og import FakeOg as PresetFake               # the fake with a real preset record
    from gp100mods.editor import model
    fake = PresetFake()
    c = P.Client(fake)

    def switches():
        return [b.footswitch for b in model.parse_record(c.read_patch()).blocks]
    assert switches() == [model.FS_NONE, model.FS_NONE]
    c.set_footswitch(0, model.FS_BOTH)
    c.set_footswitch(1, model.FS_PLUS)
    c.set_enabled(0, False)                                     # bypass keeps the assignment
    assert switches() == [model.FS_BOTH, model.FS_PLUS]
    assert not model.parse_record(c.read_patch()).blocks[0].enabled
    with pytest.raises(P.PedalError):
        c.set_footswitch(0, model.FS_TOE)                       # the expression pedal is not linked to this effect
    c.set_expression(0, 0, 0.0, 50.0)
    c.set_footswitch(0, model.FS_TOE)
    assert switches() == [model.FS_TOE, model.FS_PLUS]
    c.set_expression(0, 1, 0.0, 50.0)                           # another knob of the same effect keeps the toe switch
    assert switches()[0] == model.FS_TOE
    c.set_expression(1, 0, 0.0, 50.0)                           # moving the link to another effect drops it
    assert switches() == [model.FS_NONE, model.FS_PLUS]
    c.set_footswitch(1, model.FS_TOE)
    c.clear_expression()
    assert switches() == [model.FS_NONE, model.FS_NONE]
    with pytest.raises(P.PedalError):
        c.set_footswitch(7, model.FS_PLUS)
    with pytest.raises(P.PedalError):
        c.set_footswitch(0, 5)


def test_sync_is_on_from_half_like_the_firmware():
    from gp100mods.editor import model
    effect = next(e for e in model.catalog().effects(7) if e.name == "Digital Delay")
    time = next(p for p in effect.params if p.name == "Time")
    for value, synced in ((0.0, False), (0.3, False), (0.5, True), (0.7, True), (1.0, True)):
        values = [0.0] * model.PARAMS_PER_BLOCK
        values[time.sync_slot] = value
        view = model.Block(0, 7, effect.id, True, values, effect).view(time)
        assert (view.max == 10.0) == synced, value
