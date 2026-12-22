"""How often a transfer to the pedal's panel fails (bench build).

usage: python panelstress.py [--messages 50]
Prints the counters since boot, then the same windows set without and with the wait for the last byte (what-works.md 2.8).
"""
import argparse
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hwtest import client  # noqa: E402
from gp100mods.editor.protocol import READ, WRITE  # noqa: E402

PANEL = 0x4F47007E
MODES = ((1, "without the wait"), (2, "with the wait"), (3, "with the wait, and pixels"))


def show(what, v):
    print(f"{what}: byte transfers {v[0]}, refused {v[2]}, ended too early {v[6]}; pixel transfers {v[1]}, failed {v[3]}"
          + (f"; the first: status {v[4]}, transfer {v[5]}; busy for up to {v[7]} cycles more" if v[2] + v[3] else ""), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--messages", type=int, default=50, help="20,000 byte transfers each")
    a = ap.parse_args()
    midi, make = client()
    with midi:
        c = make()
        read = lambda: struct.unpack("<8I", bytes(c._call(PANEL, READ))[:32])
        show("since boot", read())
        for mode, what in MODES:
            c._call(PANEL, WRITE, [255])
            for _ in range(a.messages):
                c._call(PANEL, WRITE, [mode])
                time.sleep(.05)
            c._call(PANEL, WRITE, [0])
            show(what, read())


if __name__ == "__main__":
    main()
