"""The line with the metronome and the drums beside the effects."""
import struct

import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from gp100mods.app import beat_bar, listening, riff_card  # noqa: E402
from gp100mods.app.beat_bar import Clicks  # noqa: E402
from gp100mods.app.widgets import app_settings  # noqa: E402
from gp100mods.music import audio, beats, riff, synth  # noqa: E402
from gp100mods.music.audio import RATE  # noqa: E402
from gp100mods.editor.protocol import STYLES  # noqa: E402
from test_riff import world  # noqa: E402,F401


def starts(x, over=.2):
    loud = np.flatnonzero(np.abs(x) > over)
    return loud[np.insert(np.diff(loud) > 2000, 0, True)]


def test_the_clicks_keep_the_tempo():
    c = Clicks(133, 4, 1)
    x = np.concatenate([c.next() for _ in range(400)])
    assert abs(len(x) - 400 * 60 / 133 * RATE) < 2                                                  # it does not drift
    at = starts(x)
    assert len(at) == 400 and np.ptp(np.diff(at)) <= 30
    peaks = [np.abs(x[a:a + 2000]).max() for a in at[:8]]
    assert peaks[0] == peaks[4] == 1 and max(peaks[1:4]) < .9                                       # loud, with an accent


def test_the_player_leaves_no_gap_between_beats(monkeypatch):
    written, c = [], Clicks(290, 4, 2)

    class Pcm:
        def __init__(self, *_):
            pass

        def begin(self, _silence):
            pass

        def delay(self):
            return 0

        def write(self, block):
            written.append(block[:, 0].copy())
            return True

        def close(self):
            pass
    monkeypatch.setattr(audio, "Pcm", Pcm)
    monkeypatch.setattr(audio, "POSSIBLE", True)
    player = audio.Player()
    want = Clicks(290, 4, 2)

    def beat():
        if c.beat < 50:
            player.add(c.next(), done=beat)
        else:
            player.finish()
    beat()                                                   # before it starts: this output never waits, and silence would come first
    player.start()
    player.thread.join(5)
    x = np.concatenate([want.next() for _ in range(50)])
    assert np.array_equal(np.concatenate(written)[:len(x)], x)


def test_parts_of_a_beat_fit_at_every_tempo():
    for bpm in (beat_bar.SLOWEST, 120, beat_bar.FASTEST):
        for parts in range(1, 5):
            x = Clicks(bpm, 1, parts).next()
            assert np.abs(x).max() <= 1 and abs(np.abs(x[:200]).max() - .8) < .01                   # bar 1: no accent
            for i in range(parts):
                assert np.abs(x[len(x) * i // parts:][:200]).max() > .3
    assert len(synth.loud_click(synth.PART)) < 60 / beat_bar.FASTEST / 4 * RATE


# ---- the pedal's rhythms, played by the computer
def bank(events):
    """An official file's section 0 with the same pattern in every place."""
    words = [*events, 0xFFFF]
    data = struct.pack("<101I", 100, *[404] * 100) + struct.pack(f"<{len(words)}H", *words)
    return bytes(beats.OFFSET) + data.ljust(beats.SIZE, b"\0")


ROCK = bank([0x8000 | 1 << 8 | 127, 60, 0x8000 | 6 << 8 | 90, 60, 0x8000 | 2 << 8 | 100, 120])      # kick, hat, the third drum; 2 quarters


def test_patterns_are_read_as_the_pedal_does():
    found = beats.patterns(ROCK)
    assert len(found) == 100 and found[0] == ([(0, 1, 127), (60, 6, 90), (120, 2, 100)], 240)
    assert found[95][0][2] == (120, beats.BELL, beats.BELL_GAIN)                                    # a metronome's accent
    assert beats.patterns(bytes(len(ROCK))) is None and beats.patterns(b"") is None
    assert beats.patterns(bank([0x8000 | 20 << 8 | 90, 60])) is None                                # there is no drum 21


def test_a_groove_keeps_the_tempo_and_takes_a_new_one_at_once():
    g = beats.Groove(beats.patterns(ROCK)[0], 133)
    x = np.concatenate([g.next() for _ in range(8 * 100)])                                          # 100 rounds
    assert abs(len(x) - 200 * 60 / 133 * RATE) < 2 and np.abs(x).max() <= 1
    turn = 2 * 60 / 133 * RATE
    a, b = (x[round(turn * n):][:3000] for n in (20, 80))
    assert np.corrcoef(a, b)[0, 1] > .95                                                            # and every round is the same
    g.bpm = 66.5
    assert abs(len(g.next()) - 2 * turn / 8) < 2


# ---- the line in the Editor
def listen_at(m, where):
    """The player chooses in the sound button's panel."""
    m.studio.place.where = where
    m.studio.place.changed.emit()


@pytest.fixture
def m(world, monkeypatch):                                                                          # noqa: F811
    app_settings().remove("beat")
    page, bar = world, world.beat
    bar.source, bar.style, bar.bar, bar.parts, bar.volumes = beat_bar.CLICK, 12, 4, 1, {True: 80, False: 75}
    bar.follow.setChecked(True)
    bar.set_studio(page.studio)
    bar.sender.setInterval(5)
    page.said = lambda: page.pedal.drums
    page.idle = lambda: page.wait(lambda: not bar._asked and not bar._pending and not bar.sender.isActive())
    bar.ask()
    assert page.idle()
    yield bar
    app_settings().remove("beat")


def test_one_click_starts_it_and_nothing_moves(world, m):                                           # noqa: F811
    where = world.lower.geometry()
    m.play.click()
    assert m.on and m.where == beat_bar.HERE and world.wait(lambda: len(world.pedal.heard) > 3)
    assert world.lower.geometry() == where and not world.said()["on"]
    player = m.player
    m.play.click()
    assert not m.on and m.player is None and player.stopped


def test_a_rhythm_is_played_by_the_pedal(world, m):                                                 # noqa: F811
    metal = STYLES.index(("Rock", "Metal 1"))
    m.choose(metal)
    assert world.idle() and world.said() == {"on": True, "style": metal, "tempo": 120, "volume": 75, "from_preset": 1}
    assert m.on and m.where == beat_bar.PEDAL and m.player is None and "Metal 1" in m.name.text()
    m.step(1)
    m.volume.setValue(40)
    assert world.idle() and STYLES[world.said()["style"]] == ("Rock", "Metal 2") and world.said()["volume"] == 40
    m.choose(beat_bar.CLICK)                                 # never both
    assert world.idle() and not world.said()["on"] and m.player is not None and m.volume.value() == 80
    m.choose(metal)
    m.stop()
    assert world.idle() and not world.said()["on"]


def test_the_rhythms_of_a_group_go_round(m):
    last = STYLES.index(("Funk", "Funk 4"))
    m.source = last
    m.step(1)
    assert STYLES[m.source] == ("Funk", "Funk 1") and not m.on
    m.step(-1)
    assert m.source == last


def test_the_computer_plays_the_rhythm_when_the_pedal_cannot(world, m):                             # noqa: F811
    m.parts_of_valeton = lambda: type("Parts", (), {"section0": ROCK})
    m.choose(20)
    assert world.idle() and m.where == beat_bar.PEDAL
    m.bpm.setValue(90)                                       # a tempo of its own: this pedal's drums only know the preset's
    assert world.idle() and m.where == beat_bar.HERE and not world.said()["on"] and m.sounds.bpm == 90
    m.follow.click()
    assert world.idle() and m.where == beat_bar.PEDAL and world.said()["on"] and m.bpm.value() == 120
    world.pedal.drums["from_preset"] = 0                     # "Drums own" in the pedal's menu
    m.ask()
    assert world.idle()
    m.bpm.setValue(77)
    assert world.idle() and m.where == beat_bar.PEDAL and world.said()["tempo"] == 77


def test_drums_are_heard_where_the_guitar_is(world, m, monkeypatch):                                # noqa: F811
    m.parts_of_valeton = lambda: type("Parts", (), {"section0": ROCK})
    said = []
    m.say.connect(said.append)
    monkeypatch.setattr(beat_bar.audio, "default_output", lambda: "pedal")                          # the only one the fake player knows
    monkeypatch.setattr(beat_bar.audio, "outputs", lambda: [])
    listen_at(m, listening.HERE)
    m.choose(20)
    assert m.where == beat_bar.HERE and m.player is not None
    listen_at(m, listening.PEDAL)
    assert world.idle() and m.where == beat_bar.PEDAL and world.said()["on"]
    listen_at(m, listening.OTHER)                            # the pedal's jacks go elsewhere: the drums come from the chosen output
    assert world.idle() and m.where == beat_bar.HERE and not world.said()["on"]
    m.parts_of_valeton, m._patterns = lambda: None, None
    m.stop()
    listen_at(m, listening.HERE)
    m.choose(20)
    assert m.where == beat_bar.PEDAL and any("own outputs" in text for text in said)


def test_drums_started_with_the_foot_show_up_and_stay(world, m):                                    # noqa: F811
    world.pedal.drums.update(on=True, style=54, volume=33)
    m.ask()
    assert world.idle() and m.on and m.play.isChecked() and m.source == 54 and m.volume.value() == 33
    m.leave()
    assert not m.on and world.said()["on"]
    m.ask()
    assert world.idle() and m.on
    world.pedal.drums["on"] = False
    m.ask()
    assert world.idle() and not m.on and not m.play.isChecked()


def test_drums_started_with_the_foot_go_on_while_the_computer_plays_the_guitar(world, m, monkeypatch):    # noqa: F811
    monkeypatch.setattr(beat_bar.audio, "default_output", lambda: "pedal")
    monkeypatch.setattr(beat_bar.audio, "outputs", lambda: [])
    m._patterns = [([(0, 1, 127)], 480)] * len(STYLES)
    listen_at(m, listening.HERE)
    m.follow.setChecked(False)
    world.pedal.drums.update(on=True, style=54)
    m.ask()
    assert world.idle() and m.on and m.where == beat_bar.PEDAL
    m._update()
    m.volume.setValue(20)
    assert world.idle() and world.wait(lambda: world.said()["volume"] == 20)
    assert world.said()["on"] and m.where == beat_bar.PEDAL and m.player is None
    m.bpm.setValue(m.bpm.value() + 10)                       # a tempo the pedal cannot play: now it is the computer's turn
    assert world.idle() and world.wait(lambda: not world.said()["on"]) and m.on and m.where == beat_bar.HERE


def test_a_note_says_that_the_drums_play_on_the_pedal_only_while_that_is_odd(world, m, monkeypatch):   # noqa: F811
    monkeypatch.setattr(beat_bar.audio, "default_output", lambda: "pedal")
    monkeypatch.setattr(beat_bar.audio, "outputs", lambda: [])
    m._patterns = [([(0, 1, 127)], 480)] * len(STYLES)
    note = m.where_note

    def by_foot(on):
        world.pedal.drums["on"] = on
        m.ask()
        assert world.idle()
    by_foot(True)
    assert m.by_foot and note.isHidden()                                                            # the player listens there
    listen_at(m, listening.HERE)
    assert m.where == beat_bar.PEDAL and not note.isHidden() and "pedal" in note.text.text()
    by_foot(False)
    assert note.isHidden()                                                                          # by itself
    m.choose(20)
    assert m.where == beat_bar.HERE and note.isHidden()                                             # the sound button says where
    m.stop()
    assert world.idle()
    by_foot(True)
    note.close_btn.click()
    by_foot(False)
    by_foot(True)
    assert note.isHidden() and m.on                                                                 # dismissed is dismissed


def test_the_tempo_is_the_presets_until_another_is_chosen(world, m):                                # noqa: F811
    m.play.click()
    world.tempo_spin.setValue(97)
    assert m.sounds.bpm == m.bpm.value() == 97
    m.bpm.setValue(140)
    world.tempo_spin.setValue(98)
    assert m.sounds.bpm == 140 and not m.follow.isChecked() and m.on                                # and the preset keeps its own
    m.follow.click()
    assert m.sounds.bpm == 98


def test_tapping(m, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(beat_bar.time, "monotonic", lambda: now[0])
    for _ in range(4):
        m.tap.pressed.emit()
        now[0] += .4
    assert m.bpm.value() == 150 and not m.follow.isChecked()
    now[0] += 5
    m.tap.pressed.emit()
    assert m.bpm.value() == 150                                                                     # a new beginning says nothing yet


def test_the_click_waits_for_the_riff_and_the_drums_go_on(world, m):                                # noqa: F811
    m.play.click()
    world.riff.sound, world.riff.gain = riff.built_in(), 1.0
    world.riff_btn.click()
    world.riff.play_btn.click()
    assert world.riff.state == riff_card.PLAYING and m.on and m.player is None
    world.riff.play_btn.click()
    assert world.riff.state == riff_card.IDLE and m.on and m.player is not None                     # by itself
    m.choose(20)
    assert world.idle()
    world.riff.play_btn.click()
    assert world.idle() and world.said()["on"] and m.on
    m.choose(beat_bar.CLICK)                                 # the last wish wins
    assert world.riff.state == riff_card.IDLE and m.player is not None and world.wait(lambda: not world.pedal.computer_plays)


def test_it_waits_for_the_pedal_and_stops_with_the_page(world, m, monkeypatch):                     # noqa: F811
    problem = [("gone", "")]
    monkeypatch.setattr(beat_bar.audio, "output_problem", lambda: problem[0])
    m.play.click()
    assert m.player is None and m.problem.isVisible()
    problem[0] = ("", "")
    m.problem.timer.timeout.emit()
    assert m.player is not None and not m.problem.isVisible()
    m.choose(20)
    world.hide()
    assert not m.on and m.player is None and world.wait(lambda: not world.said()["on"])


def test_the_list_stays_open_while_one_tries_them(world, m):                                        # noqa: F811
    m.name.click()
    panel = world.beat_panel
    assert panel.isVisible() and panel.pages.currentIndex() == 0
    panel.groups[0].button(3).click()
    assert m.bar == 3 and m.on and m.source == beat_bar.CLICK
    panel.kinds.setCurrentRow(5)                             # looking at a group changes nothing yet
    blues = panel.lists[4]
    assert m.source == beat_bar.CLICK and panel.pages.currentWidget() is blues
    blues.itemClicked.emit(blues.item(1))
    assert STYLES[m.source] == ("Blues", "Blues 2") and panel.isVisible() and world.idle() and world.said()["on"]
    QTest.keyClick(panel, Qt.Key_Escape)
    assert not panel.isVisible() and not m.name.isChecked() and m.on


def test_keys(world, m):                                                                            # noqa: F811
    if QApplication.activeModalWidget():                     # the first start's questions
        QApplication.activeModalWidget().reject()
    world.activateWindow()
    assert world.wait(world.isActiveWindow)
    enabled = world.patch.blocks[0].enabled
    QTest.mouseClick(world.chain.tiles[0], Qt.LeftButton, pos=QPoint(20, 20))
    world.wait(lambda: False, .1)
    QTest.keyClick(world, Qt.Key_Space)
    assert m.on and world.patch.blocks[0].enabled == enabled                                        # not the effect that was clicked last
    world.tempo_spin.setFocus()
    QTest.keyClick(world.tempo_spin, Qt.Key_Space)
    assert not m.on
    world.name_edit.setFocus()
    QTest.keyClick(world.name_edit, Qt.Key_Space)
    assert not m.on                                          # a name may have a space
    QTest.keyClick(world.name_edit, Qt.Key_M, Qt.ControlModifier)
    assert m.on
    QTest.keyClick(world, Qt.Key_Up, Qt.ControlModifier)
    assert m.bpm.value() == 125
