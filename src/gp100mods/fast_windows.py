"""The shortest way from the pedal to the headphones on Windows, together with the sound of all other programs. Part of gp100mods.listen (`--fast`).

Windows' mixer costs about 20 ms, and whoever goes around it (exclusive mode) has the headphones alone: every other program falls silent. So this process
is the mixer then. The others play into the output that Windows calls its default; what arrives there is recorded (loopback), mixed with the guitar and
played with it. They come some 20 ms later than before, the guitar does not. If the headphones themselves are the default output, the pedal takes their place as long as
this runs: it is always there, and what the computer plays to it is never in what it records. A virtual mixer as the default stays as it is.

Windows has no official way for a program to choose the default output; `IPolicyConfig` is what others with such a switch use. The old choice is written
to a file before it is changed: `put_back` finds it there, also after a crash."""
from __future__ import annotations

import errno
import json
import threading
import time
from ctypes import byref
from pathlib import Path

import numpy as np

from . import equalizer_apo, wasapi
from .wasapi import CAPTURE, MONITOR, RATE, RENDER, TEXT, U32, Com, Exclusive, Guid, P, Pcm, com, ole, problem

ROLES = (0, 1, 2)                                                     # sounds, music, calls
POLICY, I_POLICY = Guid.of("870af99c-171d-4f9e-af0d-e63df40c2bc9"), Guid.of("f8679f50-850a-41cf-9c72-430f290290c8")
VIRTUAL = r"ROOT" + "\\"                                              # a device no hardware is behind: "{1}.ROOT\MEDIA\0000"
FORMS = (3, 5, 1)                                                     # what the guitar should come out of: headphones, a headset, speakers
LOOK_S, DEFAULTS_S = .15, 1.0                                         # how often volumes and the default output are looked at
SONAR = "SteelSeries Sonar"                                           # it plays what it gets as loud as its slider's place says (measured): 0.35 = -9 dB
BUSY_S = 2.0                                                          # so long other programs get to leave the headphones


# ---- which output
def outputs() -> list:
    """[(id, name, virtual)] of all but the pedal."""
    return [(i, name, wired_to.split(".", 1)[-1].upper().startswith(VIRTUAL))
            for i, name, wired_to in wasapi.outputs_or_inputs(RENDER) if not wasapi.is_the_pedal(name, wired_to)]


def headphones(wanted: str | None = None, there: list | None = None) -> str | None:
    """The output to play on: the one that is asked for, else the system's own choice if there is hardware behind it, else the likeliest."""
    there = outputs() if there is None else there
    if wanted in [i for i, *_ in there]:
        return wanted
    real = [i for i, _, virtual in there if not virtual]
    for role in ROLES:
        chosen = wasapi.default_output(role)
        if chosen in real:
            return chosen

    def likely(device):
        try:
            kind = wasapi.form(device)
        except OSError:
            kind = None
        return FORMS.index(kind) if kind in FORMS else len(FORMS)
    return min(real, key=likely, default=None)


def set_default(device: str, role: int) -> bool:
    with com():
        it = Com()
        try:
            code = ole.CoCreateInstance(byref(POLICY), None, 23, byref(I_POLICY), byref(it.p))
            if code < 0:
                raise problem(code)
            return it.call(13, device, role, types=(TEXT, U32), fine=True) >= 0
        finally:
            it.release()


def take_over(device: str, pedal: str, note: Path) -> bool:
    """Wherever `device` is the default output the pedal is it from now on. True if that changed something."""
    roles = [role for role in ROLES if wasapi.default_output(role) == device]
    if not roles:
        return False
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(json.dumps({"instead": pedal, "before": {str(role): device for role in roles}}), encoding="utf-8")
    return all([set_default(pedal, role) for role in roles])


def put_back(note: Path) -> bool:
    """The default outputs from before `take_over`, except where somebody has chosen another one since. False: not possible now, `note` stays."""
    try:
        was = json.loads(note.read_text(encoding="utf-8"))
        instead, before = was["instead"], {int(role): device for role, device in was["before"].items()}
    except FileNotFoundError:
        return True
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        note.unlink(missing_ok=True)
        return True
    try:
        there = [i for i, *_ in outputs()]
        done = [device in there and set_default(device, role) for role, device in before.items() if wasapi.default_output(role) == instead]
    except OSError:
        return False
    if all(done):
        note.unlink(missing_ok=True)
    return all(done)


# ---- the other programs
class Heard:
    """What the other programs play on one output, as even pieces: it comes 10 ms at a time, by a clock of its own, and not at all while nobody plays."""
    KEEP = 256                                                        # frames left at the emptiest moment
    BEGIN = KEEP + 441
    TOO_MANY = 2048
    WINDOW = RATE // 2
    PULL, MAX_PULL = .3, .003

    def __init__(self, device: str, pcm=None, resampler=None):
        if resampler is None:
            from .listen import Resampler
            resampler = Resampler()
        self.device, self.pcm, self.resampler = device, pcm or Pcm(MONITOR + device, CAPTURE, (), 441, 4096), resampler
        self.kept, self.step, self.idle, self.gain = np.zeros((0, 2), np.float32), 1.0, True, 0.0
        self._low, self._seen = None, 0

    def fetch(self):
        part = self.pcm.at_hand()
        if part is not None:
            self.kept = np.concatenate((self.kept, self.resampler.run(part, self.step)))

    def take(self, count: int) -> np.ndarray | None:
        if self.idle:
            if len(self.kept) < self.BEGIN:
                return None
            self.idle, self._low, self._seen, self.step = False, None, 0, 1.0
        out, self.kept = self.kept[:count], self.kept[count:]
        if len(out) < count:                                          # they stopped, or Windows was late
            self.idle = True
            return np.concatenate((out, np.zeros((count - len(out), 2), np.float32)))
        self._low = len(self.kept) if self._low is None else min(self._low, len(self.kept))
        self._seen += count
        if self._seen >= self.WINDOW:
            surplus, self._low, self._seen = self._low - self.KEEP, None, 0
            if surplus > self.TOO_MANY:
                self.kept = self.kept[surplus:]
                surplus = 0
            self.step = 1 + max(-self.MAX_PULL, min(self.MAX_PULL, surplus / RATE * self.PULL))
        return out

    def close(self):
        self.pcm.close()


class Refused(Exception):
    """The headphones cannot be had alone; the text is Windows' reason."""


class Fast:
    """What gp100mods.listen.listen needs from here: both streams, the other programs' sound, and the volume of the headphones. `watch` runs in a thread
    of its own, everything else in the one that plays."""

    refused = Refused

    def __init__(self, device: str, pedal: str | None, feeding: list | None = None, others: list | None = None, share: bool = False):
        self.device, self.pedal, self.feeding = device, pedal, feeding or [False]
        self.gain, self.volumes, self.first = 0.0, {}, None           # of the headphones; of the others' outputs; the pedal's when this began
        self.sides, self.filters = np.ones(2, np.float32), False      # what Equalizer APO would do to left and right; whether it would do more
        self.others = others or [1.0]                                 # how much louder the player wants the other programs
        self.names = {i: name for i, name, _ in outputs()}
        self._hold = 1.0
        self.wanted, self.heard, self.again = (), [], False
        self.share = share                                            # other programs may record the pedal: a voice message, a call
        self.alone = not share                                        # the pedal's recording belongs to this program alone too
        self._guitar, self._turn, self._stop, self._thread = 0.0, 0, threading.Event(), None

    # ---- the streams
    def source(self, name: str, *shared):
        microphone = wasapi.pedal(CAPTURE)
        self.alone = not self.share and microphone is not None and not wasapi.others_use(microphone)
        if self.alone:                                                # else Discord or a recorder has the guitar, or may want it: do not take it away
            try:
                return Exclusive(name, CAPTURE, ())
            except OSError:
                self.alone = False
        return Pcm(name, CAPTURE, (), *shared)

    def sink(self, buffer: int):
        until = time.perf_counter() + BUSY_S
        while True:
            try:
                return Exclusive(self.device, RENDER, (), buffer=buffer, nonblock=True)
            except OSError as e:
                if e.errno != errno.EBUSY or time.perf_counter() > until:
                    raise Refused(e.strerror) from e
                time.sleep(.1)

    # ---- the others
    def look(self, defaults: bool = True):
        """Volumes, and where the other programs play."""
        if defaults:
            left, right, self.filters = equalizer_apo.balance(self.device, self.names.get(self.device, ""))
            self.sides = np.array((left, right), np.float32)
            self.wanted = tuple(dict.fromkeys(d for d in map(wasapi.default_output, ROLES) if d and d != self.device))
        try:
            shown, itself, _ = wasapi.volume(self.device)
            self.gain = shown if not itself or not shown else 1.0
            volumes = {d: self._loud(d) for d in self.wanted}
        except OSError:                                               # just unplugged: the stream says it
            return
        if self.pedal in volumes:                                     # Windows' volume keys move the pedal's volume now: as loud as before to begin with
            now = volumes[self.pedal]
            if self.first is None and now:
                self.first = now
            volumes[self.pedal] = min(4.0, now / self.first) if self.first else 1.0
        self.volumes = volumes

    def _loud(self, device: str) -> float:
        """What the recording of this output still needs to be as loud as it would be."""
        shown, itself, slider = wasapi.volume(device)
        if itself or not shown:
            return shown
        return slider / shown if self.names.get(device, "").startswith(SONAR) else 1.0            # Windows' own volume is in the recording already

    def _watch(self):
        with com():
            due = 0.0
            while not self._stop.wait(LOOK_S):
                now = time.perf_counter()
                self.look(now >= due)
                if now >= due:
                    due, self.again = now + DEFAULTS_S, True

    def begin(self):
        self.look()
        self._open()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()

    def _open(self):
        self.again = False
        for h in [h for h in self.heard if h.device not in self.wanted]:
            self._drop(h)
        for device in self.wanted:
            if device not in [h.device for h in self.heard]:
                try:
                    self.heard.append(Heard(device))
                except OSError:
                    pass                                              # tried again in a second

    def _drop(self, h):
        self.heard.remove(h)
        h.close()

    def mix(self, guitar: np.ndarray, volume: float) -> np.ndarray:
        """The guitar as loud as the app says, with all the others."""
        from .listen import towards
        ramp = np.arange(1, len(guitar) + 1, dtype=np.float32)[:, None] / len(guitar)
        volumes, self._guitar = towards(self._guitar, volume, len(guitar))
        out = guitar * volumes
        if self.again:
            self._open()
        self._turn = (self._turn + 1) % 4                             # every 3 ms is enough
        for h in list(self.heard):
            try:
                if not self._turn:
                    h.fetch()
            except OSError:
                self._drop(h)
                continue
            theirs = h.take(len(guitar))
            wanted = 0.0 if self.feeding[0] and h.device == self.pedal else self.volumes.get(h.device, 0.0) * self.others[0]
            if theirs is None:
                h.gain = wanted
            else:
                volumes, h.gain = towards(h.gain, wanted, len(guitar))
                out = out + theirs * volumes
        peak = float(np.abs(out).max()) * self.gain * float(self.sides.max())
        before, self._hold = self._hold, min(1.0, self._hold * 1.0005, 1 / max(peak, 1e-6))       # too loud together: softer at once, back in a second
        if before < 1 or self._hold < 1:
            out = out * np.minimum(before + (self._hold - before) * ramp, 1 / max(peak, 1e-6))
        return out.astype(np.float32, copy=False)

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1)
        for h in list(self.heard):
            self._drop(h)
