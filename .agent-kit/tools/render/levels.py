"""Which volume knobs change nothing but the volume, and which effects treat loud and soft alike -> src/gp100mods/data/volume_knobs.json

  python levels.py LIBRARY_BUILD_DIR [--cc CC] [--write]      # LIBRARY_BUILD_DIR has libgp100_core.a and generated/ (render.py build NAME: host-build)

*Equal loudness* raises these knobs when a preset's own level is at its end (editor/loudness.py). Run it again after a change of an effect's knobs or
of its clipping. Measured with levels.c on a riff: seconds. Without --write it says what would change.
"""
import argparse
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "src"))
SOURCES, TARGET = REPO / "firmware/opengp100/sources", REPO / "src/gp100mods/data/volume_knobs.json"
NAMES = ("VOL", "Volume", "Output", "Master")       # a "Gain" is not looked for here, even where it only makes louder
PURE, SPREAD, LINEAR = -50, .1, -40                 # dB: rest beside the louder sound; how much other knobs change the factor; loud against soft
BOOSTER = -20                                       # dB: rest of a "Gain" that does more for the volume than for the sound
PARTS = 8
GATE, CABINET, NAM = 3, 4, (0, 21)


def measured(build: Path, cc: str) -> list:
    from gp100mods.music import riff
    from gp100mods.music.audio import RATE
    x = riff.built_in()
    with tempfile.TemporaryDirectory() as d:
        exe, sound = Path(d) / "levels.exe", Path(d) / "riff.f32"
        import numpy as np
        np.concatenate((x[:int(.6 * RATE)], x[int(1.2 * RATE):3 * RATE])).astype("<f4").tofile(sound)
        subprocess.run([cc, "-O2", "-std=gnu11", f"-I{SOURCES}", f"-I{build / 'generated'}", str(HERE / "levels.c"), str(build / "libgp100_core.a"),
                        "-lm", "-o", str(exe)], check=True)
        with ThreadPoolExecutor(PARTS) as pool:
            out = pool.map(lambda i: subprocess.run([str(exe), str(sound), str(i), str(PARTS)], check=True, capture_output=True, text=True).stdout, range(PARTS))
            return [json.loads(line) for text in out for line in text.splitlines()]


def table(rows: list) -> dict:
    from gp100mods.editor import model
    cat, out = model.catalog(), {}
    for r in sorted(rows, key=lambda r: (r["family"], r["index"])):
        e = cat._by_index.get((r["family"], r["index"]))
        if e is None or model.is_user_fx(e) or e.family == CABINET:
            continue
        names = NAMES + ("Level",) * e.extra              # what our own effects call it
        entry = {"linear": not r.get("failed") and r["linear"] < LINEAR}
        for k in r.get("knobs", ()):
            if e.params[k["knob"]].name in names and "gain" in k and k["rest"] < PURE and k["spread"] < SPREAD:
                entry.update(knob=k["knob"], gain=[round(g, 4) for g in k["gain"]])
        # What else may give volume, as the pedal shall find out for each preset: named after it, or a booster's Gain
        entry["try"] = [p.index for p in e.params if p.index != entry.get("knob") and (p.name in names or p.name == "Gain" and any(
            k["knob"] == p.index and k["rest"] < BOOSTER and k["end"] > 1.1 for k in r.get("knobs", ())))]
        out[f"{e.family}:{e.index}"] = entry
    # What the PC build cannot run, read in the code: the gates listen to the input of the chain (audio_binding.c, s_gateDetector); a cabinet is a
    # convolution times VOL / 100 (cabinet.c, one entry for all); a capture's Output is in dB behind everything else (nam.c).
    for e in cat.effects(GATE):
        out[f"{GATE}:{e.index}"] = {"linear": True}
    out[f"{CABINET}"] = {"linear": True, "knob": 0, "gain": [round(99 * i / 20 / 50, 4) for i in range(21)]}
    nam = cat._by_index[NAM]
    at = next(p for p in nam.params if p.name == "Output")
    out["%d:%d" % NAM] = {"linear": False, "knob": at.index, "gain": [round(10 ** ((at.min + (at.max - at.min) * i / 20) / 20), 4) for i in range(21)]}
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("build", type=Path)
    ap.add_argument("--cc", default="cc")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    new = table(measured(a.build, a.cc))
    old = json.loads(TARGET.read_text(encoding="utf-8")) if TARGET.is_file() else {}
    for key in sorted(old.keys() | new.keys()):
        if old.get(key) != new.get(key):
            print(key, old.get(key), "->", new.get(key))
    print(f"{len(new)} entries, {sum('knob' in e for e in new.values())} with a volume knob, {sum(e['linear'] for e in new.values())} treat loud and soft alike")
    if a.write:
        TARGET.write_text("{\n" + ",\n".join(f" {json.dumps(k)}: {json.dumps(v)}" for k, v in new.items()) + "\n}\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
