"""The last minutes of playing: what is kept, what is written, and that it keeps out of the way."""
import wave

import numpy as np
import pytest

pytest.importorskip("PySide6")
from test_studio import card, studio, wait                                          # noqa: E402, F401

from gp100mods.app.last_minutes import ALWAYS, ON, LastMinutes, LastMinutesButton, clock           # noqa: E402
from gp100mods.app.widgets import app_settings                                     # noqa: E402
from gp100mods.music import takes                                                  # noqa: E402
from gp100mods.music.fretboard import TUNINGS, Instrument                          # noqa: E402

RATE = takes.RATE


def sound(seconds, left=.5, right=.25):
    return np.tile(np.array([[left, right]], np.float32), (round(seconds * RATE), 1))


def feed(memory, x, sides=takes.BOTH, block=256):
    for a in range(0, len(x), block):
        memory.feed(x[a:a + block], sides)


def values(packed):
    n = np.zeros((*packed.shape[:2], 4), np.uint8)
    n[..., 1:] = packed
    return n.view("<i4")[..., 0] / 2 ** 31


def inner(packed):
    """Without the ends, which fade (test_clicks.py)."""
    return values(packed)[takes.SOFT:-takes.SOFT]


def test_samples_are_kept_exactly_and_the_loudest_do_not_wrap():
    x = np.array([[0, 1], [-1, 1.5], [-2, 2 ** -23]], np.float32)
    assert np.allclose(values(takes.pack(x)), [[0, 1], [-1, 1], [-1, 2 ** -23]], atol=2e-7)


def test_only_the_last_minutes_stay():
    m = takes.Memory(2)
    feed(m, sound(3, .1, .1))
    feed(m, sound(1, .5, .25))
    heard, dry = m.take()
    assert dry is None and abs(len(heard) / RATE - 2) < .1 and abs(m.seconds - 2) < .1
    assert np.allclose(inner(heard)[-RATE // 2:], [.5, .25], atol=1e-6) and np.allclose(inner(heard)[:100], .1, atol=1e-6)
    assert abs(len(m.take(.5)[0]) / RATE - .5) < .001


def test_long_pauses_do_not_push_the_riff_out():
    m = takes.Memory(10)
    assert m.take() == (None, None) and m.seconds == 0
    feed(m, sound(2))
    feed(m, sound(60, 0, 0))
    assert abs(m.seconds - 2) < .3                                          # walking to the computer is not part of it
    feed(m, sound(1))
    assert abs(m.seconds - (2 + takes.PAUSE + 1)) < .4


def test_the_soft_beginning_after_a_pause_is_there():
    m = takes.Memory(20)
    feed(m, sound(1))
    feed(m, sound(takes.PIECE * 60 / RATE, 0, 0))
    soft = 5e-4                                                             # below QUIET
    feed(m, sound(takes.PIECE / RATE, soft, soft))
    m._close()
    feed(m, sound(1))
    assert np.isclose(values(m.take()[0])[:, 0], soft, atol=1e-6).any()


@pytest.mark.parametrize("sides, heard_level, dry_level", [(takes.BOTH, [.5, .25], None), (takes.LEFT, [.5, .5], .25), (takes.RIGHT, [.25, .25], .5),
                                                           (takes.DRY, [.5, .25], None)])
def test_the_side_with_the_effects_is_heard_in_both_ears_and_the_dry_one_is_a_file_of_its_own(sides, heard_level, dry_level):
    m = takes.Memory(5)
    feed(m, sound(1), sides)
    heard, dry = m.take()
    assert np.allclose(inner(heard), heard_level, atol=1e-6)
    assert dry is None if dry_level is None else dry.shape[1] == 1 and np.allclose(inner(dry), dry_level, atol=1e-6)


def test_the_side_may_change_while_playing():
    m = takes.Memory(5)
    feed(m, sound(1), takes.BOTH)
    feed(m, sound(1), takes.RIGHT)                                          # a marked session borrowed the left side
    heard, dry = m.take()
    assert dry is None and len(heard) >= 1.9 * RATE
    assert np.allclose(inner(heard)[:1000], [.5, .25], atol=1e-6) and np.allclose(inner(heard)[-1000:], .25, atol=1e-6)


def test_files_are_wav_and_never_overwritten(tmp_path):
    m = takes.Memory(5)
    feed(m, sound(1), takes.RIGHT)
    first, second = (takes.save(tmp_path / "new", "riff", *m.take()) for _ in range(2))
    assert [p.name for p in first + second] == ["riff.wav", "riff dry.wav", "riff (2).wav", "riff (2) dry.wav"]
    with wave.open(str(first[0])) as f:
        assert (f.getnchannels(), f.getsampwidth(), f.getframerate()) == (2, 3, RATE) and f.getnframes() == len(m.take()[0])
    assert not list((tmp_path / "new").glob("*.part"))


# ---- in the app
@pytest.fixture
def last(studio, tmp_path):                                                         # noqa: F811
    last = LastMinutes(studio, there=lambda: True, folder=tmp_path / "music")
    yield last
    last.close()


def test_off_until_it_is_wanted_and_remembered(last, studio):                       # noqa: F811
    assert not last.on and not studio.listening
    last.switch(True)
    assert studio.listening and last.listening and not studio._pitch and app_settings().value(ON, False, bool)
    studio.listen("page")
    studio.release("page")
    assert last.listening and studio.listening                                      # a page that ends does not end this
    last.switch(False)
    assert not studio.listening


def test_a_missing_pedal_is_looked_for_again_and_an_update_has_it_alone(last, studio, card):        # noqa: F811
    last.timer.setInterval(30)
    card.broken = "no pedal"
    last.switch(True)
    wait(lambda: not studio.listening)
    assert last.on
    card.broken = ""
    wait(lambda: last.listening)
    last.set_blocked(True)
    last._listen()
    assert not studio.listening
    last.set_blocked(False)
    wait(lambda: last.listening)


def test_without_a_pedal_nothing_is_tried(studio, tmp_path):                        # noqa: F811
    last = LastMinutes(studio, there=lambda: False, folder=tmp_path)
    last.switch(True)
    assert not studio.listening and studio.error == ""
    last.close()


@pytest.mark.parametrize("always, left_on, starts_on", [(True, False, True), (False, True, True), (False, False, False)])
def test_on_at_every_start_when_ticked_otherwise_as_it_was_left(studio, tmp_path, always, left_on, starts_on):       # noqa: F811
    from types import SimpleNamespace
    from gp100mods.app import menu_order
    from gp100mods.app.app_settings_page import AppSettingsPage
    from gp100mods.app.main import MOVABLE
    last = LastMinutes(studio, there=lambda: True, folder=tmp_path)
    last.switch(left_on)
    studio.window = SimpleNamespace(menu_order=menu_order.clean("", MOVABLE), in_menu=lambda key: True)
    page = AppSettingsPage(studio)
    page.remember.setChecked(always)
    assert last.on == left_on and app_settings().value(ALWAYS, False, bool) == always       # ticking changes nothing right now
    last.close()
    again = LastMinutes(studio, there=lambda: True, folder=tmp_path)
    assert again.on == starts_on
    again.close()


def test_saving_from_the_sidebar(last, studio):                                     # noqa: F811
    from PySide6.QtWidgets import QMenu
    panel, files = LastMinutesButton(last, lambda: "P12 Korn / 7: *low*"), []
    assert panel.text() == "Remember my playing"
    last.saved.connect(files.extend)
    panel.click()
    assert last.on and panel.isChecked() and panel.text() == "Just play…"
    feed(last.memory, sound(40))
    panel._show()
    assert panel.text().startswith("Save 0:")
    menu = QMenu(panel)
    panel.fill(menu)
    texts = [a.text() for a in menu.actions() if not a.isSeparator()]
    assert texts[:2] == ["Cut and save…", "Save the last 0:30"] and texts[2].startswith("Save everything (0:")
    assert texts[3:] == ["Remember the last", "Open the folder", "Stop and forget"]
    menu.actions()[1].trigger()
    wait(lambda: files)
    assert files[0].name.endswith("P12 Korn 7 low.wav") and panel.text() == "Saved" and files[0].exists()
    with wave.open(str(files[0])) as f:
        assert f.getnframes() == 30 * RATE
    menu.actions()[-1].trigger()
    assert not last.on and not panel.isChecked() and last.memory.seconds == 0


def test_a_full_disk_is_said(last, tmp_path):
    (tmp_path / "music").write_text("a file where the folder should be")
    panel = LastMinutesButton(last)
    feed(last.memory, sound(1))
    last.save()
    wait(lambda: panel.text() == "Could not save")
    assert not last.saving and panel.toolTip()


def test_the_pitch_tracker_follows_the_instrument_while_somebody_listens(last, studio):              # noqa: F811
    last.switch(True)
    before = studio._tracker
    studio.set_instruments([Instrument("Eight", TUNINGS[8]["Drop E"], 24, False)], 0)
    assert studio._tracker is not before and studio._tracker.lowest < before.lowest
    during = studio._tracker
    studio.listen("page")
    assert studio._tracker is not during


def test_nothing_moves_when_the_button_changes_its_text(last):
    from conftest import themed_app
    from gp100mods.app.look import nav_icon
    themed_app()
    b = LastMinutesButton(last)
    b.setIcon(nav_icon("record"))
    for short in (False, True):
        b.short = None
        b.set_short(short)
        for seconds in (0, 5, 300):
            b._write(*(("Remember my playing", "") if not seconds else (f"Save {clock(seconds)}…", clock(seconds))))
            assert b.sizeHint().width() <= b.width() == b.minimumWidth(), b.text()


def test_the_sidebar_fits_the_smallest_window():
    from PySide6.QtWidgets import QWidget
    from conftest import themed_app
    themed_app()
    from gp100mods.app.main import FX_IN_MENU, MIN_SIZE, MainWindow
    w = MainWindow()
    w.resize(MIN_SIZE)
    w.show()
    for builder in (False, True):
        w.show_in_menu(FX_IN_MENU, builder)
        assert w.findChild(QWidget, "sidebar").minimumSizeHint().height() <= MIN_SIZE.height()
    w.close()
