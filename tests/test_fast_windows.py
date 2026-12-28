"""The fast way on Windows: headphones for this program alone, the other programs mixed in, the default output changed and put back. No device is opened."""
import errno
import json
import sys
import threading

import numpy as np
import pytest

if sys.platform != "win32":
    pytest.skip("Windows only", allow_module_level=True)

from gp100mods import equalizer_apo as A  # noqa: E402
from gp100mods import fast_windows as F  # noqa: E402
from gp100mods import listen as L  # noqa: E402
from gp100mods import wasapi as W  # noqa: E402


class Alone(W.Exclusive):
    """An exclusive output without a device: `out` is what it was given."""

    def __init__(self, rate=48000, at_a_time=144):
        self.name, self.rate, self.at_a_time, self.period = "fake", rate, at_a_time, round(at_a_time * W.RATE / rate)
        self.buffer, self.running, self.written, self.empty, self.box, self.bits, self.beside = 4096, False, 0, False, 24, 24, None
        self._spare, self._spared, self.out = [], 0, []

    def _do(self, place, *args, types=(), fine=()):
        return 0

    def _hand_over(self, frames):
        assert len(frames) == self.at_a_time                          # exactly one period, or Windows refuses it
        self.out.append(W.from_whole(W.to_whole(frames, self.box, self.bits).tobytes(), self.box))

    def delay(self):
        return self.queued()

    def close(self):
        pass


@pytest.mark.parametrize("box, bits", W.Exclusive.BOXES)
def test_samples_survive_every_format_and_too_loud_ones_are_cut(box, bits):
    x = np.array([[0, 1.5], [-1.5, .5], [-.25, 1e-3]], np.float32)
    data = W.to_whole(x, box, bits)
    assert data.nbytes == 3 * box // 4
    assert np.abs(W.from_whole(data.tobytes(), box) - x.clip(-1, 1)).max() <= 1.01 / 2 ** (bits - 1) + 1e-7


def test_every_event_takes_one_period_and_nothing_is_lost():
    s, sound = Alone(), np.linspace(-.9, .9, 2000, dtype=np.float32)[:, None].repeat(2, 1)
    s.begin(0)
    for a in range(0, 2000, 100):
        assert s.write(sound[a:a + 100])
        while s._spared >= 144:
            s.pump()
    got = np.concatenate(s.out)[144:]
    assert np.abs(got - sound[:len(got)]).max() < 1e-6 and len(got) == 1872
    assert s.queued() == 128 * W.RATE // 48000
    s.pump()                                                          # 128 are not enough
    assert s.queued() == -1 and not s.write(sound[:10]) and not s.out[-1].any()
    s.begin(441)
    assert s.queued() == 441


class Program:
    """Another program's sound as a loopback gives it: 441 frames at a time, `ppm` faster than the pedal's clock."""

    def __init__(self, ppm=0.0):
        self.rate, self.due, self.count, self.plays, self.closed = 1 + ppm * 1e-6, 0.0, 0, True, False

    def tick(self, frames):
        self.due += frames * self.rate

    def at_hand(self):
        n = int(self.due // 441) * 441
        self.due -= n
        if not n or not self.plays:
            return None
        at = np.arange(self.count, self.count + n)
        self.count += n
        return (.5 * np.sin(2 * np.pi * 441 / W.RATE * at)).astype(np.float32)[:, None].repeat(2, 1)

    def close(self):
        self.closed = True


@pytest.mark.parametrize("ppm", (-300, 0, 300))
def test_other_programs_are_heard_without_clicks_and_not_much_later(ppm):
    program = Program(ppm)
    heard, out, waits = F.Heard("x", program), [], []
    for n in range(40000):                                            # 29 s
        program.tick(32)
        if n % 4 == 0:
            heard.fetch()
        part = heard.take(32)
        if part is not None:
            out.append(part)
            waits.append(len(heard.kept))
    y = np.concatenate(out)[:, 0]
    assert len(y) > 39950 * 32 and not heard.idle and max(waits[20000:]) < 1000
    assert np.abs(y[200:][2:] - 2 * np.cos(2 * np.pi * 441 / W.RATE) * y[200:][1:-1] + y[200:][:-2]).max() < 2e-4
    program.plays = False
    while heard.take(32) is not None:
        pass
    assert heard.idle and heard.take(32) is None                      # silence costs nothing and is no error


@pytest.fixture
def windows(monkeypatch):
    """Defaults, devices and volumes of a made-up Windows."""
    class Fake:
        devices = [("screen", "Screen", False), ("phones", "Phones", False), ("mixer", "Mixer", True)]
        default = {0: "phones", 1: "phones", 2: "mixer"}
        volumes = {"screen": (.5, False, .8), "phones": (.5, True, .8), "mixer": (.25, False, .5), "pedal": (.8, True, .9)}
        forms = {"screen": 9, "phones": 3}
        log = []
    fake = Fake()
    fake.default, fake.volumes, fake.log = dict(Fake.default), dict(Fake.volumes), []

    def set_default(device, role):
        fake.log.append((device, role))
        fake.default[role] = device
        return True
    monkeypatch.setattr(F, "outputs", lambda: fake.devices)
    monkeypatch.setattr(F, "set_default", set_default)
    monkeypatch.setattr(W, "default_output", lambda role=0: fake.default[role])
    monkeypatch.setattr(W, "volume", lambda device: fake.volumes[device])
    monkeypatch.setattr(W, "form", lambda device: fake.forms.get(device))
    return fake


def test_the_headphones_are_found(windows):
    assert F.headphones("screen") == "screen" and F.headphones("gone") == "phones"
    windows.default = dict.fromkeys(range(3), "mixer")                # a virtual mixer: the headphones behind it, not the screen
    assert F.headphones() == "phones"
    windows.devices = [d for d in windows.devices if d[2]]
    assert F.headphones() is None


def test_the_default_output_is_changed_only_where_it_must_be_and_put_back(windows, tmp_path):
    note = tmp_path / "new" / "note.json"
    assert F.take_over("phones", "pedal", note) and windows.default == {0: "pedal", 1: "pedal", 2: "mixer"}
    windows.default[1] = "screen"                                     # the player chose another one meanwhile: that stays
    assert F.put_back(note) and windows.default == {0: "phones", 1: "screen", 2: "mixer"} and not note.exists()
    assert F.put_back(note)                                           # nothing to do
    windows.log.clear()
    assert not F.take_over("other", "pedal", note) and not windows.log and not note.exists()


def test_the_old_output_is_not_forgotten_while_it_is_unplugged(windows, tmp_path):
    note, devices = tmp_path / "note.json", windows.devices
    F.take_over("phones", "pedal", note)
    windows.devices = devices[:1]
    assert not F.put_back(note) and note.exists() and windows.default[0] == "pedal"
    windows.devices = devices
    assert F.put_back(note) and windows.default[0] == "phones" and not note.exists()
    note.write_text("{half", encoding="utf-8")
    assert F.put_back(note) and not note.exists()


def test_volumes(windows):
    fast = F.Fast("phones", "pedal")
    windows.default = {0: "pedal", 1: "pedal", 2: "mixer"}
    fast.look()
    assert fast.gain == 1.0 and fast.wanted == ("pedal", "mixer")     # the headphones do their own volume
    assert fast.volumes == {"pedal": 1.0, "mixer": 1.0}               # as loud as before the change; what Windows does is in the recording
    windows.volumes["pedal"] = (.4, True, .6)                             # a volume key
    fast.look()
    assert fast.volumes["pedal"] == .5
    windows.volumes["phones"] = (0.0, True, .8)
    fast.look()
    assert fast.gain == 0                                             # muted
    fast.names["mixer"] = "SteelSeries Sonar - Gaming (x)"
    fast.look()
    assert fast.volumes["mixer"] == 2                                 # Sonar: by the slider's place, .5, instead of the .25 Windows makes of it
    windows.volumes["mixer"] = (0.0, False, .5)
    fast.look()
    assert fast.volumes["mixer"] == 0
    fast = F.Fast("screen", "pedal")
    fast.look()
    assert fast.gain == .5                                            # Windows would do it, but an exclusive stream passes by that


PEACE = """Device: Some Phones {phones}
Channel: all
Preamp: -3 dB
Channel: L
Preamp: -1 dB
Channel: R
Preamp: 3.4 dB
Device: Another {screen}
Preamp: -30 dB
"""


def test_the_balance_of_equalizer_apo(tmp_path):
    def db(name="Phones (8- Some)", device="{0.0}.{phones}"):
        left, right, filters = A.balance(device, name, tmp_path)
        return round(20 * np.log10(left), 3), round(20 * np.log10(right), 3), filters
    assert db() == (0, 0, False)                                      # no file
    (tmp_path / "config.txt").write_text("# Preamp: 9 dB\nInclude: peace.txt\n")
    (tmp_path / "peace.txt").write_text(PEACE)
    assert db() == (-4, .4, False) and db("Other", "{0.0}.{other}") == (0, 0, False)
    (tmp_path / "peace.txt").write_text(PEACE.replace("Channel: L", "Filter 1: OFF PK Fc 50 Hz\nChannel: L"))
    assert not db()[2]
    (tmp_path / "peace.txt").write_text(PEACE.replace("Channel: L", "Filter 1: ON PK Fc 50 Hz Gain -3 dB Q 1\nChannel: L"))
    assert db() == (-4, .4, True)
    (tmp_path / "peace.txt").write_text("If: 1 == 2\n" + PEACE)
    assert db() == (0, 0, True)
    (tmp_path / "peace.txt").write_text("Include: peace.txt")         # in a circle
    assert db() == (0, 0, True)
    assert A.folder("{0.0}.{no such device}") is None


def test_many_speakers_become_two_ears_without_getting_softer():
    ears = W.fold(8, 0x63F)
    music = np.zeros((10, 8), np.float32)
    music[:, 0], music[:, 1] = .5, -.25
    assert np.array_equal(music @ ears, np.array([[.5, -.25]] * 10, np.float32))
    assert ears.shape == (8, 2) and not ears[3].any() and np.allclose(ears[2], .707)
    assert np.array_equal(W.fold(1, 4), [[1, 1]]) and W.fold(4, 3).shape == (4, 2)


def test_too_loud_together_gets_softer_and_comes_back(windows):
    fast = F.Fast("phones", "pedal")
    fast.gain, loud, soft = 1.0, np.full((32, 2), 2.0, np.float32), np.full((32, 2), .5, np.float32)
    out = [fast.mix(loud, 1.0) for _ in range(50)]
    assert max(np.abs(x).max() for x in out) <= 1.0001 and abs(out[-1].min() - 1) < 1e-3
    back = [fast.mix(soft, 1.0) for _ in range(3000)]
    assert back[0].max() < .3 and np.allclose(back[-1], .5)


def test_guitar_and_programs_in_one_sound_through_the_whole_loop(windows, monkeypatch):
    program, sink, stop, lines = Program(), Alone(), threading.Event(), []
    windows.default = dict.fromkeys(range(3), "pedal")

    class Guitar:
        format, period, at_once, beside, blocks = L.FLOAT, 176, 176, None, 0

        def read(self, raw):
            self.blocks += 1
            if self.blocks == 3:                                      # a gap while nothing is heard yet is none
                return 0
            program.tick(len(raw))
            raw[:] = .25
            if self.blocks * 32 * 48000 // W.RATE // 144 > len(sink.out) - 1:
                sink.pump()
            feeding[0] = self.blocks > 5000
            if self.blocks >= 6000 and any("gaps" in x for x in lines):    # twice a second
                stop.set()
            return len(raw)

        def waiting(self):
            return 0

        def close(self):
            pass
    fast, feeding = F.Fast("phones", "pedal"), [False]
    fast.feeding = feeding
    monkeypatch.setattr(fast, "source", lambda *a: Guitar())
    monkeypatch.setattr(fast, "sink", lambda buffer: sink)
    monkeypatch.setattr(F, "Heard", lambda device, make=F.Heard: make(device, program))
    monkeypatch.setattr(fast, "_watch", lambda: None)
    monkeypatch.setattr(A, "balance", lambda device, name: (1.0, .5, False))
    L.listen("pedal", "phones", [1.0], lambda **line: lines.append(line), stop, spare=128, fast=fast)
    both = np.concatenate(sink.out)
    y = both[:, 0]
    assert np.abs(both[:, 1] - y / 2).max() < 1e-5                    # the balance, on everything that is heard
    last = np.flatnonzero(y)[-1] + 1
    faded = L.FADE * L.BLOCK * 48000 // W.RATE + 200                  # it is stopped with a fade, then the output runs empty
    middle, end, fade = y[96000:120000], y[last - 20000:last - faded], y[last - faded:]
    assert abs(middle.mean() - .25) < 1e-3 and abs(middle.max() - .75) < .01                    # the guitar and the tone above it
    assert np.abs(end - .25).max() < 1e-3                             # what the app plays into the effects is not heard a second time
    assert -.01 < np.diff(fade).min() and np.diff(fade).max() < 1e-6 and fade[-1] == 0          # and stops without a click
    last = [x for x in lines if "level" not in x][-1]
    assert last["fast"] == "all" and last["gaps"] == 0 and program.closed


def run_main(monkeypatch, tmp_path, listens, *more):
    said = []
    monkeypatch.setattr(L, "listen", listens)
    monkeypatch.setattr(W, "pedal_output", lambda: "pedal")
    monkeypatch.setattr(L, "realtime", lambda: True)
    monkeypatch.setattr("builtins.print", lambda text, **_: said.append(json.loads(text)))
    monkeypatch.setattr(sys, "stdin", iter(()))
    return L.main(["--fast", "--note", str(tmp_path / "note.json"), *more]), said


def test_whatever_happens_the_output_is_put_back(windows, monkeypatch, tmp_path):
    seen = []

    def gone(*args, **kw):
        seen.append(windows.default[0])
        raise W.problem(0x88890004, "phones")
    code, said = run_main(monkeypatch, tmp_path, gone)
    assert code == 1 and "output does not work" in said[0]["error"] and seen == ["pedal"] and windows.default[0] == "phones"


def test_headphones_that_refuse_play_the_usual_way(windows, monkeypatch, tmp_path):
    ways = []

    def refuse(capture, device, *args, fast=None, more=None, **kw):
        ways.append((device, windows.default[0], more))
        if fast:
            raise F.Refused("not allowed")
    assert run_main(monkeypatch, tmp_path, refuse)[0] == 0
    assert ways == [("phones", "pedal", None), ("phones", "phones", {"fast": "no", "why": "not allowed"})]


def test_busy_headphones_are_waited_for_and_the_guitar_is_not_taken_from_others(windows, monkeypatch):
    tries = []

    def make(name, stream, *a, **kw):
        tries.append(name)
        if len(tries) < 3:
            raise OSError(errno.EBUSY, "in use", name)
        return "stream"
    monkeypatch.setattr(F, "Exclusive", make)
    monkeypatch.setattr(F, "Pcm", lambda *a, **kw: "shared")
    monkeypatch.setattr(W, "pedal", lambda flow: "microphone")
    monkeypatch.setattr(W, "others_use", lambda device: True)
    fast = F.Fast("phones", "pedal")
    assert fast.sink(4096) == "stream" and len(tries) == 3
    assert fast.source("pedal", 32, 1024) == "shared" and not fast.alone and len(tries) == 3
    monkeypatch.setattr(W, "others_use", lambda device: False)
    assert fast.source("pedal", 32, 1024) == "stream" and fast.alone
    fast = F.Fast("phones", "pedal", share=True)                      # nobody records yet, but a voice message may come
    assert fast.source("pedal", 32, 1024) == "shared" and not fast.alone and len(tries) == 4


def test_the_choice_in_the_app(monkeypatch, tmp_path):
    pytest.importorskip("PySide6")
    from conftest import themed_app
    from gp100mods import valeton
    from gp100mods.app import sound_buffers as B
    from gp100mods.app.computer_sound import ComputerCard, ComputerSound
    themed_app()
    monkeypatch.setattr(valeton, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(B, "outputs", lambda: [("phones", "Phones")])
    back = []
    monkeypatch.setattr(F, "put_back", lambda note: back.append(note) or True)
    (tmp_path / "default_output.json").write_text("{}")
    sound = ComputerSound(command=[sys.executable, "-c", "import sys; sys.stdin.read()"])
    assert back == [sound.note]                                       # the last run may have crashed
    view, before = ComputerCard(sound).buffers, sound.buffers.mode
    try:
        assert before == B.FAST and [view.mode.itemData(i) for i in range(view.mode.count())] == [B.FAST, B.AUTO]
        for old in (B.SHORTEST, B.BY_HAND):                           # chosen in an older version
            sound.buffers.mode = old
            sound.buffers.store()
            assert B.Choice().mode == B.FAST

        def choose(box, value):
            box.setCurrentIndex(box.findData(value))
            box.activated.emit(box.currentIndex())
        choose(view.mode, B.AUTO)
        assert view.headphones.isHidden() and view.others.isHidden() and view.share.isHidden() and "mixer" in view.means.text() and not sound.buffers.arguments()
        choose(view.mode, B.FAST)
        assert not view.headphones.isHidden() and "volume keys" in view.means.text()
        sound.start()
        args = sound.process.arguments()
        assert args[args.index("--others") + 1] == "1.0"
        view.others_volume.setValue(100)
        assert sound.buffers.arguments()[:3] == ["--fast", "--others", "4.0"] and ComputerSound().buffers.others == 100
        assert "--fast" in args and "--headphones" not in args and args[args.index("--note") + 1] == str(sound.note)
        assert "--share" in args and not view.share.isHidden()
        view.share.click()                                            # the sound starts again without it
        assert sound.on and "--share" not in sound.process.arguments() and not ComputerSound().buffers.share
        view.share.click()
        assert "--share" in sound.process.arguments() and ComputerSound().buffers.share
        choose(view.headphones, "phones")
        assert sound.on and sound.process.arguments()[sound.process.arguments().index("--headphones") + 1] == "phones"
        assert ComputerSound().buffers.headphones == "phones"
        sound.state = {"delay_ms": 14.0, "gaps": 0, "block": 176, "spare": 128, "least": 128, "system": [132, 44100], "fast": "no", "why": "a reason"}
        view.show_state()
        assert "a reason" in view.text.text()
    finally:
        sound.stop()
        sound.buffers.mode, sound.buffers.headphones, sound.buffers.others = before, "", 50
        sound.buffers.store()
