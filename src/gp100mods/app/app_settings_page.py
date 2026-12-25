"""How the app itself looks and behaves: theme, language, practice."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QCheckBox, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from gp100mods import i18n
from gp100mods.i18n import tr
from gp100mods.music import audio

from . import scale, theme
from .learn_widgets import InstrumentBox, Segments, button, heading, scrolled
from .pedal_page import SliderRow
from .studio import TO_PEDAL, TO_SYSTEM
from .theme import C
from .widgets import Card, app_settings, label

HOME_ALWAYS = "home/always"          # setting: start on Home, not on the page used last


class ThemeTile(QWidget):
    """A small picture of the window in the colours of a theme."""
    clicked = Signal(str)

    def __init__(self, id_: str):
        super().__init__()
        self.id = id_
        self.name, self.c, self.family = theme.THEMES[id_]
        self.setFixedHeight(112)
        self.setMinimumWidth(150)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(tr(self.name))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.id)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(self.id)
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        chosen, c = theme.current() == self.id, self.c
        box = QRectF(2, 2, self.width() - 4, 82)
        p.setPen(QPen(QColor(C["accent"] if chosen else C["text"] if self.hasFocus() else C["border"]), 2.5 if chosen else 1))
        p.setBrush(QColor(c["bg"]))
        p.drawRoundedRect(box, 9, 9)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c["sidebar"]))
        p.drawRoundedRect(QRectF(5, 5, 34, 76), 6, 6)
        for i in range(4):
            p.setBrush(QColor(c["accent"] if i == 0 else c["off"]))
            p.drawRoundedRect(QRectF(11, 14 + 12 * i, 22, 4), 2, 2)
        p.setBrush(QColor(c["card"]))
        p.drawRoundedRect(QRectF(46, 12, self.width() - 58, 34), 5, 5)
        room = (self.width() - 74) / 6
        for i in range(6):
            p.setBrush(QColor(self.family[(0, 1, 2, 5, 6, 7)[i]]))
            p.drawRoundedRect(QRectF(54 + i * room, 20, room - 5, 18), 3, 3)
        p.setBrush(QColor(c["text"]))
        p.drawRoundedRect(QRectF(46, 55, 44, 4), 2, 2)
        p.setBrush(QColor(c["muted"]))
        p.drawRoundedRect(QRectF(46, 64, 62, 4), 2, 2)
        p.setBrush(QColor(c["accent"]))
        p.drawRoundedRect(QRectF(self.width() - 50, 56, 36, 14), 4, 4)
        p.setPen(QColor(C["text"] if chosen else C["muted"]))
        p.drawText(QRectF(4, 88, self.width() - 8, 20), Qt.AlignLeft | Qt.AlignVCenter, ("✓ " if chosen else "") + tr(self.name))


THEME_NAMES = [tr("Stage"), tr("Midnight"), tr("Surf"), tr("Velvet"), tr("Tweed"), tr("Daylight")]


class AppSettingsPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio, s = studio, app_settings()
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 6, 0)
        v.setSpacing(14)
        v.addLayout(heading(tr("App settings")))
        card = Card(tr("Theme"))
        grid = QGridLayout()
        grid.setSpacing(12)
        self.tiles = []
        for i, id_ in enumerate(theme.THEMES):
            t = ThemeTile(id_)
            t.clicked.connect(self._theme)
            grid.addWidget(t, i // 3, i % 3)
            self.tiles.append(t)
        card.body.addLayout(grid)
        v.addWidget(card)

        card = Card(tr("Language"))
        row = QHBoxLayout()
        self.language = Segments(list(i18n.LANGUAGES.items()), i18n.language())
        self.language.changed.connect(self._language)
        row.addWidget(self.language)
        row.addStretch(1)
        card.body.addLayout(row)
        self.language_note = label("", role="small")
        self.language_note.hide()
        card.body.addWidget(self.language_note)
        v.addWidget(card)

        card = Card(tr("Size of the interface"))
        row = QHBoxLayout()
        self.size = Segments([(n, tr("By the screen") if n == scale.AUTO else f"{n}%") for n in scale.CHOICES], s.value(scale.SETTING, scale.AUTO, int))
        self.size.changed.connect(self._size)
        row.addWidget(self.size)
        row.addStretch(1)
        card.body.addLayout(row)
        self.size_note = label(tr("The size changes when you open the app the next time."), role="small")
        self.size_note.hide()
        card.body.addWidget(self.size_note)
        v.addWidget(card)

        card = Card(tr("When the app opens"))
        self.home = QCheckBox(tr("Start on Home every time"))
        self.home.setChecked(s.value(HOME_ALWAYS, False, type=bool))
        self.home.toggled.connect(lambda on: app_settings().setValue(HOME_ALWAYS, on))
        card.body.addWidget(self.home)
        card.body.addWidget(label(tr("Otherwise it opens on the page you used last."), role="small"))
        v.addWidget(card)

        card = Card(tr("Effect builder"))
        self.builder = QCheckBox(tr("Show it in the menu on the left"))
        self.builder.setChecked(s.value("menu/effect_builder", True, type=bool))
        self.builder.toggled.connect(lambda on: self.studio.window.show_builder_in_menu(on))
        card.body.addWidget(self.builder)
        card.body.addWidget(label(tr("Effects of your own, wired from blocks. It also opens from “Make your own effect…” in the window that adds "
                                     "an effect."), role="small"))
        v.addWidget(card)

        card = Card(tr("Practice"))
        self._row(card, tr("Instrument"), InstrumentBox(studio))
        self.output = Segments([(TO_PEDAL, tr("The pedal")), (TO_SYSTEM, tr("This computer"))], s.value("practice/output", TO_PEDAL, str))
        self.output.changed.connect(lambda v_: app_settings().setValue("practice/output", v_))
        self._row(card, tr("Metronome, examples and tabs play on"), self.output)
        self.channel = Segments([(audio.AUTO, tr("Find it")), (audio.LEFT, tr("Left")), (audio.RIGHT, tr("Right")), (audio.BOTH, tr("Both"))],
                                s.value("practice/channel", audio.AUTO, str))
        self.channel.changed.connect(lambda v_: app_settings().setValue("practice/channel", v_))
        self._row(card, tr("The app listens to this side"), self.channel)
        self.strict = Segments([(90, tr("Relaxed")), (60, tr("Normal")), (35, tr("Strict"))], s.value("practice/tolerance", 60, int))
        self.strict.changed.connect(lambda v_: app_settings().setValue("practice/tolerance", v_))
        self._row(card, tr("Timing is marked"), self.strict)
        self.volume = SliderRow(tr("Volume of practice sounds"), 0, 100, "%")
        self.volume.set(studio.percent())
        self.volume.changed.connect(studio.set_volume)
        studio.volumeChanged.connect(lambda: self.volume.set(studio.percent()))
        card.body.addWidget(self.volume)
        row = QHBoxLayout()
        self.delay = label("", role="small")
        row.addWidget(self.delay, 1)
        self.forget = button(tr("Measure again"), self._forget)
        row.addWidget(self.forget)
        card.body.addLayout(row)
        v.addWidget(card)
        v.addStretch(1)
        out = QVBoxLayout(self)
        out.setContentsMargins(0, 0, 0, 0)
        out.addWidget(scrolled(inner))

    @staticmethod
    def _row(card, title, widget):
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(label(title, role="strong", wrap=False))
        row.addStretch(1)
        row.addWidget(widget)
        card.body.addLayout(row)

    def _theme(self, id_):
        app_settings().setValue("theme", id_)
        theme.set_theme(QApplication.instance(), id_)
        for t in self.tiles:
            t.update()

    def _language(self, id_):
        """The texts are built into the pages, so the language changes with the next start."""
        app_settings().setValue("language", id_)
        self.language_note.setText({"en": "The app will be in English when you open it the next time.",
                                    "ru": "Приложение будет на русском, когда вы откроете его в следующий раз."}[id_])
        self.language_note.setVisible(id_ != i18n.language())

    def _size(self, percent):
        app_settings().setValue(scale.SETTING, percent)
        self.size_note.show()

    def _forget(self):
        app_settings().remove("practice/delay")
        app_settings().remove("tabs/delay")
        self._show_delay()

    def _show_delay(self):
        s = app_settings()
        known = s.contains("practice/delay")
        self.forget.setVisible(known)
        self.delay.setText(tr("The sound takes {ms} ms through the pedal and the computer. This is taken out of your timing.",
                              ms=round(1000 * s.value("practice/delay", 0.0, float)))
                           if known else tr("The delay of the equipment is measured in your first good session and taken out of your timing."))

    def showEvent(self, e):
        self._show_delay()
        super().showEvent(e)
