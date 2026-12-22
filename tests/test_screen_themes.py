"""Color themes for the pedal's screen: the stored form, the built-in colors, and that every theme can be read."""
import re
import struct
import zlib
from pathlib import Path

import pytest

from gp100mods import features, screen_themes as T, update_file as U
from test_bundle import parts, store          # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "firmware/opengp100/sources/ui"


def test_the_default_theme_is_the_firmwares_own_look():
    enum = re.findall(r"^    GP100_UI_COLOR_(\w+)(?: = 0)?,", (UI / "ui_palette.h").read_text(), re.M)
    assert tuple(n.lower() for n in enum) == T.COLORS
    built_in = dict(re.findall(r"\[GP100_UI_COLOR_(\w+)\]\s*= GP100_UI_RGB565\(([\d, ]+)\)", (UI / "ui_palette.c").read_text()))
    for name, color in zip(T.COLORS, T.BY_ID[T.DEFAULT].colors):
        assert T.rgb565(color) == T.rgb565(tuple(map(int, built_in[name.upper()].split(",")))), name


def test_a_stored_theme_fills_the_free_part_of_the_block():
    data = T.pack(T.BY_ID["ocean"])
    assert len(data) == T.BLOCK_BYTES == features.BLOCK_BYTES - features.THEME_OFFSET
    assert data[:2] == b"T1" and struct.unpack("<I", data[-4:])[0] == zlib.crc32(data[:-4])
    assert T.block_for(T.DEFAULT) == T.block_for("no such theme") == b"\xff" * 48
    for theme in T.THEMES:
        assert T.read_block(T.block_for(theme.id)) == theme.id
        assert features.parse_block(features.build_block(5, T.block_for(theme.id))) == 5
    assert T.read_block(data[:10] + b"\0" + data[11:]) is None


def _contrast(a, b):
    def light(color):
        v = [c / 255 / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in color]
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("theme", T.THEMES, ids=lambda t: t.id)
def test_every_theme_can_be_read(theme):
    for ground in ("background", "panel", "control"):
        assert _contrast(theme.color("foreground"), theme.color(ground)) >= 4.5, ground
        assert _contrast(theme.color("accent"), theme.color(ground)) >= 3, ground
    assert _contrast(theme.color("muted"), theme.color("background")) >= 3
    for name in T.COLORS:
        if name.startswith("mode_") or name in ("success", "danger", "playback", "selection"):
            assert _contrast(theme.color(name), theme.color("background")) >= 3, name     # text on it, or it on the background
    for screen in ("play-stomp", "edit", "tuner-a2"):
        assert (ROOT / f"src/gp100mods/data/screen_themes/{theme.id}-{screen}.png").is_file()


def test_the_update_file_carries_the_theme(store, parts):          # noqa: F811
    sec0 = bytearray(store[1].load())
    with pytest.raises(ValueError, match="no screen themes"):
        U.compose(bytes(sec0), parts, None, flags=0, theme="ocean")
    plain = U.compose(bytes(sec0), parts, None, flags=3)
    assert U.compose(bytes(sec0), parts, None, flags=3, theme=T.DEFAULT) == plain          # the usual look changes nothing
    sec0[100:120] = b"GP100-SCREEN-THEME-1"
    out = U.section0_of(U.compose(bytes(sec0), parts, None, flags=3, theme="ocean"))
    assert features.read(out) == 3 and features.read_theme(out) == T.pack(T.BY_ID["ocean"])
