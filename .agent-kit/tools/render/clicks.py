"""Clicks of every knob and switch: moves each knob of each effect while it plays, switches it off and on, and measures the step in the sound.

  python clicks.py LIBRARY_BUILD_DIR OUT.txt [--families 0,1,2,3,4,5] [--vs BEFORE.txt] [--flash DUMP] [--capture FILE.a2f] [--cc CC]

LIBRARY_BUILD_DIR has libgp100_core.a and generated/ (render.py build NAME: host-build). Cabinets need --flash (synth_flash.py), NAM --capture.
Three processes, about a minute for families 0 to 5. OUT.txt has one line per event (clicks.c says what is in it); printed is the worst per knob:
kind j a jump, 1 a click of the knob, s off and on, f off and on quickly. Look at dB and dBFS together: 40 dB over a quiet sine at -60 dBFS is nothing.
"""
import argparse
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCES = HERE.parents[2] / "firmware/opengp100/sources"
PARTS, HEARD = 3, -55       # dBFS: a step below this does not count as a click


def worst(text: str) -> dict:
    """(effect, knob, kind) -> (dB over the steady sound, dBFS), the worst event that can be heard."""
    out = {}
    for line in text.splitlines():
        w = line.split()
        if len(w) < 12 or w[5] in ("silence", "dc"):
            continue
        over, size = float(w[8]), float(w[9])
        key, new = (f"{w[0]}:{w[1]}", w[3], w[4]), (over if size > HEARD else min(over, 0.0), size)
        out[key] = max(out.get(key, new), new)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("build", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--families", default="0,1,2,3,4,5")
    ap.add_argument("--vs", type=Path)
    ap.add_argument("--flash", default="-")
    ap.add_argument("--capture", default="-")
    ap.add_argument("--cc", default="cc")
    ap.add_argument("--over", type=float, default=12.0, help="print what is this many dB over the steady sound")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        exe = Path(d) / "clicks.exe"
        subprocess.run([a.cc, "-O2", "-std=gnu11", f"-I{SOURCES}", f"-I{a.build / 'generated'}", str(HERE / "clicks.c"),
                        str(a.build / "libgp100_core.a"), "-lm", "-o", str(exe)], check=True)
        with ThreadPoolExecutor(PARTS) as pool:
            parts = pool.map(lambda i: subprocess.run([str(exe), str(i), str(PARTS), a.flash, a.capture, a.families], check=True,
                                                      capture_output=True, text=True).stdout, range(PARTS))
            text = "".join(parts)
    a.out.write_text(text, encoding="utf-8")
    now, before = worst(text), worst(a.vs.read_text(encoding="utf-8")) if a.vs else {}
    print(f"{len(text.splitlines())} events, {text.count('FAILED')} failed")
    for key, (over, size) in sorted(now.items(), key=lambda x: -x[1][0]):
        old = before.get(key)
        if over > a.over or (old and old[0] > a.over):
            print(f"{key[0]:5} {key[1]:14} {key[2]}  {over:6.1f} dB at {size:6.1f} dBFS" + (f"   before {old[0]:6.1f} at {old[1]:6.1f}" if old else ""))


if __name__ == "__main__":
    main()
