"""Effect builder: recipe format v1 (compiler, parser, validation) and its agreement with the firmware's C parser."""
import copy
import json
import random
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest

from gp100mods import fxbuilder as fx

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "firmware" / "opengp100" / "sources"
HARM = ROOT / "src" / "gp100mods" / "data" / "recipes" / "harm_trem.ogfx"

def frozen_v1() -> bytes:
    """The frozen blob lives once, in the C test (tests/audio/effects/builder/test_fx_parser.c)."""
    text = (SRC / "tests/audio/effects/builder/test_fx_parser.c").read_text()
    body = text.split("FROZEN_V1[] = {")[1].split("};")[0]
    return bytes(int(x, 16) for x in body.replace("\n", " ").replace(",", " ").split())


def harm():
    return fx.load_ogfx(HARM)


def resolved(blob):
    """The recipe a blob means, every parameter filled in (a default does not have to be written)."""
    rec = fx.parse_blob(blob)
    for b in rec["blocks"]:
        b["params"] = {p["id"]: b["params"].get(p["id"], p["default"]) for p in b["spec"]["params"]}
    return rec


def test_harm_trem_compiles_and_means_the_frozen_v1_blob():
    """A round-1 blob (every parameter written) and today's compile (defaults left out) are the same recipe."""
    blob = fx.compile_recipe(harm())
    assert resolved(blob) == resolved(frozen_v1())
    assert len(blob) < len(frozen_v1())
    assert fx.cost_units(harm()) == 6


def test_json_blob_round_trip():
    doc = harm()
    back = fx.blob_to_recipe(fx.compile_recipe(doc))
    assert fx.compile_recipe(back) == fx.compile_recipe(doc)
    assert [c["name"] for c in back["controls"]] == ["Rate", "Depth", "Tone", "VOL"]
    assert back["maps"][2]["curve"] == "exp"


def test_generated_tables_are_up_to_date():
    r = subprocess.run([sys.executable, str(SRC / "tools" / "gen_fx_tables.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + "\nrun tools/gen_fx_tables.py"


def reseal(blob: bytearray) -> bytes:
    blob[12:16] = b"\0\0\0\0"
    blob[12:16] = struct.pack("<I", zlib.crc32(bytes(blob)) & 0xFFFFFFFF)
    return bytes(blob)


def test_blob_refusals():
    good = bytearray(frozen_v1())
    with pytest.raises(fx.RecipeError, match="crc"):
        b = bytearray(good); b[-1] ^= 1; fx.parse_blob(bytes(b))
    with pytest.raises(fx.RecipeError, match="magic"):
        fx.parse_blob(b"nope" * 8)
    with pytest.raises(fx.RecipeError, match="length"):
        fx.parse_blob(bytes(good) + b"\0")
    with pytest.raises(fx.RecipeError, match="unknown format"):
        b = bytearray(good); b[4] = 2; fx.parse_blob(reseal(b))
    with pytest.raises(fx.RecipeError, match="newer firmware"):
        b = bytearray(good); b[6] = 2; fx.parse_blob(reseal(b))
    # unknown required section: refused; unknown optional: skipped
    extra = lambda flags: struct.pack("<BBH", 99, flags, 2) + b"xy"  # noqa: E731
    for flags, ok in ((1, False), (0, True)):
        b = bytearray(good) + extra(flags)
        b[8:12] = struct.pack("<I", len(b))
        if ok:
            assert fx.parse_blob(reseal(b))["name"] == "Harm Trem"
        else:
            with pytest.raises(fx.RecipeError, match="newer firmware"):
                fx.parse_blob(reseal(b))


def test_unknown_block_type_is_refused_not_guessed():
    blob = bytearray(frozen_v1())
    blk = blob.index(bytes([1, 1, 0, 0xFF, 1, 2, 1, 0]))   # split v1, in 0, in1 none, out 1,2, 1 param (id 0)
    blob[blk] = 60
    with pytest.raises(fx.RecipeError, match="newer firmware"):
        fx.parse_blob(reseal(blob))


def test_validation_messages():
    def bad(mut, match):
        d = copy.deepcopy(harm())
        mut(d)
        with pytest.raises(fx.RecipeError, match=match):
            fx.compile_recipe(d)
    bad(lambda d: d["blocks"][2].update({"in": [5, 3]}), "before anything writes")
    bad(lambda d: d["blocks"][2].update({"in": [3, 3]}), "wants audio")
    bad(lambda d: d["blocks"][0].update({"in": []}), "must be connected")
    bad(lambda d: d["blocks"][1].update({"out": [0, 4]}), "audio and control")
    bad(lambda d: d["blocks"][0].update({"out": [1, 1]}), "same buffer")
    bad(lambda d: d["blocks"][0].update({"out": [1, 16]}), r"buffer 16")
    bad(lambda d: (d["blocks"][1].update({"type": "step", "params": {}, "in": [0]}), d.update(maps=[])), "does not exist")
    bad(lambda d: d["blocks"][0]["params"].update({"nope": 1}), "unknown parameter")
    bad(lambda d: d["blocks"][0]["params"].update({"crossover": float("nan")}), "not finite")
    bad(lambda d: d["maps"][0].update({"control": "Nope"}), "no control")
    bad(lambda d: d["maps"][2].update({"min": 0}), "exponential")
    bad(lambda d: d["maps"][0].update({"curve": "wavy"}), "curve")
    bad(lambda d: d.update({"name": "x" * 13}), "name")
    bad(lambda d: d["controls"].extend([{"name": f"C{i}"} for i in range(8)]), "at most")
    bad(lambda d: d["blocks"].append({"type": "teleport"}), "unknown block")
    bad(lambda d: d.update({"blocks": []}), "at least one")
    bad(lambda d: d["blocks"].extend([{"type": "delay", "in": [0], "out": [5], "params": {"time": 1400}}] * 2), "of memory")
    bad(lambda d: d["controls"][0].update({"min": 5, "max": 1}), "min < max")


def test_every_block_compiles_with_defaults():
    for spec in fx.table()["blocks"]:
        ins = [None if p is None else (0 if p["kind"] == "audio" else 1) for p in spec["in"]]
        outs = [None if p is None else ([0, 4][n] if p["kind"] == "audio" else 5 + n) for n, p in enumerate(spec["out"])]
        doc = {"name": "T", "short": "T", "controls": [], "maps": [],
               "blocks": [{"type": "lfo", "in": [], "out": [1, 2]}, {"type": spec["name"], "in": ins, "out": outs}]}
        back = fx.parse_blob(fx.compile_recipe(doc))
        assert {p["id"]: p["default"] for p in spec["params"]} == \
            {p["id"]: back["blocks"][1]["params"].get(p["id"], p["default"]) for p in spec["params"]}, spec["name"]


# ------------------------------------------------------------ the C parser must agree

GCC = shutil.which("gcc")


@pytest.fixture(scope="module")
def cparse(tmp_path_factory):
    if not GCC:
        pytest.skip("gcc required")
    exe = tmp_path_factory.mktemp("fxb") / "fxb_parse"
    b = SRC / "audio" / "effects" / "builder"
    subprocess.run([GCC, "-O1", f"-I{SRC}", "-o", str(exe), str(Path(__file__).parent / "c" / "fxb_parse.c"),
                    str(b / "fx_builder.c"), str(b / "fx_block_table.c"), str(SRC / "audio/dsp/audio_biquad.c"), "-lm"], check=True)

    def run(blob: bytes, tmp=exe.parent / "b.bin"):
        tmp.write_bytes(blob)
        return subprocess.run([str(exe), str(tmp)], capture_output=True, text=True).stdout.strip()
    return run


def py_summary(blob):
    try:
        r = fx.parse_blob(blob)
    except fx.RecipeError:
        return "ERR"
    return r


def agree(cparse, blob):
    py = py_summary(blob)
    c = cparse(blob)
    assert (py == "ERR") == (c == "ERR"), f"python {'refuses' if py == 'ERR' else 'accepts'}, C says {c}"
    if py != "ERR":
        assert c.startswith(f"OK {py['name']}|{py['short']}|{py['group']} cost={fx.cost_units(py)} ")
        assert f" mem={fx.memory_bytes(py)} " in c, c[:60]
        assert f"blocks={len(py['blocks'])} controls={len(py['controls'])} maps={len(py['maps'])}" in c


def test_c_parser_agrees_on_harm_trem(cparse):
    agree(cparse, frozen_v1())
    assert cparse(frozen_v1()).startswith("OK Harm Trem|HarmTr|6 cost=6 mem=0 blocks=5")


def test_c_parser_agrees_on_mutations(cparse):
    rng = random.Random(7)
    base = frozen_v1()
    for _ in range(300):
        b = bytearray(base)
        for _ in range(rng.choice((1, 1, 2, 3))):
            b[rng.randrange(16, len(b))] = rng.randrange(256)
        try:
            agree(cparse, reseal(b))
        except AssertionError:
            print(bytes(b).hex()); raise


def test_c_parser_agrees_on_generated_recipes(cparse):
    rng = random.Random(3)
    types = [b["name"] for b in fx.table()["blocks"]]
    ok = 0
    withmem = 0
    for _ in range(400):
        doc = {"name": "R", "short": "R", "controls": [{"name": "A"}], "maps": [], "blocks": []}
        kinds = {0: "audio"}
        for _ in range(rng.randint(1, 6)):
            spec = fx.block_by_name(rng.choice(types))
            ins, outs = [], []
            for p in spec["in"]:
                if p is None:
                    ins.append(None); continue
                cands = [k for k, v in kinds.items() if v == p["kind"]]
                ins.append(rng.choice(cands) if cands and (p.get("required") or rng.random() < .5) else None)
            for p in spec["out"]:
                if p is None:
                    outs.append(None); continue
                outs.append(rng.randrange(0, 5))
                kinds.setdefault(outs[-1], p["kind"])
            params = {p["name"]: rng.uniform(p["min"] - 1, p["max"] + 1) for p in spec["params"] if rng.random() < .6}
            doc["blocks"].append({"type": spec["name"], "in": ins, "out": outs, "params": params})
        for _ in range(rng.randint(0, 3)):
            bi = rng.randrange(len(doc["blocks"]))
            spec = fx.block_by_name(doc["blocks"][bi]["type"])
            curve = rng.choice(["linear", "exp", "direct"])
            doc["maps"].append({"control": "A", "block": bi, "param": rng.choice(spec["params"])["name"], "curve": curve,
                                "min": rng.uniform(0.01, 500), "max": rng.uniform(0.01, 1500)})
        try:
            blob = fx.compile_recipe(doc)
        except fx.RecipeError:
            continue
        ok += 1
        withmem += fx.memory_bytes(fx.parse_blob(blob)) > 0
        agree(cparse, blob)
    assert ok > 20 and withmem > 3, (ok, withmem)


def test_chorus_fixture_matches_the_embedded_c_copy():
    """tests/audio/effects/builder/test_fx_slots.c carries the compiled chorus (recipe with a DELAY block)."""
    blob = fx.compile_recipe(fx.load_ogfx(ROOT / "tests" / "data" / "chorus.ogfx"))
    text = (SRC / "tests/audio/effects/builder/test_fx_slots.c").read_text()
    body = text.split("CHORUS[] = {")[1].split("};")[0]
    embedded = bytes(int(x, 16) for x in body.replace("\n", " ").replace(",", " ").split())   # a round-1 blob: every parameter written
    assert resolved(embedded) == resolved(blob)
    assert fx.cost_units(fx.load_ogfx(ROOT / "tests" / "data" / "chorus.ogfx")) == 4


# ------------------------------------------------------------ the example recipes and the extended engine

def examples():
    return sorted(fx.recipes_dir().glob("*.ogfx"))


def test_every_example_recipe_is_valid_and_the_c_parser_agrees(cparse):
    assert len(examples()) >= 14
    for path in examples():
        blob = fx.compile_recipe(fx.load_ogfx(path))
        rec = fx.parse_blob(blob)
        assert fx.memory_bytes(rec) <= 512 * 1024 and 1 <= fx.cost_units(rec) <= 10, path.name
        agree(cparse, blob)
        assert fx.blob_to_recipe(blob)["name"] == fx.load_ogfx(path)["name"]


def test_every_example_recipe_renders_finite_audio():
    np = pytest.importorskip("numpy")
    from gp100mods.fxbuilder import audition
    if not audition.available():
        pytest.skip("audition engine not built")
    riff = audition.default_riff(seconds=3.0)
    for path in examples():
        out = np.asarray(audition.render(fx.load_ogfx(path), riff))
        assert np.isfinite(out).all() and abs(out).max() < 8 and abs(out).max() > 1e-3, path.name


def test_long_echo_uses_the_whole_memory_budget_and_one_more_ring_is_refused():
    doc = fx.load_ogfx(fx.recipes_dir() / "long_echo.ogfx")
    assert fx.memory_bytes(fx.parse_blob(fx.compile_recipe(doc))) == 512 * 1024
    doc["blocks"].append({"type": "diffuse", "in": [0], "out": [0], "params": {"time": 1}})
    with pytest.raises(fx.RecipeError, match="of memory"):
        fx.compile_recipe(doc)


def test_memory_rules_match_the_firmware_numbers():
    def mem(**params):
        return fx.memory_bytes(fx.parse_blob(fx.compile_recipe({"name": "T", "short": "T", "blocks": [{"type": "delay", "in": [0], "out": [0], "params": params}]})))
    assert mem(time=100) == 65536 and mem(time=742) == 262144 and mem(time=743) == 524288 and mem(time=1400, mod=20) == 524288
    assert mem(time=4, sync=4) == 524288          # a synced 1/4 note reserves 1 s (60 BPM)
    assert mem(time=4, sync=7) == 262144          # 1/8 = 0.5 s
    assert mem(time=4, sync=1) == 524288          # 1/1 = 4 s: capped by the budget


def test_a_knob_cannot_drive_a_count():
    doc = {"name": "T", "short": "T", "controls": [{"name": "K"}],
           "blocks": [{"type": "allpass", "in": [0], "out": [0]}], "maps": [{"control": "K", "block": 0, "param": "stages", "min": 2, "max": 12}]}
    with pytest.raises(fx.RecipeError, match="cannot drive"):
        fx.compile_recipe(doc)
    doc["maps"][0]["param"] = "freq"
    fx.compile_recipe(doc)


def test_blocks_json_new_fields_are_consistent():
    for b in fx.table()["blocks"]:
        names = [p["name"] for p in b["params"]]
        assert len(names) == len(set(names)) and len(names) <= 12, b["name"]
        assert [p["id"] for p in b["params"]] == list(range(len(names))), b["name"]
        if "cost_per" in b:
            assert b["cost_per"]["param"] in names and next(p for p in b["params"] if p["name"] == b["cost_per"]["param"]).get("fixed")
        for p in b["params"]:
            assert p["min"] <= p["default"] <= p["max"], (b["name"], p["name"])
            if p["name"] == "sync":
                assert p.get("fixed")


# ------------------------------------------------------------ round 2: tank, delay low cut / spread, diffuse mod

def _doc(blocks, maps=()):
    return {"name": "T", "short": "T", "controls": [{"name": "A"}], "maps": list(maps), "blocks": blocks}


def test_tank_memory_is_fixed_and_cost_is_in_the_table(cparse):
    doc = _doc([{"type": "tank", "in": [0], "out": [0]}])
    blob = fx.compile_recipe(doc)
    rec = fx.parse_blob(blob)
    assert fx.memory_bytes(rec) == 11264 * 8
    assert fx.cost_units(rec) == 7                                  # 65 tenths, rounded up
    agree(cparse, blob)
    big = _doc([{"type": "tank", "in": [0], "out": [0]}] * 5)       # 5 x 88 KB = 440 KB: fits; 6 would not
    assert fx.memory_bytes(fx.parse_blob(fx.compile_recipe(big))) == 5 * 11264 * 8
    with pytest.raises(fx.RecipeError):
        fx.compile_recipe(_doc([{"type": "tank", "in": [0], "out": [0]}] * 6))


def test_round1_recipes_do_not_carry_the_new_params(cparse):
    for stem in ("long_echo", "multi_echo", "smear"):
        doc = fx.load_ogfx(fx.recipes_dir() / f"{stem}.ogfx")
        for b in doc["blocks"]:
            assert not {"lowcut", "spread"} & set(b.get("params", {})), stem
        blob = fx.compile_recipe(doc)
        agree(cparse, blob)
        assert fx.parse_blob(blob)["blocks"][0]["spec"]["name"] in ("delay", "multitap", "diffuse")


def test_delay_lowcut_and_spread_roundtrip(cparse):
    doc = _doc([{"type": "delay", "in": [0], "out": [0], "params": {"time": 300, "feedback": 0.5, "lowcut": 150, "spread": 1}}])
    blob = fx.compile_recipe(doc)
    agree(cparse, blob)
    back = fx.blob_to_recipe(blob)
    assert back["blocks"][0]["params"]["lowcut"] == 150 and back["blocks"][0]["params"]["spread"] == 1
    far = _doc([{"type": "delay", "in": [0], "out": [0], "params": {"lowcut": 9999}}])   # out of range: clamped, not refused
    assert fx.blob_to_recipe(fx.compile_recipe(far))["blocks"][0]["params"]["lowcut"] == 500


def test_diffuse_control_input_reserves_ring_for_mod(cparse):
    plain = _doc([{"type": "diffuse", "in": [0], "out": [0], "params": {"time": 20}}])
    modded = _doc([{"type": "lfo", "out": [1]}, {"type": "diffuse", "in": [0, 1], "out": [0], "params": {"time": 20, "mod": 5}}])
    assert fx.memory_bytes(fx.parse_blob(fx.compile_recipe(plain))) == 1024 * 8
    blob = fx.compile_recipe(modded)
    agree(cparse, blob)
    assert fx.memory_bytes(fx.parse_blob(blob)) == 2048 * 8        # 20 ms + 5 ms = 1103 frames -> 2048


# ------------------------------------------------------------ round 3: drawn curves, pitch, stutter, freeze

GALLOP = [[0, 1], [0.375, 1, 0.5], [0.375, 0], [0.8, 0.3, -1], [1, 0.9]]


def test_drawn_points_round_trip_and_c_plays_the_same_line(cparse):
    from gp100mods.fxbuilder.compile import points_at
    doc = _doc([{"type": "shaper", "in": [0], "out": [0], "params": {"curve": 3}, "points": GALLOP},
                {"type": "curve", "in": [0], "out": [1], "points": [[0, 0], [1, 1]]}])
    blob = fx.compile_recipe(doc)
    back = fx.blob_to_recipe(blob)
    assert fx.compile_recipe(back) == blob                           # reading a slot back and sending it again changes nothing
    assert back["blocks"][0]["points"][1] == [pytest.approx(0.375, abs=1e-4), 1.0, 0.5] and "points" in back["blocks"][1]
    out = cparse(blob)
    agree(cparse, blob)
    stored = fx.parse_blob(blob)["blocks"][0]["points"]
    assert "curve0 " + " ".join("%d,%d,%d" % p for p in stored) in out
    c = [float(v) for v in out.split("curve0")[1].split("at:")[1].split("curve1")[0].split()]
    assert c == pytest.approx([points_at(stored, i / 20) for i in range(21)], abs=2e-5)


def test_a_recipe_without_a_drawing_has_no_new_section():
    blob = fx.compile_recipe(harm())
    tags, pos = [], 16
    while pos < len(blob):
        tags.append(blob[pos])
        pos += 4 + struct.unpack_from("<H", blob, pos + 2)[0]
    assert tags == [1, 2, 3, 4]
    old = fx.compile_recipe(_doc([{"type": "shaper", "in": [0], "out": [0]}]))
    drawn = fx.compile_recipe(_doc([{"type": "shaper", "in": [0], "out": [0], "points": GALLOP}]))
    at = len(old)
    assert drawn[16:at] == old[16:] and drawn[at] == 5 and drawn[at + 1] == 1     # required: an older firmware says "newer firmware", never plays it wrong


@pytest.mark.parametrize("points, match", [
    ([[0, 0]], "2..32"), ([[0, 0]] * 33, "2..32"), ("abc", "2..32"), ([[0, 0], [1]], r"\[x, y\]"), ([[0, 0], [1, 2]], "out of range"),
    ([[0, 0, 3], [1, 1]], "out of range"), ([[0.1, 0], [1, 1]], "x = 0"), ([[0, 0], [0.9, 1]], "x = 1"),
    ([[0, 0], [0.6, 1], [0.5, 1], [1, 1]], "left to right"), ([[0, float("nan")], [1, 1]], "not finite"), ([[0, "x"], [1, 1]], "not a number")])
def test_bad_points_are_refused_with_a_reason(points, match):
    with pytest.raises(fx.RecipeError, match=match):
        fx.compile_recipe(_doc([{"type": "curve", "in": [], "out": [1], "points": points}, {"type": "vca", "in": [0, 1], "out": [0]}]))


def test_curves_only_where_they_belong_and_at_most_four():
    line = [[0, 0], [1, 1]]
    with pytest.raises(fx.RecipeError, match="cannot have a drawn"):
        fx.compile_recipe(_doc([{"type": "vca", "in": [0], "out": [0], "points": line}]))
    shaper = {"type": "shaper", "in": [0], "out": [0], "points": line}
    fx.compile_recipe(_doc([shaper] * 4))
    with pytest.raises(fx.RecipeError, match="at most 4 drawn"):
        fx.compile_recipe(_doc([shaper] * 5))


def test_c_parser_agrees_on_damaged_curve_sections(cparse):
    rng = random.Random(11)
    base = fx.compile_recipe(_doc([{"type": "shaper", "in": [0], "out": [0], "points": GALLOP}, {"type": "curve", "in": [0], "out": [1], "points": GALLOP}]))
    start = base.rindex(bytes([5, 1]), 0, len(base) - 50)
    refused = 0
    for _ in range(300):
        b = bytearray(base)
        for _ in range(rng.choice((1, 1, 2))):
            b[rng.randrange(start, len(b))] = rng.randrange(256)
        blob = reseal(b)
        refused += py_summary(blob) == "ERR"
        agree(cparse, blob)
    assert 50 < refused < 300


def test_new_ring_sizes_match_the_firmware(cparse):
    for block in ({"type": "pitch"}, {"type": "stutter", "params": {"length": 1000}}, {"type": "stutter", "params": {"length": 10}},
                  {"type": "stutter", "params": {"sync": 1}}, {"type": "stutter", "params": {"sync": 10}}):
        agree(cparse, fx.compile_recipe(_doc([{**block, "in": [0], "out": [0]}])))
    assert fx.memory_bytes(fx.parse_blob(fx.compile_recipe(_doc([{"type": "pitch", "in": [0], "out": [0]}])))) == 2304 * 8


def test_graph_keeps_the_drawing_through_undo_save_and_reopen(tmp_path):
    from gp100mods.fxbuilder.graph import Graph, GraphError
    g = Graph.load(fx.recipes_dir() / "note_filter.ogfx")
    nid = next(n["id"] for n in g.nodes if n["type"] == "curve")
    before = g.node(nid)["points"]
    g.set_points(nid, GALLOP)
    assert g.undo() and g.node(nid)["points"] == before
    assert g.redo() and g.node(nid)["points"] == GALLOP
    g.save(tmp_path / "a.ogfx")
    assert Graph.load(tmp_path / "a.ogfx").node(nid)["points"] == GALLOP
    with pytest.raises(fx.RecipeError):
        g.set_points(nid, [[0.5, 0], [1, 1]])
    assert g.node(nid)["points"] == GALLOP
    with pytest.raises(GraphError, match="no curve"):
        g.set_points(next(n["id"] for n in g.nodes if n["type"] == "filter"), GALLOP)


def test_knob_steps_follow_the_range():
    """A 0..0.9 knob must not be on/off only; a knob on an off/on parameter must stay off/on."""
    from gp100mods.editor.model import knob_step
    doc = fx.load_ogfx(fx.recipes_dir() / "long_trail.ogfx")
    assert knob_step(doc, 3) == 1.0                     # Freeze 0..1
    assert knob_step(doc, 0) == 1.0                     # Decay 0..99
    for lo, hi, step in ((0, 0.9, 0.01), (0, 1, 0.01), (0.5, 12, 0.1), (-12, 12, 1.0), (1, 4, 1.0)):
        doc["controls"][0].update(min=lo, max=hi, default=lo)
        assert knob_step(doc, 0) == step, (lo, hi)


@pytest.mark.parametrize("pitch", [12, 0])
def test_tank_shimmer_fades_even_without_a_low_cut(pitch):
    """It ran away: DC and rumble piled up with lowcut 0, and at pitch 0 the shimmer was plain extra feedback."""
    np = pytest.importorskip("numpy")
    from gp100mods.fxbuilder import audition
    if not audition.available():
        pytest.skip("no audition engine here")
    doc = {"format": 1, "name": "t", "short": "t", "group": "reverb", "controls": [], "maps": [], "blocks": [
        {"type": "tank", "in": [0, None], "out": [0], "params": {"size": 2, "decay": 0.993, "lowcut": 0, "shimmer": 1, "pitch": pitch}}]}
    burst = np.zeros(44100 * 90, dtype=np.float32)
    burst[:8820] = np.random.default_rng(1).uniform(-0.3, 0.3, 8820)
    y = audition.render(doc, burst)
    assert np.abs(y[-44100:]).max() < 0.01 * np.abs(y[:44100]).max()


def _harm(**changes):
    doc = fx.load_ogfx(HARM)
    for path, value in changes.items():
        *way, last = [int(k) if k.isdigit() else k for k in path.split("__")]
        at = doc
        for k in way:
            at = at[k]
        at[last] = value
    return doc


@pytest.mark.parametrize("change", [
    {"controls__0__name": "A\tB"},          # the pedal takes printable ASCII only
    {"maps__0__control": -1}, {"maps__0__control": None}, {"maps__0__block": "x"}, {"blocks__0__in": [300]}, {"blocks__0__in": ["a"]},
    {"controls__0__max": 1e39}, {"maps__0__curve": "linear", "maps__0__max": 1e39},                          # not a float32
    {"controls__0__min": 1.0, "controls__0__max": 1.00000000001, "controls__0__default": 1.0},   # the same number on the pedal
    {"maps__0__curve": "linear", "maps__0__min": -3e38, "maps__0__max": 3e38}, {"maps__0__curve": "exp", "maps__0__min": 1e-50, "maps__0__max": 1.0},
    {"blocks": 5}, {"blocks__0": "vca"}, {"blocks__0__params": 3}, {"controls": [7]}])
def test_what_the_pedal_would_refuse_is_a_recipe_error(change):
    fx.compile_recipe(_harm())
    with pytest.raises(fx.RecipeError):
        fx.compile_recipe(_harm(**change))


def test_a_name_the_pedal_cannot_show_is_spelled_so_that_it_can():
    rec = fx.blob_to_recipe(fx.compile_recipe(_harm(name="Écho", short="a\nb")))
    assert rec["name"] == "Echo" and all(" " <= c <= "~" for c in rec["short"]) and rec["short"]


def test_a_knob_range_without_a_float_between_is_refused_by_both(cparse):
    b = bytearray(frozen_v1())
    at = b.index(struct.pack("<ff", 0.0, 99.0))          # the first control that goes from 0 to 99
    b[at:at + 8] = struct.pack("<ff", -3e38, 3e38)
    assert py_summary(reseal(b)) == "ERR" and cparse(reseal(b)) == "ERR"


def test_parameters_out_of_range_are_clamped_like_on_the_pedal(cparse):
    """allpass stages 200 in a blob: the pedal counts 12, so must the cost the app shows; reading and writing it again changes nothing."""
    blob = fx.compile_recipe({"name": "P", "short": "P", "blocks": [{"type": "allpass", "in": [0], "out": [0], "params": {"stages": 11}}]})
    b = bytearray(blob)
    at = b.index(struct.pack("<f", 11.0))
    b[at:at + 4] = struct.pack("<f", 200.0)
    agree(cparse, reseal(b))
    assert fx.parse_blob(reseal(b))["blocks"][0]["params"] == fx.parse_blob(fx.compile_recipe(fx.blob_to_recipe(reseal(b))))["blocks"][0]["params"]


def test_a_short_name_longer_than_its_section_is_refused_by_both(cparse):
    b = bytearray(frozen_v1())
    at = 20 + 2 + b[21]                                  # header, section head, group, name
    b[at] = 200
    assert cparse(reseal(b)) == "ERR" and py_summary(reseal(b)) == "ERR"
