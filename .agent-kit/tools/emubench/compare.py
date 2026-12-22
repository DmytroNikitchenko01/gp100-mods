"""compare.py BASE.json NEW.json [PREV.json]: output hashes must match; instruction deltas per family and per algorithm.
Exit status 1 when any output hash differs (the change is not bit-exact)."""
import json
import statistics
import sys

NAMES = {0: "Pre FX", 1: "Distortion", 2: "Amp", 3: "NR", 5: "EQ", 6: "Modulation", 7: "Delay", 8: "Reverb"}


def load(path):
    return {(r["family"], r["algorithm"]): r for r in json.load(open(path))}


b, n = load(sys.argv[1]), load(sys.argv[2])
p = load(sys.argv[3]) if len(sys.argv) > 3 else None
bad = [k for k in b if k not in n or b[k]["hash"] != n[k]["hash"] or b[k]["status"] != n[k]["status"]]
print(f"algorithms {len(b)}, " + (f"output differs: {[(NAMES.get(k[0], k[0]), k[1]) for k in bad]}" if bad
                                  else "outputs: all identical"))
tot_b = sum(b[k]["instr"] for k in b)
tot_n = sum(n[k]["instr"] for k in b if k in n)
print(f"total instructions: {tot_b} -> {tot_n} ({100 * (tot_n - tot_b) / tot_b:+.1f}%)")
fams = {}
for k in b:
    if k in n and b[k]["instr"]:
        fams.setdefault(k[0], []).append(100 * (n[k]["instr"] / b[k]["instr"] - 1))
for f, ch in sorted(fams.items()):
    print(f"  {NAMES.get(f, f):10} n={len(ch):2}  median {statistics.median(ch):+6.1f}%  best {min(ch):+6.1f}%  worst {max(ch):+6.1f}%")
ref = p or b
moved = sorted(((k, ref[k]["instr"], n[k]["instr"]) for k in ref if k in n and ref[k]["instr"] != n[k]["instr"]),
               key=lambda r: (r[2] - r[1]) / r[1])
if moved:
    print("changed vs " + ("the previous run" if p else "base") + " (instructions per 64-frame block):")
    for k, x, y in moved[:25]:
        print(f"  {NAMES.get(k[0], k[0]):10} {k[1]:>2}: {x // 12:>7} -> {y // 12:>7} ({100 * (y - x) / x:+.1f}%)")
sys.exit(1 if bad else 0)
