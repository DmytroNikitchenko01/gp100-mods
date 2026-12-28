#!/usr/bin/env python3
"""Is the DSP limit honest? Random presets filled exactly to a limit, at the charges of this checkout, drums on: one second still, then two
seconds of knobs at the app's pace. Prints the late blocks of both. Nothing is saved; limits, drums and the preset are put back.

  .venv/bin/python .agent-kit/tools/hwbench/fullchains.py standalone 76 80            10 presets for each limit, 5 s each
  .venv/bin/python .agent-kit/tools/hwbench/fullchains.py usb 70 --presets 20         while the computer plays to the pedal and records it

Needs an unmodified preset on the pedal and the app closed. Linux only (presetgap.py)."""
import argparse
import random
import time

from acceptance import block_ids, catalog
from presetgap import session

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("mode", choices=("standalone", "usb"))
ap.add_argument("limits", type=int, nargs="+")
ap.add_argument("--presets", type=int, default=10)
ap.add_argument("--seed", type=int, default=1)
a = ap.parse_args()
_, effects = catalog()
cabinet = next(k for k in effects if k[0] == 4)
pool = [k for k, e in effects.items() if k[0] != 4 and e["name"] != "NAM" and e["cost"] > 0]
rng = random.Random(a.seed)


def chain(limit):
    while True:
        blocks, used = [cabinet], effects[cabinet]["cost"]
        while used < limit and len(blocks) < 24:
            fits = [k for k in pool if used + effects[k]["cost"] <= limit]
            if not fits:
                break
            blocks.append(rng.choice(fits))
            used += effects[blocks[-1]]["cost"]
        if used == limit:
            rng.shuffle(blocks)
            return blocks


def late(before, after):
    return after["late_tx_blocks"] - before["late_tx_blocks"]


with session() as (c, sound):
    if a.mode == "standalone":
        sound.close()
        time.sleep(1.5)
    was, drums = c.diagnostics(), c.drums()["on"]
    try:
        c.set_dsp_limits(120, 120)                    # until power-off or the line at the end: nothing is switched off for being too heavy
        for limit in a.limits:
            still = moving = moves = bad = 0
            peak = 0.0
            for _ in range(a.presets):
                blocks = chain(limit)
                c.set_drums(on=False)
                c.new_patch()
                for i, k in enumerate(blocks):
                    c.insert_block(i, *k)
                ids = block_ids(c)
                c.set_drums(on=True)
                time.sleep(.8)
                d0 = c.diagnostics(True)
                time.sleep(1)
                d1, end = c.diagnostics(), time.time() + 2
                while time.time() < end:
                    i = rng.randrange(len(blocks))
                    p = rng.choice(effects[blocks[i]]["params"])
                    c.set_param(ids[i], p["index"], rng.uniform(p["min"], p["max"]))
                    moves += 1
                    time.sleep(.02)
                d2 = c.diagnostics()
                assert d2["usb_audio"] == (a.mode == "usb"), "USB audio is not as asked"
                still, moving, bad, peak = still + late(d0, d1), moving + late(d1, d2), bad + (late(d0, d2) > 0), max(peak, d2["cpu_peak"])
            print(f"{a.mode} {limit}: late blocks {still} still, {moving} in {moves} knob moves, in {bad} of {a.presets} presets; highest load {peak} %", flush=True)
    finally:
        c.set_drums(on=drums)
        c.new_patch()                                 # light, before the limits come back
        c.set_dsp_limits(was["limit_standalone"], was["limit_usb"])
