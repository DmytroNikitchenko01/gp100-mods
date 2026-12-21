"""Measure a pitch shifter build (render.py) on synthetic guitar signals, and write the results as WAV files to listen to.

  python pitchlab.py NAME [--alg 10] [--shifts 12,-12,7,-5,24,-24] [--input DI.wav]

For each shift the effect runs fully wet (Dry 0, the other voice 0) on:
  sine     220 Hz tone: ripple (how much the level wobbles, dB), spur (energy away from the target pitch, dB below it),
           pitch error (cents)
  plucks   eight plucked notes at different moments: latency of the shifted note's onset (ms, mean and max)
  chord    a strummed E major chord: for listening only
  --input  your own DI recording (44.1 kHz WAV): for listening only
Files: $GP100_DEPS/render/NAME/lab/<signal>_<shift>.wav. Run it with the repository's venv (needs numpy).
"""
import argparse
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import DEPS  # noqa: E402

SR = 44100


def write_wav(path: Path, x: np.ndarray):
    x = np.asarray(x, dtype="<f4")
    ch = 1 if x.ndim == 1 else x.shape[1]
    data = x.tobytes()
    hdr = b"RIFF" + (36 + len(data)).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little") + \
        (3).to_bytes(2, "little") + ch.to_bytes(2, "little") + SR.to_bytes(4, "little") + \
        (SR * 4 * ch).to_bytes(4, "little") + (4 * ch).to_bytes(2, "little") + (32).to_bytes(2, "little") + \
        b"data" + len(data).to_bytes(4, "little")
    path.write_bytes(hdr + data)


def read_wav(path: Path) -> np.ndarray:
    b = path.read_bytes()
    i = 12
    fmt = None
    while i < len(b):
        cid, size = b[i:i + 4], int.from_bytes(b[i + 4:i + 8], "little")
        if cid == b"fmt ":
            fmt = (int.from_bytes(b[i + 8:i + 10], "little"), int.from_bytes(b[i + 10:i + 12], "little"),
                   int.from_bytes(b[i + 22:i + 24], "little"))
        elif cid == b"data":
            raw = b[i + 8:i + 8 + size]
            code, ch, bits = fmt
            x = np.frombuffer(raw, "<f4" if code == 3 else "<i2").astype(np.float64)
            if code != 3:
                x /= 32768.0
            return x.reshape(-1, ch)[:, 0]
        i += 8 + size + (size & 1)
    raise ValueError(f"{path}: no data")


def pluck(f0: float, seconds: float, rng, level=0.5) -> np.ndarray:
    """Karplus-Strong plucked string."""
    n = int(seconds * SR)
    period = SR / f0
    d = int(period)
    frac = period - d
    buf = rng.uniform(-1, 1, d + 2)
    out = np.zeros(n)
    idx = 0
    for k in range(n):
        a = buf[idx % len(buf)]
        b_ = buf[(idx + 1) % len(buf)]
        y = (1 - frac) * a + frac * b_
        out[k] = y
        buf[idx % len(buf)] = 0.996 * 0.5 * (a + b_)
        idx += 1
    return level * out / np.max(np.abs(out[: SR // 10]) + 1e-9)


def signals(rng):
    t = np.arange(int(2.0 * SR)) / SR
    sine = 0.5 * np.sin(2 * np.pi * 220.0 * t)
    plucks, onsets = np.zeros(int(6.0 * SR)), []
    notes = [82.41, 110.0, 146.83, 196.0, 246.94, 329.63, 196.0, 110.0]
    for k, f in enumerate(notes):
        at = int((0.3 + 0.62 * k + 0.013 * k * k) * SR)
        p = pluck(f, 0.6, rng)
        plucks[at:at + len(p)] += p[: len(plucks) - at]
        onsets.append(at)
    chord = np.zeros(int(4.0 * SR))
    for k, f in enumerate([82.41, 123.47, 164.81, 207.65, 246.94, 329.63]):
        at = int((0.2 + 0.012 * k) * SR)
        p = pluck(f, 3.5, rng, 0.25)
        chord[at:at + len(p)] += p[: len(chord) - at]
    return {"sine": sine, "plucks": plucks, "chord": chord}, onsets


def params_for(shift: int) -> list[str]:
    if shift >= 0:
        return ["0=%d" % shift, "1=0", "2=0", "3=99", "4=0"]
    return ["0=0", "1=%d" % shift, "2=0", "3=0", "4=99"]


def sine_metrics(y: np.ndarray, shift: int):
    f = 220.0 * 2 ** (shift / 12)
    seg = y[int(0.4 * SR): int(1.9 * SR)]
    win = max(64, int(4 * SR / f))
    hop = win // 4
    rms = np.array([np.sqrt(np.mean(seg[i:i + win] ** 2)) for i in range(0, len(seg) - win, hop)])
    ripple = 20 * np.log10((rms.max() + 1e-12) / (rms.min() + 1e-12))
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) ** 2
    freqs = np.fft.rfftfreq(len(seg), 1 / SR)
    band = np.abs(freqs - f) < 0.03 * f
    target, other = spec[band].sum(), spec[~band].sum()
    spur = 10 * np.log10((other + 1e-20) / (target + 1e-20))
    k = int(np.argmax(spec * band))
    a, b, c = np.log(spec[k - 1:k + 2] + 1e-30)
    peak = freqs[k] + 0.5 * (a - c) / (a - 2 * b + c) * (freqs[1] - freqs[0])
    cents = 1200 * np.log2(peak / f)
    return ripple, spur, cents


def onset(x: np.ndarray, start: int, span: int) -> float:
    env = np.convolve(np.abs(x[start:start + span]), np.ones(44) / 44, mode="same")
    thr = 0.2 * env.max()
    return start + int(np.argmax(env > thr)) if env.max() > 1e-6 else float("nan")


def latency(x: np.ndarray, y: np.ndarray, onsets: list[int]):
    lat = []
    for at in onsets:
        span = int(0.25 * SR)
        lat.append((onset(y, at - 200, span) - onset(x, at - 200, span)) * 1000 / SR)
    lat = np.array(lat)
    return np.nanmean(lat), np.nanmax(lat)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    ap.add_argument("--alg", type=int, default=10)
    ap.add_argument("--shifts", default="12,-12,7,-5,24,-24")
    ap.add_argument("--input", type=Path)
    a = ap.parse_args()
    exe = DEPS / "render" / a.name / "render"
    lab = DEPS / "render" / a.name / "lab"
    src = DEPS / "render" / "signals"
    lab.mkdir(parents=True, exist_ok=True)
    src.mkdir(parents=True, exist_ok=True)
    sig, onsets = signals(np.random.default_rng(1))
    if a.input:
        sig["di"] = read_wav(a.input)
    for k, x in sig.items():
        if k != "di" or not (src / "di.wav").exists():
            write_wav(src / f"{k}.wav", x)
    print(f"{a.name}: shift  ripple dB  spur dB  pitch cents  latency ms (mean / max)")
    for shift in [int(s) for s in a.shifts.split(",")]:
        out = {}
        for k in sig:
            path = lab / f"{k}_{shift:+d}.wav"
            r = subprocess.run([str(exe), "0", str(a.alg), str(src / f"{k}.wav"), str(path), *params_for(shift)],
                               capture_output=True, text=True)
            if r.returncode:
                sys.exit(r.stderr)
            out[k] = read_wav(path)
        ripple, spur, cents = sine_metrics(out["sine"], shift)
        lmean, lmax = latency(sig["plucks"], out["plucks"], onsets)
        print(f"  {shift:+4d}  {ripple:9.2f}  {spur:7.1f}  {cents:+11.1f}  {lmean:6.1f} / {lmax:5.1f}")
    print(f"  files: {lab}")


if __name__ == "__main__":
    main()
