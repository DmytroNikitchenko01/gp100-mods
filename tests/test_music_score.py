"""Note recognition and marking, on made-up guitars whose notes are known. Every kind of mistake has to be found, and what cannot be heard
must not be called a mistake."""
import numpy as np
import pytest

from gp100mods.music import score as S
from gp100mods.music.fretboard import Instrument, boxes, grips
from gp100mods.music.pitch import Tracker, midi_of, pitch
from gp100mods.music.synth import RATE, mix, pluck
from gp100mods.music.theory import CHORDS, SCALES

GUITAR = Instrument()


def play(notes, seconds, noise=1e-3, drive=0.0, seed=0):
    """notes: (time, pitches, length). The sound at the rate of the marking."""
    events = []
    for k, (time, pitches, length) in enumerate(notes):
        for i, p in enumerate(pitches):
            y = pluck(p, max(.1, length), seed=1 + (k * 7 + i) % 11)
            events.append((time + .012 * i, y, .5 / len(pitches) ** .5))
    x = mix(events, seconds)
    if drive:
        x = np.tanh(x * drive) * .5
    x = x + np.random.default_rng(seed).normal(0, noise, len(x)).astype(np.float32)
    return np.convolve(x, np.ones(2) / 2, "same")[::2].astype(np.float32)


def scale_targets(bpm=100, per_beat=2):
    shape = boxes(GUITAR, "A", SCALES["minor_pentatonic"])[0]
    step = 60 / bpm / per_beat
    return [S.Target(1 + i * step, (GUITAR.pitch(*p),), step * .95, id=i, bar=i // 8, places=(p,)) for i, p in enumerate(shape.places)]


def as_played(targets, jitter=0.0, seed=1):
    rng = np.random.default_rng(seed)
    return [[t.time + rng.normal(0, jitter), t.pitches, t.length] for t in targets]


@pytest.mark.parametrize("midi", [30, 35, 40, 45, 52, 59, 64, 76, 86])
def test_pitch_is_exact_to_a_few_cents(midi):
    x = pluck(midi, 1.0)[4000:12000]
    hz, clarity = pitch(x)
    assert abs(midi_of(hz) - midi) < .06 and clarity > .9


def test_the_tracker_follows_notes_and_stays_silent_on_chords_and_noise():
    x = mix([(0.2, pluck(45, .5), .5), (.7, pluck(52, .5), .5), (1.2, pluck(57, .5), .5)], 1.7)
    heard = [h for a in range(0, len(x), 700) for h in Tracker.feed(tracker, x[a:a + 700], (a + 700) / RATE)] if (tracker := Tracker()) else []
    notes = [h for h in heard if h.midi]
    assert {h.note for h in notes} == {45, 52, 57} and all(abs(h.cents) < 15 for h in notes)
    first = min(h.time for h in notes if h.note == 45)
    assert .2 < first < .33
    assert 3 <= sum(h.attack for h in heard) <= 4
    noise = np.random.default_rng(1).normal(0, .1, RATE).astype(np.float32)
    assert not any(h.midi for h in Tracker().feed(noise))


@pytest.mark.parametrize("drive", [0, 12])
@pytest.mark.parametrize("bpm", [60, 120, 170])
def test_a_clean_run_is_all_right(bpm, drive):
    targets = scale_targets(bpm)
    r = S.evaluate(play(as_played(targets, .012), targets[-1].time + 1.5, drive=drive), targets)
    assert r.count(S.WRONG) == 0 and r.count(S.MISSED) == 0 and r.count(S.HIT) >= 11 and len(r.extras) == 0
    assert r.timing > .95 and r.overall > .95


def test_every_mistake_is_found_where_it_was_made():
    targets = scale_targets(90)
    notes = as_played(targets)
    notes[2][1] = (targets[2].pitches[0] + 1,)            # a fret beside
    notes[5][0] += .12                                    # late
    notes[8][0] -= .11                                    # early
    del notes[10]                                         # missed
    notes[3][2] = .3
    notes.append([targets[3].time + .33 * .5 + .0, (73,), .12])        # an extra note between two others
    r = S.evaluate(play(notes, targets[-1].time + 1.5), targets)
    results = [v.result for v in r.verdicts]
    assert results[2] == S.WRONG and r.verdicts[2].heard == (targets[2].pitches[0] + 1,)
    assert results[10] == S.MISSED
    assert r.verdicts[5].timing == "late" and r.verdicts[8].timing == "early"
    assert [v for v in (0, 1, 3, 4, 6, 7, 9, 11) if results[v] != S.HIT or r.verdicts[v].timing] == []
    assert [m for _, m in r.extras] == [73]
    assert dict(r.mistakes()) == {"a fret beside": 1, "missed": 1, "late": 1, "early": 1, "extra": 1}


@pytest.mark.parametrize("kind", ["pick", "finger", "open string"])
@pytest.mark.parametrize("bpm, per_beat", [(60, 1), (80, 2)])
def test_small_noises_while_a_note_rings_are_no_extra_notes(kind, bpm, per_beat):
    targets = scale_targets(bpm, per_beat)
    x, rng, q = play(as_played(targets, .012), targets[-1].time + 1.5), np.random.default_rng(3), np.arange(2600) / S.RATE
    for t in targets[:-1]:
        at = int((t.time + t.length * .6) * S.RATE)
        if kind == "pick":
            noise = .1 * rng.normal(0, .6, len(q)) * np.exp(-q * 30)
        elif kind == "finger":
            noise = .1 * (np.sin(2 * np.pi * 55 * q) * np.exp(-q * 25) + .3 * rng.normal(0, 1, len(q)) * np.exp(-q * 90))
        else:                                                 # the string that a finger leaves
            noise = .05 * pluck([40, 45, 50, 55, 59, 64][t.places[0][0]], .3)[::2][:len(q)]
        x[at:at + len(noise)] += noise
    r = S.evaluate(x, targets)
    assert r.count(S.HIT) == len(targets) and r.extras == []


def test_a_string_stopped_just_before_the_next_note_is_not_taken_for_it():
    targets = scale_targets(70)
    x = play([[t.time + .05, t.pitches, t.length - .09] for t in targets], targets[-1].time + 1.5)
    rng, q = np.random.default_rng(3), np.arange(1500) / S.RATE
    for t in targets[1:]:                                     # 70 ms before the stroke, and nearer to the beat than it
        at = int((t.time - .02) * S.RATE)
        x[at - 200:at + 1430] *= .05
        x[at:at + len(q)] += .25 * np.exp(-q * 40) * (np.sin(2 * np.pi * 48 * q) + .5 * rng.normal(0, 1, len(q)))
    r = S.evaluate(x, targets, delay=0)
    assert [v.result for v in r.verdicts] == [S.HIT] * len(targets) and r.extras == []


@pytest.mark.parametrize("step", [0, 1, 3, 7, -5])
@pytest.mark.parametrize("gain", [1, .6])
def test_real_extra_notes_are_found_also_softer_ones(step, gain):
    targets = scale_targets(60, 1)
    seconds = targets[-1].time + 1.5
    more = [(t.time + t.length * .55, (t.pitches[0] + step,), t.length * .45) for t in targets[1:-1:3]]
    x = play(as_played(targets, .012), seconds) + gain * play(more, seconds, noise=0)
    assert [m for _, m in S.evaluate(x, targets).extras] == [p[0] for _, p, _ in more]


def test_a_shared_delay_is_not_the_players_mistake():
    targets = scale_targets(100)
    late = [[t + .13, p, n] for t, p, n in as_played(targets, .01)]
    r = S.evaluate(play(late, targets[-1].time + 1.5), targets)
    assert abs(r.delay - .13) < .02 and r.timing > .95 and r.count(S.HIT) == 12


CHORD_TESTS = [("C", "maj"), ("A", "min"), ("G", "maj"), ("E", "min"), ("D", "maj"), ("F", "maj"), ("E", "dom7"), ("A", "power")]


def chord_targets():
    return [S.Target(1 + i, tuple(GUITAR.pitch(*p) for p in grips(GUITAR, r, CHORDS[c])[0].places), .9, id=i, bar=i) for i, (r, c) in enumerate(CHORD_TESTS)]


@pytest.mark.parametrize("drive", [0, 3])
def test_right_chords_are_right(drive):
    targets = chord_targets()
    r = S.evaluate(play(as_played(targets, .01), 10, drive=drive), targets)
    assert r.count(S.WRONG) == 0 and r.count(S.MISSED) == 0 and r.count(S.HIT) >= 7, [(v.result, v.heard, v.missing) for v in r.verdicts]


def test_heavily_distorted_chords_are_not_called_mistakes():
    targets = chord_targets()
    r = S.evaluate(play(as_played(targets, .01), 10, drive=15, noise=5e-3), targets)
    assert r.count(S.WRONG) == 0 and r.count(S.MISSED) == 0 and any(v.distorted for v in r.verdicts)


def test_other_chords_are_not_accepted():
    targets = chord_targets()
    notes = as_played(targets)
    for i in range(len(notes)):
        notes[i][1] = targets[(i + 1) % len(targets)].pitches
    r = S.evaluate(play(notes, 10), targets)
    assert r.count(S.HIT) == 0 and r.count(S.WRONG) >= 6, [(v.result, v.heard, v.missing) for v in r.verdicts]


def test_major_for_minor_is_heard():
    grip = tuple(GUITAR.pitch(*p) for p in ((0, 5), (1, 7), (2, 7), (3, 5), (4, 5), (5, 5)))               # A minor
    major = tuple(p + (p % 12 == 0) for p in grip)
    r = S.evaluate(play([(1, major, 1.2)], 3), [S.Target(1, grip, 1.2)])
    assert r.verdicts[0].result == S.WRONG and 61 in r.verdicts[0].heard


def test_silence_is_missed_and_noise_is_not_a_right_note():
    targets = scale_targets(100)
    r = S.evaluate(np.zeros(int(6 * S.RATE), np.float32), targets)
    assert r.count(S.MISSED) + r.count(S.UNSURE) == 12 and r.count(S.HIT) == 0
    r = S.evaluate(np.random.default_rng(3).normal(0, .05, 6 * S.RATE).astype(np.float32), targets)
    assert r.count(S.HIT) <= 1


def bent(midi, up, seconds, after=.15, during=.15):
    """A string whose pitch rises by `up` semitones: the sound is read faster and faster."""
    y = pluck(midi, seconds * 1.6)
    t = np.arange(int(seconds * RATE)) / RATE
    speed = 2 ** (up * np.clip((t - after) / during, 0, 1) / 12)
    return np.interp(np.cumsum(speed), np.arange(len(y)), y).astype(np.float32)


@pytest.mark.parametrize("up, kind", [(2, None), (1, "bend too low"), (3, "bend too high")])
def test_bends(up, kind):
    x = mix([(1, bent(64, up, 1.0), .5)], 3)[::2]
    r = S.evaluate(x, [S.Target(1, (64,), 1.0, bend=2)])
    v = r.verdicts[0]
    assert v.result == S.HIT and abs(v.bent - up) < .25
    assert [k for k, _ in r.mistakes()] == ([kind] if kind else [])


def test_a_hammer_on_needs_no_attack():
    y = pluck(57, 1.2)
    t = np.arange(len(y)) / RATE
    x = mix([(1, np.interp(np.cumsum(np.where(t > .5, 2 ** (2 / 12), 1)), np.arange(len(y)), y).astype(np.float32), .5)], 3)[::2]
    r = S.evaluate(x, [S.Target(1, (57,), .5), S.Target(1.5, (59,), .4, slur=True)])
    assert [v.result for v in r.verdicts] == [S.HIT, S.HIT]


def test_the_worst_stretch():
    r = S.Report([], [], bars={0: (4, 4), 1: (4, 4), 2: (1, 4), 3: (2, 4), 4: (4, 4), 5: (3, 4), 6: (4, 4)})
    assert r.worst_bars() == (2, 3)
    assert S.Report([], [], bars={0: (4, 4)}).worst_bars() is None


# ---------------------------------------------------------------- `mark`: what is known from before may not be true any more
def later(targets, seconds, up=0):
    return [(t.time + seconds, tuple(p + up for p in t.pitches), t.length) for t in targets]


def test_a_delay_learned_with_other_headphones_is_found_out():
    targets = scale_targets()
    x = play(later(targets, .2), targets[-1].time + 2)
    assert S.evaluate(x, targets, delay=.03).count(S.HIT) < len(targets)
    r = S.mark(x, targets, delay=.03)
    assert r.fresh and r.count(S.HIT) == len(targets) and abs(r.delay - .2) < .03
    assert not S.mark(x, targets, delay=.2).fresh
    assert S.mark(x, targets).count(S.HIT) == len(targets)              # nothing learned yet, and even notes: one note early fits as well


def test_everything_played_in_another_tuning_is_one_remark_and_no_mistakes():
    targets = scale_targets()
    r = S.mark(play(later(targets, .02, up=-2), targets[-1].time + 2), targets)
    assert r.moved == -2 and r.count(S.HIT) == len(targets) and r.verdicts[0].target.pitches == targets[0].pitches


def test_a_few_wrong_notes_stay_wrong():
    targets = scale_targets()
    notes = [(t, (p[0] + (i in (3, 7)),), n) for i, (t, p, n) in enumerate(later(targets, .02))]
    r = S.mark(play(notes, targets[-1].time + 2), targets)
    assert not r.moved and [i for i, v in enumerate(r.verdicts) if v.result == S.WRONG] == [3, 7]


def test_a_level_that_stands_still_is_not_judged():
    """High gain: no attack to be found, notes of its own. "Not sure" is true, "missed" is not."""
    targets = scale_targets(bpm=200)
    x = play(later(targets, .02), targets[-1].time + 2)
    e = np.sqrt(np.convolve(x * x, np.ones(400) / 400, "same")) + 1e-3
    r = S.mark((x / e * .1).astype(np.float32), targets)
    assert r.count(S.MISSED) == r.count(S.WRONG) == 0


def test_the_shorter_fft_hears_the_same():
    """The comparison of the sound with itself, summed up lag by lag."""
    from gp100mods.music import pitch as module
    rng = np.random.default_rng(1)
    assert all(module.fft_size(n) >= n and module.fft_size(n) % 2 == 0 for n in range(1, 6000))
    for hz in (41, 110, 440, 1320):
        x = (np.sin(2 * np.pi * hz * np.arange(4000) / RATE) + rng.normal(0, .05, 4000)).astype(np.float32)
        got = pitch(x)
        before, module.fft_size = module.fft_size, lambda least: 1 << 14
        try:
            want = pitch(x)
        finally:
            module.fft_size = before
        assert abs(got[0] / want[0] - 1) < 1e-9 and abs(got[1] - want[1]) < 1e-9 and abs(1200 * np.log2(got[0] / hz)) < 10


def test_without_the_quick_look_the_rest_is_the_same():
    x = np.concatenate([np.sin(2 * np.pi * hz * np.arange(12000) / RATE) * np.exp(-np.arange(12000) / 9000) for hz in (110, 330, 660)]).astype(np.float32)
    a, b = Tracker().feed(x), Tracker().feed(x, quick=False)
    assert [(h.midi, h.clarity, h.attack) for h in a] == [(h.midi, h.clarity, h.attack) for h in b]
    assert all(h.quick == h.midi for h in b) and any(h.quick != h.midi for h in a)
