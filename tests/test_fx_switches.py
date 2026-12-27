"""Switches of the effect builder (controls with named options): the JSON, the blob, the firmware's parser and engine, the model."""
import copy
import json
import math
import random
import struct
import zlib
from pathlib import Path

import numpy as np
import pytest

from gp100mods import fxbuilder as fx
from gp100mods.editor import model
from gp100mods.editor import protocol as P
from gp100mods.fxbuilder import audition
from gp100mods.fxbuilder import compile as fxc
from gp100mods.fxbuilder.graph import Graph, GraphError

from fake_og import FakeOg
from test_fxbuilder import ROOT, SRC, cparse  # noqa: F401  (cparse: the firmware's parser, built for the PC)

FIXTURE = ROOT / "tests" / "data" / "switches.ogfx"


def doc() -> dict:
    return fx.load_ogfx(FIXTURE)


def changed(fn) -> dict:
    d = doc()
    fn(d)
    return d


def test_fixture_matches_the_embedded_c_copy():
    text = (SRC / "tests/audio/effects/builder/fx_switch_blob.h").read_text()
    body = text.split("SWITCHES[] = {")[1].split("};")[0]
    assert bytes(int(x, 16) for x in body.replace("\n", " ").replace(",", " ").split()) == fx.compile_recipe(doc())


def test_engine_version_is_the_firmwares():
    header = (SRC / "audio/effects/builder/fx_builder.h").read_text()
    assert f"#define GP100_FXB_ENGINE_VERSION {fx.table()['engine_version']}u" in header
    for name, value in (("MIN_OPTIONS", fxc.MIN_OPTIONS), ("MAX_OPTIONS", fxc.MAX_OPTIONS), ("OPTION_NAME_MAX", fxc.OPTION_MAX)):
        assert f"#define GP100_FXB_{name} {value}u" in header


# ------------------------------------------------------------ JSON and blob

def test_a_switch_goes_to_the_blob_and_back():
    blob = fx.compile_recipe(doc())
    assert struct.unpack_from("<HH", blob, 4) == (1, 2)                    # blob format 1, engine 2
    rec = fx.parse_blob(blob)
    assert fx.min_engine(rec) == 2
    voice = rec["controls"][0]
    assert (voice["options"], voice["min"], voice["max"], voice["default"], voice["unit"]) == (["Clean", "Crunch", "Lead"], 0, 2, 1, 0)
    assert "options" not in rec["controls"][2]
    back = fx.blob_to_recipe(blob)
    assert back["format"] == 2 and back["controls"][1] == {"name": "Echo", "options": ["1/4", "1/8."], "default": 0}
    assert back["maps"][0] == {"control": 0, "block": 0, "param": "drive", "curve": "steps", "values": [2, 18, 34]}
    assert fx.compile_recipe(back) == blob


def test_without_a_switch_nothing_is_new():
    for path in sorted(fx.recipes_dir().glob("*.ogfx")):
        if any("options" in c for c in fx.load_ogfx(path)["controls"]):
            continue
        blob = fx.compile_recipe(fx.load_ogfx(path))
        back = fx.blob_to_recipe(blob)
        assert back["format"] == 1 and struct.unpack_from("<H", blob, 6)[0] == 1 and 6 not in sections(blob)[1], path.stem
        graph = Graph.load(path)
        assert graph.to_recipe()["format"] == 1 and fx.compile_recipe(graph.to_recipe())[6] == 1


def test_format_and_the_fields_that_may_be_left_out():
    blob = fx.compile_recipe(doc())
    assert fx.compile_recipe(changed(lambda d: d.update(format=1))) == blob              # accepted; written back as 2
    assert fx.blob_to_recipe(blob)["format"] == 2
    assert fx.compile_recipe(changed(lambda d: [m.pop("curve") for m in d["maps"][:3]])) == blob
    assert fx.compile_recipe(changed(lambda d: d["controls"][0].update(min=5, max=9, unit="Hz"))) == blob   # mean nothing
    assert fx.parse_blob(fx.compile_recipe(changed(lambda d: d["controls"][0].pop("default"))))["controls"][0]["default"] == 0
    assert fx.parse_blob(fx.compile_recipe(changed(lambda d: d["maps"][0].update(values=[-5, 18, 999]))))["maps"][0]["values"] == [0, 18, 36]


BAD = {
    "one option": lambda d: d["controls"][0].update(options=["One"]),
    "nine options": lambda d: d["controls"][0].update(options=list("123456789")),
    "options not a list": lambda d: d["controls"][0].update(options="Clean"),
    "long name": lambda d: d["controls"][0].update(options=["Eightch8", "b", "c"]),
    "empty name": lambda d: d["controls"][0].update(options=["", "b", "c"]),
    "a number as a name": lambda d: d["controls"][0].update(options=[1, 2, 3]),
    "not ASCII": lambda d: d["controls"][0].update(options=["Höhe", "b", "c"]),
    "two of one name": lambda d: d["controls"][0].update(options=["a", "b", "a"]),
    "default past the end": lambda d: d["controls"][0].update(default=3),
    "default between": lambda d: d["controls"][0].update(default=0.5),
    "default NaN": lambda d: d["controls"][0].update(default=float("nan")),
    "a value missing": lambda d: d["maps"][0].update(values=[1, 2]),
    "a value too many": lambda d: d["maps"][0].update(values=[1, 2, 3, 4]),
    "no values": lambda d: d["maps"][0].pop("values"),
    "a value that is text": lambda d: d["maps"][0].update(values=["a", 2, 3]),
    "a value that is NaN": lambda d: d["maps"][0].update(values=[float("nan"), 2, 3]),
    "a linear link on a switch": lambda d: d["maps"][0].update(curve="linear"),
    "steps on a knob": lambda d: d["maps"][3].update(curve="steps", values=[0, 1]),
    "a knob on a note value": lambda d: d["maps"][3].update(param="sync"),
    "a switch on a count": lambda d: d.update(blocks=d["blocks"] + [{"type": "multitap", "in": [0], "out": [0]}]) or
                                   d["maps"][0].update(block=2, param="taps"),
    "format 3": lambda d: d.update(format=3),
}


@pytest.mark.parametrize("name", BAD)
def test_a_wrong_switch_is_refused(name):
    with pytest.raises(fx.RecipeError):
        fx.compile_recipe(changed(BAD[name]))


# ------------------------------------------------------------ damaged blobs: the app and the pedal refuse the same ones

def sections(blob: bytes) -> tuple:
    out, pos = {}, 16
    order = []
    while pos < len(blob):
        tag, flags, n = struct.unpack_from("<BBH", blob, pos)
        out[tag] = blob[pos + 4:pos + 4 + n]
        order.append(tag)
        pos += 4 + n
    return order, out


def sealed(order, parts, engine=2) -> bytes:
    body = b"".join(struct.pack("<BBH", t, 1, len(parts[t])) + parts[t] for t in order)
    head = b"OGFX" + struct.pack("<HHII", 1, engine, 16 + len(body), 0)
    return head[:12] + struct.pack("<I", zlib.crc32(head + body)) + body


def c_and_python(cparse, blob) -> bool:
    """Both accept the blob and read the same, or both refuse it."""
    try:
        rec = fx.parse_blob(blob)
    except fx.RecipeError:
        rec = None
    said = cparse(blob)
    assert (rec is None) == (said == "ERR"), f"python {'refuses' if rec is None else 'accepts'}, C says {said}: {blob.hex()}"
    if rec is None:
        return False
    assert f" mem={fx.memory_bytes(rec)} " in said and said.startswith(f"OK {rec['name']}|{rec['short']}|{rec['group']} cost={fx.cost_units(rec)} ")
    for i, c in enumerate(rec["controls"]):
        if c.get("options"):
            assert f" switch{i}:{c['default']:g},{','.join(c['options'])}" in said, said
    for k, m in enumerate(rec["maps"]):
        if "values" in m:
            assert f" values{k}: " + " ".join(f"{fx.compile.f32(v):.9g}" for v in m["values"]) in said, said
    return True


def test_c_and_python_on_the_broken_cases(cparse):
    blob = fx.compile_recipe(doc())
    order, parts = sections(blob)
    assert order[-1] == 6 and c_and_python(cparse, blob) and c_and_python(cparse, sealed(order, parts))
    switches, controls, maps = parts[6], parts[2], parts[4]

    def put(data, at, value):
        return data[:at] + bytes(value) + data[at + len(value):]

    def with_part(tag, payload):
        return sealed(order, {**parts, tag: payload})

    head = 1 + 1 + len("Voice") + 1            # count, name, then unit and three floats of the first control
    nan, inf = struct.pack("<f", math.nan), struct.pack("<f", math.inf)
    first = 1 + 2                              # section 6: count, control, options, then the first name
    broken = {
        "no switches": put(switches, 0, [0]), "too many switches": put(switches, 0, [200]), "a switch too few": put(switches, 0, [1]),
        "control out of range": put(switches, 1, [3]), "control 255": put(switches, 1, [255]), "a switch on the knob": put(switches, 1, [2]),
        "no options": put(switches, 2, [0]), "one option": put(switches, 2, [1]), "nine": put(switches, 2, [9]), "255": put(switches, 2, [255]),
        "name of no letters": put(switches, first, [0]), "name past the section": put(switches, first, [200]),
        "control character": put(switches, first + 1, [31]), "not ASCII": put(switches, first + 1, [200]),
        "two of one name": switches.replace(b"\x06Crunch", b"\x05Clean", 1), "cut": switches[:-1], "a byte more": switches + b"\0",
        "NaN value": put(switches, len(switches) - 4, nan), "infinite value": put(switches, len(switches) - 4, inf),
    }
    for name, payload in broken.items():
        assert not c_and_python(cparse, with_part(6, payload)), name
    for name, at, value in (("unit", head, [1]), ("min", head + 1, struct.pack("<f", 1)), ("max", head + 5, struct.pack("<f", 3)),
                            ("default between", head + 9, struct.pack("<f", 0.5)), ("default past", head + 9, struct.pack("<f", 3)),
                            ("default NaN", head + 9, nan)):
        assert not c_and_python(cparse, with_part(2, put(controls, at, value))), name
    for name, at, value in (("linear on a switch", 4, [0]), ("direct on a switch", 4, [2]), ("unknown curve", 4, [4]),
                            ("steps on a knob", 1 + 3 * 12 + 3, [3]), ("link of no control", 1, [9])):
        assert not c_and_python(cparse, with_part(4, put(maps, at, value))), name
    assert not c_and_python(cparse, sealed([t for t in order if t != 6], parts)), "section 6 missing"
    assert not c_and_python(cparse, sealed(order + [6], parts)), "section 6 twice"
    assert not c_and_python(cparse, sealed(order, parts, engine=3)), "a newer engine"


def test_c_and_python_on_random_damage(cparse):
    rng = random.Random(43)
    blob = fx.compile_recipe(doc())
    order, parts = sections(blob)
    accepted = 0
    for _ in range(600):
        hurt = dict(parts)
        for _ in range(rng.choice((1, 1, 2, 3))):
            tag = rng.choice((6, 6, 6, 2, 4, 3, 1))
            data = bytearray(hurt[tag])
            if data:
                data[rng.randrange(len(data))] = rng.choice((rng.randrange(256), rng.randrange(10), 0))
            if rng.random() < .1:
                data = data[:rng.randrange(1, len(data) + 1)]
            hurt[tag] = bytes(data)
        # a changed letter may give a name the console cannot print back the same way: the compare below needs plain text
        accepted += c_and_python(cparse, sealed(order, hurt))
    assert accepted > 50


# ------------------------------------------------------------ the sound

def play(blob, controls):
    e = audition.Engine()
    e.load(blob, list(controls) + [0] * (10 - len(controls)))
    e.set_amp(False)
    e.set_enabled(True)
    t = np.arange(44100) / 44100
    x = (0.4 * np.sin(2 * np.pi * 220 * t) * (t < 0.1)).astype(np.float32)        # one short note, then its echoes
    out = np.concatenate([e.process(x[i:i + 441]) for i in range(0, len(x), 441)])
    e.close()
    return out


@pytest.mark.skipif(not audition.available(), reason="audition engine not built")
def test_an_option_sounds_like_its_values_set_by_hand():
    blob = fx.compile_recipe(doc())
    heard = []
    for voice, echo in ((0, 0), (1, 1), (2, 0), (2, 1)):
        d = doc()
        d["format"] = 1
        d["controls"] = d["controls"][2:]
        d["blocks"][0]["params"] = {"drive": d["maps"][0]["values"][voice], "level": d["maps"][1]["values"][voice]}
        d["blocks"][1]["params"]["sync"] = d["maps"][2]["values"][echo]
        d["maps"] = d["maps"][3:]
        by_hand = play(fx.compile_recipe(d), [40])
        switched = play(blob, [voice, echo, 40])
        assert np.abs(switched).max() > 0.05
        if echo == 0:                                                   # the same delay memory: the same samples
            np.testing.assert_array_equal(switched, by_hand)
        else:                                                           # by hand 1/8. alone takes a shorter ring: the echo is the same
            np.testing.assert_allclose(switched, by_hand, atol=1e-6)
        heard.append(switched)
    assert not np.array_equal(heard[0], heard[2]) and not np.array_equal(heard[2], heard[3])


# ------------------------------------------------------------ the pedal, backups, the Editor's catalog

def test_old_firmware_refuses_it_before_anything_is_written(monkeypatch):
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    fake = FakeOg()
    fake.protocol, fake.fx_engine = 10, 1
    client = P.Client(fake)
    with pytest.raises(P.PedalError, match="Update the pedal's firmware"):
        client.fx_slot_write(0, fx.compile_recipe(doc()))
    assert fake.fx_slots[0] is None and not [c for c in fake.calls if c[1] == P.WRITE]
    fake.fx_engine = 2
    client.fx_slot_write(0, fx.compile_recipe(doc()))
    assert client.fx_slot_info(0)["state"] == 1 and client.fx_recipes()[0]["controls"][0]["options"] == ["Clean", "Crunch", "Lead"]


def test_backup_and_restore_keep_the_switches(monkeypatch):
    from gp100mods.fxbuilder import slots
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    one, two = FakeOg(), FakeOg()
    one.protocol = two.protocol = 10
    one.fx_slots[4] = fx.compile_recipe(doc())
    saved = slots.loads(slots.dumps(slots.backup(P.Client(one))))
    assert slots.restore(P.Client(two), saved) == ([4], []) and two.fx_slots[4] == one.fx_slots[4]


def test_the_editor_gets_names_and_one_step_per_option():
    cat = model.Catalog(json.loads((Path(model.__file__).parent.parent / "data" / "opengp100_params.json").read_text()))
    cat.set_user_fx({0: fx.blob_to_recipe(fx.compile_recipe(doc()))})
    effect = cat.effects(6)[model.USER_FX_FIRST]
    voice, echo, repeats = effect.params
    assert (voice.choices, voice.min, voice.max, voice.default, voice.step) == (("Clean", "Crunch", "Lead"), 0, 2, 1, 1)
    assert echo.choices == ("1/4", "1/8.") and repeats.choices == () and effect.cost == fx.cost_units(doc())


# ------------------------------------------------------------ the builder's model

def two_knobs() -> Graph:
    g = Graph.load(fx.recipes_dir() / "harm_trem.ogfx")
    assert [c["name"] for c in g.controls] == ["Rate", "Depth", "Tone", "VOL"]
    return g


def links(g, control):
    return {(g.node(m["node"])["type"], m["param"]): m.get("values", (m["curve"], m["min"], m["max"])) for m in g.maps if m["control"] == control}


def test_a_switch_survives_open_save_and_drafts(tmp_path):
    g = Graph.load(FIXTURE)
    assert g.controls[0] == {"name": "Voice", "unit": "", "min": 0.0, "max": 2.0, "default": 1.0, "options": ["Clean", "Crunch", "Lead"]}
    out, was = fx.parse_blob(fx.compile_recipe(g.to_recipe())), fx.parse_blob(fx.compile_recipe(doc()))
    assert out["controls"] == was["controls"] and out["maps"] == was["maps"]        # the graph numbers the buffers its own way
    assert Graph.from_recipe(g.to_recipe()).to_recipe() == g.to_recipe() and g.to_recipe()["format"] == 2 and g.memory() == fx.memory_bytes(was) and g.cost() == fx.cost_units(doc())
    path = tmp_path / "s.ogfx"
    assert g.save(path) and Graph.load(path).to_recipe() == g.to_recipe()
    g.disconnect("out", 0)                                             # unfinished: kept as a draft
    assert not g.save(path)
    again = Graph.load(path)
    assert again.controls == g.controls and again.maps == g.maps


def test_knob_to_switch_and_back():
    g = two_knobs()
    before = copy.deepcopy((g.controls, g.maps))
    g.make_switch(2)                                                   # Tone: the crossover, exp 200..3000
    assert g.controls[2]["options"] == ["Off", "On"] and g.controls[2]["default"] == 1 and (g.controls[2]["min"], g.controls[2]["max"]) == (0, 1)
    assert links(g, 2) == {("split", "crossover"): [200, 3000]}
    assert fx.parse_blob(fx.compile_recipe(g.to_recipe()))["controls"][2]["options"] == ["Off", "On"]
    g.make_switch(2)                                                   # already one: nothing happens
    assert len(g._undo) == 1
    g.make_knob(2)
    assert "options" not in g.controls[2] and g.controls[2]["max"] == 99 and g.controls[2]["default"] == 99
    assert links(g, 2) == {("split", "crossover"): ("linear", 200, 3000)}
    g.undo(), g.undo()
    assert (g.controls, g.maps) == before
    g.make_switch(0)                                                   # Rate drives the LFO directly, in its own unit
    assert links(g, 0) == {("lfo", "rate"): [0.5, 12]}


def test_options_and_their_values():
    g = two_knobs()
    split = g.nodes[0]["id"]
    s = g.add_switch("Mode", ("Low", "High"))
    g.set_map(s, split, "crossover")                                   # takes the Tone knob's place, at the value it has
    assert links(g, s) == {("split", "crossover"): [800, 800]}
    g.set_option_value(split, "crossover", 1, 1e9)
    g.add_option(s, "Höchstleistung")
    assert g.controls[s]["options"] == ["Low", "High", "Hochstl"] and g.controls[s]["max"] == 2
    top = links(g, s)[("split", "crossover")][1]
    assert links(g, s)[("split", "crossover")] == [800, top, top] and top == g._param(split, "crossover")["max"]
    g.set_option_value(split, "crossover", 2, 100)
    g.rename_option(s, 2, "High")                                      # a taken name gets a number
    assert g.controls[s]["options"] == ["Low", "High", "High2"]
    g.update_control(s, default=2)
    g.remove_option(s, 0)
    assert g.controls[s]["options"] == ["High", "High2"] and g.controls[s]["default"] == 1 and links(g, s)[("split", "crossover")] == [top, 100]
    with pytest.raises(GraphError):
        g.remove_option(s, 0)
    for field in ("min", "max", "unit"):
        with pytest.raises(GraphError):
            g.update_control(s, **{field: 1})
    while len(g.controls[s]["options"]) < 8:
        g.add_option(s)
    with pytest.raises(GraphError):
        g.add_option(s)
    assert len(set(g.controls[s]["options"])) == 8
    assert fx.parse_blob(fx.compile_recipe(g.to_recipe()))["controls"][s]["max"] == 7
    for _ in range(50):
        g.undo()
    assert g.to_recipe() == two_knobs().to_recipe()


def test_only_a_switch_reaches_a_note_value():
    g = Graph.load(fx.recipes_dir() / "harm_trem.ogfx")
    lfo = next(n["id"] for n in g.nodes if n["type"] == "lfo")
    with pytest.raises(GraphError):
        g.set_map(0, lfo, "sync")
    s = g.add_switch("Time", ("1/4", "1/8"))
    g.set_map(s, lfo, "sync", values=[4, 7.2])
    assert links(g, s) == {("lfo", "sync"): [4, 7]}                      # whole numbers for a list
    fx.compile_recipe(g.to_recipe())
    g.update_control(s, default=1)
    g.make_knob(s)                                                     # a knob cannot: the block keeps the chosen note
    assert not links(g, s) and g.node(lfo)["params"]["sync"] == 7
    fx.compile_recipe(g.to_recipe())


def random_switched(rng) -> dict:
    """A recipe with random blocks, switches and knobs on any parameter a control can reach (note values too)."""
    types = [b["name"] for b in fx.table()["blocks"]] + ["delay", "stutter", "multitap", "diffuse", "lfo"] * 3
    d = {"name": "R", "short": "R", "controls": [{"name": "K"}], "maps": [], "blocks": []}
    for k in range(rng.randint(1, 3)):
        n = rng.randint(2, 8)
        d["controls"].append({"name": f"S{k}", "options": [f"o{i}" for i in range(n)], "default": rng.randrange(n)})
    kinds = {0: "audio"}
    for _ in range(rng.randint(1, 5)):
        spec = fx.block_by_name(rng.choice(types))
        ins, outs = [], []
        for p in spec["in"]:
            cands = [k for k, v in kinds.items() if p and v == p["kind"]]
            ins.append(rng.choice(cands) if cands and (p.get("required") or rng.random() < .5) else None)
        for p in spec["out"]:
            outs.append(None if p is None else rng.randrange(0, 5))
            if p is not None:
                kinds.setdefault(outs[-1], p["kind"])
        params = {p["name"]: rng.uniform(p["min"], p["max"]) for p in spec["params"] if rng.random() < .4}
        d["blocks"].append({"type": spec["name"], "in": ins, "out": outs, "params": params})
    for bi, b in enumerate(d["blocks"]):
        for p in fx.block_by_name(b["type"])["params"]:
            if len(d["maps"]) >= 32 or rng.random() > (.8 if p["name"] == "sync" else .25):
                continue
            c = rng.choice(d["controls"])
            if "options" in c and fxc.reachable(p, True):
                d["maps"].append({"control": c["name"], "block": bi, "param": p["name"], "curve": "steps",
                                  "values": [rng.uniform(p["min"], min(p["max"], p["min"] + 600)) for _ in c["options"]]})
            elif "options" not in c and fxc.reachable(p, False):
                d["maps"].append({"control": c["name"], "block": bi, "param": p["name"], "curve": "linear",
                                  "min": p["min"], "max": min(p["max"], p["min"] + 600)})
    return d


def test_c_and_python_on_random_switched_recipes(cparse):
    rng = random.Random(5)
    ok = sized = notes = 0
    for _ in range(1500):
        d = random_switched(rng)
        try:
            blob = fx.compile_recipe(d)
        except fx.RecipeError:
            continue
        ok += 1
        assert c_and_python(cparse, blob)
        sized += fx.memory_bytes(fx.parse_blob(blob)) > 0
        notes += any(m["param"] == "sync" and m["curve"] == "steps" for m in d["maps"])
    assert ok > 150 and sized > 40 and notes > 20, (ok, sized, notes)
