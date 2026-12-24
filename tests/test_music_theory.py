"""Notes, scales, the neck, the exercises and the time of a tab: checked against what guitar books say."""
import pytest

from gp100mods.music import exercises, tabs
from gp100mods.music.fretboard import TUNINGS, Instrument, CAGED_SCALES, boxes, caged, caged_scale, grips, has_caged
from gp100mods.music.theory import CHORDS, ROOTS, SCALES, identify, note_name, parse_note, pitch_class, spell

GUITAR = Instrument()


@pytest.mark.parametrize("root, scale, notes", [("E", "major", "E F# G# A B C# D#"), ("F", "major", "F G A Bb C D E"), ("A", "blues", "A C D Eb E G"),
                                                ("F", "minor", "F G Ab Bb C Db Eb"), ("A", "harmonic_minor", "A B C D E F G#")])
def test_scales_are_spelled_like_in_a_book(root, scale, notes):
    assert SCALES[scale].notes(root) == notes.split()


def test_notes_and_names():
    assert parse_note("E2") == 40 and parse_note("bb1") == 34 and parse_note("F#1") == 30 and note_name(69) == "A4" and spell("C", "b7") == "Bb"
    with pytest.raises(ValueError):
        parse_note("H2")


def test_the_first_pentatonic_box_is_the_known_one():
    first = next(b for b in boxes(GUITAR, "A", SCALES["minor_pentatonic"]) if b.name == "1")
    assert first.places == ((0, 5), (0, 8), (1, 5), (1, 7), (2, 5), (2, 7), (3, 5), (3, 7), (4, 5), (4, 8), (5, 5), (5, 8))


def test_open_chords_come_first():
    def best(root, chord):
        return dict(grips(GUITAR, root, CHORDS[chord])[0].places)
    assert best("C", "maj") == {1: 3, 2: 2, 3: 0, 4: 1, 5: 0}
    assert best("E", "min") == {0: 0, 1: 2, 2: 2, 3: 0, 4: 0, 5: 0}


def test_caged_only_where_its_grips_fit():
    assert [s.name for s in caged(GUITAR, "C")] == ["C", "A", "G", "E", "D"]
    assert has_caged(Instrument("7", TUNINGS[7]["Standard"])) and not has_caged(Instrument("x", TUNINGS[6]["Drop D"]))


def test_chords_are_recognised_with_every_name():
    found = identify([parse_note(n) for n in "A2 C3 E3 G3".split()])
    assert [(r, c.symbol) for r, c in found] == [("A", "m7"), ("C", "6")]


def test_places_of_a_note_and_saving():
    assert GUITAR.places(64) == [(1, 19), (2, 14), (3, 9), (4, 5), (5, 0)]
    left = Instrument("Лев", TUNINGS[8]["Drop E"], 24, True)
    assert Instrument.from_json(left.to_json()) == left


@pytest.mark.parametrize("instrument", [Instrument(f"{n} {name}", tuning, 24) for n, all_ in TUNINGS.items() for name, tuning in all_.items()], ids=lambda i: i.name)
def test_every_exercise_can_be_played_on_every_instrument(instrument):
    for e in exercises.EXERCISES:
        for root in (e.root, "Eb"):
            steps = e.build(instrument, root)
            if e.quiz:
                assert steps
                continue
            for s in steps:                                       # none at all is allowed: the page says so
                assert all(0 <= f <= 24 for _, f in s.places) and len({p[0] for p in s.places}) == len(s.places), (e.id, root)
            bars = sum(s.beats for s in steps) / 4
            assert abs(bars - round(bars)) < 1e-6, (e.id, root)     # a float sum may end at x.999999
    assert all(e.build(GUITAR, e.root) for e in exercises.EXERCISES)


def test_suggestions_bring_back_what_went_badly():
    history = [{"kind": "exercise", "id": "spider", "overall": .4, "when": 1}, {"kind": "exercise", "id": "pent1", "overall": .95, "when": 2}]
    ids = [e.id for e in exercises.suggest(history, exercises.BEGINNER, 4)]
    assert ids[0] == "spider" and "pent1" not in ids and len(ids) == 4


DATA = {"tempo": [[0, 120], [3840, 60]], "bars": [[0, 3840, 0], [3840, 7680, 1], [7680, 11520, 1]], "targets": [
    {"id": 0, "bar": 0, "tick": 0, "length": 960, "pitches": [40], "places": [[0, 0]], "dead": False, "slur": False, "bend": 0},
    {"id": 1, "bar": 1, "tick": 4800, "length": 960, "pitches": [45, 52], "places": [[1, 0], None], "dead": False, "slur": False, "bend": 0},
    {"id": 2, "bar": 1, "tick": 4800, "length": 480, "pitches": [64], "places": [[5, 0]], "dead": False, "slur": False, "bend": 2},
    {"id": 3, "bar": 2, "tick": 7680, "length": 960, "pitches": [47], "places": [[1, 2]], "dead": False, "slur": True, "bend": 1}]}


def test_the_time_of_a_tab_follows_tempo_speed_and_section():
    targets, length, clock = tabs.section(DATA, 0, 2)
    assert [t.time for t in targets] == [0, 3.0, 6.0] and length == 10
    assert targets[1].pitches == (45, 52, 64) and targets[1].length == 1 and targets[1].bend == 0 and targets[2].slur
    targets, length, clock = tabs.section(DATA, 1, 1, .5)
    assert [t.time for t in targets] == [2.0] and length == 8 and clock.seconds(3840) == 0 and targets[0].bar == 1


def test_caged_scale_positions_are_the_known_ones():
    frets = lambda shape: [[f for s, f in shape.places if s == string] for string in range(6)]
    assert frets(caged_scale(GUITAR, "A", "E")) == [[5, 7], [4, 5, 7], [4, 6, 7], [4, 6, 7], [5, 7], [4, 5, 7]]
    assert frets(caged_scale(GUITAR, "A", "E", "minor")) == [[5, 7, 8], [5, 7, 8], [5, 7], [4, 5, 7], [5, 6, 8], [5, 7, 8]]
    assert frets(caged_scale(GUITAR, "A", "E", "harmonic_minor")) == [[5, 7, 8], [5, 7, 8], [6, 7], [4, 5, 7], [5, 6], [4, 5, 7, 8]]
    assert caged_scale(GUITAR, "D", "E", "dorian").places == caged_scale(GUITAR, "C", "D").places        # a mode is the major scale
    assert caged_scale(Instrument("x", TUNINGS[6]["Drop D"]), "A", "E") is None


@pytest.mark.parametrize("scale", CAGED_SCALES)
def test_every_caged_shape_holds_its_scale_under_the_hand(scale):
    for instrument in (GUITAR, Instrument("7", TUNINGS[7]["Standard"])):
        for root in ROOTS:
            steps = SCALES[scale].steps
            for letter in "EDCAG":
                places = caged_scale(instrument, root, letter, scale).places
                pitches = [instrument.pitch(*p) for p in places]
                run = [p % 12 for p in range(pitches[0], pitches[-1] + 1) if (p - pitch_class(root)) % 12 in steps]
                assert [p % 12 for p in pitches] == run, (root, letter)          # in order, nothing missed, nothing twice
                assert pitch_class(root) in run, (root, letter)
                for string in range(len(instrument.strings) - 6, len(instrument.strings)):
                    line = [f for s, f in places if s == string]
                    assert line and min(line) >= 0 and max(line) - min(line) <= 4, (root, letter, string)
