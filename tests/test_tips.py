"""Tooltips do not get in the way: not under the mouse, no click swallowed, gone when the hand moves on."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt  # noqa: E402
from PySide6.QtGui import QCursor, QHelpEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget  # noqa: E402

from conftest import themed_app  # noqa: E402
from gp100mods.app import tips  # noqa: E402

WINDOW = QRect(0, 0, 1040, 600)


@pytest.mark.parametrize("control", [QRect(300, 20, 60, 30), QRect(300, 540, 60, 30), QRect(5, 300, 60, 30), QRect(980, 300, 60, 30),
                                     QRect(300, 200, 112, 134), QRect(300, 40, 100, 540)])
@pytest.mark.parametrize("size", [QSize(120, 30), QSize(360, 90)])
def test_never_on_the_control_and_inside_the_window(control, size):
    tip = QRect(tips.place(size, control, WINDOW), size)
    assert not tip.intersects(control) and WINDOW.contains(tip)


@pytest.fixture
def shown():
    app = themed_app()
    t = tips.Tips(app)
    t.after = 1
    w = QWidget()
    w.resize(600, 300)
    w.button, w.other = QPushButton("Play", w), QPushButton("Under it", w)
    w.button.setGeometry(200, 150, 100, 40)
    w.other.setGeometry(150, 90, 200, 50)                     # where the tip will be
    w.button.setToolTip("What it does, in a few words")
    w.show()
    w.activateWindow()
    app.processEvents()
    t.watch(w)

    def hover(widget, at=QPoint(20, 20)):
        QCursor.setPos(widget.mapToGlobal(at))
        QApplication.sendEvent(widget, QHelpEvent(QEvent.ToolTip, at, widget.mapToGlobal(at)))
        QTest.qWait(30)
        for _ in range(100):
            if not t.rest.isActive():
                break
            QTest.qWait(10)                                  # a busy computer is late
    w.hover = hover
    yield w, t
    t.eyes.stop()
    t.hide()
    t.label.deleteLater()
    w.close()


def test_a_click_goes_through_to_what_the_tip_covers(shown):
    w, t = shown
    w.hover(w.button)
    assert t.label.isVisible() and t.label.geometry().intersects(QRect(w.other.mapToGlobal(QPoint(0, 0)), w.other.size()))
    assert t.label.windowFlags() & Qt.WindowTransparentForInput
    assert not [x for x in QApplication.topLevelWidgets() if isinstance(x, QLabel) and x.objectName() == "qtooltip_label" and x.isVisible()]


def test_it_goes_when_the_hand_moves_and_after_use(shown):
    w, t = shown
    w.hover(w.button)
    QCursor.setPos(w.button.mapToGlobal(QPoint(60, 20)))
    t.look()
    assert not t.label.isVisible()
    w.hover(w.button)
    assert t.label.isVisible()
    QTest.mouseClick(w.button, Qt.LeftButton)
    assert not t.label.isVisible()
    w.hover(w.button)
    assert not t.label.isVisible()                            # not while the hand is still there
    QCursor.setPos(w.mapToGlobal(QPoint(590, 290)))
    QTest.qWait(20)                                           # the button hears that the mouse left
    t.look()
    w.hover(w.button)
    assert t.label.isVisible()                                # but the next time
    QTest.mouseClick(w.button, Qt.LeftButton)
    w.button.setEnabled(False)
    w.button.setToolTip("Why it is off")
    w.hover(w.button)
    assert t.label.isVisible()


def test_the_wait_counts_from_when_the_mouse_stopped(shown):
    """Asked for on 27 Dec 2026: Qt's 0.7 s and then 0.9 s more were too long."""
    w, t = shown
    t.after = tips.REST_MS
    for rested, least, most in ((700, 0, 5), (100, 450, 500)):       # Qt's first question comes after 700 ms, the next ones almost at once
        t.hide()
        t.stopped = tips.time.monotonic() - rested / 1000
        t.owner, t.text = w.button, "x"
        t.wait()
        assert least <= t.rest.interval() <= most


def test_a_short_tip_after_a_long_one_is_small(shown):
    w, t = shown
    w.other.setToolTip("Many words " * 30)
    t.watch(w)
    w.hover(w.button)
    small = t.label.size()
    w.hover(w.other)
    assert t.label.width() == tips.WIDEST and t.label.height() > 2 * small.height()
    w.hover(w.button)
    assert t.label.size() == small


def test_nothing_listens_to_every_event_of_the_application():
    """The web engine sends events for objects it has only half built: a Python filter on the application died of them (8 starts of 8)."""
    from pathlib import Path
    source = Path(tips.__file__).read_text()
    assert "app.installEventFilter" not in source and "instance().installEventFilter" not in source


def test_a_widget_deleted_under_the_mouse_is_no_error(shown, monkeypatch):
    """Seen on Windows while a backup ran: the label under the mouse was gone when the tips asked for its window."""
    from shiboken6 import delete
    w, t = shown
    gone = QLabel("Backing up", w)
    delete(gone)
    monkeypatch.setattr(QApplication, "widgetAt", lambda *_: gone)
    t.last = None
    t.look()
    monkeypatch.setattr(QApplication, "widgetAt", lambda *_: w.button)
    t.last = None
    t.look()                                                  # and it goes on watching
    assert t.under is w.button
