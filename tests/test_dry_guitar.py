"""Marking with the dry guitar: one side of the pedal's USB recording is borrowed and always given back."""
import numpy as np
import pytest

pytest.importorskip("PySide6")
from fake_og import FakeOg, make_record  # noqa: E402
from gp100mods.app import dry_guitar  # noqa: E402
from gp100mods.app.dry_guitar import BORROWED, DryGuitar, pitch_shift  # noqa: E402
from gp100mods.app.editor_worker import NotReady  # noqa: E402
from gp100mods.app.pedal_link import PedalLink  # noqa: E402
from gp100mods.app.session import Plan, Session  # noqa: E402
from gp100mods.app.widgets import app_settings  # noqa: E402
from gp100mods.editor import model, protocol as P  # noqa: E402
from gp100mods.music import score, synth  # noqa: E402
from gp100mods.music.pitch import Heard  # noqa: E402
from test_studio import card, studio, wait  # noqa: E402,F401

SHIFTER = next(e for e in model.catalog().effects(0) if e.name == "Pitch Shifter")


def shifter(high=0, low=-7, dry=0, high_volume=0, low_volume=99, on=True):
    return 0, SHIFTER.id, on, dict(zip([p.slot for p in SHIFTER.params], (high, low, dry, high_volume, low_volume)))


def pedal(*blocks, protocol=P.SETTINGS_PROTOCOL):
    fake = FakeOg([make_record("Korn", list(blocks))] + [bytes(model.RECORD_BYTES)] * 98)
    fake.protocol = protocol
    return fake


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(dry_guitar, "SETTLE_S", .01)
    monkeypatch.setattr(dry_guitar, "PATIENCE_S", .1)


@pytest.mark.parametrize("block, moved", [(shifter(), -7), (shifter(on=False), 0), (shifter(dry=99, low_volume=50), 0),
                                          (shifter(high=12, high_volume=99, low_volume=20), 12)])
def test_how_far_the_pitch_shifter_moves_the_sound(block, moved):
    assert pitch_shift(model.parse_record(make_record("x", [block]))) == moved


def borrow(studio, connector):                                                                      # noqa: F811
    ear, told = DryGuitar(studio, connector), []
    ear.borrow(lambda *what: told.append(what))
    wait(lambda: told)
    return ear, told[0]


def test_a_side_is_borrowed_and_given_back(studio):                                                 # noqa: F811
    fake = pedal(shifter())
    ear, told = borrow(studio, fake.connector)
    assert told == (0, -7) and studio.dry == 0
    assert (fake.settings["usb_left"], fake.settings["usb_right"]) == (P.DRY, P.EFFECT)
    ear.release(wait=2)
    assert fake.settings["usb_left"] == P.EFFECT and studio.dry is None and not app_settings().contains(BORROWED)


def test_a_side_the_player_made_dry_stays_dry(studio):                                              # noqa: F811
    fake = pedal()
    fake.settings["usb_right"] = P.DRY
    ear, told = borrow(studio, fake.connector)
    assert told == (1, 0) and studio.dry == 1
    ear.release(wait=2)
    assert (fake.settings["usb_left"], fake.settings["usb_right"]) == (P.EFFECT, P.DRY)


def test_without_a_pedal_or_with_old_firmware_it_goes_on(studio):                                   # noqa: F811
    def nobody():
        raise NotReady("No pedal")
    ear, told = borrow(studio, nobody)
    assert told == (None, 0)
    ear.release(wait=2)
    fake = pedal(shifter(), protocol=P.SETTINGS_PROTOCOL - 1)
    ear, told = borrow(studio, fake.connector)
    assert told[0] is None and fake.settings["usb_left"] == P.EFFECT
    ear.release(wait=2)


def test_after_a_crash_the_next_connection_gives_the_side_back(studio):                             # noqa: F811
    fake = pedal()
    fake.settings["usb_left"] = P.DRY
    app_settings().setValue(BORROWED, "usb_left")
    link, seen = PedalLink(fake.connector), []
    link.loaded.connect(lambda values, can: seen.append(values))
    link.open()
    wait(lambda: seen)
    link.close()
    assert seen[0]["usb_left"] == P.EFFECT and not app_settings().contains(BORROWED)


def test_a_song_behind_a_pitch_shifter_is_marked_in_the_songs_notes(studio, card):                  # noqa: F811
    """The tab says A1; the player's fingers and the dry side are seven semitones above it."""
    fake = pedal(shifter())
    studio.ear = DryGuitar(studio, fake.connector)
    targets = [score.Target(.3 + i * .3, (p,), .28, id=i) for i, p in enumerate((33, 36, 38, 33, 40, 36, 41, 33, 38, 36))]
    session, reports = Session(studio, delay_key="tabs/delay", by_ear=True), []
    session.finished.connect(reports.append)
    began = []
    session.start(Plan(targets, 3.6, np.zeros(int(3.6 * 44100), np.float32)), lambda: began.append(1))
    assert not began                                                          # first the pedal is asked
    wait(lambda: began)
    for t in targets:
        card.events.append((card.zero + t.time + .03, synth.pluck(t.pitches[0] + 7, .3) * .2))
    wait(lambda: reports)
    r = reports[0]
    assert r.count(score.HIT) == len(targets) and [v.target.pitches for v in r.verdicts] == [t.pitches for t in targets]
    wait(lambda: fake.settings["usb_left"] == P.EFFECT)


@pytest.mark.parametrize("protocol, added", [(P.SETTINGS_PROTOCOL, 0), (P.SETTINGS_PROTOCOL - 1, -7)])
def test_an_exercise_is_what_the_fingers_play(studio, card, protocol, added):                       # noqa: F811
    """The dry side has the exercise's own notes; with older firmware, which cannot change a side, the Pitch Shifter's are expected."""
    from gp100mods.app.practice_page import PracticePage
    fake = pedal(shifter(), protocol=protocol)
    studio.ear = DryGuitar(studio, fake.connector)
    page, reports = PracticePage(studio), []
    page.open("pent1", "A")
    player = page.player
    player.bpm.setValue(140)
    player.count_in.setChecked(False)
    player.session.finished.connect(reports.append)
    player.start()
    wait(card.started.is_set)
    assert (fake.settings["usb_left"] == P.DRY) == (added == 0)
    start = card.zero + player.plan.lead
    for t in player.plan.targets:
        card.events += [(start + t.time + .03, synth.pluck(p + added, t.length) * .2) for p in t.pitches]
    wait(lambda: reports, 30)
    r = reports[0]
    assert r.count(score.HIT) == len(player.plan.targets) and not r.moved
    assert [v.target.pitches for v in r.verdicts] == [t.pitches for t in player.plan.targets]
    wait(lambda: fake.settings["usb_left"] == P.EFFECT)


@pytest.mark.parametrize("protocol, added", [(P.SETTINGS_PROTOCOL, 0), (P.SETTINGS_PROTOCOL - 1, -7)])
def test_the_note_quiz_is_what_the_fingers_play(studio, card, protocol, added):                     # noqa: F811
    from gp100mods.app.practice_page import PracticePage
    fake = pedal(shifter(), protocol=protocol)
    studio.ear = DryGuitar(studio, fake.connector)
    page = PracticePage(studio)
    page.open("find_low")
    page.player.toggle()
    quiz = page.player.quiz
    page.player.toggle()                                                      # stopped before the pedal has answered
    assert page.player.quiz is None and not studio.listening
    page.player.toggle()
    quiz = page.player.quiz
    wait(lambda: quiz.waiting)
    string, note = quiz.questions[0]
    low = studio.instrument.strings[string]
    midi = next(low + f for f in range(12) if (low + f) % 12 == note)
    for _ in range(8):
        studio.heard.emit(Heard(0, -20, float(midi + added), .95))
    assert quiz.right == 1 and not quiz.waiting
    page.player.stop()
    wait(lambda: fake.settings["usb_left"] == P.EFFECT)
