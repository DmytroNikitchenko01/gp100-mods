"""GP-100 Firmware Builder: build OpenGP100 (bundled new firmware), update the pedal over USB and edit its presets."""
from __future__ import annotations

import hashlib
import os
import struct
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QSize, QThreadPool, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QHBoxLayout, QMainWindow, QMessageBox, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from gp100mods import __version__, pedal, update_check, update_file, valeton
from gp100mods.bootanim.encode import IMAGE_EXT, VIDEO_EXT
from gp100mods.bundle import load_manifest

from . import theme
from .errors import ErrorReporter
from .look import app_icon, help_button, nav_icon, update_icon
from .pages import OpenGP100Page, StockPage
from .editor_page import EditorPage
from .update_page import UpdatePage
from .widgets import Card, app_settings, label
from .workers import Job

_ARGV: list = []
SHOW_STOCK_MODS = False        # the "Original firmware + mods" page (pages.StockPage) is hidden; True brings it back
STOCK_PAGE = 1
UPDATE_PAGE, EDITOR_PAGE = 2, 3
BUILD_PAGES = (0, STOCK_PAGE)  # the pages that need Valeton's file, so the ones that show the banner about it
START_SIZE, MIN_SIZE = QSize(1080, 780), QSize(1040, 600)
WINDOW_FRAME = 40              # room for the title bar, which is not part of the window's own size


def start_size(available: QSize) -> QSize:
    """The size to open with on a screen with this much room (a Full HD laptop at 150 % has about 1280x670)."""
    return QSize(available.width(), available.height() - WINDOW_FRAME).boundedTo(START_SIZE).expandedTo(MIN_SIZE)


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
        side.setFixedWidth(196)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(12, 20, 12, 14)
        sv.setSpacing(6)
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
        for text in ("OpenGP100", "Original firmware + mods", "Update pedal", "Editor"):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setProperty("nav", True)
            b.setIcon(nav_icon(("build", "build", "update", "edit")[len(self.nav_buttons)]))
            b.setIconSize(QSize(20, 20))
            self.nav.addButton(b)
            sv.addWidget(b)
            self.nav_buttons.append(b)
        self.nav_buttons[STOCK_PAGE].setVisible(SHOW_STOCK_MODS)
        sv.addStretch(1)
        self.status = label("", role="small")
        sv.addWidget(self.status)
        self.change = QPushButton("Change…")
        self.change.setProperty("link", True)
        self.change.clicked.connect(self.pick_valeton)
        sv.addWidget(self.change)
        sv.addWidget(label(f"Version {__version__}", role="small"))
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
        cv.addWidget(self.banner)
        self.stack = QStackedWidget()
        self.og = OpenGP100Page(self.settings, lambda: self.valeton_parts, self.firmwares)
        self.stock = StockPage(self.settings, lambda: self.valeton_parts)
        self.update_page = UpdatePage(self.settings, lambda: self.valeton_parts,
                                      lambda: valeton.cache_file(self.valeton_dir, self.profile))
        self.update_page.busyChanged.connect(self._pedal_busy)
        self.og.generated.connect(self.update_page.set_package)
        self.og.installRequested.connect(self._install_file)
        self.stack.addWidget(self.og)
        self.stack.addWidget(self.stock)
        self.stack.addWidget(self.update_page)
        self.editor_page = EditorPage()
        self.editor_page.updateRequested.connect(lambda: self.show_page(UPDATE_PAGE))
        self.stack.addWidget(self.editor_page)
        cv.addWidget(self.stack, 1)
        outer.addWidget(content, 1)

        for i, b in enumerate(self.nav_buttons):
            b.clicked.connect(lambda _=False, i=i: self.show_page(i))
        self.show_page(int(self.settings.value("page", 0)))
        self._refresh_valeton()
        theme.keyboard_focus(self)
        content.setFocus()                                  # else the first button would show the keyboard's border at the start
        self.setMinimumSize(MIN_SIZE)
        self.resize(start_size(self.screen().availableGeometry().size()))
        self._check_for_update()

    def _check_for_update(self):
        """One quiet background check; the button appears only if there is something newer."""
        job = Job(0, lambda _progress: update_check.latest_newer(__version__))
        job.signals.done.connect(self._update_found)
        self._update_job = job                           # keeps the signal object alive until it reports
        QThreadPool.globalInstance().start(job)

    def _update_found(self, _job_id, tag):
        if tag:
            self.update_link.setText(f" {tag} available")
            self.update_link.show()

    def _pedal_busy(self, busy: bool):
        """While the pedal is being written nothing else may talk to it, and the Editor would explain its state wrongly."""
        self.change.setEnabled(not busy)
        editor = self.nav_buttons[EDITOR_PAGE]
        editor.setEnabled(not busy)
        editor.setToolTip("Wait until the pedal update is finished" if busy else "")
        self.editor_page.set_blocked(busy)

    def _install_file(self, path):
        self.update_page.set_package(path)
        self.show_page(UPDATE_PAGE)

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
        self.change.setVisible(ok)
        if ok:
            self.status.setText(f"✔ {self.profile.name} loaded")
        else:
            self.status.setText("Official firmware not loaded yet")
            self.banner_text.setText("You need Valeton's official V2.1 update file. The official GP-100 app can download it. It "
                                     "stays on this computer.")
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

    # ---- drag and drop: what a file is for depends on its kind and on the visible page
    @staticmethod
    def _dropped(e) -> list:
        """The files and folders of this computer that are being dragged (a link from a browser is not one)."""
        return [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile() and Path(u.toLocalFile()).exists()]

    def dragEnterEvent(self, e):
        if self._dropped(e) and not self.update_page.busy:
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = self._dropped(e)
        if paths and not self.update_page.busy:
            self.drop_files(paths)

    def drop_files(self, paths):
        page, first = self.stack.currentWidget(), paths[0]
        kind = first.suffix.lower()
        if page is self.editor_page:
            if not page.drop_file(first):
                self._not_here(first, "The Editor takes NAM captures (.nam) and cabinet IRs (.wav).")
        elif kind == ".bin":
            self._drop_bin(first)
        elif page is self.update_page:
            self._not_here(first, "Update pedal takes firmware files (.bin). To put back a backup, click Restore…")
        elif kind == ".prst" and page is self.og:
            page.add_preset_files([str(p) for p in paths if p.suffix.lower() == ".prst"])
        elif first.is_dir() or kind in IMAGE_EXT | VIDEO_EXT:
            page.media.set_media(str(first))
        else:
            self._not_here(first, "This page takes presets (.prst), a GIF, video or image for the boot animation, and the official "
                                  "firmware file (.bin).")

    def _not_here(self, path, text):
        QMessageBox.information(self, "This file cannot be used here", f"{path.name}\n\n{text}")

    def _drop_bin(self, path):
        """The official file and the ones made here have the same ending and the same size: look inside."""
        try:
            data = path.read_bytes()
        except OSError as e:
            QMessageBox.warning(self, "Could not read the file", str(e))
            return
        if hashlib.sha256(data).hexdigest() == self.profile.sha256:
            self.set_valeton(str(path))
            return
        try:
            ours = bool(update_file.split_schema(update_file.section0_of(data))[1])
        except (ValueError, KeyError, IndexError, TypeError, struct.error):          # not a firmware file at all
            ours = False
        if self.stack.currentWidget() is self.update_page and (ours or self.valeton_parts is not None):
            self.update_page.set_package(path)
        elif ours:
            self._not_here(path, "This is a finished OpenGP100 firmware. Drop it on the Update pedal page to install it.")
        else:
            self.set_valeton(str(path))                       # explains itself when it is not the official file

    def closeEvent(self, e):
        if self.update_page.busy:                             # closing now would interrupt writing to the pedal
            QMessageBox.warning(self, "The pedal is being updated", "Wait until the operation is finished before closing.")
            e.ignore()
            return
        if not self._may_lose_edits():
            e.ignore()
            return
        self.og.media.cancel()                                # nobody waits for these results any more
        self.stock.media.cancel()
        super().closeEvent(e)

    def _may_lose_edits(self) -> bool:
        """Ask about preset changes that are not saved. "Save" closes the window later, once the pedal has said that it saved them."""
        page = self.editor_page
        if not page.unsaved():
            return True
        box = QMessageBox(QMessageBox.Question, "Unsaved changes",
                          f"Preset {page.slot_badge.text()} has changes that are not saved on the pedal. They are lost when you change "
                          "the preset or switch the pedal off.",
                          QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, self)
        box.button(QMessageBox.Discard).setText("Close without saving")
        answer = box.exec()
        if answer == QMessageBox.Save:
            page.save_and(self.close)
        return answer == QMessageBox.Discard


def run(argv=None):
    global _ARGV
    argv = list(argv or sys.argv)
    selftest = "--selftest" in argv
    _ARGV = [a for a in argv if a != "--selftest"]        # Qt keeps pointers into argv: it must outlive the app
    app = QApplication(_ARGV)
    reporter = ErrorReporter()
    if not selftest:                                   # the self-test has nobody to click a message away: it must just fail
        reporter.install()
    pictures = tempfile.TemporaryDirectory(prefix="gp100mods-theme-")      # the style's small icons, needed until the app ends
    theme.apply(app, Path(pictures.name))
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
        QTimer.singleShot(300, app.quit)
    code = app.exec()
    # Tear down in Qt's order: window (and its movies/timers) first, the QApplication last.
    QThreadPool.globalInstance().waitForDone()
    w.close()
    w.deleteLater()
    app.processEvents()
    del w
    reporter.remove()
    pictures.cleanup()
    return code


if __name__ == "__main__":
    sys.exit(run())
