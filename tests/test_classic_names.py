"""The "Classic" effect names: chosen when the firmware is built, and the app shows what the pedal shows."""
import re
import struct
from pathlib import Path

from gp100mods import features
from gp100mods.editor import model, protocol

SOURCES = Path(__file__).resolve().parents[1] / "firmware" / "opengp100" / "sources"
FAMILIES = ("pre_fx", "distortion", "amplifier", "noise_reduction", "cabinet", "equalizer", "modulation", "delay", "reverb")


def test_the_flag_is_a_new_bit_and_the_firmware_uses_the_same():
    others = (features.STARTER_PRESET, features.FINE_MASTER_VOLUME, features.NO_LIVE_PREVIEW, features.LEFT_HOLD_TAP_TEMPO,
              features.PATCH_BPM_DEFAULT)
    assert features.CLASSIC_NAMES not in others
    header = (SOURCES / "app" / "feature_flags.h").read_text(encoding="utf-8")
    assert re.search(r"GP100_FEATURE_CLASSIC_NAMES\s+\(1u << 5\)", header) and features.CLASSIC_NAMES == 1 << 5
    assert features.parse_block(features.build_block(features.CLASSIC_NAMES)) == features.CLASSIC_NAMES
    assert features.supports_classic_names(b"..GP100-CLASSIC-NAMES-1..".ljust(features.REL, b"\0"))
    assert not features.supports_classic_names(bytes(features.REL))


def test_the_app_and_the_firmware_have_the_same_classic_names():
    source = (SOURCES / "audio" / "effects" / "effect_catalog.c").read_text(encoding="utf-8")
    cat = model.catalog()
    checked = 0
    for family, name in enumerate(FAMILIES):
        table = re.search(r"classic_%s_names\[\] = \{(.*?)\};" % name, source, re.S).group(1)
        index = 0
        for key, value in re.findall(r'(?:\[(\w+)\]\s*=\s*)?"((?:[^"\\]|\\.)*)"', table):
            effect = cat._by_index.get((family, index)) if not key else None
            if effect is not None and effect.old_name:
                assert effect.old_name == value, (name, index)
                checked += 1
            index += 1
    assert checked > 60


def test_labels_follow_the_pedal():
    cat = model.catalog()
    green = next(e for e in cat.effects(1) if e.name == "Ibanez TS-808")
    try:
        assert (cat.label(green), cat.short_label(green)) == ("Ibanez TS-808", "TS808")
        cat.classic = True
        assert (cat.label(green), cat.short_label(green)) == ("Green OD", "Green")      # as the card of 0.5.5 had it
        assert green.name == "Ibanez TS-808"                                           # what the app matches by stays
        assert cat.matches(green, "green od") and cat.matches(green, "ts808")
        assert "Ibanez TS-808" in cat.about(green)
    finally:
        cat.classic = False


def test_hello_says_which_names():
    def hello(version, *names):
        client = protocol.Client.__new__(protocol.Client)
        reply = bytes([version, 16, 64, 4]) + struct.pack("<H", 200) + bytes([0, 0, 0, *names])
        client._call = lambda *_args: reply
        return client.hello().get("classic_names", False)

    assert hello(14, 1) is True
    assert hello(14, 0) is False
    assert hello(14) is False           # a firmware from before the choice does not send the byte
    assert hello(10) is False


def test_classic_lists_are_sorted_like_the_pedal():
    cat = model.catalog()
    try:
        cat.classic = True
        for title, effects in cat.shelves()[:-1]:
            names = [cat.label(e).lower() for e in effects]
            assert names == sorted(names), title
    finally:
        cat.classic = False
