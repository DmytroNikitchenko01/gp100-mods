"""What one block of a user effect costs on the pedal, beside its charge in blocks.json (tenths of 10,000 cycles).

  python fxcost.py shaper:curve=3,drive=24 delay:time=300     # default: every curve of SHAPER, DELAY and DIFFUSE

Any firmware with the effect builder; close the app first. Writes the recipes into an empty slot one after the other, loads each alone into the
working copy and empties the slot again. Stores no preset. The numbers come from the pedal's own load meter: the block alone less MIX alone.
"""
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from gp100mods import fxbuilder, pedal  # noqa: E402
from gp100mods.editor import protocol as P  # noqa: E402

DRAWN = [[0, .7], [.2, .05], [.35, .05], [.65, .95], [.8, .95], [1, .3]]
USUAL = ["shaper:curve=0,drive=24", "shaper:curve=1,drive=24", "shaper:curve=2,drive=24", "shaper:curve=3,drive=24", "delay:time=300", "diffuse:time=30"]


def recipe(text: str) -> bytes:
    name, _, params = text.partition(":")
    block = {"type": name, "in": [0], "out": [0], "params": {k: float(v) for k, v in (p.split("=") for p in params.split(",") if p)}}
    if name == "shaper" and block["params"].get("curve") == 3:
        block["points"] = DRAWN
    return fxbuilder.compile_recipe({"format": 1, "name": "Cost", "short": "Cost", "group": "modulation", "controls": [], "blocks": [block], "maps": []})


def main():
    u = pedal.updater()
    costs = {b["name"]: b["cost"] for b in fxbuilder.table()["blocks"]}
    with u.Midi(u.discover()[0]) as m:
        c = P.Client(P.MidiTransport(u, m))
        c.hello()
        state = c.status()
        if state["modified"]:
            sys.exit("the working copy has unsaved changes: nothing touched")
        slot = next(s["slot"] for s in reversed(c.fx_slots()) if s["state"] == 0)
        base = None
        try:
            for text in ["mix", *(sys.argv[1:] or USUAL)]:
                c.new_patch()
                c.fx_slot_write(slot, recipe(text))
                c.insert_block(0, 6, 13 + slot)
                time.sleep(.3)
                load = []
                for _ in range(40):
                    d = c.diagnostics()
                    load.append(d["cpu_last"] * d["budget_cycles"] / 100)
                    time.sleep(.02)
                here = statistics.median(load)
                if base is None:
                    base = here
                    print(f"with MIX alone {here:.0f} cycles per block of 64 frames")
                else:
                    print(f"{text:28} {here - base:7.0f} cycles more than MIX, charged {costs[text.split(':')[0]] * 1000}, MIX {costs['mix'] * 1000}")
        finally:
            c.recall(state["position"])
            c.fx_slot_delete(slot)


if __name__ == "__main__":
    main()
