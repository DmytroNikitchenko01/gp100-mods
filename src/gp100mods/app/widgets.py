"""Small reusable pieces: cards, the pedal-screen preview, form rows."""
from __future__ import annotations

from PySide6.QtCore import QBuffer, QIODevice, QSettings, QSize, Qt
from PySide6.QtGui import QMovie
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from gp100mods.bootanim import format as F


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
        if title:
            t = QLabel(title.upper())
            t.setObjectName("cardTitle")
            outer.addWidget(t)
        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        outer.addLayout(self.body)

    def set_warn(self, on: bool):
        self.setProperty("warn", on)
        self.style().unpolish(self)
        self.style().polish(self)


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
        self.show_text("No animation")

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
