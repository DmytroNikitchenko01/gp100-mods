"""The "Add effect" screen: pick a group on the left, then an effect in it on the right."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QVBoxLayout)

from . import effect_icons
from .power import usage_pixmap
from gp100mods.editor.model import MODULATION_FAMILY

from .theme import C


USER_FX = -2                                     # the group list entry of the user effects made in the Effect builder
OPENGP100 = -1                                   # the group list entry of the OpenGP100 effects (the others are family numbers)


class AddEffectDialog(QDialog):
    def __init__(self, catalog, parent=None, position_text: str = ""):
        super().__init__(parent)
        self.cat = catalog
        self.setWindowTitle("Add effect")
        self.setMinimumSize(820, 600)
        self.choice = None                       # (family, algorithm index)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(12)
        head = QLabel("Add effect")
        head.setProperty("role", "h2")
        outer.addWidget(head)
        sub_text = QLabel(position_text)
        sub_text.setProperty("role", "small")
        outer.addWidget(sub_text)
        row = QHBoxLayout()
        self.groups = QListWidget()
        self.groups.setFixedWidth(200)
        self.groups.setIconSize(QSize(27, 25))
        self.effects = QListWidget()
        self.effects.setIconSize(QSize(104, 84))
        self.effects.setViewMode(QListWidget.IconMode)
        self.effects.setMovement(QListWidget.Static)
        self.effects.setResizeMode(QListWidget.Adjust)
        self.effects.setGridSize(QSize(116, 122))
        self.effects.setStyleSheet("QListWidget::item { padding: 6px 2px; border: 2px solid transparent; }"
                                   f"QListWidget::item:selected {{ border-color: {C['accent']}; }}")
        for f, name in enumerate(catalog.families):
            effects = catalog.family_effects(f)
            if not effects:
                continue
            item = QListWidgetItem(effect_icons.icon(f, effects[0].index), f"{name}  ({len(effects)})")
            item.setData(Qt.UserRole, f)
            self.groups.addItem(item)
        og = catalog.og_effects()
        if og:                                   # the pedal's OG100 group: NAM and the extras (they are also in their families)
            item = QListWidgetItem(effect_icons.icon(*next((e.family, e.index) for e in og if e.name == "NAM")), f"OpenGP100  ({len(og)})")
            item.setData(Qt.UserRole, OPENGP100)
            self.groups.addItem(item)
        user = catalog.user_fx_effects()
        if any(f == MODULATION_FAMILY for f in range(len(catalog.families))):     # always listed, so people find where their own effects go
            first = next(iter(catalog.effects(MODULATION_FAMILY)[-1:]), None)
            item = QListWidgetItem(effect_icons.icon(MODULATION_FAMILY, (user[0] if user else first).index) if first else QIcon(),
                                   f"User effects  ({len(user)})")
            item.setData(Qt.UserRole, USER_FX)
            self.groups.addItem(item)
        row.addWidget(self.groups)
        row.addWidget(self.effects, 1)
        outer.addLayout(row, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.add_btn = self.buttons.addButton("Add", QDialogButtonBox.AcceptRole)
        self.add_btn.setProperty("primary", True)
        self.add_btn.setEnabled(False)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        outer.addWidget(self.buttons)
        self.groups.currentItemChanged.connect(self._fill)
        self.effects.currentItemChanged.connect(lambda cur, _: self.add_btn.setEnabled(cur is not None))
        self.effects.itemDoubleClicked.connect(lambda _: self._accept())
        self.groups.setCurrentRow(0)

    def _fill(self, item, _prev=None):
        self.effects.clear()
        if item is None:
            return
        f = item.data(Qt.UserRole)
        if f == USER_FX and not self.cat.user_fx_effects():
            note = QListWidgetItem("No user effects on the pedal yet.\nMake one in the Effect builder and send it.")
            note.setFlags(Qt.NoItemFlags)
            self.effects.addItem(note)
            return
        for e in (self.cat.og_effects() if f == OPENGP100 else self.cat.user_fx_effects() if f == USER_FX else self.cat.family_effects(f)):
            picture = usage_pixmap(effect_icons.pixmap(e.family, e.index, 2), self.cat.percent(e.cost))
            it = QListWidgetItem(QIcon(picture), self.cat.label(e))
            it.setTextAlignment(Qt.AlignHCenter)
            it.setSizeHint(QSize(104, 112))
            it.setData(Qt.UserRole, (e.family, e.index))
            self.effects.addItem(it)
        self.effects.setCurrentRow(0)

    def _accept(self):
        e = self.effects.currentItem()
        if e:
            self.choice = e.data(Qt.UserRole)
            self.accept()
