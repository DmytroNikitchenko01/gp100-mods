#!/usr/bin/env python3
"""Computes the ready-made cabinets of the app (src/gp100mods/data/cabs/*.wav): python cabmodel.py [OUT_DIR]

A cabinet = the curve its speaker's maker prints (speakers.json, with the page of each) + the corner its box gives the lows + the rear wave of an
open back + the other speakers, heard late by the close microphone + RIG, one smooth curve for the microphone and its place.
RIG is the mean difference between six 4x12 of the pedal with a known speaker and this model, so the new ones sit beside the built-in ones.

How good it is (2026-12-28, thirds from 63 Hz to 6.3 kHz, each cabinet checked with a RIG that did not see it): 2.8 dB rms from the pedal's own
recording. Four recordings of "a 4x12 with Vintage 30" are 2.95 dB from each other. So it is a likely cabinet of that kind, not a copy of one."""
import json
import sys
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
DATA = json.loads((HERE / "speakers.json").read_text(encoding="utf-8"))
RATE, SIZE, TAPS = 44100, 1 << 14, 1024
f = np.maximum(np.fft.rfftfreq(SIZE, 1 / RATE), 10.)
RIG = {50: -3.3, 80: .1, 125: 3.2, 250: 4.2, 500: 1.7, 1000: -1.6, 2000: -2.8, 3500: -2.3, 5000: -1.1, 6300: -.6, 8000: -1.3, 10000: -2.4}

# file, speaker, how many, inches, corner in Hz and Q of the box, outer size in mm (width, height, depth) of an open back or None, microphone
CABS = [
    ("vox-ac30-2x12", "Blue", 2, 12, 78, .8, (702, 556, 265), "SM57"),
    ("mesa-rectifier-4x12", "V30", 4, 12, 72, 1.15, None, "SM57"),
    ("marshall-g12h30-4x12", "G12H55", 4, 12, 66, 1., None, "SM57"),
    ("marshall-g12-65-4x12", "G12_65", 4, 12, 88, .95, None, "SM57"),
    ("fender-tweed-deluxe-1x12", "P12R", 1, 12, 88, 1., (508, 425, 241), "SM57"),
    ("fender-deluxe-reverb-1x12", "C12K", 1, 12, 85, .8, (622, 445, 241), "SM57"),
    ("fender-vibroverb-1x15", "Legend_1518", 1, 15, 76, .8, (641, 508, 267), "SM57"),
    ("mesa-evm12l-1x12", "EVM12L", 1, 12, 62, .75, None, "SM57"),
    ("supro-thunderbolt-1x15", "C15N", 1, 15, 72, .9, (600, 483, 267), "SM57"),
    ("silvertone-1484-2x12", "C12Q", 2, 12, 95, 1., (737, 533, 229), "SM57"),
    ("ampeg-b15-1x15", "Legend_CB158", 1, 15, 48, .8, None, "MD421"),
    ("eden-d410xlt-4x10", "Legend_B102", 4, 10, 46, .75, None, "MD421"),
    ("mesa-ev-2x15", "DL15X", 2, 15, 40, .7, None, "MD421"),
]


def smooth(x, y, at):
    """A curve through the points that does not overshoot (Fritsch and Carlson)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    h, d = np.diff(x), np.diff(y) / np.diff(x)
    m = np.r_[d[0], np.zeros(len(x) - 2), d[-1]]
    a, b = 2 * h[1:] + h[:-1], h[1:] + 2 * h[:-1]
    same = d[:-1] * d[1:] > 0
    m[1:-1][same] = ((a + b)[same] / (a[same] / d[:-1][same] + b[same] / d[1:][same]))
    i = np.clip(np.searchsorted(x, at, "right") - 1, 0, len(h) - 1)
    t = (at - x[i]) / h[i]
    return y[i] * (1 + 2 * t) * (1 - t) ** 2 + h[i] * m[i] * t * (1 - t) ** 2 + y[i + 1] * t * t * (3 - 2 * t) + h[i] * m[i + 1] * t * t * (t - 1)


def curve(points: dict, above: float = 24.) -> np.ndarray:
    """dB at every f; beyond the printed range it falls by 12 dB an octave below and by `above` over it."""
    hz, db = np.array([float(k) for k in points]), list(points.values())
    return smooth(np.log2(hz), db, np.log2(np.clip(f, hz[0], hz[-1]))) - 12 * np.maximum(0, np.log2(hz[0] / f)) - above * np.maximum(0, np.log2(f / hz[-1]))


def db(h) -> np.ndarray:
    return 20 * np.log10(np.abs(h))


def speaker(key) -> np.ndarray:
    """Below 250 Hz a maker's curve is the box it was measured in, so it is taken out: from 125 Hz down the speaker is level."""
    g = curve(DATA["speakers"][key]["response"])
    w = np.clip(np.log2(f / 125), 0, 1)
    return np.where(f < 250, g[np.argmin(abs(f - 250))] * (1 - w) + g * w, g)


def box(corner, q) -> np.ndarray:
    s = 1j * f / corner
    return db(s * s / (s * s + s / q + 1))


def open_back(size) -> np.ndarray:
    """The wave from the back of the cone comes round the cabinet: late, duller and upside down."""
    if not size:
        return np.zeros(len(f))
    width, height, depth = size
    path = depth / 1000 + min(width, height) / 2000
    return db(1 - .45 / np.sqrt(1 + (f / 420) ** 2) * np.exp(-2j * np.pi * f * path / 343))


def other_speakers(n, inches) -> np.ndarray:
    d, near, h = inches * .0254 * 1.12, .055, np.ones(len(f), complex)
    for i, x in enumerate({1: [], 2: [d], 4: [d, d, d * 2 ** .5]}[n]):
        r = np.hypot(x, near) * (1 + .03 * i)
        h += near / r * .5 * np.exp(-2j * np.pi * f * (r - near) / 343) / (1 + 1j * f / 1800)
    return db(h)


def response(name, key, n, inches, corner, q, back, mic) -> np.ndarray:
    g = speaker(key) + box(corner, q)
    if name.startswith("eden"):                    # its horn takes over at 3.5 kHz; its level control stands a little low
        horn = g[np.argmin(abs(f - 1500))] - 6 - 18 * np.maximum(0, np.log2(3500 / f)) - 20 * np.maximum(0, np.log2(f / 14000))
        g = np.maximum(g, horn)
    g = g + open_back(back) + other_speakers(n, inches) + curve(RIG)
    if mic != "SM57":                              # RIG has the SM57 in it
        g += curve(DATA["microphones"][mic]["response"]) - curve(DATA["microphones"]["SM57"]["response"])
    return g


def spread(h) -> np.ndarray:
    """All-pass filters that turn the phase and leave the curve alone, as the parts of a real cone do. The pedal sets the level by the highest peak:
    with the ones that make it lowest the cabinet is as loud as the built-in ones."""
    z = np.exp(-2j * np.pi * np.arange(SIZE) / SIZE)

    def all_pass(hz, q):
        w = 2 * np.pi * hz / RATE
        a = np.sin(w) / 2 / q
        b0, b1 = (1 - a) / (1 + a), -2 * np.cos(w) / (1 + a)
        return (b0 + b1 * z + z * z) / (1 + b1 * z + b0 * z * z)
    some = [np.ones(SIZE)] + [all_pass(hz, q) for hz in (400, 700, 1000, 1500, 2200, 3200, 4500) for q in (.4, .7, 1.)]
    tries = (np.fft.ifft(h * a * b).real[:TAPS] for i, a in enumerate(some) for b in some[:i + 1])
    return min(tries, key=lambda x: np.abs(x).max())


def impulse(g) -> np.ndarray:
    """The impulse response with this curve, 23 ms: no more delay than it needs (minimum phase), then the peak spread as below."""
    m = 10 ** (np.clip(g - g[(f > 200) & (f < 4000)].max(), -90, 0) / 20)
    c = np.fft.ifft(np.log(np.r_[m, m[-2:0:-1]])).real
    c[1:SIZE // 2] *= 2
    c[SIZE // 2 + 1:] = 0
    x = spread(np.exp(np.fft.fft(c)))
    x[-128:] *= np.cos(np.linspace(0, np.pi / 2, 128)) ** 2
    return x * .9 / np.abs(x).max()


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parents[2] / "src/gp100mods/data/cabs"
    for name, *how in CABS:
        x = np.round(impulse(response(name, *how)) * (2 ** 23 - 1)).astype("<i4")
        with wave.open(str(out / f"{name}.wav"), "wb") as w:
            w.setparams((1, 3, RATE, 0, "NONE", ""))
            w.writeframes(x.view(np.uint8).reshape(-1, 4)[:, :3].tobytes())
    print(f"{len(CABS)} cabinets in {out}")


if __name__ == "__main__":
    main()
