"""Run one of our own effects (audio/effects/extra/NAME.c) on this PC, from Python, without building anything else.

  from extra import Effect
  fx = Effect("harmonic_trem")                  # compiles the file, checks its descriptor
  out = fx.run(audio, Rate=4, Depth=100)        # audio: float array (n,) or (n, 2) at 44.1 kHz; knobs by name, others default
  out = fx.run(audio, at={44100: dict(Rate=8)}) # turn knobs at a sample; on={22050: False}: the footswitch

  python extra.py NAME                          # the descriptor's checks, silence, noise, every knob at its ends, speed

Knob values are in the knob's own units, as process() gets them. The host compiler rounds a little differently from the pedal's:
use emubench for bit-exact questions and for the load.
"""
import ctypes
import hashlib
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import DEPS, REPO  # noqa: E402

SOURCES = REPO / "firmware" / "opengp100" / "sources"
FOLDER = SOURCES / "audio" / "effects" / "extra"
OUT = DEPS / "render" / "extra"
UNITS = ("number", "signed", "hz", "ms", "db", "list")
HAS_LINES, ALWAYS_RUNS = 1, 2


class Knob(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("minimum", ctypes.c_float), ("maximum", ctypes.c_float),
                ("default", ctypes.c_float), ("step", ctypes.c_float), ("unit", ctypes.c_uint8), ("sync", ctypes.c_uint8),
                ("labels", ctypes.POINTER(ctypes.c_char_p))]


RESET = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.POINTER(ctypes.c_float))
PROCESS = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float),
                           ctypes.c_size_t, ctypes.c_bool)


class Descriptor(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint32), ("name", ctypes.c_char_p), ("short_name", ctypes.c_char_p), ("shelf", ctypes.c_uint8),
                ("flags", ctypes.c_uint8), ("cost", ctypes.c_uint8), ("parameter_count", ctypes.c_uint8),
                ("parameters", ctypes.POINTER(Knob)), ("state_bytes", ctypes.c_size_t), ("color", ctypes.c_uint16),
                ("glyph", ctypes.c_uint16 * 9), ("reset", RESET), ("process", PROCESS)]


def compiler() -> list[str]:
    zig = DEPS / "tools" / "Scripts" / "python-zig.exe"
    return [str(zig), "cc", "-target", "x86_64-windows-gnu"] if os.name == "nt" and zig.exists() else ["cc", "-fPIC"]


def helpers(source: Path) -> list[Path]:
    """The .c files beside the headers this file includes, in audio/dsp and in this folder."""
    found, todo = [], [source]
    while todo:
        for name in re.findall(r'#include "(audio/(?:dsp|effects/extra)/[\w/]+)\.h"', todo.pop().read_text(encoding="utf-8")):
            path = SOURCES / f"{name}.c"
            header = SOURCES / f"{name}.h"
            if path.stem in ("extra_effects", "extra_run"):
                continue
            for p in (path, header):
                if p.is_file() and p not in found:
                    found.append(p)
                    todo.append(p)
    return [p for p in found if p.suffix == ".c"]


class Effect:
    def __init__(self, name: str):
        source = FOLDER / f"{name}.c"
        OUT.mkdir(parents=True, exist_ok=True)
        files = [source, *helpers(source)]
        stamp = hashlib.sha1(b"".join(p.read_bytes() for p in [*files, *FOLDER.glob("*.h")])).hexdigest()[:10]
        library = OUT / f"{name}-{stamp}.dll"
        if not library.exists():
            subprocess.run([*compiler(), "-shared", "-O2", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-fno-math-errno",
                            f"-I{SOURCES}", *map(str, files), "-lm", "-o", str(library)], check=True)
        self.name = name
        self.lib = ctypes.CDLL(str(library))
        self.d = Descriptor.in_dll(self.lib, f"gp100_extra_{name}")
        self.knobs = [self.d.parameters[i] for i in range(self.d.parameter_count)]
        self.names = [k.name.decode() for k in self.knobs]

    def values(self, **knobs):
        out = [k.default for k in self.knobs]
        for name, value in knobs.items():
            out[self.names.index(name.replace("_", " ") if name not in self.names else name)] = value
        return out

    def run(self, audio, at=None, on=None, trail=False, **knobs):
        """The block as the pedal calls it, 64 samples at a time. `trail`: feed silence while off and add (as "Trail" does)."""
        audio = np.asarray(audio, np.float32)
        x = np.repeat(audio[:, None], 2, 1) if audio.ndim == 1 else audio
        x = np.ascontiguousarray(x.copy())
        n = len(x)
        raw = ctypes.create_string_buffer(self.d.state_bytes + 64)
        state = (ctypes.addressof(raw) + 63) & ~63
        now = self.values(**knobs)
        array = (ctypes.c_float * 10)(*now)
        self.d.reset(state, array)
        enabled = True
        for i in range(0, n, 64):
            for when, change in (at or {}).items():
                if i <= when < i + 64:
                    now = [change.get(k, v) for k, v in zip(self.names, now)]
                    array[:len(now)] = now
            for when, value in (on or {}).items():
                if i <= when < i + 64:
                    enabled = value
            count = min(64, n - i)
            block = x[i:i + count]
            if enabled or self.d.flags & ALWAYS_RUNS:
                self.d.process(state, array, block.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), count, enabled)
            elif trail:
                wet = np.zeros_like(block)
                self.d.process(state, array, wet.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), count, True)
                block += wet
        return x


def check(name: str) -> list[str]:
    fx, bad = Effect(name), []
    d = fx.d

    def need(ok, text):
        if not ok:
            bad.append(text)

    need(d.id >> 8 == 0x4F4702, f"id {d.id:08x}")
    need(len(d.name) <= 23 and len(d.short_name) <= 5, "name too long")
    need(1 <= d.parameter_count <= 10, "1 to 10 knobs")
    for k in fx.knobs:
        need(len(k.name) <= 7, f"{k.name}: more than 7 letters")
        need(k.minimum <= k.default <= k.maximum, f"{k.name}: default outside the range")
        need(not k.sync or fx.names[k.sync - 1] == "Sync", f"{k.name}: sync does not name the Sync switch")
        if k.unit == 5 and k.labels:
            need(all(k.labels[i] for i in range(int(k.maximum) + 1)), f"{k.name}: labels missing")
    need(any(d.glyph), "no glyph")
    need(all(g < 0x8000 for g in d.glyph), "glyph wider than 15")
    rng = np.random.default_rng(1)
    t = np.arange(44100) / 44100
    pluck = sum(np.sin(2 * np.pi * 110 * h * t) / h for h in range(1, 8)) * np.exp(-3 * t) * 0.3
    noise = rng.normal(0, 0.1, 22050)
    tests = {"silence": np.zeros(22050), "pluck": pluck, "noise": noise, "loud": np.sign(np.sin(2 * np.pi * 82 * t)) * 0.99}
    settings = [("defaults", {})] + [(f"{k}={v:g}", {k: v}) for k, knob in zip(fx.names, fx.knobs)
                                     for v in (knob.minimum, knob.maximum)]
    settings += [("all min", {k: q.minimum for k, q in zip(fx.names, fx.knobs)}),
                 ("all max", {k: q.maximum for k, q in zip(fx.names, fx.knobs)})]
    for label, knobs in settings:
        for sound, audio in tests.items():
            out = fx.run(audio, **knobs)
            need(np.isfinite(out).all(), f"{label}, {sound}: not finite")
            peak = float(np.abs(out).max())
            need(peak < 24, f"{label}, {sound}: peak {peak:.1f}")
            if sound == "silence":
                need(peak < 1e-3, f"{label}: makes {peak:.4f} out of silence")
            if label == "defaults" and sound == "pluck":
                rms = 20 * np.log10(np.sqrt(np.mean(out ** 2)) / np.sqrt(np.mean(audio ** 2)) + 1e-9)
                print(f"  level at the defaults: {rms:+.1f} dB (pluck), peak {peak:.2f}")
    start = time.perf_counter()
    fx.run(np.resize(pluck, 44100 * 5))
    print(f"  {d.name.decode()}: {len(fx.knobs)} knobs, state {d.state_bytes} bytes, "
          f"{(time.perf_counter() - start) / 5 * 100:.2f} % of this PC")
    return bad


if __name__ == "__main__":
    failed = False
    for effect in sys.argv[1:]:
        print(effect)
        for line in check(effect):
            failed = True
            print("  BAD", line)
    sys.exit(failed)
