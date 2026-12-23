"""How large everything is drawn. Many laptops have a dense screen and a system that still says 100 %: then the app looks tiny.
Qt takes the factor from the environment before the application exists, but the screen is known only after; so the factor of the last start is
tried first, and when the screen asks for another one the program starts itself again, before a window is shown."""
from __future__ import annotations

import os
import subprocess
import sys

from .widgets import app_settings

SETTING, LAST, AUTO = "interface_scale", "interface_scale_last", 0
VARIABLE, AGAIN = "QT_SCALE_FACTOR", "GP100_SCALED"
CHOICES = (AUTO, 100, 120, 140, 160, 180)
ROOMY, LEAST = (1370, 850), (1040, 640)          # the room the app likes to have, and the least it can live with


def wanted(width: int, height: int, setting: int = AUTO) -> int:
    """Per cent for a screen with this much room at 100 %. Never so large that the window does not fit."""
    fits = min(width / LEAST[0], height / LEAST[1]) * 100
    if setting != AUTO:
        return int(max(100, min(setting, fits // 5 * 5)))
    return int(max(100, min(160, (min(width / ROOMY[0], height / ROOMY[1]) * 100 + 1) // 5 * 5)))


def before() -> bool:
    """Before QApplication. False = somebody else has set the factor, which is respected."""
    if os.environ.get(VARIABLE) and not os.environ.get(AGAIN):
        return False
    if not os.environ.get(AGAIN):
        os.environ[VARIABLE] = str(app_settings().value(LAST, 100, int) / 100)
    return True


def start_again(args: list):
    """This program anew, in place of this one."""
    if getattr(sys, "frozen", False) and sys.platform != "win32":           # the package has put its own libraries first; it does so again
        before = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        os.environ.pop("LD_LIBRARY_PATH", None)
        if before:
            os.environ["LD_LIBRARY_PATH"] = before
    if sys.platform == "win32":                                             # execv takes a path with a space apart there
        subprocess.Popen(args)
        os._exit(0)
    os.execv(sys.executable, args)


def after(app):
    """With QApplication: was the factor right for the screen where the window will open? If not, start again (once)."""
    used = round(float(os.environ.pop(VARIABLE, "1")) * 100)                # programs that this one starts must not get it
    again = os.environ.pop(AGAIN, None)
    room = app.primaryScreen().availableGeometry()
    right = wanted(round(room.width() * used / 100), round(room.height() * used / 100), app_settings().value(SETTING, AUTO, int))
    if right == used or again:
        return
    s = app_settings()
    s.setValue(LAST, right)
    s.sync()
    os.environ[VARIABLE], os.environ[AGAIN] = str(right / 100), "1"
    args = [sys.executable, *sys.argv[1:]] if getattr(sys, "frozen", False) else [sys.executable, *sys.orig_argv[1:]]
    start_again(args)
