"""The first page: what one can do here, what one did last, and the pedal."""
from __future__ import annotations

import threading

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from gp100mods import pedal
from gp100mods.editor.protocol import PROTOCOL_VERSION
from gp100mods.fxbuilder import library
from gp100mods.i18n import tr
from gp100mods.music.exercises import BY_ID

from . import theme
from .editor_page import LAST_PRESET, SEEN
from .learn_widgets import button, percent, scrolled
from .look import Dot, nav_icon
from .theme import C
from .widgets import Card, app_settings, label

LOOK_MS = 2000


class Choice(QFrame):
    """A card that is one big button."""
    clicked = Signal()

    def __init__(self, title: str, text: str, icon: str = "", big=True):
        super().__init__()
        self.setObjectName("card")
        self.setProperty("choice", True)
        self.setAttribute(Qt.WA_Hover)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        row = QHBoxLayout(self)
        row.setContentsMargins(*((20, 16, 18, 16) if big else (14, 11, 14, 11)))
        row.setSpacing(18)
        self.kind, self.picture = icon, QLabel()
        if icon:
            row.addWidget(self.picture, 0, Qt.AlignVCenter)
            self.draw()
        texts = QVBoxLayout()
        texts.setSpacing(3)
        self.title, self.text = label("", role="h2" if big else "strong"), label("", role="small")
        texts.addStretch(1)
        texts.addWidget(self.title)
        texts.addWidget(self.text)
        texts.addStretch(1)
        row.addLayout(texts, 1)
        self.show_texts(title, text)

    def show_texts(self, title, text):
        self.title.setText(title)
        self.text.setText(text)
        self.setAccessibleName(title)

    def draw(self):
        if self.kind:
            self.picture.setPixmap(nav_icon(self.kind, 80).pixmap(QSize(36, 36), self.devicePixelRatioF(), QIcon.Normal, QIcon.On))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(e)


class HomePage(QWidget):
    _looked = Signal(str)

    def __init__(self, studio, editor, look=pedal.kind):
        super().__init__()
        self.studio, self.window_, self.editor, self.look = studio, studio.window, editor, look
        self.kind, self._looking, self.why = pedal.NONE, False, ""
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 10, 0)
        v.setSpacing(14)
        v.addWidget(label(tr("What do you want to do?"), role="h1"))

        self.install = Card()
        self.install.setProperty("choice", "main")
        row = QHBoxLayout()
        row.setSpacing(18)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        texts.addWidget(label(tr("Put OpenGP100 on your pedal"), role="h2"))
        self.install_text = label("", role="small")
        texts.addWidget(self.install_text)
        row.addLayout(texts, 1)
        self.install_btn = button(tr("Install OpenGP100"), self._install, primary=True)
        row.addWidget(self.install_btn)
        self.install.body.addLayout(row)
        v.addWidget(self.install)

        grid = QGridLayout()
        grid.setSpacing(14)
        self.choices = []
        for i, (title, text, icon, go) in enumerate((
                (tr("Play with effects"), tr("Choose a preset, turn its knobs, add pedals and amps."), "edit", "show_effects"),
                (tr("Play a song"), tr("Open a tab, slow it down and play along."), "tabs", "show_tabs"),
                (tr("Learn"), tr("Exercises, scales and chords. The app listens and tells you how it went."), "practice", "show_learning"),
                (tr("Make your own effect"), tr("Connect blocks, hear it at once, send it to the pedal."), "fx", "show_builder"))):
            c = Choice(title, text, icon)
            c.clicked.connect(getattr(self.window_, go))
            grid.addWidget(c, i // 2, i % 2)
            self.choices.append(c)
        v.addLayout(grid)

        self.again_title = label(tr("CONTINUE WHERE YOU LEFT OFF"), role="caps")
        v.addSpacing(6)
        v.addWidget(self.again_title)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.preset, self.practised, self.effect = (Choice("", "", big=False) for _ in range(3))
        self.preset.clicked.connect(self._open_preset)
        self.practised.clicked.connect(lambda: self.window_.practise_again(self.entry))
        self.effect.clicked.connect(self._open_effect)
        for c in (self.preset, self.practised, self.effect):
            row.addWidget(c, 1)
        v.addLayout(row)

        v.addSpacing(6)
        v.addWidget(label(tr("YOUR PEDAL"), role="caps"))
        card = Card()
        row = QHBoxLayout()
        row.setSpacing(10)
        self.dot = Dot()
        row.addWidget(self.dot, 0, Qt.AlignVCenter)
        self.state = label("", role="strong", wrap=False)
        row.addWidget(self.state)
        self.state_note = label("", role="small")
        row.addWidget(self.state_note, 1)
        self.backup_btn = button(tr("Back up…"), self.window_.back_up)
        self.build_btn = button(tr("Build firmware"), lambda: self.window_.show_page(0))
        self.pedal_btn = button(tr("Pedal settings"), self.window_.show_pedal)
        for b in (self.backup_btn, self.build_btn, self.pedal_btn):
            row.addWidget(b)
        card.body.addLayout(row)
        v.addWidget(card)
        v.addStretch(1)
        out = QVBoxLayout(self)
        out.setContentsMargins(0, 0, 0, 0)
        out.addWidget(scrolled(inner))

        self._looked.connect(self._saw)
        self.timer = QTimer(self)
        self.timer.setInterval(LOOK_MS)
        self.timer.timeout.connect(self._look)
        editor.pedalState.connect(self._pedal_state)
        editor.presetRemembered.connect(self._show_last)
        theme.changed.signal.connect(self._draw)
        self._show_last()
        self._show_pedal()

    def showEvent(self, e):
        super().showEvent(e)
        self._show_last()
        self._show_pedal()
        self._look()
        self.timer.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.timer.stop()

    def _draw(self):
        for c in self.choices:
            c.draw()
        self._show_pedal()

    # ---- the pedal
    def _pedal_state(self, _ok, why):
        self.why = why
        self._show_pedal()

    def _look(self):
        """What is on the cable, only by its name: the port belongs to the Effects page's connection."""
        if self.editor.connected_ok or self._looking:
            return
        self._looking = True

        def ask():
            try:
                kind = self.look()
            except Exception:                                 # noqa: BLE001 - no MIDI library, no permission: the Firmware page explains it
                kind = pedal.OTHER
            try:
                self._looked.emit(kind)
            except RuntimeError:                              # the window is gone
                pass
        threading.Thread(target=ask, daemon=True).start()

    def _saw(self, kind):
        self._looking, self.kind = False, kind
        self._show_pedal()

    def _show_pedal(self):
        ok = self.editor.connected_ok
        kind = pedal.OPENGP100 if ok else self.kind
        older = ok and self.editor.protocol < PROTOCOL_VERSION
        self.dot.set_color(C["warn"] if older else C["ok"] if ok else C["muted"] if kind == pedal.NONE else C["warn"])
        self.state.setText(tr("Connected") if ok else tr("Not connected") if kind == pedal.NONE else
                           {pedal.STOCK: tr("Valeton's firmware"), pedal.RECOVERY: tr("Recovery mode")}.get(kind, tr("Connecting…")))
        self.state_note.setText(
            tr("Its OpenGP100 is older than this app: some things need a newer one.") if older else
            tr("OpenGP100, new enough for everything in this app") if ok else
            tr("Connect the GP-100 by USB and switch it on. This page notices it by itself.") if kind == pedal.NONE else
            "" if kind in (pedal.STOCK, pedal.RECOVERY) else self.why)
        for b in (self.backup_btn, self.pedal_btn):
            b.setEnabled(ok)
        bare = kind in (pedal.STOCK, pedal.RECOVERY)
        self.install.setVisible(bare or kind == pedal.NONE and not app_settings().value(SEEN, False, type=bool))
        self.install_text.setText(
            tr("Your pedal runs Valeton's own firmware. The effects, the tuner and the editing in this app need OpenGP100. Going back is possible at any "
               "time.") if kind == pedal.STOCK else
            tr("Your pedal waits in recovery mode for a firmware.") if kind == pedal.RECOVERY else
            tr("The effects, the tuner and the editing in this app need this free firmware. The app builds it and installs it over USB; going back to "
               "Valeton's own is possible at any time."))

    def _install(self):
        self.window_.show_page(self.window_.install_page())

    # ---- what was there last
    def _show_last(self):
        slot, name = app_settings().value(LAST_PRESET + "/slot", -1, int), app_settings().value(LAST_PRESET + "/name", "", str)
        self.slot = slot
        self.preset.show_texts(name or tr("(no name)"), tr("Preset {slot}", slot=f"{slot + 1:02d}"))
        self.preset.setVisible(slot >= 0)
        self.entry = next((h for h in reversed(self.studio.history) if h.get("kind") != "exercise" or h["id"] in BY_ID), None)
        if self.entry is not None:
            exercise = self.entry.get("kind") == "exercise"
            best = max((h["overall"] for h in self.studio.history if h["id"] == self.entry["id"] and h.get("overall") is not None), default=None)
            self.practised.show_texts(tr(self.entry["title"]) if exercise else self.entry["title"],
                                      (tr("Exercise") if exercise else tr("Song")) +
                                      ("  ·  " + tr("best {result}", result=percent(best)) if best is not None else ""))
        self.practised.setVisible(self.entry is not None)
        try:
            mine = sorted(library.my_effects(library.my_dir()), key=lambda e: e.path.stat().st_mtime)
        except OSError:
            mine = []
        self.own = next((e for e in reversed(mine) if not e.error), None)
        if self.own is not None:
            self.effect.show_texts(self.own.name, tr("Your effect"))
        self.effect.setVisible(self.own is not None)
        self.again_title.setVisible(slot >= 0 or self.entry is not None or self.own is not None)

    def _open_preset(self):
        self.window_.show_effects()
        self.editor.go_to_preset(self.slot)

    def _open_effect(self):
        self.window_.show_builder()
        self.window_.open_effect(self.own)
