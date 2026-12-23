"""What is new in every version, of the app and of the pedal's firmware. The texts are in data/whats_new.json in every language of the app,
the newest version first: a release adds its entry there."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFrame, QScrollArea, QVBoxLayout, QWidget

from gp100mods import __version__
from gp100mods.i18n import language, tr
from gp100mods.update_check import newer_than

from .widgets import Card, label

FILE = Path(__file__).resolve().parents[1] / "data" / "whats_new.json"
SEEN = "whats_new_seen"                    # setting: the version whose news were shown last


def versions() -> list:
    return json.loads(FILE.read_text(encoding="utf-8"))


def news_waiting(settings) -> bool:
    """Whether this version runs here for the first time. Somebody who has just installed the app has no use for its history."""
    seen, used = settings.value(SEEN, "", str), bool(settings.allKeys())
    settings.setValue(SEEN, __version__)
    return used and seen != __version__


class WhatsNew(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("What's new"))
        self.resize(640, 640)
        lay = QVBoxLayout(self)
        inside = QWidget()
        column = QVBoxLayout(inside)
        column.setContentsMargins(0, 0, 8, 0)
        column.setSpacing(12)
        for v in versions():
            card = Card()
            title = tr("Version {version}", version=v["version"])
            if newer_than(v["version"], __version__):
                title += "  ·  " + tr("not released yet")
            elif v["version"] == __version__:
                title += "  ·  " + tr("you have this one")
            card.body.addWidget(label(title, role="h2"))
            if v["date"]:
                card.body.addWidget(label(v["date"], role="small"))
            for part, heading in (("app", tr("App")), ("firmware", tr("Pedal firmware"))):
                if v[part]:
                    card.body.addWidget(label(heading, role="strong"))
                    for text in v[part]:
                        line = label("•  " + text.get(language(), text["en"]))
                        line.setTextFormat(Qt.PlainText)
                        card.body.addWidget(line)
            column.addWidget(card)
        column.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setWidget(inside)
        lay.addWidget(area, 1)
        lay.addWidget(label(tr("The firmware's changes reach the pedal when you install it: Firmware, Update pedal."), role="small"))
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
