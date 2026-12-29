"""Windows' sound system (WASAPI) behind the same small interface as `listen.Pcm`, which is ALSA. Only imported on Windows.

Straight through ctypes, so it needs no other package. `Pcm` is shared mode: other programs can use the pedal and the headphones at the same time.
`Exclusive` has a device for itself, without the system's mixer: 3 ms at a time instead of 10 (gp100mods.fast_windows).
Sound is always 32 bit float here. A stream is opened, used and closed by one thread.

Names of devices: PEDAL, "default" (what is chosen in the system's sound settings), or an endpoint's id. "monitor:" before an output's name
records what plays there."""
from __future__ import annotations

import ctypes
import errno
import re
import time
import uuid
from contextlib import contextmanager
from ctypes import POINTER, byref, c_int64, c_long, c_uint16, c_uint32, c_uint64, c_void_p, c_wchar_p

import numpy as np

RATE, CHANNELS = 44100, 2
FLOAT = 14                                                            # as snd_pcm_format_t counts
PEDAL, DEFAULT, MONITOR = "pedal", "default", "monitor:"
RENDER, CAPTURE = 0, 1                                                # EDataFlow
OUR_NAME = re.compile(r"gp[- ]?100|valeton", re.I)
OUR_USB = re.compile(r"VID_84EF&PID_0021", re.I)
PATIENCE_MS = 2000                                                    # without a sound or a free place for one: the device is gone

LOOPBACK, EVENT, NO_PERSIST, CONVERT, GOOD_CONVERT = 0x20000, 0x40000, 0x80000, 0x80000000, 0x08000000
DISCONTINUITY, SILENT = 1, 2                                          # flags of a recorded packet
RAW = 1                                                               # AUDCLNT_STREAMOPTIONS_RAW: no noise suppression, no automatic level
CHANGED_MODE = -2147417850                                            # RPC_E_CHANGED_MODE: Qt's main thread has chosen the other kind of COM
NUMBERS = {0x8889000A: errno.EBUSY, 0x88890004: errno.ENODEV, 0x80070490: errno.ENODEV, 0x80070005: errno.EACCES}


class Guid(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text: str) -> "Guid":
        return cls((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


class Key(ctypes.Structure):
    _fields_ = [("group", Guid), ("number", c_uint32)]


class Variant(ctypes.Structure):                                      # PROPVARIANT, as far as texts need it
    _fields_ = [("kind", c_uint16), ("_", c_uint16 * 3), ("text", c_void_p), ("more", c_void_p)]


class Format(ctypes.Structure):                                       # WAVEFORMATEXTENSIBLE
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("tag", c_uint16), ("channels", c_uint16), ("rate", c_uint32), ("bytes_per_second", c_uint32), ("frame", c_uint16),
                ("bits", c_uint16), ("extra", c_uint16), ("valid_bits", c_uint16), ("mask", c_uint32), ("sub", Guid)]


class Properties(ctypes.Structure):                                   # AudioClientProperties
    _fields_ = [("size", c_uint32), ("offload", c_long), ("category", c_long), ("options", c_long)]


ENUMERATOR = Guid.of("bcde0395-e52f-467c-8e3d-c4579291692e")
I_ENUMERATOR = Guid.of("a95664d2-9614-4f35-a746-de8db63617e6")
I_CLIENT = Guid.of("1cb9ad4c-dbfa-4c32-b178-c2f568a703b2")
I_CLIENT3 = Guid.of("7ed4ee07-8e67-4cd4-8c1a-2b7a5987ad42")
I_RENDER = Guid.of("f294acfc-3146-4483-a7bf-addca7c260e2")
I_CAPTURE = Guid.of("c8adbd64-e71e-48a0-a4de-185c395cd317")
I_CLOCK = Guid.of("cd63314f-3fba-4a1b-812c-ef96358728e7")
I_VOLUME = Guid.of("5cdf2c82-841e-4546-9722-0cf74078229a")
I_SESSIONS = Guid.of("77aa99a0-1bd6-484f-8bc7-2c654c9a9b6f")
I_SESSION2 = Guid.of("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d")
FLOAT_SAMPLES = Guid.of("00000003-0000-0010-8000-00aa00389b71")
WHOLE_SAMPLES = Guid.of("00000001-0000-0010-8000-00aa00389b71")
NAME = Key(Guid.of("a45c254e-df1c-4efd-8020-67d146a850e0"), 14)       # PKEY_Device_FriendlyName: "Speakers (OpenGP100)"
WIRED_TO = Key(Guid.of("b3f8fa53-0004-438e-9003-51a46e139bfc"), 2)    # the device behind it: "{1}.USB\VID_84EF&PID_0021&MI_00\..."
FORM = Key(Guid.of("1da5d803-d492-4edd-8c23-e0c0ffee7f0e"), 0)        # PKEY_AudioEndpoint_FormFactor: 1 speakers, 3 headphones, 5 headset, 9 screen

ole = ctypes.WinDLL("ole32")
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
ole.CoCreateInstance.argtypes = (c_void_p, c_void_p, c_uint32, c_void_p, c_void_p)
ole.CoTaskMemFree.argtypes = ole.PropVariantClear.argtypes = (c_void_p,)
ole.CoTaskMemFree.restype = None
kernel.CreateEventW.restype = c_void_p
kernel.CreateEventW.argtypes = (c_void_p, c_long, c_long, c_wchar_p)
kernel.WaitForMultipleObjects.argtypes = (c_uint32, c_void_p, c_long, c_uint32)
kernel.CloseHandle.argtypes = (c_void_p,)
kernel.GetCurrentProcessId.restype = c_uint32


# ---- COM
class Com:
    """A pointer to an interface; methods are called by their place in its table."""
    _kinds = {}

    def __init__(self, pointer: c_void_p | None = None):
        self.p = pointer or c_void_p()

    def call(self, place: int, *args, types=(), name: str = "", fine=()) -> int:
        """`fine`: failures that are returned instead of raised, or True for all."""
        kind = self._kinds.get(types)
        if kind is None:
            kind = self._kinds[types] = ctypes.WINFUNCTYPE(c_long, c_void_p, *types)
        table = ctypes.cast(self.p, POINTER(POINTER(c_void_p))).contents
        code = kind(table[place])(self.p, *args)
        if code < 0 and fine is not True and code & 0xFFFFFFFF not in fine:
            raise problem(code, name)
        return code

    def release(self):
        if self.p:
            ctypes.WINFUNCTYPE(c_uint32, c_void_p)(ctypes.cast(self.p, POINTER(POINTER(c_void_p))).contents[2])(self.p)
            self.p = c_void_p()


P, U32, TEXT = c_void_p, c_uint32, c_wchar_p


def problem(code: int, name: str = "") -> OSError:
    code &= 0xFFFFFFFF
    text = (ctypes.FormatError(code - (1 << 32)) or "").strip().rstrip(".")
    error = OSError(NUMBERS.get(code, errno.EIO), f"{text} (0x{code:08X})")
    error.filename = name
    return error


@contextmanager
def com():
    """COM for this thread as long as the block lasts. A thread that has it already (Qt's) keeps its own."""
    code = ole.CoInitializeEx(None, 0)
    if code < 0 and code != CHANGED_MODE:
        raise problem(code)
    try:
        yield
    finally:
        if code >= 0:
            ole.CoUninitialize()


# ---- devices
def _enumerator() -> Com:
    e = Com()
    code = ole.CoCreateInstance(byref(ENUMERATOR), None, 23, byref(I_ENUMERATOR), byref(e.p))
    if code < 0:
        raise problem(code)
    return e


def _id(device: Com) -> str:
    text = c_void_p()
    device.call(5, byref(text), types=(P,))
    try:
        return ctypes.wstring_at(text)
    finally:
        ole.CoTaskMemFree(text)


def _property(device: Com, key: Key) -> str:
    store, value = Com(), Variant()
    if device.call(4, 0, byref(store.p), types=(U32, P), fine=True) < 0:
        return ""
    try:
        if store.call(5, byref(key), byref(value), types=(P, P), fine=True) < 0:
            return ""
        text = ctypes.wstring_at(value.text) if value.kind == 31 and value.text else ""                    # VT_LPWSTR
        ole.PropVariantClear(byref(value))
        return text
    finally:
        store.release()


def _number(device: Com, key: Key) -> int | None:
    store, value = Com(), Variant()
    if device.call(4, 0, byref(store.p), types=(U32, P), fine=True) < 0:
        return None
    try:
        if store.call(5, byref(key), byref(value), types=(P, P), fine=True) < 0 or value.kind != 19:       # VT_UI4
            return None
        return (value.text or 0) & 0xFFFFFFFF
    finally:
        store.release()


def is_the_pedal(name: str, wired_to: str) -> bool:
    return bool(OUR_USB.search(wired_to) or OUR_NAME.search(name))


def outputs_or_inputs(flow: int) -> list:
    """[(id, name, the device behind it)] of what is plugged in."""
    with com():
        e, all_, found = _enumerator(), Com(), []
        try:
            e.call(3, flow, 1, byref(all_.p), types=(U32, U32, P))
            count = c_uint32()
            all_.call(3, byref(count), types=(P,))
            for i in range(count.value):
                device = Com()
                all_.call(4, i, byref(device.p), types=(U32, P))
                try:
                    found.append((_id(device), _property(device, NAME), _property(device, WIRED_TO)))
                finally:
                    device.release()
            return found
        finally:
            all_.release()
            e.release()


def pedal(flow: int) -> str | None:
    """The id of the pedal as an output or an input, None if it is not there."""
    return next((i for i, name, wired_to in outputs_or_inputs(flow) if is_the_pedal(name, wired_to)), None)


def pedal_output() -> str | None:
    try:
        return pedal(RENDER)
    except OSError:
        return None


def default_output(role: int = 0) -> str | None:
    """The id of the output chosen in the system's sound settings; `role` 2: the one for calls."""
    try:
        with com():
            e, device = _enumerator(), Com()
            try:
                e.call(4, RENDER, role, byref(device.p), types=(U32, U32, P))
                return _id(device)
            finally:
                device.release()
                e.release()
    except OSError:
        return None


@contextmanager
def _asked(device_id: str, kind: Guid):
    """One of the interfaces a device has besides its streams."""
    with com():
        e, device, it = _enumerator(), Com(), Com()
        try:
            e.call(5, device_id, byref(device.p), types=(TEXT, P))
            device.call(3, byref(kind), 23, None, byref(it.p), types=(P, U32, P, P))
            yield it, device
        finally:
            for x in (it, device, e):
                x.release()


def form(device_id: str) -> int | None:
    with _asked(device_id, I_VOLUME) as (_, device):
        return _number(device, FORM)


def volume(device_id: str) -> tuple[float, bool, float]:
    """(the volume Windows has set for it as a factor, whether the device itself does it, where the slider is from 0 to 1). A recording of what plays there
    comes from before a volume the device does and from after one that Windows does; an exclusive stream passes by what Windows does."""
    with _asked(device_id, I_VOLUME) as (it, _):
        db, slider, mute, does = ctypes.c_float(), ctypes.c_float(), c_long(), c_uint32()
        it.call(8, byref(db), types=(P,))
        it.call(9, byref(slider), types=(P,))
        it.call(15, byref(mute), types=(P,))
        it.call(19, byref(does), types=(P,))
        return 0.0 if mute.value else 10 ** (db.value / 20), bool(does.value & 1), slider.value


def others_use(device_id: str) -> bool:
    """Another program has a running stream on this device."""
    try:
        with _asked(device_id, I_SESSIONS) as (it, _):
            all_, count = Com(), c_long()
            it.call(5, byref(all_.p), types=(P,))
            try:
                all_.call(3, byref(count), types=(P,))
                for i in range(count.value):
                    one, two, state, owner = Com(), Com(), c_long(), c_uint32()
                    all_.call(4, i, byref(one.p), types=(c_long, P))
                    try:
                        one.call(3, byref(state), types=(P,))
                        one.call(0, byref(I_SESSION2), byref(two.p), types=(P, P))
                        two.call(14, byref(owner), types=(P,), fine=True)
                        if state.value == 1 and owner.value != kernel.GetCurrentProcessId():
                            return True
                    finally:
                        two.release()
                        one.release()
            finally:
                all_.release()
    except OSError:
        pass
    return False


def before_other_programs() -> bool:
    """Windows' own way to run a thread that makes sound before ordinary programs."""
    try:
        avrt = ctypes.WinDLL("avrt")
        avrt.AvSetMmThreadCharacteristicsW.restype = c_void_p
        return bool(avrt.AvSetMmThreadCharacteristicsW(c_wchar_p("Pro Audio"), byref(c_uint32())))
    except OSError:
        return False


def whole_program_first():
    """The thread that plays comes first already, but it waits for Python's lock while another thread of its program holds that, and those had to wait
    for every busy program of the computer."""
    kernel.GetCurrentProcess.restype = c_void_p
    kernel.SetPriorityClass.argtypes = (c_void_p, c_uint32)
    kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x80)         # HIGH_PRIORITY_CLASS


# ---- a stream
def stereo(channels: int = 2, mask: int = 3) -> Format:
    return Format(0xFFFE, channels, RATE, RATE * 4 * channels, 4 * channels, 32, 22, 32, mask, FLOAT_SAMPLES)


# Of the speakers in the order of their bits: front left, right, middle, bass, back l, r, half left, right, back middle, side l, r -> (left ear, right ear)
FOLD = ((1, 0), (0, 1), (.707, .707), (0, 0), (.707, 0), (0, .707), (.707, 0), (0, .707), (.5, .5), (.707, 0), (0, .707))


def fold(channels: int, mask: int) -> np.ndarray:
    """Many speakers -> two ears. Windows' own way makes stereo music 13 dB softer on an output with 8 channels, to have room for the others."""
    ears = [ears for bit, ears in enumerate(FOLD) if mask >> bit & 1][:channels]
    ears = ears if channels > 1 and len(ears) > 1 else [(1, 1)]
    return np.array(ears + [(0, 0)] * (channels - len(ears)), np.float32)


class Pcm:
    """`period` and `buffer` are wishes. A small period (`nonblock`, or less than a hundredth of a second to record) needs a driver that can do
    it and the device's own rate: then `rate` is not RATE, and what is written must have it. All numbers of frames given back are at RATE.

    With a small period the system takes little more than two of them, less than the pedal delivers at once. The rest of `buffer` is kept here
    then (`_spare`) and handed on in `pump`: a recording stream does that for the output `beside` it while it waits."""
    format, ears = FLOAT, None

    def __init__(self, name: str, stream: int, formats=(), period: int = 512, buffer: int = 4096, nonblock: bool = False):
        self.name, self.recording, self.nonblock = name, bool(stream), nonblock
        self.client, self.service, self.time, self.device = Com(), Com(), Com(), Com()
        self.event, self.running, self.written = None, False, 0
        self._parts, self._waiting, self._lost, self._packets = [], 0, False, 0
        self._spare, self._spared, self.beside = [], 0, None
        self._com = com()
        self._com.__enter__()
        try:
            self._find(name)
            self._open(period, buffer)
            size = c_uint32()
            self._do(4, byref(size), types=(P,))
            self.size = size.value                                    # at `rate`
            self.buffer = max(buffer if nonblock else 0, self.size * RATE // self.rate)
            self.event = kernel.CreateEventW(None, 0, 0, None)
            self._do(13, self.event, types=(P,))
            self._do(14, byref(I_CAPTURE if self.recording else I_RENDER), byref(self.service.p), types=(P, P))
            if self.recording:
                self._do(10)
                self.running = True
            else:
                self._do(14, byref(I_CLOCK), byref(self.time.p), types=(P, P))
                ticks = c_uint64()
                self.time.call(3, byref(ticks), types=(P,), name=name)
                self.ticks = ticks.value
        except BaseException:
            self.close()
            raise

    def _do(self, place, *args, types=(), fine=()):
        return self.client.call(place, *args, types=types, name=self.name, fine=fine)

    def _find(self, name: str):
        self.monitor = name.startswith(MONITOR)
        name = name.removeprefix(MONITOR)
        flow = CAPTURE if self.recording and not self.monitor else RENDER
        if name == PEDAL:
            name = pedal(flow)
            if name is None:
                raise OSError(errno.ENODEV, "not found", self.name)
        e = _enumerator()
        try:
            if name == DEFAULT:
                e.call(4, flow, 0, byref(self.device.p), types=(U32, U32, P), name=self.name)
            else:
                e.call(5, name, byref(self.device.p), types=(TEXT, P), name=self.name)
        finally:
            e.release()

    def _activate(self, kind: Guid, raw: bool) -> bool:
        self.client.release()
        if self.device.call(3, byref(kind), 23, None, byref(self.client.p), types=(P, U32, P, P), name=self.name, fine=kind is I_CLIENT3 or ()) < 0:
            return False
        return not raw or self._do(16, byref(Properties(ctypes.sizeof(Properties), 0, 0, RAW)), types=(P,), fine=True) >= 0

    def _open(self, period: int, buffer: int):
        small = (self.nonblock or period < RATE // 100) and not self.monitor
        for raw in ((True, False) if self.recording and not self.monitor else (False,)):
            if small and self._activate(I_CLIENT3, raw) and self._open_small(period):
                return
            if not self._activate(I_CLIENT3 if raw else I_CLIENT, raw):
                continue
            self.rate, self.channels = RATE, CHANNELS
            wanted = self._speakers() if self.monitor else stereo()
            flags = NO_PERSIST | CONVERT | GOOD_CONVERT | EVENT | (LOOPBACK if self.monitor else 0)
            code = self._do(3, 0, flags, round(buffer / RATE * 1e7), 0, byref(wanted), None, types=(U32, U32, c_int64, c_int64, P, P),
                            fine=raw or ())
            if code >= 0:
                usual = c_int64()
                self._do(9, byref(usual), None, types=(P, P))
                self.period = round(usual.value * RATE / 1e7)
                return

    def _speakers(self) -> Format:
        """All the channels of this output, at our rate."""
        mix = POINTER(Format)()
        self._do(8, byref(mix), types=(P,))
        channels, mask = mix.contents.channels, mix.contents.mask if mix.contents.tag == 0xFFFE else 0
        ole.CoTaskMemFree(mix)
        if channels == CHANNELS or not mask:
            return stereo()
        self.channels, self.ears = channels, fold(channels, mask)
        return stereo(channels, mask)

    def _open_small(self, period: int) -> bool:
        """With the shortest period the driver offers that is not below the wish."""
        mix = POINTER(Format)()
        if self._do(8, byref(mix), types=(P,), fine=True) < 0:
            return False
        try:
            f = mix.contents
            if f.bits != 32 or f.tag != 3 and (f.tag != 0xFFFE or bytes(f.sub.data) != bytes(FLOAT_SAMPLES.data)):
                return False
            if self.recording and f.rate != RATE:
                return False
            usual, unit, least, most = (c_uint32() for _ in range(4))
            if self._do(18, mix, byref(usual), byref(unit), byref(least), byref(most), types=(P,) * 5, fine=True) < 0:
                return False
            if least.value >= usual.value:                            # nothing to win
                return False
            step = max(1, unit.value)
            wish = -(-period * f.rate // (RATE * step)) * step
            wish = max(least.value, min(usual.value, wish))
            if self._do(20, EVENT, wish, mix, None, types=(U32, U32, P, P), fine=True) < 0:                # another program has fixed it
                return False
            self.rate, self.channels = f.rate, f.channels
            self.period = round(wish * RATE / f.rate)
            return True
        finally:
            ole.CoTaskMemFree(mix)

    def close(self):
        if self.running:
            self._do(11, fine=True)
            self.running = False
        for it in (self.time, self.service, self.client, self.device):
            it.release()
        if self.event:
            kernel.CloseHandle(self.event)
            self.event = None
        if self._com is not None:
            self._com.__exit__(None, None, None)
            self._com = None

    def _wait(self):
        until = time.perf_counter() + PATIENCE_MS / 1000
        events = [s.event for s in (self, self.beside) if s is not None]
        while time.perf_counter() < until:
            woken = kernel.WaitForMultipleObjects(len(events), (c_void_p * len(events))(*events), 0, PATIENCE_MS)
            if woken == 0:
                return
            if woken == 1 and self.beside is not None:
                self.beside.pump()
        self._padding()                                               # says it when the device is gone
        raise OSError(errno.EIO, "no sound comes" if self.recording else "it takes no sound", self.name)

    # ---- recording
    def _frames(self, data, count: int) -> np.ndarray:
        return np.frombuffer(ctypes.string_at(data, count * self.channels * 4), np.float32).reshape(-1, self.channels)

    def _fetch(self) -> bool:
        """One packet from the system, if there is one."""
        data, count, flags = c_void_p(), c_uint32(), c_uint32()
        if self.service.call(3, byref(data), byref(count), byref(flags), None, None, types=(P,) * 5, name=self.name) or not count.value:
            return False                                              # AUDCLNT_S_BUFFER_EMPTY
        try:
            if flags.value & SILENT:
                part = np.zeros((count.value, self.channels), np.float32)
            else:
                part = self._frames(data, count.value)
        finally:
            self.service.call(4, count.value, types=(U32,), name=self.name)
        self._lost |= bool(flags.value & DISCONTINUITY) and self._packets > 0              # the first one always says so
        self._packets += 1
        self._parts.append(part @ self.ears if self.ears is not None else part if self.channels == 2 else part[:, :2] if self.channels > 2 else part.repeat(2, 1))
        self._waiting += len(part)
        return True

    def read(self, raw: np.ndarray) -> int:
        """Frames read, 0 after an overrun."""
        while self._waiting < len(raw):
            if not self._fetch():
                self._wait()
        if self._lost:
            self._lost = False
            return 0
        at = 0
        while at < len(raw):
            part = self._parts[0][:len(raw) - at]
            raw[at:at + len(part)] = part
            at += len(part)
            if len(part) == len(self._parts[0]):
                self._parts.pop(0)
            else:
                self._parts[0] = self._parts[0][len(part):]
        self._waiting -= at
        return at

    def at_hand(self) -> np.ndarray | None:
        """Everything that is recorded, without waiting for more."""
        while self._fetch():
            pass
        parts, self._parts, self._waiting, self._lost = self._parts, [], 0, False
        return np.concatenate(parts) if parts else None

    @property
    def at_once(self) -> int:
        return self.period

    def waiting(self) -> int:
        """Frames that came with the last packet and were not read yet."""
        return self._waiting

    # ---- playing
    def _padding(self) -> int:
        n = c_uint32()
        self._do(6, byref(n), types=(P,))
        return n.value

    def _put(self, frames: np.ndarray):
        place = c_void_p()
        self.service.call(3, len(frames), byref(place), types=(U32, P), name=self.name)
        if self.channels != 2:                                        # the front speakers; one speaker gets both sides
            wide = np.zeros((len(frames), self.channels), np.float32)
            if self.channels > 2:
                wide[:, :2] = frames
            else:
                wide[:, 0] = frames.mean(axis=1)
            frames = wide
        frames = np.ascontiguousarray(frames, np.float32)
        ctypes.memmove(place, frames.ctypes.data, frames.nbytes)
        self.service.call(4, len(frames), 0, types=(U32, U32), name=self.name)
        self.written += len(frames)

    def write(self, frames: np.ndarray) -> bool:
        """False = the output had run empty."""
        if self.nonblock:
            return self._write_ahead(np.array(frames, np.float32))
        while len(frames):
            waiting = self._padding()
            if self.running and not waiting:
                return False
            part = frames[:self.size - waiting]
            if len(part):
                self._put(part)
                frames = frames[len(part):]
            if len(frames):
                self._wait()
        return True

    def _write_ahead(self, frames: np.ndarray) -> bool:
        """Never waits. Full: the rest is left out, the pace corrects it."""
        waiting = self._padding()
        if self.running and not waiting:
            return False
        frames = frames[:max(0, self.buffer * self.rate // RATE - waiting - self._spared)]
        if len(frames):
            self._spare.append(frames)
            self._spared += len(frames)
        self.pump()
        return True

    def pump(self):
        """Hand on what is kept here, as much as the system takes now."""
        room = self.size - self._padding() if self._spare else 0
        while self._spare and room:
            part = self._spare[0][:room]
            self._put(part)
            room -= len(part)
            self._spared -= len(part)
            if len(part) == len(self._spare[0]):
                self._spare.pop(0)
            else:
                self._spare[0] = self._spare[0][len(part):]

    def queued(self) -> int:
        """Frames that wait in the output, or less than 0 after it ran empty."""
        waiting = self._padding()
        return (waiting + self._spared) * RATE // self.rate if waiting else -1

    def delay(self) -> int:
        """Frames until what is written now is heard."""
        at, when = c_uint64(), c_uint64()
        if self.time.call(4, byref(at), byref(when), types=(P, P), name=self.name, fine=True) < 0:
            return 0
        since = time.perf_counter() - when.value / 1e7 if at.value else 0
        return max(0, round(((self.written + self._spared) / self.rate - at.value / self.ticks - min(.1, max(0, since))) * RATE))

    def begin(self, silence: int):
        if self.running:
            self._do(11)
            self.running = False
        self._do(12)
        self.written, self._spare, self._spared = 0, [], 0
        frames = np.zeros((max(1, silence * self.rate // RATE), 2), np.float32)
        if self.nonblock:
            self._write_ahead(frames)
        else:
            self._put(frames[:self.size])
        self._do(10)
        self.running = True


FULL = {16: 2 ** 15, 24: 2 ** 23, 32: 2 ** 31}


def to_whole(frames: np.ndarray, box: int, bits: int) -> np.ndarray:
    """Float samples as the whole numbers of a device: `bits` of them, in the upper end of `box`."""
    top = FULL[bits]
    x = np.clip(np.rint(frames.astype(np.float64) * top), -top, top - 1).astype(np.int64)
    if box == 16:
        return x.astype("<i2")
    if box == 24:
        return np.ascontiguousarray(x.astype("<i4")).view(np.uint8).reshape(len(x), -1, 4)[:, :, :3].copy()
    return (x << (box - bits)).astype("<i4")


def from_whole(data: bytes, box: int) -> np.ndarray:
    if box == 24:
        parts = np.frombuffer(data, np.uint8).reshape(-1, 3)
        wide = np.zeros((len(parts), 4), np.uint8)
        wide[:, 1:] = parts
        data, box = wide.tobytes(), 32
    return (np.frombuffer(data, {16: "<i2", 32: "<i4"}[box]).astype(np.float32) / np.float32(FULL[box])).reshape(-1, CHANNELS)


class Exclusive(Pcm):
    """The device for this program alone. The system asks for exactly one period at every event and takes nothing in between, so all the sound that waits
    is kept here. `period` of the caller does not count: it takes 3 ms, or 4 at rates that do not have a whole number of frames in a millisecond. USB
    counts in milliseconds: with 132 frames at 44.1 kHz the pedal's recording lost 114 frames a second, without a flag or a jump in its position."""
    LEAST, LEAST_UNEVEN = 30000, 40000                                # in units of 100 ns
    UNEVEN = 0x88890019                                               # AUDCLNT_E_BUFFER_SIZE_NOT_ALIGNED
    BOXES = ((32, 24), (24, 24), (32, 32), (16, 16))

    def _format(self) -> Format:
        self._activate(I_CLIENT, False)
        mix = POINTER(Format)()
        self._do(8, byref(mix), types=(P,))
        usual = mix.contents.rate
        ole.CoTaskMemFree(mix)
        for rate in (RATE,) if self.recording else dict.fromkeys((usual, 48000, RATE, 96000)):
            for box, bits in self.BOXES:
                f = Format(0xFFFE, CHANNELS, rate, rate * box // 4, box // 4, box, 22, bits, 3, WHOLE_SAMPLES)
                if self._do(7, 1, byref(f), None, types=(U32, P, P), fine=True) == 0:
                    return f
        raise OSError(errno.EINVAL, "no sample format this program knows for exclusive use", self.name)

    def _open(self, period: int, buffer: int):
        f, size, shortest = self._format(), c_uint32(), c_int64()
        self._do(9, None, byref(shortest), types=(P, P))
        length = max(self.LEAST_UNEVEN if f.rate % 1000 else self.LEAST, shortest.value)
        for again in (False, True):
            code = self._do(3, 1, EVENT, length, length, byref(f), None, types=(U32, U32, c_int64, c_int64, P, P), fine=() if again else (self.UNEVEN,))
            if code >= 0:
                break
            self._do(4, byref(size), types=(P,))                      # it says which length it wants, to a new client
            length = round(1e7 * size.value / f.rate)
            self._activate(I_CLIENT, False)
        self._do(4, byref(size), types=(P,))
        self.at_a_time, self.rate, self.channels, self.box, self.bits = size.value, f.rate, CHANNELS, f.bits, f.valid_bits
        self.period = round(size.value * RATE / f.rate)
        self.empty = False

    def _frames(self, data, count: int) -> np.ndarray:
        return from_whole(ctypes.string_at(data, count * self.box // 4), self.box)

    def _hand_over(self, frames: np.ndarray):
        place = c_void_p()
        self.service.call(3, len(frames), byref(place), types=(U32, P), name=self.name)
        whole = to_whole(frames, self.box, self.bits)
        ctypes.memmove(place, whole.ctypes.data, whole.nbytes)
        self.service.call(4, len(frames), 0, types=(U32, U32), name=self.name)
        self.written += len(frames)

    def _padding(self) -> int:
        return 0 if self.empty else self.at_a_time

    def write(self, frames: np.ndarray) -> bool:
        if self.empty:
            return False
        frames = np.array(frames, np.float32)[:max(0, self.buffer * self.rate // RATE - self._spared)]
        if len(frames):
            self._spare.append(frames)
            self._spared += len(frames)
        return True

    def pump(self):
        """At every event of the device, and only then."""
        n = self.at_a_time
        if not self.running or self.empty:
            return
        if self._spared < n:                                          # too late: silence, until the caller begins again
            self.empty = True
            return self._hand_over(np.zeros((n, CHANNELS), np.float32))
        kept = np.concatenate(self._spare)
        self._hand_over(kept[:n])
        self._spare, self._spared = [kept[n:]], len(kept) - n

    def queued(self) -> int:
        return -1 if self.empty else self._spared * RATE // self.rate

    def begin(self, silence: int):
        if self.running:
            self._do(11)
            self.running = False
        self._do(12)
        self.written, self.empty, self._spared = 0, False, max(0, silence) * self.rate // RATE
        self._spare = [np.zeros((self._spared, CHANNELS), np.float32)]
        self._hand_over(np.zeros((self.at_a_time, CHANNELS), np.float32))
        self._do(10)
        self.running = True
