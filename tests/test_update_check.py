import json
import sys
import time

import pytest
from PySide6.QtWidgets import QApplication

from conftest import themed_app
from gp100mods import update_check as uc


@pytest.fixture(scope="module")
def qapp():
    return themed_app()


def test_newer_than():
    assert uc.newer_than("v0.5.3", "0.5.2")
    assert uc.newer_than("v0.10.0", "0.9.9")
    assert not uc.newer_than("v0.5.2", "0.5.2")
    assert not uc.newer_than("v0.5.1", "0.5.2")
    assert not uc.newer_than("nightly", "0.5.2")


def test_the_packaged_app_asks_the_repository_that_built_it(tmp_path, monkeypatch):
    monkeypatch.setattr(uc, "__file__", str(tmp_path / "update_check.py"))
    (tmp_path / "data").mkdir()
    for text, expected in ((None, "JonSnow1337/gp100-mods"), ("someone/a-fork\n", "someone/a-fork"), ("no name", "JonSnow1337/gp100-mods")):
        if text is not None:
            (tmp_path / "data" / "repository").write_text(text)
        assert uc._repository() == expected


def test_quiet_on_errors(monkeypatch):
    monkeypatch.delenv("GP100_NO_UPDATE_CHECK", raising=False)
    def boom(*a, **k): raise OSError("offline")
    monkeypatch.setattr(uc.urllib.request, "urlopen", boom)
    assert uc.latest_newer("0.5.2") is None


def test_button_only_when_newer(qapp, tmp_path):
    from gp100mods.app.main import MainWindow
    w = MainWindow(firmwares=[], valeton_dir=tmp_path / "v")
    w.show()
    assert not w.update_link.isVisible()
    w._update_found(0, None)
    assert not w.update_link.isVisible()
    w._update_found(0, "v9.9.9")
    assert w.update_link.isVisible() and "v9.9.9" in w.update_link.text()


class _Resp:
    def __init__(self, tag): self.tag = tag
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self, *a): return json.dumps({"tag_name": self.tag}).encode()


@pytest.mark.parametrize("tag, expected", [("v9.9.9", "v9.9.9"), ("v0.0.1", None)])
def test_latest_newer_reads_github(monkeypatch, tag, expected):
    monkeypatch.delenv("GP100_NO_UPDATE_CHECK", raising=False)
    monkeypatch.setattr(uc.urllib.request, "urlopen", lambda *a, **k: _Resp(tag))
    assert uc.latest_newer("0.5.2") == expected


def test_startup_check_shows_button_and_click_opens_releases(qapp, tmp_path, monkeypatch):
    """The whole path: background job -> button appears -> click opens the 'latest release' link."""
    from PySide6.QtGui import QDesktopServices
    from gp100mods.app import main as app_main
    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda url: opened.append(url.toString()) or True))
    monkeypatch.setattr(app_main.update_check, "latest_newer", lambda current: "v9.9.9")
    w = app_main.MainWindow(firmwares=[], valeton_dir=tmp_path / "v")
    w.show()
    end = time.time() + 4
    while not w.update_link.isVisible() and time.time() < end:
        qapp.processEvents()
    assert w.update_link.isVisible() and "v9.9.9" in w.update_link.text()
    w.update_link.click()
    assert opened == [uc.RELEASES_URL]


def test_fake_version_switch(monkeypatch):
    monkeypatch.delenv("GP100_NO_UPDATE_CHECK", raising=False)
    monkeypatch.setattr(uc.urllib.request, "urlopen", lambda *a, **k: _Resp("v0.5.2"))
    assert uc.latest_newer("0.5.3") is None
    monkeypatch.setenv("GP100_FAKE_VERSION", "0.5.1")
    assert uc.latest_newer("0.5.3") == "v0.5.2"
