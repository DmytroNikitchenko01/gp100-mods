"""Audition an effect recipe on the computer: the pedal's own engine (native/audition.c + firmware fx_builder.c) through ctypes, a
guitar riff (or your WAV), and a looping player. The native library is built from the firmware sources (`python -m gp100mods.fxbuilder.audition
build`); a packaged app ships the built library. Without it, or without `sounddevice`, auditioning is off and everything else works.

The engine runs at 44.1 kHz like the pedal, so the riff and WAV files are 44.1 kHz mono here."""
from __future__ import annotations

import ctypes
import os
import shutil
import struct
import subprocess
import sys
import threading
import wave
from pathlib import Path

import numpy as np

from gp100mods.listen import Bridge

from .compile import RecipeError, Said, compile_recipe, parse_blob

RATE = 44100
HERE = Path(__file__).resolve().parent
SOURCE = HERE / "native" / "audition.c"
LIBNAME = {"win32": "gp100fxb.dll", "darwin": "libgp100fxb.dylib"}.get(sys.platform, "libgp100fxb.so")
NEEDS = ("audio/effects/builder/fx_builder.c", "audio/effects/builder/fx_block_table.c", "audio/dsp/audio_biquad.c")


def firmware_sources() -> Path | None:
    """The firmware sources of a development checkout (src/gp100mods/fxbuilder -> repo root). None in the packaged app (its dist folder
    may sit inside a checkout, which must not count)."""
    if getattr(sys, "frozen", False):
        return None
    for up in HERE.parents:
        p = up / "firmware" / "opengp100" / "sources"
        if (p / NEEDS[0]).exists():
            return p
    return None


def build(out: Path | None = None, target: str | None = None) -> Path:
    """Compile the library next to this module (or `out`). target "windows" cross-builds with zig (pip install ziglang), like sim/build-windows.sh."""
    src = firmware_sources()
    if src is None:
        raise RuntimeError("the firmware sources are not here: use a development checkout to build the audition library")
    windows = target == "windows"
    dest = Path(out) if out else HERE / "native" / ("gp100fxb.dll" if windows else LIBNAME)
    if windows and not out and sys.platform == "win32":
        dest = HERE / "native" / LIBNAME
    if windows:
        cc = [sys.executable, "-m", "ziglang", "cc", "-target", "x86_64-windows-gnu"]
    elif target == "zig":                                 # zig as the compiler for this machine (a Windows PC without gcc)
        cc = [sys.executable, "-m", "ziglang", "cc"]
    else:
        cc = [shutil.which("cc") or shutil.which("gcc") or "cc"]
    shared = [] if windows or (target == "zig" and sys.platform == "win32") else ["-fPIC"]
    cmd = cc + ["-O2", "-shared", *shared, "-fvisibility=hidden", "-I", str(src), "-o", str(dest), str(SOURCE), *(str(src / n) for n in NEEDS), "-lm"]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return dest


_lib = None


def load_library():
    """The native library, or None when it is not built / cannot be built. Tries the package folder, then a build from a checkout."""
    global _lib
    if _lib is not None:
        return _lib
    path = HERE / "native" / LIBNAME
    src = firmware_sources()
    stale = src is not None and path.exists() and path.stat().st_mtime < max(p.stat().st_mtime for p in [SOURCE, *(src / n for n in NEEDS)] if p.exists())
    if not path.exists() or stale:                    # a development checkout rebuilds when the firmware sources changed
        try:
            path = build()
        except Exception:
            return None
    try:
        lib = ctypes.CDLL(str(path))
    except OSError:
        return None
    lib.fxa_new.restype = ctypes.c_void_p
    lib.fxa_free.argtypes = [ctypes.c_void_p]
    lib.fxa_load.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p]
    lib.fxa_load.restype = ctypes.c_int
    lib.fxa_set_control.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_float]
    lib.fxa_set_tempo.argtypes = [ctypes.c_void_p, ctypes.c_float]
    lib.fxa_set_enabled.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.fxa_set_amp.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_float]
    lib.fxa_process.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    _lib = lib
    return lib


def available() -> bool:
    return load_library() is not None


CHANGE = 512              # samples in which a changed effect takes over from the one before


class Engine:
    """One recipe on the pedal's engine. Thread-safe: the audio thread calls process(), the UI calls load() / set_control()."""

    def __init__(self):
        lib = load_library()
        if lib is None:
            raise RuntimeError(Said("the audition engine is not available"))
        self.lib, self.h, self.lock = lib, lib.fxa_new(), threading.Lock()
        self.controls = []
        self.old, self.faded, self.heard = None, 0, False              # the effect before this one, while it fades out; was anything played yet?
        self.tempo, self.enabled, self.amp = None, True, (False, 0.5)

    def close(self):
        with self.lock:
            for h in (self.h, self.old):
                if h:
                    self.lib.fxa_free(h)
            self.h = self.old = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def load(self, recipe_or_blob, controls=None):
        """Load a recipe (dict, as compile_recipe takes) or a blob; controls = knob values in their own units (None = defaults).
        Returns the knobs [{"name","min","max","default","unit"}]. Raises RecipeError if the recipe is invalid. While it plays the new effect
        fades in and the old one out."""
        blob = recipe_or_blob if isinstance(recipe_or_blob, (bytes, bytearray)) else compile_recipe(recipe_or_blob)
        rec = parse_blob(bytes(blob))
        arr = None
        if controls is not None:
            arr = (ctypes.c_float * 10)(*[float(v) for v in controls][:10])
        new = self.lib.fxa_new()
        st = self.lib.fxa_load(new, bytes(blob), len(blob), ctypes.cast(arr, ctypes.c_void_p) if arr is not None else None)
        if st == 0:
            if self.tempo is not None:
                self.lib.fxa_set_tempo(new, self.tempo)
            self.lib.fxa_set_enabled(new, int(self.enabled))
            self.lib.fxa_set_amp(new, int(self.amp[0]), self.amp[1])
            with self.lock:
                gone, self.old = (self.old, self.h) if self.heard else (self.h, None)
                self.h, self.faded = new, 0
        else:
            gone = new
        if gone:
            self.lib.fxa_free(gone)
        if st != 0:
            raise RecipeError("the engine refused the recipe (status {n})", n=st)
        self.controls = rec["controls"]
        return self.controls

    def set_control(self, index: int, value: float):
        self.lib.fxa_set_control(self.h, index, float(value))     # a float store: no reset, no lock needed

    def set_tempo(self, bpm: float):
        """The tempo of the synced blocks (the pedal uses its Global BPM). Survives load()."""
        self.tempo = float(bpm)
        self.lib.fxa_set_tempo(self.h, self.tempo)

    def set_enabled(self, on: bool):
        self.enabled = bool(on)
        self.lib.fxa_set_enabled(self.h, int(on))

    def set_amp(self, on: bool, drive: float = 0.5):
        self.amp = bool(on), float(drive)
        self.lib.fxa_set_amp(self.h, int(on), float(drive))

    def forget(self):
        """The sound has stopped: what is loaded next has nothing to fade over from."""
        with self.lock:
            gone, self.old, self.heard = self.old, None, False
        if gone:
            self.lib.fxa_free(gone)

    def process(self, mono: np.ndarray) -> np.ndarray:
        """mono float32 -> (n, 2) float32."""
        x = np.ascontiguousarray(mono, dtype=np.float32)
        out = np.empty((len(x), 2), dtype=np.float32)
        with self.lock:
            self.heard = True
            self.lib.fxa_process(self.h, x.ctypes.data, out.ctypes.data, len(x))
            if self.old:
                n = min(len(x), CHANGE - self.faded)
                before = np.empty((n, 2), dtype=np.float32)
                self.lib.fxa_process(self.old, x.ctypes.data, before.ctypes.data, n)
                new = ((self.faded + np.arange(n, dtype=np.float32)) / CHANGE)[:, None]
                out[:n] = before + (out[:n] - before) * new
                self.faded += n
                if self.faded >= CHANGE:
                    self.lib.fxa_free(self.old)
                    self.old = None
        return out


# ---------------------------------------------------------------- the riff (generated Karplus-Strong, used if the shipped riff.wav is missing)

def _pluck(freq: float, seconds: float, rng, decay=0.996, bright=0.5) -> np.ndarray:
    n = int(seconds * RATE)
    period = max(2, int(round(RATE / freq)))
    line = (rng.uniform(-1, 1, period) * 1.0).astype(np.float64)
    line = np.convolve(line, [bright, 1 - bright], "same") if bright < 0.5 else line
    out = np.empty(n)
    prev = line
    pos = 0
    while pos < n:
        take = min(period, n - pos)
        out[pos:pos + take] = prev[:take]
        nxt = decay * 0.5 * (prev + np.roll(prev, 1))
        prev = nxt
        pos += take
    return out


RIFF_BPM = 95.5           # the tempo synced blocks follow while the built-in riff plays: 16 beats per loop (a WAV file you pick gets 120)
GENERATED_RIFF_BPM = 112.0


def riff_path() -> Path:
    """The built-in riff: a recorded guitar riff (mono, 16 bit, 44.1 kHz) shipped with the app."""
    return Path(__file__).resolve().parent.parent / "data" / "riff.wav"


_builtin = None


def builtin_riff() -> np.ndarray:
    """The riff the effect builder plays by default: the recorded one, or the generated one if the file is missing."""
    global _builtin
    if _builtin is None:
        try:
            _builtin = load_wav(riff_path())
        except (OSError, ValueError):
            _builtin = default_riff()
    return _builtin


def default_riff(seconds: float = 8.0, bpm: float = GENERATED_RIFF_BPM, seed: int = 7) -> np.ndarray:
    """A simple rock riff: palm-muted-ish power chords and a few single notes. Mono float32 at 44.1 kHz, about `seconds` long."""
    rng = np.random.default_rng(seed)
    beat = 60.0 / bpm
    e2, a2, g2, d3 = 82.41, 110.0, 98.0, 146.83

    def chord(root, length):
        return sum(_pluck(f, length, rng, 0.997) * w for f, w in ((root, 1.0), (root * 1.4983, 0.9), (root * 2.0, 0.7)))

    # (start in beats, kind, root or freq, length in beats)
    score = [(0, "c", e2, 1.0), (1, "c", e2, 0.5), (1.5, "c", e2, 0.5), (2, "c", g2, 1.0), (3, "c", a2, 1.0),
             (4, "n", 329.63, 0.5), (4.5, "n", 392.0, 0.5), (5, "n", 440.0, 1.0), (6, "n", 392.0, 0.5), (6.5, "n", 329.63, 0.5),
             (7, "c", e2, 1.0), (8, "c", e2, 1.0), (9, "c", d3, 1.0), (10, "c", a2, 1.0), (11, "c", e2, 2.0)]
    total = int(seconds * RATE)
    out = np.zeros(total)
    for start, kind, f, length in score:
        t0 = int(start * beat * RATE)
        if t0 >= total:
            continue
        dur = length * beat * 1.1
        note = chord(f, dur) if kind == "c" else _pluck(f, dur, rng, 0.998) * 1.6
        n = min(len(note), total - t0)
        env = np.minimum(1.0, np.linspace(1, 0, len(note)) * 4 + 0.15)[:n]       # let each note ring out, then cut a little
        out[t0:t0 + n] += note[:n] * env
    out *= 0.6 / max(1e-9, np.abs(out).max())
    return out.astype(np.float32)


def load_wav(path) -> np.ndarray:
    """A WAV file (8/16/24/32-bit PCM or 32/64-bit float, also the "extensible" kind, mono or stereo, any rate) as mono float32 at 44.1 kHz.
    Read by hand: Python's wave module refuses float files ("unknown format: 3")."""
    data = Path(path).read_bytes()
    if len(data) < 12 or data[:4] not in (b"RIFF", b"RF64") or data[8:12] != b"WAVE":
        raise ValueError(Said("That is not a WAV file."))
    fmt = raw = None
    pos = 12
    while pos + 8 <= len(data):
        tag, size = data[pos:pos + 4], struct.unpack_from("<I", data, pos + 4)[0]
        if tag == b"fmt ":
            fmt = data[pos + 8:pos + 8 + size]
        elif tag == b"data":
            raw = data[pos + 8:] if size == 0xFFFFFFFF else data[pos + 8:pos + 8 + size]
            break
        pos += 8 + size + (size & 1)
    if fmt is None or raw is None or len(fmt) < 16:
        raise ValueError(Said("That WAV file is damaged (no format or no audio)."))
    code, ch, rate, _, _, bits = struct.unpack_from("<HHIIHH", fmt)
    if code == 0xFFFE and len(fmt) >= 26:
        code = struct.unpack_from("<H", fmt, 24)[0]            # extensible: the real code is the GUID's first two bytes
    width = bits // 8
    n = len(raw) // (width * ch) * ch if width and ch else 0
    raw = raw[:n * width]
    if n == 0 or rate < 1000:
        raise ValueError(Said("That WAV file has no audio or an unusual format."))
    if code == 1 and bits == 8:
        a = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
    elif code == 1 and bits == 16:
        a = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    elif code == 1 and bits == 24:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        a = np.where(v >= 1 << 23, v - (1 << 24), v).astype(np.float32) / 8388608
    elif code == 1 and bits == 32:
        a = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648
    elif code == 3 and bits in (32, 64):
        a = np.frombuffer(raw, "<f4" if bits == 32 else "<f8").astype(np.float32)
    else:
        raise ValueError(Said("This WAV format is not supported (format {code}, {bits} bit). Use 16/24/32-bit PCM or 32-bit float.",
                              code=code, bits=bits))
    a = np.nan_to_num(a.reshape(-1, ch).mean(axis=1))
    if rate != RATE and len(a) > 1:
        t = np.arange(int(len(a) * RATE / rate)) * rate / RATE
        a = np.interp(t, np.arange(len(a)), a).astype(np.float32)
    return np.ascontiguousarray(a, dtype=np.float32)


def render(recipe_or_blob, source: np.ndarray, controls=None, amp=False, drive=0.5) -> np.ndarray:
    """Offline: run `source` (mono) through the recipe; returns (n, 2) float32."""
    e = Engine()
    try:
        e.load(recipe_or_blob, controls)
        e.set_amp(amp, drive)
        return e.process(source)
    finally:
        e.close()


# ---------------------------------------------------------------- the player

def audio_output_available() -> bool:
    try:
        import sounddevice  # noqa: F401
        return True
    except Exception:
        return False


PEDAL_WORDS = ("gp-100", "gp100", "valeton", "opengp")      # the pedal's own USB audio: not a place to play the riff


def refresh_devices():
    """PortAudio reads the outputs and the system's default once, when it starts: start it anew. Only while nothing plays through it."""
    import sounddevice as sd
    sd._terminate()
    sd._initialize()


def output_devices():
    """[(device index, name)] of the sound outputs of the system's main sound system (Windows lists every device once per sound system).
    The pedal's own USB audio is marked "(pedal)"."""
    import sounddevice as sd
    api = sd.query_hostapis(sd.default.hostapi) if sd.default.hostapi is not None and sd.default.hostapi >= 0 else None
    if api is None:
        api = sd.query_hostapis(sd.query_devices(sd.default.device[1])["hostapi"])
    out = []
    for i in api["devices"]:
        d = sd.query_devices(i)
        if d["max_output_channels"] >= 1:
            name = d["name"] + (" (pedal)" if any(w in d["name"].lower() for w in PEDAL_WORDS) else "")
            out.append((i, name))
    return out


def preferred_output(devices):
    """The system's default output, unless that is the pedal (then the first other output). None = let the sound system decide."""
    import sounddevice as sd
    default = sd.default.device[1]
    if default is not None and default >= 0 and not any(i == default and name.endswith("(pedal)") for i, name in devices):
        return None
    return next((i for i, name in devices if not name.endswith("(pedal)")), None)


TAIL_QUIET = 1e-3        # output peak (about -60 dB) under which the ring-out counts as silent
TAIL_HOLD = 2.0          # seconds of silence before the end: longer than the longest echo, so a repeat still to come is not cut
TAIL_MAX = 20.0          # an effect that never goes quiet (an oscillator, endless feedback) is faded out here
FADE = 0.02              # the riff itself stops with a short fade, not a click
END = 512                # samples of the fade when everything stops at once


class Player:
    """Loops a source through an Engine to the sound card. After release() the source is silent and the effect rings out. Knob changes (set_control) apply at once, without a restart.
    Needs the optional `sounddevice` package (pip install gp100mods[audition])."""

    def __init__(self, engine: Engine, source: np.ndarray, block=256, device=None):
        self.engine, self.source, self.pos, self.block, self.device = engine, np.asarray(source, dtype=np.float32), 0, block, device
        self.error = None                 # why the stream stopped, if the callback failed
        self.stream = None
        self.level = 0.0                  # recent output level 0..1 (the editor's cables follow it)
        self.tail = None                  # None while the source plays, else samples since release()
        self.quiet = 0
        self.done = False                 # the ring-out has finished: the stream can be closed
        self.bridge = Bridge()            # over every place where the source does not go on: its start, its end, another one
        self.bridge.cut = True
        self._new = None                  # another source, from the next block on
        self._end, self.silent = None, threading.Event()               # samples since fade_out(); it is over

    def release(self):
        """The guitarist stops playing: no more source, the echoes go on until they have died away."""
        if self.tail is None:
            self.quiet, self.done, self.tail = 0, False, 0

    def resume(self):
        """Play the source from its start again, over whatever still rings."""
        self.play(self.source)
        self.quiet, self.done, self.tail = 0, False, None

    def play(self, source: np.ndarray):
        """This one from now on, from its start."""
        self._new = np.asarray(source, dtype=np.float32)

    def fade_out(self):
        """`silent` is set when nothing is heard any more."""
        self._end = self._end or 0

    @property
    def releasing(self) -> bool:
        return self.tail is not None

    def _next(self, frames: int) -> np.ndarray:
        out = np.empty(frames, np.float32)
        i = 0
        while i < frames:
            take = min(frames - i, len(self.source) - self.pos)
            out[i:i + take] = self.bridge.run(self.source[self.pos:self.pos + take, None])[:, 0]
            self.pos = (self.pos + take) % len(self.source)
            self.bridge.cut |= self.pos == 0
            i += take
        return out

    def _render(self, frames: int) -> np.ndarray:
        tail = self.tail                  # read once: the UI thread may change it
        fade = int(FADE * RATE)
        if self._new is not None:
            self.source, self._new, self.pos, self.bridge.cut = self._new, None, 0, True
        if tail is None:
            return np.clip(self.engine.process(self._next(frames)), -1.0, 1.0)
        x = np.zeros(frames, np.float32)
        if tail < fade:
            n = min(frames, fade - tail)
            x[:n] = self._next(n) * (1.0 - (tail + np.arange(n, dtype=np.float32)) / fade)
            self.bridge.end = x[n - 1:n, None]                        # from here it goes on if somebody presses Play now
        out = np.clip(self.engine.process(x), -1.0, 1.0)
        left = int(TAIL_MAX * RATE) - tail          # the last second fades, if it is still sounding then
        if left < RATE + frames:
            out *= np.clip((left - np.arange(frames, dtype=np.float32)) / RATE, 0.0, 1.0)[:, None]
        self.quiet = self.quiet + frames if np.abs(out).max() < TAIL_QUIET else 0
        if self.tail is not None:         # not resumed meanwhile
            self.tail = tail + frames
            self.done = self.quiet >= TAIL_HOLD * RATE or tail + frames >= TAIL_MAX * RATE
        return out

    def _callback(self, outdata, frames, time, status):
        try:
            out = self._render(frames)
            if self._end is not None:
                out = out * (1 - (self._end + np.arange(frames, dtype=np.float32)) / END).clip(0)[:, None]
                self._end += frames
                if self._end >= END + self.block:                      # a block later: this one has yet to get out
                    self.silent.set()
            outdata[:] = out
            self.level = min(1.0, float(np.sqrt(np.mean(out ** 2))) * 5.0)
        except Exception as e:            # never let an error in here end the stream without a word
            self.error = f"{type(e).__name__}: {e}"
            outdata.fill(0)

    def start(self):
        try:
            import sounddevice as sd
        except Exception as e:
            raise RuntimeError(Said("install the optional 'sounddevice' package to hear the effect (pip install sounddevice)")) from e
        self.stream = sd.OutputStream(samplerate=RATE, channels=2, dtype="float32", blocksize=self.block, device=self.device, callback=self._callback)
        self.stream.start()

    def stop(self):
        if self.stream is not None:
            if self.stream.active and not self.error:
                self.fade_out()
                self.silent.wait(.1)
            self.stream.stop()
            self.stream.close()
            self.stream = None

    @property
    def playing(self) -> bool:
        return self.stream is not None


if __name__ == "__main__":
    if sys.argv[1:2] == ["build"]:
        print(build(target="windows" if "--windows" in sys.argv else "zig" if "--zig" in sys.argv else None))
