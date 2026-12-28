"""The folder of the effects' pictures goes into the app as it is: nothing else may lie there."""
import re
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "src" / "gp100mods" / "data"


def test_only_pictures_of_effects():
    strange = [p.name for p in (DATA / "effect_art").iterdir() if not re.fullmatch(r"f\d_(\d+|unknown)\.png", p.name)]
    assert strange == []
