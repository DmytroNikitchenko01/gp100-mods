"""Draws the pictures of the screen themes in the app (src/gp100mods/data/screen_themes/) with the firmware's own renderer.

After a host build (make host-check), from the repository root, with PySide6 installed:
    PYTHONPATH=src QT_QPA_PLATFORM=offscreen python firmware/opengp100/sources/tools/theme_previews.py <host build directory>
"""
import subprocess
import sys
import tempfile
from pathlib import Path

from PySide6.QtGui import QGuiApplication, QImage

from gp100mods import screen_themes

SCREENS = ("play-stomp", "edit", "tuner-a2")
SOURCES = Path(__file__).resolve().parents[1]
OUT = SOURCES.parents[2] / "src/gp100mods/data/screen_themes"


def main(build: Path) -> None:
    QGuiApplication([])
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tool = Path(tmp) / "dump_screens"
        subprocess.run(["gcc", "-I.", f"-I{build}/generated", "tools/dump_screens.c", "app/starter_preset.c",
                        str(build / "libgp100_core.a"), "-lm", "-o", str(tool)], cwd=SOURCES, check=True)
        for theme in screen_themes.THEMES:
            subprocess.run([str(tool), tmp, screen_themes.pack(theme).hex()], check=True)
            for screen in SCREENS:
                body = (Path(tmp) / f"{screen}.ppm").read_bytes().split(b"\n", 3)[3]
                image = QImage(body, 160, 128, 160 * 3, QImage.Format_RGB888).convertToFormat(QImage.Format_Indexed8)
                image.save(str(OUT / f"{theme.id}-{screen}.png"))


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
