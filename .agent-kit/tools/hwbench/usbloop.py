"""Time the way from the computer through the pedal and back, over USB (bench build: hwtest.py installs it).

usage: python usbloop.py [--dry] [--period 64,128] [--periods 2] [--seconds 20] [--repeat 3] | [--dry] --cycles 60
Prints for every run what an audio program sees (frames between writing a burst and reading it back, without the
program's own buffer), the fill of the pedal's two USB buffers during the run, packets lost on the way, and how often
a buffer ran dry and restarted ([recording, playback]; the last sample usually has a few from the stream's end).
"exact" counts bursts that came back bit for bit but for the level. --cycles opens and closes the streams in every
combination and format instead. --dry times the way of the dry guitar (both recording sides on Dry), which leaves before
the effects run; without it, the way of a recording with effects.
"""
import argparse
import json
import random
import re
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hwtest import client  # noqa: E402
from gp100mods.editor.protocol import READ, WRITE  # noqa: E402

LOOP = 0x4F47007A


def card() -> str:
    listing = Path("/proc/asound/cards").read_text()
    return re.search(r"^ *(\d+) \[[^\]]*\]: USB-Audio - OpenGP100", listing, re.M)[1]


def cycles(c, count):
    """Open and close recording, playback or both, in both formats: every stream must run at full pace."""
    read = lambda: struct.unpack("<8I", bytes(c._call(LOOP, READ))[:32])
    random.seed(3)
    bad = dry = 0
    for i in range(count):
        kinds = random.choice((("arecord",), ("aplay",), ("arecord", "aplay"), ("aplay", "arecord")))
        fmt = random.choice(("S16_LE", "S32_LE"))
        before, runs = read(), []
        for kind in kinds:
            runs.append(subprocess.Popen([kind, "-q", "-D", f"hw:{card()}", "-f", fmt, "-r", "44100", "-c", "2", "-d", "1",
                                          "/dev/null" if kind == "arecord" else "/dev/zero"], stderr=subprocess.PIPE, text=True))
            time.sleep(random.random() * .1)
        time.sleep(.3)
        a, start = read(), time.monotonic()
        time.sleep(.3)
        b, seconds = read(), time.monotonic() - start
        said = [run.communicate()[1].strip() for run in runs]
        pace = [round((b[k] - a[k]) / seconds) for k in (2, 3)]
        want = [8000 * ("arecord" in kinds), 8000 * ("aplay" in kinds)]
        dry += b[6] - a[6] + b[7] - a[7]
        if any(said) or any(abs(p - w) > 80 for p, w in zip(pace, want)) or b[4] != before[4]:
            bad += 1
            print(i, kinds, fmt, "packets per second", pace, "errors", b[4] - before[4], said)
    print(f"{count} cycles, {bad} bad, {dry} restarts while streaming")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", default="64,128,256")
    ap.add_argument("--periods", type=int, default=2)
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--cycles", type=int, default=0)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        tool = Path(tmp) / "usbloop"
        subprocess.run(["gcc", "-O2", "-o", tool, Path(__file__).with_name("usbloop.c"), "-l:libasound.so.2"], check=True)
        midi, make = client()
        with midi:
            c = make()
            c._call(LOOP, WRITE, [2 if a.dry else 1])
            try:
                if a.cycles:
                    return cycles(c, a.cycles)
                for period in (int(x) for x in a.period.split(",")):
                    for _ in range(a.repeat):
                        run = subprocess.Popen([tool, f"hw:{card()}", str(period), str(a.periods), str(a.seconds)],
                                               stdout=subprocess.PIPE, text=True)
                        time.sleep(1.5)
                        first = last = None
                        capture, playback = [], []
                        while run.poll() is None:
                            v = struct.unpack("<8I", bytes(c._call(LOOP, READ))[:32])
                            if run.poll() is None:
                                capture.append(v[0]); playback.append(v[1])
                                first, last = first or (v, time.monotonic()), (v, time.monotonic())
                            time.sleep(0.037)
                        row = json.loads(run.stdout.read() or "{}")
                        q = lambda x: [min(x), round(statistics.mean(x)), max(x)] if x else None
                        row.update(ring_in=q(capture), ring_out=q(playback))
                        if last and last[1] > first[1]:
                            change = [b - a for a, b in zip(first[0], last[0])]
                            per_second = [round(x / (last[1] - first[1])) for x in change[2:4]]
                            row.update(packets_per_second=per_second, errors=change[4], restarts=change[6:8],
                                       short_packets=(last[0][5] & 0xffffff) - (first[0][5] & 0xffffff), target=last[0][5] >> 24)
                        print(json.dumps(row), flush=True)
                        time.sleep(.5)
            finally:
                c._call(LOOP, WRITE, [0])


if __name__ == "__main__":
    main()
