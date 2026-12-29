"""Build-time feature flags stored in a small reserved block of the firmware (see app/feature_flags.h in the firmware).

Layout (little-endian) at flash 0x1CBF00 = section-0 offset 0x14BF00: "GPFL", u16 version=1, u16 size=0x40, u32 flags, u32 ~flags,
then
the screen theme (48 bytes, screen_themes.py) or 0xFF. The complement makes a damaged or erased block read as "no flags". The app switches features on by writing the block.
"""
import re
import struct

MAGIC = b"GPFL"
VERSION = 1
BLOCK_BYTES = 0x40
THEME_OFFSET = 0x10
FLASH_OFFSET = 0x001CBF00
SLOT_BASE = 0x80000
REL = FLASH_OFFSET - SLOT_BASE                  # offset inside section 0

STARTER_PRESET = 1 << 0                         # offer the built-in "Starter" preset in slot P01 while it is empty
FINE_MASTER_VOLUME = 1 << 1                     # finer steps at the quiet end of MASTER  (audio_output.c)
NO_LIVE_PREVIEW = 1 << 2                        # the effect picker does not play the highlighted effect while browsing (feature_flags.c)

LEFT_HOLD_TAP_TEMPO = 1 << 3                    # holding the left footswitch in Play starts tap tempo (stock); off: it switches Patch/Stomp
PATCH_BPM_DEFAULT = 1 << 4                      # a new install starts with Global BPM off; without it Global BPM starts on (application.c)


CLASSIC_NAMES = 1 << 5                   # effects have the names they had until 0.5.5 (pedal and Editor)
NO_LOOPER = 1 << 7                       # the Looper cannot be opened (ui/ui_runtime.c)
NO_DRUMS = 1 << 8                        # the drum machine cannot be started
LOUD_COUNT_IN = 1 << 6                   # the looper counts in with the ride bell on every beat (rhythm_player.c)


def build_block(flags: int, theme: bytes = b"\xff" * (BLOCK_BYTES - THEME_OFFSET)) -> bytes:
    if len(theme) != BLOCK_BYTES - THEME_OFFSET:
        raise ValueError("a screen theme has 48 bytes")
    flags &= 0xFFFFFFFF
    return MAGIC + struct.pack("<HHII", VERSION, BLOCK_BYTES, flags, ~flags & 0xFFFFFFFF) + theme


def parse_block(block: bytes) -> int | None:
    """The flags, or None if there is no valid block (an old firmware, or a damaged block)."""
    if len(block) < BLOCK_BYTES or block[:4] != MAGIC:
        return None
    ver, size, flags, inv = struct.unpack_from("<HHII", block, 4)
    if ver != VERSION or size != BLOCK_BYTES or inv != (~flags & 0xFFFFFFFF):
        return None
    return flags


def read(section0: bytes) -> int | None:
    return parse_block(section0[REL:REL + BLOCK_BYTES])


def read_theme(section0: bytes) -> bytes:
    return section0[REL + THEME_OFFSET:REL + BLOCK_BYTES]


def supports(section0: bytes) -> bool:
    return read(section0) is not None


def supports_presets(section0: bytes) -> bool:
    """True if this OpenGP100 build can show factory presets from the update file (app/factory_presets.c carries this marker string)."""
    return b"GP100-FACTORY-PRESETS-1" in section0[:REL]


def firmware_version(section0: bytes) -> str | None:
    """The version of this OpenGP100 build (app/feature_flags.c carries it since live-edit protocol 15), None = it does not say."""
    found = re.search(rb"GP100-VERSION-(\d+(?:\.\d+){1,3})\0", section0[:REL])
    return found[1].decode("ascii") if found else None


def supports_fine_master(section0: bytes) -> bool:
    """True if this OpenGP100 build has the fine-MASTER switch (audio_output.c carries this marker string)."""
    return b"GP100-FINE-MASTER-1" in section0[:REL]


def supports_live_preview_switch(section0: bytes) -> bool:
    """True if this OpenGP100 build has the live-preview switch (app/feature_flags.c carries this marker string)."""
    return b"GP100-LIVE-PREVIEW-1" in section0[:REL]


def supports_left_hold_tap_tempo(section0: bytes) -> bool:
    """True if this OpenGP100 build has the left-hold tap tempo switch (app/feature_flags.c carries this marker string)."""
    return b"GP100-LEFT-HOLD-TAP-1" in section0[:REL]


def supports_global_bpm_default(section0: bytes) -> bool:
    """True if this OpenGP100 build has the Global BPM default switch (app/feature_flags.c carries this marker string)."""
    return b"GP100-GLOBAL-BPM-DEFAULT-1" in section0[:REL]


def supports_screen_theme(section0: bytes) -> bool:
    """True if this OpenGP100 build takes a screen theme from the update file (ui/ui_palette.c carries this marker string)."""
    return b"GP100-SCREEN-THEME-1" in section0[:REL]


def supports_loud_count_in(section0: bytes) -> bool:
    """True if this OpenGP100 build has the loud count-in (app/feature_flags.c carries this marker string)."""
    return b"GP100-LOUD-COUNT-IN-1" in section0[:REL]


def supports_leaving_out(section0: bytes) -> bool:
    """True if this OpenGP100 build can go without the Looper and the drums (app/feature_flags.c carries this marker string)."""
    return b"GP100-LEAVE-OUT-1" in section0[:REL]


def supports_classic_names(section0: bytes) -> bool:
    """True if this OpenGP100 build can show the old effect names (app/feature_flags.c carries this marker string)."""
    return b"GP100-CLASSIC-NAMES-1" in section0[:REL]
