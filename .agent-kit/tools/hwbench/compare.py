"""Compare two hwtest.py results (A = before, B = after), optionally with the emulator bench's hashes.

usage: python compare.py A.json B.json [--emu-a base.json --emu-b libm.json] [--md OUT.md] [--all]
Units: charge units, 10,000 cycles per 64-frame block (the block budget is 87.07). warm = median of 64 blocks at fixed
knobs, cold = median of 16 blocks after both caches were flushed, glide = worst of 64 blocks while knobs keep moving.
"""
import argparse
import json
import statistics
from pathlib import Path

U = 1e4


def load(path):
    d = json.loads(Path(path).read_text())
    return d["meta"], {(r["family"], r["index"]): r for r in d["results"]}


def emu_hashes(path):
    if not path:
        return {}
    return {(e["family"], e["algorithm"]): e["hash"] for e in json.loads(Path(path).read_text())}


def pct(a, b):
    return f"{100 * (b / a - 1):+.0f}%" if a > 0 else "n/a"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("a"), ap.add_argument("b")
    ap.add_argument("--emu-a"), ap.add_argument("--emu-b")
    ap.add_argument("--md", help="also write the tables as Markdown")
    ap.add_argument("--all", action="store_true", help="list every algorithm, not only the ones that changed")
    a = ap.parse_args()
    ma, A = load(a.a)
    mb, B = load(a.b)
    ea, eb = emu_hashes(a.emu_a), emu_hashes(a.emu_b)
    keys = sorted(set(A) & set(B))
    lines = []
    p = lines.append
    p(f"A: {ma.get('name')} ({ma.get('source')})   B: {mb.get('name')} ({mb.get('source')})")
    p("")
    p("| family | effect | charge | warm A | warm B | warm | cold A | cold B | glide max A | glide max B | output |")
    p("|---|---|--:|--:|--:|--:|--:|--:|--:|--:|---|")
    fam = {}
    same_out = diff_out = 0
    emu_ok = emu_bad = 0
    for k in keys:
        x, y = A[k], B[k]
        same = x["hash"] == y["hash"]
        same_out += same
        diff_out += not same
        for h, e in ((x["hash"], ea.get(k)), (y["hash"], eb.get(k))):
            if e is not None:
                emu_ok += h == e
                emu_bad += h != e
        fam.setdefault(x["family_name"], []).append((x, y))
        moved = abs(y["warm_med"] - x["warm_med"]) > max(2000, 0.03 * x["warm_med"])
        if a.all or moved or not same:
            p(f"| {x['family_name']} | {x['name']} | {x['charge']} | {x['warm_med'] / U:.1f} | {y['warm_med'] / U:.1f} | "
              f"{pct(x['warm_med'], y['warm_med'])} | {x['cold_med'] / U:.1f} | {y['cold_med'] / U:.1f} | "
              f"{x['glide_max'] / U:.1f} | {y['glide_max'] / U:.1f} | {'same' if same else '**differs**'} |")
    p("")
    p("| family | n | warm A (sum) | warm B (sum) | change | median change per effect | glide max A (sum) | glide max B (sum) |")
    p("|---|--:|--:|--:|--:|--:|--:|--:|")
    ta = tb = 0.0
    for name, rs in fam.items():
        sa = sum(x["warm_med"] for x, _ in rs) / U
        sb = sum(y["warm_med"] for _, y in rs) / U
        ta, tb = ta + sa, tb + sb
        med = statistics.median(100 * (y["warm_med"] / x["warm_med"] - 1) for x, y in rs if x["warm_med"])
        p(f"| {name} | {len(rs)} | {sa:.1f} | {sb:.1f} | {pct(sa, sb)} | {med:+.0f}% | "
          f"{sum(x['glide_max'] for x, _ in rs) / U:.1f} | {sum(y['glide_max'] for _, y in rs) / U:.1f} |")
    p(f"| all | {len(keys)} | {ta:.1f} | {tb:.1f} | {pct(ta, tb)} | | | |")
    p("")
    p(f"output: {same_out} identical, {diff_out} different (FNV-1a of 12 blocks with knob changes)")
    if ea or eb:
        p(f"pedal vs emulator hashes: {emu_ok} equal, {emu_bad} different")
    over = [(k, y) for k, y in B.items() if y["glide_max"] / U > y["charge"] or y["cold_med"] / U > y["charge"]]
    if over:
        p("")
        p("B: charge below the measured cost (cold median or glide max):")
        for k, y in sorted(over):
            p(f"  {y['family_name']:12} {y['name']:14} charge {y['charge']:3}  warm {y['warm_med'] / U:5.1f}  "
              f"cold {y['cold_med'] / U:5.1f}  glide max {y['glide_max'] / U:5.1f}")
    text = "\n".join(lines)
    print(text)
    if a.md:
        Path(a.md).write_text(text + "\n")


if __name__ == "__main__":
    main()
