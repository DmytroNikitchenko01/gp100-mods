#!/usr/bin/env python3
"""The downloads of fetch.py -> data/drums/kits/<kit>/NN.wav: mono, 16-bit, 44.1 kHz. usage: build.py <download folder>

Each sound is cut to the length of the same sound in the CrocellKit we ship (so it fits the drum memory) and gets its loudness (so the
rhythms keep their balance)."""
import json
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

from kits import KITS

RATE = 44100
DL = Path(sys.argv[1]).resolve()
OUT = Path(__file__).resolve().parents[3] / "src/gp100mods/data/drums"


def read_wav(path):
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768.0


def write_wav(path, x):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.clip(np.round(x * 32767), -32767, 32767).astype("<i2").tobytes())


def decode(path):
    """Any audio file -> mono float at 44.1 kHz."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe", "-i", str(path),
                          "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"], check=True, capture_output=True).stdout
    return np.frombuffer(out, "<f4").astype(float)


def onset(x):
    """Drop the silence before the hit, keep about 1 ms."""
    a = np.abs(x)
    return x[max(0, int(np.argmax(a > a.max() * .03)) - 44):]


def rms(x):
    return float(np.sqrt(np.mean(x[:RATE // 4] ** 2))) if len(x) else 0.0


def fit(x, ref):
    """Cut to the reference sound's length with a fade, then give it the reference's loudness (peaks rounded off)."""
    x = onset(x)[:len(ref)].copy()
    fade = int(len(x) * .45)
    x[-fade:] *= np.cos(np.linspace(0, np.pi / 2, fade)) ** 2
    x[:32] *= np.linspace(0, 1, 32)
    top, knee = 31000 / 32767, .6
    # sharp peaks would leave a sound much quieter than ours: let them go up to 6 dB over and round them off
    y = x * min(rms(ref) / max(rms(x), 1e-9), 2 * top / max(np.abs(x).max(), 1e-9))
    if np.abs(y).max() > top:
        a = np.abs(y)
        y = np.where(a > knee, np.sign(y) * (knee + (top - knee) * np.tanh((a - knee) / (top - knee))), y)
    return y


def mix(parts):
    sounds = [decode(DL / f) * g for f, g in parts]
    # the onset is cut after mixing, so the microphones keep their timing against each other
    out = np.zeros(max(map(len, sounds)))
    for s in sounds:
        out[:len(s)] += s
    return out


# ---- our own electronic kit, synthesized here (no recordings, so no licence to worry about)

def synth_kit():
    rng = np.random.default_rng(100)

    def t(sec):
        return np.arange(int(sec * RATE)) / RATE

    def noise(n, low, high):
        spec = np.fft.rfft(rng.standard_normal(n))
        f = np.fft.rfftfreq(n, 1 / RATE)
        spec *= 1 / (1 + (low / np.maximum(f, 1)) ** 6) / (1 + (f / high) ** 6)
        y = np.fft.irfft(spec, n)
        return y / np.abs(y).max()

    def drum(sec, f0, f1, sweep, decay, click=0.0):
        x = t(sec)
        phase = 2 * np.pi * np.cumsum(f1 + (f0 - f1) * np.exp(-x / sweep)) / RATE
        return np.sin(phase) * np.exp(-x / decay) + click * noise(len(x), 2000, 9000) * np.exp(-x / .002)

    def hiss(sec, low, high, decay):
        x = t(sec)
        return noise(len(x), low, high) * np.exp(-x / decay)

    def metal(sec, decay, freqs, low):
        x = t(sec)
        y = sum(np.sign(np.sin(2 * np.pi * f * x)) for f in freqs)
        spec = np.fft.rfft(y)
        f = np.fft.rfftfreq(len(y), 1 / RATE)
        y = np.fft.irfft(spec / (1 + (low / np.maximum(f, 1)) ** 8), len(y))
        return y / np.abs(y).max() * np.exp(-x / decay)

    hats = (205, 304, 369, 522, 540, 800)

    def snare(f, tail, bright):
        x = t(.5)
        return .7 * drum(.5, f * 1.7, f, .012, .06) + bright * hiss(.5, 1200, 11000, tail)

    def clap():
        x = hiss(.3, 900, 3500, .09)
        for d in (0, .011, .022):
            n = int(d * RATE)
            x[n:n + int(.008 * RATE)] += 2 * hiss(.008, 900, 3500, .003)
        return x

    return {1: np.tanh(2.2 * drum(.6, 180, 47, .03, .22, .3)), 2: drum(.5, 140, 52, .02, .14, .5), 3: clap(),
            4: drum(.6, 260, 180, .03, .16), 5: drum(.6, 190, 125, .035, .19), 6: snare(185, .11, .8),
            7: metal(.2, .03, hats, 7000), 8: metal(.2, .018, hats, 8000), 9: metal(.6, .22, hats, 7000),
            10: .6 * metal(1.6, .6, hats, 3500) + .5 * hiss(1.6, 4000, 14000, .45),
            11: metal(1.0, .35, (310, 455, 620, 870, 1190), 3000), 12: metal(.6, .25, (540, 800, 1620), 500),
            13: drum(.1, 1700, 1700, .01, .012, .4)}


def main():
    ours = {int(f.name[:2]): read_wav(f) for f in (OUT / "kit").glob("*.wav")}
    plan = json.loads((DL / "plan.json").read_text())
    kits = {key: {int(s): mix(parts) for s, parts in plan[key].items()} for key in KITS}
    kits["synth"] = synth_kit()
    for key, sounds in kits.items():
        for s, x in sounds.items():
            write_wav(OUT / "kits" / key / f"{s:02}.wav", fit(x, ours[s]))
        print(key)


if __name__ == "__main__":
    main()
