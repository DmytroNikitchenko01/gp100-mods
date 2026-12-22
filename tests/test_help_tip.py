"""The "?" tooltips stay inside the window: at the right edge they open to the left."""
from PySide6.QtWidgets import QApplication, QWidget, QHBoxLayout

from conftest import themed_app
from gp100mods.app import look


def test_help_tip_moves_left_at_the_right_edge(monkeypatch):
    app = themed_app()
    shown = []
    monkeypatch.setattr(look.QToolTip, "showText", lambda pos, text, widget=None: shown.append(pos.x()))
    w = QWidget()
    w.resize(600, 100)
    lay = QHBoxLayout(w)
    lay.addStretch(1)
    b = look.help_button("text")
    lay.addWidget(b)
    w.show()
    app.processEvents()
    look.show_help_tip(b)                                     # the button is at the right edge
    edge = w.mapToGlobal(w.rect().topRight()).x()
    assert shown[-1] + look.HELP_WIDTH <= edge
    lay.insertWidget(0, QWidget())
    b2 = look.help_button("text")
    b2.setParent(w)
    b2.move(20, 20)
    b2.show()
    look.show_help_tip(b2)                                    # far from the edge: right under the button
    assert shown[-1] == b2.mapToGlobal(b2.rect().bottomLeft()).x()
    w.close()
