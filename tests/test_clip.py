"""Cutting a piece out of the last minutes: the marks of the presets, the picture, listening and saving."""
import wave

import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, Qt                                               # noqa: E402
from PySide6.QtTest import QTest                                                    # noqa: E402
from PySide6.QtWidgets import QMenu, QMessageBox                                    # noqa: E402
from test_last_minutes import feed, inner, last, sound                              # noqa: E402, F401
from test_studio import card, studio, wait                                          # noqa: E402, F401

from gp100mods.app.clip_dialog import ClipDialog, TimeBox                           # noqa: E402
from gp100mods.app.clip_view import BAND, GRIP, LEFT, MOVE, OVER, RIGHT, TAKES       # noqa: E402
from gp100mods.app.last_minutes import LENGTH, LastMinutesButton                    # noqa: E402
from gp100mods.app.widgets import app_settings                                      # noqa: E402
from gp100mods.music import takes                                                   # noqa: E402

WAH, LEAD = (0, "WAH"), (6, "LEAD")


def played(m):
    """40 s of WAH, 0.7 s of a preset passed on the way, 50 s of LEAD, a long pause, 20 s of LEAD."""
    m.plays(WAH)
    feed(m, sound(40, .1, .1), block=4096)
    m.plays((3, "OTHER"))
    feed(m, sound(.7, .2, .2), block=4096)
    m.plays(LEAD)
    feed(m, sound(50, .5, .25), block=4096)
    feed(m, sound(10, 0, 0), block=4096)
    feed(m, sound(20, .5, .25), block=4096)


# ---- the memory
def test_it_knows_which_preset_was_played_when():
    m = takes.Memory(300)
    played(m)
    clip = m.clip()
    assert [s[2] for s in clip.stretches()] == [WAH, (3, "OTHER"), LEAD]
    a, b, _ = clip.stretches()[2]
    assert abs(a - 40.7) < .2 and b == clip.seconds
    assert len(clip.gaps()) == 1 and abs(clip.gaps()[0] - (90.7 + takes.PAUSE)) < .3
    assert clip.main_preset() == LEAD and clip.main_preset(0, 45) == WAH and takes.Clip([]).main_preset() is None


def test_pauses_divide_it_into_takes():
    m = takes.Memory(300)
    m.plays(WAH)
    hum = .002
    for seconds, loud in ((8, .3), (2.6, hum), (.3, .3), (2.6, hum), (6, .3), (1.2, hum), (6, .3), (10, 0), (12, .3)):
        feed(m, sound(seconds, loud, loud), block=4096)
    m.plays(LEAD)                                                            # louder, no pause before it
    feed(m, sound(5, .9, .9), block=4096)
    clip = m.clip()
    found = clip.takes()                                                     # the knock is none, a second of rest divides nothing
    assert len(found) == 3
    gap = clip.gaps()[0]
    for (a, b), (x, y) in zip(found, ((0, 9.5), (13.3, 28.2), (gap, clip.seconds))):
        assert abs(a - x) < .3 and abs(b - y) < .3, found
    assert all(a[1] <= b[0] for a, b in zip(found, found[1:]))
    assert takes.Clip([]).takes() == []


def test_silence_alone_has_no_take():
    m = takes.Memory(300)
    feed(m, sound(2, 0, 0), block=4096)
    assert m.clip().takes() == []


def test_news_of_a_preset_that_come_late_count_from_before():
    m = takes.Memory(60)
    m.plays(WAH)
    feed(m, sound(10))
    m.plays(LEAD, .5)
    m.plays(LEAD, .5)                                                       # the same again changes nothing
    feed(m, sound(5))
    assert abs(m.clip().stretches()[1][0] - 9.5) < .15


def test_a_piece_has_just_these_samples_and_the_dry_guitar_too():
    m = takes.Memory(20)
    ramp = np.linspace(.1, .9, 5 * takes.RATE, dtype=np.float32)
    feed(m, np.stack([ramp, -ramp], 1), takes.LEFT)
    m._close()
    clip = m.clip()
    heard, dry = clip.cut(1, 3)
    assert len(heard) == len(dry) == 2 * takes.RATE
    assert np.allclose(inner(heard), ramp[takes.RATE:3 * takes.RATE][takes.SOFT:-takes.SOFT, None], atol=1e-6)
    assert np.allclose(inner(dry)[:, 0], -ramp[takes.RATE:3 * takes.RATE][takes.SOFT:-takes.SOFT], atol=1e-6)
    assert np.allclose(inner(clip.heard(1, 3)), inner(heard)) and len(clip.peaks()) == -(-clip.frames // takes.STEP)
    assert abs(clip.peaks()[-2] - .9) < .01


def test_a_shorter_memory_forgets_the_oldest_and_a_longer_one_nothing():
    m = takes.Memory(20)
    feed(m, sound(20))
    m.resize(60)
    assert abs(m.seconds - 20) < .2
    feed(m, sound(20))
    assert abs(m.seconds - 40) < .3
    m.resize(10)
    assert abs(m.seconds - 10) < .2


def test_nothing_is_kept_while_the_app_itself_plays_and_the_joint_does_not_click():
    m = takes.Memory(20)
    feed(m, sound(1.03))
    m.pause(True)
    feed(m, sound(3, .9, .9))
    m.pause(False)
    feed(m, sound(1))
    m._close()
    clip = m.clip()
    x = takes.unpack(clip.heard())[:, 0]
    assert abs(clip.seconds - 2.03) < .01 and x.max() < .51 and len(clip.gaps()) == 1
    assert np.abs(np.diff(x)).max() < .01


# ---- the window
@pytest.fixture
def window(last):                                                                   # noqa: F811
    played(last.memory)
    d = ClipDialog(last)
    d.resize(920, 560)
    d.show()
    QTest.qWait(20)
    yield d
    try:
        d.close()
    except RuntimeError:
        pass                                                                        # the test closed it


def spot(d, t, y):
    return QPoint(round(d.view._x(t)), y)


def drag(d, a, b, y, keys=Qt.NoModifier):
    QTest.mousePress(d.view, Qt.LeftButton, keys, spot(d, a, y))
    to = spot(d, b, y)
    QTest.mouseMove(d.view, to)
    QTest.mouseMove(d.view, to)
    QTest.mouseRelease(d.view, Qt.LeftButton, keys, to)


def test_it_opens_with_the_last_phrase_and_the_name_of_its_preset(window):
    v = window.view
    assert abs(v.a - window.clip.gaps()[0]) < .01 and v.b == window.clip.seconds
    assert window.name.text() == "LEAD" and window.save_btn.text() == "Save 0:20" and window.path.whole.endswith(" LEAD.wav")
    assert v.hasFocus() and v.part == MOVE and window.save_btn.isDefault()


def test_a_click_on_a_preset_takes_what_was_played_with_it(window):
    v = window.view
    v.show_all()
    QTest.mouseClick(v, Qt.LeftButton, Qt.NoModifier, spot(window, 20, BAND[0] + 10))
    assert v.a == 0 and abs(v.b - 40) < .2 and window.name.text() == "WAH"
    before = v.a, v.b
    QTest.mouseClick(v, Qt.LeftButton, Qt.NoModifier, spot(window, 40.4, BAND[0] + 10))      # only passed on the way
    assert (v.a, v.b) == before
    QTest.keyClick(v, Qt.Key_PageDown)
    assert window.name.text() == "LEAD" and abs(v.a - 40.7) < .2
    QTest.keyClick(v, Qt.Key_PageUp)
    assert window.name.text() == "WAH"
    window.name.setFocus()
    window.name.selectAll()
    QTest.keyClicks(window.name, "My riff E R")                                              # letters and the space are text there
    QTest.keyClick(v, Qt.Key_PageDown)
    assert window.name.text() == "My riff E R" and window.player is None


def test_a_click_on_a_take_chooses_it(window):
    v = window.view
    v.show_all()
    first, last = v.takes
    QTest.mouseClick(v, Qt.LeftButton, Qt.NoModifier, spot(window, 60, TAKES[0] + 10))
    assert (v.a, v.b) == first and first[1] - first[0] > 85
    assert "Take 2" in v._tip("takes", v._x(last[0] + 5)) and v._place(QPoint(round(v._x(last[0] - .8)), TAKES[0] + 10)) == ""
    QTest.keyClick(v, Qt.Key_PageDown, Qt.ShiftModifier)
    assert (v.a, v.b) == last
    QTest.keyClick(v, Qt.Key_PageUp, Qt.ShiftModifier)
    assert (v.a, v.b) == first


def test_dragging_chooses_and_edges_move(window):
    v = window.view
    v.show_all()
    y = int(v.wave.center().y())
    drag(window, 10, 25, y)
    assert abs(v.a - 10) < .3 and abs(v.b - 25) < .3
    drag(window, v.b, 32, y)
    assert abs(v.a - 10) < .3 and abs(v.b - 32) < .3
    long = v.b - v.a
    drag(window, 20, 24, GRIP[0] + 8)                                                        # the grip: the length stays
    assert abs(v.a - 14) < .3 and abs(v.b - v.a - long) < 1e-6
    drag(window, v.b, v.a - 5, y)                                                            # never over the other edge
    assert abs(v.b - v.a - 1) < 1e-6
    drag(window, v.b, 39.8, y)
    assert v.b == window.clip.stretches()[0][1]                                              # it holds on to the next preset
    QTest.mouseClick(v, Qt.LeftButton, Qt.NoModifier, QPoint(5, OVER[1] // 2))
    assert v.v0 == 0


def test_keys_and_boxes_move_by_tenths(window):
    v = window.view
    v.select(10, 20)
    QTest.keyClick(v, Qt.Key_Right)
    assert abs(v.a - 10.1) < 1e-6 and abs(v.b - 20.1) < 1e-6
    v.choose_part(LEFT)
    QTest.keyClick(v, Qt.Key_Left, Qt.ShiftModifier)
    assert abs(v.a - 9.1) < 1e-6 and abs(v.b - 20.1) < 1e-6
    QTest.keyClick(v, Qt.Key_Tab)
    assert v.part == RIGHT
    window.to_box.setValue(30)
    assert v.b == 30 and window.to_box.text() == "0:30.0"
    for text, value in (("1:23.4", 83.4), ("83,4", 83.4), ("12", 12)):
        assert TimeBox(200).valueFromText(text) == pytest.approx(value)
    QTest.keyClick(v, Qt.Key_Plus)
    assert v.v1 - v.v0 < 61
    for _ in range(9):
        QTest.keyClick(v, Qt.Key_Plus)
    assert abs(v.v1 - v.v0 - 5) < 1e-6
    QTest.keyClick(v, Qt.Key_0)
    assert (v.v0, v.v1) == (0, v.seconds)


def test_saving_several_pieces_one_after_the_other(window, last):                   # noqa: F811
    v = window.view
    v.select(5, 8)
    QTest.keyClick(v, Qt.Key_Return)
    wait(lambda: window.status.text().startswith("✓ Saved: "))
    assert not window.save_btn.isEnabled() and window.isVisible() and v.saved == [(5, 8)] and not window.folder_btn.isHidden()
    v.select(50, 54)
    assert window.save_btn.isEnabled()
    QTest.keyClick(v, Qt.Key_Return)
    wait(lambda: len(v.saved) == 2)
    files = sorted(last.folder.glob("*.wav"))
    assert [f.name.split(" ", 2)[2] for f in files] == ["LEAD.wav", "WAH.wav"]
    lengths = []
    for f in files:
        with wave.open(str(f)) as w:
            lengths.append(w.getnframes() / takes.RATE)
    assert lengths == [4, 3]


def test_a_full_disk_leaves_everything_as_it_was(window, last, tmp_path):           # noqa: F811
    (tmp_path / "music").write_text("a file where the folder should be")
    window.save()
    wait(lambda: "Could not save" in window.status.text())
    assert window.save_btn.isEnabled() and not window.view.saved


class Player:
    """Asks for the next piece at once, as the real one does when its buffer has room."""
    made = []

    def __init__(self, failed=None, to=None):
        self.failed, self.queue, self.sound, self.stopped, self.gain = failed, [], [], False, 1
        Player.made.append(self)

    def start(self):
        pass

    def finish(self):
        pass

    def add(self, sound, starts=None, done=None):                                   # noqa: F811
        self.queue.append((sound, starts, done))

    def run(self, pieces):
        import time
        for _ in range(pieces):
            if not self.queue:
                return
            x, starts, done = self.queue.pop(0)
            if starts:
                starts(time.perf_counter())
            self.sound.append(x)
            if done:
                done()

    def stop(self):
        self.stopped = True


def test_it_plays_the_piece_and_remembers_nothing_meanwhile(window, last, studio):  # noqa: F811
    studio.player_class = Player
    v = window.view
    v.select(36, 42.5)
    QTest.keyClick(v, Qt.Key_Space)
    p = Player.made[-1]
    p.run(50)
    x = np.concatenate(p.sound)
    assert len(x) == round(6.5 * takes.RATE) and x.shape[1] == 2 and window.play_btn.text() == "■ Stop"
    assert np.allclose(x[1000:-1000], takes.unpack(window.clip.heard(36, 42.5))[1000:-1000], atol=1e-6) and abs(x[0]).max() == abs(x[-1]).max() == 0
    window._tick()
    assert v.at is not None and 36 <= v.at < 37
    before = last.memory.seconds
    feed(last.memory, sound(2))
    assert last.memory.seconds == before
    QTest.keyClick(v, Qt.Key_Space)
    assert p.stopped and v.at is None and window.play_btn.text() == "▶ Play"
    wait(lambda: not last.memory._paused)
    window.hear_end()
    p = Player.made[-1]
    p.run(50)
    assert len(np.concatenate(p.sound)) == 3 * takes.RATE
    window.repeat.setChecked(True)
    window.toggle()
    window.toggle()
    p = Player.made[-1]
    p.run(20)
    assert len(np.concatenate(p.sound)) > 13 * takes.RATE                           # from the beginning again
    QTest.keyClick(v, Qt.Key_Escape)
    assert window.isVisible() and window.player is None                             # first what plays, then the window
    window.repeat.setChecked(False)


def test_the_close_button_and_esc_close_the_window(last):                            # noqa: F811
    from PySide6.QtWidgets import QPushButton
    played(last.memory)
    for how in ("button", "x", "esc", "button while it plays"):
        d = ClipDialog(last)
        gone = []
        d.destroyed.connect(lambda *_, gone=gone: gone.append(1))
        d.show()
        QTest.qWait(20)
        if how == "button while it plays":
            d.studio.player_class = Player
            d.toggle()
        if how.startswith("button"):
            next(b for b in d.findChildren(QPushButton) if b.text() == "Close").click()
        elif how == "x":
            d.windowHandle().close()
        else:
            QTest.keyClick(d.view, Qt.Key_Escape)
        wait(lambda gone=gone: gone)                                                # noqa: B023
        assert gone, how


def test_no_sound_card_is_said_and_cutting_goes_on(window, studio, last):           # noqa: F811
    studio.player_class = Player
    window.toggle()
    Player.made[-1].failed("No sound output.")
    wait(lambda: "Cannot play: No sound output." in window.status.text())
    assert window.player is None and window.save_btn.isEnabled()
    window.toggle()
    window.close()
    wait(lambda: not last.quiet and not last.memory._paused)


# ---- the button
def test_the_length_is_chosen_in_the_menu(last, monkeypatch):                       # noqa: F811
    b, menu = LastMinutesButton(last), QMenu()
    b.fill(menu)
    texts = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert texts[0] == "Nothing played yet" and not menu.actions()[0].isEnabled() and "Cut and save…" not in texts
    lengths = next(a.menu() for a in menu.actions() if a.menu())
    assert [a.text().split(" min")[0] for a in lengths.actions()] == ["2", "5", "10", "15", "30"]
    assert [a.isChecked() for a in lengths.actions()] == [False, True, False, False, False]
    lengths.actions()[4].trigger()
    assert last.minutes == 30 == app_settings().value(LENGTH, 0, int)
    feed(last.memory, sound(150), block=4096)
    asked = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: asked.append(box.text()))
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: None)
    b.choose_length(2)
    assert asked == ["Keep only the last 2 minutes?"] and last.minutes == 30 and last.memory.seconds > 149
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: next(x for x in box.buttons() if x.text() == "Shorten"))
    b.choose_length(2)
    assert last.minutes == 2 and abs(last.memory.seconds - 120) < .2
    app_settings().remove(LENGTH)


def test_the_menu_opens_the_window_once_and_quick_saves_have_the_right_name(last):  # noqa: F811
    played(last.memory)
    b, files = LastMinutesButton(last, lambda: "P01 now"), []
    b.cut()
    first = b.window_
    b.cut()
    assert b.window_ is not first and b.window_.isVisible()
    b.window_.close()
    last.saved.connect(files.extend)
    last.preset_plays(0, "WAH")                                                     # what is on now is not what was played
    last.save(30, "P01 now")
    wait(lambda: files)
    assert files[0].name.endswith(" LEAD.wav")
