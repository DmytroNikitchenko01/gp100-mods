"""Paths and build steps shared by the bench tools.

The repository is the checkout this kit sits in (`<repo>/.agent-kit`). Everything big or not ours lives outside it, in
GP100_DEPS (default: `gp100-deps` next to the repository):

  gcc-arm-none-eabi-10.3-2021.10/   Arm GNU toolchain (GP100_TOOLCHAIN = prefix, e.g. .../bin/arm-none-eabi-)
  deps/mcux-sdk, deps/mcux-sdk-middleware-usb   NXP SDK 2.11.0 (GP100_SDK, GP100_USB; `opengp100-build --fetch-deps`)
  valeton/GP-100-Firmware-V2.1.bin  the official update (GP100_STOCK_FW; never committed)
  emu/, hw/                         results and build trees of emubench and hwbench
"""
from __future__ import annotations

import filecmp
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

if os.name == "nt":                                  # cmake and ninja of the bench folder; Python prints UTF-8
    _deps = Path(os.environ.get("GP100_DEPS") or Path(__file__).resolve().parents[3] / "gp100-deps")
    os.environ["PATH"] = f"{_deps / 'tools' / 'Scripts'};{_deps / 'gcc-arm-none-eabi-10.3-2021.10' / 'bin'};{os.environ['PATH']}"
    os.environ.setdefault("CMAKE_GENERATOR", "Ninja")
    os.environ.setdefault("PYTHONUTF8", "1")

KIT = Path(__file__).resolve().parents[1]
REPO = Path(os.environ.get("GP100_REPO") or KIT.parent).resolve()
DEPS = Path(os.environ.get("GP100_DEPS") or REPO.parent / "gp100-deps").resolve()


def is_own_effect(family: int, index: int) -> bool:
    """A slot for an effect of the player's own (effect builder): Modulation 13 to 28. No bench runs it."""
    return family == 6 and 13 <= index <= 28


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
    gcc = Path(TOOLCHAIN + ("gcc.exe" if os.name == "nt" else "gcc"))
    missing = [f"{name}: {p}" for name, p in (("toolchain", gcc), ("NXP SDK", SDK), ("NXP USB", USB),
                                                ("official V2.1", STOCK)) if not Path(p).exists()]
    if missing:
        sys.exit("missing (set GP100_DEPS or the variable in tools/common.py):\n  " + "\n  ".join(missing))


def sync(src: Path, dest: Path, keep=()):
    """Make `dest` a copy of `src`, writing only files whose content differs: the others keep their time, so CMake rebuilds
    only what changed. `keep`: folders of `dest` (relative, with /) that stay as they are."""
    def kept(name: str) -> bool:
        return name.startswith("build") and "/" not in name or any(name == k or name.startswith(k + "/") for k in keep)

    wanted = set()
    for path in src.rglob("*"):
        name = path.relative_to(src).as_posix()
        if path.is_dir() or kept(name.split("/")[0]) or kept(name) or "__pycache__" in name:
            continue
        wanted.add(name)
        to = dest / name
        if not to.is_file() or not filecmp.cmp(path, to, shallow=False):
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, to)
    for path in list(dest.rglob("*")):
        name = path.relative_to(dest).as_posix()
        if path.is_file() and name not in wanted and not kept(name.split("/")[0]) and not kept(name):
            path.unlink()


def stage_sources(ref: str | None, work: Path) -> tuple[Path, str]:
    """Bring OpenGP100's sources (a git ref, or the working tree when ref is None) into work/tree/sources, touching only
    files whose content changed, so CMake rebuilds only what differs. Returns (tree, label)."""
    stage = work / "stage"
    shutil.rmtree(stage, ignore_errors=True)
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
    # Placeholder audio is kept between runs.
    sync(src, tree, ("assets/rhythm", "assets/cabinets"))
    for sub in ("assets/rhythm", "assets/cabinets"):
        if (src / sub).is_dir():
            shutil.copytree(src / sub, tree / sub, dirs_exist_ok=True)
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
    sh(["cmake", "-S", tree, "-B", build, f"-DCMAKE_TOOLCHAIN_FILE={(tree / 'cmake' / 'arm-none-eabi.cmake').as_posix()}",
        f"-DTOOLCHAIN={'arm-none-eabi-' if os.name == 'nt' else TOOLCHAIN}", "-DCMAKE_BUILD_TYPE=RelWithDebInfo", f"-DMCUX_SDK_ROOT={SDK.as_posix()}",
        f"-DMCUX_USB_ROOT={USB.as_posix()}", "-DGP100_AUTOSTART_AUDIO=ON", "-DGP100_AUTOSTART_TUNER_CAPTURE=ON",
        f"-DGP100_STOCK_UPDATE_TEMPLATE={template.as_posix()}"], log)
