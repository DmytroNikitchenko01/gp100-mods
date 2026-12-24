"""Play made-up strings over USB into the pedal's tuner and check what it shows (bench build: hwtest.py installs it).

usage: python tunertest.py [--seconds 1.5] [--level -20]
Prints for every string: ms from the pick (as the pedal noticed it, up to 6 ms late) to the first reading within 5 cents
(on the screen by then: the pedal answers after the redraw), the largest error after 0.5 s, the share of readings on a
wrong note, and how long the main loop works on one look and one redraw (audio interrupts included).
"""
import argparse
import fcntl
import math
import queue
import re
import statistics
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hwtest import client  # noqa: E402
from gp100mods.editor.protocol import READ, WRITE  # noqa: E402

RATE = 44100
BUFFER = 512                                    # frames in the sound card's buffer
QUEUED = BUFFER + 512                           # and in the pipe to aplay
MODE, TUNER = 0x4F47003A, 0x4F47003B
STRINGS = {"B0": 30.868, "E1": 41.203, "A1": 55.0, "D2": 73.416, "E2": 82.407, "A2": 110.0, "D3": 146.83, "G3": 196.0,
           "B3": 246.94, "E4": 329.63, "E5": 659.26, "E6": 1318.5}


def card() -> str:
    listing = Path("/proc/asound/cards").read_text()
    return re.search(r"^ *(\d+) \[[^\]]*\]: USB-Audio - OpenGP100", listing, re.M)[1]


def pluck(hz: float, seconds: float, level: float) -> np.ndarray:
    t = np.arange(int(seconds * RATE)) / RATE
    x = np.zeros_like(t)
    for k in range(1, 40):
        f = hz * k * math.sqrt((1 + 1e-4 * k * k) / (1 + 1e-4))
        if f < 9000:
            x += math.sin(math.pi * k * .13) * math.sin(math.pi * k * .2) / k * np.exp(-t * (.8 + .25 * k)) * np.sin(2 * math.pi * f * t)
    x *= 1 - np.exp(-t / .001)
    return x / np.abs(x).max() * 10 ** (level / 20)


def show(client_) -> tuple:
    raw = bytes(client_._call(TUNER, READ))[:32]
    return struct.unpack("<2If5I", raw)         # ms, note, cents, attack at, looks, their cycles / 64, redraws, theirs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=1.5)
    ap.add_argument("--level", type=float, default=-20)
    a = ap.parse_args()
    midi, make = client()
    with midi:
        c = make()
        midi.send(bytes([0xB0, 57, 0]))         # CC 57: low = the tuner opens, high = it closes
        c._call(MODE, WRITE, [3])
        player = subprocess.Popen(["aplay", "-q", "-D", f"hw:{card()}", "-f", "S32_LE", "-r", str(RATE), "-c", "2", "-t", "raw",
                                   "--period-size=128", f"--buffer-size={BUFFER}"], stdin=subprocess.PIPE)
        fcntl.fcntl(player.stdin, fcntl.F_SETPIPE_SZ, 4096)
        gap, picks = int(.4 * RATE), queue.Queue()
        sounds = [(name, hz, pluck(hz, a.seconds, a.level)) for name, hz in STRINGS.items()]

        def play():
            """One stream without a break; the pipe is short, so a block is written about QUEUED frames before it sounds."""
            for _, _, x in [*sounds, ("", 0, np.zeros(1))]:
                data = np.repeat((np.concatenate([np.zeros(gap), x]) * 2 ** 31).astype("<i4"), 2).tobytes()
                for i in range(0, len(data), 1024):
                    if i <= gap * 8 < i + 1024:
                        picks.put(time.monotonic() + QUEUED / RATE)
                    player.stdin.write(data[i:i + 1024])
                    player.stdin.flush()

        writer = threading.Thread(target=play, daemon=True)
        writer.start()
        try:
            for name, hz, _ in sounds:
                pick = picks.get()
                first, seen = show(c), []
                while time.monotonic() < pick + a.seconds:
                    r = show(c)
                    if r[3] != first[3]:            # the pick has arrived
                        seen.append((r[0] - r[3], r[1], r[2]))
                    time.sleep(.002)
                last = show(c)
                true = 5300 + 1200 * math.log2(hz / 440)
                on = [(t, v - true) for t, n, v in seen if n]
                good = [t for t, e in on if abs(e) < 5]
                late = [abs(e) for t, e in on if t > 500]
                looks, look, draws, draw = (last[i] - first[i] for i in range(4, 8))
                print(f"{name:3} first {good[0] if good else math.nan:4.0f} ms  worst after 0.5 s {max(late) if late else math.nan:5.2f} cents  "
                      f"wrong {100 * statistics.mean(abs(e) > 50 for _, e in on) if on else 100:3.0f} %  "
                      f"{looks} looks of {look * 64 / max(1, looks) / 6e5:4.1f} ms, {draws} redraws of {draw * 64 / max(1, draws) / 6e5:4.1f} ms", flush=True)
        finally:
            writer.join(timeout=2)
            player.stdin.close()
            player.wait()
            c._call(MODE, WRITE, [0])
            midi.send(bytes([0xB0, 57, 127]))


if __name__ == "__main__":
    main()
