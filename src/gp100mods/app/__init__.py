"""The desktop app. The language is chosen here, before any other module of the app is loaded, so that their constants are translated too."""
import os

from gp100mods import i18n


def _language() -> str:
    if os.environ.get("GP100_LANG"):
        return os.environ["GP100_LANG"]
    try:
        from PySide6.QtCore import QLocale, QSettings
    except ImportError:                                               # without the app's packages only the command line works
        return "en"
    system = QLocale.system().name()[:2]
    return QSettings(QSettings.defaultFormat(), QSettings.UserScope, "gp100-mods", "firmware-builder").value(
        "language", system if system in i18n.LANGUAGES else "en", str)


i18n.use(_language())
