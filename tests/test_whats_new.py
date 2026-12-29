"""The news of every version: complete, in both languages, and shown once after an update."""
import pytest
from PySide6.QtCore import QSettings

from conftest import themed_app
from gp100mods import __version__, i18n
from gp100mods.app import whats_new
from gp100mods.update_check import _parse


@pytest.fixture
def qapp():
    return themed_app()


def test_the_newest_version_is_described_in_english():
    listed = whats_new.versions()
    order = [_parse(v["version"]) for v in listed]
    assert order == sorted(order, reverse=True) and _parse(__version__) in order
    for v in listed:
        assert v["app"] or v["firmware"]
        assert v["date"] or _parse(v["version"]) > _parse(__version__), "a released version needs its date"
        for text in v["app"] + v["firmware"]:
            assert "en" in text and set(text) <= set(i18n.LANGUAGES) and all(t.strip() for t in text.values())


def test_shown_once_after_an_update_and_not_to_a_new_user(tmp_path, monkeypatch):
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    assert not whats_new.news_waiting(settings)              # just installed
    assert not whats_new.news_waiting(settings)
    monkeypatch.setattr(whats_new, "__version__", "99.0")
    assert whats_new.news_waiting(settings) and not whats_new.news_waiting(settings)
    old = QSettings(str(tmp_path / "old.ini"), QSettings.IniFormat)
    old.setValue("page", 3)                                  # used before this window existed
    assert whats_new.news_waiting(old)


def test_the_window_shows_app_and_firmware(qapp):
    from PySide6.QtWidgets import QLabel
    dialog = whats_new.WhatsNew()
    texts = [w.text() for w in dialog.findChildren(QLabel)]
    first = next(v for v in whats_new.versions() if v["app"] and v["firmware"])
    assert "•  " + first["app"][0]["en"] in texts and "•  " + first["firmware"][0]["en"] in texts
    assert f"Version {__version__}  ·  you have this one" in texts
    dialog.deleteLater()
