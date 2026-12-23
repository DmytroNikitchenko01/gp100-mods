"""The sound switch in the sidebar: its text has to fit, in every language."""
import pytest
from PySide6.QtWidgets import QPushButton

from conftest import themed_app
from gp100mods import i18n


@pytest.mark.parametrize("text", ["Sound on computer", "Sound did not start"])
def test_the_sound_switch_shows_its_whole_text(text):
    themed_app()
    button = QPushButton()
    button.setProperty("chip", True)
    button.setStyleSheet("padding: 5px 4px;")              # as in app/volume.py
    russian = i18n.load("ru")[text]
    for words in (text, russian):
        button.setText(words)
        assert button.sizeHint().width() <= 196 - 24 - 18  # the sidebar without its margins and those of the panel
