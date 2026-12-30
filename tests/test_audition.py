"""The effect builder's audition engine: the firmware engine through ctypes, the generated riff, WAV loading, the looping player."""
import wave

import numpy as np
import pytest

from gp100mods import fxbuilder as fx
from gp100mods.fxbuilder import audition as A
from test_fxbuilder import HARM

pytestmark = pytest.mark.skipif(not A.available(), reason="audition library cannot be built here (no C compiler)")


@pytest.fixture(scope="module")
def blob():
    return fx.compile_recipe(fx.load_ogfx(HARM))


def two_tone(seconds=1.0):
    t = np.arange(int(seconds * A.RATE)) / A.RATE
    return (0.1 * np.sin(2 * np.pi * 150 * t) + 0.05 * np.sin(2 * np.pi * 5000 * t)).astype(np.float32)


def test_riff_is_generated_not_shipped():
    r = A.default_riff()
    assert r.dtype == np.float32 and abs(len(r) / A.RATE - 8.0) < 0.01 and 0.3 < np.abs(r).max() <= 0.61 and np.isfinite(r).all()
    assert np.array_equal(r, A.default_riff())           # same every time
    assert r.std() > 0.02


def test_off_passes_audio_and_on_changes_it(blob):
    x = two_tone()
    e = A.Engine()
    e.load(blob)
    e.set_enabled(False)
    assert np.allclose(e.process(x)[:, 0], x, atol=1e-6)
    e.close()
    y = A.render(blob, x)
    assert y.shape == (len(x), 2) and np.isfinite(y).all() and not np.allclose(y[:, 0], x, atol=1e-3)


def test_knob_change_does_not_restart_the_engine(blob):
    x = two_tone(0.5)
    e = A.Engine()
    e.load(blob)
    first = e.process(x[:11025])
    e.set_control(0, 9.0)                                 # Rate while running
    second = e.process(x[11025:22050])
    e2 = A.Engine()
    e2.load(blob)
    ref = e2.process(x[:11025])
    assert np.array_equal(first, ref)                    # same start
    assert np.isfinite(second).all() and np.abs(second).max() < 1.0
    e.close(); e2.close()


def test_refused_recipes_raise(blob):
    e = A.Engine()
    bad = bytearray(blob); bad[20] ^= 0xFF
    with pytest.raises(fx.RecipeError):
        e.load(bytes(bad))
    newer = bytearray(blob); newer[6] = 2
    with pytest.raises(Exception):
        e.load(bytes(newer))
    e.close()


def test_matches_the_firmware_result_for_harm_trem(blob):
    """Low and high band pulse in opposite phase (what the pedal does): the same check the sim renders show."""
    x = two_tone(3.0)
    y = A.render(blob, x, [6.0, 99, 50, 50])[:, 0]
    def band(v, lo, hi):
        X = np.fft.rfft(v); f = np.fft.rfftfreq(len(v), 1 / A.RATE); X[(f < lo) | (f > hi)] = 0; return np.fft.irfft(X, len(v))
    def env(v, w=441): n = len(v) // w; return np.sqrt(np.mean(v[:n * w].reshape(n, w) ** 2, axis=1))
    lo, hi = env(band(y, 100, 200)), env(band(y, 4500, 5500))
    assert np.corrcoef(lo[10:], hi[10:])[0, 1] < -0.8 and lo.min() < 0.25 * lo.max()


def write_wav(path, data, rate, width, channels):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels); w.setsampwidth(width); w.setframerate(rate)
        w.writeframes(data)


def test_wav_loading(tmp_path):
    t = np.arange(4800) / 48000
    s = (np.sin(2 * np.pi * 440 * t) * 0.5)
    write_wav(tmp_path / "m16.wav", (s * 32767).astype("<i2").tobytes(), 48000, 2, 1)
    m = A.load_wav(tmp_path / "m16.wav")
    assert abs(len(m) - 4410) <= 1 and 0.45 < np.abs(m).max() < 0.55          # resampled 48k -> 44.1k
    st = np.stack([s, -s], axis=1)
    write_wav(tmp_path / "s16.wav", (st * 32767).astype("<i2").tobytes(), 44100, 2, 2)
    assert np.abs(A.load_wav(tmp_path / "s16.wav")).max() < 1e-3             # stereo is mixed to mono
    v = (s * 8388607).astype(np.int32) & 0xFFFFFF
    raw = np.stack([v & 255, (v >> 8) & 255, (v >> 16) & 255], axis=1).astype(np.uint8).tobytes()
    write_wav(tmp_path / "m24.wav", raw, 44100, 3, 1)
    assert np.abs(A.load_wav(tmp_path / "m24.wav")[:4800] - s[:4800]).max() < 1e-3        # 24-bit, same rate: untouched
    with pytest.raises(Exception):
        A.load_wav(tmp_path / "missing.wav")


def test_player_loops_the_source_without_a_sound_card(blob):
    src = np.arange(1000, dtype=np.float32) / 2000
    e = A.Engine(); e.load(blob); e.set_enabled(False)
    p = A.Player(e, src)
    out = np.zeros((2500, 2), np.float32)
    p._callback(out, 2500, None, None)
    calm = np.arange(2500) % 1000 >= 256                                      # the jumps at the ends are smoothed: test_clicks.py
    assert np.allclose(out[calm, 0], np.tile(src, 3)[:2500][calm], atol=1e-6)          # wraps around twice
    e.close()


def test_player_without_sounddevice_says_so(blob, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    e = A.Engine(); e.load(blob)
    with pytest.raises(RuntimeError, match="sounddevice"):
        A.Player(e, two_tone(0.1)).start()
    assert not A.audio_output_available()
    e.close()


def test_packaged_app_ignores_a_checkout_around_it(monkeypatch):
    """A dist folder inside the repository must not make the packaged app look for the C sources (it has none)."""
    monkeypatch.setattr(A.sys, "frozen", True, raising=False)
    assert A.firmware_sources() is None


def _riff_wav(path, samples, code, bits, rate=48000, channels=1, extensible=False):
    """A WAV written by hand, like the float files recorders and DAWs make (Python's wave module cannot write or read these)."""
    import struct
    body = samples.tobytes()
    if extensible:
        fmt = struct.pack("<HHIIHHHHIH14s", 0xFFFE, channels, rate, rate * channels * bits // 8, channels * bits // 8, bits, 22, bits, 3, code,
                          b"\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71")
    else:
        fmt = struct.pack("<HHIIHH", code, channels, rate, rate * channels * bits // 8, channels * bits // 8, bits)
    chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(body)) + body
    path.write_bytes(b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks)


def test_wav_loading_float_files(tmp_path):
    t = np.arange(4410) / 44100
    s = (np.sin(2 * np.pi * 440 * t) * 0.5).astype("<f4")
    _riff_wav(tmp_path / "f32.wav", s, 3, 32, rate=44100)                         # "unknown format: 3" in Python's wave module
    assert np.abs(A.load_wav(tmp_path / "f32.wav") - s).max() < 1e-6
    _riff_wav(tmp_path / "f32x.wav", s, 3, 32, rate=44100, extensible=True)       # float inside WAVE_FORMAT_EXTENSIBLE
    assert np.abs(A.load_wav(tmp_path / "f32x.wav") - s).max() < 1e-6
    st = np.stack([s, -s], axis=1).astype("<f4")
    _riff_wav(tmp_path / "f32s.wav", st, 3, 32, rate=44100, channels=2)
    assert np.abs(A.load_wav(tmp_path / "f32s.wav")).max() < 1e-6
    _riff_wav(tmp_path / "f64.wav", s.astype("<f8"), 3, 64, rate=44100)
    assert np.abs(A.load_wav(tmp_path / "f64.wav") - s).max() < 1e-6
    _riff_wav(tmp_path / "f32_48k.wav", np.sin(2 * np.pi * 440 * np.arange(4800) / 48000).astype("<f4"), 3, 32)
    assert abs(len(A.load_wav(tmp_path / "f32_48k.wav")) - 4410) <= 1
    (tmp_path / "junk.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt ")
    with pytest.raises(ValueError):
        A.load_wav(tmp_path / "junk.wav")
    _riff_wav(tmp_path / "adpcm.wav", np.zeros(100, "<i2"), 2, 16)
    with pytest.raises(ValueError, match="not supported"):
        A.load_wav(tmp_path / "adpcm.wav")


def test_builtin_riff_is_the_recorded_file():
    r = A.builtin_riff()
    assert A.riff_path().exists() and A.riff_path().stat().st_size < 4_000_000      # it ships in the app: keep it small
    assert r.dtype == np.float32 and abs(len(r) / A.RATE - 16 * 60 / A.RIFF_BPM) < 0.02      # exactly 16 beats, so it loops in time
    assert 0.2 < np.abs(r).max() <= 1.0 and np.isfinite(r).all()
    assert abs(r[0]) < 0.01 and abs(r[-1]) < 0.01                                     # the loop point does not click
    assert A.builtin_riff() is r                                                      # read once


def test_builtin_riff_falls_back_to_the_generated_one(monkeypatch, tmp_path):
    monkeypatch.setattr(A, "_builtin", None)
    monkeypatch.setattr(A, "riff_path", lambda: tmp_path / "missing.wav")
    assert np.array_equal(A.builtin_riff(), A.default_riff())
    A._builtin = None


def test_release_lets_an_echo_ring_out_then_finishes():
    """Stop = the guitarist stops: the source goes silent, the echoes go on, and the player says when they are over."""
    import numpy as np

    class Echo:                                             # one repeat 1.4 s later, a quarter as loud
        def __init__(self):
            self.ring, self.at = np.zeros(int(1.4 * A.RATE), np.float32), 0

        def process(self, x):
            i = (self.at + np.arange(len(x))) % len(self.ring)
            y = x + self.ring[i]
            self.ring[i] = x * 0.25
            self.at += len(x)
            return np.stack([y, y], axis=1).astype(np.float32)

    p = A.Player(Echo(), np.full(A.RATE, 0.5, np.float32))
    for _ in range(100):
        p._render(512)
    p.release()
    heard = []
    while not p.done:
        heard.append(float(np.abs(p._render(512)).max()))
        assert len(heard) < A.TAIL_MAX * A.RATE / 512 + 2
    t = 512 / A.RATE
    last = max(i for i, v in enumerate(heard) if v > 0.01) * t
    assert 1.2 < last < 1.6, last                           # the repeat after the silent gap was not cut off
    assert len(heard) * t < last + A.TAIL_HOLD + 0.1
    p.resume()
    assert not p.releasing and not p.done and np.abs(p._render(512)).max() > 0.4


def test_release_fades_out_an_effect_that_never_goes_quiet():
    import numpy as np

    class Drone:
        def process(self, x):
            return np.full((len(x), 2), 0.5, np.float32)

    p = A.Player(Drone(), np.zeros(1000, np.float32))
    p.release()
    last = None
    n = 0
    while not p.done:
        last = p._render(4096)
        n += 1
    assert n * 4096 >= A.TAIL_MAX * A.RATE and np.abs(last[-1]).max() < 0.01


def test_switched_on_again_it_does_not_play_the_old_echo():
    e = A.Engine()
    e.load(fx.compile_recipe({"name": "E", "short": "E", "blocks": [{"type": "delay", "in": [0], "out": [0], "params": {"time": 500, "feedback": .8}}]}))
    e.process(two_tone(1.0))
    e.set_enabled(False)
    e.process(np.zeros(4410, np.float32))
    e.set_enabled(True)
    assert np.abs(e.process(np.zeros(88200, np.float32))).max() == 0


def test_an_effect_that_runs_away_goes_quiet_and_comes_back():
    square = {"type": "ring", "in": [0, 0], "out": [0], "params": {"level": 4}}
    e = A.Engine()
    e.load(fx.compile_recipe({"name": "R", "short": "R", "blocks": [square] * 9 + [{"type": "filter", "in": [0], "out": [0]}]}))
    loud = e.process(np.full(44100, 1.0, np.float32))
    assert np.isfinite(loud).all() and np.abs(loud).max() < 1e6
    assert np.isfinite(e.process(np.full(44100, .01, np.float32))).all()


def _recipe(block, controls=(), maps=()):
    return {"format": 1, "name": "x", "short": "x", "group": "modulation", "controls": list(controls), "blocks": [block], "maps": list(maps)}


def _tone(hz, seconds=2.0):
    return (.5 * np.sin(2 * np.pi * hz * np.arange(int(seconds * A.RATE)) / A.RATE)).astype(np.float32)


@pytest.mark.parametrize("kind,params,before,after", [("delay", {"feedback": 0}, 300, 318), ("delay", {}, 100, 110), ("diffuse", {}, 30, 31.8)])
def test_a_time_turned_while_it_sounds_makes_no_click(kind, params, before, after):
    x = _tone(220)
    e = A.Engine()
    e.load(_recipe({"type": kind, "in": [0], "out": [0], "params": {**params, "time": before}},
                   [{"name": "T", "unit": "ms", "min": 1, "max": 100 if kind == "diffuse" else 900, "default": before}],
                   [{"control": 0, "block": 0, "param": "time", "curve": "direct"}]))
    half = 689 * 64
    first = e.process(x[:half])
    e.set_control(0, after)
    y = np.concatenate((first, e.process(x[half:])))[:, 0]
    e.close()
    settled = y[40000:]
    assert np.abs(settled).max() > .1                                    # it sounds
    assert np.abs(np.diff(settled)).max() < 1.1 * np.abs(np.diff(x)).max()


@pytest.mark.parametrize("curve,limit", [(0, -40), (1, -37), (2, -40)])
def test_a_distortion_block_keeps_its_false_tones_down(curve, limit):
    """Overtones above half the sample rate come back as tones that belong to no note. 1318 Hz, 30 dB of drive."""
    hz = 1318
    y = A.render(_recipe({"type": "shaper", "in": [0], "out": [0], "params": {"curve": curve, "drive": 30}}), _tone(hz))[-A.RATE:, 0]
    power = np.abs(np.fft.rfft(y * np.blackman(len(y)))) ** 2
    bins = np.arange(len(power))                                         # one bin is 1 Hz
    false = (bins > 60) & (bins < 12000) & (np.abs((bins + hz / 2) % hz - hz / 2) > 6)
    assert 10 * np.log10(power[false].sum() / power[hz - 6:hz + 7].sum()) < limit


def test_a_library_built_with_zig_runs_on_every_processor(monkeypatch, tmp_path):
    """Without a processor zig takes the one it runs on: GitHub's AVX-512 code died with 0xc000001d on the players' PCs (issue #18)."""
    ran = []
    monkeypatch.setattr(A.subprocess, "run", lambda cmd, **_: ran.append(cmd))
    A.build(tmp_path / "x.dll", target="zig")
    assert "-mcpu=baseline" in ran[0]
