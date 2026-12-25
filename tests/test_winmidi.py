"""Windows MIDI without Windows: winmm is replaced. The point: a pedal that takes no data must not stop the app (GitHub issue 39)."""
import ctypes
import threading
import time

import pytest

from gp100mods.pedal import winmidi as W


class Kernel:
    """Events as Windows has them (they fall back when somebody was woken)."""

    def __init__(self):
        self.events = {}

    def CreateEventW(self, *_):
        self.events[len(self.events) + 1] = threading.Event()
        return len(self.events)

    def WaitForSingleObject(self, number, ms):
        if self.events[number].wait(ms / 1000):
            self.events[number].clear()

    def SetEvent(self, number):
        self.events[number].set()

    def CloseHandle(self, _):
        return 1


class Winmm:
    def __init__(self, kernel):
        self.kernel, self.sent, self.calls, self.waiting, self.stuck = kernel, [], [], [], False
        self.events, self.gone = {}, False

    def __getattr__(self, name):                              # everything else just works
        def call(*_):
            self.calls.append(name)
            return 0
        return call

    def midiOutGetNumDevs(self):
        return 2

    def midiOutGetDevCapsW(self, number, caps, _size):
        caps._obj.name = "Valeton GP-100"
        return 0

    def _open(self, way, handle, event):
        handle._obj.value = 7
        self.events[way] = event
        return 0

    def midiOutOpen(self, handle, _number, event, *_):
        return self._open("out", handle, event)

    def midiInOpen(self, handle, _number, event, *_):
        return self._open("in", handle, event)

    def midiOutLongMsg(self, _handle, header, _size):
        h = header._obj
        self.sent.append(ctypes.string_at(h.data, h.length))
        if not self.stuck:
            h.flags |= W.DONE
            self.kernel.SetEvent(self.events["out"])
        return 0

    def midiInAddBuffer(self, _handle, header, _size):
        if self.gone:
            return 5
        self.waiting.append(header._obj)
        return 0

    def comes(self, data):
        h = self.waiting.pop(0)
        ctypes.memmove(h.data, data, len(data))
        h.recorded, h.flags = len(data), h.flags | W.DONE
        self.kernel.SetEvent(self.events["in"])


@pytest.fixture
def mm(monkeypatch):
    kernel = Kernel()
    mm = Winmm(kernel)
    monkeypatch.setattr(W, "_lib", (mm, kernel))
    monkeypatch.setattr(W, "_abandoned", [])
    return mm


def wait_for(what, seconds=3):
    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(.005)
    assert what()


def test_send_and_close(mm):
    out = W.MidiOut()
    assert out.get_ports() == ["Valeton GP-100 0", "Valeton GP-100 1"]
    out.open_port(1)
    for i in range(50):
        out.send_message([0xF0, i, 0xF7])
    out.close_port()
    out.delete()                                              # as portable does: a second time does no harm
    assert mm.sent == [bytes([0xF0, i, 0xF7]) for i in range(50)]
    assert mm.calls.count("midiOutUnprepareHeader") == 50 and mm.calls[-1] == "midiOutClose" and not W._abandoned


def test_a_pedal_that_takes_no_data_is_an_error_and_no_freeze(mm, monkeypatch):
    monkeypatch.setattr(W, "SEND_S", .2)
    out = W.MidiOut()
    out.open_port(0)
    mm.stuck = True
    start = time.monotonic()
    with pytest.raises(OSError):
        out.send_message(b"\xf0\x01\xf7")
    with pytest.raises(OSError):                              # at once now
        out.send_message(b"\xf0\x02\xf7")
    out.close_port()
    assert time.monotonic() - start < 1
    wait_for(lambda: "midiOutClose" in mm.calls)
    assert mm.sent == [b"\xf0\x01\xf7"] and len(W._abandoned) == 1               # Windows may still read this memory


def test_a_call_that_never_returns_is_left_behind(mm, monkeypatch):
    monkeypatch.setattr(W, "OPEN_S", .1)
    never = threading.Event()
    mm.midiOutOpen = lambda *_: never.wait(5) and 0 or 0
    out = W.MidiOut()
    with pytest.raises(OSError):
        out.open_port(0)
    out.close_port()
    never.set()


def test_a_refused_port_is_an_error(mm):
    mm.midiOutOpen = lambda *_: 4                             # MMSYSERR_ALLOCATED
    out = W.MidiOut()
    with pytest.raises(OSError, match="4"):
        out.open_port(0)
    out.close_port()


def test_messages_come_in_order_also_long_ones_in_pieces(mm):
    got, port = [], W.MidiIn()
    port.ignore_types(sysex=False, timing=True, active_sense=True)
    port.set_callback(lambda event, _=None: got.append(bytes(event[0])))
    port.open_port(0)
    pieces = [bytes([0xF0, i % 128]) + bytes(W.BUFFER_BYTES - 2) for i in range(3 * W.BUFFERS)]
    for piece in pieces:
        wait_for(lambda: mm.waiting)
        mm.comes(piece)
    wait_for(lambda: len(got) == len(pieces))
    port.close_port()
    assert got == pieces and mm.calls.count("midiInUnprepareHeader") == W.BUFFERS and mm.calls[-1] == "midiInClose"


def test_the_pedal_is_unplugged_while_it_is_listened_to(mm):
    got, port = [], W.MidiIn()
    port.set_callback(lambda event, _=None: got.append(event[0]))
    port.open_port(0)
    mm.gone = True
    mm.comes(b"\xf0\xf7")
    wait_for(lambda: got)
    port.close_port()
    assert got == [b"\xf0\xf7"]
