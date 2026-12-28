"""User effect slots over the OG edit protocol (protocol 10): client + fake pedal; the C side is tested in test_vendor_sysex_og_edit.c."""
import pytest

from fake_og import FakeOg
from gp100mods import fxbuilder as fx
from gp100mods.editor import protocol as P
from test_fxbuilder import HARM


@pytest.fixture
def pedal():
    fake = FakeOg()
    fake.protocol = 10
    return fake, P.Client(fake)


def test_empty_slots(pedal):
    _, c = pedal
    assert [s["state"] for s in c.fx_slots()] == [0] * 16
    assert c.fx_slot_blob(3) is None


def test_write_list_read_delete(pedal, monkeypatch):
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    fake, c = pedal
    blob = fx.compile_recipe(fx.load_ogfx(HARM))
    seen = []
    c.fx_slot_write(3, blob, progress=lambda a, b: seen.append((a, b)))
    assert seen[-1] == (len(blob), len(blob))
    info = c.fx_slot_info(3)
    assert info["state"] == 1 and info["name"] == "Harm Trem" and info["cost"] == 6 and info["controls"] == 4
    assert c.fx_slot_blob(3) == blob
    assert c.fx_slot_info(4)["state"] == 0
    c.fx_slot_delete(3)
    assert c.fx_slot_blob(3) is None


def test_bad_recipe_and_bad_arguments(pedal, monkeypatch):
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    _, c = pedal
    blob = bytearray(fx.compile_recipe(fx.load_ogfx(HARM)))
    blob[40] ^= 0xFF                       # CRC no longer matches: the pedal refuses it
    with pytest.raises(P.PedalError) as e:
        c.fx_slot_write(0, bytes(blob))
    assert "bad value" in str(e.value)
    with pytest.raises(ValueError):
        c.fx_slot_write(16, bytes(blob))
    with pytest.raises(ValueError):
        c.fx_slot_write(0, b"nope" * 8)
    with pytest.raises(P.PedalError):
        c.fx_slot_info(16)


def test_refused_recipes_are_listed_as_such(pedal):
    fake, c = pedal
    blob = bytearray(fx.compile_recipe(fx.load_ogfx(HARM)))
    blob[6] = 3                              # needs engine 3, the pedal has 2
    fake.fx_slots[7] = bytes(blob)
    assert c.fx_slot_info(7)["state"] == 2


def test_usage_for_the_overwrite_warning(pedal):
    fake, c = pedal
    assert c.fx_slot_usage(2) == []
    fake.fx_usage[2] = [3, 11]
    assert c.fx_slot_usage(2) == [3, 11]


# ---- backup / restore as recipes, and the Editor catalog

CHORUS = __import__("pathlib").Path(__file__).parent / "data" / "chorus.ogfx"


def _fill(fake):
    fake.fx_slots[2] = fx.compile_recipe(fx.load_ogfx(HARM))
    fake.fx_slots[9] = fx.compile_recipe(fx.load_ogfx(CHORUS))


def test_backup_restore_round_trip(pedal, monkeypatch):
    from gp100mods.fxbuilder import slots
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    fake, c = pedal
    _fill(fake)
    saved = slots.loads(slots.dumps(slots.backup(c)))          # through the file text
    assert sorted(saved["fx_slots"], key=int) == ["2", "9"]
    other, c2 = FakeOg(), None
    other.protocol = 10
    c2 = P.Client(other)
    written, skipped = slots.restore(c2, saved)
    assert written == [2, 9] and skipped == []
    assert other.fx_slots[2] == fake.fx_slots[2] and other.fx_slots[9] == fake.fx_slots[9]
    assert other.fx_slots[3] is None


def test_backup_skips_empty_corrupt_and_newer_slots(pedal):
    from gp100mods.fxbuilder import slots
    fake, c = pedal
    _fill(fake)
    bad = bytearray(fake.fx_slots[2]); bad[6] = 3                # needs engine 3: refused
    fake.fx_slots[4] = bytes(bad)
    fake.fx_slots[5] = b"OGFX" + bytes(40)                        # garbage
    assert list(slots.backup(c)["fx_slots"]) == ["2", "9"]


def test_restore_old_or_odd_files(pedal, monkeypatch):
    from gp100mods.fxbuilder import slots
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    fake, c = pedal
    assert slots.restore(c, {"format": slots.FORMAT}) == ([], [])   # a backup made without slots
    with pytest.raises(ValueError):
        slots.loads('{"fx_slots": {}}')                              # not our file
    rec = fx.blob_to_recipe(fx.compile_recipe(fx.load_ogfx(HARM)))
    rec["blocks"][0]["type"] = "NOPE"                                # a block type this app does not know
    written, skipped = slots.restore(c, {"fx_slots": {"1": rec, "40": rec, "3": fx.blob_to_recipe(fx.compile_recipe(fx.load_ogfx(HARM)))}})
    assert written == [3] and [s for s, _ in skipped] == [1, 40]


def test_editor_catalog_shows_user_effects(pedal):
    from gp100mods.editor import model
    fake, c = pedal
    _fill(fake)
    cat = model.Catalog(__import__("json").loads((__import__("pathlib").Path(model.__file__).parent.parent / "data" / "opengp100_params.json").read_text()))
    before = [e.name for e in cat.family_effects(6)]
    assert "Harm Trem" not in before and "(empty)" not in before      # no built-in recipes; empty slots are not offered
    cat.set_user_fx(c.fx_recipes())
    mod = {e.index: e for e in cat.effects(6)}
    first = model.USER_FX_FIRST
    assert mod[first + 2].name == "Harm Trem" and mod[first + 2].cost == 6 and [p.name for p in mod[first + 2].params][0] == "Rate"
    assert mod[first + 9].name == "Chorus" and len(mod[first + 9].params) == 3
    assert cat.by_id(6, mod[first + 9].id) is mod[first + 9]
    assert [e.name for e in cat.family_effects(6)].count("Chorus") == 1
    assert mod[first].name == "(empty)"
    cat.set_user_fx({})                                               # pedal without slots: back to placeholders
    assert [e.name for e in cat.effects(6) if model.is_user_fx(e)] == ["(empty)"] * 16


def test_every_edit_address_is_seven_bit_clean():
    """The address goes on the wire as four raw SysEx bytes: one of 0x80 or more is a MIDI status byte and cuts the message
    (found on a real pedal: 0x4f470080 got no reply; the sim and the fake pedal do not go through the USB MIDI stack)."""
    from gp100mods.editor import protocol as P
    addresses = {n: v for n, v in vars(P).items() if isinstance(v, int) and P.BASE <= v < P.BASE + 0x10000 and n.isupper() and n != "BASE"}
    assert len(addresses) > 25 and "FXSLOT_LIST" in addresses
    for name, value in addresses.items():
        assert all(b < 0x80 for b in value.to_bytes(4, "big")), f"{name} = {value:#x} has a byte of 0x80 or more"


def test_pedal_reports_its_engine_and_the_app_refuses_a_recipe_it_cannot_run(pedal):
    import struct
    import zlib
    from gp100mods.editor.protocol import PedalError
    fake, c = pedal
    fake.fx_engine = 1                                        # firmware from before switches
    assert c.fx_slot_info(0)["engine"] == 1
    blob = bytearray(fx.compile_recipe(fx.load_ogfx(fx.recipes_dir() / "harm_trem.ogfx")))
    blob[6:8] = struct.pack("<H", 2)                      # needs engine 2
    blob[12:16] = b"\0\0\0\0"
    blob[12:16] = struct.pack("<I", zlib.crc32(bytes(blob)) & 0xFFFFFFFF)
    with pytest.raises(PedalError, match="Update the pedal's firmware"):
        c.fx_slot_write(0, bytes(blob))
    assert fake.fx_slots[0] is None                        # nothing was sent
    fake.fx_engine = 2
    assert c.fx_slot_info(0)["engine"] == 2
