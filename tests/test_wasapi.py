"""Windows' sound system behind the interface of listen.Pcm. No sound device is opened: the few calls that reach one are replaced."""
import errno
import sys

import numpy as np
import pytest

if sys.platform != "win32":
    pytest.skip("Windows only", allow_module_level=True)

from gp100mods import listen as L  # noqa: E402
from gp100mods import wasapi as W  # noqa: E402


class Fake(W.Pcm):
    """A stream without a device: what is played lands in `out`, the system takes it in `tick`."""

    def __init__(self, size=281, rate=W.RATE, buffer=4096, nonblock=True):
        self.name, self.size, self.rate, self.channels, self.nonblock = "fake", size, rate, 2, nonblock
        self.buffer, self.running, self.written = buffer, False, 0
        self._spare, self._spared, self.beside, self.inside, self.out = [], 0, None, 0, []
        self._parts, self._waiting, self._lost, self._packets, self.packets = [], 0, False, 0, []

    def _do(self, place, *args, types=(), fine=()):
        if place == 12:
            self.inside = 0
        return 0

    def _padding(self):
        return self.inside

    def _put(self, frames):
        assert len(frames) <= self.size - self.inside
        self.out.append(np.array(frames))
        self.inside += len(frames)
        self.written += len(frames)

    def tick(self, frames=128):
        self.inside = max(0, self.inside - frames)

    def _fetch(self):
        part = self.packets.pop(0)
        self._parts.append(part)
        self._waiting += len(part)
        return True

    def close(self):
        pass


def test_the_pedal_is_found_by_its_usb_numbers_or_its_name():
    assert W.is_the_pedal("Line (Something)", r"{1}.USB\VID_84EF&PID_0021&MI_00\9&34BBCD4&0&0000")
    assert W.is_the_pedal("Speakers (GP-100 Audio)", "") and W.is_the_pedal("Line (OpenGP100)", "")
    assert not W.is_the_pedal("Headphones (Arctis Nova 5)", r"{1}.USB\VID_1038&PID_2232&MI_00\9&617F74C&0&0000")


def test_more_than_the_system_takes_at_once_is_kept_and_played_in_order():
    s, sound = Fake(), np.arange(2000, dtype=np.float32)[:, None].repeat(2, 1)
    s.begin(100)
    assert s.write(sound[:1000]) and s.queued() == 1100 and s.inside == s.size
    at = 1000
    for _ in range(40):
        s.tick()
        s.pump()
        if at < 2000:
            assert s.write(sound[at:at + 100])
            at += 100
    assert np.array_equal(np.concatenate(s.out)[100:], sound) and s.queued() == -1 and not s.write(sound[:10])


def test_a_full_output_leaves_sound_out_instead_of_waiting():
    s = Fake(buffer=600)
    s.begin(100)
    assert s.write(np.zeros((5000, 2), np.float32)) and s.queued() == 600


def test_frames_are_counted_at_the_pedals_rate_whatever_the_output_runs_at():
    s = Fake(size=612, rate=96000)
    s.begin(441)
    assert abs(s.queued() - 441) <= 1 and len(np.concatenate(s.out)) + s._spared == 960


def test_blocks_are_cut_from_packets_of_any_size():
    s, sound = Fake(), np.arange(3 * 309, dtype=np.float32)[:, None].repeat(2, 1)
    s.packets = [sound[:309], sound[309:618], sound[618:]]
    raw, got = np.zeros((32, 2), np.float32), []
    for _ in range(28):
        assert s.read(raw) == 32
        got.append(raw.copy())
    assert np.array_equal(np.concatenate(got), sound[:28 * 32]) and s.waiting() == 3 * 309 - 28 * 32
    s.packets, s._lost = [sound[:309]], True
    assert s.read(raw) == 0 and s.read(raw) == 32                     # an overrun is told once, the sound after it is there


def test_errors_say_what_to_do(monkeypatch):
    monkeypatch.setattr(W, "pedal", lambda flow: None)
    with pytest.raises(OSError) as e:
        L.Pcm(L.PEDAL, L.CAPTURE_STREAM, (L.S32,), 32, 1024)
    assert "does not see" in L.explain(e.value, L.PEDAL)
    assert "Another program" in L.explain(W.problem(0x8889000A, L.PEDAL), L.PEDAL)
    assert "does not see" in L.explain(W.problem(0x88890004, L.PEDAL), L.PEDAL)
    assert "Microphone" in L.explain(W.problem(0x80070005, L.PEDAL), L.PEDAL)
    assert W.problem(-0x7FF8FFFB, "x").errno == errno.EACCES           # as ctypes gives it: a negative number


def test_a_computer_without_sound_devices_is_no_error(monkeypatch):
    def nothing():
        raise W.problem(0x80070490)
    monkeypatch.setattr(W, "_enumerator", nothing)
    assert W.default_output() is None and W.pedal_output() is None and not L.plays_on_the_pedal()
