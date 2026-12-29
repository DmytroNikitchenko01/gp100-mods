"""A one-shot timer must not outlive what it calls: PySide leaves the error of such a call pending, skips the next paintEvent and frees that function too
early. The program dies then, or something is not drawn, somewhere else and later."""
import re
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QCoreApplication, QEvent, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QLabel, QWidget  # noqa: E402

import gp100mods.app  # noqa: E402
from conftest import themed_app  # noqa: E402


def test_every_one_shot_timer_has_an_owner():
    """singleShot(ms, owner, call): Qt drops the call together with the owner."""
    bad = []
    for path in Path(gp100mods.app.__file__).parent.glob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if "singleShot(" in line and "app.quit" not in line and not re.search(r"singleShot\([^,]+, *[\w.]+, *\S", line):
                bad.append(f"{path.name}:{n}: {line.strip()}")
    assert not bad


def test_a_timer_of_a_deleted_widget_leaves_the_next_one_alone():
    themed_app()

    class Painted(QWidget):
        times = 0

        def paintEvent(self, _):
            Painted.times += 1

    paint = Painted.__dict__["paintEvent"]
    keep = [paint] * 5                                        # so that a lost reference fails here instead of killing the run
    gone, seen = QWidget(), Painted()
    text = QLabel(gone)
    QTimer.singleShot(0, gone, lambda: text.setText("late"))
    seen.show()
    gone.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    before = sys.getrefcount(paint)
    QTest.qWait(30)
    assert Painted.times and sys.getrefcount(paint) == before and keep
