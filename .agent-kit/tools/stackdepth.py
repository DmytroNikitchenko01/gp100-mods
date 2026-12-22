#!/usr/bin/env python3
"""The deepest stack use of a firmware build, from the .elf: frame sizes (push, sub sp) added up along the direct calls.

  .venv/bin/python .agent-kit/tools/stackdepth.py <build>/gp100_stock_slot.elf [<older build>.elf]

Compare `main` plus the audio interrupt (GP100_AudioBindingProcess and the effect it calls) with STACK_SIZE in
linker/gp100_flexspi.ld. Nothing else warns: a stack that overflows overwrites the data below it in DTCM. Calls through
function pointers are not followed but listed on their own. Run it after a larger array in a struct that lives on the stack (patches, slots, presets).
"""
import re
import subprocess
import sys

from common import TOOLCHAIN

sys.setrecursionlimit(10000)


def registers(text):
    """Bytes that a push of this register list takes."""
    total = 0
    for name in text.split(","):
        kind, first, last = re.match(r"\s*([a-z]+)(\d*)(?:-[a-z]+(\d+))?", name).groups()
        total += (int(last) - int(first) + 1 if last else 1) * (8 if kind == "d" else 4)
    return total


def load(elf):
    text = subprocess.run([TOOLCHAIN + "objdump", "-d", "--no-show-raw-insn", elf], capture_output=True, text=True, check=True).stdout
    frame, calls, name = {}, {}, None
    for line in text.splitlines():
        start = re.match(r"^[0-9a-f]+ <(.+)>:$", line)
        if start:
            name = start[1]
            frame.setdefault(name, 0)
            calls.setdefault(name, set())
            continue
        fields = line.split("\t")
        if name is None or len(fields) < 2:
            continue
        op, args = fields[1].strip(), fields[2] if len(fields) > 2 else ""
        if op.startswith(("push", "vpush")) or op.startswith("stmdb") and args.startswith("sp!"):
            frame[name] += registers(re.search(r"\{(.*)\}", args)[1])
        elif op.startswith("sub") and re.match(r"sp, (sp, )?#\d+", args):
            frame[name] += int(re.search(r"#(\d+)", args)[1])
        elif op.startswith("b"):
            target = re.search(r"<([^+>]+)>", args)
            if target and target[1] != name:
                calls[name].add(re.sub(r"^__(.+)_veneer$", r"\1", target[1]))
    return frame, calls


def deepest(frame, calls, root):
    done = {}

    def go(name, path):
        if name in path or name not in frame:
            return 0, ()
        if name not in done:
            size, below = max((go(c, path | {name}) for c in calls[name]), default=(0, ()))
            done[name] = frame[name] + size, ((name, frame[name]),) + below
        return done[name]
    return go(root, frozenset())


for elf in sys.argv[1:]:
    frame, calls = load(elf)
    print(elf)
    size, path = deepest(frame, calls, "main")
    print(f"  main {size} bytes: " + " > ".join(f"{name} {n}" for name, n in path if n >= 200))
    called = {c for names in calls.values() for c in names}
    print("  interrupts and calls through pointers, which come on top of the caller:")
    for size, name in sorted(((deepest(frame, calls, f)[0], f) for f in frame if f not in called and f != "main"), reverse=True)[:12]:
        print(f"    {name} {size}")
