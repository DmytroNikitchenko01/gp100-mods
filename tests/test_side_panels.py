"""Panels at the side of a page: dragged wider, remembered, put back."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, QSettings, Qt                                                      # noqa: E402
from PySide6.QtTest import QTest                                                                      # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget                                                   # noqa: E402

from gp100mods.app.side_panels import SidePanels                                                      # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def drag(split, index, by):
    handle = split.handle(index)
    at = handle.rect().center()
    QTest.mousePress(handle, Qt.LeftButton, Qt.NoModifier, at)
    QTest.mouseMove(handle, at + QPoint(by, 0))
    QTest.mouseRelease(handle, Qt.LeftButton, Qt.NoModifier, at + QPoint(by, 0))


def test_widths(qapp, tmp_path):
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)

    def make():
        s = SidePanels(10, settings)
        s.add_panel(QWidget(), "left", 200, 150)
        s.add_main(QWidget(), 300)
        s.add_panel(QWidget(), "right", 220, 220)
        s.resize(1000, 300)
        s.show()
        qapp.processEvents()
        return s
    a = make()
    assert a.sizes() == [200, 560, 220]
    drag(a, 1, 60)
    assert a.sizes() == [260, 500, 220]
    drag(a, 2, -40)
    assert a.sizes() == [260, 460, 260]
    a.resize(1200, 300)
    assert a.sizes() == [260, 660, 260]                      # the main part takes the room
    a.resize(700, 300)
    assert a.sizes()[1] >= 300 and sum(a.sizes()) == 680     # too narrow for all: nothing is lost
    a.resize(1000, 300)
    assert a.sizes() == [260, 460, 260]                      # and what the player wanted comes back
    assert make().sizes() == [260, 460, 260]
    a.widget(2).hide()
    qapp.processEvents()
    assert a.widget(1).width() == 730 and a.widget(0).width() == 260
    a.widget(2).show()
    qapp.processEvents()
    assert a.sizes() == [260, 460, 260]
    drag(a, 1, -500)
    assert a.sizes()[0] == 150                               # never gone
    QTest.mouseDClick(a.handle(1), Qt.LeftButton)
    assert a.sizes() == [200, 520, 260] and int(settings.value("left")) == 200
    settings.setValue("left", "nonsense")
    assert make().sizes()[0] == 200
