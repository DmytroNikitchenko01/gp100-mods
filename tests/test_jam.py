"""Free playing over chords: which chords fit a scale, how a bar of them sounds, and the page with a sound card that is not there."""
import threading
import time

import numpy as np
import pytest

from gp100mods.music import jam, synth
from gp100mods.music.pitch import midi_of
from gp100mods.music.theory import CHORDS, ROOTS, SCALES, pitch_class, triads_in


def names(scale, root, progression, bars=1):
    return " ".join(c.name for c in jam.line(SCALES[scale], root, progression, bars))


# ---- the chords
def test_progressions_are_the_known_ones():
    assert names("minor", "A", (1, 6, 3, 7)) == "Am F C G" and names("major", "G", (1, 5, 6, 4)) == "G D Em C"
    assert names("major", "Bb", (2, 5, 1, 1)) == "Cm F Bb Bb" and names("dorian", "D", (1, 4, 1, 4)) == "Dm G Dm G"
    assert names("harmonic_minor", "A", (1, 4, 5, 1)) == "Am Dm E Am" and names("lydian", "C", (1, 2, 1, 2)) == "C D C D"
    assert names("minor", "E", (1, 7, 6, 7), 2) == "Em Em D D C C D D"
    assert names("blues", "A", jam.BLUES, 2) == "Am Am Am Am Dm Dm Am Am Em Dm Am Em"          # twelve bars stay twelve


def test_a_pentatonic_is_played_over_the_chords_of_its_parent():
    for scale, parent in jam.PARENTS.items():
        assert jam.chords(SCALES[scale], "F#") == jam.chords(SCALES[parent], "F#")
        assert set(SCALES[scale].steps) - {3, 6} <= set(SCALES[parent].steps)                    # all but the blue notes


def test_only_major_and_minor_chords_are_offered():
    for scale in SCALES.values():
        offered = jam.progressions(scale)
        assert bool(offered) == (scale.id not in ("locrian", "whole_tone", "diminished", "chromatic")), scale.id
        assert not offered or (1,) in offered
        for root in ROOTS:
            for p in offered:
                assert all(jam.line(scale, root, p))
    assert (1, 6, 4, 5) in jam.progressions(SCALES["major"]) and (1, 6, 3, 7) not in jam.progressions(SCALES["major"])         # Bdim in C
    assert (2, 5, 1, 1) not in jam.progressions(SCALES["minor"]) and (1, 6, 3, 7) not in jam.progressions(SCALES["harmonic_minor"])
    assert triads_in(SCALES["major"], "C") == ["C", "Dm", "Em", "F", "G", "Am", "Bdim"] and triads_in(SCALES["blues"], "C") == []


def test_the_grip_of_a_chord():
    for root in ROOTS:
        for minor in (False, True):
            chord = jam.Chord(root, minor)
            assert 40 <= chord.pitches[0] <= 51 and chord.pitches[0] % 12 == pitch_class(root)
            assert {p % 12 for p in chord.pitches} == chord.classes == {(pitch_class(root) + s) % 12 for s in CHORDS["min" if minor else "maj"].steps}
            assert list(chord.pitches) == sorted(chord.pitches)


# ---- the sound
@pytest.mark.parametrize("bpm", [40, 77, 90, 133, 240])
@pytest.mark.parametrize("clicks", [False, True])
def test_the_bars_of_a_round_join_exactly(bpm, clicks):
    chords = jam.line(SCALES["minor"], "A", (1, 6, 3, 7), 2)
    bars = [jam.bar(c, bpm, clicks) for c in chords]
    assert {len(b) for b in bars} == {jam.bar_length(bpm)} and abs(len(bars[0]) - 4 * 60 / bpm * jam.RATE) <= .5
    for b, after in zip(bars, bars[1:] + bars[:1]):
        assert b.dtype == np.float32 and b[0] == after[0] == 0 and abs(b[-1]) < 1e-6 and np.abs(b).max() < 1       # no step, nothing cut off
        assert np.abs(b[-10:]).max() < .02
    beat = 60 / bpm * jam.RATE
    for b in bars:                                                   # no gap: it sounds until just before every strum, and in the last beat too
        for start in (1, 2, 2.5, 3, 4):
            end = round(start * beat) - 600
            assert np.sqrt((b[end - 1000:end] ** 2).mean()) > .01


@pytest.mark.parametrize("root, minor", [("A", True), ("F", False), ("C#", True), ("Eb", False), ("E", True)])
def test_the_notes_of_the_chord_are_heard(root, minor):
    chord = jam.Chord(root, minor)
    x = jam.bar(chord, 40)[:round(1.4 * jam.RATE)]                   # the first strum, long enough to tell half tones apart
    spectrum = np.abs(np.fft.rfft(x * np.hanning(len(x)), 1 << 19))
    hz = np.fft.rfftfreq(1 << 19, 1 / jam.RATE)
    for p in chord.pitches:
        near = (hz > 440 * 2 ** ((p - 69.5) / 12)) & (hz < 440 * 2 ** ((p - 68.5) / 12))
        top = np.argmax(np.where(near, spectrum, 0))
        assert abs(midi_of(hz[top]) - p) < .2, p
    low = (hz > 75) & (hz < 440 * 2 ** ((chord.pitches[-1] - 68.5) / 12))
    loud = [i for i in np.flatnonzero(low) if spectrum[i] == spectrum[max(0, i - 8):i + 9].max() and spectrum[i] > .15 * spectrum[low].max()]
    assert {round(midi_of(hz[i])) % 12 for i in loud} == chord.classes                          # and no others


# ---- the page
pytest.importorskip("PySide6")
from conftest import themed_app                                                    # noqa: E402
from test_studio import card, studio, wait                                         # noqa: E402, F401

from gp100mods.app.widgets import app_settings                                     # noqa: E402


class Player:
    """Plays in real time without a sound card, and remembers what and whether there was a gap."""
    broken, late = "", .05

    def __init__(self, failed=None, to=None):
        self.failed, self.to, self.gain = failed, to, 1
        self.pieces, self.played, self.gaps, self.ended = [], [], 0, threading.Event()
        self.most = 0
        Player.last = self

    def add(self, sound, starts=None, done=None):
        self.pieces.append((sound, starts))
        self.most = max(self.most, len(self.pieces))

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def stop(self):
        self.ended.set()

    def run(self):
        if self.broken:
            return self.failed(self.broken)
        at = time.perf_counter()
        while not self.ended.is_set():
            if not self.pieces:
                self.gaps += 1
                self.ended.wait(.005)
                at = time.perf_counter()
                continue
            sound, starts = self.pieces.pop(0)
            self.played.append(sound)
            starts(at + self.late)
            at += len(sound) / synth.RATE
            self.ended.wait(max(0, at - time.perf_counter()))


@pytest.fixture
def page(studio, monkeypatch):                                                     # noqa: F811
    from gp100mods.app.practice_page import PracticePage
    app_settings().clear()
    themed_app()
    monkeypatch.setattr(Player, "broken", "")
    studio.player_class = Player
    whole = PracticePage(studio)
    whole.resize(1200, 800)
    whole.show()
    whole.library.jam.clicked.emit("jam")
    assert whole.stack.currentWidget() is whole.jam
    whole.jam.bpm.setValue(240)
    yield whole.jam
    whole.hide()


def choose(box, data):
    assert box.findData(data) >= 0
    box.setCurrentIndex(box.findData(data))
    box.activated.emit(box.currentIndex())


def test_the_loop_goes_round_without_a_gap_and_shows_its_chords(page, studio):     # noqa: F811
    begun, seen = [], []
    studio.performs.connect(lambda: begun.append(1))
    choose(page.chords, "1-6-3-7")
    assert page.chords.currentText() == "Am – F – C – G" and page.big.text() == "Am" and page.next.text() == "F in 1 bar"
    page.toggle()
    player = Player.last
    assert begun and page.start_btn.text() == "Stop" and player.gain == studio.volume()

    def look():
        if not seen or seen[-1][0] != page.big.text():
            bright = {m.text for m in page.neck.marks.values() if not m.dim}
            seen.append((page.big.text(), page.next.text(), bright))
        return len(player.played) == 6
    wait(look)
    # the scale is A C D E G: only what the chord has of it stands out
    assert seen[:5] == [("Am", "F in 1 bar", {"A", "C", "E"}), ("F", "C in 1 bar", {"A", "C"}), ("C", "G in 1 bar", {"C", "E", "G"}),
                        ("G", "Am in 1 bar", {"D", "G"}), ("Am", "F in 1 bar", {"A", "C", "E"})]
    assert player.gaps == 0 and player.most == 1                                    # never more than a bar ahead
    assert np.array_equal(player.played[1], jam.bar(jam.Chord("F", False), 240, True)) and np.array_equal(player.played[0], player.played[4])
    studio.set_volume(100)
    assert player.gain == 1
    page.toggle()
    assert player.ended.is_set() and page.player is None and page.start_btn.text() == "Start" and not studio.listening and studio.history == []


def test_changes_are_heard_with_the_next_bar(page, studio):                        # noqa: F811
    page.start()
    player = Player.last
    wait(lambda: len(player.played) == 2 and page.big.text() == "F")
    page.root.set_root("C")
    page.root.chosen.emit("C")
    choose(page.scale, "major")
    choose(page.chords, "1-5-6-4")
    page.click.setChecked(False)
    assert page.big.text() == "F" and page.next.text() == "C in 1 bar"              # still the old chord, and what comes
    wait(lambda: page.big.text() == "C")
    page.bars.buttons[2].click()
    assert page.next.text() == "G in 1 bar"
    wait(lambda: page.big.text() == "G")
    assert page.next.text() == "Am in 2 bars"
    wait(lambda: page.big.text() == "Am")
    assert player is Player.last and player.gaps == 0
    assert [jam.Chord("C", False), *[jam.Chord("G", False)] * 2, jam.Chord("A", True)] == [
        next(c for c in jam.chords(SCALES["major"], "C") if c and np.array_equal(x, jam.bar(c, 240))) for x in player.played[2:6]]
    page.bpm.setValue(200)
    wait(lambda: len(player.played[-1]) == jam.bar_length(200))
    page.stop()
    from gp100mods.app.jam_page import JamPage
    again = JamPage(studio)                                                         # everything is remembered
    assert (again.root.root(), again.scale.currentData(), again.chords.currentData(), again.bpm.value(), again.bars.value(),
            again.click.isChecked()) == ("C", "major", "1-5-6-4", 200, 2, False)


def test_a_progression_that_the_new_scale_has_not_is_replaced(page):
    choose(page.chords, "1-6-3-7")
    choose(page.scale, "major")
    assert page.chords.currentData() == "1-6-4-5" and page.big.text() == "A"
    choose(page.chords, "-".join(map(str, jam.BLUES)))
    assert page.chords.currentText() == "12-bar blues: A, D, E" and page.next.text() == "D in 4 bars" and not page.bars.isEnabled()
    choose(page.chords, "1")
    assert page.chords.currentText() == "Only A" and page.next.text() == ""
    for i in range(page.scale.count()):                                             # every scale, in every key
        choose(page.scale, page.scale.itemData(i))
        for root in ROOTS:
            page.root.set_root(root)
            page.root.chosen.emit(root)
            assert page.round and any(not m.dim for m in page.neck.marks.values())


def test_leaving_the_page_ends_the_sound(page, studio):                            # noqa: F811
    from gp100mods.music.fretboard import TUNINGS, Instrument
    page.start()
    first = Player.last
    wait(lambda: first.played)
    studio.set_instruments([Instrument("Bass", TUNINGS[4]["Bass"])], 0)             # another neck, the same chords
    assert not first.ended.is_set() and {s for s, _ in page.neck.marks} == {0, 1, 2, 3}
    page.window().hide()
    assert first.ended.is_set() and page.player is None
    page.window().show()
    page.start()
    second = Player.last
    page._starts.emit(page.run - 1, 0.0)                                            # a late word of the first one
    assert not page.turn.isActive()
    page._leave()
    assert second.ended.is_set() and page.window().stack.currentWidget() is page.window().library


def test_a_sound_error_is_shown(page):
    page.start()
    page.stop()
    Player.broken = "The sound card is busy."
    page.start()
    wait(lambda: page.player is None)
    assert page.note.text() == "The sound card is busy." and page.start_btn.text() == "Start" and not page.feed.isActive()
    Player.broken = ""
    page.start()
    assert page.note.text() == "" and page.player is not None
