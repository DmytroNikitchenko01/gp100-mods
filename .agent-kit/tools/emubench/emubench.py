"""Run every effect algorithm of a git ref (or the working tree) in an emulator: output hash and instructions per run.
No pedal needed. Results: $GP100_DEPS/emu/NAME.json.

  python emubench.py main --ref main
  python emubench.py wip --worktree --vs main     # bit-exact? cheaper? (compare.py; exit 1 if any output differs)
  python emubench.py wip --worktree --cabinets    # the cabinets, which the others leave out: hash and instructions of one block

The core library (gp100_core) is built with the firmware's own toolchain and flags, linked with driver.c and run in
Unicorn by run.py: 12 blocks x 64 frames per algorithm, default knobs, random knob values at blocks 4 and 8, FNV-1a of the
output. The pedal's bench (hwbench) runs the same sequence, so its hashes must equal these.
run.py needs unicorn and pyelftools (profile.py capstone too): GP100_EMU_PYTHON, or a venv in $GP100_DEPS/emu/venv
(python3 -m venv $GP100_DEPS/emu/venv && $GP100_DEPS/emu/venv/bin/pip install unicorn capstone pyelftools).
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import DEPS, TOOLCHAIN, check_deps, configure, sh, stage_sources  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = DEPS / "emu"
FLAGS = ["-O3", "-mcpu=cortex-m7", "-mthumb", "-mfpu=fpv5-d16", "-mfloat-abi=hard", "-ffunction-sections",
         "-fdata-sections", "-fno-common", "-std=c11"]


def emu_python() -> str:
    for p in (os.environ.get("GP100_EMU_PYTHON"), OUT / "venv" / "bin" / "python", DEPS / "bench" / "venv" / "bin" / "python"):
        if p and Path(p).exists():
            return str(p)
    try:
        import elftools, unicorn  # noqa: F401
        return sys.executable
    except ImportError:
        sys.exit(__doc__.split("run.py needs", 1)[1].join(["run.py needs", ""]))


def link(tree: Path, build: Path, elf: Path, driver: Path = HERE / "driver.c", defines=()):
    cc = TOOLCHAIN + "gcc"
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        objs = []
        for src, extra in ((driver, list(defines)), (HERE / "startup.c", [])):
            o = d / (src.stem + ".o")
            sh([cc, *FLAGS, *extra, f"-I{tree}", f"-I{build / 'generated'}", "-c", src, "-o", o])
            objs.append(o)
        memmove = tree / "board" / "memmove.c"     # firmware-only replacement of newlib's memmove, when the tree has it
        if memmove.is_file():
            o = d / "memmove.o"
            sh([cc, *FLAGS, "-fno-tree-loop-distribute-patterns", f"-I{tree}", "-c", memmove, "-o", o])
            objs.append(o)
        sh([cc, "-mcpu=cortex-m7", "-mthumb", "-mfpu=fpv5-d16", "-mfloat-abi=hard", "-nostartfiles", "--specs=nano.specs",
            "--specs=nosys.specs", "-T", HERE / "bench.ld", "-Wl,--gc-sections", f"-Wl,-Map={elf}.map", "-o", elf, *objs,
            build / "libgp100_core.a", "-lm"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--ref", help="git ref to build (default: the name)")
    src.add_argument("--worktree", action="store_true", help="build the uncommitted working tree")
    ap.add_argument("--vs", help="compare with this earlier result name when done")
    ap.add_argument("--blocks", metavar="FAMILY:ALGORITHM",
                    help="instead: one algorithm for 200 blocks of a plucked tone, instructions of every block")
    ap.add_argument("--glide", action="store_true",
                    help="with --blocks: the pedal bench's signal and new random knobs every 8 blocks")
    ap.add_argument("--cabinets", action="store_true", help="instead: the cabinets with made-up impulses (cabinets.c)")
    a = ap.parse_args()
    if not a.worktree and not a.ref:
        a.ref = a.name
    check_deps()
    work = OUT / "builds" / a.name
    work.mkdir(parents=True, exist_ok=True)
    log = work / "build.log"
    log.write_text("")
    t0 = time.time()
    tree, label = stage_sources(None if a.worktree else a.ref, work)
    build = work / "cmake-build"
    configure(tree, build, log, work / "valeton-v2.1-template.bin")
    sh(["cmake", "--build", build, "--target", "gp100_core", "--parallel"], log)
    elf = work / "bench.elf"
    if a.blocks:
        fam, alg = a.blocks.split(":")
        elf = work / f"blocks-{fam}-{alg}{'-glide' if a.glide else ''}.elf"
        link(tree, build, elf, HERE / "blocks.c",
             (f"-DFAMILY={fam}", f"-DALGORITHM={alg}") + (("-DGLIDE=1", "-DBLOCKS=400u") if a.glide else ()))
        r = subprocess.run([emu_python(), "-I", HERE / "run.py", elf], check=True, capture_output=True, text=True)
        counts = [int(line.split("instr=")[1].split()[0]) for line in r.stdout.splitlines() if "instr=" in line]
        steady = sorted(counts[20:])
        print(f"{label} {a.blocks}: {len(counts)} blocks, instructions per block: median {steady[len(steady) // 2]}, "
              f"max {steady[-1]}, 90% {steady[int(0.9 * len(steady))]}; worst blocks: "
              f"{sorted(range(len(counts)), key=lambda i: -counts[i])[:6]}")
        return
    if a.cabinets:
        elf = work / "cabinets.elf"
        link(tree, build, elf, HERE / "cabinets.c")
        print(label)
        subprocess.run([emu_python(), "-I", HERE / "run.py", elf], check=True)
        return
    link(tree, build, elf)
    print(f"built {label} in {time.time() - t0:.0f} s; running the emulator (about a minute)")
    out = OUT / f"{a.name}.json"
    with open(work / "run.txt", "w") as f:
        subprocess.run([emu_python(), "-I", HERE / "run.py", elf, "--json", out], check=True, stdout=f)
    shutil.copyfile(out, work / "last.json")
    print(f"{out}")
    if a.vs:
        sys.exit(subprocess.run([sys.executable, HERE / "compare.py", OUT / f"{a.vs}.json", out]).returncode)


if __name__ == "__main__":
    main()
