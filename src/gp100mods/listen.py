"""Play what the pedal records over USB (the guitar with its effects) on the computer's sound output.

`python -m gp100mods.listen` is the process that does it: apart from the app, so that drawing a window never stops the sound. It reads
the pedal's sound card directly and writes to the system's default output, or to the one of `--output` (Linux: ALSA, which
PipeWire or PulseAudio answers; Windows: WASAPI, gp100mods.wasapi). Two sound cards never run equally fast, so it resamples a little: the buffer stays as short as it can be.

With `--tap PATH` it also hands on what it records, unchanged, to whoever has a datagram socket there (gp100mods.music.audio.SharedRecorder):
only one program can read the pedal's sound card.

Windows only: `--fast` goes around the system's mixer and brings the other programs' sound along itself (gp100mods.fast_windows).

Lines on stdin: `volume 0.8` (0 to 1), `sides both|left|right` (which recorded side is heard; one side is heard in both ears), `feeding 1|0` (the app plays
into the pedal's effects: not to be heard a second time, only for `--fast`), `others 2` (the other programs twice as loud, only for `--fast`). The end of stdin (the app is gone) ends it. Every line on stdout is a JSON object: {"playing": true,
"delay_ms", "peak", "gaps"} twice a second, {"level": the guitar's loudest sample} 20 times a second, or {"error": text} before it ends. Linux and Windows.
"""
from __future__ import annotations

import argparse
import ctypes
import errno
import gc
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

WINDOWS = sys.platform == "win32"
POSSIBLE = WINDOWS or sys.platform.startswith("linux")
RATE, CHANNELS = 44100, 2
BLOCK = 32                      # frames read from the pedal at a time (0.7 ms); 16 are too many turns a second for Python
PERIOD = 128                    # what the output takes at a time: asks PipeWire for 2.9 ms. It holds for all programs: with 64 and 32 Chrome breaks up
QUEUE = 4096                    # room in the output, not what is used of it
TAPS, PHASES = 32, 512
SPARE = 128                     # frames that shall be left in the output when it is at its emptiest ...
SPARE_STEP, SPARE_MAX = 32, 1024                                      # ... and more after every gap
SHORTEST = (32, 48)             # PERIOD and SPARE with --shortest: less than the 3.5 ms Linux is late with USB now and then
BUFFERS = (16, 32, 64, 128, 256, 512, 1024)                          # what can be chosen by hand for PERIOD ...
RESERVES = (32, 48, 64, 96, 128, 192, 256, 384, 512)                 # ... and for SPARE
if WINDOWS:                     # its usual period is 10 ms; not every output takes a shorter one, and virtual ones (SteelSeries Sonar) break up with it
    PERIOD, SHORTEST, BUFFERS = 441, (128, 48), (32, 64, 128, 256, 441)
FAST_SPARE = 128                # with --fast: Python is late by up to 2 ms now and then
NODE = "gp100-listen"           # its name in PipeWire
LEVEL_S = .05                    # how often the level of the guitar is said
CALM, CALM_MAX = 10.0, 640.0    # seconds without a gap before it tries with less again: longer every time that was too early
WINDOW = 64                     # blocks over which the emptiest moment is looked for (46 ms)
MAX_DRIFT = 0.004               # how much faster or slower it plays to correct the buffer: 7 cents, and only for a moment
START = 7                       # windows of silence at the start: the system's output takes a while to run evenly
SURPLUS = 1024                  # with so many frames too many (23 ms) it does not wait for the drift, it leaves them out
STUCK = 3                       # so many times soon after each other: the output takes less than it should, until it is opened anew
TRIES, TRIES_S = 3, 60.0        # opened anew so often within so many seconds: that does not help either
SLOW = "the headphones take the sound too slowly"
MAX_CLOCKS = 0.0005              # how far apart the two sound cards' clocks can be
PROPORTIONAL, INTEGRAL = 0.3, 0.001                                  # of the control: settles in about ten seconds
FADE = 8                        # blocks from silent to full (6 ms): the start, the end, a new volume, the sound after a gap. A step is heard as a click
BRIDGE = 256                    # frames over which the sound is led across a place where some of it is missing
QUIT_S = 0.1                    # what waits in the output is still heard at the end, but no longer than this
PEDAL = "hw:CARD=OpenGP100"
CAPTURE_STREAM, PLAYBACK_STREAM, NONBLOCK, INTERLEAVED = 1, 0, 1, 3
S16, S32, FLOAT = 2, 10, 14     # snd_pcm_format_t, little endian
SAMPLES = {S32: (np.int32, 1 / 2 ** 31), S16: (np.int16, 1 / 2 ** 15), FLOAT: (np.float32, 1.0)}
SIDES = {"both": [0, 1], "left": [0, 0], "right": [1, 1]}
TAP_HEAD = struct.Struct("<qd")  # of a datagram: the number of its last frame, when that was read (time.perf_counter); then float32 left, right, ...
TAP_BLOCKS = 8                  # blocks in one datagram


class SoundError(Exception):
    pass


# ---- resampling
def sinc_table() -> np.ndarray:
    """PHASES + 1 rows of TAPS weights: the value between two samples, for every fraction."""
    at = np.arange(TAPS) - (TAPS // 2 - 1) - np.arange(PHASES + 1)[:, None] / PHASES
    window = np.i0(9.0 * np.sqrt(np.clip(1 - (at / (TAPS / 2)) ** 2, 0, 1))) / np.i0(9.0)
    table = np.sinc(at) * window
    return (table / table.sum(axis=1, keepdims=True)).astype(np.float32)


class Resampler:
    """Reads its input a little faster or slower; `step` may change from block to block."""

    def __init__(self):
        self.table = sinc_table()
        self.slope = np.diff(self.table, axis=0)                      # from each row to the next
        self.kept = np.zeros((TAPS, CHANNELS), np.float32)
        self.at = 0.0                                                 # where the next output frame lies, in `kept`

    def run(self, block: np.ndarray, step: float) -> np.ndarray:
        x = np.concatenate((self.kept, block))
        count = max(0, int(np.ceil((len(x) - TAPS - self.at) / step)))
        at = self.at + step * np.arange(count)
        first = at.astype(np.int64)
        phase = (at - first) * PHASES
        row = phase.astype(np.int64)
        part = (phase - row).astype(np.float32)[:, None]
        weights = self.table.take(row, 0)                             # take: the same rows as [row], faster
        weights += self.slope.take(row, 0) * part
        windows = np.lib.stride_tricks.as_strided(x, (len(x) - TAPS + 1, CHANNELS, TAPS), (x.strides[0], x.strides[1], x.strides[0]))
        out = (windows[first] @ weights[:, :, None])[:, :, 0]
        used = min(len(x) - TAPS, int(self.at + step * count))
        self.at += step * count - used
        self.kept = x[used:]
        return out


class Bridge:
    """Where frames are missing the sound jumps. What follows begins where the sound would have gone on, and the difference dies away."""
    DOWN = ((1 + np.cos(np.pi * np.arange(BRIDGE) / BRIDGE)) / 2).astype(np.float32)[:, None]

    def __init__(self):
        self.end = np.zeros((1, 1), np.float32)                       # the last two frames, or the last one
        self.jump, self.at, self.cut = None, 0, False

    def run(self, frames: np.ndarray) -> np.ndarray:
        """`cut` was set: something is missing before these frames."""
        if not len(frames):
            return frames
        if self.cut:
            self.cut, self.jump, self.at = False, 2 * self.end[-1] - self.end[0] - frames[0], 0
        if self.jump is not None:
            down = self.DOWN[self.at:self.at + len(frames)]
            frames = frames.copy()
            frames[:len(down)] += self.jump * down
            self.at += len(frames)
            if self.at >= BRIDGE:
                self.jump = None
        self.end = frames[-2:]
        return frames


def towards(now, wanted, count: int):
    """A volume on its way: (for each of the next `count` frames, where it is then). From 0 to 1 it takes FADE blocks. Both sides arrive
    together, so a balance between them holds all the way. Already there: one row for all of them."""
    if type(now) is type(wanted) is float and now == wanted:
        return np.array(((now,),), np.float32), wanted
    way = np.subtract(wanted, now, dtype=np.float32)
    far = float(np.abs(way).max()) * FADE
    after = wanted if far <= 1 else now + way / np.float32(far)
    return now + (after - now) * (np.arange(1, count + 1, dtype=np.float32) / max(1, count))[:, None], after


class Pace:
    """Keeps the output's emptiest moment at `spare` frames: the only place where a longer or shorter delay is decided."""

    def __init__(self, spare: int = 0, fixed: bool = False):
        self.least = self.spare = spare or SPARE
        self.fixed = fixed                                            # chosen by hand: gaps are counted, but do not change it
        self.step = 1.0
        self._calm, self._quiet, self._tried = CALM, 0.0, False       # wait so long; so long without a gap; lowered since the last one
        self._drift, self._low, self._seen = 0.0, None, 0
        self.windows = 0
        self.leave_out = 0                                            # frames not to write: read it and set it back to 0
        self.piles = 0.0                                              # how often too much waited lately: STUCK is too often

    def look(self, queued: int) -> float:
        """`queued` = frames waiting in the output, asked just before every write. Returns the step for the resampler."""
        self._low = queued if self._low is None else min(self._low, queued)
        self._seen += 1
        if self._seen >= WINDOW:
            self.windows += 1
            self._lower(WINDOW * BLOCK / RATE)
            surplus, self._low, self._seen = self._low - self.spare, None, 0
            if surplus > (0 if self.windows == START else SURPLUS):
                self.leave_out = surplus
                self.piles += self.windows > START
                return self.step
            self.piles = max(0.0, self.piles - .25)
            if self.windows < START:
                return self.step
            off = surplus / RATE                                      # seconds too many (+) or too few (-)
            self._drift = max(-MAX_CLOCKS, min(MAX_CLOCKS, self._drift + off * INTEGRAL))
            self.step = 1.0 + max(-MAX_DRIFT, min(MAX_DRIFT, self._drift + off * PROPORTIONAL))
        return self.step

    def again(self):
        """Another output, or the same one opened anew: it takes a while to run evenly, as at the start."""
        self.windows, self.leave_out, self.piles, self._low, self._seen = 0, 0, 0.0, None, 0

    def _lower(self, seconds: float):
        """A busy moment must not leave a longer delay for good: after a calm while it goes back, a little at a time."""
        self._quiet += seconds
        if self.spare > self.least and self._quiet >= self._calm:
            self.spare = max(self.least, self.spare - SPARE_STEP // 2)
            self._quiet, self._tried = 0.0, True

    def gap(self):
        if self._tried:                                               # the smaller reserve was not enough: try again later
            self._calm = min(CALM_MAX, self._calm * 2)
        self._quiet, self._tried = 0.0, False
        if not self.fixed:
            self.spare = min(SPARE_MAX, self.spare + SPARE_STEP)
        self._low, self._seen = None, 0


# ---- ALSA
class Pcm:
    lib, rate = None, RATE
    at_once = BLOCK                                                   # frames that come together (WASAPI: more than one asks for)
    beside = None                                                     # the output to look after while waiting: only WASAPI needs that

    def __init__(self, name: str, stream: int, formats, period: int, buffer: int, nonblock: bool = False):
        a = self._library()
        self.h, self.name = ctypes.c_void_p(), name
        self._check(a.snd_pcm_open(ctypes.byref(self.h), name.encode(), stream, NONBLOCK))      # never wait for a busy card
        try:
            self._check(a.snd_pcm_nonblock(self.h, int(nonblock)))
            hw = ctypes.c_void_p()
            self._check(a.snd_pcm_hw_params_malloc(ctypes.byref(hw)))
            self._check(a.snd_pcm_hw_params_any(self.h, hw))
            self._check(a.snd_pcm_hw_params_set_access(self.h, hw, INTERLEAVED))
            self.format = next((f for f in formats if a.snd_pcm_hw_params_test_format(self.h, hw, f) == 0), None)
            if self.format is None:
                raise SoundError(f"{name} has none of the sample formats this program knows")
            self._check(a.snd_pcm_hw_params_set_format(self.h, hw, self.format))
            self._check(a.snd_pcm_hw_params_set_channels(self.h, hw, CHANNELS))
            self._check(a.snd_pcm_hw_params_set_rate(self.h, hw, RATE, 0))
            size = ctypes.c_ulong(period)
            self._check(a.snd_pcm_hw_params_set_period_size_near(self.h, hw, ctypes.byref(size), None))
            self.period = size.value
            size = ctypes.c_ulong(buffer)
            self._check(a.snd_pcm_hw_params_set_buffer_size_near(self.h, hw, ctypes.byref(size)))
            self.buffer = size.value
            self._check(a.snd_pcm_hw_params(self.h, hw))
            a.snd_pcm_hw_params_free(hw)
            sw = ctypes.c_void_p()
            self._check(a.snd_pcm_sw_params_malloc(ctypes.byref(sw)))
            self._check(a.snd_pcm_sw_params_current(self.h, sw))
            self._check(a.snd_pcm_sw_params_set_start_threshold(self.h, sw, 1 if stream == CAPTURE_STREAM else self.buffer * 4))
            self._check(a.snd_pcm_sw_params_set_avail_min(self.h, sw, self.period))
            self._check(a.snd_pcm_sw_params(self.h, sw))
            a.snd_pcm_sw_params_free(sw)
        except Exception:
            self.close()
            raise

    @classmethod
    def _library(cls):
        if cls.lib is None:
            try:
                cls.lib = ctypes.CDLL("libasound.so.2")
            except OSError:
                raise SoundError("The system's sound library (libasound2) is missing.") from None
            cls.lib.snd_strerror.restype = ctypes.c_char_p
            for name in ("readi", "writei", "avail", "avail_update"):
                getattr(cls.lib, f"snd_pcm_{name}").restype = ctypes.c_long
            for name in ("readi", "writei"):
                getattr(cls.lib, f"snd_pcm_{name}").argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)
            cls.lib.snd_pcm_sw_params_set_start_threshold.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)
            cls.lib.snd_pcm_sw_params_set_avail_min.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong)
        return cls.lib

    def _check(self, code: int) -> int:
        if code < 0:
            raise OSError(-code, self.lib.snd_strerror(int(code)).decode(errors="replace"), self.name)
        return code

    def close(self):
        if self.h:
            self.lib.snd_pcm_close(self.h)
            self.h = ctypes.c_void_p()

    def read(self, raw: np.ndarray) -> int:
        """Frames read, 0 after an overrun."""
        got = self.lib.snd_pcm_readi(self.h, raw.ctypes.data, len(raw))
        if got == -errno.EPIPE:
            self._check(self.lib.snd_pcm_prepare(self.h))
            return 0
        return self._check(got)

    def waiting(self) -> int:
        """Frames that are recorded and not read yet, as far as the delay is concerned."""
        return BLOCK

    def write(self, frames: np.ndarray) -> bool:
        """False = the output had run empty."""
        frames = np.ascontiguousarray(frames, np.float32)             # numpy likes to make doubles of int32 times float32
        put = self.lib.snd_pcm_writei(self.h, frames.ctypes.data, len(frames)) if len(frames) else 0
        if put in (-errno.EPIPE, -errno.ESTRPIPE):
            return False
        if put != -errno.EAGAIN:                                      # full: these frames are left out, the pace corrects it
            self._check(put)
        return True

    def queued(self) -> int:
        """Frames that wait in the output, or less than 0 after it ran empty."""
        free = self.lib.snd_pcm_avail_update(self.h)
        return -1 if free < 0 else self.buffer - free

    def delay(self) -> int:
        frames = ctypes.c_long()
        return frames.value if self.lib.snd_pcm_delay(self.h, ctypes.byref(frames)) == 0 else 0

    def begin(self, silence: int):
        self._check(self.lib.snd_pcm_prepare(self.h))
        self.write(np.zeros((silence, CHANNELS), np.float32))
        self._check(self.lib.snd_pcm_start(self.h))


if WINDOWS:
    from . import wasapi
    from .wasapi import PEDAL, Pcm                                    # noqa: F811


def tap_socket() -> socket.socket:
    return socket.socket(socket.AF_INET if WINDOWS else socket.AF_UNIX, socket.SOCK_DGRAM)


def tap_address(path: str):
    """A path in the file system; on Windows, whose Python has no such sockets, the number of a port only this computer reaches."""
    return ("127.0.0.1", int(path)) if WINDOWS else path


class Tap:
    """Hands the recorded sound on. Never waits: when nobody listens, or not fast enough, the datagram is dropped."""

    def __init__(self, path: str):
        self.path, self.frames, self.parts = tap_address(path), 0, []
        self.socket = tap_socket()
        self.socket.setblocking(False)

    def add(self, block: np.ndarray):
        self.frames += len(block)
        self.parts.append(block.tobytes())
        if len(self.parts) == TAP_BLOCKS:
            try:
                self.socket.sendto(TAP_HEAD.pack(self.frames, time.perf_counter()) + b"".join(self.parts), self.path)
            except OSError:
                pass
            self.parts.clear()

    def lost(self):
        """An overrun: the numbers jump, so that the other side sees it."""
        self.parts.clear()
        self.frames += 1


# ---- the loop
def pipewire() -> tuple[list, str | None]:
    """The properties of all PipeWire nodes with a name (`id` is their number), and the name of the default output. Its own tool is there where
    pactl is not: a small Ubuntu desktop comes without pactl."""
    try:
        things = json.loads(subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=3).stdout or "[]")
        nodes = [{**t["info"]["props"], "id": t["id"]} for t in things if (t.get("info") or {}).get("props", {}).get("node.name")]
        default = next((m["value"]["name"] for t in things for m in t.get("metadata") or [] if m["key"] == "default.audio.sink"), None)
        return nodes, default
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired):
        return [], None


def plays_on_the_pedal() -> bool:
    """The computer's sound goes to the pedal itself: then the guitar would come back to it a second time."""
    if WINDOWS:
        output = wasapi.default_output()
        return output is not None and output == wasapi.pedal_output()
    if not shutil.which("pactl"):
        return "OpenGP100" in (pipewire()[1] or "")
    try:
        out = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "OpenGP100" in out


def realtime() -> bool:
    """Ask the desktop's RealtimeKit, as PipeWire does, to run this thread before ordinary programs. No root, no new dependency."""
    if WINDOWS:
        return wasapi.before_other_programs()
    if not shutil.which("busctl"):
        return False
    import resource                                                   # not on Windows

    def back(*_):                                                     # it used the processor for 0.1 s without a pause: like any program again
        os.sched_setscheduler(0, os.SCHED_OTHER, os.sched_param(0))
    try:
        signal.signal(signal.SIGXCPU, back)
        resource.setrlimit(resource.RLIMIT_RTTIME, (100_000, 200_000))              # RealtimeKit wants this limit (microseconds)
        me = str(threading.get_native_id())
        subprocess.run(["busctl", "--system", "call", "org.freedesktop.RealtimeKit1", "/org/freedesktop/RealtimeKit1",
                        "org.freedesktop.RealtimeKit1", "MakeThreadRealtimeWithPID", "ttu", str(os.getpid()), me, "15"],
                       capture_output=True, timeout=3)
        return os.sched_getscheduler(0) & ~os.SCHED_RESET_ON_FORK != os.SCHED_OTHER
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False


def explain(error: OSError, name: str) -> str:
    if error.filename == name:
        if error.errno == errno.EBUSY:
            return "Another program is recording from the pedal. Close it first."
        if error.errno in (errno.ENOENT, errno.ENODEV, errno.ENXIO):
            return "The computer does not see the pedal's sound card."
        if WINDOWS and error.errno == errno.EACCES:
            return ("Windows does not let programs record. Switch it on: Settings > Privacy & security > Microphone > Let desktop apps access "
                    "your microphone.")
        return ("The pedal does not send its sound. Is its USB sound card switched off in the Editor's settings? "
                f"({error.strerror})")
    return f"The computer's sound output does not work: {error.strerror}."


def listen(capture: str, playback: str, volume: list, say, stop: threading.Event, period: int = PERIOD, tap=None, sides=None,
           spare: int = 0, fixed: bool = False, fast=None, more=None):
    """`fast`: a fast_windows.Fast, which has streams of its own and adds the other programs. `more`: goes into every line that is said."""
    source = fast.source(capture, BLOCK, 32 * BLOCK) if fast else Pcm(capture, CAPTURE_STREAM, (S32, S16), BLOCK, 32 * BLOCK)

    def output():
        return fast.sink(QUEUE) if fast else Pcm(playback, PLAYBACK_STREAM, (FLOAT,), period, QUEUE, nonblock=True)
    try:
        sink = output()
    except Exception:
        source.close()
        raise
    try:
        kind, scale = SAMPLES[source.format]
        raw, scale = np.zeros((BLOCK, CHANNELS), kind), np.float32(scale)
        source.beside = sink
        more = {**(more or {}), **({"system": [sink.period, RATE]} if WINDOWS else {})}          # on Linux PipeWire is asked (app/sound_buffers.py)
        resampler, pace, came, went = Resampler(), Pace(spare, fixed), Bridge(), Bridge()
        chosen = sides[0] if sides else "both"
        before_it = side = SIDES[chosen]
        turned, ending = 1.0, None                                    # how far from the side before it to this one; frames until the end is out
        gain, gaps, peak, told = 0.0, 0, 0.0, time.perf_counter()
        level, level_told = 0.0, told
        opened = []                                                   # when the output was opened anew
        start = sink.period + source.at_once if fast else 2 * sink.period + 2 * source.at_once
        if fast:
            fast.begin()
            more["fast"] = "all" if fast.alone else "shared" if fast.share else "output"
        sink.begin(pace.spare + start)
        before, late = time.perf_counter(), 0.0
        while True:
            if stop.is_set() and not np.any(gain):                    # it has faded out
                ending = min(sink.delay() + sink.period, QUIT_S * RATE) if ending is None else ending - BLOCK
                if ending <= 0:
                    break
            got = source.read(raw)
            if not got:
                gaps += pace.windows >= START                         # before that nothing is heard
                came.cut = True
                if tap:
                    tap.lost()
                continue
            heard = raw[:got].astype(np.float32) * scale
            if tap:
                tap.add(heard)
            heard = came.run(heard)
            if sides and turned == 1 and sides[0] != chosen:
                chosen = sides[0]
                before_it, side, turned = side, SIDES[chosen], 0.0
            if turned < 1:
                turning, turned = towards(turned, 1.0, got)
                heard = heard[:, before_it] * (1 - turning) + heard[:, side] * turning
            elif side != SIDES["both"]:
                heard = heard[:, side]
            level = max(level, float(np.abs(heard).max()))                # as the pedal sends it, before every volume here
            if fast:
                heard = fast.mix(heard, volume[0])
            queued = sink.queued()
            frames = resampler.run(heard, pace.look(max(0, queued)) * RATE / sink.rate)
            wanted = np.float32((fast.gain * fast.sides if fast else volume[0]) if pace.windows >= START and not stop.is_set() else 0)
            if pace.leave_out:
                went.cut = bool(np.any(gain))
                left, frames = min(pace.leave_out, len(frames)), frames[min(pace.leave_out, len(frames)):]
                pace.leave_out -= left
            if len(frames):
                frames = went.run(frames)
                if queued < 0:                                        # it was silent for a moment: begin softly
                    gain = np.zeros_like(gain)
                if np.any(gain != wanted):
                    volumes, gain = towards(gain, wanted, len(frames))
                    frames = frames * volumes
                else:
                    frames = frames * gain
                peak = max(peak, float(np.abs(frames).max()))
            if queued < 0 or not sink.write(frames):
                gaps += pace.windows >= START
                pace.gap()
                sink.begin(pace.spare + start)
                sink.write(frames if queued < 0 else frames * np.linspace(0, 1, len(frames), dtype=np.float32)[:, None])
            now = time.perf_counter()
            if pace.piles >= STUCK:
                # Headphones that missed a moment may go on slowly for good: what they do not take is left out again and again, a loud crackle.
                pace.piles, opened = 0.0, [t for t in opened if now - t < TRIES_S]
                gaps += 1
                if len(opened) < TRIES:
                    opened.append(now)
                    sink.close()
                    sink = source.beside = output()
                    pace.again()
                    gain = np.zeros_like(gain)
                    sink.begin(pace.spare + start)
                elif fast:
                    raise fast.refused(SLOW)
            late, before = max(late, now - before), now
            if now - level_told >= LEVEL_S:
                say(level=round(level, 4))
                level, level_told = 0.0, now
            if now - told >= 0.5:
                if fast:
                    more["filters"] = fast.filters
                say(playing=True, delay_ms=round((sink.delay() + source.waiting() + TAPS // 2) / RATE * 1000, 1), peak=round(peak, 4), gaps=gaps,
                    block=source.at_once, spare=pace.spare, least=pace.least, drift_ppm=round((pace.step - 1) * 1e6), late_ms=round(late * 1000, 1), **more)
                told, peak, late = now, 0.0, 0.0
    finally:
        source.close()
        sink.close()
        if fast:
            fast.close()


def listen_fast(a, volume, sides, feeding, others, say, stop, tap):
    """The headphones for this program alone, and all the others with it. What cannot be done falls back to the usual way, and says so."""
    from . import fast_windows
    note = Path(a.note) if a.note else None
    if note:
        fast_windows.put_back(note)
    device, pedal = fast_windows.headphones(a.output), wasapi.pedal_output()
    if device is None:
        raise SoundError("There are no headphones or speakers to play on.")
    if note and pedal:
        fast_windows.take_over(device, pedal, note)
    try:
        listen(a.capture, device, volume, say, stop, tap=tap, sides=sides, spare=a.reserve or FAST_SPARE, fast=fast_windows.Fast(device, pedal, feeding, others, a.share))
        return
    except fast_windows.Refused as e:
        why = str(e)
    finally:
        if note:
            fast_windows.put_back(note)
    listen(a.capture, device, volume, say, stop, tap=tap, sides=sides, more={"fast": "no", "why": why})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m gp100mods.listen", description="Play the pedal's sound on the computer's sound output.")
    ap.add_argument("--volume", type=float, default=1.0)
    ap.add_argument("--period", type=int, help="frames the output takes at a time")
    ap.add_argument("--shortest", action="store_true", help="3 ms less delay; a busy computer can make gaps")
    ap.add_argument("--buffer", type=int, choices=BUFFERS, help="by hand: the system's buffer for all programs while this one plays")
    ap.add_argument("--reserve", type=int, choices=RESERVES, help="by hand: frames kept in reserve, also after gaps")
    ap.add_argument("--sides", choices=SIDES, default="both")
    ap.add_argument("--output", help="the system's name of the output (Windows: its id); the one of its sound settings without it")
    if WINDOWS:
        ap.add_argument("--fast", action="store_true", help="12 to 16 ms instead of 30: the headphones for this program alone, which plays the others' sound too")
        ap.add_argument("--others", type=float, default=1.0, help="with --fast: so much louder the other programs")
        ap.add_argument("--share", action="store_true", help="with --fast: other programs may record the pedal meanwhile, for some ms more")
        ap.add_argument("--note", help=argparse.SUPPRESS)             # with --fast: may change the default output, and writes the old one here
    ap.add_argument("--tap", help=argparse.SUPPRESS)
    ap.add_argument("--from", dest="capture", default=PEDAL, help=argparse.SUPPRESS)
    ap.add_argument("--to", dest="playback", default="default", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    period, spare = SHORTEST if a.shortest else (PERIOD, SPARE)
    period, spare = a.buffer or a.period or period, a.reserve or spare
    volume, sides, feeding, stop = [max(0.0, min(1.0, a.volume))], [a.sides], [False], threading.Event()
    others = [getattr(a, "others", 1.0)]

    def say(**line):
        try:
            print(json.dumps(line), flush=True)
        except OSError:                                               # nobody listens any more
            stop.set()

    def commands():
        for line in sys.stdin:
            word, _, value = line.strip().partition(" ")
            if word == "volume":
                try:
                    volume[0] = max(0.0, min(1.0, float(value)))
                except ValueError:
                    pass
            elif word == "sides" and value in SIDES:
                sides[0] = value
            elif word == "others":
                try:
                    others[0] = max(0.0, min(4.0, float(value)))
                except ValueError:
                    pass
            elif word == "feeding":
                feeding[0] = value == "1"
        stop.set()

    if not POSSIBLE:
        say(error="This works on Linux and Windows only so far.")
        return 2
    os.environ.setdefault("PIPEWIRE_ALSA", '{ application.name = "GP-100" node.name = "%s" media.name = "Guitar"%s%s }'
                          % (NODE, f" node.force-quantum = {a.buffer}" if a.buffer else "", f' target.object = "{a.output}"' if a.output else ""))
    threading.Thread(target=commands, daemon=True).start()
    if WINDOWS:
        wasapi.whole_program_first()
    if not realtime() and not WINDOWS:
        try:
            os.nice(-10)                                              # the next best; without it a busy computer makes gaps
        except OSError:
            pass
    gc.collect()
    gc.disable()
    try:
        if WINDOWS and a.fast:
            listen_fast(a, volume, sides, feeding, others, say, stop, Tap(a.tap) if a.tap else None)
            return 0
        if WINDOWS and a.output:
            a.playback = a.output
        if a.playback == "default" and not a.output and plays_on_the_pedal():
            raise SoundError("The computer's own sound goes to the pedal. Choose other headphones or speakers in the sound settings first.")
        listen(a.capture, a.playback, volume, say, stop, period, Tap(a.tap) if a.tap else None, sides, spare, bool(a.reserve))
    except SoundError as e:
        say(error=str(e))
        return 1
    except OSError as e:
        say(error=explain(e, a.capture))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
