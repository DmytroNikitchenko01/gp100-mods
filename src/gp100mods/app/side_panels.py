"""A page with panels at its sides that the player can make wider: drag the line between them. The widths are remembered."""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QSplitter, QWidget

from gp100mods.i18n import tr

from .widgets import app_settings


class SidePanels(QSplitter):
    """Panels keep their width when the window changes; the main part takes the rest. Add them from left to right."""

    def __init__(self, gap: int, settings=None):
        super().__init__(Qt.Horizontal)
        self.settings = settings if settings is not None else app_settings()
        self.panels = {}                                    # index -> [settings key, usual width, width the player wants]
        self.setHandleWidth(gap)
        self.setChildrenCollapsible(False)
        self.splitterMoved.connect(self._moved)

    def add_main(self, widget: QWidget, least: int = 0):
        if least:
            widget.setMinimumWidth(least)
        self.addWidget(widget)
        self.setStretchFactor(self.count() - 1, 1)
        self._dress()

    def add_panel(self, widget: QWidget, key: str, usual: int, least: int):
        widget.setMinimumWidth(least)
        saved = str(self.settings.value(key, usual))
        self.addWidget(widget)
        self.setStretchFactor(self.count() - 1, 0)
        self.panels[self.count() - 1] = [key, usual, max(least, int(saved)) if saved.isdigit() else usual]
        self._dress()

    def _dress(self):
        for i in range(1, self.count()):
            handle = self.handle(i)
            handle.setToolTip(tr("Drag to change the width. Double-click: as it was"))
            handle.removeEventFilter(self)
            handle.installEventFilter(self)

    def place(self):
        """The widths the player wants, as far as the window has room."""
        rest = self.width() - sum(self.handleWidth() for i in range(1, self.count()) if not self.widget(i).isHidden())
        rest -= sum(p[2] for i, p in self.panels.items() if not self.widget(i).isHidden())
        self.setSizes([self.panels[i][2] if i in self.panels else max(1, rest) for i in range(self.count())])

    def _moved(self, _pos, index):
        for i in (index - 1, index):                        # the two beside the line
            if i in self.panels and not self.widget(i).isHidden():
                self._want(i, self.widget(i).width())

    def _want(self, i, width):
        self.panels[i][2] = width
        self.settings.setValue(self.panels[i][0], width)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.MouseButtonDblClick:
            index = self.indexOf(watched)
            for i in (index - 1, index):
                if i in self.panels:
                    self._want(i, self.panels[i][1])
            self.place()
            return True
        return super().eventFilter(watched, event)
