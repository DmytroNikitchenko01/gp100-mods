"""Prints the filter table of audio/effects/nam/nam_rate.c (needs numpy).

One symmetric low-pass of 264 taps at 12 x 44.1 kHz = 11 x 48.11 kHz serves both ways: read in steps of 12 it takes the pedal's
audio to the network's rate, in steps of 11 back. Weighted least squares: flat to 18 kHz; what lies above 24.1 kHz would fold
back below 20 kHz, and the closer a band is to a multiple of the two rates, the louder the guitar whose image it holds, so the
weights rise with the frequency."""
import numpy as np

RATE, TAPS = 12 * 44100.0, 264
BANDS = ((0.0, 18000.0, 1.0, 1.0), (24109.0, 30000.0, 3e1, 0.0), (30000.0, 36000.0, 3e3, 0.0), (36000.0, RATE / 2, 1e5, 0.0))

n = np.arange(TAPS // 2) + 0.5
rows, goal = [], []
for low, high, weight, value in BANDS:
    f = np.linspace(low, high, int((high - low) / 60))
    root = np.sqrt(weight * 60.0)
    rows.append(2 * np.cos(2 * np.pi * np.outer(f, n) / RATE) * root)
    goal.append(np.full(len(f), value * root))
half = np.linalg.lstsq(np.concatenate(rows), np.concatenate(goal), rcond=None)[0]
taps = np.concatenate([half[::-1], half])
taps *= 12.0 / taps.sum()
for i in range(0, TAPS, 6):
    print("    " + " ".join(f"{t:.9e}f," for t in taps[i:i + 6]))
