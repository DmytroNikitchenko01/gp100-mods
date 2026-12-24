"""The pedal's drum machine from the computer."""
import re
from pathlib import Path

from fake_og import FakeOg
from gp100mods.editor import protocol as P

SOURCES = Path(__file__).resolve().parent.parent / "firmware" / "opengp100" / "sources"


def test_the_names_and_groups_are_the_pedals():
    screen = (SOURCES / "ui" / "screens" / "drum_screen.c").read_text(encoding="utf-8")
    names = lambda table: re.findall(r'"([^"]+)"', screen.split(table, 1)[1].split("};")[0])          # noqa: E731
    assert [n for _, n in P.STYLES] == names("style_names[") and len(P.STYLES) == 100
    assert list(P.GENRES) == names("genre_names[")
    first = re.search(r"rhythm_genre_first_styles.*?= \{(.*?)\}", (SOURCES / "protocol/midi/sysex/vendor_sysex_performance.c").read_text(), re.S).group(1)
    genres = [g for g, _ in P.STYLES]
    assert [genres.index(g) for g in P.GENRES] == [int(n) for n in re.findall(r"\d+", first.replace("u", ""))]


def test_drums_are_set_and_read():
    pedal = FakeOg()
    c = P.Client(pedal)
    assert c.drums() == {"on": False, "style": 11, "tempo": 120, "volume": 50, "from_preset": True}
    c.set_drums(on=True, style=28, tempo=187, volume=80)
    assert c.drums() == {"on": True, "style": 28, "tempo": 187, "volume": 80, "from_preset": True}
    assert pedal.calls[-3] == ("cc", 59, 0)                  # it starts when the rhythm is chosen, not before
    c.set_drums(on=False)
    assert not c.drums()["on"] and c.drums()["style"] == 28
