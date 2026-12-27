"""Bends and vibrato on made-up strings, heard through the real tracker."""
import numpy as np
import pytest

from gp100mods.music import bends
from gp100mods.music.bends import Watch, flattening
from gp100mods.music.pitch import RATE, Tracker

LOW = 440 * 2 ** ((40 - 69 - 2) / 12)                                   # what the app's tracker is made for on a six-string


def string(cents, midi=64, seconds=2.0, noise=1e-4, level=.15):
    """A string whose pitch follows `cents(t)`."""
    t = np.arange(int(seconds * RATE)) / RATE
    f = 440 * 2 ** ((midi + cents(t) / 100 - 69) / 12)
    phase = 2 * np.pi * np.cumsum(f) / RATE
    x = sum(np.sin(k * phase + k) * np.exp(-t * (1 + .15 * k)) / k * abs(np.sin(np.pi * k * .18)) * 2 for k in range(1, 12))
    x = x * np.minimum(1, t / .002) * np.minimum(1, (seconds - t) / .02) * level
    return (x + np.random.default_rng(1).normal(0, noise, len(t))).astype(np.float32)


def ramp(height, at=.4, takes=.25, back=None):
    def cents(t):
        up = height * np.clip((t - at) / takes, 0, 1)
        return up if back is None else up * (1 - np.clip((t - back) / .2, 0, 1))
    return cents


def swing(width, rate, at=.5):
    return lambda t: np.where(t < at, 0, width / 2 * np.sin(2 * np.pi * rate * (t - at)))


def results(*sounds, target=0, lowest=LOW):
    quiet = np.random.default_rng(2).normal(0, 1e-4, RATE // 3).astype(np.float32)
    x = np.concatenate([p for s in sounds for p in (quiet, s)] + [quiet])
    watch, tracker, out = Watch(target, lowest), Tracker(lowest=lowest), []
    for a in range(0, len(x), 256):
        for h in tracker.feed(x[a:a + 256], (a + 256) / RATE):
            out.append(watch.feed(h))
    return [r for r in out + [watch.finish()] if r]


@pytest.mark.parametrize("midi", [52, 59, 64, 72, 79])
@pytest.mark.parametrize("height, target", [(100, 100), (200, 200), (170, 200), (230, 200), (300, 300)])
def test_a_bend_is_measured_to_a_few_cents(midi, height, target):
    r, = results(string(ramp(height), midi))
    assert r.sure and abs(r.start - midi) < .03 and r.vibrato is None
    b = r.bend
    assert abs(b.height - height) < 4 and b.target == target and b.in_tune == (height == target) and r.good == b.in_tune
    assert abs(b.seconds - .25) < .05 and b.over < 5 and b.held > .8 and b.steady > .95 and not b.released


def test_the_target_can_be_chosen():
    r, = results(string(ramp(170)), target=100)
    assert r.bend.target == 100 and abs(r.bend.error - 70) < 4


def test_overshoot_release_and_a_bend_from_above():
    over, back, before = results(string(lambda t: ramp(240)(t) - 40 * np.clip((t - .8) / .15, 0, 1)), string(ramp(200, back=1.4)),
                                 string(lambda t: 200 - ramp(200, at=.7)(t)))
    assert abs(over.bend.height - 200) < 5 and 30 < over.bend.over < 45
    assert back.bend.released and abs(back.bend.height - 200) < 4 and not over.bend.released
    assert before.bend.before and before.bend.released and abs(before.bend.height - 200) < 4 and abs(before.start - 64) < .03


def test_a_bend_that_sags_is_not_steady():
    r, = results(string(lambda t: ramp(200)(t) - 90 * np.clip((t - .9) / .9, 0, 1), seconds=2.2))
    assert r.bend.steady < .8


@pytest.mark.parametrize("lowest", [LOW, 30.0])
@pytest.mark.parametrize("rate", [4, 5.5, 7])
@pytest.mark.parametrize("width", [25, 60, 110])
def test_vibrato_is_measured_as_the_string_does_it(rate, width, lowest):
    r, = results(string(swing(width, rate), seconds=2.5), lowest=lowest)
    v = r.vibrato
    assert r.sure and r.bend is None and abs(v.rate - rate) < .15 and abs(v.width / width - 1) < .1 and v.even


def test_the_flattening_of_the_tracker_is_known():
    """6 swings a second, measured 2026-12-24: 0.84 to 0.81 of the width for a six-string, 0.71 to 0.67 for the lowest strings there are."""
    assert abs(flattening(6, LOW) - .825) < .03 and abs(flattening(6, 30) - .69) < .03 and flattening(.01) > .99


def test_an_uneven_vibrato_is_uneven():
    rng = np.random.default_rng(4)
    edges, high = np.cumsum(rng.uniform(.09, .26, 14)), rng.uniform(15, 60, 14)
    cents = lambda t: np.interp(t, [0, .5, *(.5 + edges)], [0, 0, *(high * (-1) ** np.arange(14))])                # noqa: E731
    r, = results(string(cents, seconds=2.6))
    assert r.vibrato.uneven and not r.good


def test_a_bend_with_vibrato_on_top():
    r, = results(string(lambda t: ramp(200)(t) + np.where(t > .9, 20 * np.sin(2 * np.pi * 5 * (t - .9)), 0), seconds=2.6))
    assert abs(r.bend.height - 200) < 8 and r.bend.in_tune and abs(r.vibrato.rate - 5) < .3 and abs(r.vibrato.width - 40) < 8


def test_plain_notes_and_changes_of_the_fret_say_nothing():
    assert not results(string(lambda t: 0 * t), string(lambda t: 0 * t, 67), string(lambda t: np.where(t > .8, 200, 0)))


def test_noise_and_chords_are_never_judged():
    chord = sum(string(lambda t: 0 * t, m) for m in (52, 56, 59, 64, 68)) / 2
    noise = np.random.default_rng(3).normal(0, .1, RATE).astype(np.float32)
    assert all(not r.sure for r in results(chord, noise))
    bent = string(ramp(200), 64) + string(lambda t: 0 * t, 60)
    assert all(not r.sure for r in results(bent))


def test_a_note_that_moves_from_the_first_moment_is_not_judged():
    r, = results(string(ramp(180, at=0, takes=.4)))
    assert not r.sure and r.bend is None


def lick(tuning=0):
    """What a player does at speed (measured from a real take): D5 bent a whole tone in 0.1 s right after the pick, let down, C5, the next one."""
    def bend(t):
        return tuning + 200 * np.clip((t - .07) / .1, 0, 1) * (1 - np.clip((t - .25) / .08, 0, 1))
    d, c = string(bend, 74, .4), string(lambda t: 0 * t + tuning, 72, .3)
    return np.concatenate([c, d] * 4)


@pytest.mark.parametrize("tuning", [0, -20])
def test_fast_bends_in_a_lick_are_all_heard(tuning):
    found = results(lick(tuning), target=200)
    assert len(found) == 4
    assert all(r.sure and abs(r.start - 74 - tuning / 100) < .1 and abs(r.bend.height - 200) < 12 and r.bend.released for r in found)


def test_the_line_of_a_fast_bend_has_no_holes_and_starts_at_the_note():
    watch, seen = Watch(200, LOW), {}
    for h in Tracker(lowest=LOW).feed(lick(), 3):
        watch.feed(h)
        if watch.now == watch.now:
            seen.setdefault(watch.notes, []).append(watch.now)
    bent = [m for m in seen.values() if max(m) > 75.5]
    assert len(bent) == 4 and all(m[0] < 74.3 and len(m) > 22 and np.abs(np.diff(m)).max() < .8 for m in bent)


def test_two_bends_without_a_pause():
    a, b = string(ramp(200), 64, 1.2), string(ramp(100), 64, 1.2)
    x = np.concatenate((a, b))
    assert [round(r.bend.height, -1) for r in results(x)] == [200, 100]


def test_long_playing_does_not_grow():
    w = Watch()
    from gp100mods.music.pitch import Heard
    for i in range(5000):
        w.feed(Heard(i * bends.STEP, -20, 64.0, .95))
    assert len(w._t) <= bends.LONGEST / bends.STEP + 2


# ---- the page
pytest.importorskip("PySide6")
import time                                                                         # noqa: E402

from test_studio import card, studio, wait                                          # noqa: E402, F401


@pytest.fixture
def page(studio):                                                                   # noqa: F811
    from gp100mods.app.practice_page import PracticePage
    p = PracticePage(studio)
    p.resize(840, 560)
    p.show()
    p.open("bends")
    assert p.stack.currentWidget() is p.bends
    yield p.bends                                                                   # p itself must live as long


def test_the_page_hears_judges_and_remembers(page, studio, card):                   # noqa: F811
    page.start()
    begin = time.perf_counter() + .1
    for i, height in enumerate((200, 160, 200, 100)):
        card.events.append((begin + i * 1.1, string(ramp(height, at=.25, takes=.15), seconds=.9)))
    wait(lambda: len(page.results) == 4)
    assert [round(r.bend.height, -1) for r in page.results] == [200, 160, 200, 100]
    assert page.word.text() == "Spot on" and "half tone" in page.text.text() and page.before.isVisibleTo(page)
    assert page.lines[1].text().startswith("E4  ·  whole tone  ·  Too low by") and not page.curve.grab().isNull()
    page.stop()
    assert not studio.listening and studio.history[-1]["id"] == "bends" and studio.history[-1]["overall"] == .75
    from gp100mods.app.progress_page import ProgressPage
    assert not ProgressPage(studio).grab().isNull()


def test_the_page_ends_with_a_note_that_still_rings_and_when_it_is_hidden(page, studio, card):          # noqa: F811
    page.start()
    card.events.append((time.perf_counter() + .1, string(ramp(200, at=.25, takes=.15), seconds=4)))
    wait(lambda: page.watch is not None and len(page.watch._t) > 90)
    page.parent().parent().hide()
    assert not page.running and not studio.listening and page.results[0].bend.in_tune and studio.history == []


def test_a_missing_pedal_is_explained(page, studio, card):                          # noqa: F811
    card.broken = "The computer does not see the pedal's sound card."
    page.start()
    wait(lambda: not page.running)
    assert page.text.text() == card.broken and page.start_btn.text() == "Start" and not studio.listening


def test_the_chosen_target_counts_and_is_remembered(page, studio):                  # noqa: F811
    page.target.buttons[300].click()
    page.start()
    assert page.watch.target == 300 and page.curve.target == 300
    page.target.buttons[100].click()
    assert page.watch.target == 100
    page.stop()
    from gp100mods.app.bend_page import BendPage
    assert BendPage(studio).target.value() == 100
