"""Leaving effects out of an update file: the packed code, the bundled firmware, the card on Firmware > Build, and the Editor with a pedal that has
only some effects."""
import lzma
import random
import struct
import zlib

import pytest

from gp100mods import bundle, effect_choice as X
from gp100mods.editor import model
from gp100mods.editor import protocol as P

from conftest import themed_app
from fake_og import FakeOg

@pytest.fixture(scope="module")
def qapp():
    return themed_app()


CODE = random.Random(1).randbytes(40000)                       # does not pack


@pytest.fixture
def firmware():
    """A small section 0 with a code stream, and its map: 0:1 and 1:2 have code of their own and share some."""
    raw = bytearray(CODE)
    raw[1000:1072] = b"\xff" * 72
    raw = bytes(raw)
    stream = lzma.compress(raw, lzma.FORMAT_RAW, filters=X.FILTERS)
    at = 0x3000
    sec0 = bytearray(b"\xff" * X.CODE_END)
    sec0[at:at + X.HEADER.size + len(stream)] = X.HEADER.pack(X.MAGIC, 30000, 10000, len(stream), zlib.crc32(raw)) + stream
    sec0 += b"behind the code"
    effect_map = X.EffectMap(at, 1000, len(raw), {"0:1": 5000, "1:2": 3000, "4:0": 0}, (
        (frozenset({"0:1"}), ((5000, 5000),)), (frozenset({"1:2"}), ((20000, 1000), (31000, 2000))),
        (frozenset({"0:1", "1:2"}), ((12000, 4000),))))
    return bytes(sec0), effect_map, raw


def test_everything_chosen_changes_nothing(firmware):
    sec0, effect_map, _ = firmware
    assert X.apply(sec0, effect_map, ()) is sec0
    assert X.installed(sec0, effect_map) == {"0:1", "1:2", "4:0"}


def test_an_effect_that_is_left_out_is_overwritten_and_its_bit_is_cleared(firmware):
    sec0, effect_map, raw = firmware
    out = X.apply(sec0, effect_map, {"0:1"})
    assert len(out) == len(sec0) and out[:0x3000] == sec0[:0x3000] and out[X.CODE_END:] == b"behind the code"
    new = X._unpack(out, effect_map.header)[1]
    assert new[5000:10000] == X.GONE * 5000 and X.free_bytes(out, effect_map) > X.free_bytes(sec0, effect_map) + 4500
    masks = struct.unpack_from("<9Q", new, 1000)
    assert masks[0] == 2 ** 64 - 1 - 2 and all(m == 2 ** 64 - 1 for m in masks[1:])
    keep = [i for i in range(len(raw)) if not (5000 <= i < 10000 or 1000 <= i < 1072)]
    assert all(new[i] == raw[i] for i in keep)                     # also the code it shares with 1:2
    end = X.CODE_END - X.free_bytes(out, effect_map)
    assert out[end:X.CODE_END] == b"\xff" * (X.CODE_END - end)


def test_shared_code_goes_with_the_last_effect_that_needs_it(firmware):
    sec0, effect_map, _ = firmware
    new = X._unpack(X.apply(sec0, effect_map, {"0:1", "1:2"}), effect_map.header)[1]
    assert new[12000:16000] == X.GONE * 4000 and new[31000:33000] == X.GONE * 2000


def test_a_wrong_map_or_effect_is_refused(firmware):
    sec0, effect_map, _ = firmware
    with pytest.raises(X.ChoiceError):
        X.apply(sec0, effect_map, {"7:7"})
    for change in ({"header": 0x3004}, {"installed": 2000}, {"raw_size": 39999}):
        other = X.EffectMap(**{**effect_map.__dict__, **change})
        with pytest.raises(X.ChoiceError):
            X.apply(sec0, other, {"0:1"})
    damaged = bytearray(sec0)
    damaged[0x3000 + X.HEADER.size + 500] ^= 1
    with pytest.raises(X.ChoiceError):
        X.apply(bytes(damaged), effect_map, {"0:1"})


# ------------------------------------------------------------------------------------------ the firmware in the app
@pytest.fixture(scope="module")
def shipped():
    fw = bundle.latest(bundle.load_manifest())
    if fw.effect_map() is None:
        pytest.skip("the bundled firmware has no effect map")
    return fw.load(), fw.effect_map()


def test_the_bundled_firmware_can_lose_any_effect_and_all_of_them(shipped):
    sec0, effect_map = shipped
    full = X.free_bytes(sec0, effect_map)
    assert X.free_bytes(X.apply(sec0, effect_map, effect_map.effects), effect_map) > full + 150_000
    for name in ("0:21", "2:3", "7:9"):
        out = X.apply(sec0, effect_map, {name})
        assert X.installed(out, effect_map) == set(effect_map.effects) - {name}
        assert X.free_bytes(out, effect_map) > full


def test_the_map_knows_every_effect_of_the_catalog(shipped):
    cat = model.catalog()
    cat.set_user_fx({})                                  # another test may have left the ones of its pedal there
    known = {f"{e.family}:{e.index}" for e in cat._by_index.values()
             if not e.name.startswith("User ") and not cat.is_free_user_fx(e)}
    assert set(shipped[1].effects) == known


def test_the_ranges_stay_inside_the_code_and_off_the_list_of_effects(shipped):
    effect_map = shipped[1]
    used = sorted(r for _, ranges in effect_map.groups for r in ranges)
    assert all(a + n <= b for (a, n), (b, _) in zip(used, used[1:])) and used[-1][0] + used[-1][1] <= effect_map.raw_size
    assert not any(a < effect_map.installed + 72 and effect_map.installed < a + n for a, n in used)


# ------------------------------------------------------------------------------------------ the card and its window
@pytest.fixture
def card(qapp, tmp_path, shipped):
    from PySide6.QtCore import QSettings
    from gp100mods.app.effect_choice_card import EffectChoiceCard
    card = EffectChoiceCard(QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    card.set_firmware(bundle.latest(bundle.load_manifest()))
    return card


def test_the_card_remembers_the_choice_and_builds_it(card, shipped):
    from gp100mods.app.effect_choice_card import EffectChoiceCard
    assert card.left_out == set() and card.section0(shipped[0]) == shipped[0]
    card.set_left_out({"0:2", "2:3"})
    assert X.installed(card.section0(shipped[0]), shipped[1]) == set(shipped[1].effects) - {"0:2", "1:17", "2:3"}      # the booster's twin
    again = EffectChoiceCard(card.settings)
    again.set_firmware(bundle.latest(bundle.load_manifest()))
    assert again.left_out == {"0:2", "2:3"}


def test_the_window_shows_the_memory_as_effects_are_ticked(card, qapp):
    from PySide6.QtCore import Qt
    from gp100mods.app.effect_choice_card import EffectChoiceDialog
    dialog = EffectChoiceDialog(card.choices, ())
    before = dialog.meter.text.text()
    dialog.search.setText("NAM")
    item = next(dialog.list.item(i) for i in range(dialog.list.count()) if dialog.list.item(i).data(Qt.UserRole) == "0:21")
    item.setCheckState(Qt.Unchecked)
    dialog.measure()
    assert dialog.left_out == {"0:21"} and dialog.meter.text.text() != before
    dialog.search.clear()
    dialog._set_shown(False)
    assert dialog.left_out == set(card.choices.effects)
    dialog._everything()
    dialog.measure()
    assert dialog.left_out == set() and dialog.meter.text.text() == before


def test_the_card_warns_about_presets_that_need_a_left_out_effect(card):
    record = FakeOg().stored[0]                                  # a Big Muff and the first amplifier
    card.set_presets([record])
    assert not card.missing()
    card.set_left_out({"2:0"})
    assert list(card.missing().values()) == [["WAH"]] and card.warning.text()


# ------------------------------------------------------------------------------------------ the pedal says what it has
class Direct:
    def __init__(self, fake):
        self.fake = fake

    def exchange(self, address, cls, raw):
        return self.fake.exchange(address, cls, raw)


@pytest.fixture
def cat():
    cat = model.catalog()
    yield cat
    cat.on_pedal = None


def test_the_pedal_is_asked_for_its_effects(cat):
    fake = FakeOg()
    fake.protocol, fake.left_out = 17, {(2, 0)}
    have = P.Client(Direct(fake)).effects()
    assert (2, 0) not in have and (2, 1) in have
    cat.set_pedal(have, 17)
    amp = cat._by_index[(2, 0)]
    assert cat.missing(amp) and not cat.missing(cat._by_index[(2, 1)])
    assert cat.chain_cost([amp]) == 0                            # the pedal does not run it


def test_older_firmware_has_none_of_the_new_effects(cat):
    cat.set_pedal(None, 14)
    assert all(cat.missing(e) == e.extra for e in cat._by_index.values())


def test_the_add_window_hides_what_the_pedal_does_not_have(cat, qapp):
    from gp100mods.app.add_effect_dialog import ALL, AddEffectDialog
    cat.set_pedal({place for place in cat._by_index if place != (2, 1)}, 17)
    dialog = AddEffectDialog(cat)
    assert cat._by_index[(2, 1)] not in dialog._members(ALL) and cat._by_index[(2, 2)] in dialog._members(ALL)
