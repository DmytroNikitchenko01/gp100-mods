"""The pedal's sound on the computer: the loop between two sound cards that do not run equally fast, and the switch in the app."""
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from gp100mods import listen as L

TONE = 2 * np.pi * 441 / L.RATE


def test_the_resampler_is_clean():
    for hz in (441, 5000, 15000):
        w, step, r = 2 * np.pi * hz / L.RATE, 1.0003, L.Resampler()
        x = np.sin(w * np.arange(L.RATE))[:, None].repeat(2, 1).astype(np.float32)
        y = np.concatenate([r.run(x[i:i + 64], step) for i in range(0, len(x) - 64, 64)])
        assert y.dtype == np.float32 and abs(len(y) - len(x) / step) < 100
        t = np.arange(len(y))[1000:]
        waves = np.stack([np.sin(w * step * t), np.cos(w * step * t)], 1)
        fit, *_ = np.linalg.lstsq(waves, y[1000:, 0], rcond=None)
        assert abs(np.hypot(*fit) - 1) < 1e-3 and np.abs(y[1000:, 0] - waves @ fit).max() < 1e-4


class Cards:
    """Two sound cards on one clock (the pedal's): the output runs `ppm` faster and takes `period` frames at a time."""

    def __init__(self, ppm, period, blocks, late_at=()):
        self.ppm, self.taken, self.blocks, self.late_at = ppm, period, blocks, late_at
        self.now = self.due = 0.0
        self.count, self.queue, self.out, self.empty, self.low, self.lines = 0, 0, [], 0, [], []
        self.head_start, self.stop = 0, threading.Event()
        self.slow, self.slow_at, self.heals, self.outputs = 1.0, None, True, 0      # from this block on it takes less, until it is opened anew

    def __call__(self, name, stream, formats, period, buffer, nonblock=False):
        card = self
        if nonblock:
            self.outputs += 1
            self.slow = 1.0 if self.heals else self.slow

        class Pcm:
            format, rate, at_once = L.S32, L.RATE, L.BLOCK

            def __init__(self):
                self.period, self.buffer = card.taken, buffer

            def read(self, raw):
                at = np.arange(card.count, card.count + len(raw))
                raw[:] = (np.sin(TONE * at) * 2 ** 30).astype(raw.dtype)[:, None]
                card.count += len(raw)
                card.now += len(raw) + (3000 if card.count // len(raw) in card.late_at else 0)      # the computer had no time
                if card.count // len(raw) == card.slow_at:
                    card.slow = .6
                if card.count >= card.blocks * len(raw) and not card.stop.is_set():
                    card.stop.set()
                    card.until = len(card.out)                    # after that it fades out
                return len(raw)

            def waiting(self):
                return L.BLOCK

            def queued(self):
                while card.due <= card.now:
                    card.due += card.taken / (1 + card.ppm * 1e-6) / card.slow
                    card.queue -= card.taken
                    if card.queue < 0:
                        card.queue = 0
                        card.empty += 1
                        return -1
                card.low.append(card.queue)
                return card.queue

            def write(self, frames):
                assert frames.dtype == np.float32
                card.out.append(frames.copy())
                card.queue += len(frames)
                return True

            def begin(self, silence):
                card.queue, card.due = silence, card.now + card.taken + card.head_start

            def delay(self):
                return card.queue

            def close(self):
                pass
        return Pcm()

    def run(self, monkeypatch, volume=1.0):
        monkeypatch.setattr(L, "Pcm", self)
        # its reports come by the clock: the cards' own one, or a fast computer is done before the first of them
        monkeypatch.setattr(L, "time", SimpleNamespace(**{**vars(time), "perf_counter": lambda: self.now / L.RATE}))
        L.listen("pedal", "output", [volume], lambda **line: self.lines.append(line), self.stop)
        return np.concatenate(self.out[:self.until])[:, 0]


@pytest.mark.parametrize("ppm", (-200, 0, 90, 300))
def test_the_buffer_stays_short_whatever_the_clocks_do(monkeypatch, ppm):
    cards = Cards(ppm, 128, 30000)                                    # 43 seconds
    y = cards.run(monkeypatch, volume=0.5)
    assert cards.empty == 0
    late = cards.low[15000:]
    assert L.SPARE - 90 < min(late) and max(late) < L.SPARE + 128 + 90
    y = y[len(y) // 2:]                                               # half as loud as the pedal's 0.5, and without a click
    assert abs(np.abs(y).max() - 0.25) < 0.002
    assert np.abs(y[2:] - 2 * np.cos(TONE) * y[1:-1] + y[:-2]).max() < 1e-4


def test_what_piles_up_while_the_output_starts_is_left_out(monkeypatch):
    cards = Cards(0, 128, 1500)
    cards.head_start = 2500                                           # frames the output did not take while it was starting
    y = cards.run(monkeypatch)
    after = L.START * L.WINDOW + 60                                   # a third of a second
    assert max(cards.low[:after - 60]) > 2500 and max(cards.low[after:]) < L.SPARE + 128 + 90 and cards.empty == 0
    heard = np.flatnonzero(np.abs(y) > 0)[0]
    assert heard > 2500 and np.abs(y[heard + 300:][2:] - 2 * np.cos(TONE) * y[heard + 300:][1:-1] + y[heard + 300:][:-2]).max() < 1e-4


def test_after_a_gap_it_keeps_more_in_reserve(monkeypatch):
    cards = Cards(50, 128, 20000, late_at=(3000, 6000))
    cards.run(monkeypatch)
    assert cards.empty >= 2 and min(cards.low[-3000:]) > L.SPARE + L.SPARE_STEP - 70


def test_an_output_that_got_stuck_is_opened_anew(monkeypatch):
    """Heard on 27 Dec 2026: 1,900 frames waited for good, whole pieces were left out all the time, and nothing was counted."""
    cards = Cards(0, 128, 12000)
    cards.slow_at = 3000
    y = cards.run(monkeypatch)
    assert cards.outputs == 2 and max(x.get("gaps", 0) for x in cards.lines) == 1 and max(cards.low[-6000:]) < L.SPARE + 128 + 90
    y = y[-4000 * L.BLOCK:]                                           # clean again
    assert np.abs(y[2:] - 2 * np.cos(TONE) * y[1:-1] + y[:-2]).max() < 1e-4


def test_an_output_that_stays_slow_is_not_opened_for_ever(monkeypatch):
    cards = Cards(0, 128, 12000)
    cards.slow_at, cards.heals = 3000, False
    cards.run(monkeypatch)
    assert cards.outputs == 1 + L.TRIES and max(x.get("gaps", 0) for x in cards.lines) > L.TRIES


def test_headphones_that_stay_slow_play_the_usual_way(monkeypatch):
    class No(Exception):
        pass
    cards = Cards(0, 128, 12000)
    cards.slow_at, cards.heals, closed = 3000, False, []
    fast = SimpleNamespace(source=lambda name, *a: cards(name, 1, (), *a), sink=lambda n: cards("x", 0, (), 128, n, nonblock=True), begin=lambda: None,
                           alone=False, share=True, filters=False, gain=1.0, sides=1.0, mix=lambda x, v: x, refused=No, close=lambda: closed.append(1))
    with pytest.raises(No, match="too slowly"):
        L.listen("pedal", "output", [1.0], lambda **_: None, cards.stop, fast=fast)
    assert closed and cards.outputs == 1 + L.TRIES


def test_one_busy_moment_does_not_open_the_output_anew(monkeypatch):
    cards = Cards(0, 128, 12000, late_at=(3000, 3400, 9000))
    cards.run(monkeypatch)
    assert cards.outputs == 1


def test_a_busy_moment_does_not_make_the_delay_longer_for_good():
    pace, second = L.Pace(), L.RATE // L.BLOCK

    def calm(seconds):
        for _ in range(int(seconds * second)):
            pace.look(pace.spare)
    for _ in range(4):
        pace.gap()
    assert pace.spare == L.SPARE + 4 * L.SPARE_STEP
    calm(L.CALM - 1)
    assert pace.spare == L.SPARE + 4 * L.SPARE_STEP                   # not at once: the computer may still be busy
    calm(L.CALM * 9)
    assert pace.spare == L.SPARE


def test_a_reserve_that_was_too_small_is_not_tried_every_ten_seconds():
    pace, gaps = L.Pace(), 0                                          # this computer needs 100 frames
    for _ in range(int(1800 * L.RATE / L.BLOCK)):
        pace.look(pace.spare)
        if pace.spare < 100:
            pace.gap()
            gaps += 1
    assert gaps < 12


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux only")
def test_asking_for_priority_never_stops_the_sound():
    """In a process of its own: with RealtimeKit or without it, the answer is yes or no."""
    code = "from gp100mods import listen; print(listen.realtime()); listen.shutil.which = lambda _: None; print(listen.realtime())"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0 and r.stdout.split()[0] in ("True", "False") and r.stdout.split()[1] == "False", r.stderr


def test_errors_say_what_to_do():
    import errno
    for number, word in ((errno.EBUSY, "Another program"), (errno.ENODEV, "does not see"), (errno.EIO, "settings")):
        assert word in L.explain(OSError(number, "x", L.PEDAL), L.PEDAL)
    assert "output does not work" in L.explain(OSError(errno.EIO, "x", "default"), L.PEDAL)


# ---- the switch in the app
pytest.importorskip("PySide6")
from gp100mods.app.computer_sound import ComputerSound, ComputerSoundDialog  # noqa: E402
from test_editor_gui import qapp, wait_for  # noqa: E402,F401

PLAYS = """
import json, sys
print(json.dumps({"playing": True, "delay_ms": 8.6, "peak": float(sys.argv[2]), "gaps": 0}), flush=True)
for line in sys.stdin:
    print(json.dumps({"playing": True, "delay_ms": 9.6, "peak": float(line.split()[1]), "gaps": 0}), flush=True)
"""
FAILS = """print('{"error": "Another program is recording from the pedal."}'); raise SystemExit(1)"""


@pytest.fixture
def sound(qapp):                                                                                    # noqa: F811
    s = ComputerSound(command=[sys.executable, "-c", PLAYS])
    s.POSSIBLE = True
    s.volume = 100
    yield s
    s.stop()


def test_start_volume_and_stop(sound, qapp):                                                        # noqa: F811
    window = ComputerSoundDialog(sound)
    assert not sound.on and "off" in window.text.text()
    sound.start()
    assert wait_for(lambda: "computer 9" in window.text.text(), qapp) and sound.on and sound.state["peak"] == 1.0
    sound.set_volume(50)
    assert wait_for(lambda: sound.state["peak"] == 0.25, qapp)        # half way is a quarter: how an ear hears it
    process = sound.process
    sound.stop()
    assert not sound.on and process.state() == process.ProcessState.NotRunning and not sound.error
    assert ComputerSound().volume == 50                               # remembered, but never switched on by itself


PW_TOP = """S   ID  QUANT   RATE    WAIT    BUSY   W/Q   B/Q  ERR FORMAT           NAME
C   58      0      0    ---     ---   ---   ---     0                  alsa_output.usb-Headset.analog-stereo
S   ID  QUANT   RATE    WAIT    BUSY   W/Q   B/Q  ERR FORMAT           NAME
S   29      0      0    ---     ---   ---   ---     0                  Dummy-Driver
R   77   1024  48000  39.2us   0.9us  0.00  0.00    0    S16LE 1 48000 alsa_input.usb-Headset.mono-fallback
R  105      1     25  21.1us   7.1us  0.00  0.00    0       F32LE 1 25  + Settings
R   58     32  48000  25.5us   4.5us  0.04  0.01   27    S24LE 2 48000 alsa_output.usb-Headset.analog-stereo
R   85      0  44100  14.7us   3.1us  0.09  0.02  101    F32LE 2 44100  + spotify
R   96     58  44100  11.5us   4.6us  0.02  0.01    0    F32LE 2 44100  + gp100-listen
"""


def test_the_buffers_are_shown_and_can_be_chosen(sound, qapp, monkeypatch):                         # noqa: F811
    from gp100mods.app import sound_buffers as B
    monkeypatch.setattr(B, "MODES", (B.AUTO, B.SHORTEST, B.BY_HAND))                                 # as on Linux
    monkeypatch.setattr(B.listen, "WINDOWS", False)
    sound.buffers.mode = B.AUTO
    assert B.read_graph(PW_TOP) == (32, 48000) and B.read_graph(PW_TOP.replace("gp100-listen", "other")) is None and B.read_graph("") is None
    view = B.BuffersView(sound)
    assert sound.buffers.mode == B.AUTO and view.hand.isHidden() and view.means.text() == view.MEANS[B.AUTO]
    sound.start()
    first = sound.process
    assert "--buffer" not in first.arguments() and "--shortest" not in first.arguments()

    def choose(box, value):
        box.setCurrentIndex(box.findData(value))
        box.activated.emit(box.currentIndex())
    choose(view.mode, B.SHORTEST)                                     # it plays on, now with the other buffers
    assert sound.on and sound.process is not first and "--shortest" in sound.process.arguments() and view.hand.isHidden()
    choose(view.mode, B.BY_HAND)
    choose(view.buffer, 32)
    choose(view.reserve, 96)
    assert sound.process.arguments()[-4:] == ["--buffer", "32", "--reserve", "96"] and not view.hand.isHidden()
    assert ComputerSound().buffers.frames() == (32, 96)               # remembered
    sound.state = {"delay_ms": 8.0, "gaps": 2, "block": 32, "spare": 128, "least": 96}
    view._graph_seen((32, 48000))
    assert [round(ms, 1) for _, ms, _ in view.bar.parts] == [0.7, 2.9, 0.7, 3.7] and abs(sum(ms for _, ms, _ in view.bar.parts) - 8.0) < 1e-6
    assert "128 samples" in view.kept.head.text() and "2.9 ms" in view.kept.head.text() and "32 samples" in view.system.head.text()
    assert "Clicks since it was switched on: 2" in view.text.text() and "larger for a while" in view.text.text()
    assert "another program" not in view.text.text()
    view._graph_seen((1024, 48000))
    assert "another program" in view.text.text() and "1024 samples" in view.system.head.text()
    choose(view.mode, B.AUTO)
    sound.stop()
    assert not view.bar.parts


def test_the_output_is_told_to_the_process(sound, monkeypatch):                                     # noqa: F811
    sound.start()
    assert "--output" not in sound.process.arguments()
    sound.output = "alsa_output.usb-iRig"
    sound.restart()
    args = sound.process.arguments()
    assert args[args.index("--output") + 1] == "alsa_output.usb-iRig"
    monkeypatch.delenv("PIPEWIRE_ALSA", raising=False)
    played = []
    monkeypatch.setattr(L, "plays_on_the_pedal", lambda: True)        # the system's default does not matter then
    monkeypatch.setattr(L, "realtime", lambda: True)
    monkeypatch.setattr(L, "WINDOWS", False)
    monkeypatch.setattr(L, "listen", lambda capture, playback, *_: played.append((playback, L.os.environ["PIPEWIRE_ALSA"])))
    monkeypatch.setattr(L.sys, "stdin", [])
    assert L.main(["--output", "alsa_output.usb-iRig"]) == 0
    assert played[0][0] == "default" and 'target.object = "alsa_output.usb-iRig"' in played[0][1]
    assert L.main([]) == 1 and len(played) == 1                       # without it, it does
    monkeypatch.delenv("PIPEWIRE_ALSA", raising=False)


def test_a_reserve_chosen_by_hand_stays():
    pace = L.Pace(48, fixed=True)
    pace.gap()
    assert pace.spare == 48


def test_a_problem_is_shown_and_can_be_tried_again(sound, qapp):                                    # noqa: F811
    window = ComputerSoundDialog(sound)
    sound.command = [sys.executable, "-c", FAILS]
    sound.start()
    assert wait_for(lambda: not sound.on, qapp)
    assert window.text.text() == "Another program is recording from the pedal."
    sound.command = ["/there/is/no/such/program"]
    sound.start()
    assert wait_for(lambda: not sound.on, qapp) and window.text.text() == "The sound on this computer stopped."


def test_an_update_of_the_pedal_stops_it(qapp):                                                     # noqa: F811
    from gp100mods.app.editor_page import EditorPage
    from test_editor_sync import Pedal
    page = EditorPage(connector=Pedal(protocol=11).connector)
    page.computer.command = [sys.executable, "-c", PLAYS]
    page.computer.start()
    page.set_blocked(True)
    assert not page.computer.on
    page.shutdown()


@pytest.mark.skipif(not L.POSSIBLE, reason="Linux and Windows only")
def test_what_is_recorded_is_handed_on_and_one_side_can_play_in_both_ears(monkeypatch, tmp_path):
    from gp100mods.music import audio
    from gp100mods.app.computer_sound import free_port
    path, got = str(free_port() if L.WINDOWS else tmp_path / "tap"), []
    recorder = audio.SharedRecorder(lambda block, end: got.append((block, end)), pytest.fail, path, audio.Channel(audio.LEFT))
    recorder.start()
    end = time.perf_counter() + 5
    while not L.WINDOWS and not (tmp_path / "tap").exists() and time.perf_counter() < end:
        time.sleep(.005)
    time.sleep(.2 if L.WINDOWS else 0)
    tap, at = L.Tap(path), 0
    for n in range(400):                                             # 0.58 s; the left side counts, the right one is silent
        block = np.zeros((L.BLOCK, 2), np.float32)
        block[:, 0] = np.arange(at, at + L.BLOCK)
        at += L.BLOCK
        tap.add(block)
        if n == 199:
            tap.lost()
        time.sleep(.0002)
    while sum(len(b) for b, _ in got) < at and time.perf_counter() < end:
        time.sleep(.005)
    recorder.stop()
    assert np.array_equal(np.concatenate([b for b, _ in got]), np.arange(at)) and abs(got[-1][1] - time.perf_counter()) < 2
    tap.add(block)                                                   # nobody is there any more: it goes on

    cards = Cards(0, 128, 1500)
    monkeypatch.setattr(L, "Pcm", cards)

    class OneSide(L.Tap):
        def add(self, heard):
            heard[:, 0] = 0                                          # the left side is silent, the right one has the tone
    L.listen("pedal", "output", [1.0], lambda **_: None, cards.stop, tap=OneSide(path), sides=["right"])
    out = np.concatenate(cards.out)
    assert np.array_equal(out[:, 0], out[:, 1]) and np.abs(out).max() > .4


# ---- Linux: headphones that another program opened with a long buffer
PACTL = """Default Sink: alsa_output.usb-Headset-00.analog-stereo
Sink #1
	Name: alsa_output.pci-0000.analog-stereo
	Properties:
		api.alsa.headroom = "0"
Sink #2
	Name: alsa_output.usb-Headset-00.analog-stereo
	Properties:
		api.alsa.period-size = "512"
		api.alsa.headroom = "512"
"""


def test_the_default_outputs_buffer_is_read():
    from gp100mods.app import short_output as S
    name = "alsa_output.usb-Headset-00.analog-stereo"
    assert S.read_output(PACTL) == (name, 512) and S.read_output("") is None
    assert S.read_output(PACTL.replace('api.alsa.headroom = "512"', "")) is None                     # nobody has opened it yet
    assert S.read_output(PACTL.replace(f"Sink: {name}", "Sink: bluez_output.AA")) is None


def test_the_rule_is_written_and_taken_away(monkeypatch, tmp_path):
    from gp100mods.app import short_output as S
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    back = [True]
    monkeypatch.setattr(S, "_restart", lambda name: back[0])
    S.change("alsa_output.a", True)
    S.change("alsa_output.b", True)
    S.change("alsa_output.a", True)
    assert S.with_rule() == ["alsa_output.b", "alsa_output.a"] and '["api.alsa.period-size"] = 64' in S.rule_file().read_text(encoding="utf-8")
    back[0] = False                                                   # the sound does not come back: as it was
    with pytest.raises(RuntimeError):
        S.change("alsa_output.c", True)
    assert S.with_rule() == ["alsa_output.b", "alsa_output.a"]
    S.change("alsa_output.a", False)
    assert not S.rule_file().exists() and S.with_rule() == []


def test_the_short_buffer_is_offered_only_when_it_is_long(sound, qapp, monkeypatch, tmp_path):     # noqa: F811
    from PySide6.QtWidgets import QMessageBox

    from gp100mods.app import short_output as S, sound_buffers as B
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(S, "_restart", lambda name: True)
    row = B.OtherMusic(sound, B.GraphWatch(command=("no such program",)))
    row.possible = True
    sound.start()
    row._seen(("alsa_output.a", 64))
    assert row.isHidden()
    row._seen(("alsa_output.a", 512))
    assert not row.isHidden() and "10 ms later" in row.text.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.No)
    row.button.click()
    assert not S.with_rule() and sound.on                             # nothing without a yes
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    row.button.click()
    assert not sound.on and wait_for(lambda: row.job is None, qapp)
    assert S.with_rule() == ["alsa_output.a"] and sound.on and "keep a short buffer" in row.text.text()
    row.button.click()
    assert wait_for(lambda: row.job is None, qapp) and not S.with_rule() and row.isHidden()
    row.possible = False                                              # WirePlumber 0.5
    row._seen(("alsa_output.a", 512))
    assert row.isHidden()


def test_the_resampler_gives_what_its_formula_says_to_the_last_bit():
    class Plain(L.Resampler):
        def run(self, block, step):
            x = np.concatenate((self.kept, block))
            count = max(0, int(np.ceil((len(x) - L.TAPS - self.at) / step)))
            at = self.at + step * np.arange(count)
            first = at.astype(np.int64)
            row = ((at - first) * L.PHASES).astype(np.int64)
            part = ((at - first) * L.PHASES - row).astype(np.float32)[:, None]
            weights = self.table[row] + (self.table[row + 1] - self.table[row]) * part
            windows = np.lib.stride_tricks.sliding_window_view(x, L.TAPS, axis=0)
            used = min(len(x) - L.TAPS, int(self.at + step * count))
            self.at += step * count - used
            self.kept = x[used:]
            return (windows[first] @ weights[:, :, None])[:, :, 0]
    rng, plain, real = np.random.default_rng(1), Plain(), L.Resampler()
    for _ in range(500):
        block, step = rng.normal(0, .3, (int(rng.integers(1, 200)), 2)).astype(np.float32), float(rng.uniform(.9, 1.1))
        want, got = plain.run(block, step), real.run(block, step)
        assert got.dtype == np.float32 and np.array_equal(got, want)


def test_a_volume_that_has_arrived_costs_nothing_and_still_fits():
    sound = np.random.default_rng(1).normal(0, .3, (32, 2)).astype(np.float32)
    volumes, now = L.towards(.3, .3, 32)
    assert volumes.size == 1 and now == .3
    assert (sound * volumes).dtype == np.float32 and np.array_equal(sound * volumes, sound * np.full((32, 1), .3, np.float32))
