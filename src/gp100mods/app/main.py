"""GP-100 Firmware Builder: build OpenGP100 (bundled new firmware), update the pedal over USB and edit its presets."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QSize, QThreadPool, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QHBoxLayout, QMainWindow, QMessageBox, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from gp100mods import __version__, pedal, update_check, valeton
from gp100mods.bundle import load_manifest

from . import theme
from .look import app_icon, help_button, nav_icon, update_icon
from .pages import OpenGP100Page, StockPage
from .editor_page import EditorPage
from .fx_page import FxPage
from .update_page import UpdatePage
from .widgets import Card, app_settings, centred, label
from .workers import Job

_ARGV: list = []
SHOW_STOCK_MODS = False        # the "Original firmware + mods" page (pages.StockPage) is hidden; True brings it back
STOCK_PAGE = 1
SIDEBAR_WIDTH, SIDEBAR_NARROW = 196, 60
BUILD_PAGES = (0, STOCK_PAGE)  # the pages that need Valeton's file, so the ones that show the banner about it


class MainWindow(QMainWindow):
    def __init__(self, firmwares=None, valeton_dir=None, profile=valeton.V21):
        super().__init__()
        self.valeton_dir, self.profile = valeton_dir, profile
        self.setWindowTitle("GP-100 Firmware Builder")
        self.setAcceptDrops(True)
        self.settings = app_settings()
        self.firmwares = load_manifest() if firmwares is None else firmwares
        self.valeton_parts = valeton.load(self.valeton_dir, self.profile)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---- sidebar
        side = QWidget()
        side.setObjectName("sidebar")
        self.side = side
        sv = QVBoxLayout(side)
        sv.setSpacing(6)
        self.collapse_btn = QPushButton()
        self.collapse_btn.setProperty("nav", True)
        self.collapse_btn.clicked.connect(lambda: self.set_collapsed(not self.collapsed))
        sv.addWidget(self.collapse_btn)
        brand = label("GP-100", wrap=False)
        brand.setObjectName("brand")
        brand.setIndent(12)
        sv.addWidget(brand)
        sub = label("Firmware Builder", role="small")
        sub.setIndent(12)
        sv.addWidget(sub)
        sv.addSpacing(18)
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        self.nav_buttons = []
        self.nav_texts = ("OpenGP100", "Original firmware + mods", "Update pedal", "Editor", "Effect builder")
        for text in self.nav_texts:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setProperty("nav", True)
            b.setIcon(nav_icon(("build", "build", "update", "edit", "fx")[len(self.nav_buttons)]))
            b.setIconSize(QSize(20, 20))
            self.nav.addButton(b)
            sv.addWidget(b)
            self.nav_buttons.append(b)
        self.nav_buttons[STOCK_PAGE].setVisible(SHOW_STOCK_MODS)
        sv.addStretch(1)
        self.settings_btn = QPushButton("Settings")         # one Settings window for every tab (pedal settings, Pedal memory)
        self.settings_btn.setProperty("nav", True)
        self.settings_btn.setIcon(nav_icon("settings"))
        self.settings_btn.setIconSize(QSize(20, 20))
        self.settings_btn.clicked.connect(lambda: self.editor_page.open_settings(self))
        sv.addWidget(self.settings_btn)
        sv.addSpacing(10)
        self.status = label("", role="small")
        sv.addWidget(self.status)
        self.change = QPushButton("Change…")
        self.change.setProperty("link", True)
        self.change.clicked.connect(self.pick_valeton)
        sv.addWidget(self.change)
        self.version = label(f"Version {__version__}", role="small")
        sv.addWidget(self.version)
        self.side_texts = (brand, sub, self.status, self.version)     # hidden while the bar is narrow
        self.update_link = QPushButton(" ")             # shown only when GitHub has a newer release (see _check_for_update)
        self.update_link.setObjectName("updateLink")
        self.update_link.setIcon(update_icon())
        self.update_link.setIconSize(QSize(18, 18))
        self.update_link.setCursor(Qt.PointingHandCursor)
        self.update_link.setToolTip("Open the latest release on GitHub")
        self.update_link.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(update_check.RELEASES_URL)))
        self.update_link.hide()
        sv.addWidget(self.update_link)
        outer.addWidget(side)

        # ---- content
        content = QWidget()
        cv = QVBoxLayout(content)
        cv.setContentsMargins(24, 20, 20, 20)
        cv.setSpacing(16)
        self.banner = Card()
        self.banner.set_warn(True)
        row = QHBoxLayout()
        row.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(label("Add the official Valeton firmware to start (only once)", role="strong"))
        self.banner_text = label("", role="small")
        texts.addWidget(self.banner_text)
        row.addLayout(texts, 1)
        self.banner_help = help_button("")
        row.addWidget(self.banner_help)
        self.banner_btn = QPushButton("Select file…")
        self.banner_btn.setProperty("primary", True)
        self.banner_btn.clicked.connect(self.pick_valeton)
        row.addWidget(self.banner_btn)
        self.banner.body.addLayout(row)
        cv.addLayout(centred(self.banner))
        self.stack = QStackedWidget()
        self.og = OpenGP100Page(self.settings, lambda: self.valeton_parts, self.firmwares)
        self.stock = StockPage(self.settings, lambda: self.valeton_parts)
        self.update_page = UpdatePage(self.settings, lambda: self.valeton_parts,
                                      lambda: valeton.cache_file(self.valeton_dir, self.profile))
        self.update_page.busyChanged.connect(lambda busy: self.change.setEnabled(not busy))
        self.stack.addWidget(self.og)
        self.stack.addWidget(self.stock)
        self.stack.addWidget(self.update_page)
        self.editor_page = EditorPage()
        self.stack.addWidget(self.editor_page)
        self.fx_page = FxPage(self.editor_page)
        self.stack.addWidget(self.fx_page)
        cv.addWidget(self.stack, 1)
        outer.addWidget(content, 1)

        for i, b in enumerate(self.nav_buttons):
            b.clicked.connect(lambda _=False, i=i: self.show_page(i))
        self.show_page(int(self.settings.value("page", 0)))
        self.update_tag = ""
        self.collapsed = False
        self.set_collapsed(self.settings.value("sidebar/collapsed", False, type=bool))
        QShortcut(QKeySequence("Ctrl+B"), self, activated=lambda: self.set_collapsed(not self.collapsed))
        self._refresh_valeton()
        self.resize(1080, 780)
        self.setMinimumSize(1040, 680)
        if (saved := self.settings.value("window/geometry")) is not None:
            self.restoreGeometry(saved)                         # size, place and maximized, as it was closed
        self._check_for_update()

    def _check_for_update(self):
        """One quiet background check; the button appears only if there is something newer."""
        job = Job(0, lambda _progress: update_check.latest_newer(__version__))
        job.signals.done.connect(self._update_found)
        self._update_job = job                           # keeps the signal object alive until it reports
        QThreadPool.globalInstance().start(job)

    def _update_found(self, _job_id, tag):
        if tag:
            self.update_tag = tag
            self.set_collapsed(self.collapsed)
            self.update_link.show()

    def set_collapsed(self, on):
        """The left bar as icons only (Ctrl+B or the arrow at its top); remembered."""
        self.collapsed = bool(on)
        self.settings.setValue("sidebar/collapsed", self.collapsed)
        self.side.setFixedWidth(SIDEBAR_NARROW if on else SIDEBAR_WIDTH)
        self.side.layout().setContentsMargins(8 if on else 12, 12, 8 if on else 12, 14)
        for w in self.side_texts:
            w.setVisible(not on)
        self.change.setVisible(not on and self.valeton_parts is not None)
        for b, text in zip([*self.nav_buttons, self.settings_btn], [*self.nav_texts, "Settings"]):
            b.setText("" if on else text)
            b.setToolTip(text if on else "")
        self.collapse_btn.setText("»" if on else "«")
        self.collapse_btn.setToolTip("Show the names (Ctrl+B)" if on else "Narrow this bar (Ctrl+B)")
        if self.update_tag:
            self.update_link.setText("" if on else f" {self.update_tag} available")
            self.update_link.setToolTip(f"{self.update_tag} available: open the latest release on GitHub")

    def show_page(self, i):
        hidden = i == STOCK_PAGE and not SHOW_STOCK_MODS     # also a page remembered from an older version
        i = i if 0 <= i < self.stack.count() and not hidden else 0
        self.stack.setCurrentIndex(i)
        self.banner.setVisible(self.valeton_parts is None and i in BUILD_PAGES)
        self.nav_buttons[i].setChecked(True)
        self.settings.setValue("page", i)

    # ---- the user's own official Valeton firmware
    def _refresh_valeton(self):
        ok = self.valeton_parts is not None
        self.banner.setVisible(not ok and self.stack.currentIndex() in BUILD_PAGES)
        self.change.setVisible(ok and not self.collapsed)
        if ok:
            self.status.setText(f"✔ {self.profile.name} loaded")
        else:
            self.status.setText("Official firmware not loaded yet")
            self.banner_text.setText(f"{self.profile.name} update file, unmodified. It stays on this computer.")
            self.banner_help.setToolTip(
                "<div style='width:300px'>To protect your pedal, this app only builds on top of the unmodified official update file "
                "(the official GP-100 app can download it). Other versions or modified files are refused. Valeton's files are "
                "never included in this app.</div>")
        self.og.refresh()
        self.stock.refresh()
        self.update_page.refresh()

    def pick_valeton(self):
        p, _ = QFileDialog.getOpenFileName(self, f"Official {self.profile.name}", self.settings.value("valeton_dir", ""),
                                           "Firmware (*.bin);;All files (*)")
        if p:
            self.set_valeton(p)

    def set_valeton(self, path):
        try:
            self.valeton_parts = valeton.import_official(path, self.valeton_dir, self.profile)
        except valeton.NotOfficialError as e:
            QMessageBox.warning(self, "Wrong firmware file", str(e))
            return
        except OSError as e:
            QMessageBox.warning(self, "Could not read the file", str(e))
            return
        self.settings.setValue("valeton_dir", str(Path(path).parent))
        self._refresh_valeton()

    # ---- drag and drop: a .bin is the official firmware, anything else is an animation for the visible page
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        urls = e.mimeData().urls()
        if not urls:
            return
        p = urls[0].toLocalFile()
        if self.update_page.busy:
            return
        page = self.stack.currentWidget()
        if page is self.update_page:                          # a .bin here is the official file or the one to install
            if p.lower().endswith(".bin"):
                if Path(p).stat().st_size == self.profile.size and self.valeton_parts is None:
                    self.set_valeton(p)
                else:
                    page.set_package(p)
        elif p.lower().endswith(".bin"):
            self.set_valeton(p)
        else:
            page.media.set_media(p)

    def closeEvent(self, e):
        if self.update_page.busy:                             # closing now would interrupt writing to the pedal
            QMessageBox.warning(self, "The pedal is being updated", "Wait until the operation is finished before closing.")
            e.ignore()
            return
        self.settings.setValue("window/geometry", self.saveGeometry())
        super().closeEvent(e)


def run(argv=None):
    global _ARGV
    argv = list(argv or sys.argv)
    selftest = "--selftest" in argv
    _ARGV = [a for a in argv if a != "--selftest"]        # Qt keeps pointers into argv: it must outlive the app
    app = QApplication(_ARGV)
    theme.apply(app, Path(tempfile.mkdtemp(prefix="gp100mods-theme-")))
    app.setDesktopFileName("GP100FirmwareBuilder")   # Wayland matches the icon through the .desktop file of this name
    app.setWindowIcon(app_icon())                      # every window and dialog inherits it
    w = MainWindow()
    w.show()
    if selftest:                                       # used by the packaging CI: window builds, encoder imports, exit 0
        import imageio_ffmpeg
        imageio_ffmpeg.get_ffmpeg_exe()
        pedal.updater()                                # the USB updater (and its MIDI library) must be packaged
        if sys.platform in ("win32", "darwin"):
            import rtmidi                              # noqa: F401
        for fw in w.firmwares:                         # every bundled firmware must be present and match its checksum
            fw.load()
        print(f"selftest ok: {len(w.firmwares)} bundled firmware(s): " + ", ".join(f.id for f in w.firmwares))
        if not w.firmwares and os.environ.get("GP100_REQUIRE_FIRMWARE"):
            return 3
        from ..fxbuilder import audition
        print(f"audition: engine {'ok' if audition.available() else 'MISSING'}, sound output {'ok' if audition.audio_output_available() else 'MISSING'}")
        if os.environ.get("GP100_REQUIRE_AUDITION") and not (audition.available() and audition.audio_output_available()):
            return 4                                   # the packaging builds must ship the effect builder's audition
        QTimer.singleShot(300, app.quit)
    code = app.exec()
    # Tear down in Qt's order: window (and its movies/timers) first, the QApplication last.
    QThreadPool.globalInstance().waitForDone()
    w.close()
    w.deleteLater()
    app.processEvents()
    del w
    return code


if __name__ == "__main__":
    sys.exit(run())
