"""PyInstaller entry point for the GP-100 Boot Animation app."""
import sys

if "--listen" in sys.argv:                # the app starts itself a second time to play the pedal's sound (gp100mods/listen.py)
    from gp100mods.listen import main
    raise SystemExit(main(sys.argv[sys.argv.index("--listen") + 1:]))

from gp100mods.app.main import run  # noqa: E402

raise SystemExit(run())
