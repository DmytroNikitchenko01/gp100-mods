import os
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PIL import Image                     # noqa: E402
from PySide6.QtCore import QEventLoop, QThreadPool, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

from conftest import themed_app  # noqa: E402
from gp100mods import bundle, frmw, update_file as U, valeton  # noqa: E402
from gp100mods.app import main as app_main  # noqa: E402
from gp100mods.app.main import MainWindow  # noqa: E402
from gp100mods.stock import about_text, boot_gif, master_volume, wah_in_mod  # noqa: E402

V21_FILE = os.environ.get("GP100_V21_FILE")


@pytest.fixture(scope="module")
def qapp():
    return themed_app()


def wait(ms):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()


def wait_for(cond, ms=8000):
    loop = QEventLoop(); t = QTimer(); t.setInterval(50)
    t.timeout.connect(lambda: loop.quit() if cond() else None); QTimer.singleShot(ms, loop.quit); t.start(); loop.exec(); t.stop()
    return cond()


def default_ready(window):
    return wait_for(lambda: window.og.media.default_result is not None and window.stock.media.default_result is not None)


@pytest.fixture
def warnings(monkeypatch):
    seen = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: seen.append(a[2])))
    return seen


@pytest.fixture
def dialogs(monkeypatch, warnings):
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: 0))
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *a, **k: (_ for _ in ()).throw(AssertionError(a[2]))))


@pytest.fixture
def window(qapp, tmp_path, update_file, official, dialogs):
    fw = bundle.add_firmware(update_file, label="Test", version="1", directory=tmp_path / "b")
    w = MainWindow(firmwares=[fw], valeton_dir=tmp_path / "vcache", profile=official[1])
    w.settings.clear()
    w.official_path = official[0]
    w.show_page(0)
    yield w
    w.close()


def save_to(monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(path), "")))


def make_gif(path, frames=3):
    ims = [Image.new("RGB", (64, 48), (i * 60, 0, 200)) for i in range(frames)]
    ims[0].save(path, save_all=True, append_images=ims[1:], duration=60, loop=0)


def test_nothing_is_cut_off_at_the_smallest_window_size(window):
    from PySide6.QtWidgets import QScrollArea
    window.resize(window.minimumSize())
    window.show()                                         # a window that was never shown has not laid out its pages
    for index in (0, 2):                                  # the two pages that scroll up and down, never sideways
        window.show_page(index)
        for mode in ("default", "custom"):
            window.og.media.set_mode(mode)
            wait(100)
            area = window.stack.currentWidget().findChild(QScrollArea)
            assert area.widget().minimumSizeHint().width() <= area.viewport().width(), (index, mode)
    assert window.width() == window.minimumWidth()


def test_default_animation_is_shown_in_the_app(window):
    assert default_ready(window)
    og = window.og
    assert og.media.mode == "default" and og.media.animation is not None and len(og.media.animation.frames) > 10
    assert og.screen.movie is not None                      # the dog boot is playing in the preview
    assert window.stock.media.gif and window.stock.screen.movie is not None
    assert "frames" in og.panel.info.text()


def test_generate_locked_until_official_file_is_given(window, tmp_path, warnings):
    default_ready(window)
    assert not window.og.generate.isEnabled() and not window.stock.generate.isEnabled()      # first run
    assert not window.banner.isHidden()
    wrong = tmp_path / "wrong.bin"; wrong.write_bytes(window.official_path.read_bytes()[:-10])
    window.set_valeton(str(wrong))
    assert warnings and "not the official" in warnings[0] and not window.og.generate.isEnabled()
    window.set_valeton(str(window.official_path))
    assert window.og.generate.isEnabled() and window.valeton_parts is not None and window.banner.isHidden()


def test_official_file_is_remembered(window, tmp_path, official):
    window.set_valeton(str(window.official_path))
    again = MainWindow(firmwares=window.firmwares, valeton_dir=tmp_path / "vcache", profile=official[1])
    assert again.valeton_parts is not None
    assert wait_for(lambda: again.og.media.default_result is not None) and again.og.generate.isEnabled()
    again.close()


def test_stock_mods_page_is_hidden(window):
    assert window.nav_buttons[1].isHidden()
    window.show_page(2)
    window.show_page(1)                                     # e.g. the page an older version remembered
    assert window.stack.currentWidget() is window.og and window.nav_buttons[0].isChecked()


def test_one_click_uses_the_default_animation(window, tmp_path, monkeypatch):
    default_ready(window)
    window.set_valeton(str(window.official_path))
    assert window.og.generate.isEnabled() and window.og.current_firmware() is not None
    out = tmp_path / "default.bin"; save_to(monkeypatch, out)
    window.og.generate_file()
    info = U.inspect(out)
    assert info.ok and info.has_custom_animation and info.frames == len(window.og.media.animation.frames)


def test_original_logo_option(window, tmp_path, monkeypatch):
    default_ready(window)
    window.set_valeton(str(window.official_path))
    window.og.media.set_mode("original")
    assert window.og.generate.isEnabled() and window.og.media.animation is None
    out = tmp_path / "plain.bin"; save_to(monkeypatch, out)
    window.og.generate_file()
    assert U.inspect(out).ok and not U.inspect(out).has_custom_animation


def test_with_animation(window, tmp_path, monkeypatch):
    gif = tmp_path / "a.gif"; make_gif(gif)
    window.set_valeton(str(window.official_path))
    window.og.media.set_media(str(gif))
    assert not window.og.generate.isEnabled()              # still converting -> not clickable
    wait(1500)
    assert window.og.generate.isEnabled() and window.og.media.animation is not None
    out = tmp_path / "anim.bin"; save_to(monkeypatch, out)
    window.og.generate_file()
    info = U.inspect(out)
    assert info.has_custom_animation and info.frames == 3
    window.og.media.set_mode("default")                     # back to the default animation
    assert window.og.generate.isEnabled() and len(window.og.media.animation.frames) > 10


def test_bad_media_blocks_generate(window, tmp_path):
    window.set_valeton(str(window.official_path))
    bad = tmp_path / "x.gif"; bad.write_bytes(b"not an image")
    window.og.media.set_media(str(bad)); wait(1000)
    assert not window.og.generate.isEnabled()               # a file that cannot be converted blocks Generate
    window.og.media.set_mode("default")
    assert window.og.generate.isEnabled()                   # the failed file no longer blocks the default


def test_empty_app_cannot_generate(qapp):
    w = MainWindow(firmwares=[])
    wait(500)
    assert not w.og.generate.isEnabled()
    w.close()


# ---- original firmware + mods: needs the real official file (the patches only work on exactly that file) ----
needs_official = pytest.mark.skipif(not (V21_FILE and os.path.isfile(V21_FILE or "")), reason="GP100_V21_FILE not set")


@pytest.fixture
def real_window(qapp, tmp_path, dialogs, monkeypatch):
    monkeypatch.setattr(app_main, "SHOW_STOCK_MODS", True)  # hidden in the app, but the code is kept working
    w = MainWindow(firmwares=[], valeton_dir=tmp_path / "vreal")
    w.settings.clear()
    w.set_valeton(V21_FILE)
    w.show_page(1)
    default_ready(w)
    yield w
    w.close()


@needs_official
def test_stock_mode_all_mods_and_animation(real_window, tmp_path, monkeypatch):
    w, st = real_window, real_window.stock
    assert st.generate.isEnabled()
    gif = tmp_path / "a.gif"; make_gif(gif, 5)
    st.wah.setChecked(True); st.volume.setChecked(True); st.about.setChecked(True)
    st.lines[0].setText("Hello"); st.lines[1].setText("World"); st.lines[2].setText("Test")
    st.media.set_media(str(gif)); wait_for(lambda: st.media.result is not None, 8000)
    assert st.generate.isEnabled() and st.media.gif
    out = tmp_path / "mod.bin"; save_to(monkeypatch, out)
    st.generate_file()
    expect = master_volume.apply(about_text.apply(boot_gif.install(wah_in_mod.apply(w.valeton_parts.file), st.media.gif),
                                                  "Hello", "World", "Test"))
    assert out.read_bytes() == expect and frmw.parse(out.read_bytes())["ok"]


@needs_official
def test_stock_mode_defaults_install_the_dogboot(real_window, tmp_path, monkeypatch):
    """No box ticked, nothing chosen: the output is the official file plus the bundled dog boot - byte for byte what was flashed."""
    from gp100mods.defaults import dogboot_bytes
    out = tmp_path / "default.bin"; save_to(monkeypatch, out)
    real_window.stock.generate_file()
    assert out.read_bytes() == boot_gif.install(real_window.valeton_parts.file, dogboot_bytes())


@needs_official
def test_stock_mode_original_logo_and_nothing_else_equals_official(real_window, tmp_path, monkeypatch):
    real_window.stock.media.set_mode("original")
    out = tmp_path / "same.bin"; save_to(monkeypatch, out)
    real_window.stock.generate_file()
    assert out.read_bytes() == real_window.valeton_parts.file


@needs_official
def test_stock_mode_rejects_bad_about_text(real_window, tmp_path, monkeypatch):
    st = real_window.stock
    st.about.setChecked(True)
    st.lines[0].setMaxLength(100); st.lines[0].setText("x" * 40)          # bypass the input limit
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(tmp_path / "o.bin"), "")))
    with pytest.raises(AssertionError, match="do not fit"):               # surfaced through the error dialog
        st.generate_file()
    assert not (tmp_path / "o.bin").exists()


def test_dropdown_pick_is_handled_after_the_popup_closes(window):
    """A user's pick (the `activated` signal) must not re-lay-out the page synchronously - that left the popup stuck open."""
    default_ready(window)
    m = window.og.media
    m.mode_box.setCurrentIndex(m.mode_box.findData("original"))
    m.mode_box.activated.emit(m.mode_box.currentIndex())
    assert m.mode == "default"                              # not applied yet: the popup is still closing
    wait(100)
    assert m.mode == "original" and not m.custom.isVisible()
    m.set_mode("custom")                                    # programmatic changes are immediate
    assert m.mode == "custom"


def test_presets_are_converted_and_installed(window, tmp_path, monkeypatch):
    default_ready(window)
    window.set_valeton(str(window.official_path))
    og = window.og
    assert not og.presets_card.isHidden()                                  # the bundled firmware can carry presets
    from test_presets import make_prst
    assert og.add_preset_files([str(make_prst(tmp_path / 'two.prst', 2))]) == "" and len(og.presets) == 2
    out = tmp_path / "p.bin"; save_to(monkeypatch, out)
    og.generate_file()
    assert U.inspect(out).presets == 2
    og.clear_presets()
    out2 = tmp_path / "q.bin"; save_to(monkeypatch, out2)
    og.generate_file()
    assert U.inspect(out2).presets == 0


def test_a_bad_preset_file_is_reported_not_added(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    bad = tmp_path / "bad.prst"; bad.write_text("not xml")
    assert "not a readable preset file" in window.og.add_preset_files([str(bad)]) and window.og.presets == []


def test_firmware_without_preset_support_hides_the_presets_card(qapp, tmp_path, update_file, official, dialogs):
    from gp100mods import features
    data = bytearray(update_file.read_bytes())
    old_sec0 = U.section0_of(bytes(data))
    legacy = bytearray(old_sec0).replace(b"GP100-FACTORY-PRESETS-1", b"XXXXXXXXXXXXXXXXXXXXXXX"); legacy[features.REL:features.REL + features.BLOCK_BYTES] = b"\xff" * features.BLOCK_BYTES
    d = tmp_path / "b"; d.mkdir()
    import hashlib, json
    (d / "legacy.sec0").write_bytes(bytes(legacy))
    (d / "manifest.json").write_text(json.dumps({"firmwares": [{"id": "legacy-1", "label": "Legacy", "version": "1",
        "file": "legacy.sec0", "sha256": hashlib.sha256(bytes(legacy)).hexdigest(), "features": []}]}))
    w = MainWindow(firmwares=bundle.load_manifest(d), valeton_dir=tmp_path / "v", profile=official[1])
    w.settings.clear()
    assert w.og.presets_card.isHidden() and w.og.options_card.isHidden()
    w.close()


@needs_official
def test_opengp100_fine_master_checkbox_sets_the_flag(qapp, tmp_path, dialogs, monkeypatch):
    """With the real bundled OpenGP100 build and the real official file: the box is shown, on by default, and writes flag bit 1."""
    from gp100mods import features, update_file as U
    w = MainWindow(firmwares=bundle.load_manifest(), valeton_dir=tmp_path / "vreal")
    w.settings.clear()
    w.set_valeton(V21_FILE)
    w.show_page(0)
    default_ready(w)
    page = w.og
    assert page.fine_master.isVisibleTo(page) and page.fine_master.isChecked()
    for checked in (True, False):
        page.fine_master.setChecked(checked)
        out = tmp_path / f"fm{checked}.bin"; save_to(monkeypatch, out)
        page.generate_file()
        flags = features.read(U.section0_of(out.read_bytes()))
        assert flags is not None and bool(flags & features.FINE_MASTER_VOLUME) == checked
    w.close()


def test_screen_theme_is_kept_and_shows_its_screens(qapp, tmp_path, monkeypatch):
    from gp100mods import features, screen_themes
    monkeypatch.setattr(features, "supports_screen_theme", lambda section0: True)      # the bundled build may be older than the themes
    w = MainWindow(firmwares=bundle.load_manifest(), valeton_dir=tmp_path / "v")
    w.settings.clear()
    card = w.og.theme_card
    card.set_theme(screen_themes.DEFAULT)
    assert card.isVisibleTo(w.og) and list(card.buttons) == [t.id for t in screen_themes.THEMES]
    assert all(not b.icon().isNull() for b in card.buttons.values())
    before = card.screens[0].pixmap().toImage()
    w.resize(w.minimumSize())
    w.show_page(0)
    w.show()
    qapp.processEvents()
    # nothing of it is cut off in the smallest window (other cards may need more room: the offscreen fonts of Windows are wide)
    assert card.minimumSizeHint().width() <= card.parentWidget().parentWidget().width()
    card.buttons["ocean"].click()
    assert card.theme() == "ocean" and sum(b.isChecked() for b in card.buttons.values()) == 1
    assert all(not s.pixmap().isNull() for s in card.screens) and card.screens[0].pixmap().toImage() != before
    w.close()
    again = MainWindow(firmwares=bundle.load_manifest(), valeton_dir=tmp_path / "v")
    assert again.og.theme_card.theme() == "ocean"
    again.settings.setValue("options/screen_theme", "from a newer app")
    again.close()
    third = MainWindow(firmwares=bundle.load_manifest(), valeton_dir=tmp_path / "v")
    assert third.og.theme_card.theme() == screen_themes.DEFAULT
    third.settings.clear()
    third.close()


@needs_official
def test_screen_theme_is_written_into_the_update_file(qapp, tmp_path, dialogs, monkeypatch):
    """The chosen colors are in the file; the usual look leaves the block empty; the switches are not touched by it."""
    from gp100mods import features, screen_themes, update_file as U
    monkeypatch.setattr(features, "supports_screen_theme", lambda section0: True)      # the bundled build may be older than the themes
    w = MainWindow(firmwares=bundle.load_manifest(), valeton_dir=tmp_path / "vreal")
    w.settings.clear()
    w.set_valeton(V21_FILE)
    w.show_page(0)
    default_ready(w)
    flags = set()
    for theme in ("violet", screen_themes.DEFAULT):
        w.og.theme_card.set_theme(theme)
        out = tmp_path / f"{theme}.bin"
        save_to(monkeypatch, out)
        w.og.generate_file()
        sec0 = U.section0_of(out.read_bytes())
        assert (screen_themes.read_block(features.read_theme(sec0)) or screen_themes.DEFAULT) == theme
        flags.add(features.read(sec0))
    assert len(flags) == 1
    w.settings.clear()
    w.close()


@needs_official
def test_opengp100_live_preview_checkbox_sets_the_flag(qapp, tmp_path, dialogs, monkeypatch):
    """The preview is on by default (flag clear); unticking the box sets flag bit 2 (NO_LIVE_PREVIEW) and leaves the other flags alone."""
    from gp100mods import features, update_file as U
    w = MainWindow(firmwares=bundle.load_manifest(), valeton_dir=tmp_path / "vreal")
    w.settings.clear()
    w.set_valeton(V21_FILE)
    w.show_page(0)
    default_ready(w)
    page = w.og
    assert page.live_preview.isVisibleTo(page) and page.live_preview.isChecked()
    for checked in (True, False):
        page.live_preview.setChecked(checked)
        out = tmp_path / f"lp{checked}.bin"; save_to(monkeypatch, out)
        page.generate_file()
        flags = features.read(U.section0_of(out.read_bytes()))
        assert flags is not None and bool(flags & features.NO_LIVE_PREVIEW) == (not checked)
        assert flags & features.FINE_MASTER_VOLUME          # the fine-MASTER box (default on) is unaffected
    w.close()


@needs_official
def test_opengp100_left_hold_tap_tempo_checkbox_sets_the_flag(qapp, tmp_path, dialogs, monkeypatch):
    """On by default (hold starts tap tempo, like stock); ticking the box sets flag bit 3. The box only shows for builds that have the switch
    (the marker is faked here so the test does not depend on the bundled build)."""
    from gp100mods import features, update_file as U
    monkeypatch.setattr(features, "supports_left_hold_tap_tempo", lambda sec0: True)
    w = MainWindow(firmwares=bundle.load_manifest(), valeton_dir=tmp_path / "vreal")
    w.settings.clear()
    w.set_valeton(V21_FILE)
    w.show_page(0)
    default_ready(w)
    page = w.og
    assert page.left_hold_tap.isVisibleTo(page) and page.left_hold_tap.isChecked()
    for checked in (False, True):
        page.left_hold_tap.setChecked(checked)
        out = tmp_path / f"lh{checked}.bin"; save_to(monkeypatch, out)
        page.generate_file()
        flags = features.read(U.section0_of(out.read_bytes()))
        assert flags is not None and bool(flags & features.LEFT_HOLD_TAP_TEMPO) == checked
        assert flags & features.FINE_MASTER_VOLUME
    w.close()


@needs_official
def test_opengp100_looper_switches_set_their_flags(qapp, tmp_path, dialogs, monkeypatch):
    """The Looper and the drums are there unless switched off; the loud count-in is off unless switched on."""
    from gp100mods import features, update_file as U
    monkeypatch.setattr(features, "supports_loud_count_in", lambda sec0: True)
    monkeypatch.setattr(features, "supports_leaving_out", lambda sec0: True)
    w = MainWindow(firmwares=bundle.load_manifest(), valeton_dir=tmp_path / "vreal")
    w.settings.clear()
    w.set_valeton(V21_FILE)
    w.show_page(0)
    default_ready(w)
    page = w.og
    rows = {features.NO_LOOPER: page.has_looper, features.NO_DRUMS: page.has_drum_machine, features.LOUD_COUNT_IN: page.loud_count_in}
    assert [r.isVisibleTo(page) for r in rows.values()] == [True] * 3 and [r.isChecked() for r in rows.values()] == [True, True, False]
    for turned in ((), (0,), (1,), (2,)):
        for i, row in enumerate(rows.values()):
            row.setChecked((i < 2) != (i in turned))
        out = tmp_path / f"loop{turned}.bin"; save_to(monkeypatch, out)
        page.generate_file()
        flags = features.read(U.section0_of(out.read_bytes()))
        assert [bool(flags & bit) for bit in rows] == [i in turned for i in range(3)]
    w.close()


@needs_official
def test_opengp100_global_bpm_checkbox_sets_the_flag(qapp, tmp_path, dialogs, monkeypatch):
    """Ticked by default (new installs start with Global BPM on, no flag); unticking sets flag bit 4. The box only shows for builds
    that have the switch (the marker is faked here so the test does not depend on the bundled build)."""
    from gp100mods import features, update_file as U
    monkeypatch.setattr(features, "supports_global_bpm_default", lambda sec0: True)
    w = MainWindow(firmwares=bundle.load_manifest(), valeton_dir=tmp_path / "vreal")
    w.settings.clear()
    w.set_valeton(V21_FILE)
    w.show_page(0)
    default_ready(w)
    page = w.og
    assert page.global_bpm.isVisibleTo(page) and page.global_bpm.isChecked()
    for checked in (True, False):
        page.global_bpm.setChecked(checked)
        out = tmp_path / f"gb{checked}.bin"; save_to(monkeypatch, out)
        page.generate_file()
        flags = features.read(U.section0_of(out.read_bytes()))
        assert flags is not None and bool(flags & features.PATCH_BPM_DEFAULT) == (not checked)
        assert flags & features.FINE_MASTER_VOLUME
    w.close()


def test_the_left_bar_narrows_and_the_window_comes_back_as_it_was(qapp):
    from gp100mods.app.main import FX_PAGE, MainWindow, SIDEBAR_NARROW, SIDEBAR_WIDTH
    w = MainWindow()
    try:
        w.show_builder_in_menu(True)
        w.set_collapsed(False)
        w.show()
        w.set_collapsed(True)
        assert w.side.width() == SIDEBAR_NARROW or w.side.minimumWidth() == SIDEBAR_NARROW
        assert not w.version_btn.isVisible() and w.sound_bar.isVisible()
        assert w.nav_buttons[FX_PAGE].short == "Builder" and w.firmware_btn.short == "Firmware" and w.nav_buttons[3].openness == 0
        w.resize(1200, 800)
        w.close()
        restored = []
        real = MainWindow.restoreGeometry
        MainWindow.restoreGeometry = lambda self, g: (restored.append(g), real(self, g))[1]
        try:
            w2 = MainWindow()
        finally:
            MainWindow.restoreGeometry = real
        assert w2.collapsed and restored == [w.saveGeometry()]     # (the test screen is too small to compare sizes)
        w2.set_collapsed(False)
        assert w2.nav_buttons[3].text() == "Effects" and w2.side.minimumWidth() == SIDEBAR_WIDTH
        w2.close()
    finally:
        QThreadPool.globalInstance().waitForDone(10000)        # the windows' background jobs
        w.settings.remove("sidebar/collapsed")
        w.settings.remove("window/geometry")


def test_the_effect_builder_opens_from_the_window_that_adds_an_effect(qapp, monkeypatch):
    from gp100mods.app import editor_page
    from gp100mods.app.add_effect_dialog import AddEffectDialog
    from gp100mods.app.main import EDITOR_PAGE, FX_PAGE, MainWindow
    from gp100mods.app.widgets import app_settings
    app_settings().remove("menu/effect_builder")
    w = MainWindow()
    try:
        w.show_page(EDITOR_PAGE)
        assert not w.nav_buttons[FX_PAGE].isHidden()                   # in the menu unless one takes it out
        w.show_builder_in_menu(False)
        d = AddEffectDialog(w.editor_page.cat)
        d.build_btn.click()
        assert d.build and d.choice is None
        monkeypatch.setattr(editor_page.AddEffectDialog, "exec", lambda self: (self._build_one(), 0)[1])
        monkeypatch.setattr(w.editor_page, "_need_chain", lambda: True)
        monkeypatch.setattr(w.editor_page, "patch", type("P", (), {"blocks": []})())
        w.editor_page._add_menu(0)
        page = w.stack.currentWidget()
        assert w.stack.currentIndex() == FX_PAGE and w.nav_buttons[EDITOR_PAGE].isChecked() and not page.back_btn.isHidden()
        page.back_btn.click()
        assert w.stack.currentIndex() == EDITOR_PAGE
        w.show_builder_in_menu(True)
        assert not w.nav_buttons[FX_PAGE].isHidden() and page.back_btn.isHidden()
        w.show_page(FX_PAGE)
        assert w.nav_buttons[FX_PAGE].isChecked()
        w.show_builder_in_menu(False)
        assert w.nav_buttons[FX_PAGE].isHidden() and w.nav_buttons[EDITOR_PAGE].isChecked() and not page.back_btn.isHidden()
    finally:
        monkeypatch.undo()
        app_settings().remove("menu/effect_builder")
        w.close()
        QThreadPool.globalInstance().waitForDone(10000)


def test_the_left_bar_glides_and_can_be_turned_round(qapp):
    from gp100mods.app.sidebar_motion import NavButton
    from gp100mods.app.main import EDITOR_PAGE, SIDEBAR_NARROW, SIDEBAR_WIDTH, MainWindow
    w = MainWindow()
    try:
        w.set_collapsed(False)
        w.resize(1280, 820)
        w.show()
        qapp.processEvents()
        widths = []
        w.motion.run.valueChanged.connect(lambda _: widths.append(w.side.width()))
        w.toggle_sidebar()
        until = time.monotonic() + 3
        while w.side.width() > 130 and time.monotonic() < until:
            qapp.processEvents()
        w.toggle_sidebar()                                                 # changed one's mind: back from there, without a jump
        qapp.processEvents()
        assert not w.collapsed and SIDEBAR_NARROW < w.side.width() < SIDEBAR_WIDTH - 5
        while w.motion.run.state() == w.motion.run.State.Running and time.monotonic() < until:
            qapp.processEvents()
        assert w.side.width() == SIDEBAR_WIDTH and w.version_btn.isVisible() and w.version_btn.graphicsEffect() is None
        w.toggle_sidebar()
        while w.motion.run.state() == w.motion.run.State.Running and time.monotonic() < until:
            qapp.processEvents()
        qapp.processEvents()
        assert w.side.width() == SIDEBAR_NARROW and len(set(widths)) > 5 and not w.version_btn.isVisible()
        assert w.nav_buttons[EDITOR_PAGE].height() > NavButton.WIDE                                 # its name is below the icon now
    finally:
        w.set_collapsed(False)
        w.close()
        QThreadPool.globalInstance().waitForDone(10000)


@needs_official
def test_a_file_without_some_effects(qapp, tmp_path, dialogs, monkeypatch):
    """The page, the bundled firmware and the choice together: the file has the usual size and layout, and lacks just those effects."""
    from gp100mods import bundle, effect_choice, frmw, update_file
    fw = bundle.latest(bundle.load_manifest())
    if fw.effect_map() is None:
        pytest.skip("the bundled firmware has no effect map")
    w = MainWindow(valeton_dir=tmp_path / "v")
    try:
        w.settings.clear()
        w.set_valeton(V21_FILE)
        default_ready(w)
        assert not w.og.effects_card.isHidden()
        full = w.og.build_bytes()
        w.og.effects_card.set_left_out({"2:3", "0:21", "8:9"})
        less = w.og.build_bytes()
    finally:
        w.close()
    sec0 = [data[s["file_offset"]:s["file_end"]] for data in (full, less) for s in frmw.parse(data)["sections"][:1]]
    assert len(full) == len(less)
    assert effect_choice.installed(sec0[0], fw.effect_map()) - effect_choice.installed(sec0[1], fw.effect_map()) == {"2:3", "0:21", "8:9"}
    out = tmp_path / "less.bin"
    out.write_bytes(less)
    assert update_file.inspect(out).ok
