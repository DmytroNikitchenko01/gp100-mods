#!/usr/bin/env python3
"""Effects whose code pushes itself out of the I-cache, found in the finished build.

  python3 .agent-kit/tools/icache.py BUILD_DIR [NAME ...]      # BUILD_DIR has gp100_stock_slot.elf

The effects run from the SDRAM through an I-cache of 32 KB in 2 ways: code 16 KB apart shares a place, and only two such lines fit. When the
functions that run for every sample need three, they are fetched again and again, and the effect takes up to twice the time. The emulator does
not see it, and it changes with every build, because the addresses do. Listed: every *_process function with all it calls (a static view: also
code that rarely runs counts), and how many cache lines too many it has. Worth a measurement with hwtest.py from about 10 on."""
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DEPS  # noqa: E402

TOOL = str(DEPS / "gcc-arm-none-eabi-10.3-2021.10" / "bin" / "arm-none-eabi-")
SETS, LINE, WAYS = 512, 32, 2


def run(tool, *args):
    return subprocess.run([TOOL + tool, *map(str, args)], capture_output=True, text=True, check=True).stdout


def load(elf):
    """-> {function: (address, size)}, {function: the functions it calls}"""
    where = {p[3]: (int(p[0], 16), int(p[1], 16)) for p in (x.split() for x in run("nm", "-S", elf).splitlines()) if len(p) == 4 and p[2] in "tT"}
    calls, at = {}, None
    for line in run("objdump", "-d", "--no-show-raw-insn", elf).splitlines():
        head = re.match(r"[0-9a-f]+ <(.+)>:$", line)
        if head:
            at = calls.setdefault(head[1], set())
        elif at is not None and (to := re.search(r"\tb(?:l|lx|\.w|\.n)?\t[0-9a-f]+ <([^+>]+)>", line)):
            at.add(re.sub(r"^__(.*)_veneer$", r"\1", to[1]))
    return where, calls


def crowded(root, where, calls):
    """-> lines that do not fit, functions from the SDRAM"""
    seen, todo = set(), [root]
    while todo:
        f = todo.pop()
        if f not in seen and f in where:
            seen.add(f)
            todo += calls.get(f, ())
    places = [0] * SETS
    code = sorted(f for f in seen if where[f][0] >> 28 == 8)
    for start, size in (where[f] for f in code):
        for line in range(start // LINE, (start + size - 1) // LINE + 1):
            places[line % SETS] += 1
    return sum(max(0, n - WAYS) for n in places), code


def main():
    where, calls = load(Path(sys.argv[1]) / "gp100_stock_slot.elf")
    roots = [f for f in where if f.endswith("_process") and where[f][0] >> 28 == 8 and (not sys.argv[2:] or any(n in f for n in sys.argv[2:]))]
    rows = sorted(((*crowded(f, where, calls), f) for f in roots), reverse=True)
    for lines, code, f in rows:
        if lines or sys.argv[2:]:
            print(f"{lines:4d}  {f}: " + ", ".join(f"{g} {where[g][0]:08x}+{where[g][1]}" for g in code))
    print(f"{sum(r[0] > 0 for r in rows)} of {len(rows)} functions have cache lines too many")


if __name__ == "__main__":
    main()
