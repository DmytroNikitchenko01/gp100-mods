"""The pedal's own effect pictures (made by firmware/opengp100/sources/tools/dump_effect_art.c), 27x25 pixels each."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QPixmap

DIR = Path(__file__).resolve().parent.parent / "data" / "effect_art"


@lru_cache(maxsize=None)
def pixmap(family: int, algorithm: int | None, scale: int = 1) -> QPixmap:
    """algorithm None (an effect this app does not know) gives the family's "?" picture. Scaled without smoothing."""
    pm = QPixmap(str(DIR / (f"f{family}_{algorithm}.png" if algorithm is not None else f"f{family}_unknown.png")))
    if pm.isNull() and algorithm is not None:        # no picture of its own (a user effect from the effect builder): the family's "?"
        pm = QPixmap(str(DIR / f"f{family}_unknown.png"))
    if not pm.isNull():
        pm.setMask(pm.createHeuristicMask())         # the screen's black around the picture: on another colour it would be a box
    if pm.isNull() or scale == 1:
        return pm
    return pm.scaled(pm.width() * scale, pm.height() * scale, Qt.KeepAspectRatio, Qt.FastTransformation)


def icon(family: int, algorithm: int | None) -> QIcon:
    return QIcon(pixmap(family, algorithm, 1))
