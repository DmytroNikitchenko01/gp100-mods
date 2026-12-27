"""The volumes in the bar below every page: the sound switch shows its whole text, in every language, or an icon with a name to read out."""
from types import SimpleNamespace

import pytest

from conftest import themed_app
from gp100mods import i18n
from gp100mods.app import volume
from gp100mods.app.look import nav_icon


@pytest.mark.parametrize("language", ["en", "ru"])
def test_the_sound_switch_shows_its_whole_text(monkeypatch, language):
    themed_app()
    texts = i18n.load("ru") if language == "ru" else {}
    monkeypatch.setattr(volume, "tr", lambda text, **values: texts.get(text, text).format(**values))
    signal = SimpleNamespace(connect=lambda f: None)
    sound = SimpleNamespace(POSSIBLE=True, on=False, error="", volume=40, set_volume=lambda v: None, delay=lambda: None, changed=signal, volumeChanged=signal, level=signal)
    panel = volume.VolumePanel(SimpleNamespace(computer=sound, percent=lambda: 40, set_volume=lambda v: None, volumeChanged=signal))
    panel.here.setIcon(nav_icon("sound"))
    widths = set()
    for sound.error in ("", "Another program is recording from the pedal."):
        panel._show()
        assert panel.here.text() and panel.here.sizeHint().width() <= panel.here.width()
        widths.add(panel.here.width())
    assert len(widths) == 1                                  # nothing beside it moves
    panel.set_narrow(True, True)
    assert not panel.here.text() and panel.here.accessibleName() and panel.here.width() < min(widths)
