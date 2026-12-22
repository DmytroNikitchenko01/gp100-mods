"""The effect builder's editing model: build Harm Trem from scratch, round trips, refusals, undo."""
import json

import pytest

from gp100mods import fxbuilder as fx
from gp100mods.fxbuilder.graph import IN, OUT, Graph, GraphError
from test_fxbuilder import HARM


def harm_from_scratch() -> Graph:
    g = Graph()
    g.name, g.short = "Harm Trem", "HarmTr"
    for name, unit, lo, hi, d in (("Rate", "Hz", 0.5, 12, 4), ("Depth", "", 0, 99, 60), ("Tone", "", 0, 99, 50), ("VOL", "", 0, 99, 50)):
        g.add_control(name, unit, lo, hi, d)
    split = g.add_node("split", 40, 160, {"crossover": 800})
    lfo = g.add_node("lfo", 40, 20, {"rate": 4, "depth": 0.6, "wave": 0})
    high = g.add_node("vca", 300, 120)
    low = g.add_node("vca", 300, 220)
    mix = g.add_node("mix", 560, 170)
    g.connect(IN, 0, split, 0)
    g.connect(split, 0, low, 0)           # low band
    g.connect(split, 1, high, 0)          # high band
    g.connect(lfo, 0, high, 1)
    g.connect(lfo, 1, low, 1)
    g.connect(low, 0, mix, 0)
    g.connect(high, 0, mix, 1)
    g.connect(mix, 0, OUT, 0)
    g.set_map(0, lfo, "rate", "direct")
    g.set_map(1, lfo, "depth", "linear", 0, 1)
    g.set_map(2, split, "crossover", "exp", 200, 3000)
    g.set_map(3, mix, "gain_a", "linear", 0, 2)
    g.set_map(3, mix, "gain_b", "linear", 0, 2)
    return g


def test_harm_trem_from_scratch_is_the_shipped_recipe():
    g = harm_from_scratch()
    assert g.check() == fx.compile_recipe(fx.load_ogfx(HARM))        # byte for byte
    assert g.cost() == 6 and g.problems() == []


def test_open_and_save_round_trip(tmp_path):
    doc = fx.load_ogfx(HARM)
    g = Graph.from_recipe(doc)
    assert g.check() == fx.compile_recipe(doc)
    p = tmp_path / "x.ogfx"
    assert g.save(p) is True
    assert fx.compile_recipe(json.loads(p.read_text())) == fx.compile_recipe(doc)
    assert Graph.load(p).check() == fx.compile_recipe(doc)
    g2 = Graph.from_recipe(fx.blob_to_recipe(fx.compile_recipe(doc)))  # read back from a pedal slot (no positions)
    assert g2.check() == fx.compile_recipe(doc)


def test_chorus_fixture_means_the_same_after_a_round_trip():
    """The fixture numbers its buffers its own way; the graph numbers them again. The recipe must stay valid, cost the same, be stable
    (a second round trip changes nothing) and sound the same."""
    import pathlib
    import numpy as np
    from gp100mods.fxbuilder import audition as A
    doc = json.loads((pathlib.Path(__file__).parent / "data" / "chorus.ogfx").read_text())
    again = Graph.from_recipe(doc).to_recipe()
    assert fx.cost_units(again) == fx.cost_units(doc)
    assert Graph.from_recipe(again).to_recipe()["blocks"] == again["blocks"]
    if A.available():
        t = np.arange(20000) / 44100
        x = (0.3 * np.sin(2 * np.pi * 330 * t)).astype(np.float32)
        assert np.allclose(A.render(fx.compile_recipe(again), x), A.render(fx.compile_recipe(doc), x), atol=1e-6)


def test_incompatible_cables_are_refused():
    g = Graph()
    lfo, vca, delay = g.add_node("lfo"), g.add_node("vca"), g.add_node("delay")
    with pytest.raises(GraphError, match="control output into audio input"):
        g.connect(lfo, 0, vca, 0)
    with pytest.raises(GraphError, match="audio output into control input"):
        g.connect(IN, 0, vca, 1)
    with pytest.raises(GraphError, match="from an output to an input"):
        g.connect(OUT, 0, vca, 0)
    g.connect(IN, 0, vca, 0)
    g.connect(vca, 0, delay, 0)
    with pytest.raises(GraphError, match="loop"):
        g.connect(delay, 0, vca, 0)
    ok, why = g.can_connect(lfo, 0, vca, 1)
    assert ok and why == ""
    ok, why = g.can_connect(vca, 0, vca, 0)
    assert not ok and "itself" in why


def test_an_input_takes_one_cable_a_new_one_replaces_it():
    g = Graph()
    a, b, m = g.add_node("vca"), g.add_node("vca"), g.add_node("mix")
    g.connect(IN, 0, a, 0)
    g.connect(IN, 0, b, 0)
    g.connect(a, 0, m, 0)
    g.connect(b, 0, m, 0)
    assert [c["src"] for c in g.cables if c["dst"] == m] == [b]
    g.disconnect(m, 0)
    assert g.cable_into(m, 0) is None


def test_unfinished_graphs_say_what_is_missing(tmp_path):
    g = Graph()
    assert sorted(g.problems()) == ["Add at least one block", "Out: connect something to the output"]
    v = g.add_node("vca")
    assert any("connect its input" in p for p in g.problems())
    with pytest.raises(GraphError):
        g.to_recipe()
    p = tmp_path / "draft.ogfx"
    assert g.save(p) is False                                        # saved as a draft, opens again as it was
    again = Graph.load(p)
    assert [n["type"] for n in again.nodes] == ["vca"] and again.problems() == g.problems()


def test_limits_are_enforced_in_plain_words():
    g = Graph()
    a, b = g.add_node("delay"), g.add_node("delay")
    assert not any("memory" in p for p in g.problems())              # two short delays fit
    g.set_param(a, "time", 1400), g.set_param(b, "time", 1400)
    assert any("1024 KB of memory, at most 512 KB" in p for p in g.problems())
    g.set_param(a, "time", 100), g.set_param(b, "time", 100)
    assert not any("memory" in p for p in g.problems()) and g.memory() == 2 * 64 * 1024
    g = Graph()
    for _ in range(24):
        g.add_node("vca")
    with pytest.raises(GraphError, match="at most 24 blocks"):
        g.add_node("vca")
    g = Graph()
    for i in range(10):
        g.add_control(f"K{i}")
    with pytest.raises(GraphError, match="at most 10 knobs"):
        g.add_control("K")


def test_too_many_live_signals_is_refused(monkeypatch):
    from gp100mods.fxbuilder import graph as graph_module
    monkeypatch.setattr(graph_module, "MAX_BUFFERS", 8)               # the real limit (16) needs more blocks than a test wants to wire
    g = Graph()
    split = g.add_node("split")
    g.connect(IN, 0, split, 0)
    lfos = [g.add_node("lfo") for _ in range(4)]                     # 8 control outputs, all kept alive by the users below
    mixes = []
    vcas = []
    for i, l in enumerate(lfos):
        for port in (0, 1):
            v = g.add_node("vca") if len(vcas) < 12 - 4 - 1 - 2 else None
            if v is None:
                break
            g.connect(split, 0, v, 0)
            g.connect(l, port, v, 1)
            vcas.append(v)
    m = g.add_node("mix") if len(g.nodes) < 12 else None
    if m is not None:
        g.connect(vcas[0], 0, m, 0)
        g.connect(vcas[1], 0, m, 1)
        g.connect(m, 0, OUT, 0)
        with pytest.raises(GraphError, match="too many signals"):
            g.to_recipe()


def test_removing_a_block_removes_its_cables_and_knob_links():
    g = harm_from_scratch()
    lfo = g.nodes[1]["id"]
    g.remove_node(lfo)
    assert all(lfo not in (c["src"], c["dst"]) for c in g.cables) and all(m["node"] != lfo for m in g.maps)
    assert any("connect its input" not in p for p in g.problems()) or g.problems() == []
    with pytest.raises(GraphError):
        g.node(lfo)
    g.remove_control(0)                                              # knob 0 (Rate) gone: the others move up
    assert [c["name"] for c in g.controls] == ["Depth", "Tone", "VOL"]
    assert {m["control"] for m in g.maps} <= {0, 1, 2}


def test_undo_redo():
    g = Graph()
    a = g.add_node("vca")
    g.connect(IN, 0, a, 0)
    g.set_param(a, "gain", 2.0)
    g.move_node(a, 10, 20, checkpoint=True)
    assert g.node(a)["x"] == 10
    assert g.undo() and g.node(a)["x"] == 0
    assert g.undo() and g.node(a)["params"]["gain"] == 1.0
    assert g.undo() and g.cables == []
    assert g.undo() and g.nodes == []
    assert not g.undo()
    assert g.redo() and len(g.nodes) == 1
    for _ in range(5):
        g.redo()
    assert g.node(a)["x"] == 10
    g.undo()
    g.add_node("lfo")                                                 # a new edit drops the redo stack
    assert not g.redo()


def test_params_are_clamped_and_unknown_names_refused():
    g = Graph()
    f = g.add_node("filter")
    g.set_param(f, "freq", 99999)
    assert g.node(f)["params"]["freq"] == 18000
    with pytest.raises(GraphError):
        g.set_param(f, "nope", 1)
    with pytest.raises(GraphError):
        g.set_map(0, f, "freq")                                       # no knob yet


def test_dry_signal_kept_alongside_the_wet_path():
    """A parallel dry/wet mix: Mix reads the dry input and the delay's wet output, and writes the effect's audio."""
    g = Graph()
    d = g.add_node("delay", params={"time": 150, "feedback": 0.4})
    m = g.add_node("mix")
    g.connect(IN, 0, d, 0)
    g.connect(IN, 0, m, 0)
    g.connect(d, 0, m, 1)
    g.connect(m, 0, OUT, 0)
    doc = g.to_recipe()
    assert [b["type"] for b in doc["blocks"]] == ["delay", "mix"]
    assert doc["blocks"][0]["in"] == [0, None] and doc["blocks"][0]["out"][0] == 1        # the wet signal must not clobber the dry one
    assert doc["blocks"][1]["in"] == [0, 1] and doc["blocks"][1]["out"][0] == 0
    fx.compile_recipe(doc)
    assert Graph.from_recipe(doc).to_recipe()["blocks"] == doc["blocks"]


def test_a_block_that_overwrites_the_dry_signal_waits_for_its_readers():
    g = Graph()
    f = g.add_node("filter")                                          # created first, but feeds Out, so it must come last
    v = g.add_node("vca")
    m = g.add_node("mix")
    g.connect(IN, 0, v, 0)
    g.connect(v, 0, m, 0)
    g.connect(IN, 0, m, 1)
    g.connect(m, 0, f, 0)
    g.connect(f, 0, OUT, 0)
    doc = g.to_recipe()
    assert [b["type"] for b in doc["blocks"]] == ["vca", "mix", "filter"]
    fx.compile_recipe(doc)


def test_over_budget_is_visible_in_the_cost():
    g = Graph()
    prev = IN
    for _ in range(12):
        n = g.add_node("split")                                       # the most expensive block
        g.connect(prev, 0, n, 0) if prev == IN else g.connect(prev, 0, n, 0)
        prev = n
    assert g.cost() == -(-12 * 28 // 10)
