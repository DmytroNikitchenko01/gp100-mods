"""The knobs a cabinet has beside VOL since protocol 15 (firmware: audio/effects/cab/cabinet_shape.h)."""
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from conftest import themed_app
from gp100mods import presets
from gp100mods.editor import model, preset_file
from gp100mods.editor.protocol import PROTOCOL_VERSION
from test_editor_gui import control, page_with, stored, wait_for

SOURCES = Path(__file__).resolve().parents[1] / "firmware/opengp100/sources"
AMP = "Marshall JCM800"


@pytest.fixture(scope="module")
def qapp():
    return themed_app()


@pytest.fixture
def cat():
    c = model.catalog()
    c.set_pedal(None, 15)
    yield c
    c.set_pedal(None, 15)
    c.cab_names = {}


@pytest.fixture
def cabs(cat):
    return cat.effects(model.CABINET_FAMILY)


def block(effect, **knobs):
    values = [0.0] * 15
    for p in effect.params:
        values[p.slot] = float(knobs.get(p.name.replace(" ", ""), p.default))
    return model.Block(0, effect.family, effect.id, True, values, effect)


def test_every_cabinet_has_them_and_they_start_at_nothing(cabs):
    assert len(cabs) == 60 and len({e.params for e in cabs}) == 1
    params = cabs[0].params
    assert [p.name for p in params] == ["VOL", "Low Cut", "Hi Cut", "Mic", "Distance", "Cab 2", "Blend", "Spread", "Room"]
    assert [p.slot for p in params] == list(range(1, 10)) and all(p.default == 0 for p in params[1:])     # older presets have 0 there
    low, high, second = params[1], params[2], params[model.SECOND_CABINET]
    assert low.texts[0] == high.texts[0] == "Off" and (low.texts[99], high.texts[99]) == ("500Hz", "1.0kHz") and len(low.texts) == 100
    assert second.choices[0] == "Off" and second.choices[1] == cabs[0].name and second.choices[41] == "User 01" and len(second.choices) == 61
    assert not second.linkable and all(p.linkable for p in params if p is not second)


def test_what_they_cost_is_what_the_firmware_charges(cat, cabs):
    source = (SOURCES / "storage/patch_chain.c").read_text(encoding="utf-8")
    table = source[source.index("s_cabinet_costs[] = {"):]
    in_source = [int(n) for n in re.findall(r", (\d+)u\}", table[:table.index("};")])]
    assert [cost for _, cost in cat.cpu_cabinet_knobs] == in_source and all(in_source)
    cost = lambda *chain, links=(): cat.chain_cost(chain, links)
    plain = cabs[3].cost
    assert cost(cabs[3]) == cost(block(cabs[3])) == cost(block(cabs[3], Blend=20, Spread=50, VOL=99)) == plain
    cuts, second, room = in_source
    assert cost(block(cabs[3], LowCut=1)) == cost(block(cabs[3], Mic=-5, Distance=9)) == plain + cuts
    assert cost(block(cabs[3], Cab2=7, Room=1)) == plain + second + room
    assert cost(cabs[0], block(cabs[3], Room=1)) == plain + cat.cpu_next_cabinet + room
    assert cost(block(cabs[3]), links=[model.Expression(0, 0, 0, 99), model.Expression(0, 8, 0, 50)]) == plain + room          # the expression pedal turns Room up at any time


def test_the_cuts_are_lines_in_the_frequencies(qapp, cat, cabs):
    low, high = cabs[0].params[1:3]
    for p in (low, high):                                    # the hertz of the line are those the knob shows
        for knob in range(1, 100):
            (name, f, text), = model.cabinet_cuts([block(cabs[0], **{p.name.replace(" ", ""): knob})])
            assert name == p.name and text == p.texts[knob]
            shown = float(text.rstrip("kHz")) * (1000 if "k" in text else 1)
            assert abs(f - shown) <= (51 if "k" in text else .51)
    off = block(cabs[0], LowCut=50)
    off.enabled = False
    assert model.cabinet_cuts([off, block(cabs[1])]) == [] and len(model.cabinet_cuts([block(cabs[0], LowCut=50), block(cabs[1], LowCut=50)])) == 1
    p = page_with(qapp, [(4, cabs[8].name, {}), (2, AMP, {})], protocol=15)
    try:
        curves = p.spectrum.curves
        curves.resize(700, 150)
        look = lambda: (p.spectrum._look(), curves.cut_lines())[1]
        assert look() == []
        control(p, "Low Cut")._user_set(45)
        control(p, "Hi Cut")._user_set(40)
        (x, box, text), (x2, box2, text2) = look()
        assert text == f"Low Cut {low.texts[45]}" and text2 == f"Hi Cut {high.texts[40]}"
        assert abs(x - curves.x_of(model.CABINET_CUTS["Low Cut"](45))) < .01 and x < x2
        for b in (box, box2):
            assert curves.area().contains(b)
        curves.grab()
        p._toggle(p.patch.blocks[0], False)
        assert look() == []
    finally:
        p.shutdown(); p.close()


def test_an_older_pedal_has_vol_alone(cat):
    cat.set_pedal(None, 14)
    assert all([p.name for p in e.params] == ["VOL"] for e in cat.effects(4))
    assert model.second_cabinet(block(cat.effects(4)[0])) == 0
    cat.set_pedal(None, 15)
    assert len(cat.effects(4)[0].params) == 9 and PROTOCOL_VERSION >= 15


# The kind of numbers that Valeton's converted files hold behind a cabinet's VOL, a few of them possible ones
LEFTOVERS = [72, 50, 65280, 65535, 65535, 65535, 50, 50, 1535, 12800] + [0] * 5
TURNED = [0, 40, 30, 20, -50, 99, 15, -20, 70, 40] + [0] * 5


def record_with(values, cat):
    """A record with one cabinet block that holds `values`."""
    record = bytearray.fromhex(json.loads((Path(presets.__file__).parent / "data/opengp100_catalog.json").read_text())["template"])
    model.write_chain(record, [model.Block(0, 4, cat.effects(4)[0].id, True, list(values))])
    return bytes(record)


def test_leftovers_of_old_presets_are_not_knobs(cat):
    (old,) = model.parse_record(record_with(LEFTOVERS, cat)).blocks
    assert old.values[:2] == [72, 50] and old.values[2:10] == [0] * 8                  # VOL stays, none of the rest counts
    (new,) = model.parse_record(record_with(TURNED, cat)).blocks
    assert new.values == TURNED                                                        # what the knobs can do is never taken away


def test_the_converter_writes_no_leftovers(cat):
    preset = ET.Element("presets", ppName="Old", ppBPM="120", ppVolume="50")
    for family, name in enumerate(presets.FAMILIES):
        e = ET.SubElement(preset, "Effect", effectModuleName=name, effectState="1" if family == 4 else "0",
                          effectCode=str(cat.effects(family)[0].id), x=str(family))
        for i, v in enumerate(LEFTOVERS if family == 4 else [0] * 15):
            e.set(f"params_{i}", str(v))
    record = presets.convert_preset(preset).record
    cab = next(b for b in model._stored_chain(record) if b.family == 4)               # as stored, before any reader
    assert cab.values[1] == 50 and cab.values[2:10] == [0] * 8


def test_converted_presets_use_none_of_them():
    """Valeton's presets have a cabinet with VOL: what the converter writes must not turn a knob they never had."""
    record = json.loads((Path(presets.__file__).parent / "data/opengp100_catalog.json").read_text())["template"]
    for b in model.parse_record(bytes.fromhex(record)).blocks:
        assert b.family != 4 or not any(b.values[2:10])


def test_the_editor_turns_them(qapp, cat, cabs):
    p = page_with(qapp, [(4, cabs[8].name, {}), (2, AMP, {})], protocol=15)
    try:
        before = p.power.cost
        low, second = control(p, "Low Cut"), control(p, "Cab 2")
        assert low.text() == "Off" and second.text() == "Off" and second.exp_state is None and low.exp_state is False
        low.start_typing()
        low._edit.setText("80")                              # hertz, not the step of the knob
        low._finish_typing()
        assert low.text() in ("79Hz", "80Hz", "81Hz") and wait_for(lambda: stored(p, "Low Cut") == low.value(), qapp)
        assert p.power.cost == before + cat.cpu_cabinet_knobs[0][1]
        wait_for(lambda: False, qapp, 300)                   # the capture names arrive late and build the panel anew
        control(p, "Cab 2")._user_set(15)
        assert wait_for(lambda: stored(p, "Cab 2") == 15, qapp) and control(p, "Cab 2").text() == cabs[14].name
        p.cabs_changed([{"name": "My Mesa"}] + [None] * 19)
        assert control(p, "Cab 2").choices[41] == "My Mesa" and control(p, "Cab 2").choices[42] == "User 02"
    finally:
        p.shutdown(); p.close()


def test_a_knob_the_pedal_has_no_power_for_goes_back(qapp, cat, cabs):
    p = page_with(qapp, [(4, cabs[8].name, {})], protocol=15)
    try:
        p.fake.power = cabs[8].cost
        control(p, "Room")._user_set(40)
        assert wait_for(lambda: p.patch and control(p, "Room").value() == 0, qapp) and stored(p, "Room") == 0
        control(p, "VOL")._user_set(77)
        assert wait_for(lambda: stored(p, "VOL") == 77, qapp)
    finally:
        p.shutdown(); p.close()


def test_a_preset_file_names_both_cabinets(cat, cabs):
    patch = model.Patch("Two", 120, 50)
    patch.blocks = [block(cabs[42], Cab2=45, HiCut=40)]
    names = {3: "Mine", 5: "Other"}
    text = preset_file.dump(patch, None, names)
    again, uses = preset_file.load(text, cat)
    assert again.blocks[0].values == patch.blocks[0].values
    assert [(u["slot"], u["name"]) for u in uses] == [(3, "Mine"), (5, "Other")] and not preset_file.missing(uses, None, names)
    assert [u["slot"] for u in preset_file.missing(uses, None, {3: "Mine"})] == [5]
    patch.blocks = [block(cabs[2], Cab2=12)]                  # a factory cabinet is on every pedal
    assert preset_file.load(preset_file.dump(patch, None, names), cat)[1] == []
