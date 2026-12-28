"""Make strums for strumtest.py: six made-up strings each, up to 15 cents off, and what the tuner's own C code says to them on this computer.

  python strums.py OUT.npz [--count 13]      # needs gcc; the same strums every time
"""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
SOURCES = HERE.parents[2] / "firmware" / "opengp100" / "sources"
RATE, SECONDS = 44100, 2.5
STRINGS = (82.4069, 110.0, 146.8324, 195.9977, 246.9417, 329.6276)


def strum(rng, off, up: bool) -> np.ndarray:
    x = np.zeros(int(SECONDS * RATE))
    for k, s in enumerate(range(5, -1, -1) if up else range(6)):
        t = np.arange(len(x)) / RATE - .012 * k * rng.uniform(.5, 1.5)
        on = t > 0
        t, f = t[on], STRINGS[s] * 2 ** (off[s] / 1200)
        stiff, place, level = 1e-4 * rng.uniform(.5, 1.5), rng.uniform(.1, .25), rng.uniform(.6, 1)
        for h in range(1, 30):
            hz = f * h * np.sqrt((1 + stiff * h * h) / (1 + stiff))
            if hz < 9000:
                x[on] += level * abs(np.sin(np.pi * h * place)) / h * np.exp(-t * (.8 + .25 * h)) * (1 - np.exp(-t / .001)) * np.sin(
                    2 * np.pi * hz * t + rng.uniform(0, 2 * np.pi))
    return x * .35 / np.abs(x).max()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--count", type=int, default=13)
    a = ap.parse_args()
    rng, sounds, cents = np.random.default_rng(13), [], []
    with tempfile.TemporaryDirectory() as tmp:
        tool, file = Path(tmp) / "strums", Path(tmp) / "sound.f32"
        subprocess.run(["gcc", "-O2", f"-I{SOURCES}", f"-I{SOURCES / 'tuner'}", "-o", tool, HERE / "strums.c", SOURCES / "tuner/strum_pitch.c",
                        SOURCES / "tuner/tuner_pitch.c", "-lm"], check=True)
        for n in range(a.count):
            off = rng.uniform(-15, 15, 6)              # at 30 the code itself takes a wrong string in one strum of ten (TODO T20)
            x = strum(rng, off, up=n % 3 == 0)
            np.concatenate([np.zeros(RATE // 2), x]).astype(np.float32).tofile(file)
            r = subprocess.run([tool, file], capture_output=True, text=True)
            if r.returncode:
                sys.exit(f"strum {n}: no answer on the computer")
            sounds.append(x)
            cents.append([float(v) for v in r.stdout.split()])
            print(f"strum {n}: worst string {np.abs(cents[-1] - off).max():.1f} cents from the truth")
    np.savez(a.out, sounds=np.array(sounds, np.float32), cents=np.array(cents))


if __name__ == "__main__":
    main()
