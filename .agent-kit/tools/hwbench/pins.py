"""Which pin of the processor follows a jack? Prints every pin that changes while someone plugs and unplugs (bench build).

usage: python pins.py [--seconds 60]
Knobs, buttons and the expression pedal change pins too: leave them alone, or press them once to learn theirs. Pins that never
rest (the encoders, buses) are listed at the end.
"""
import argparse
import struct
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hwtest import client  # noqa: E402
from gp100mods.editor.protocol import READ  # noqa: E402

PINS = 0x4F47007C
PORTS = (1, 2, 3, 5)
RESTLESS = 40           # changes after which a pin is not printed any more


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, default=60)
    a = ap.parse_args()
    midi, make = client()
    with midi:
        c = make()
        read = lambda: struct.unpack("<8I", bytes(c._call(PINS, READ))[:32])
        last, changes, start = read(), Counter(), time.monotonic()
        print("levels:", " ".join(f"GPIO{p}={v:08x}" for p, v in zip(PORTS, last)),
              " outputs:", " ".join(f"GPIO{p}={v:08x}" for p, v in zip(PORTS, last[4:])), flush=True)
        while time.monotonic() - start < a.seconds:
            now = read()
            for i, port in enumerate(PORTS):
                for bit in range(32):
                    if (now[i] ^ last[i]) >> bit & 1:
                        changes[port, bit] += 1
                        if changes[port, bit] <= RESTLESS:
                            print(f"{time.monotonic() - start:6.2f} s  GPIO{port}_IO{bit:02d} -> {now[i] >> bit & 1}", flush=True)
            last = now
            time.sleep(.02)
    for (port, bit), n in sorted(changes.items()):
        print(f"GPIO{port}_IO{bit:02d}: {n} changes")


if __name__ == "__main__":
    main()
