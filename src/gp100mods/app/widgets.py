"""Small reusable pieces: cards, the pedal-screen preview, form rows."""
from __future__ import annotations

import unicodedata
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QRegularExpression, QSettings, QSize, Qt
from PySide6.QtGui import QMovie, QRegularExpressionValidator
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QRadioButton, QSlider, QVBoxLayout, QWidget)

from gp100mods.bootanim import format as F
from gp100mods.i18n import tr, trn


def label(text="", role=None, muted=False, wrap=True) -> QLabel:
    lb = QLabel(text)
    lb.setWordWrap(wrap)
    if role:
        lb.setProperty("role", role)
    if muted:
        lb.setProperty("muted", True)
    return lb


PAGE_WIDTH = 1180          # the build pages stop growing here and sit in the middle of a wider window


def centred(widget, width=PAGE_WIDTH) -> QHBoxLayout:
    """A row that lets `widget` fill up to `width` and keeps it in the middle of anything wider."""
    widget.setMaximumWidth(width)
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.addStretch(1)
    row.addWidget(widget, 1000)
    row.addStretch(1)
    return row


class Card(QFrame):
    """A rounded panel with an optional small-caps title; add content with .body (a QVBoxLayout)."""

    def __init__(self, title: str | None = None):
        super().__init__()
        self.setObjectName("card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 18)
        outer.setSpacing(10)
        self.title = None
        if title:
            self.title = QLabel(title.upper())
            self.title.setObjectName("cardTitle")
            outer.addWidget(self.title)
        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        outer.addLayout(self.body)

    def make_foldable(self, key: str, open_: bool = True):
        """A click on the title hides or shows the content (`part`). Remembered in the app's settings under `key`; `open_` = until then."""
        name, outer = self.title.text(), self.layout()
        self.part = QWidget()
        outer.removeItem(self.body)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.part.setLayout(self.body)
        self.title.hide()
        self.fold = QPushButton()
        self.fold.setProperty("fold", True)
        self.fold.setProperty("card", True)
        self.fold.setCursor(Qt.PointingHandCursor)
        outer.addWidget(self.fold)
        outer.addWidget(self.part)

        def show(on):
            self.part.setVisible(on)
            self.fold.setText(("▾   " if on else "▸   ") + name)

        def clicked():
            on = self.part.isHidden()
            show(on)
            app_settings().setValue(key, on)
        self.fold.clicked.connect(clicked)
        show(app_settings().value(key, open_, type=bool))

    def set_warn(self, on: bool):
        self.setProperty("warn", on)
        self.style().unpolish(self)
        self.style().polish(self)


def option(button, about: str) -> QVBoxLayout:
    """A radio button or a check box with its description right below its text."""
    column = QVBoxLayout()
    column.setSpacing(4)
    column.addWidget(button)
    text = label(about, role="small")
    text.setIndent(26 if isinstance(button, QRadioButton) else 30)       # the box and its gap, see theme.py
    column.addWidget(text)
    return column


class _NoWheel:
    def wheelEvent(self, e):
        e.ignore()                        # scrolling the page must not change a value on the way past


class NoWheelComboBox(_NoWheel, QComboBox):
    pass


class NoWheelDoubleSpinBox(_NoWheel, QDoubleSpinBox):
    pass


class NoWheelSlider(_NoWheel, QSlider):
    pass


def form_row(text: str, widget: QWidget, width: int = 120) -> QWidget:
    row = QWidget()
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(12)
    lb = QLabel(text)
    lb.setProperty("muted", True)
    lb.setFixedWidth(width)
    lay.addWidget(lb)
    lay.addWidget(widget, 1)
    return row


PEDAL_TEXT = QRegularExpression("[ -~]*")            # what the pedal can store and show: printable ASCII
PEDAL_TEXT_HINT = tr("The pedal can show only Latin letters, digits and signs.")


def pedal_text(text: str) -> str:
    """`text` with what the pedal cannot show left out ("Café" becomes "Cafe")."""
    plain = unicodedata.normalize("NFKD", text)
    return " ".join("".join(c for c in plain if " " <= c <= "~").split())


def pedal_name_box(text: str = "", length: int = 11) -> QLineEdit:
    """A text box that takes only what the pedal can store. `inputRejected` tells when something was refused."""
    box = QLineEdit(text)
    box.setMaxLength(length)
    box.setValidator(QRegularExpressionValidator(PEDAL_TEXT, box))
    return box


def ask_pedal_name(parent, title: str, question: str, text: str, length: int) -> str | None:
    """Ask for a name until the pedal can show it (None = cancelled)."""
    note = ""
    while True:
        text, ok = QInputDialog.getText(parent, title, question + note, text=text)
        if not ok:
            return None
        text = text.strip()
        if text and len(text) <= length and PEDAL_TEXT.match(text).capturedLength() == len(text):
            return text
        note = "\n" + (trn(length, "Give it a name (1 to {n} characters).", "Give it a name (1 to {n} characters).")
                       if not text or len(text) > length else PEDAL_TEXT_HINT)


def ask_save_path(parent, title: str, start: str, file_filter: str, ending: str) -> str:
    """The name to save under ("" = cancelled). Linux file dialogs give the name as it was typed: a missing ending is added here, and
    then this app has to ask about replacing a file, because the dialog asked about the name without it."""
    while True:
        path, _ = QFileDialog.getSaveFileName(parent, title, start, file_filter)
        if not path or path.lower().endswith(ending):
            return path
        path += ending
        if not Path(path).exists() or QMessageBox.question(
                parent, tr("Replace file"), tr("{file} already exists. Replace it?", file=Path(path).name),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            return path
        start = path


def app_settings() -> QSettings:
    """The app's settings (Windows: the registry). The format is named explicitly so the tests can switch to files: the registry
    cannot be redirected to a test folder."""
    return QSettings(QSettings.defaultFormat(), QSettings.UserScope, "gp100-mods", "firmware-builder")


class PreviewScreen(QLabel):
    """The animation at 2x inside a dark bezel, like the pedal's display."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(F.WIDTH * 2 + 28, F.HEIGHT * 2 + 28)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("background:#050607; border:2px solid #2f3440; border-radius:14px; color:#5b6272;")
        self.movie = None
        self.show_text(tr("No animation"))

    def show_text(self, text):
        self._stop()
        self.setText(text)

    def _stop(self):
        if self.movie:
            self.movie.stop()
            self.movie.deleteLater()
            self.movie = None

    def play(self, gif_bytes: bytes):
        self._stop()
        self.movie = QMovie(self)
        data = QBuffer(self.movie)                  # from memory: a temp file stays locked on Windows while the movie has it open
        data.setData(gif_bytes)
        data.open(QIODevice.ReadOnly)
        self.movie.setDevice(data)
        self.movie.setScaledSize(QSize(F.WIDTH * 2, F.HEIGHT * 2))
        self.setMovie(self.movie)
        self.movie.start()
