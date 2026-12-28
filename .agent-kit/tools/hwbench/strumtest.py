"""Play strums from the computer into the pedal's tuner (view All strings) and compare its answers with the same C code on the computer.

  python strums.py STRUMS.npz
  python strumtest.py STRUMS.npz  # bench build: hwtest.py installs it; close the app

STRUMS.npz: `sounds` (one strum per row, 44.1 kHz, mono, full scale = 1) and `cents` (what the same code says on the computer, six strings).
The settings of the tuner (view, tuning) are put back at the end.
"""
import argparse
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hwtest import client  # noqa: E402
from gp100mods.editor.protocol import READ, TUNER_OPEN, TUNER_TUNING, TUNER_VIEW, WRITE  # noqa: E402

MODE, TUNER = 0x4F47003A, 0x4F47003B


class Aplay:
    """The pedal's sound card on Linux, with the two calls of wasapi.Pcm that are needed here."""

    def __init__(self):
        import fcntl                                    # not on Windows
        from tunertest import RATE, card
        self.program = subprocess.Popen(["aplay", "-q", "-D", f"hw:{card()}", "-f", "S32_LE", "-r", str(RATE), "-c", "2", "-t", "raw",
                                         "--period-size=441", "--buffer-size=4096"], stdin=subprocess.PIPE, bufsize=0)
        fcntl.fcntl(self.program.stdin, fcntl.F_SETPIPE_SZ, 4096)

    def write(self, frames):
        self.program.stdin.write((np.clip(frames, -1, 1).astype(np.float64) * (2 ** 31 - 1)).astype("<i4").tobytes())

    def close(self):
        self.program.stdin.close()
        self.program.wait()


def output():
    if sys.platform != "win32":
        return Aplay()
    from gp100mods import wasapi
    pcm = wasapi.Pcm("pedal", 0, (), 441, 4096)
    pcm.begin(2000)
    return pcm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("strums", type=Path)
    ap.add_argument("--all", action="store_true", help="every look, not only the first of a strum")
    a = ap.parse_args()
    data = np.load(a.strums)
    midi, make = client()
    with midi:
        c = make()
        c.set_tuner(TUNER_OPEN, 1)
        before = c.tuner()
        c.set_tuner(TUNER_TUNING, 1)
        c.set_tuner(TUNER_VIEW, 2)
        c._call(MODE, WRITE, [3])
        pcm = output()
        wrong, first = [], None
        try:
            for sound, here in zip(data["sounds"], data["cents"]):
                looks = struct.unpack("<I", bytes(c._call(TUNER, READ))[:4])[0]
                x = np.concatenate([np.zeros(22050), sound, np.zeros(33075)]).astype(np.float32)
                x = np.repeat(x[:len(x) // 256 * 256, None], 2, 1)
                got, seen = None, []
                play = threading.Thread(target=lambda: [pcm.write(x[i:i + 256]) for i in range(0, len(x), 256)])   # a slow answer makes no gap
                play.start()
                while play.is_alive():
                    raw = bytes(c._call(TUNER, READ))[:32]
                    look, what = struct.unpack("<2I", raw[:8])
                    if not what & 0x100:
                        first = struct.unpack("<3I", raw[16:28])
                    elif look != looks and (not seen or seen[-1][0] != look):
                        seen.append((look, np.array(struct.unpack("<6f", raw[8:]))))
                    time.sleep(.02)
                if seen:
                    got = seen[0][1]
                if a.all:
                    [print("   look", n - looks, v.round(1)) for n, v in seen]
                if got is None:
                    print("no answer")
                    continue
                wrong.append(got - here)
                print("pedal", got.round(1), " computer", here.round(1), flush=True)
        finally:
            pcm.close()
            c._call(MODE, WRITE, [0])
            c.set_tuner(TUNER_VIEW, before["view"])
            c.set_tuner(TUNER_TUNING, before["tuning"])
            c.set_tuner(TUNER_OPEN, 0)
    e = np.abs(wrong)
    print(f"{len(e)} strums: pedal against computer {np.median(e):.2f} cents by median, 95 % {np.quantile(e, .95):.2f}, worst {e.max():.1f}")
    if first and first[0]:
        print(f"a step of a look: {first[1] * 64 / first[0] / 6e5:.1f} ms on average, {first[2] / 6e5:.1f} ms at most (audio included), {first[0]} steps")


if __name__ == "__main__":
    main()
