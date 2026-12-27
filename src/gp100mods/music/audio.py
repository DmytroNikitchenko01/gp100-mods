"""The pedal's sound card for playing along: a recorder that knows when every sample was played, and a player that knows when every sample is
heard. Both run in threads of their own. Linux (ALSA) and Windows (WASAPI), like gp100mods.listen; `POSSIBLE` tells.

On Linux the recorder needs the card for itself; while gp100mods.listen has it, SharedRecorder takes the sound from there. The player goes through the system's mixer, so tabs, clicks and other programs can sound together;
`to` is the system's name of an output, None = the one chosen in its settings.

Times are time.perf_counter: on Linux the same as time.monotonic, which moves in steps of 16 ms on Windows."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from gp100mods import listen
from gp100mods.listen import CAPTURE_STREAM, FLOAT, PLAYBACK_STREAM, POSSIBLE, RATE, S16, S32, SAMPLES, WINDOWS, Pcm, SoundError, explain, pipewire

AUTO, LEFT, RIGHT, BOTH = "auto", "left", "right", "both"


SINK = "Audio/Sink"


def pedal_output() -> str | None:
    """The system's name of the pedal as an output, None if it is not there."""
    if WINDOWS:
        return listen.wasapi.pedal_output()
    if not shutil.which("pactl"):
        return next((p["node.name"] for p in pipewire()[0] if p.get("media.class") == SINK and "OpenGP100" in p["node.name"]), None)
    try:
        out = subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return next((line.split("\t")[1] for line in out.splitlines() if "OpenGP100" in line and "\t" in line), None)


def pedal_is_here() -> bool:
    """Its sound card is there, whatever the system does with it."""
    return listen.wasapi.pedal_output() is not None if WINDOWS else CARD.exists()


DIRECT = "plughw:CARD=OpenGP100"                                  # the pedal's sound card without the system's mixer
GONE, BUSY, MUTED = "gone", "busy", "muted"
CARD = Path("/proc/asound/OpenGP100")


def pedal_device() -> str | None:
    """Where a Player reaches the pedal. PipeWire does not take a card while somebody records from it, and that is what this app does
    (gp100mods.listen): plugged in then, the pedal is missing among the outputs. ALSA plays into it all the same."""
    return pedal_output() or (DIRECT if not WINDOWS and CARD.exists() else None)


def output_problem() -> tuple[str, str]:
    """Why nothing can be played into the pedal (GONE, BUSY, MUTED or ""), and the program that keeps it busy, if known."""
    to = pedal_device()
    if to is None:
        return GONE, ""
    if to == DIRECT:
        try:
            state = (CARD / "pcm0p" / "sub0" / "status").read_text()
        except OSError:
            return GONE, ""
        if state.startswith("closed"):
            return "", ""
        owner = next((line.split(":")[1].strip() for line in state.splitlines() if line.startswith("owner_pid")), "")
        if owner and Path("/proc/self/task", owner).exists():
            return "", ""                                         # this app itself, which can stop
        try:
            return BUSY, Path("/proc", owner, "comm").read_text().strip() if owner else ""
        except OSError:
            return BUSY, ""
    if not WINDOWS and _pactl("get-sink-mute", to).strip().endswith("yes"):
        return MUTED, ""
    return "", ""


def unmute_pedal():
    to = pedal_output()
    if to and not WINDOWS:
        _pactl("set-sink-mute", to, "0")


def _pactl(*command) -> str:
    try:
        return subprocess.run(["pactl", *command], capture_output=True, text=True, timeout=3, env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def default_output() -> str | None:
    """The system's name of the output chosen in its sound settings."""
    if WINDOWS:
        return listen.wasapi.default_output()
    if not shutil.which("pactl"):
        return pipewire()[1]
    try:
        return subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True, timeout=3).stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def outputs() -> list:
    """[(the system's name, what people call it)] of all outputs but the pedal."""
    if WINDOWS:
        w = listen.wasapi
        try:
            return [(id_, name) for id_, name, wired_to in w.outputs_or_inputs(w.RENDER) if not w.is_the_pedal(name, wired_to)]
        except OSError:
            return []
    if not shutil.which("pactl"):
        return [(p["node.name"], p.get("node.description") or p["node.name"]) for p in pipewire()[0]
                if p.get("media.class") == SINK and "OpenGP100" not in p["node.name"]]
    try:
        return [(d["name"], d.get("description") or d["name"]) for d in json.loads(_pactl("-f", "json", "list", "sinks") or "[]")
                if "OpenGP100" not in d["name"]]
    except (ValueError, KeyError, TypeError):
        return []


class Channel:
    """Which of the two recorded channels to listen to. Auto: the one that looks like a dry guitar, which has sharp peaks; effects squash
    or smear them. Both sound the same on most pedals until one side is set to Dry."""

    def __init__(self, choice: str = AUTO):
        self.choice, self.sharp = choice, np.zeros(2)

    def pick(self, block: np.ndarray) -> np.ndarray:
        if self.choice == BOTH:
            return block.mean(axis=1)
        if self.choice in (LEFT, RIGHT):
            return block[:, int(self.choice == RIGHT)].copy()
        rms = np.sqrt((block ** 2).mean(axis=0))
        if (rms > 1e-3).all():
            self.sharp += .02 * (np.abs(block).max(axis=0) / rms - self.sharp)
        return block[:, int(self.sharp[1] > self.sharp[0] * 1.05)].copy()


class Clock:
    """When the last frame of a block was recorded. A block can be read late but never early: the earliest reading is the true one. It
    may creep, for clocks that differ."""

    def __init__(self):
        self.frames, self.zero = 0, None                          # zero: when frame 0 was recorded

    def end(self, count: int, now: float) -> float:
        self.frames += count
        here = now - self.frames / RATE
        self.zero = here if self.zero is None else min(here, self.zero + 2e-7)
        return self.zero + self.frames / RATE


class Recorder:
    """`heard(block, end)` is called from the recording thread with mono sound and the time (time.perf_counter) of its last sample;
    `failed(text)` once, when it cannot go on."""
    BLOCK = 256
    whole = staticmethod(lambda block: None)                      # gets both channels of the same sound

    def __init__(self, heard, failed, device: str = listen.PEDAL, channel: Channel | None = None):
        self.heard, self.failed, self.device, self.channel = heard, failed, device, channel or Channel()
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self._stop.set()
        if self.thread is not threading.current_thread() and self.thread.is_alive():
            self.thread.join(1.5)

    def _run(self):
        try:
            if not POSSIBLE:
                raise SoundError("Listening to the guitar works on Linux and Windows only so far.")
            # a long buffer: a busy window may keep this thread waiting, but nothing gets lost
            source = Pcm(self.device, CAPTURE_STREAM, (S32, S16), self.BLOCK, 64 * self.BLOCK)
        except SoundError as e:
            return self.failed(str(e))
        except OSError as e:
            return self.failed(explain(e, self.device))
        try:
            kind, scale = SAMPLES[source.format]
            raw, scale = np.zeros((self.BLOCK, 2), kind), np.float32(scale)
            clock = Clock()
            while not self._stop.is_set():
                got = source.read(raw)
                if not got:
                    clock = Clock()
                    continue
                now, block = time.perf_counter(), raw[:got].astype(np.float32) * scale
                self.whole(block)
                self.heard(self.channel.pick(block), clock.end(got, now))
        except OSError as e:
            if not self._stop.is_set():
                self.failed(explain(e, self.device))
        finally:
            source.close()


class SharedRecorder(Recorder):
    """The same, while gp100mods.listen plays the pedal on the computer: it has the sound card and hands on what it records to the socket
    `path`. When it ends nothing comes any more: whoever started it knows."""

    def __init__(self, heard, failed, path: str, channel: Channel | None = None):
        super().__init__(heard, failed, path, channel)

    def _run(self):
        try:
            if not WINDOWS:
                Path(self.device).unlink(missing_ok=True)
            source = listen.tap_socket()
            source.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)       # a busy window may keep this thread waiting: seconds of sound
            source.bind(listen.tap_address(self.device))
            source.settimeout(.2)
        except OSError as e:
            return self.failed(explain(e, self.device))
        with source:
            clock, last = Clock(), None
            while not self._stop.is_set():
                try:
                    data = source.recv(65536)
                except TimeoutError:
                    continue
                number, now = listen.TAP_HEAD.unpack_from(data)
                block = np.frombuffer(data, np.float32, offset=listen.TAP_HEAD.size).reshape(-1, 2)
                if last is not None and number != last + len(block):
                    clock = Clock()                               # some are missing
                last = number
                self.whole(block)
                self.heard(self.channel.pick(block), clock.end(len(block), now))


class Player:
    """Plays pieces of sound one after the other without a gap. `starts(piece, time)` tells from its thread when the first sample of a
    piece will be heard (time.perf_counter)."""
    PERIOD, BUFFER = 512, 4096

    def __init__(self, failed=lambda text: None, to: str | None = None, device: str = "default"):
        self.failed, self.to, self.device = failed, to, device
        self.gain = 1.0
        self._pieces, self._ready = [], threading.Condition()
        self._stop = self._end = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def add(self, sound: np.ndarray, starts=None, done=None):
        with self._ready:
            self._pieces.append((np.asarray(sound, np.float32), starts, done))
            self._ready.notify()

    def finish(self):
        """End by itself after the last piece."""
        with self._ready:
            self._end = True
            self._ready.notify()

    def stop(self):
        with self._ready:
            self._stop = True
            self._ready.notify()
        if self.thread is not threading.current_thread() and self.thread.is_alive():
            self.thread.join(1.5)

    def _run(self):
        try:
            if not POSSIBLE:
                raise SoundError("Playing sounds works on Linux and Windows only so far.")
            with _OPENING:
                direct = self.to == DIRECT
                target = f' target.object = "{self.to}"' if self.to else ""
                before = os.environ.get("PIPEWIRE_ALSA")
                os.environ["PIPEWIRE_ALSA"] = f'{{ application.name = "GP-100" node.name = "gp100-practice" media.name = "Practice"{target} }}'
                try:
                    sink = Pcm(self.to or self.device if WINDOWS or direct else self.device, PLAYBACK_STREAM, (FLOAT,), self.PERIOD, self.BUFFER)
                finally:
                    if before is None:
                        del os.environ["PIPEWIRE_ALSA"]
                    else:
                        os.environ["PIPEWIRE_ALSA"] = before
        except SoundError as e:
            return self.failed(str(e))
        except OSError as e:
            return self.failed(explain(e, listen.PEDAL))
        try:
            sink.begin(self.PERIOD)
            while True:
                with self._ready:
                    if self._stop:
                        return
                    piece = self._pieces.pop(0) if self._pieces else None
                    if piece is None and self._end:
                        break
                if piece is None:                                 # nothing to play yet: silence keeps the clock running
                    self._write(sink, np.zeros(self.PERIOD, np.float32))
                    continue
                sound, starts, done = piece
                if starts:
                    starts(time.perf_counter() + max(0, sink.delay()) / RATE)
                for a in range(0, len(sound), self.PERIOD):
                    if self._stop:
                        return
                    self._write(sink, sound[a:a + self.PERIOD])
                if done:
                    done()
            for _ in range(self.BUFFER // self.PERIOD + 4):       # let the last sound out
                self._write(sink, np.zeros(self.PERIOD, np.float32))
        except OSError as e:
            if not self._stop:
                self.failed(explain(e, listen.PEDAL))
        finally:
            sink.close()

    def _write(self, sink, sound):
        """`sound` is mono, or has a column for each side."""
        block = (sound * self.gain).clip(-1, 1)
        if block.ndim == 1:
            block = np.repeat(block[:, None], 2, axis=1)
        if not sink.write(block):
            sink.begin(self.PERIOD)
            sink.write(block)


_OPENING = threading.Lock()                                       # the output is chosen by an environment variable


class Take:
    """What was recorded since a moment, at half the rate for the marking. Safe to write from one thread and read from another."""

    def __init__(self):
        self._parts, self._lock, self._rest = [], threading.Lock(), np.zeros(0, np.float32)
        self.start = None                                         # the time of the first sample
        self.count = 0                                            # samples so far

    def add(self, block: np.ndarray, end: float):
        with self._lock:
            x = np.concatenate((self._rest, block))
            if self.start is None:
                self.start = end - len(x) / RATE
            missing = end - len(block) / RATE - self.start - self.count / RATE
            if missing > .03:                                     # the recorder was changed, or the computer was too slow
                gap = np.zeros(round(min(missing, 60) * RATE), np.float32)
                x = np.concatenate((self._rest, gap, block))
                self.count += len(gap)
            self.count += len(block)
            even = len(x) // 2 * 2
            self._parts.append((x[0:even:2] + x[1:even:2]) / 2)
            self._rest = x[even:]

    def since(self, time_: float, until: float | None = None) -> np.ndarray:
        """The sound from this moment on; silence where nothing was recorded yet."""
        rate = RATE // 2
        with self._lock:
            if self.start is None:
                return np.zeros(0, np.float32)
            if len(self._parts) > 1:
                self._parts = [np.concatenate(self._parts)]
            x = self._parts[0] if self._parts else np.zeros(0, np.float32)
        a = round((time_ - self.start) * rate)
        b = len(x) if until is None else min(len(x), round((until - self.start) * rate))
        return np.concatenate((np.zeros(max(0, min(-a, 60 * rate)), np.float32), x[max(0, a):max(0, b)]))
