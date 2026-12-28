"""How long the sound is gone at a preset change, on the pedal. Linux; any firmware of protocol 20 or newer; close the app.

  python presetgap.py            # the stored presets 1 and 2 in turn, then one chain of each kind, changed by its first effect
  python presetgap.py --series   # 40 changes of the stored presets: the main loop's longest pass shows the flash erases

A tone plays through the effects instead of the guitar, the USB recording is searched for the hole: ms below half of the level (-6 dB), the
deepest point, ms of silence (-40 dB). The recording is taken before the DAC's own mute for flash writes: that one is not in these numbers, nor
are audio blocks that were never made because the interrupts were off. Stores no preset; the calibration of the expression pedal is moved
for the run, so that a pedal at the heel does not mute everything, and put back.
"""
import argparse
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hwtest import client  # noqa: E402
from tunertest import RATE, card  # noqa: E402

PERIOD = 44                                     # frames of the tone: 1002 Hz, so a window of one period has no ripple
STEP = 11
CHAINS = {"nothing big": [], "cabinet": [(4, 3)], "two cabinets": [(4, 3), (4, 5)], "amp": [(2, 3)], "NAM": [(0, 21)], "Hall": [(8, 2)],
          "Dual Echo": [(7, 11)], "Pitch": [(0, 12)], "full": [(0, 0), (2, 3), (4, 3), (6, 0), (7, 11), (8, 2)],
          "full with NAM": [(0, 0), (0, 21), (4, 3), (6, 0), (7, 11), (8, 2)]}


class Sound:
    def __init__(self, level=-26):
        pcm = ["-q", "-D", f"hw:{card()}", "-f", "S32_LE", "-r", str(RATE), "-c", "2", "-t", "raw"]
        self.recorder = subprocess.Popen(["arecord", *pcm, "--period-size=128", "--buffer-size=8192"], stdout=subprocess.PIPE)
        self.player = subprocess.Popen(["aplay", *pcm, "--period-size=441", "--buffer-size=4096"], stdin=subprocess.PIPE)
        wave = 10 ** (level / 20) * np.sin(2 * np.pi * np.arange(PERIOD * 100) / PERIOD) * (2 ** 31 - 1)
        self.tone, self.data, self.frames, self.on = np.repeat(wave.astype("<i4"), 2).tobytes(), [], 0, True
        threading.Thread(target=self._play, daemon=True).start()
        threading.Thread(target=self._record, daemon=True).start()

    def _play(self):
        while self.on:
            try:
                self.player.stdin.write(self.tone)
            except (BrokenPipeError, ValueError):
                return

    def _record(self):
        while self.on and (piece := self.recorder.stdout.read(1024)):
            self.data.append(piece)
            self.frames += len(piece) // 8

    def cut(self, first, last):
        return np.frombuffer(b"".join(self.data), "<i4").reshape(-1, 2)[first:last, 0] / 2 ** 31

    def close(self):
        self.on = False
        time.sleep(.1)
        self.recorder.terminate()
        self.player.terminate()


def hole(x, before_ms) -> dict:
    total = np.cumsum(np.concatenate([[0], x * x]))
    i = np.arange(0, len(x) - PERIOD, STEP)
    e, ms = np.sqrt(np.maximum(total[i + PERIOD] - total[i], 0) / PERIOD), i / RATE * 1000
    old, new = np.median(e[ms < before_ms]), np.median(e[ms > ms[-1] - 150])
    if min(old, new) < 1e-4:
        raise RuntimeError("the chain is silent: nothing to measure")
    at, low = e.argmin(), min(old, new)
    if e[at] > .5 * low:
        return {"gap": 0.0, "depth": 20 * np.log10(e[at] / low), "silent": 0.0}
    left, right = np.flatnonzero(e[:at] > old * .5)[-1], at + np.flatnonzero(e[at:] > new * .5)[0]
    dead = np.flatnonzero(e[left:right] < low * .01)
    return {"gap": ms[right] - ms[left], "depth": max(-99, 20 * np.log10(e[at] / low + 1e-9)),
            "silent": ms[dead[-1]] - ms[dead[0]] + 1 if len(dead) else 0.0}


@contextmanager
def session():
    midi, make = client()
    with midi:
        c = make()
        state, was = c.status(), c.pedal()
        if state["modified"]:
            sys.exit("the pedal has unsaved preset edits: save or discard them first")
        sound = None
        try:
            c.calibrate(5, 20, 30)
            c.recall(state["position"])
            sound = Sound()
            c.set_input(True)
            time.sleep(1)
            yield c, sound
        finally:
            if sound:
                sound.close()
            c.set_input(False)
            c.calibrate(was["heel"], was["toe"], 2 * was["switch"] - was["toe"])
            c.recall(state["position"])
            now = c.pedal()
            print("calibration put back" if all(now[k] == was[k] for k in ("heel", "toe", "switch")) else f"CALIBRATION: was {was}, is {now}")


def change(c, sound, act, wait=1.0) -> dict:
    c.set_input(True)                           # lasts ten seconds
    time.sleep(.2)
    first = sound.frames
    act()
    time.sleep(wait)
    return hole(sound.cut(first - RATE // 5, sound.frames), 190)


def row(name, holes):
    print(f"{name:16}" + "  ".join(f"{h['gap']:5.1f} ms {h['depth']:4.0f} dB {h['silent']:5.1f} silent" for h in holes), flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--series", action="store_true")
    a = ap.parse_args()
    with session() as (c, sound):
        if a.series:
            for k in range(40):
                c.diagnostics(True)
                h = change(c, sound, lambda: c.recall(1 - k % 2), .4)
                print(f"{k + 1:3} {h['gap']:5.1f} ms, longest pass {c.diagnostics()['longest_pass_ms']:5.1f} ms", flush=True)
            return
        row("stored presets", [change(c, sound, lambda: c.recall(1 - k % 2)) for k in range(4)])
        c.diagnostics(True)
        late = c.diagnostics()["late_tx_blocks"]
        for name, blocks in CHAINS.items():
            c.new_patch()
            for k, block in enumerate(blocks):
                c.insert_block(k, *block)
            c.insert_block(0, 1, 0)
            time.sleep(.3)
            row(name, [change(c, sound, lambda: c.replace_block(0, 1, 1 - k % 2)) for k in range(2)])
        d = c.diagnostics()
        print(f"late blocks {d['late_tx_blocks'] - late}, peak load {d['cpu_peak']} %, longest pass {d['longest_pass_ms']} ms")


if __name__ == "__main__":
    main()
