#!/usr/bin/env python3
"""OpenGP100 DSP-limit acceptance test and feature-cost protocol (written in the effects audit, 2026-12-21).

Talks to the pedal over USB MIDI with the app's own client (gp100mods.editor.protocol.Client). Close the app first:
one program at a time owns the MIDI port. Nothing is saved: the script notes the current preset position, builds its
chain in the working copy (new_patch + insert_block) and finishes with recall(position), which drops the edits.

  # 1. the heaviest chain the standalone limit admits must not drop a block, also while knobs move
  .venv/bin/python acceptance.py chain --mode standalone
  # 2. the same with the USB audio limit: start a playback AND a record stream to the GP-100 sound card first
  #    (e.g. `arecord -l`, then `arecord -D hw:N -f S32_LE -c 2 -r 44100 /dev/null &` and
  #    `aplay -D hw:N -f S32_LE -c 2 -r 44100 /dev/zero &`); the script checks diagnostics()["usb_audio"]
  .venv/bin/python acceptance.py chain --mode usb
  # 3. what drums, looper, global EQ, limiter, tuner and USB streaming cost with an empty chain (asks the human to
  #    press the pedal's buttons between phases)
  .venv/bin/python acceptance.py features

PASS for `chain`: over_budget_blocks, late_tx_blocks and audio_errors do not grow, the number of processed audio blocks
matches the elapsed time (+-1 %), nothing was shed (usb_shed == 0), and cpu_peak stays <= --peak-limit (default 90 % of a
block, i.e. 10 % headroom). late_tx_blocks is the decisive number for the knob phase: the main loop handles each
SysEx request with interrupts off (application.c: GP100_ApplicationServiceMidi), which delays the audio interrupt but
is NOT counted in cpu_last/cpu_peak (the transport measures from interrupt entry).

Chain choice: among all algorithms, the chain of at most 32 blocks whose charges (opengp100_params.json "cost") fit the
limit and whose MEASURED cost ("need" = max(cold median, glide max) from the audit's charge table, hwbench pr89) is the
largest; effect state must fit 14 MiB. Without the CSV, need = charge. --chain F:I,F:I,... overrides it.
"""
import argparse
import csv
import json
import os
import random
import struct
import sys
import time
from pathlib import Path

REPO = Path(os.environ.get("GP100_REPO", Path.home() / "projects" / "gp100-mods"))
sys.path.insert(0, str(REPO / "src"))
PARAMS = REPO / "src" / "gp100mods" / "data" / "opengp100_params.json"
NEED_CSV = Path(os.environ.get("GP100_DEPS", Path.home() / "projects" / "gp100-deps")) / "audit" / "baseline" / "charges-pr89.csv"
BLOCK_HZ = 44100.0 / 64.0
STATE_KB_LIMIT = 14 * 1024.0


def connect():
    from gp100mods import pedal
    from gp100mods.editor import protocol
    u = pedal.updater()
    devices = u.discover()
    if not devices:
        sys.exit("no GP-100 found (is the app closed? is the pedal on USB?)")
    midi = u.Midi(devices[0])
    return midi, (lambda: protocol.Client(protocol.MidiTransport(u, midi)))


def catalog():
    data = json.loads(PARAMS.read_text())
    algs = {}
    for fam in data["families"]:
        for a in fam["algorithms"]:
            if a.get("available", True) and not a.get("user_slot", False) and a["name"] != "(empty)":
                algs[(fam["id"], a["index"])] = {"family": fam["id"], "index": a["index"], "name": a["name"],
                                                 "cost": int(a["cost"]), "params": a["params"],
                                                 "family_name": fam["name"]}
    return data, algs


def load_needs(algs, path):
    need, state = {}, {}
    if path and Path(path).is_file():
        for r in csv.DictReader(open(path)):
            try:
                key = (int(r["family"]), int(r["index"]))
                need[key] = float(r["need"])
                state[key] = float(r["state_kb"] or 0)
            except (ValueError, KeyError):
                continue
    for key, a in algs.items():
        a["need"] = need.get(key, float(a["cost"]))
        a["state_kb"] = state.get(key, 0.0)


def heaviest_chain(algs, limit, max_blocks=32, next_cabinet=0):
    """Knapsack: maximize the measured cost under the charge limit (blocks may repeat; at most one NAM)."""
    items = [a for a in algs.values() if not (a["family"] == 0 and a["name"] == "NAM")]
    if next_cabinet:                                          # cheap only once: an all-cabinet chain is no knapsack item
        items = [a for a in items if a["family"] != 4 or a["index"] == 2]     # 4:2 keeps all 16 partitions
    dp = {(0, 0): (0.0, [], 0.0)}
    for it in items:
        new = dict(dp)
        for (k, c), (v, chain, mem) in dp.items():
            for rep in (1, 2, 3):
                k2, c2, m2 = k + rep, c + it["cost"] * rep, mem + it["state_kb"] * rep
                if next_cabinet and it["family"] == 4:
                    c2 += (rep - 1) * (next_cabinet - it["cost"])
                if k2 > max_blocks or c2 > limit or m2 > STATE_KB_LIMIT:
                    break
                v2 = v + it["need"] * rep
                if next_cabinet and it["family"] == 4:        # the others cost about their charge
                    v2 = v + it["need"] + (rep - 1) * (next_cabinet - 0.3)
                if (k2, c2) not in new or new[(k2, c2)][0] < v2:
                    new[(k2, c2)] = (v2, chain + [it] * rep, m2)
        dp = new
    return max(dp.values(), key=lambda x: x[0])[1]


def block_ids(c):
    from gp100mods.editor import model
    return [b.id for b in model.parse_record(c.read_patch()).blocks]


def poll(c, seconds, period=0.25, action=None):
    """Poll diagnostics for `seconds`; call action() between polls. Returns the cpu_last samples and the last reply."""
    samples, last = [], None
    end = time.time() + seconds
    while time.time() < end:
        if action:
            action()
        last = c.diagnostics()
        samples.append(last["cpu_last"])
        time.sleep(period)
    return samples, last


def run_chain(a):
    data, algs = catalog()
    load_needs(algs, a.need_csv)
    midi, make = connect()
    report = {"mode": a.mode, "phases": {}}
    with midi:
        c = make()
        d = c.diagnostics()
        if "limit_standalone" not in d:
            sys.exit("this firmware's diagnostics have no DSP limits (needs layout with bytes 76/77)")
        if a.mode == "usb" and not d.get("usb_audio"):
            sys.exit("USB audio is not streaming: start a playback and a record stream to the pedal first")
        if a.mode == "standalone" and d.get("usb_audio"):
            sys.exit("USB audio is streaming: stop it for the standalone test")
        limit = d["limit_usb"] if a.mode == "usb" else d["limit_standalone"]
        if a.limit:                                   # try a lower limit than the pedal's own
            if a.limit > limit:
                sys.exit(f"the pedal's limit is {limit}: it would shed a chain of {a.limit}")
            limit = a.limit
        if a.chain:
            chain = [algs[tuple(int(x) for x in s.split(":"))] for s in a.chain.split(",")]
        else:
            chain = heaviest_chain(algs, limit, next_cabinet=data.get("cpu_next_cabinet", 0))
        extra_cabinets = max(0, sum(x["family"] == 4 for x in chain) - 1) * bool(data.get("cpu_next_cabinet"))
        charge = sum(x["cost"] for x in chain) + extra_cabinets * (data.get("cpu_next_cabinet", 0) - algs[(4, 0)]["cost"])
        report.update(limit=limit, charge=charge, need=round(sum(x["need"] for x in chain), 2),
                      chain=[f'{x["family"]}:{x["index"]} {x["name"]}' for x in chain])
        print(f"limit {limit}, chain charge {charge}, measured need {report['need']}: {report['chain']}")
        position = c.status()["position"]
        if c.status()["modified"]:
            sys.exit("the pedal has unsaved preset edits: save or discard them first (recall would drop them)")
        try:
            c.new_patch()
            for i, x in enumerate(chain):
                c.insert_block(i, x["family"], x["index"])
            ids = block_ids(c)
            if len(ids) != len(chain):
                sys.exit(f"the pedal refused part of the chain ({len(ids)} of {len(chain)} blocks)")
            time.sleep(2.0)                                   # preset preparation and fades
            d0 = c.diagnostics(reset_peaks=True)
            t0 = time.time()
            if d0.get("usb_shed"):
                print(f"WARNING: {d0['usb_shed']} block(s) shed: {d0.get('usb_shed_ids')}")
            idle, _ = poll(c, a.seconds)
            late = [d0["late_tx_blocks"], c.diagnostics()["late_tx_blocks"]]
            report["phases"]["idle"] = {"median": sorted(idle)[len(idle) // 2], "max": max(idle), "late_tx": late[1] - late[0]}
            rng = random.Random(a.seed)
            moves = {"n": 0}
            def knob():
                # a burst of knob moves between polls, at --knob-hz on average
                for _ in range(max(1, int(a.knob_hz * 0.25))):
                    i = rng.randrange(len(chain))
                    p = rng.choice(chain[i]["params"])
                    c.set_param(ids[i], p["index"], rng.uniform(p["min"], p["max"]))
                    moves["n"] += 1
            knobs, _ = poll(c, a.seconds, action=knob)
            late.append(c.diagnostics()["late_tx_blocks"])
            report["phases"]["knobs"] = {"median": sorted(knobs)[len(knobs) // 2], "max": max(knobs), "moves": moves["n"],
                                         "late_tx": late[2] - late[1]}
            def toggle():
                i = rng.randrange(len(chain))
                c.set_enabled(ids[i], False)
                c.set_enabled(ids[i], True)
            toggles, _ = poll(c, a.seconds / 2, period=0.2, action=toggle)
            d1 = c.diagnostics()
            report["phases"]["toggles"] = {"median": sorted(toggles)[len(toggles) // 2], "max": max(toggles),
                                           "late_tx": d1["late_tx_blocks"] - late[2]}
            elapsed = time.time() - t0
        finally:
            c.recall(position)
    delta = {k: d1[k] - d0[k] for k in ("over_budget_blocks", "late_tx_blocks", "audio_errors", "audio_blocks")}
    expected = elapsed * BLOCK_HZ
    report.update(delta=delta, cpu_peak=d1["cpu_peak"], expected_blocks=round(expected), usb_shed=d1.get("usb_shed"))
    ok = (delta["over_budget_blocks"] == 0 and delta["late_tx_blocks"] == 0 and delta["audio_errors"] == 0 and
          abs(delta["audio_blocks"] - expected) <= 0.01 * expected and not d1.get("usb_shed") and
          d1["cpu_peak"] <= a.peak_limit)
    report["pass"] = ok
    print(json.dumps(report, indent=1))
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=1))
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


FEATURES = [
    ("base", "Empty chain. Drums OFF, looper EMPTY/idle, Global EQ OFF, output limiter OFF, no USB audio stream."),
    ("drums", "Turn the DRUMS ON (any pattern), leave everything else as it was."),
    ("drums-off", "Turn the drums OFF again and wait 3 s (voice tails end)."),
    ("looper-rec", "Start a LOOPER RECORDING (drums off) and keep it recording during the measurement."),
    ("looper-play", "Close the take: the loop PLAYS."),
    ("looper-clear", "Stop and CLEAR the loop (looper idle and empty again)."),
    ("global-eq", "Switch GLOBAL EQ ON (all bands active if the menu allows)."),
    ("limiter", "Switch Global EQ off, switch the OUTPUT LIMITER ON."),
    ("tuner", "Switch the limiter off; open the TUNER (output muted)."),
    ("usb", "Leave the tuner; start a USB playback AND record stream to the pedal (see the header)."),
]


def run_features(a):
    """Empty chain; the human switches one feature per phase. 20 s of cpu_last per phase, then peaks."""
    midi, make = connect()
    rows = []
    with midi:
        c = make()
        position = c.status()["position"]
        if c.status()["modified"]:
            sys.exit("the pedal has unsaved preset edits: save or discard them first (recall would drop them)")
        try:
            c.new_patch()
            for name, prompt in FEATURES:
                input(f"\n[{name}] {prompt}\n  press Enter when done ")
                time.sleep(1.0)
                d0 = c.diagnostics(reset_peaks=True)
                samples, d1 = poll(c, a.seconds)
                s = sorted(samples)
                rows.append({"phase": name, "median": s[len(s) // 2], "p90": s[int(0.9 * len(s))], "peak": d1["cpu_peak"],
                             "late_tx": d1["late_tx_blocks"] - d0["late_tx_blocks"],
                             "over_budget": d1["over_budget_blocks"] - d0["over_budget_blocks"],
                             "usb_audio": d1.get("usb_audio")})
                print(f"  {name:13} cpu_last median {rows[-1]['median']:5.1f} %  p90 {rows[-1]['p90']:5.1f} %  "
                      f"peak {rows[-1]['peak']:5.1f} %")
        finally:
            c.recall(position)
    base = rows[0]["median"]
    for r in rows:
        r["delta_vs_base_units"] = round((r["median"] - base) * 0.8707, 2)   # % of a block -> units of 10,000 cycles
    print(json.dumps(rows, indent=1))
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1))
    return 0


def run_base(a):
    """Empty chain, whatever the pedal's drums/looper/EQ/limiter state is (default: all off). No human needed."""
    midi, make = connect()
    with midi:
        c = make()
        position = c.status()["position"]
        if c.status()["modified"]:
            sys.exit("the pedal has unsaved preset edits: save or discard them first (recall would drop them)")
        try:
            c.new_patch()
            time.sleep(2.0)
            d0 = c.diagnostics(reset_peaks=True)
            samples, d1 = poll(c, a.seconds, period=0.1)
        finally:
            c.recall(position)
    s = sorted(samples)
    row = {"median": s[len(s) // 2], "p10": s[len(s) // 10], "p90": s[int(0.9 * len(s))], "peak": d1["cpu_peak"],
           "n": len(s), "late_tx": d1["late_tx_blocks"] - d0["late_tx_blocks"],
           "over_budget": d1["over_budget_blocks"] - d0["over_budget_blocks"], "usb_audio": d1.get("usb_audio")}
    row["median_units"] = round(row["median"] * 0.8707, 2)
    print(json.dumps(row))
    if a.json:
        Path(a.json).write_text(json.dumps(row, indent=1))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ch = sub.add_parser("chain")
    ch.add_argument("--mode", choices=("standalone", "usb"), default="standalone")
    ch.add_argument("--chain", help="F:I,F:I,... instead of the computed heaviest chain")
    ch.add_argument("--limit", type=int, help="charge limit for the computed chain, at most the pedal's own")
    ch.add_argument("--need-csv", default=str(NEED_CSV))
    ch.add_argument("--seconds", type=float, default=30.0, help="per phase (idle, knobs; toggles get half)")
    ch.add_argument("--knob-hz", type=float, default=30.0, help="knob moves per second in the knob phase")
    ch.add_argument("--peak-limit", type=float, default=90.0, help="cpu_peak limit, %% of a block")
    ch.add_argument("--seed", type=int, default=1)
    ch.add_argument("--json")
    fe = sub.add_parser("features")
    fe.add_argument("--seconds", type=float, default=20.0)
    fe.add_argument("--json")
    ba = sub.add_parser("base")
    ba.add_argument("--seconds", type=float, default=20.0)
    ba.add_argument("--json")
    a = ap.parse_args()
    sys.exit({"chain": run_chain, "features": run_features, "base": run_base}[a.cmd](a))


if __name__ == "__main__":
    main()
