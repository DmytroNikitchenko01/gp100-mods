"""Choosing and mixing the drum kit for the firmware."""
import struct
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402
from gp100mods import drum_mix, drums  # noqa: E402
from gp100mods.app.drum_kit_page import DrumKitPage, DrumKitRow  # noqa: E402
from gp100mods.editor.protocol import STYLES  # noqa: E402
from gp100mods.music import beats  # noqa: E402

KICK, SNARE = 1, 5


@pytest.fixture(scope="module", autouse=True)
def app():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def section0():
    """Patterns with one kick on the beat, and the longest possible sounds where Valeton's are."""
    data = bytearray(beats.OFFSET + beats.SIZE)
    head = 4 * 101
    struct.pack_into("<101I", data, beats.OFFSET, 100, *[head] * 100)
    struct.pack_into("<3H", data, beats.OFFSET + head, 0x8000 | KICK << 8 | 100, 120, 0xFFFF)
    lengths = [9000, 20000, 14000, 8000, 18000, 24000, 17000, 21000, 32000, 75000, 17000, 24000, 19000]
    bank = drums.pack_samples([np.full(n, 1000, "<i2").tobytes() for n in lengths])
    data[drum_mix.OFFSET:drum_mix.OFFSET + len(bank)] = bank
    return bytes(data)


class Studio:
    def __init__(self):
        self.players, self.played = [], []

    def output(self):
        return None

    def play(self, sound, gain=None):
        self.played.append(sound)
        self.gain = gain

    def stop_playing(self):
        pass

    def player_class(self, failed, to=None):
        class Player:
            def __init__(self):
                self.sound, self.more, self.stopped, self.failed = [], None, False, failed

            def start(self):
                pass

            def add(self, sound, starts=None, done=None):
                self.sound.append(sound)
                self.more = done

            def stop(self):
                self.stopped = True
        self.players.append(Player())
        return self.players[-1]


@pytest.fixture
def settings(tmp_path):
    return QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)


@pytest.fixture
def page(section0, settings):
    p = DrumKitPage(Studio(), DrumKitRow(settings, lambda: SimpleNamespace(section0=section0)))
    p.resize(1000, 700)
    p.show()
    yield p
    p.close()


def card(page, id_):
    return next(b for b in page.kit_group.buttons() if b.id == id_)


def test_the_rhythm_goes_on_with_another_kit_and_ends_with_the_page(page):
    page.play.click()
    player, groove = page.studio.players[0], page.groove
    assert np.abs(player.sound[0]).max() > .01
    card(page, "tr808").click()
    assert page.groove is groove and np.array_equal(groove.sounds[KICK] * 32768, drum_mix._ready("tr808")[KICK])
    page.tempo.setValue(90)
    page.genre_buttons["Jazz"].click()
    assert STYLES[page.style_][0] == "Jazz" and page.groove.bpm == 90 and not player.stopped
    page.hear(SNARE)
    player.more()
    assert not page.extra and len(player.sound) == 2 and not page.studio.played
    page.hide()
    assert player.stopped and page.player is None
    player.more()
    assert len(player.sound) == 2                             # nothing more is sent, not even silence


def test_a_change_makes_a_kit_of_ones_own_and_keeps_the_ready_one(page, settings, section0):
    card(page, "drs").click()
    row = page.rows[SNARE]
    row.source.setCurrentIndex(row.source.findData(drums.VALETON))
    row.source.activated.emit(row.source.currentIndex())
    own = page.kits.id
    assert own.startswith(drum_mix.MINE) and card(page, own).isChecked() and len(page.studio.played) == 1
    page.rows[KICK].level.setValue(50)
    page.rows[0].mute.click()
    assert page.kits.id == own and len(page.kits.own) == 1    # further changes stay in it
    again = DrumKitRow(settings, lambda: SimpleNamespace(section0=section0))
    assert again.kits.mix() == drum_mix.Mix("drs", "My kit 1", {SNARE: drums.VALETON}, {KICK: 50}, [0])
    out = drum_mix._unpack(again.build().samples)
    assert not out[0].any() and np.array_equal(out[SNARE], drum_mix._valetons(section0)[SNARE])
    assert np.abs(out[KICK] - drum_mix._ready("drs")[KICK] / 2).max() <= 1
    card(page, "drs").click()
    assert page.rows[KICK].level.value() == 100 and page.rows[SNARE].source.currentData() == "drs"


def test_the_smallest_window_needs_no_scrolling_sideways(page):
    page.resize(840, 500)
    QApplication.processEvents()
    QApplication.processEvents()
    assert page.area.horizontalScrollBar().maximum() == 0


def test_delete_goes_back_to_the_kit_it_came_from(page, monkeypatch):
    card(page, "rusty").click()
    page.new.click()
    assert not page.delete.isHidden()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    page.delete.click()
    assert page.kits.id == "rusty" and not page.kits.own and page.delete.isHidden()


def test_one_volume_for_the_rhythm_and_a_single_sound(page):
    page.volume.setValue(100)
    page.play.click()
    assert page.studio.players[0].gain == 1
    page.volume.setValue(50)
    assert page.studio.players[0].gain == .25
    page.play.click()
    page.hear(SNARE)
    assert page.studio.gain == .25
    page.volume.setValue(100)


def test_a_broken_output_is_told(page):
    page.play.click()
    page.studio.players[0].failed("no sound")
    assert page.player is None and page.note.text() == "no sound"


def test_the_longest_sounds_of_all_kits_still_fit(section0):
    """Only the crash, which no rhythm plays, gets shorter."""
    kits = [k.id for k in drums.KITS if k.id != drums.VALETON]
    longest = {s: max([drums.VALETON] + kits, key=lambda k: len(drum_mix.sound(drum_mix.Mix(k), s, section0))) for s in range(drums.SLOTS)}
    mix = drum_mix.Mix(sources=longest)
    kit, out = drum_mix.build(mix, section0), drum_mix.sounds(mix, section0)
    assert kit.sample_bytes <= drums.SAMPLE_BANK_SIZE
    for s in range(drums.SLOTS):
        assert (len(out[s]) < len(drum_mix.sound(mix, s, section0))) == (s == drum_mix.CRASH)


def test_the_row_and_the_settings(settings):
    loaded = []
    row = DrumKitRow(settings, lambda: loaded[0] if loaded else None)
    assert row.id == "crocell" and not row.button.isEnabled()
    loaded.append(object())
    row.refresh()
    assert row.button.isEnabled()
    settings.setValue("options/drum_kit", "a kit of the future")
    settings.setValue("options/my_drum_kits", '{"my/1": {"base": "gone", "name": "x"}, "my/2": 5, "my/3": {"base": "drs", "name": "ok", "levels": {"1": 999, "99": 3}}}')
    row = DrumKitRow(settings, lambda: None)
    assert row.id == "crocell" and row.kits.own == {"my/3": drum_mix.Mix("drs", "ok", {}, {1: 200}, [])}
    settings.setValue("options/my_drum_kits", "broken")
    assert DrumKitRow(settings, lambda: None).kits.own == {}


def test_the_old_switch_turned_off_means_valetons_sounds(settings):
    settings.setValue("options/new_drums", False)
    row = DrumKitRow(settings, lambda: None)
    assert row.id == drums.VALETON and row.build() is None


def test_the_bar_below_plays_the_chosen_kit(section0):
    from gp100mods.app.main import MainWindow
    w = MainWindow()
    try:
        w.valeton_parts, w.studio.player_class = SimpleNamespace(section0=section0), Studio().player_class
        beat = w.editor_page.beat
        w.og.drum_kit.choose("tr808")
        beat.source = 12
        beat._make()                                          # the computer plays
        groove = beat.sounds
        assert np.array_equal(groove.sounds[KICK] * 32768, drum_mix._ready("tr808")[KICK])
        w.og.drum_kit.choose("synth")
        assert beat.sounds is groove and np.array_equal(groove.sounds[KICK] * 32768, drum_mix._ready("synth")[KICK])
    finally:
        w.og.drum_kit.choose("crocell")
        w.close()


def test_the_update_page_tells_when_the_file_has_another_kit(tmp_path, monkeypatch):
    from gp100mods import update_file
    from gp100mods.app.main import UPDATE_PAGE, MainWindow
    w = MainWindow()
    try:
        og, page, dst = w.og, w.update_page, str(tmp_path / "made.bin")
        monkeypatch.setattr(og, "save_dialog", lambda _: dst)
        monkeypatch.setattr(og, "build_bytes", lambda: b"x")
        monkeypatch.setattr(og, "done_message", lambda _: None)
        monkeypatch.setattr(update_file, "inspect", lambda _: SimpleNamespace(ok=True, supports_animation=True, version="1"))
        og.drum_kit.choose("drs")
        og.generate_file()
        w.show_page(UPDATE_PAGE)
        assert page.package.text() == dst and page.kit_note.isHidden()
        og.drum_kit.choose("tr808")
        w.show_page(0)
        w.show()
        w.show_page(UPDATE_PAGE)
        assert not page.kit_note.isHidden() and "DRSKit" in page.kit_note.text() and "TR-808" in page.kit_note.text()
        page.package.setText(str(tmp_path / "another.bin"))   # nothing is known about that one
        assert page.kit_note.isHidden()
        page.package.setText(dst)
        og.drum_kit.choose("drs")
        page._show_kit()
        assert page.kit_note.isHidden()
        kits = og.drum_kit.kits
        kits.copy("Mine")
        og.generate_file()
        kits.mix().levels[1] = 50                             # the same kit, changed afterwards
        page._show_kit()
        assert "changed" in page.kit_note.text() and not page.kit_note.isHidden()
        kits.delete()
    finally:
        w.og.drum_kit.choose("crocell")
        for key in ("last_package", "last_package_kit"):
            w.settings.remove(key)
        w.close()
