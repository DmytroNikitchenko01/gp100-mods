"""The "Effect names" card of the Build page: what is chosen there ends up in the firmware's feature flags."""
from PySide6.QtWidgets import QApplication

from gp100mods import features
from gp100mods.app import main, pages
from gp100mods.app.widgets import app_settings


def test_the_choice_is_built_into_the_firmware_and_remembered(monkeypatch):
    app = QApplication.instance() or QApplication([])
    w = main.MainWindow()
    page = w.stack.widget(0)
    built = {}
    monkeypatch.setattr(pages.update_file, "compose", lambda sec0, *a, **kw: built.update(kw) or b"")
    monkeypatch.setattr(page, "get_parts", lambda: None)
    try:
        assert page.effect_names.value() == "gear"
        page.build_bytes()
        assert not built["flags"] & features.CLASSIC_NAMES
        page.effect_names.buttons["classic"].click()
        page.build_bytes()
        assert built["flags"] & features.CLASSIC_NAMES
        assert app_settings().value("options/effect_names") == "classic"
    finally:
        app_settings().remove("options/effect_names")
        w.close()
        w.deleteLater()
        app.processEvents()
