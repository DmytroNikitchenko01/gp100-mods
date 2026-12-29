"""The effect builder's guide: every mission can be finished, practice leaves nothing behind, and every block has its plain words."""
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtWidgets import QFileDialog

from gp100mods import fxbuilder as fx
from gp100mods.app import fx_guide, fx_palette, fx_texts
from gp100mods.fxbuilder import audition, library
from gp100mods.fxbuilder.graph import IN, OUT
from test_editor_gui import qapp  # noqa: F401
from test_fx_page import page  # noqa: F401

MISSIONS = [m.key for m in fx_guide.MISSIONS]


@pytest.fixture
def guide(page, monkeypatch):                                                         # noqa: F811
    """The builder with somebody's unsaved effect on it. "Play riff" counts as pressed: a test has no sound output."""
    monkeypatch.setattr(fx_guide, "audition", SimpleNamespace(available=lambda: False))
    page.open_entry(next(e for e in library.examples() if e.path.stem == "harm_trem"))
    page.graph.set_param(page.graph.nodes[0]["id"], "crossover", 900)
    page._changed()
    page.knob_values[page.graph.controls[0]["name"]] = 7
    assert page.dirty
    return page


def node(page, kind):                                                                # noqa: F811
    return next(n["id"] for n in page.graph.nodes if n["type"] == kind)


def wire(page, a, b, out=0, into=0):                                                  # noqa: F811
    page.graph.connect(a if a == IN else node(page, a), out, b if b == OUT else node(page, b), into)


def turn(page, kind, name, value):                                                    # noqa: F811
    page.graph.set_param(node(page, kind), name, value)


def speed_knob(page):                                                                 # noqa: F811
    lfo = node(page, "lfo")
    page.scene.put_on_knob(lfo, next(p for p in page.graph.spec(lfo)["params"] if p["name"] == "rate"), -2)


def new_name(page):                                                                   # noqa: F811
    page.name.setText("Mine")
    page._name_edited()


# what the person does at each step; None = press Play riff
SOLVED = {
    "sound": [lambda p: p.add_block("shaper"), lambda p: wire(p, IN, "shaper"), lambda p: wire(p, "shaper", OUT), None,
              lambda p: turn(p, "shaper", "drive", 20)],
    "move": [None, lambda p: p.add_block("lfo"), lambda p: wire(p, "lfo", "vca", 0, 1), lambda p: turn(p, "lfo", "rate", 5)],
    "mix": [None, lambda p: p.add_block("mix"), lambda p: (wire(p, IN, "mix"), wire(p, "delay", "mix", 0, 1)), lambda p: wire(p, "mix", OUT),
            lambda p: turn(p, "mix", "gain_b", .5)],
    "touch": [None, lambda p: p.add_block("env"), lambda p: wire(p, IN, "env"), lambda p: wire(p, "env", "filter", 0, 1),
              lambda p: turn(p, "filter", "mod", 3)],
    "knob": [None, speed_knob, lambda p: p.knob_rows[0].slider.setValue(800), lambda p: p._knob_edited(0, "name", "Speed")],
    "own": [None, lambda p: p.graph.set_param(p.graph.nodes[0]["id"], "drive", 9), new_name, lambda p: p.save()],
}


def solve(page, key):                                                                 # noqa: F811
    coach = page.coach
    for at, act in enumerate(SOLVED[key]):
        assert coach.at == at, f"step {coach.at + 1} instead of {at + 1}: {coach.say.text()}"
        if act is None:
            assert page.last_blob is not None, "nothing to play: " + page.problem.text()
        else:
            coach.look()
            assert coach.at == at, "the step counts as done before anything was done"
            act(page)
            if key != "own" or at < 3:
                page.scene.rebuild()
                page._changed()
        coach.look()
    assert coach.at == len(SOLVED[key]) == len(fx_guide.MISSIONS[coach.index].steps) and not coach.skip.isVisible()


@pytest.mark.parametrize("key", MISSIONS)
def test_a_mission_can_be_finished_and_its_effect_makes_sound(guide, key):
    guide.start_mission(MISSIONS.index(key))
    solve(guide, key)
    assert fx_guide.done_missions() == {key}
    assert guide.last_blob is not None
    if audition.available():
        y = audition.render(guide.last_blob, audition.builtin_riff(), [c["default"] for c in guide.graph.controls], amp=True)
        assert np.abs(y).max() > .01


def test_practice_saves_nothing_and_the_open_effect_comes_back(guide, monkeypatch):
    mine, asked = guide.graph, []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: asked.append(a) or ("", ""))
    monkeypatch.setattr(guide, "_open_send", lambda *a: asked.append(a))
    guide.start_mission(0)
    draft = (guide.lib_dir / library.DRAFT).read_bytes()                                     # also safe should the app close now
    for i in range(5):
        solve(guide, MISSIONS[i])
        for act in (guide.save, guide.export_file, guide.send, guide._save_draft):
            act()
        assert guide.coach.active
        if i < 4:
            guide.coach.next.click()
    assert not asked and library.my_effects(guide.lib_dir) == [] and (guide.lib_dir / library.DRAFT).read_bytes() == draft
    guide.coach.close_btn.click()
    assert guide.graph is mine and guide.dirty and not guide.coach.active and guide.graph.nodes[0]["params"]["crossover"] == 900
    assert guide.knob_values[mine.controls[0]["name"]] == 7
    guide._save_draft()
    assert library.my_effects(guide.lib_dir) == []                                           # the draft is still this effect's


def test_the_last_mission_really_saves_and_stays_on_its_effect(guide):
    guide.start_mission(MISSIONS.index("own"))
    solve(guide, "own")
    guide.coach.close_btn.click()
    assert [e.name for e in library.my_effects(guide.lib_dir)] == ["Mine"] and guide.graph.name == "Mine" and not guide.coach.active
    assert library.draft_load(guide.lib_dir).name == "Harm Trem"                             # what was open before is not lost


def test_opening_another_effect_ends_the_mission(guide):
    guide.start_mission(1)
    guide.open_entry(library.examples()[0])
    assert not guide.coach.active and guide.coach.isHidden() and guide.graph.name == library.examples()[0].name


def test_every_block_value_and_example_has_plain_words():
    blocks = fx.table()["blocks"]
    assert [b["name"] for b in blocks if not all(fx_texts.BLOCKS.get(b["name"], ("",)))] == []
    assert [(b["name"], p["name"]) for b in blocks for p in b["params"] if not fx_texts.value(b["name"], p["name"])] == []
    assert {e.path.stem for e in library.examples()} == set(fx_texts.EFFECTS)


def test_blocks_are_found_by_what_they_do_names_first():
    names = fx_palette.block_names()
    assert {"delay", "multitap"} <= set(fx_palette.found(names, "echo")) and "filter" in fx_palette.found(names, "wah")
    assert fx_palette.found(names, "delay")[0] == "delay" and fx_palette.found(names, "zzz") == []
