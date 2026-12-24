"""How full is the pedal's USB playback buffer when an audio block reads it? (bench build)

usage: python usbfill.py [--reserve 0,76,98] [--runs 4] [--seconds 15] [--period 128] [--periods 2] [--show]
Runs a recording and a playback stream together, as an audio program does, and prints for every run: how often the buffer ran dry
(a click, and more delay from then on), the lowest and usual fill, and the delay at the start and at the end. --reserve: the fill a
stream starts with (0: the firmware's own). --show prints the fill of the first blocks one by one.
"""
import argparse
import json
import os
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hwtest import client  # noqa: E402
from usbloop import LOOP, card  # noqa: E402
from gp100mods.editor.protocol import READ, WRITE  # noqa: E402

FILL = 0x4F47003D
BLOCK = 64


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reserve", default="0")
    ap.add_argument("--runs", type=int, default=4)
    ap.add_argument("--seconds", type=float, default=15)
    ap.add_argument("--period", type=int, default=128)
    ap.add_argument("--periods", type=int, default=2)
    ap.add_argument("--show", action="store_true")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        tool = Path(tmp) / "usbloop"
        subprocess.run(["gcc", "-O2", "-o", tool, Path(__file__).with_name("usbloop.c"), "-l:libasound.so.2"], check=True)
        midi, make = client()
        with midi:
            c = make()
            read = lambda address: bytes(c._call(address, READ))[:32]
            restarts = lambda: struct.unpack("<8I", read(LOOP))[7]
            c._call(LOOP, WRITE, [2])
            try:
                for reserve in (int(x) for x in a.reserve.split(",")):
                    for _ in range(a.runs):
                        c._call(FILL, WRITE, [255, reserve])
                        before = restarts()
                        run = subprocess.run([tool, f"hw:{card()}", str(a.period), str(a.periods), str(a.seconds)], text=True,
                                             capture_output=True, env=dict(os.environ, USBLOOP_LIST="1"))
                        time.sleep(.1)
                        dry = restarts() - before - 1                       # the last one is the end of the stream
                        pages = []
                        for page in range(48):
                            c._call(FILL, WRITE, [page, reserve])
                            pages.append(read(FILL))
                        first = b"".join(pages[:32])
                        count = struct.unpack("<256H", b"".join(pages[32:]))
                        later = [fill for fill, n in enumerate(count) if n > (fill < BLOCK)]        # one low fill is the stream's end
                        delays = [int(x.split(":")[1]) for x in run.stderr.split() if ":" in x]
                        row = json.loads(run.stdout or "{}")
                        low = [(i, f) for i, f in enumerate(first) if f < BLOCK and any(x >= BLOCK for x in first[:i])]
                        print(f"reserve {reserve:3d}: dry {dry}, delay {delays[0] if delays else None} -> {delays[-1] if delays else None}, "
                              f"fill after 1.5 s {later[0] if later else None}-{later[-1] if later else None}, low in the first blocks "
                              f"{low[:6]}, xruns {row.get('xruns')}, exact {row.get('exact')}/{row.get('bursts')}", flush=True)
                        if a.show:
                            print("  ", *first[:240])
                            print("   seen:", {f: n for f, n in enumerate(count) if n})
            finally:
                c._call(LOOP, WRITE, [0])
                c._call(FILL, WRITE, [255, 0])


if __name__ == "__main__":
    main()
