"""The two sides of the pedal's USB recording: one of them can be borrowed to hear the guitar without effects."""
from __future__ import annotations

from gp100mods.editor import protocol

from .widgets import app_settings

BORROWED = "practice/borrowed_side"           # in the app's settings while a side is dry only for us: a crash must not leave it so
SETTLE_S = .65                                # the pedal stores a setting up to half a second later, and is silent for that moment


def give_back(client) -> bool:
    """If a side is still borrowed (the app crashed, the cable came out), let it record the effects again. True = it was."""
    name = app_settings().value(BORROWED, "", str)
    if name:
        if name in protocol.SETTINGS:
            client.set_setting(name, protocol.EFFECT)
        app_settings().remove(BORROWED)
    return bool(name)


def dry_side(settings: dict) -> int | None:
    """Which recorded channel is the guitar without effects: 0 left, 1 right, None = neither."""
    for side, name in enumerate(("usb_left", "usb_right")):
        if settings.get(name) == protocol.DRY:
            return side
    return None
