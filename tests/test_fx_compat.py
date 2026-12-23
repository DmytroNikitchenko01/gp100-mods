"""Effects people made must keep working and sounding the same in every later version.

tests/data/fx_compat/table.json    the block table as it shipped
tests/data/fx_compat/effects.json  effects as stored on a pedal (blob) and how they sound

A failure here means the change would break or alter effects that already exist: change the code, not these files.
New blocks, new parameters (whose default must mean "as before") and new example effects are fine; add them to the files with
    python tests/test_fx_compat.py add
which only adds, it never changes what is there."""
import copy
import json
import sys
from pathlib import Path

import pytest

from gp100mods import fxbuilder as fx
from gp100mods.fxbuilder import compile as fxc

DATA = Path(__file__).resolve().parent / "data" / "fx_compat"
LIMITS = ("MAX_BLOB", "MAX_BLOCKS", "MAX_BUFFERS", "MAX_CONTROLS", "MAX_MAPS", "MAX_CURVES", "MAX_POINTS", "MEMORY_BUDGET",
          "NAME_MAX", "SHORT_MAX", "CONTROL_NAME_MAX")
WINDOW, BANDS, FLOOR, TOLERANCE = 6615, (0, 500, 2500, 20000), -60.0, 1.0      # 150 ms; dB


def today() -> dict:
    """The parts of the format a stored effect depends on (descriptions left out: they may be reworded)."""
    t = fx.table()
    port = lambda p: p and {"kind": p["kind"], "required": bool(p.get("required"))}
    return {"format": fx.FORMAT_VERSION, "units": t["units"], "groups": t["groups"], "curves": dict(fxc.CURVES),
            "limits": {k: getattr(fxc, k) for k in LIMITS},
            "blocks": [{"type": b["type"], "name": b["name"], "version": b["version"], "cost": b["cost"], "cost_per": b.get("cost_per"),
                        "points": bool(b.get("points")), "in": [port(p) for p in b["in"]], "out": [port(p) for p in b["out"]],
                        "params": [{**{k: p[k] for k in ("id", "name", "unit", "min", "max", "default")}, "fixed": bool(p.get("fixed"))}
                                   for p in b["params"]]} for b in t["blocks"]]}


def broken(old: dict, new: dict) -> list[str]:
    """What in `new` would change effects made with `old`."""
    out = []

    def need(ok, text):
        if not ok:
            out.append(text)
    need(new["format"] >= old["format"], "the format version went back")
    for key in ("units", "groups"):                       # stored as a position in the list
        need(new[key][:len(old[key])] == old[key], f"{key}: only add at the end")
    for k, v in old["curves"].items():
        need(new["curves"].get(k) == v, f"knob curve {k} changed its number or is gone")
    for k, v in old["limits"].items():
        need(new["limits"].get(k, 0) >= v, f"{k} went down from {v}")
    blocks = {b["type"]: b for b in new["blocks"]}
    for o in old["blocks"]:
        n, name = blocks.get(o["type"]), o["name"]
        if n is None:
            need(False, f"{name}: block number {o['type']} is gone")
            continue
        need(n["name"] == name, f"{name}: renamed to {n['name']} (saved .ogfx files use the name)")
        need(n["version"] >= o["version"], f"{name}: version went back")
        need(n["cost"] <= o["cost"] and n["cost_per"] == o["cost_per"], f"{name}: costs more, full presets would not load")
        need(n["points"] or not o["points"], f"{name}: cannot carry a drawn curve any more")
        for side in ("in", "out"):
            for i, (a, b) in enumerate(zip(o[side], n[side])):
                if a is None:
                    need(b is None or not b["required"], f"{name}: {side} {i} is new and required")
                else:
                    need(b is not None and b["kind"] == a["kind"] and (a["required"] or not b["required"]), f"{name}: {side} {i} changed")
        params = {p["id"]: p for p in n["params"]}
        for a in o["params"]:
            b, what = params.get(a["id"]), f"{name}.{a['name']}"
            if b is None:
                need(False, f"{what}: parameter number {a['id']} is gone")
                continue
            need(b["name"] == a["name"], f"{what}: renamed to {b['name']}")
            need(b["default"] == a["default"], f"{what}: default changed from {a['default']} to {b['default']} (a default is not stored)")
            need(b["min"] <= a["min"] and b["max"] >= a["max"], f"{what}: range got smaller")
            need(b["unit"].startswith(a["unit"]) if a["unit"][:1].isdigit() else b["unit"] == a["unit"], f"{what}: unit or choices changed")
            need(a["fixed"] or not b["fixed"], f"{what}: a knob cannot drive it any more")
    return out


# ------------------------------------------------------------ sound

def test_signal():
    """Four plucks with a rest at the end, made here so that nothing in the app can change it."""
    import numpy as np
    t = np.arange(3 * 44100) / 44100
    x = np.zeros(len(t))
    for start, f, level in ((0.0, 110.0, 0.5), (0.5, 164.8, 0.25), (1.0, 220.0, 0.4), (1.5, 82.4, 0.12)):
        u = np.clip(t - start, 0, None)
        x += (t >= start) * level * np.minimum(u / 0.002, 1) * np.exp(-u * 5) * sum(np.sin(2 * np.pi * f * k * u) / k for k in range(1, 9)) / 2
    return x.astype(np.float32)


test_signal.__test__ = False


def sound(blob: bytes) -> list:
    """Level in dB per 150 ms, for three bands of the left and the right side."""
    import numpy as np
    from gp100mods.fxbuilder import audition
    y = np.asarray(audition.render(blob, test_signal()), dtype=np.float64)
    f = np.fft.rfftfreq(WINDOW, 1 / 44100)
    out = []
    for i in range(0, len(y) - WINDOW + 1, WINDOW):
        for ch in (0, 1):
            p = np.abs(np.fft.rfft(y[i:i + WINDOW, ch] * np.hanning(WINDOW))) ** 2 / (WINDOW ** 2 / 8)
            out += [round(float(10 * np.log10(p[(f >= lo) & (f < hi)].sum() + 1e-12)), 1) for lo, hi in zip(BANDS, BANDS[1:])]
    return out


def difference(a: list, b: list) -> float:
    return max(abs(max(x, FLOOR) - max(y, FLOOR)) for x, y in zip(a, b, strict=True))


# ------------------------------------------------------------ what gets frozen

def candidates() -> dict:
    """Every example effect, and every block on its own with all its defaults."""
    out = {p.stem: fx.compile_recipe(fx.load_ogfx(p)) for p in sorted(fx.recipes_dir().glob("*.ogfx"))}
    for b in fx.table()["blocks"]:
        ins = [None if p is None else 0 if p["kind"] == "audio" else 1 for p in b["in"]]
        outs = [None if p is None else ([0, 4][n] if p["kind"] == "audio" else 5 + n) for n, p in enumerate(b["out"])]
        blocks = [{"type": "lfo", "in": [], "out": [1, 2]}, {"type": b["name"], "in": ins, "out": outs}]
        if b["out"][0]["kind"] == "control":              # make it heard
            blocks.append({"type": "vca", "in": [0, 5], "out": [0]})
        out[f"default {b['name']}"] = fx.compile_recipe({"name": "Default", "short": "Def", "controls": [], "maps": [], "blocks": blocks})
    return out


def add():
    DATA.mkdir(exist_ok=True)
    table, effects = DATA / "table.json", DATA / "effects.json"
    now = today()
    if table.exists():
        bad = broken(json.loads(table.read_text()), now)
        if bad:
            sys.exit("Not added, this breaks existing effects:\n  " + "\n  ".join(bad))
    done = json.loads(effects.read_text()) if effects.exists() else {}
    new = {k: {"blob": b.hex(), "sound": sound(b)} for k, b in candidates().items() if k not in done}
    table.write_text(json.dumps(now, indent=1) + "\n")
    effects.write_text("{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in {**done, **new}.items()) + "\n}\n")
    print(f"added {len(new)} effects")


def frozen_table():
    return json.loads((DATA / "table.json").read_text())


def frozen_effects():
    return json.loads((DATA / "effects.json").read_text())


# ------------------------------------------------------------ the tests

def test_the_block_table_still_fits_effects_people_made():
    bad = broken(frozen_table(), today())
    assert not bad, "This would change or break effects people already made:\n  " + "\n  ".join(bad)


def test_every_block_and_example_is_frozen():
    missing = set(candidates()) - set(frozen_effects())
    assert not missing, f"new, run `python tests/test_fx_compat.py add`: {sorted(missing)}"
    old = {b["name"]: {p["id"] for p in b["params"]} for b in frozen_table()["blocks"]}
    assert old == {b["name"]: {p["id"] for p in b["params"]} for b in today()["blocks"]}, "new block or parameter: run the add command"
    used = {b["spec"]["name"] for e in frozen_effects().values() for b in fx.parse_blob(bytes.fromhex(e["blob"]))["blocks"]}
    assert used == set(old)


def test_stored_effects_still_load_and_sound_the_same():
    pytest.importorskip("numpy")
    from gp100mods.fxbuilder import audition
    effects = {k: (bytes.fromhex(e["blob"]), e["sound"]) for k, e in frozen_effects().items()}
    for blob, _ in effects.values():
        fx.parse_blob(blob)
    if not audition.available():
        pytest.skip("audition engine not built")
    off = {k: round(difference(sound(blob), ref), 1) for k, (blob, ref) in effects.items()}
    off = {k: d for k, d in off.items() if d > TOLERANCE}
    assert not off, f"these stored effects sound different now (dB): {off}"


def _change(t, block, param=None, **kw):
    b = next(b for b in t["blocks"] if b["name"] == block)
    (b if param is None else next(p for p in b["params"] if p["name"] == param)).update(kw)


@pytest.mark.parametrize("change, message", [
    (lambda t: _change(t, "filter", "freq", default=800), "default changed"),
    (lambda t: _change(t, "filter", "freq", max=9000), "range got smaller"),
    (lambda t: _change(t, "filter", "freq", id=9), "is gone"),
    (lambda t: _change(t, "filter", "mode", unit="0 HP, 1 LP, 2 BP, 3 peak"), "choices changed"),
    (lambda t: _change(t, "lfo", "rate", fixed=True), "a knob cannot drive it"),
    (lambda t: _change(t, "tank", type=99), "block number 22 is gone"),
    (lambda t: _change(t, "tank", cost=80), "costs more"),
    (lambda t: t["blocks"].pop(), "is gone"),
    (lambda t: t["groups"].insert(0, "new"), "only add at the end"),
    (lambda t: t["limits"].update(MAX_BLOCKS=12), "MAX_BLOCKS went down"),
])
def test_the_check_catches_a_breaking_change(change, message):
    new = copy.deepcopy(frozen_table())
    change(new)
    assert any(message in x for x in broken(frozen_table(), new))


def test_the_check_allows_growing():
    new = copy.deepcopy(frozen_table())
    _change(new, "filter", "freq", max=20000)
    _change(new, "filter", "mode", unit="0 LP, 1 HP, 2 BP, 3 peak, 4 notch", max=4)
    new["blocks"][0]["params"].append({"id": 50, "name": "new", "unit": "", "min": 0, "max": 1, "default": 0, "fixed": False})
    new["blocks"].append({**copy.deepcopy(new["blocks"][0]), "type": 26, "name": "new"})
    new["groups"].append("new")
    assert broken(frozen_table(), new) == []


if __name__ == "__main__":
    add() if sys.argv[1:] == ["add"] else sys.exit(__doc__)
