"""MIDI on Windows (winmm), with the few names of python-rtmidi that `portable` uses.

python-rtmidi keeps Python's lock while it waits, without a limit, until Windows has delivered a message. A pedal that stopped taking data
then froze the whole app (GitHub issue 39). Here every port has a thread of its own, the calls let other threads run, and waiting has an end."""
from __future__ import annotations

import ctypes
import queue
import threading
from ctypes import byref, c_uint16, c_uint32, c_void_p, c_wchar

SEND_S = 10.0                # the pedal may be busy with its flash memory for a while
OPEN_S = CLOSE_S = 5.0
BUFFERS, BUFFER_BYTES = 8, 1024       # for what comes in; longer messages come in pieces
DONE, CALLBACK_EVENT = 1, 0x50000
WAIT_MS = 100

_lib = None
_abandoned = []              # memory that Windows may still use, for ports that did not close


class Header(ctypes.Structure):       # MIDIHDR
    _fields_ = [("data", c_void_p), ("length", c_uint32), ("recorded", c_uint32), ("user", c_void_p), ("flags", c_uint32),
                ("next", c_void_p), ("reserved", c_void_p), ("offset", c_uint32), ("more", c_void_p * 8)]


class InCaps(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("maker", c_uint16), ("product", c_uint16), ("version", c_uint32), ("name", c_wchar * 32), ("support", c_uint32)]


class OutCaps(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("maker", c_uint16), ("product", c_uint16), ("version", c_uint32), ("name", c_wchar * 32),
                ("technology", c_uint16), ("voices", c_uint16), ("notes", c_uint16), ("channels", c_uint16), ("support", c_uint32)]


def _load():
    """(winmm, kernel32)"""
    global _lib
    if _lib is None:
        mm, kernel = ctypes.WinDLL("winmm"), ctypes.WinDLL("kernel32")
        for way in ("In", "Out"):
            getattr(mm, f"midi{way}GetDevCapsW").argtypes = (c_void_p, c_void_p, c_uint32)
            getattr(mm, f"midi{way}Open").argtypes = (c_void_p, c_uint32, c_void_p, c_void_p, c_uint32)
            for name in ("PrepareHeader", "UnprepareHeader"):
                getattr(mm, f"midi{way}{name}").argtypes = (c_void_p, c_void_p, c_uint32)
            for name in ("Reset", "Close"):
                getattr(mm, f"midi{way}{name}").argtypes = (c_void_p,)
        mm.midiOutLongMsg.argtypes = mm.midiInAddBuffer.argtypes = (c_void_p, c_void_p, c_uint32)
        mm.midiOutShortMsg.argtypes = (c_void_p, c_uint32)
        mm.midiInStart.argtypes = (c_void_p,)
        kernel.CreateEventW.restype = c_void_p
        kernel.CreateEventW.argtypes = (c_void_p, c_uint32, c_uint32, c_void_p)
        kernel.WaitForSingleObject.argtypes = (c_void_p, c_uint32)
        kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = (c_void_p,)
        _lib = mm, kernel
    return _lib


def _check(code: int, what: str):
    if code:
        raise OSError(f"{what}: Windows error {code}")


class _Port:
    WAY, CAPS = "", None

    def __init__(self):
        self.mm, self.kernel = _load()
        self.handle, self.event = c_void_p(), None
        self.jobs, self.thread, self.stuck = queue.Queue(), None, False

    def _call(self, name, *args) -> int:
        return getattr(self.mm, f"midi{self.WAY}{name}")(*args)

    def get_ports(self) -> list:
        """With the number behind the name, as python-rtmidi gives them: two ports can have the same name."""
        names = []
        for i in range(self._call("GetNumDevs")):
            caps = self.CAPS()
            ok = self._call("GetDevCapsW", i, byref(caps), ctypes.sizeof(caps)) == 0
            names.append(f"{caps.name if ok else ''} {i}")
        return names

    # ---- the port's thread
    def _run(self):
        while True:
            job, answer, done = self.jobs.get()
            if job is None:
                return
            try:
                job()
            except Exception as error:                        # noqa: BLE001 - told to the thread that asked
                answer.append(error)
            done.set()

    def _do(self, job, seconds: float, what: str):
        """Let the port's thread do it; give up after so many seconds. The thread goes on by itself, nobody waits for it any more."""
        if self.stuck:
            raise TimeoutError(what)
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, daemon=True, name=f"midi {self.WAY}")
            self.thread.start()
        answer, done = [], threading.Event()
        self.jobs.put((job, answer, done))
        if not done.wait(seconds):
            self.stuck = True
            raise TimeoutError(what)
        if answer:
            raise answer[0]

    def _open(self, number: int):
        self.event = self.kernel.CreateEventW(None, 0, 0, None)
        _check(self._call("Open", byref(self.handle), number, self.event, None, CALLBACK_EVENT), "the port did not open")

    def _close(self):
        if self.handle:
            self._call("Reset", self.handle)                  # gives back all buffers
            self._give_back()
            self._call("Close", self.handle)
            self.handle = c_void_p()
        if self.event:
            self.kernel.CloseHandle(self.event)
            self.event = None

    def _give_back(self):
        pass

    def _release(self, header, memory):
        if self._call("UnprepareHeader", self.handle, byref(header), ctypes.sizeof(header)):
            _abandoned.append((header, memory))

    def open_port(self, number: int):
        self._do(lambda: self._open(number), OPEN_S, "the port did not open in time")

    def close_port(self):
        if self.thread is None:
            return
        done = threading.Event()
        self.jobs.put((self._close, [], done))
        self.jobs.put((None, None, None))
        if not self.stuck:
            done.wait(CLOSE_S)
        self.thread = None

    def delete(self):
        self.close_port()


class MidiOut(_Port):
    WAY, CAPS = "Out", OutCaps

    def _send(self, message: bytes):
        if message[0] != 0xF0:
            return _check(self._call("ShortMsg", self.handle, int.from_bytes(message[:3], "little")), "not sent")
        memory = ctypes.create_string_buffer(message, len(message))
        header = Header(data=ctypes.addressof(memory), length=len(message))
        _check(self._call("PrepareHeader", self.handle, byref(header), ctypes.sizeof(header)), "not prepared")
        code = self._call("LongMsg", self.handle, byref(header), ctypes.sizeof(header))
        while not code and not header.flags & DONE and not self.stuck:
            self.kernel.WaitForSingleObject(self.event, WAIT_MS)
        if self.stuck:
            _abandoned.append((header, memory))
        else:
            self._release(header, memory)
        _check(code, "not sent")

    def send_message(self, message):
        message = bytes(message)
        self._do(lambda: self._send(message), SEND_S, "the pedal takes no data")


class MidiIn(_Port):
    """Only system exclusive messages: `portable` needs no others."""
    WAY, CAPS = "In", InCaps

    def __init__(self):
        super().__init__()
        self.callback, self.buffers, self.at, self.open = lambda event, data=None: None, [], 0, False

    def ignore_types(self, **_):
        pass

    def set_callback(self, callback):
        self.callback = callback

    def _open(self, number: int):
        super()._open(number)
        for _ in range(BUFFERS):
            memory = ctypes.create_string_buffer(BUFFER_BYTES)
            header = Header(data=ctypes.addressof(memory), length=BUFFER_BYTES)
            _check(self._call("PrepareHeader", self.handle, byref(header), ctypes.sizeof(header)), "not prepared")
            self.buffers.append((header, memory))
            _check(self._call("AddBuffer", self.handle, byref(header), ctypes.sizeof(header)), "no buffer")
        _check(self._call("Start", self.handle), "not started")
        self.open = True

    def _run(self):
        """Between its jobs this thread waits for messages."""
        while True:
            try:
                job, answer, done = self.jobs.get(block=not self.open)
            except queue.Empty:
                self.kernel.WaitForSingleObject(self.event, WAIT_MS)
                self._take()
                continue
            if job is None:
                return
            try:
                job()
            except Exception as error:                        # noqa: BLE001
                answer.append(error)
            done.set()

    def _take(self):
        while True:                                           # Windows fills the buffers in the order it got them
            header, memory = self.buffers[self.at]
            if not header.flags & DONE:
                return
            data = memory.raw[:header.recorded]
            header.recorded, header.flags = 0, header.flags & ~DONE
            self.at = (self.at + 1) % len(self.buffers)
            if self._call("AddBuffer", self.handle, byref(header), ctypes.sizeof(header)):
                header.flags &= ~DONE                         # the pedal is gone: the buffer stays out
            if data:
                self.callback((data, 0.0))

    def close_port(self):
        if self.open and self.event:
            self.kernel.SetEvent(self.event)                  # do not wait for the next look
        super().close_port()

    def _close(self):
        self.open = False
        super()._close()

    def _give_back(self):
        for header, memory in self.buffers:
            self._release(header, memory)
        self.buffers = []
