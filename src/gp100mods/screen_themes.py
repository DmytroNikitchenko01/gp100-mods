"""Color themes for the pedal's screen, stored in the free part of the feature flags block (ui/ui_palette.h in the firmware).

A stored theme is "T1", 21 RGB565 colors in the order of COLORS, and the CRC-32 of all that: 48 bytes. No theme (0xFF) means the
firmware's built-in colors, which are the theme "midnight" here. The pictures in data/screen_themes/ are drawn by the firmware's own
renderer (firmware/opengp100/sources/tools/theme_previews.py): run it after a change here.
"""
import struct
import zlib
from dataclasses import dataclass

from .i18n import tr

COLORS = ("background", "foreground", "panel", "control", "track", "muted", "accent", "success", "danger", "playback",
          "mode_play", "mode_edit", "mode_chain", "mode_picker", "mode_save", "mode_global", "mode_tuner", "mode_drum", "mode_looper",
          "in_tune_zone", "selection")
MAGIC = b"T1"
BLOCK_BYTES = 48
DEFAULT = "midnight"


@dataclass(frozen=True)
class Theme:
    id: str
    name: str
    description: str
    colors: tuple          # 21 (r, g, b), in the order of COLORS

    def color(self, name: str) -> tuple:
        return self.colors[COLORS.index(name)]


def _theme(id, name, description, base, modes, zone, selection):
    colors = tuple((c >> 16, c >> 8 & 0xFF, c & 0xFF) for c in (*base, *modes, zone, selection))
    if len(colors) != len(COLORS):
        raise ValueError(f"theme {id}: {len(colors)} colors")
    return Theme(id, name, description, colors)


# base: background, foreground, panel, control, track, muted, accent, success, danger, playback
# modes: play, edit, signal chain, effect list, save, global, tuner, drum, looper
_MODES = (0x93DEA8, 0x6EAFF0, 0xFA9B3C, 0xBE96EB, 0xFF6E64, 0xAAB4BE, 0xF5E164, 0xEBA3C7, 0x73D5C2)

THEMES = (
    _theme("midnight", tr("Midnight"), tr("The usual look: dark grey with amber."),
           (0x14171B, 0xF6F4EB, 0x252B31, 0x303840, 0x444D55, 0x97A1A9, 0xFCC05E, 0x93DEA8, 0xFF8073, 0x88C5F3), _MODES, 0x224630, 0xFF4C4C),
    _theme("contrast", tr("High contrast"), tr("White and orange on pure black, easy to read from a distance."),
           (0x000000, 0xFFFFFF, 0x101418, 0x202830, 0x505860, 0xB0B8C0, 0xFFA820, 0x60F080, 0xFF6050, 0x60B8FF),
           (0x60F080, 0x60B0FF, 0xFF9020, 0xC890FF, 0xFF6050, 0xC0C8D0, 0xFFE840, 0xFF90C8, 0x40E8D0), 0x104820, 0xFF3030),
    _theme("daylight", tr("Daylight"), tr("Dark text on a light screen, for bright rooms and sun."),
           (0xF8F4E8, 0x181C20, 0xE0DCD0, 0xD0CCC0, 0xA8A498, 0x585C60, 0xA84800, 0x186830, 0xB01818, 0x1058A0),
           (0x186830, 0x1858A8, 0xA04800, 0x6838A0, 0xB01818, 0x485058, 0x705800, 0x982868, 0x006860), 0xA8D8B0, 0xD81818),
    _theme("terminal", tr("Green terminal"), tr("Green on black, like an old computer screen."),
           (0x000800, 0x98FFA8, 0x041C08, 0x083010, 0x185828, 0x50A868, 0x38FF60, 0xC0FFC8, 0xFF7850, 0x70F0C0),
           (0x58F078, 0x58D8A0, 0xB0E850, 0x80F0B8, 0xFF7850, 0x78B888, 0xD0F860, 0xA0E8A0, 0x58E8C8), 0x085018, 0xF0FF60),
    _theme("amber", tr("Amber terminal"), tr("Amber on brown, warm and calm."),
           (0x100800, 0xFFD890, 0x281800, 0x382408, 0x684818, 0xB88848, 0xFFA818, 0xF8F070, 0xFF6840, 0xFFC878),
           (0xF8E070, 0xFFC060, 0xFF9830, 0xF0B890, 0xFF6840, 0xC8A878, 0xFFE850, 0xF8A888, 0xE8D098), 0x584810, 0xFF5820),
    _theme("ocean", tr("Ocean"), tr("Deep blue with cyan."),
           (0x081420, 0xE8F4FC, 0x10283C, 0x183850, 0x305C78, 0x88A8C0, 0x50D0F0, 0x80E8B0, 0xFF8078, 0x80B8FF),
           (0x80E8B0, 0x68B0F8, 0xFFB060, 0xB8A0F8, 0xFF8078, 0xA0B8C8, 0xF0E070, 0xF0A8D0, 0x58D8D0), 0x105040, 0xFF6860),
    _theme("violet", tr("Violet"), tr("Purple with pink."),
           (0x181020, 0xF8F0FF, 0x2C2040, 0x403058, 0x605080, 0xA898C0, 0xFF80C8, 0x80F0A8, 0xFF7070, 0x90C0FF),
           (0x80F0A8, 0x80B8FF, 0xFFB060, 0xC8A0FF, 0xFF7070, 0xB8B0C8, 0xF0F080, 0xFF98D0, 0x80E0E0), 0x205038, 0xFF5868),
    _theme("stage", tr("Red stage"), tr("Dim red on black: your eyes stay used to a dark stage."),
           (0x080000, 0xFF8870, 0x200404, 0x300808, 0x601818, 0xB05040, 0xFF4830, 0xFFB890, 0xFFE070, 0xFF9070),
           (0xF87858, 0xF06850, 0xFF8840, 0xE07068, 0xFFE070, 0xC07868, 0xFFA850, 0xE86878, 0xE88870), 0x582010, 0xFFD060),
)
BY_ID = {t.id: t for t in THEMES}


def rgb565(color) -> int:
    r, g, b = color
    return (r & 0xF8) << 8 | (g & 0xFC) << 3 | b >> 3


def pack(theme: Theme) -> bytes:
    body = MAGIC + struct.pack(f"<{len(COLORS)}H", *(rgb565(c) for c in theme.colors))
    return body + struct.pack("<I", zlib.crc32(body))


def block_for(theme_id: str) -> bytes:
    """What goes into the update file. The usual look needs no theme: such a file is the same as before there were themes."""
    theme = BY_ID.get(theme_id, BY_ID[DEFAULT])
    return b"\xff" * BLOCK_BYTES if theme.id == DEFAULT else pack(theme)


def read_block(block: bytes) -> str | None:
    """The id of the stored theme, DEFAULT if there is none, None if it is none of ours."""
    if block[:2] != MAGIC:
        return DEFAULT
    return next((t.id for t in THEMES if pack(t) == bytes(block[:BLOCK_BYTES])), None)
