"""The menu with its two sizes, the bar below every page, the Home page, and who has the pedal's connection."""
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, QThreadPool, Qt  # noqa: E402
from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from conftest import themed_app  # noqa: E402
from gp100mods import i18n, pedal  # noqa: E402
from gp100mods.app import beat_bar, home_page, main  # noqa: E402
from gp100mods.app.main import EDITOR_PAGE, FX_PAGE, HOME_PAGE, LEARN_PAGES, MIN_SIZE, PRACTICE_PAGE, TABS_PAGE, THEORY_PAGE, UPDATE_PAGE  # noqa: E402
from gp100mods.app.sidebar_motion import NavButton  # noqa: E402
from gp100mods.app.widgets import app_settings  # noqa: E402
from gp100mods.editor import protocol as P  # noqa: E402
from test_riff import SoundingPedal  # noqa: E402


@pytest.fixture
def w(monkeypatch, tmp_path):
    """The whole window with a pretended pedal."""
    app = themed_app()
    monkeypatch.setattr(main.valeton, "user_data_dir", lambda: tmp_path)
    app_settings().setValue("editor/usb_mode_asked", True)
    fake = SoundingPedal(["QUIET", "MIDDLE", "LOUD"])
    made = main.EditorPage
    monkeypatch.setattr(main, "EditorPage", lambda: made(connector=lambda: (P.Client(fake), lambda: None)))
    window = main.MainWindow(valeton_dir=tmp_path / "v")
    window.pedal = fake

    def wait(done, seconds=5):
        until = time.monotonic() + seconds
        while not done() and time.monotonic() < until:
            app.processEvents()
            time.sleep(.005)
        return done()
    window.until = wait
    window.show()
    yield window
    window.editor_page.shutdown()
    window.close()
    QThreadPool.globalInstance().waitForDone(10000)


def test_the_first_start_is_home_and_later_the_page_used_last(w):
    assert w.stack.currentIndex() == HOME_PAGE and w.nav_buttons[HOME_PAGE].isChecked()
    w.show_page(THEORY_PAGE)
    assert w.settings.value("page", type=int) == THEORY_PAGE and w.learn_btn.isChecked() and not w.learn_bar.isHidden()
    w.show_page(TABS_PAGE)
    assert w.learn_bar.isHidden()
    w.learn_btn.click()
    assert w.stack.currentIndex() == THEORY_PAGE                      # the one of its pages that was open last
    for page in LEARN_PAGES:
        w.nav_buttons[page].click()
        assert w.stack.currentIndex() == page and w.learn_btn.isChecked()


def test_home_every_time(monkeypatch, tmp_path):
    themed_app()
    app_settings().setValue("page", PRACTICE_PAGE)
    for always, page in ((False, PRACTICE_PAGE), (True, HOME_PAGE)):
        app_settings().setValue("page", PRACTICE_PAGE)
        app_settings().setValue("home/always", always)
        window = main.MainWindow(valeton_dir=tmp_path / "v")
        assert window.stack.currentIndex() == page
        window.close()
    QThreadPool.globalInstance().waitForDone(10000)


def test_the_pedal_stays_connected_on_every_page_but_firmware(w):
    e, volumes = w.editor_page, w.sound_bar.volumes
    assert w.until(lambda: e.connected_ok and volumes.master.isEnabled()) and e.tuner_btn.isEnabled()
    for page in (EDITOR_PAGE, TABS_PAGE, PRACTICE_PAGE, FX_PAGE, HOME_PAGE):
        w.show_page(page)
        w.until(lambda: False, .05)
        assert e.connected_ok and not e.beat.isHidden() and w.sound_bar.isVisible()
    w.show_page(UPDATE_PAGE)                                          # it opens the port itself
    assert w.until(lambda: not e.connected_ok) and not e.tuner_btn.isEnabled() and not volumes.master.isEnabled()
    w.show_page(HOME_PAGE)
    assert w.until(lambda: e.connected_ok)


def test_an_exercise_that_is_marked_gets_the_pedal(w):
    e = w.editor_page
    assert w.until(lambda: e.connected_ok)
    w.studio.ear.connector = lambda: (P.Client(w.pedal), lambda: None)
    said = []
    w.studio.ear.borrow(lambda side, shift: said.append(side))
    assert w.until(lambda: said and not e.connected_ok)
    w.studio.ear.release()
    assert w.until(lambda: e.connected_ok)                            # and the bar has it back


def test_the_metronome_goes_on_from_page_to_page(w, monkeypatch):
    beat = w.editor_page.beat
    monkeypatch.setattr(beat_bar.audio, "output_problem", lambda: ("", ""))

    class Player:
        def __init__(self, *_, **__):
            self.stopped = False
        start = add = lambda self, *_, **__: None

        def stop(self):
            self.stopped = True
    w.studio.player_class = Player
    assert w.until(lambda: w.editor_page.connected_ok)
    beat.play.click()
    player = beat.player
    for page in (EDITOR_PAGE, PRACTICE_PAGE, UPDATE_PAGE, HOME_PAGE):
        w.show_page(page)
        w.until(lambda: False, .1)
        assert beat.on and beat.player is player and not player.stopped
    w.studio.performs.emit()                                          # a song or an exercise has a beat of its own
    assert not beat.on and player.stopped


def test_drums_of_the_pedal_stop_when_the_app_lets_go(w):
    beat = w.editor_page.beat
    assert w.until(lambda: w.editor_page.connected_ok)
    beat.choose(20)
    assert w.until(lambda: w.pedal.drums["on"])
    w.show_page(PRACTICE_PAGE)
    assert not w.until(lambda: not w.pedal.drums["on"], .3) and beat.on
    w.show_page(UPDATE_PAGE)
    assert w.until(lambda: not w.pedal.drums["on"] and not w.editor_page.connected_ok) and not beat.on
    beat.choose(21)                                                   # and says why nothing plays now
    assert not beat.on and not beat.play.isChecked() and "connect it first" in w.sound_bar.note.text() and w.sound_bar.note.isVisible()


def test_ctrl_b_is_the_menus_on_every_page(w):
    w.activateWindow()
    assert w.until(w.isActiveWindow)
    for page in (HOME_PAGE, EDITOR_PAGE):
        w.show_page(page)
        before = w.collapsed
        QTest.keyClick(w, Qt.Key_B, Qt.ControlModifier)
        assert w.collapsed != before and w.settings.value("sidebar/collapsed", type=bool) == w.collapsed


def test_short_names_fit_below_the_icons():
    themed_app()
    russian = i18n.load("ru")
    for name in ("Home", "Effects", "Tabs", "Learn", "Builder", "Pedal", "Firmware", "Settings"):
        for text in (name, russian.get(name, name)):
            width = main.SIDEBAR_NARROW - 12 - 4
            assert QFontMetrics(NavButton(text).short_font(width)).horizontalAdvance(text) <= width, text


def test_names_below_the_icons_have_one_size():
    themed_app()
    buttons = [NavButton(t) for t in ("Tabs", "A much longer name")]
    alone = buttons[0].short_font(80).pixelSize()
    for b in buttons:
        b.beside = buttons
    assert buttons[0].short_font(80).pixelSize() == buttons[1].short_font(80).pixelSize() < alone


@pytest.mark.parametrize("collapsed", [False, True])
def test_the_bar_and_the_menu_fit_the_smallest_window(w, collapsed):
    w.resize(MIN_SIZE)
    w.set_collapsed(collapsed)
    assert w.until(lambda: w.editor_page.connected_ok)
    w.show_page(EDITOR_PAGE)
    w.until(lambda: False, .1)
    bar = w.sound_bar
    assert bar.width() == w.width() and bar.row.minimumSize().width() + 32 <= bar.width()
    assert bar.sound_btn.mapTo(bar, bar.sound_btn.rect().topRight()).x() < bar.width()
    seen = [b for b in w.side_buttons if b.isVisible()]
    assert len(seen) == 8 and all(b.height() >= b.minimumSizeHint().height() for b in seen)
    bottoms = [b.mapTo(w, QPoint(0, b.height())).y() for b in seen]
    assert bottoms == sorted(bottoms) and bottoms[-1] <= bar.y()
    e = w.editor_page
    for b in (e.captures_btn, e.cabs_btn, e.output_btn, e.undo_btn, e.redo_btn, e.compare_btn, e.discard_btn, e.save_as_btn, e.save_btn):
        assert b.width() >= b.sizeHint().width(), b.text()


def test_the_bar_gets_its_words_back_in_a_wide_window(w):
    bar = w.sound_bar
    w.resize(MIN_SIZE)
    w.until(lambda: False, .05)
    for name in ("a very long name of an output " * 3, "Pedal"):
        bar.sound_btn.say("Listening: " + name, name, True, "")
        assert bar.row.minimumSize().width() + 32 <= bar.width()
    for width in (1500, 1100, 1480, 1040, 1500):                      # every size measures the sizes of now, not those from before
        w.resize(width, 820)
        w.until(lambda: False, .03)
        assert bar.row.minimumSize().width() + 32 <= width
    assert bar.level == 0 and bar.remember.text() == "Remember my playing" and bar.sound_btn.text() == "Listening: Pedal"


def test_the_tuner_and_the_looper_keep_a_name_in_the_narrow_bar(w):
    w.resize(MIN_SIZE)
    w.until(lambda: False, .05)
    e = w.editor_page
    for b, name in ((e.tuner_btn, "Tuner"), (e.looper_btn, "Looper")):
        assert b.accessibleName() == name and (b.text() == name or not b.icon().isNull())
    w.resize(1600, 820)
    w.until(lambda: False, .05)
    assert (e.tuner_btn.text(), e.looper_btn.text()) == ("Tuner", "Looper") and e.tuner_btn.icon().isNull()


def test_the_bar_fits_in_russian_too(request):
    from gp100mods import i18n
    i18n.use("ru")
    try:
        w = request.getfixturevalue("w")
        w.resize(MIN_SIZE)
        w.until(lambda: False, .1)
        bar, tuner = w.sound_bar, w.editor_page.tuner_btn
        assert bar.row.minimumSize().width() + 32 <= bar.width() == MIN_SIZE.width()
        assert tuner.text() or not tuner.icon().isNull() and tuner.accessibleName() == "Тюнер"
        w.resize(1600, 820)
        w.until(lambda: False, .05)
        assert tuner.text() == "Тюнер" and tuner.icon().isNull()
    finally:
        i18n.use("en")


def test_the_list_of_rhythms_opens_above_the_bar(w):
    panel = w.sound_bar.beat_panel
    w.editor_page.beat.name.click()
    assert panel.isVisible() and panel.y() >= 0 and panel.geometry().bottom() <= w.sound_bar.y() + 8
    assert panel.isAncestorOf(w.editor_page.beat.follow)
    w.show_page(TABS_PAGE)
    assert not panel.isVisible()


# ---- the Home page
def test_home_shows_what_was_there_last(w):
    home = w.made[HOME_PAGE]
    assert w.until(lambda: not home.preset.isHidden())
    assert home.preset.title.text() == "QUIET" and home.preset.text.text() == "Preset 01"
    assert home.practised.isHidden() and home.effect.isHidden()
    w.studio.history += [{"kind": "exercise", "id": "pent1", "title": "Minor pentatonic, box 1", "overall": .82, "when": 1.0},
                         {"kind": "exercise", "id": "pent1", "title": "Minor pentatonic, box 1", "overall": .4, "when": 2.0},
                         {"kind": "exercise", "id": "gone", "title": "An exercise of another version", "overall": .9, "when": 3.0}]
    home._show_last()
    assert home.practised.title.text() == "Minor pentatonic, box 1" and "best 82" in home.practised.text.text()
    home.practised.clicked.emit()
    assert w.stack.currentIndex() == PRACTICE_PAGE
    home.preset.clicked.emit()
    assert w.stack.currentIndex() == EDITOR_PAGE
    for choice, page in zip(home.choices, (EDITOR_PAGE, TABS_PAGE, w.learn_page, FX_PAGE)):
        choice.clicked.emit()
        assert w.stack.currentIndex() == page


def test_home_offers_the_firmware_to_a_pedal_without_it(w, tmp_path):
    home = w.made[HOME_PAGE]
    assert w.until(lambda: home.state.text() == "Connected") and home.install.isHidden() and home.backup_btn.isEnabled()
    w.editor_page.connector = None
    w.editor_page.want_connection(main.SOUND_BAR, False)
    w.editor_page.want_connection(main.SOUND_BAR, False)
    assert w.until(lambda: not w.editor_page.connected_ok)
    home.look = lambda: pedal.STOCK
    home._saw(pedal.STOCK)
    assert not home.install.isHidden() and "Valeton" in home.state.text() and not home.backup_btn.isEnabled()
    home._saw(pedal.NONE)
    assert home.install.isHidden()                                    # OpenGP100 was seen on this computer: it is only unplugged
    app_settings().remove(home_page.SEEN)
    home._saw(pedal.NONE)
    assert not home.install.isHidden()
    home.install_btn.click()
    assert w.stack.currentIndex() == 0                                # first a file has to be made
    (tmp_path / "made.bin").write_bytes(b"x")
    w.settings.setValue("last_package", str(tmp_path / "made.bin"))
    assert w.install_page() == UPDATE_PAGE


@pytest.mark.parametrize("size", [(1280, 820), None])
def test_the_sound_panel_lies_above_its_button_with_every_volume(w, size):
    bar, panel, beat = w.sound_bar, w.sound_bar.volumes, w.editor_page.beat
    w.resize(*size) if size else w.resize(MIN_SIZE)
    beat.name.click()
    bar.sound_btn.click()
    assert panel.isVisible() and not w.sound_bar.beat_panel.isVisible()                     # no room for both
    corner = panel.geometry().bottomRight()
    assert panel.y() >= 0 and panel.x() >= 0 and corner.y() <= bar.y() + 8 and corner.x() <= w.width()
    assert panel.isAncestorOf(beat.volume) and panel.isAncestorOf(panel.master)
    assert w.until(lambda: panel.master.isEnabled() and panel.outputs_btn.isEnabled())
    beat.name.click()
    assert not panel.isVisible() and w.sound_bar.beat_panel.isVisible()
    bar.sound_btn.click()
    w.show_page(TABS_PAGE)
    assert not panel.isVisible() and bar.sound_btn.isVisible()


def test_the_metronome_and_the_drums_have_a_volume_each(w):
    beat = w.editor_page.beat
    beat.volume.setValue(33)
    assert beat.volumes[True] == 33
    beat.source = 20
    beat._show()
    assert beat.volume.value() == beat.volumes[False] != 33
    beat.volume.setValue(12)
    assert beat.volumes == {True: 33, False: 12}


def test_lists_and_menus_have_the_same_letters_as_the_rest():
    """Windows has a font of its own for them, which it fits to whole pixels: tall and narrow beside the others."""
    from PySide6.QtWidgets import QLabel, QListWidget, QMenu
    themed_app()
    kinds = {(x.font().family(), x.font().hintingPreference()) for x in (QLabel(), QListWidget(), QMenu())}
    assert len(kinds) == 1


def test_every_page_can_be_made(w):
    """The app makes them all at its start: an error in one of them and it does not start at all."""
    for page in range(main.FRETBOARD_PAGE, main.PAGE_COUNT):
        w.show_page(page)
        assert w.stack.currentIndex() == page
    assert set(w.made) >= set(range(main.FRETBOARD_PAGE, main.PAGE_COUNT))
