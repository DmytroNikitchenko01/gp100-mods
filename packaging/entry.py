"""PyInstaller entry point for the GP-100 Boot Animation app."""
import sys
from pathlib import Path

if sys.platform == "linux" and hasattr(sys, "_MEIPASS"):
    # sounddevice only looks for a PortAudio installed on the system: point it to the copy shipped in the app.
    import ctypes.util
    _shipped = Path(sys._MEIPASS) / "libportaudio.so.2"
    _find = ctypes.util.find_library
    if _shipped.exists():
        ctypes.util.find_library = lambda name: str(_shipped) if name == "portaudio" else _find(name)

if "--listen" in sys.argv:                # the app starts itself a second time to play the pedal's sound (gp100mods/listen.py)
    from gp100mods.listen import main
    raise SystemExit(main(sys.argv[sys.argv.index("--listen") + 1:]))

from gp100mods.app.main import run  # noqa: E402

raise SystemExit(run())
