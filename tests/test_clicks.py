"""No clicks: a click is a step in the sound. What the app hands to a sound card is caught here, and the largest step (and change of slope) around an
event is compared with that of steady playing, for a low sine, which hides nothing, and a plucked string."""
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from gp100mods import listen
from gp100mods.fxbuilder import audition
from gp100mods.music import audio, beats, riff, synth, takes

RATE = 44100
AT = 30                                                                       # the block at which something happens


def sine(seconds=2.0, hz=82.4):
    return (.5 * np.sin(2 * np.pi * hz * np.arange(int(seconds * RATE)) / RATE)).astype(np.float32)


def string(seconds=2.0):
    return synth.pluck(40, seconds + 1)[4000:4000 + int(seconds * RATE)] * .7


SOUNDS = pytest.mark.parametrize("sound", (sine, string), ids=("sine", "string"))


def steps(x):
    """(largest step, largest change of slope) from one sample to the next."""
    x = np.asarray(x, np.float64)
    return np.abs(np.diff(x)).max(), np.abs(np.diff(x, 2)).max()


def compare(name, heard, steady, step=1.15, slope=1.3, floor=(.004, .012)):
    """Nothing in `heard` may be steeper than steady playing. `floor`: how much more the low sine may have, which has almost none of its own: a step
    of -48 dB, and a slope that turns round."""
    (a, b), (c, d) = steps(heard), steps(steady)
    print(f"MEASURED {name}: step {a:.4f} (steady {c:.4f}), slope {b:.5f} (steady {d:.5f})")
    if os.environ.get("GP100_ONLY_MEASURE"):                                  # for the numbers of code that still clicks
        return
    assert a <= max(step * c, c + floor[0]) and b <= max(slope * d, d + floor[1])


class Out:
    """A sound card with room for 4096 frames: `heard` is what came out of it. Closing it throws away what still waited, as the real ones do."""

    def __init__(self, monkeypatch, at=None, gap=None):
        self.heard, self.waits, self.blocks, self.closed = [], [], 0, threading.Event()
        self.at, self.gap = at, gap                                           # what to do at block AT; the block before which it runs empty
        out = self

        class Pcm:
            def __init__(self, *_):
                pass

            def begin(self, silence):
                out.play(np.zeros(silence, np.float32))

            def delay(self):
                return sum(map(len, out.waits))

            def write(self, block):
                out.blocks += 1
                if out.blocks == AT and out.at:
                    out.at()
                if out.blocks == out.gap:
                    out.heard += [*out.waits, np.zeros(700, np.float32)]
                    out.waits, out.after = [], sum(map(len, out.heard))
                    return False
                out.play(block[:, 0].copy())
                return True

            def close(self):
                out.heard.append(np.zeros(1000, np.float32))
                out.closed.set()
        monkeypatch.setattr(audio, "Pcm", Pcm)
        monkeypatch.setattr(audio, "POSSIBLE", True)

    def play(self, block):
        self.waits.append(block)
        while sum(map(len, self.waits)) > audio.Player.BUFFER:
            self.heard.append(self.waits.pop(0))

    def sound(self):
        assert self.closed.wait(5)
        return np.concatenate(self.heard)


# ---- the player of the practice pages, the metronome and the riff
def play(monkeypatch, x, event=None, gap=None):
    out = Out(monkeypatch, event and (lambda: event(player)), gap)
    player = audio.Player()
    player.add(x)
    player.finish()
    player.start()
    return out.sound()


@SOUNDS
def test_stop(monkeypatch, sound):
    heard = play(monkeypatch, sound(), lambda p: p.stop())
    assert np.abs(heard[-1000:]).max() == 0 and len(heard) < RATE
    compare(f"stop, {sound.__name__}", heard[2000:], sound())


def test_stop_at_the_end_of_a_piece(monkeypatch):
    """A drum pattern comes in pieces: one may be over just then, and the next one waits or is not made yet."""
    x = sine()
    for more in (True, False):
        out = Out(monkeypatch)
        player = audio.Player()
        player.add(x[:20100], done=player.stop)
        if more:
            player.add(x[20100:])
        player.start()
        compare(f"stop between two pieces, the next one {'waits' if more else 'is missing'}", out.sound()[1000:], x)


@SOUNDS
def test_the_volume(monkeypatch, sound):
    for gain in (.1, 0):
        heard = play(monkeypatch, sound(), lambda p: setattr(p, "gain", gain))
        compare(f"volume 100 % to {gain:.0%}, {sound.__name__}", heard[4000:40000], sound())


@SOUNDS
def test_after_a_gap_it_begins_softly(monkeypatch, sound):
    x = sound()
    out = Out(monkeypatch, gap=AT)
    player = audio.Player()
    player.add(x)
    player.finish()
    player.start()
    heard = out.sound()
    compare(f"after a gap, {sound.__name__}", heard[out.after:out.after + 5000], x)


def test_a_sound_that_does_not_end_with_silence(monkeypatch):
    x = sine()[:20133]
    assert abs(x[-1]) > .3
    compare("a piece that ends in the middle", play(monkeypatch, x)[1000:], sine())


def test_the_clicks_themselves_end_with_silence():
    for accent in (True, False):
        end = abs(float(synth.click(accent)[-1]))
        print(f"MEASURED the last sample of the count-in's click: {end:.4f}")
        assert end < 1e-4
    assert all(synth.loud_click(kind)[-1] == 0 for kind in range(3))


def test_only_one_plays_into_the_pedals_card_itself(monkeypatch):
    """Without the system's mixer: the next one waits until the one before has faded out."""
    open_now, most = [], []

    class Pcm:
        def __init__(self, *_):
            open_now.append(self)
            most.append(len(open_now))

        def begin(self, _silence):
            pass

        def delay(self):
            return 0

        def write(self, _block):
            time.sleep(.001)
            return True

        def close(self):
            open_now.remove(self)
    monkeypatch.setattr(audio, "Pcm", Pcm)
    monkeypatch.setattr(audio, "POSSIBLE", True)
    players = [audio.Player(pytest.fail, to=audio.DIRECT) for _ in range(3)]
    for p in players:
        p.start()
        p.add(sine())
        time.sleep(.02)
        p.stop()
    audio.settle(3)
    assert not any(p.thread.is_alive() for p in players) and max(most) == 1 and not open_now


# ---- the rhythms the computer plays
@pytest.mark.parametrize("to_click", (False, True), ids=("another rhythm", "the click"))
def test_a_cymbal_rings_on_when_the_rhythm_changes(monkeypatch, to_click):
    pytest.importorskip("PySide6")
    from conftest import themed_app
    themed_app()
    from gp100mods.app.beat_bar import CLICK, BeatBar
    ring = sine(1.5)
    monkeypatch.setattr(beats, "kit", lambda: [ring * np.linspace(1, 0, len(ring), dtype=np.float32)] * 16)
    bar = BeatBar()
    bar._patterns = [([(0, 1, 127)], 4800), ([(4700, 1, 127)], 4800)]
    if to_click:
        monkeypatch.setattr(synth, "loud_click", lambda _kind: np.zeros(100, np.float32))
    bar.source = 0
    bar._make()
    parts = [bar.sounds.next() for _ in range(3)]
    bar.source = CLICK if to_click else 1
    bar._make()
    parts += [bar.sounds.next() for _ in range(4)]
    compare(f"a rhythm changes to {'the click' if to_click else 'another one'}", np.concatenate(parts), np.tanh(ring * beats.LOUDEST))


# ---- the guitar on the computer
class Cards:
    """The pedal and the headphones on one clock. `at`: {block: what happens}; `lost`: the blocks before which the recording lost 1000 frames;
    `late`: those before which the output ran empty; `pile`: that before which 3000 frames came too many."""

    def __init__(self, x, at=None, lost=(), late=(), pile=None):
        self.x, self.at, self.lost, self.late, self.pile = x, at or {}, lost, late, pile
        self.place = self.block = self.queue = self.due = 0
        self.heard, self.stop, self.empty = [], threading.Event(), []

    def __call__(self, *_a, nonblock=False, **_k):
        card = self

        class Pcm:
            format, rate, at_once, period, buffer = listen.FLOAT, RATE, listen.BLOCK, 128, 4096

            def read(self, raw):
                card.block += 1
                card.at.get(card.block, lambda: None)()
                if card.block in card.lost:
                    card.place += 1000
                    return 0
                if card.block == card.pile:
                    card.queue += 3000
                part = card.x[card.place:card.place + len(raw)]
                if card.block == 2000:
                    card.stop.set()
                    card.until = sum(map(len, card.heard))
                raw[:] = part
                card.place += len(raw)
                card.queue -= len(raw)
                return len(raw)

            def queued(self):
                if card.block in card.late:
                    card.empty.append(sum(map(len, card.heard)))
                    card.queue = 0
                    return -1
                return max(1, card.queue)

            def waiting(self):
                return listen.BLOCK

            def delay(self):
                return card.queue

            def write(self, frames):
                card.heard.append(frames.copy())
                card.queue += len(frames)
                return True

            def begin(self, silence):
                card.heard.append(np.zeros((silence, 2), np.float32))
                card.queue = silence

            def close(self):
                pass
        return Pcm()

    def run(self, monkeypatch, volume=None, sides=None, end=False):
        """`end`: with the last moment, when it is switched off."""
        monkeypatch.setattr(listen, "Pcm", self)
        monkeypatch.setattr(listen, "time", SimpleNamespace(**{**vars(time), "perf_counter": lambda: self.block * listen.BLOCK / RATE}))
        listen.listen("pedal", "output", volume or [1.0], lambda **_: None, self.stop, sides=sides)
        if not end:
            return np.concatenate(self.heard)[:self.until]
        waits, x = self.queue, np.concatenate(self.heard)                     # closing the output throws away what waits
        return np.concatenate((x[:len(x) - max(0, waits)], np.zeros((500, 2), np.float32)))


def both(x, right=None):
    return np.stack((x, x if right is None else right), 1)


START = listen.START * listen.WINDOW                                          # blocks of silence at the start


@pytest.mark.parametrize("start, end", [((0, 0), (1, .5)), ((1, .5), (0, 0)), ((1, .5), (.3, .15))])
def test_the_balance_holds_while_the_volume_moves(start, end):
    """The sides of a pair of headphones that is not even: both arrive at the same moment, and exactly there."""
    now, wanted, way = np.float32(start), np.float32(end), []
    for _ in range(listen.FADE + 1):
        volumes, now = listen.towards(now, wanted, 32)
        way.append(volumes)
    way = np.concatenate(way)
    assert np.abs(way[:, 1] - way[:, 0] / 2).max() < 1e-6 and np.array_equal(now, wanted)
    assert np.abs(np.diff(way, axis=0)).max() < 1.01 / (listen.FADE * 32)


@SOUNDS
def test_the_guitar_on_the_computer(monkeypatch, sound):
    x, name = sound(3.0), sound.__name__
    compare(f"guitar here: start and stop, {name}", Cards(both(x)).run(monkeypatch, end=True)[:, 0], x)
    volume = [1.0]
    turn = Cards(both(x), {START + 500: lambda: volume.__setitem__(0, .2), START + 900: lambda: volume.__setitem__(0, 1.0)})
    compare(f"guitar here: volume, {name}", turn.run(monkeypatch, volume)[:, 0], x)
    sides = ["both"]
    side = Cards(both(x, -x), {START + 500: lambda: sides.__setitem__(0, "right"), START + 900: lambda: sides.__setitem__(0, "left")})
    compare(f"guitar here: another side, {name}", side.run(monkeypatch, sides=sides)[:, 0], x)
    lost = Cards(both(x), lost=(START + 500, START + 901))
    compare(f"guitar here: the recording lost a piece, {name}", lost.run(monkeypatch)[:, 0], x)
    pile = Cards(both(x), pile=START + 520)
    compare(f"guitar here: too much waited and is left out, {name}", pile.run(monkeypatch)[:, 0], x)
    late = Cards(both(x), late=(START + 503,))
    y = late.run(monkeypatch)[:, 0]
    at = late.empty[0] + 1
    compare(f"guitar here: after a gap, {name}", y[at:at + 9000], x)


# ---- the effect builder's riff
class Through:
    """An engine that changes nothing."""
    def process(self, x):
        return np.repeat(x[:, None], 2, axis=1)


def rendered(player, blocks, event=None, at=AT):
    out = []
    for n in range(blocks):
        if n == at and event:
            event()
        data = np.zeros((256, 2), np.float32)
        try:
            player._callback(data, 256, None, None)
        except Exception as e:                                                # sounddevice.CallbackStop: the last one
            assert type(e).__name__ == "CallbackStop"
            out.append(data[:, 0].copy())
            break
        out.append(data[:, 0].copy())
    return np.concatenate(out)


@SOUNDS
def test_a_recording_goes_round_without_a_click(sound):
    x = sound()
    end = RATE // 2 + int(np.argmax(np.abs(x[RATE // 2:][:600] - x[137])))
    x = x[137:end + 1]
    assert abs(x[-1] - x[0]) > .2
    compare(f"riff of the builder goes round, {sound.__name__}", rendered(audition.Player(Through(), x), 200), sound())
    seamless = sine(1.0, 100)
    y = rendered(audition.Player(Through(), seamless), 400)[1000:]
    assert np.allclose(y[:RATE], np.roll(seamless, -1000), atol=2e-3)         # what fits already is left as it is


def test_it_starts_and_starts_again_softly():
    x = np.roll(sine(1.0, 100), 100)
    p = audition.Player(Through(), x)
    compare("riff of the builder: the start", np.concatenate((np.zeros(10), rendered(p, 40))), x)
    p = audition.Player(Through(), x)
    y = rendered(p, 40, p.release)
    p.resume()
    compare("riff of the builder: Play while it rings out", np.concatenate((y, rendered(p, 40)))[1000:], x)
    p = audition.Player(Through(), x)
    y = rendered(p, AT + 1, p.release)
    p.resume()
    compare("riff of the builder: Play right after Stop", np.concatenate((y, rendered(p, 40)))[1000:], x)


def test_another_recording_and_the_end():
    x, other = sine(1.0, 100), np.roll(sine(1.0, 90), 77)
    p = audition.Player(Through(), x)
    compare("riff of the builder: another recording", rendered(p, 80, lambda: p.play(other) if hasattr(p, "play") else vars(p).update(source=other, pos=0))[1000:], x)
    p = audition.Player(Through(), x)
    y = rendered(p, 80, lambda: p.fade_out() if hasattr(p, "fade_out") else vars(p).update(_callback=lambda d, *_: d.fill(0)))
    compare("riff of the builder: the end (another output, another page)", np.concatenate((y, np.zeros(300)))[1000:], x)


@pytest.mark.skipif(not audition.available(), reason="audition library cannot be built here (no C compiler)")
def test_a_changed_effect_takes_over_softly():
    from gp100mods import fxbuilder as fx
    from test_fxbuilder import HARM
    recipe, x = fx.compile_recipe(fx.load_ogfx(HARM)), sine(1.0, 100)

    def engine():
        e = audition.Engine()
        e.load(recipe)
        return e
    steady = rendered(audition.Player(engine(), x), 100)[8000:]
    for name, change in (("new recipe", lambda e: e.load(recipe)), ("effect off", lambda e: e.set_enabled(False)), ("amp on", lambda e: e.set_amp(True))):
        e = engine()
        y = rendered(audition.Player(e, x), 45 if name == "amp on" else 100, lambda: change(e))
        if name == "amp on":                                                  # it is louder: only the moment counts
            e2 = engine()
            e2.set_amp(True)
            compare(f"builder: {name}", y[AT * 256 - 100:AT * 256 + 400], rendered(audition.Player(e2, x), 45)[5000:])
        else:
            compare(f"builder: {name}", y[5000:], steady)


# ---- the tabs
@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_tab_player_does_not_click():
    out = subprocess.run(["node", str(Path(__file__).parent / "clicks_check.js")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-1500:]
    r = json.loads(out.stdout)
    print("MEASURED tabs:", r)
    assert r["loud"] > .2 and r["untouched"] and r["silent"]
    for what in ("notes", "mute", "track", "volume"):
        assert 0 < r[what] < .004                                            # an ocarina at .27 has .0033 of its own; the volume of a note went in steps of .02
    for what in ("start", "seek", "late", "stop"):
        assert r[f"worklet {what}"] < .0062                                   # the sine's own .0059


# ---- pieces cut out of a recording
def test_pieces_begin_and_end_with_silence():
    x = sine(3.0)[50:]
    part = riff.busiest(x, 1.0)
    print(f"MEASURED a piece of the riff to measure with: begins at {part[0]:.3f}, ends at {part[-1]:.3f}")
    assert abs(part[0]) < 1e-4 and abs(part[-1]) < 1e-4 and len(part) == RATE
    memory = takes.Memory(10)
    memory.feed(both(x))
    heard, _ = memory.take(1.0)
    wide = np.zeros((len(heard), 2, 4), np.uint8)
    wide[..., 1:] = heard
    y = wide.view("<i4")[..., 0] / 2 ** 31
    print(f"MEASURED the last minutes as a file: begins at {y[0, 0]:.3f}, ends at {y[-1, 0]:.3f}")
    assert np.abs(y[[0, -1]]).max() < 1e-4 and len(y) == RATE
    compare("the last minutes as a file", np.concatenate((np.zeros(9), y[:, 0], np.zeros(9))), x)
