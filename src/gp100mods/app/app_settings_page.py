"""How the app itself looks and behaves: theme, language, practice."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QCheckBox, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from gp100mods import i18n, listen
from gp100mods.i18n import tr
from gp100mods.music import audio

from . import last_minutes, scale, theme
from .menu_order import MenuRows
from .learn_widgets import InstrumentBox, Segments, button, heading, scrolled
from .theme import C
from .widgets import Card, app_settings, label, option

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
        v.setContentsMargins(0, 0, 0, 0)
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
        card.body.addLayout(option(self.home, tr("Otherwise it opens on the page you used last.")))
        self.remember = QCheckBox(tr("Turn on “Remember my playing” every time"))
        self.remember.setChecked(s.value(last_minutes.ALWAYS, False, type=bool))
        self.remember.toggled.connect(lambda on: app_settings().setValue(last_minutes.ALWAYS, on))
        if listen.POSSIBLE:                                      # as its button in the bar below
            card.body.addLayout(option(self.remember, tr("Otherwise it stays as you left it. While it is on the pedal has a little less power for effects.")))
        v.addWidget(card)

        card = self.menu_card = Card(tr("Menu on the left"))
        card.body.addWidget(label(tr("Drag the pages into your order and untick the ones you do not use. Home, Firmware and App settings are "
                                     "always there, and a page that is not in the menu still opens from Home."), role="small"))
        names = (tr("Effects"), tr("Tabs"), tr("Learn"), tr("Effect builder"), tr("Pedal settings"))
        from .main import MENU_CHOICES             # main imports this module
        self.menu_rows = MenuRows(dict(zip(MENU_CHOICES, names)), self.studio.window.menu_order)
        self.menu_rows.moved.connect(lambda order: self.studio.window.set_menu_order(order))
        self.menu_boxes = self.menu_rows.boxes
        for key, box in self.menu_boxes.items():
            box.setChecked(s.value(key, True, type=bool))
            box.toggled.connect(lambda on, key=key: self.studio.window.show_in_menu(key, on))
        card.body.addWidget(self.menu_rows, 0, Qt.AlignLeft)
        reset = button(tr("Reset"), lambda: self.studio.window.reset_menu(), link=True)
        reset.setStyleSheet("padding: 2px 0 2px 35px;")          # under the tick boxes
        card.body.addWidget(reset, 0, Qt.AlignLeft)
        v.addWidget(card)

        card = Card(tr("Practice"))
        self._row(card, tr("Instrument"), InstrumentBox(studio))
        self.channel = Segments([(audio.AUTO, tr("Find it")), (audio.LEFT, tr("Left")), (audio.RIGHT, tr("Right")), (audio.BOTH, tr("Both"))],
                                s.value("practice/channel", audio.AUTO, str))
        self.channel.changed.connect(lambda v_: app_settings().setValue("practice/channel", v_))
        self._row(card, tr("The app listens to this side"), self.channel)
        self.strict = Segments([(90, tr("Relaxed")), (60, tr("Normal")), (35, tr("Strict"))], s.value("practice/tolerance", 60, int))
        self.strict.changed.connect(lambda v_: app_settings().setValue("practice/tolerance", v_))
        self._row(card, tr("Timing is marked"), self.strict)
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
        self.area = scrolled(inner)
        out.addWidget(self.area)

    def show_menu_card(self):
        def go():                                                # once the page has its size
            self.area.verticalScrollBar().setValue(self.menu_card.mapTo(self.area.widget(), QPoint(0, 0)).y())
        QTimer.singleShot(0, self, go)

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
