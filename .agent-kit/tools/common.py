"""Paths and build steps shared by the bench tools.

The repository is the checkout this kit sits in (`<repo>/.agent-kit`). Everything big or not ours lives outside it, in
GP100_DEPS (default: `gp100-deps` next to the repository):

  gcc-arm-none-eabi-10.3-2021.10/   Arm GNU toolchain (GP100_TOOLCHAIN = prefix, e.g. .../bin/arm-none-eabi-)
  deps/mcux-sdk, deps/mcux-sdk-middleware-usb   NXP SDK 2.11.0 (GP100_SDK, GP100_USB; `opengp100-build --fetch-deps`)
  valeton/GP-100-Firmware-V2.1.bin  the official update (GP100_STOCK_FW; never committed)
  emu/, hw/                         results and build trees of emubench and hwbench
"""
from __future__ import annotations

import os
import subprocess
import sys
import tarfile
from pathlib import Path

KIT = Path(__file__).resolve().parents[1]
REPO = Path(os.environ.get("GP100_REPO") or KIT.parent).resolve()
DEPS = Path(os.environ.get("GP100_DEPS") or REPO.parent / "gp100-deps").resolve()


def is_own_effect(family: int, index: int) -> bool:
    """A slot for an effect of the player's own (effect builder): Modulation from 13 on. No bench runs it."""
    return family == 6 and index >= 13


def _first(env: str, *candidates: Path) -> Path:
    if os.environ.get(env):
        return Path(os.environ[env])
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


TOOLCHAIN = os.environ.get("GP100_TOOLCHAIN") or str(DEPS / "gcc-arm-none-eabi-10.3-2021.10" / "bin" / "arm-none-eabi-")
SDK = _first("GP100_SDK", DEPS / "deps" / "mcux-sdk", DEPS / "build-base" / "deps" / "mcux-sdk")
USB = _first("GP100_USB", DEPS / "deps" / "mcux-sdk-middleware-usb", DEPS / "build-base" / "deps" / "mcux-sdk-middleware-usb")
STOCK = _first("GP100_STOCK_FW", DEPS / "valeton" / "GP-100-Firmware-V2.1.bin", REPO / "GP-100 Firmware V2.1.bin")


def sh(cmd, log: Path | None = None, **kw):
    """Run a command; with `log`, append its output there and show the last lines if it fails."""
    if log is None:
        return subprocess.run([str(c) for c in cmd], check=True, **kw)
    with open(log, "a") as f:
        r = subprocess.run([str(c) for c in cmd], stdout=f, stderr=subprocess.STDOUT, **kw)
    if r.returncode:
        tail = Path(log).read_text().splitlines()[-25:]
        sys.exit(f"failed: {' '.join(map(str, cmd))}\n" + "\n".join(tail))


def git(*args) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True).stdout.strip()


def check_deps():
    missing = [f"{name}: {p}" for name, p in (("toolchain", Path(TOOLCHAIN + "gcc")), ("NXP SDK", SDK), ("NXP USB", USB),
                                                ("official V2.1", STOCK)) if not Path(p).exists()]
    if missing:
        sys.exit("missing (set GP100_DEPS or the variable in tools/common.py):\n  " + "\n  ".join(missing))


def stage_sources(ref: str | None, work: Path) -> tuple[Path, str]:
    """Bring OpenGP100's sources (a git ref, or the working tree when ref is None) into work/tree/sources, touching only
    files whose content changed, so CMake rebuilds only what differs. Returns (tree, label)."""
    stage = work / "stage"
    sh(["rm", "-rf", stage])
    stage.mkdir(parents=True)
    if ref is None:
        src = REPO / "firmware" / "opengp100" / "sources"
        rev = git("rev-parse", "--short", "HEAD")
        dirty = git("status", "--porcelain", "--", "firmware/opengp100/sources")
        label = f"worktree@{rev}" + ("+dirty" if dirty else "")
    else:
        rev = git("rev-parse", "--short", ref)
        tar = stage / "src.tar"
        sh(["git", "-C", REPO, "archive", "-o", tar, ref, "firmware/opengp100/sources"])
        with tarfile.open(tar) as t:
            t.extractall(stage, filter="data")
        src = stage / "firmware" / "opengp100" / "sources"
        label = f"{ref}@{rev}"
    tree = work / "tree" / "sources"
    tree.mkdir(parents=True, exist_ok=True)
    # -r -c without -t: unchanged files keep their timestamps, changed ones get a new one (a git archive's files all carry
    # the commit time, so copying times would hide edits from make). Placeholder audio is kept between runs.
    sh(["rsync", "-r", "-c", "--delete", "--exclude", "/build*/", "--exclude", "assets/rhythm/", "--exclude",
        "assets/cabinets/", f"{src}/", f"{tree}/"])
    for sub in ("assets/rhythm", "assets/cabinets"):
        if (src / sub).is_dir():
            sh(["rsync", "-r", "-c", f"{src / sub}/", f"{tree / sub}/"])
    sys.path.insert(0, str(REPO / "src"))
    from gp100mods.opengp100.build import ensure_placeholder_assets
    ensure_placeholder_assets(tree)
    return tree, label


def configure(tree: Path, build: Path, log: Path, template: Path):
    """Configure the firmware build once (the same options as `opengp100-build`)."""
    if (build / "CMakeCache.txt").is_file():
        return
    template.parent.mkdir(parents=True, exist_ok=True)
    template.write_bytes(STOCK.read_bytes())
    sh(["cmake", "-S", tree, "-B", build, f"-DCMAKE_TOOLCHAIN_FILE={tree / 'cmake' / 'arm-none-eabi.cmake'}",
        f"-DTOOLCHAIN={TOOLCHAIN}", "-DCMAKE_BUILD_TYPE=RelWithDebInfo", f"-DMCUX_SDK_ROOT={SDK}",
        f"-DMCUX_USB_ROOT={USB}", "-DGP100_AUTOSTART_AUDIO=ON", "-DGP100_AUTOSTART_TUNER_CAPTURE=ON",
        f"-DGP100_STOCK_UPDATE_TEMPLATE={template}"], log)
