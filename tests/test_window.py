"""The main window: files dropped on it, closing it, its size, what the OpenGP100 page remembers, and errors nobody caught."""
import sys
import tempfile
import threading
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QSize, Qt, QThreadPool, QUrl  # noqa: E402
from PySide6.QtGui import QDropEvent, QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

from fake_og import FakeOg  # noqa: E402
from gp100mods import bundle  # noqa: E402
from gp100mods.app import errors, main as app_main  # noqa: E402
from gp100mods.app.main import MainWindow  # noqa: E402
from test_gui import default_ready, dialogs, make_gif, qapp, save_to, wait, wait_for, warnings, window  # noqa: E402,F401
from test_editor_gui import value  # noqa: E402
from test_presets import bank_with_a_bad_preset, make_prst  # noqa: E402


def drop(window, *paths):
    data = QMimeData()
    data.setUrls([p if isinstance(p, QUrl) else QUrl.fromLocalFile(str(p)) for p in paths])
    window.dropEvent(QDropEvent(QPointF(5, 5), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier, QEvent.Drop))


# ---------------------------------------------------------------- from Generate to Install
def test_generate_offers_to_install_the_new_file(window, tmp_path, monkeypatch, boxes):                    # noqa: F811
    default_ready(window)
    window.set_valeton(str(window.official_path))
    window.update_page.set_package("/an/older/one.bin")
    save_to(monkeypatch, tmp_path / "first")
    window.og.generate_file()                              # the box is closed
    assert boxes.texts == ["Saved first.bin."]             # on Linux the file dialog does not add the ending
    assert window.update_page.package.text() == str(tmp_path / "first.bin") and (tmp_path / "first.bin").is_file()
    assert window.stack.currentWidget() is window.og
    save_to(monkeypatch, tmp_path / "second.bin")
    boxes.click = "Install on pedal…"
    window.og.generate_file()
    assert window.stack.currentWidget() is window.update_page
    assert window.update_page.package.text() == str(tmp_path / "second.bin")


def test_the_banner_says_where_the_official_file_comes_from(window):                                      # noqa: F811
    text = window.banner_text.text()
    assert "Valeton's official V2.1" in text and "The official GP-100 app can download it" in text


# ---------------------------------------------------------------- dropped files
def test_a_dropped_preset_file_goes_to_the_presets(window, tmp_path):                                     # noqa: F811
    default_ready(window)
    drop(window, make_prst(tmp_path / "a.prst", 2), make_prst(tmp_path / "b.prst", 1))
    assert len(window.og.presets) == 3 and window.og.media.mode == "default" and window.og.media.media is None


def test_a_dropped_animation_is_used(window, tmp_path):                                                   # noqa: F811
    make_gif(tmp_path / "a.gif")
    drop(window, tmp_path / "a.gif")
    assert window.og.media.mode == "custom" and window.og.media.media == str(tmp_path / "a.gif")


def test_files_that_do_not_belong_here_are_explained(window, tmp_path, boxes, monkeypatch):               # noqa: F811
    told = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a: told.append(a[2])))
    (tmp_path / "a.nam").write_text("{}")
    make_gif(tmp_path / "a.gif")
    drop(window, tmp_path / "a.nam")
    assert "takes presets (.prst)" in told[-1] and window.og.media.mode == "default"
    window.show_page(2)
    drop(window, tmp_path / "a.gif")
    assert "takes firmware files (.bin)" in told[-1]
    window.show_page(3)
    drop(window, tmp_path / "a.gif")
    assert "takes NAM captures (.nam) and cabinet IRs (.wav)" in told[-1]
    drop(window, tmp_path / "a.nam")
    assert told[-1] == "Connect the pedal first."
    before = len(told)
    window.show_page(0)
    drop(window, QUrl("https://example.org/a.gif"), QUrl.fromLocalFile(str(tmp_path / "gone.gif")))        # a link, a missing file
    assert len(told) == before and window.og.media.mode == "default"


def test_dropped_firmware_is_told_apart_by_content(window, tmp_path, monkeypatch, warnings):              # noqa: F811
    """An OpenGP100 file and the official one end in .bin and are equally long."""
    default_ready(window)
    window.set_valeton(str(window.official_path))
    made = tmp_path / "made.bin"
    save_to(monkeypatch, made)
    window.og.generate_file()
    window.update_page.set_package("")
    window.valeton_parts = None                            # as on the first start
    told = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a: told.append(a[2])))
    window.show_page(2)
    drop(window, made)
    assert window.update_page.package.text() == str(made) and not warnings
    drop(window, window.official_path)
    assert window.valeton_parts is not None and window.update_page.package.text() == str(made)
    window.show_page(0)
    drop(window, made)
    assert "Drop it on the Update pedal page" in told[-1] and not warnings


# ---------------------------------------------------------------- the OpenGP100 page
def wheel(widget):
    e = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, -120), QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, e)
    return e.isAccepted()


def test_the_wheel_scrolls_the_page_and_changes_nothing(window, tmp_path):                                # noqa: F811
    make_gif(tmp_path / "a.gif")
    window.og.media.set_media(str(tmp_path / "a.gif"))
    m = window.og.media
    boxes_ = (m.mode_box, m.fit, m.fps, m.speed, m.maxs, m.colors)
    m.fps.setValue(20), m.speed.setValue(1.5), m.maxs.setValue(3), m.colors.setValue(m.colors.maximum() - 2)

    def values():
        return m.mode_box.currentIndex(), m.fit.currentIndex(), m.fps.value(), m.speed.value(), m.maxs.value(), m.colors.value()
    before = values()
    assert not any(wheel(w) for w in boxes_) and values() == before


def test_a_failed_conversion_is_not_waited_for(window, tmp_path):                                         # noqa: F811
    window.set_valeton(str(window.official_path))
    (tmp_path / "x.gif").write_bytes(b"not an image")
    window.og.media.set_media(str(tmp_path / "x.gif"))
    assert wait_for(lambda: window.og.media.broken)
    assert not window.og.generate.isEnabled()
    assert window.og.why.text() == "This file could not be converted. Choose another one, or set Boot animation to the default."


def test_choices_are_remembered_and_can_be_reset(window, tmp_path, official):                              # noqa: F811
    og = window.og
    make_gif(tmp_path / "a.gif")
    assert og.reset_btn.isHidden()
    og.new_drums.setChecked(False)
    og.media.set_media(str(tmp_path / "a.gif"))
    og.media.fps.setValue(17)
    og.media.colors.setValue(33)
    assert not og.reset_btn.isHidden()
    again = MainWindow(firmwares=window.firmwares, valeton_dir=tmp_path / "vcache", profile=official[1])
    try:
        media = again.og.media
        assert not again.og.new_drums.isChecked() and again.og.fine_master.isChecked()
        assert (media.mode, media.media, media.fps.value(), media.colors.value()) == ("custom", str(tmp_path / "a.gif"), 17, 33)
        assert wait_for(lambda: media.result is not None)       # and it is converted without a click
        again.og.reset_btn.click()
        assert again.og.new_drums.isChecked() and again.og.reset_btn.isHidden()
    finally:
        again.close()
    assert QThreadPool.globalInstance().waitForDone(8000)       # the first window converts it too, and Windows deletes no file that is open
    (tmp_path / "a.gif").unlink()
    third = MainWindow(firmwares=window.firmwares, valeton_dir=tmp_path / "vcache", profile=official[1])
    try:
        third.set_valeton(str(window.official_path))
        assert third.og.media.mode == "custom" and "a.gif is no longer there" in third.og.media.media_label.text()
        assert not third.og.generate.isEnabled()                # never quietly another animation than the one that was chosen
    finally:
        third.close()


def test_a_bank_with_one_bad_preset_keeps_the_others(window, tmp_path, warnings):                          # noqa: F811
    result = window.og.add_preset_files([str(bank_with_a_bad_preset(tmp_path / "bank.prst"))])
    assert len(window.og.presets) == 4
    assert result.startswith("bank.prst: 4 of 5 added; not added:\nTest2: ") and result == warnings[-1]


# ---------------------------------------------------------------- closing
def test_closing_asks_about_unsaved_preset_changes(qapp, tmp_path, official, boxes, monkeypatch):          # noqa: F811
    from gp100mods.app import editor_page
    fake = FakeOg()
    monkeypatch.setattr(editor_page.EditorPage.__init__, "__defaults__", (fake.connector,))
    w = MainWindow(firmwares=[], valeton_dir=tmp_path / "v", profile=official[1])
    w.show()
    w.show_page(3)
    p = w.editor_page
    try:
        assert wait_for(lambda: p.patch is not None)
        p.knobs[0]._user_set(12)
        assert not w.close() and w.isVisible()                             # Cancel
        assert "Preset P01 has changes that are not saved" in boxes.texts[-1]
        boxes.click = "Save"
        w.close()
        assert wait_for(lambda: not w.isVisible())                         # once the pedal has said that it saved
        assert not fake.modified and value(fake, 0, 0) == 12
        w.show()
        w.show_page(3)
        assert wait_for(lambda: p.connected_ok and p.patch is not None)
        p.knobs[0]._user_set(40)
        boxes.click = "Close without saving"
        asked = len(boxes.texts)
        assert w.close() and len(boxes.texts) == asked + 1
        w.show()
        assert wait_for(lambda: p.connected_ok and p.patch is not None)
        fake.modified = p.modified = False
        assert w.close() and len(boxes.texts) == asked + 1                 # nothing to lose: no question
    finally:
        p.shutdown()
        w.hide()


def test_closing_the_window_ends_the_conversions(window, tmp_path, monkeypatch):                          # noqa: F811
    from gp100mods.app import pages
    default_ready(window)
    ended = []

    def slow(_path, _options, progress):
        try:
            for i in range(2000):
                progress("reading", i / 2000)
                time.sleep(0.005)
        finally:
            ended.append(threading.get_ident())
    monkeypatch.setattr(pages.E, "encode", slow)
    make_gif(tmp_path / "a.gif")
    window.og.media.set_media(str(tmp_path / "a.gif"))
    window.og.media.start_encode()
    for fps in (10, 11, 12):                               # each change starts again: only the last one may go on
        window.og.media.fps.setValue(fps)
        window.og.media.start_encode()
    assert wait_for(lambda: len(ended) >= 1 and QThreadPool.globalInstance().activeThreadCount() == 1, 3000)
    window.close()
    assert QThreadPool.globalInstance().waitForDone(1000)


# ---------------------------------------------------------------- size, temp files, errors
def test_the_window_fits_a_full_hd_laptop_at_150_percent(window):                                         # noqa: F811
    """1920x1080 at 150 % is 1280x720; a task bar takes about 48 of that and the title bar about 32."""
    assert window.minimumHeight() + app_main.WINDOW_FRAME <= 720 - 48
    assert app_main.start_size(QSize(1280, 672)) == QSize(1280, 632)
    assert app_main.start_size(QSize(1920, 1040)) == QSize(1280, 820)
    assert app_main.start_size(QSize(1024, 560)) == app_main.MIN_SIZE       # never smaller than what works


def test_a_start_leaves_nothing_in_the_temp_folder(monkeypatch, tmp_path, qapp):                          # noqa: F811
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    hooks = sys.excepthook, threading.excepthook
    app = QApplication.instance()
    style = app.styleSheet()
    monkeypatch.setattr(app_main, "QApplication", lambda *_: app)
    monkeypatch.setattr(app, "exec", lambda: 0, raising=False)
    monkeypatch.setattr(app_main.MainWindow, "prepare", lambda *_: None)      # the web engine cannot start after the application
    try:
        app_main.run()
    finally:
        app.setStyleSheet(style)
        sys.excepthook, threading.excepthook = hooks
    assert list(tmp_path.glob("gp100mods-theme-*")) == []


def test_an_error_nobody_caught_is_written_down_and_shown(qapp, tmp_path, boxes, capsys):                  # noqa: F811
    reporter = errors.ErrorReporter(tmp_path / "errors.log")
    hooks = sys.excepthook, threading.excepthook
    reporter.install()
    try:
        boxes.click = "Copy details"

        def broken():
            raise KeyError("x")
        for run in (broken, lambda: threading.Thread(target=broken).start()):
            try:
                run()
            except KeyError:
                sys.excepthook(*sys.exc_info())
        assert wait_for(lambda: len(boxes.texts) == 2, 2000)
        log = (tmp_path / "errors.log").read_text()
        assert log.count("KeyError: 'x'") == 2 and "in broken" in log
        assert "KeyError: 'x'" in QApplication.clipboard().text() and "errors.log" in QApplication.clipboard().text()
    finally:
        reporter.remove()
        sys.excepthook, threading.excepthook = hooks


def test_a_job_that_fails_with_an_odd_error_says_what_kind(qapp):                                         # noqa: F811
    from gp100mods.app.workers import error_text
    assert error_text(KeyError("x")) == "KeyError: 'x'" and error_text(ValueError("too long")) == "too long"
    assert error_text(AssertionError()) == "AssertionError"


def test_garbage_is_collected_in_the_main_thread_only(qapp):                                              # noqa: F811
    """In the thread of a conversion it deleted a QSettings while the main thread handed it an event: a segmentation fault."""
    where = []

    class Cycle:
        def __init__(self):
            self.me = self

        def __del__(self):
            where.append(threading.current_thread() is threading.main_thread())

    def work():
        for _ in range(5000):
            Cycle()
    t = threading.Thread(target=work)
    t.start()
    t.join()
    assert not where
    assert wait_for(lambda: len(where) == 5000) and all(where)


def test_a_result_that_comes_too_late_is_dropped(qapp):                                                  # noqa: F811
    """It was reported to a window that had been deleted: "Signal source has been deleted"."""
    from PySide6.QtWidgets import QWidget
    from gp100mods.app.workers import Job
    got = []
    for end in ("stays", "cancels", "is deleted"):
        owner = QWidget()
        job = Job(7, lambda progress: progress("half", .5) or end, owner)
        job.signals.done.connect(lambda i, result: got.append((i, result, threading.get_ident() == threading.main_thread().ident)))
        job.signals.progress.connect(lambda *a: got.append(a))
        job.start()
        assert QThreadPool.globalInstance().waitForDone(3000)              # everything is sent, nothing has arrived
        if end == "cancels":
            job.cancel()
        elif end == "is deleted":
            owner.deleteLater()
            qapp.sendPostedEvents(owner, QEvent.DeferredDelete)
        wait(50)
    assert got == [(7, "half", .5), (7, "stays", True)]


def test_conversions_outlive_their_window(qapp, tmp_path):
    """Windows that go away while their conversions run: some jobs were freed twice, and the interpreter died in 3 of 24 runs."""
    import gc
    make_gif(tmp_path / "a.gif", 4)
    for i in range(20):
        w = MainWindow(firmwares=[], valeton_dir=tmp_path / "v")
        w.og.media.set_media(str(tmp_path / "a.gif"))
        for _ in range(i % 4):
            qapp.processEvents()
        w.close()
        w.editor_page.shutdown()
        del w
        gc.collect()
    assert QThreadPool.globalInstance().waitForDone(20000)
    qapp.processEvents()
