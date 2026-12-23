"""The colors of the pedal's screen: pick a theme, see its screens (drawn by the firmware itself)."""
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QWidget

from gp100mods import screen_themes
from gp100mods.i18n import tr

from .theme import C
from .widgets import Card, label

PICTURES = Path(screen_themes.__file__).parent / "data" / "screen_themes"
COLUMNS = 3                    # fits the column of the smallest window
SETTING = "options/screen_theme"
TILE = "play-stomp"
SCREENS = (("edit", tr("Edit")), ("tuner-a2", tr("Tuner")))      # shown in full size below the tiles


def picture(theme_id: str, screen: str) -> QPixmap:
    return QPixmap(str(PICTURES / f"{theme_id}-{screen}.png"))


class ScreenThemeCard(Card):
    changed = Signal(str)

    def __init__(self, settings):
        super().__init__(tr("Screen theme"))
        self.settings = settings
        self.buttons = {}
        self.body.addWidget(label(tr("The colors of the pedal's screen. To change them later, generate and install the firmware again."),
                                  role="small"))
        tiles = QWidget()
        grid = QGridLayout(tiles)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        group = QButtonGroup(self)
        for i, theme in enumerate(screen_themes.THEMES):
            b = QToolButton()
            b.setText(theme.name)
            b.setToolTip(theme.description)
            b.setAccessibleName(f"{theme.name}: {theme.description}")
            b.setCheckable(True)
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setIcon(QIcon(picture(theme.id, TILE).scaled(180, 144, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
            b.setIconSize(QSize(90, 72))
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.setMinimumWidth(100)                                 # its own minimum is a little too wide for three
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(f"QToolButton {{ background: {C['raised']}; color: {C['muted']}; border: 2px solid transparent; border-radius: 8px; padding: 6px 2px; }}"
                            f"QToolButton:hover {{ color: {C['text']}; border-color: {C['border']}; }}"
                            f"QToolButton:focus {{ border-color: {C['muted']}; }}"
                            f"QToolButton:checked {{ color: {C['text']}; border-color: {C['accent']}; }}")
            b.toggled.connect(lambda on, t=theme.id: on and self._chosen(t))
            group.addButton(b)
            grid.addWidget(b, i // COLUMNS, i % COLUMNS)
            self.buttons[theme.id] = b
        for column in range(COLUMNS):
            grid.setColumnStretch(column, 1)
        self.body.addWidget(tiles)

        self.about = label("", role="small")
        self.body.addWidget(self.about)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.screens = []
        for _name, what in SCREENS:
            shot = QLabel()
            shot.setFixedSize(160, 128)
            shot.setAccessibleName(tr("{name} screen", name=what))
            row.addWidget(shot)
            self.screens.append(shot)
        row.addStretch(1)
        self.body.addLayout(row)

        saved = settings.value(SETTING, screen_themes.DEFAULT, type=str)
        self.set_theme(saved if saved in self.buttons else screen_themes.DEFAULT)

    def theme(self) -> str:
        return next(id for id, b in self.buttons.items() if b.isChecked())

    def set_theme(self, theme_id: str):
        self.buttons[theme_id].setChecked(True)

    def _chosen(self, theme_id: str):
        self.about.setText(screen_themes.BY_ID[theme_id].description)
        for shot, (name, _what) in zip(self.screens, SCREENS):
            shot.setPixmap(picture(theme_id, name))
        self.settings.setValue(SETTING, theme_id)
        self.changed.emit(theme_id)
