"""The balance a player has set in Equalizer APO (or Peace, which writes its files), for gp100mods.fast_windows: an exclusive stream passes by that program.

Only what makes a side louder or softer is read (`Preamp`, for the device and channel it stands under). Filters are not done here, only reported."""
from __future__ import annotations

import re
import sys
from pathlib import Path

FILTERS = ("filter", "graphiceq", "convolution", "copy", "delay", "loudnesscorrection", "vstplugin")
CONDITIONS = ("if", "elseif", "else", "endif", "stage")               # a program of its own: better nothing than half of it
SIDES = {"l": (0,), "1": (0,), "r": (1,), "2": (1,), "all": (0, 1)}
KEY = r"SOFTWARE\EqualizerAPO"


class _Unclear(Exception):
    pass


def folder(device: str) -> Path | None:
    """Where its files are, if it is installed and switched on for this output (the system's id)."""
    if sys.platform != "win32":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY + r"\Child APOs" + "\\" + device.rsplit(".", 1)[-1]):
            pass
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY) as key:
            return Path(winreg.QueryValueEx(key, "ConfigPath")[0])
    except OSError:
        return None


def _meant(pattern: str, device: str) -> bool:
    """Every word of one of the alternatives is in the device's name or id."""
    return any(words and all(w == "all" or w in device for w in words) for words in (p.lower().split() for p in pattern.split(";")))


def _read(path: Path, device: str, db: list, depth: int = 0) -> bool:
    ours, sides, filters = True, (0, 1), False
    if depth > 8:
        raise _Unclear
    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        name, colon, value = line.partition(":")
        name, value = name.strip().lower(), value.strip()
        if not colon or name.startswith("#"):
            continue
        if name in CONDITIONS:
            raise _Unclear
        if name == "device":
            ours = _meant(value, device)
        elif not ours:
            continue
        elif name == "channel":
            sides = tuple({side for word in value.lower().split() for side in SIDES.get(word, ())})
        elif name == "include":
            filters |= _read(path.parent / value, device, db, depth + 1)
        elif name == "preamp":
            number = re.match(r"[-+]?\d+(?:[.,]\d+)?", value)
            if number:
                for side in sides:
                    db[side] += float(number[0].replace(",", "."))
        elif name.split()[0] in FILTERS and sides:
            filters |= not re.match(r"off\b", value, re.I)
    return filters


def balance(device: str, name: str, where: Path | None = None) -> tuple[float, float, bool]:
    """(factor of the left side, of the right side, whether there are filters too) for the output with this id and name."""
    where, db = where or folder(device), [0.0, 0.0]
    if where is None:
        return 1.0, 1.0, False
    try:
        filters = _read(where / "config.txt", f"{name} {device}".lower(), db)
    except FileNotFoundError:
        return 1.0, 1.0, False
    except (OSError, _Unclear):
        return 1.0, 1.0, True
    left, right = (10 ** (min(20.0, x) / 20) for x in db)
    return left, right, filters
