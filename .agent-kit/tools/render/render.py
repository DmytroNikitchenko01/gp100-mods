"""Build the effects of a git ref (or the working tree) for this PC and run a WAV file through one of them.

  python render.py build NAME --ref REF | --worktree     # -> $GP100_DEPS/render/NAME/render
  python render.py run NAME FAMILY ALGORITHM IN.wav OUT.wav [index=value ...] [@SECONDS index=value ...]

The PC build uses the host compiler, so the sound matches the pedal closely but not bit for bit (use emubench for that).
No toolchain, SDK or V2.1 file needed.
"""
import argparse
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import DEPS, sh, stage_sources  # noqa: E402

HERE = Path(__file__).resolve().parent
OUT = DEPS / "render"


def build(name: str, ref: str | None) -> Path:
    work = OUT / name
    work.mkdir(parents=True, exist_ok=True)
    log = work / "build.log"
    log.write_text("")
    t0 = time.time()
    tree, label = stage_sources(ref, work)
    cm = work / "host-build"
    if not (cm / "CMakeCache.txt").is_file():
        sh(["cmake", "-S", tree, "-B", cm, "-DBUILD_TESTING=OFF", "-DCMAKE_BUILD_TYPE=Release", "-DGP100_EFFECT_PROFILE="],
           log)
    sh(["cmake", "--build", cm, "--target", "gp100_core", "--parallel"], log)
    exe = work / "render"
    sh(["cc", "-O2", "-std=gnu11", f"-I{tree}", f"-I{cm / 'generated'}", HERE / "render.c", cm / "libgp100_core.a",
        "-lm", "-o", exe], log)
    (work / "source.txt").write_text(label + "\n")
    print(f"{label}: {exe} ({time.time() - t0:.0f} s)")
    return exe


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "run":
        exe = OUT / sys.argv[2] / "render"
        if not exe.is_file():
            sys.exit(f"{exe} missing: run 'render.py build {sys.argv[2]} ...' first")
        sys.exit(subprocess.run([str(exe), *sys.argv[3:]]).returncode)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["build"])
    ap.add_argument("name")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--ref")
    src.add_argument("--worktree", action="store_true")
    a = ap.parse_args()
    build(a.name, None if a.worktree else a.ref)


if __name__ == "__main__":
    main()
