"""The frequencies of the pedal's sound: the numbers, the sentences and when it listens."""
import time
from types import SimpleNamespace

import numpy as np
import pytest

from gp100mods.music import spectrum
from gp100mods.music.spectrum import CENTRES, RATE, Spectrum, decibels
from test_editor_gui import page, qapp  # noqa: F401
from test_studio import Card, wait


def tone(f, seconds=1.0, level=1.0):
    return level * np.sin(2 * np.pi * f * np.arange(int(seconds * RATE)) / RATE)


def both(x):
    return np.repeat(x[:, None], 2, axis=1).astype(np.float32)


def pink(seconds, seed=1):
    n = int(seconds * RATE)
    s = np.fft.rfft(np.random.default_rng(seed).normal(size=n))
    s[1:] /= np.sqrt(np.arange(1, len(s)))
    x = np.fft.irfft(s, n)
    return x / x.std() * .1


def played(x, side="both"):
    s = Spectrum()
    s.side = side
    x = both(x) if x.ndim == 1 else x.astype(np.float32)
    for a in range(0, len(x), 1764):                                      # 25 looks per second, sound in blocks of 256
        for b in range(a, min(a + 1764, len(x)), 256):
            s.feed(x[b:min(b + 256, a + 1764)])
        s.look()
    return s


@pytest.mark.parametrize("f", [82.4, 440, 3000, 9000])
def test_a_tone_is_in_its_band_with_its_level(f):
    a = played(tone(f, 4, .5)).average
    i = int(a.argmax())
    assert abs(np.log2(CENTRES[i] / f)) <= 1 / 24
    assert decibels(a.sum()) == pytest.approx(20 * np.log10(.5 / 2 ** .5), abs=.5)


def test_the_notes_of_a_chord_are_peaks_of_their_own():
    a = decibels(played(sum(tone(f, 2, .1) for f in (110, 130.8, 164.8, 1000, 1122))).average)      # A minor, and a whole tone higher up
    peaks = [CENTRES[i] for i in range(1, len(a) - 1) if a[i] > a[i - 1] and a[i] >= a[i + 1] and a[i] > a.max() - 12]
    assert np.allclose(peaks, (110, 130.8, 164.8, 1000, 1122), rtol=.03)


def test_pink_noise_is_a_level_line_and_nothing_stands_out():
    a = played(pink(12)).average
    assert decibels(spectrum.sixths(a))[6:].std() < 1.2                                     # below 80 Hz five seconds of noise are still rough
    assert spectrum.stands_out(a) is None


def test_the_end_of_a_cabinet_is_not_a_peak():
    x = pink(12)
    s = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / RATE)
    assert spectrum.stands_out(played(np.fft.irfft(s / np.sqrt(1 + (f / 5000) ** 8), len(x))).average) is None


def test_a_boost_is_found_and_measured():
    x = pink(12)
    s = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / RATE)
    loud = np.fft.irfft(s * np.where((f > 270) & (f < 340), 10 ** (10 / 20), 1), len(x))
    plain, more = played(x).average, played(loud).average
    where, much = spectrum.stands_out(more)
    assert 250 < where < 360 and much > 6
    assert spectrum.ZONES[spectrum.zone_of(where)][0] == "mud"
    louder, zones = spectrum.compare(played(x * 2).average, plain)
    assert louder == pytest.approx(6.02, abs=.05) and np.abs(zones).max() < .05          # louder is not another tone


def test_only_the_side_with_the_effects_counts_and_silence_changes_nothing():
    x = np.stack([tone(100), tone(1000)], axis=1)
    assert 90 < CENTRES[played(x, "left").average.argmax()] < 112 and 900 < CENTRES[played(x, "right").average.argmax()] < 1120
    s = played(np.concatenate([tone(440, 2, .3), np.zeros(4 * RATE)]))
    before = s.average
    assert s.played < 2.4 and 400 < CENTRES[before.argmax()] < 480 and decibels(s.now.sum()) < -65


class Pedal(Card):
    """Sends a hum on both sides."""
    def __init__(self):
        super().__init__()

        class Recorder(self.Recorder):
            def run(self):
                while not self.stopped.wait(.01):
                    self.whole(both(tone(300, .06, .2)))
                    self.heard(np.zeros(2646, np.float32), time.perf_counter())
        self.Recorder = Recorder


def test_the_card_listens_only_while_it_is_seen(page, tmp_path):          # noqa: F811
    from gp100mods.app.studio import Studio
    card = Pedal()
    studio = Studio(None, tmp_path, card.Recorder, card.Player)
    c = page.spectrum
    c.set_studio(studio)
    assert not studio.listening and c.isHidden()
    heard = []
    studio.heard.connect(heard.append)
    page.resize(1000, 640)
    page.spectrum_btn.click()
    wait(lambda: c.spectrum.settled)
    assert not page.power.isVisible()                                      # its place is needed for the knobs
    assert c.isVisible() and not heard                                     # nobody asked for the notes
    c._words()
    assert any(f"{f} Hz stands out" in c.text.text() for f in (290, 300, 310)) and "Mud" in c.text.text()
    c.hold.click()
    assert c.held is not None and c.hold.text() == "Let go"
    wait(lambda: c.spectrum.settled)
    c._words()
    assert c.text.text().endswith("the same.")
    c.sound.set_recording({"usb_left": 0, "usb_right": 0})
    c._words()
    assert "without effects" in c.text.text()
    page.spectrum_btn.click()
    assert not studio.listening and not c.timer.isActive()
    page.spectrum_btn.click()
    page.set_blocked(True)                                                 # an update of the pedal needs its USB port
    assert not studio.listening
    studio.close()


def test_the_quick_look_at_the_pitch_is_only_for_who_asked(tmp_path, qapp):                 # noqa: F811
    """It costs a second look 86 times a second. Who listens changes while the sound goes on, and so does the instrument."""
    from gp100mods.app.studio import Studio
    card = Card()
    studio, asked = Studio(None, tmp_path, card.Recorder, card.Player), []

    def last():
        asked.clear()
        wait(lambda: len(asked) > 2)
        return asked[-1]

    def spy():
        feed = studio._tracker.feed
        studio._tracker.feed = lambda block, end, quick: asked.append(quick) or feed(block, end, quick)
    studio.listen("neck")
    spy()
    assert last() is False
    studio.listen("bends", quick=True)
    assert last() is True
    studio._new_tracker()
    spy()
    assert last() is True
    studio.release("bends")
    assert last() is False
    studio.close()


def test_the_curve_has_its_points_where_the_axes_say(qapp):                                 # noqa: F811
    from gp100mods.app.spectrum_card import Curves
    from gp100mods.music.spectrum import CENTRES, decibels
    c = Curves()
    c.resize(777, c.height())
    power = 10 ** np.random.default_rng(1).uniform(-9, 0, len(CENTRES))
    path = c._path(power)
    assert [(path.elementAt(i).x, path.elementAt(i).y) for i in range(path.elementCount())] == [
        (c.x_of(f), c.y_of(db)) for f, db in zip(CENTRES, decibels(power))]


def test_other_pages_still_hear_the_notes(tmp_path, qapp):                 # noqa: F811
    from gp100mods.app.studio import Studio
    card = Card()
    studio, got = Studio(None, tmp_path, card.Recorder, card.Player), []
    studio.heard.connect(got.append)
    silent, page_ = object(), SimpleNamespace()
    studio.listen(silent, whole=lambda b: None, pitch=False)
    studio.listen(id(page_))
    wait(lambda: len(got) > 3)
    studio.release(id(page_))
    assert studio.listening and not studio._pitch
    studio.release(silent)
    assert not studio.listening
    studio.close()
