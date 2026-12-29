"""The OpenGP100 group and the "pedal power" display: the app's group and costs come from the firmware's own table
(opengp100_params.json, made by tools/dump_effect_catalog.c) and must agree with it."""
import pytest
from PySide6.QtWidgets import QApplication

from conftest import themed_app
from gp100mods.app.add_effect_dialog import AddEffectDialog
from gp100mods.app.power import PowerCard
from gp100mods.editor import model

EXTRAS = {"Studio Comp", "Limiter", "Analog Octaver", "EHX Bassballs", "MXR M82 Envelope", "EHX Big Muff '74", "Psyche", "Vocal Wah", "Rotary Speaker"}


@pytest.fixture(scope="module")
def qapp():
    return themed_app()


@pytest.fixture(scope="module")
def cat():
    return model.catalog()


def test_group_is_the_pedals_group(cat):
    og = cat.og_effects()
    assert [n for n, _ in cat.groups].count("OG100") == 1
    assert {e.name for e in og if not e.extra} == EXTRAS | {"NAM"}
    assert {e for e in og if e.extra} == {e for f in range(9) for e in cat.effects(f) if e.extra} and len(og) >= 41


def test_nam_only_in_opengp100_extras_also_elsewhere(cat):
    others = {m for name, members in cat.groups if name != "OG100" for m in members}
    for e in cat.og_effects():
        assert ((e.family, e.index) in others) == (e.name in EXTRAS or e.extra), e.name
    assert "NAM" not in [e.name for e in cat.family_effects(0)]
    assert EXTRAS & {e.name for e in cat.family_effects(0)}          # the Pre FX extras stay there


def test_costs_and_budget(cat):
    assert cat.cpu_budget == 76 and cat.cpu_budget_usb == 70
    nam = next(e for e in cat.og_effects() if e.name == "NAM")
    assert nam.cost == 37 and cat.percent(nam.cost) == 49
    assert all(e.cost > 0 for e in cat.og_effects())
    assert cat.chain_cost([nam]) == 37
    assert cat.chain_cost([nam, nam]) == 37 + 76              # a second NAM is charged the whole budget
    assert cat.chain_cost([None]) == 0
    cab = cat.effects(4)[0]                                   # only a chain's first cabinet has the fast memory
    assert cab.cost < cat.cpu_next_cabinet
    assert cat.block_costs([cab, nam, None, cab]) == [cab.cost, 37, 0, cat.cpu_next_cabinet]


def test_add_dialog_lists_opengp100(qapp, cat):
    d = AddEffectDialog(cat)
    texts = [d.groups.item(i).text() for i in range(d.groups.count())]
    own = len(cat.og_effects())
    assert f"OpenGP100  ({own})" in texts and "Drive  (27)" in texts
    d.groups.setCurrentRow(texts.index(f"OpenGP100  ({own})"))
    assert d.effects.count() == own
    names = [d.effects.item(i).text() for i in range(own)]
    assert names[0] == "NAM" and sorted(names) == sorted(e.name for e in cat.og_effects())
    d.effects.setCurrentRow(names.index("NAM"))
    d._accept()
    assert d.choice == (0, next(e.index for e in cat.og_effects() if e.name == "NAM"))


def test_power_card(qapp, cat):
    nam = next(e for e in cat.og_effects() if e.name == "NAM")
    cab = cat.effects(4)[0]
    blocks = [model.Block(0, 0, nam.id, True, [0] * 15, nam), model.Block(1, 4, cab.id, True, [0] * 15, cab)]
    card = PowerCard()
    card.set_chain(blocks, cat)
    assert card.percent_used == cat.percent(37 + cab.cost)
    assert card.measured.isHidden()
    card.set_measured({"cpu_last": 78.4, "cpu_peak": 100.2})
    assert not card.measured.isHidden() and not card.history                    # the first answer covers more than a second: no point
    card.set_measured({"cpu_last": 60.0, "cpu_peak": 62.0})
    card.set_measured({"cpu_last": 60.0, "cpu_peak": 90.4})
    assert list(card.history) == [(62.0, False), (90.4, False)] and "highest 90%" in card.summary.text()
    card.set_measured(None)
    assert card.measured.isHidden() and not card.history
    assert card.usb_note.text() == "OK with USB audio"          # NAM + cabinet (39) fits the USB audio limit (70)
    # with two more cabinets and a tremolo it does not: the card says so, and says what the pedal does when it streams
    trem = cat.effects(6)[8]
    blocks += [model.Block(2, 4, cab.id, True, [0] * 15, cab), model.Block(3, 4, cab.id, True, [0] * 15, cab), model.Block(4, 6, trem.id, True, [0] * 15, trem)]
    card.set_chain(blocks, cat)
    assert card.percent_used == cat.percent(37 + cab.cost + 2 * cat.cpu_next_cabinet + trem.cost)
    assert "Too heavy for USB audio" in card.usb_note.text()
    card.set_measured({"cpu_last": 50.0, "cpu_peak": 60.0, "usb_audio": True, "usb_shed": 1})
    assert "USB audio is on: 1 effect is switched off" in card.usb_note.text()
    card.set_measured(None)
    card.set_chain(blocks[:1], cat)                           # NAM alone (37) fits
    assert card.usb_note.text() == "OK with USB audio"
    card.set_chain(blocks, cat)
    card.set_mode("fullpower")
    assert card.bar.usb_budget == card.bar.budget and "Full power" in card.usb_note.text()
    card.set_mode("auto")
    assert card.bar.usb_budget < card.bar.budget
    card.set_chain(blocks + [blocks[0]], cat)                 # two NAMs: over the limit
    assert card.percent_used > 100


def test_bar_scale_is_fixed_when_the_limit_is_lowered(qapp, cat):
    cat.cpu_budget, cat.cpu_budget_usb = 61, 30                # the user lowered the limits (80 % and 39 % of 76)
    try:
        card = PowerCard()
        nam = next(e for e in cat.og_effects() if e.name == "NAM")
        blocks = [model.Block(0, 0, nam.id, True, [0] * 15, nam)]
        card.set_chain(blocks, cat)
        assert card.percent_used == round(100 * 37 / 76) == cat.percent(37)             # 100 % is still 76 units
        assert card.bar.ref == 76 and card.bar.budget == 61 and card.bar.usb_budget == 30
        card.grab()
    finally:
        cat.cpu_budget, cat.cpu_budget_usb = cat.cpu_ref, 70


def test_every_opengp100_effect_is_documented_and_has_its_own_icon(cat):
    """New effects need more than code: catches a missing docs entry or the default icon (see notes/CHECKLISTS.md)."""
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    doc = (root / "docs" / "new-effects.md").read_text(encoding="utf-8")
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "(docs/new-effects.md)" in readme                     # the README links the list instead of repeating it
    art = root / "src" / "gp100mods" / "data" / "effect_art"
    pictures = {p.name: p.read_bytes() for p in art.glob("f*_*.png") if "unknown" not in p.name}
    for e in cat.og_effects():
        assert f"[{e.name}]" in doc or f"| {e.name} |" in doc, f"{e.name}: no row in docs/new-effects.md"
        # the first ten have a section each; the ones that came after 0.6.0 have their row (the docs stay short)
        assert e.name == "NAM" or e.extra or f"## {e.name}" in doc, f"{e.name}: no section in docs/new-effects.md"
        own = f"f{e.family}_{e.index}.png"
        assert own in pictures, f"{e.name}: no app icon {own} (run tools/dump_effect_art.c)"
        same = [n for n, data in pictures.items() if n != own and data == pictures[own]]
        assert not same, f"{e.name}: icon {own} is identical to {same} (default art?)"
