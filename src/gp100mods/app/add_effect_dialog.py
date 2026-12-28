"""The screen that picks an effect, to add one or to change one: search by any of its names, the pedal's groups on the left, and
what still fits into the pedal's power."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from gp100mods.i18n import language, tr, trn

from . import effect_icons
from .power import usage_pixmap
from .theme import C
from .widgets import NoWheelComboBox, app_settings, label

ALL, FAVORITES = "All effects", "Favorites"        # the names in the settings; the screen shows TITLES
TITLES = {ALL: tr("All effects"), FAVORITES: "★ " + tr("Favorites")}
BY_GROUP, BY_NAME, LIGHT_FIRST, HEAVY_FIRST = range(4)
SORTS = (tr("By group"), tr("By name"), tr("Least power first"), tr("Most power first"))


def _dimmed(picture: QPixmap) -> QPixmap:
    out = QPixmap(picture.size())
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setOpacity(0.35)
    p.drawPixmap(0, 0, picture)
    p.end()
    return out


class AddEffectDialog(QDialog):
    """`chain`: the effects that stay in the preset (None = an unknown one). They decide what still fits. `current`: the effect
    that is being changed."""

    def __init__(self, catalog, parent=None, position_text: str = "", chain=(), current=None):
        super().__init__(parent)
        self.cat, self.chain, self.current = catalog, list(chain), current
        self.free = catalog.cpu_budget - catalog.chain_cost(self.chain)
        self.settings = app_settings()
        self.favorites = {tuple(map(int, k.split(":"))) for k in self._saved("favorites", "").split() if k.count(":") == 1}
        self.choice = None                       # (family, algorithm index)
        self.build = False                       # closed to go to the Effect builder
        self.group_before_search = None
        title = tr("Change effect") if current else tr("Add effect")
        self.setWindowTitle(title)
        self.setMinimumSize(1060, 660)
        self.genre = None                        # a key of Catalog.genres, None = all
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(12)
        self.build_btn = QPushButton(tr("Make your own effect…"))
        self.build_btn.setProperty("link", True)
        self.build_btn.setCursor(Qt.PointingHandCursor)
        self.build_btn.setAutoDefault(False)
        self.build_btn.setToolTip(tr("Opens the Effect builder: effects wired from blocks, for those who like to tinker"))
        self.build_btn.clicked.connect(self._build_one)
        top = QHBoxLayout()
        top.addWidget(label(title, role="h2"), 1)
        top.addWidget(self.build_btn)
        outer.addLayout(top)
        free = tr("{percent} % of the pedal's power is free.", percent=max(0, catalog.percent(self.free)))
        absent = sum(catalog.missing(e) for e in catalog._by_index.values() if catalog.listed(e))
        if absent:
            free += " " + trn(absent, "{n} effect is not in the pedal's firmware: Firmware → Build adds it.",
                              "{n} effects are not in the pedal's firmware: Firmware → Build adds them.")
        outer.addWidget(label(f"{position_text} {free}".strip(), role="small"))

        tools = QHBoxLayout()
        tools.setSpacing(12)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search: Marshall, TS808, chorus ... or Valeton's name"))
        self.search.setAccessibleName(tr("Search effects"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._searched)
        self.search.installEventFilter(self)
        tools.addWidget(self.search, 1)
        self.sort = NoWheelComboBox()
        self.sort.setAccessibleName(tr("Order"))
        self.sort.addItems(SORTS)
        self.sort.setCurrentIndex(min(max(int(self._saved("sort", 0)), 0), len(SORTS) - 1))
        self.sort.currentIndexChanged.connect(lambda i: (self.settings.setValue("effects/sort", i), self._fill()))
        tools.addWidget(self.sort)
        self.fits = QCheckBox(tr("Only what still fits"))
        self.fits.setToolTip(tr("Hide the effects that need more power than the pedal has left"))
        self.fits.setChecked(str(self._saved("fits", "false")).lower() == "true")
        self.fits.toggled.connect(lambda on: (self.settings.setValue("effects/fits", on), self._show_groups(), self._fill()))
        tools.addWidget(self.fits)
        outer.addLayout(tools)

        self.genres = QButtonGroup(self)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        for key, text in ((None, tr("Any genre")), *catalog.genres.items()):
            chip = QPushButton(text)
            chip.setProperty("chip", True)
            chip.setProperty("genre", key)
            chip.setCheckable(True)
            chip.setChecked(key is None)
            chip.setAutoDefault(False)
            self.genres.addButton(chip)
            chips.addWidget(chip)
        chips.addStretch(1)
        self.genres.buttonClicked.connect(self._genre_chosen)
        outer.addLayout(chips)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.groups = QListWidget()
        self.groups.setAccessibleName(tr("Groups"))
        self.groups.setFixedWidth(200)
        self.groups.setIconSize(QSize(27, 25))
        self.groups.setStyleSheet("QListWidget::item { padding: 3px 8px; }")          # all of them without a scroll bar
        self.effects = QListWidget()
        self.effects.setAccessibleName(tr("Effects"))
        self.effects.setIconSize(QSize(104, 84))
        self.effects.setViewMode(QListWidget.IconMode)
        self.effects.setMovement(QListWidget.Static)
        self.effects.setResizeMode(QListWidget.Adjust)
        self.effects.setWordWrap(True)
        self.effects.setGridSize(QSize(124, 138))
        self.effects.setStyleSheet("QListWidget::item { padding: 6px 2px; border: 2px solid transparent; }"
                                   f"QListWidget::item:selected {{ border-color: {C['accent']}; }}")
        for name in (ALL, FAVORITES, *(title for title, _ in catalog.shelves())):
            item = QListWidgetItem()
            item.setData(Qt.UserRole, name)
            members = self._members(name)
            if name not in (ALL, FAVORITES) and members:
                item.setIcon(effect_icons.icon(members[0].family, members[0].index))
            self.groups.addItem(item)
        row.addWidget(self.groups)
        right = QVBoxLayout()
        right.addWidget(self.effects, 1)
        self.nothing = label("", muted=True)
        self.nothing.setAlignment(Qt.AlignCenter)
        right.addWidget(self.nothing, 1)
        row.addLayout(right, 1)
        row.addWidget(self._story_panel())
        outer.addLayout(row, 1)

        foot = QHBoxLayout()
        foot.setSpacing(12)
        self.star = QPushButton()
        self.star.setAutoDefault(False)          # Enter adds the effect, whatever was clicked last
        self.star.clicked.connect(self._toggle_favorite)
        foot.addWidget(self.star, 0, Qt.AlignVCenter)
        foot.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.add_btn = self.buttons.addButton(tr("Change") if current else tr("Add"), QDialogButtonBox.AcceptRole)
        self.add_btn.setProperty("primary", True)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        foot.addWidget(self.buttons, 0, Qt.AlignVCenter)
        outer.addLayout(foot)
        self.add_btn.setDefault(True)            # after the layout: a button outside the dialog cannot be its default

        self._show_groups()
        self.groups.currentItemChanged.connect(lambda *_: self._fill())
        self.effects.currentItemChanged.connect(lambda *_: self._show_info())
        self.effects.itemDoubleClicked.connect(lambda _: self._accept())
        start = self._saved("group", ALL)
        if current:                              # its own group, unless it is only in one that lists effects twice
            start = next((name for name, members in catalog.shelves() if current in members), ALL)
        self._open_group(start)
        self.search.setFocus()

    def _story_panel(self) -> QWidget:
        """The chosen effect at the right: its picture, what it is, what it sounds like and who played it."""
        self.picture, self.title, self.info = QLabel(), label("", role="h2"), QLabel()
        self.title.setTextFormat(Qt.PlainText)
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.RichText)
        inside = QWidget()
        column = QVBoxLayout(inside)
        column.setContentsMargins(14, 14, 14, 14)
        column.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(self.picture, 0, Qt.AlignTop)
        head.addWidget(self.title, 1, Qt.AlignVCenter)
        column.addLayout(head)
        column.addWidget(self.info)
        column.addStretch(1)
        self.panel = QScrollArea()                      # a long story in a small window
        self.panel.setAccessibleName(tr("About the effect"))
        self.panel.setWidgetResizable(True)
        self.panel.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.panel.setFixedWidth(270)
        self.panel.setFrameShape(QFrame.NoFrame)
        self.panel.setWidget(inside)
        inside.setObjectName("story")
        self.panel.setStyleSheet(f"QScrollArea, #story {{ background: {C['card']}; border-radius: 10px; }}")
        return self.panel

    # ---------------------------------------------------------------- what is listed
    def _has_genres(self, name) -> bool:
        """Amps, cabinets and drives have them. A delay fits everywhere, so its group stays whole."""
        return any("genres" in self.cat.story(e) for e in self._members(name)) if name not in (ALL, FAVORITES) else True

    def _genre_chosen(self, chip):
        self.genre = chip.property("genre")
        self._show_groups()
        self._fill()

    def _saved(self, key, default):
        return self.settings.value(f"effects/{key}", default)

    def _members(self, name) -> list:
        """The effects of a group that the pedal has. "All effects" has each one once, and only the user cabs that hold an impulse response."""
        shelves = [(title, [e for e in members if e == self.current or not self.cat.missing(e)]) for title, members in self.cat.shelves()]
        if name not in (ALL, FAVORITES):
            return next((members for title, members in shelves if title == name), [])
        every = list({(e.family, e.index): e for _, members in shelves for e in members}.values())
        if name == FAVORITES:
            return [e for e in every if (e.family, e.index) in self.favorites]
        return [e for e in every if e == self.current or not (e.name.startswith("User ") and self.cat.label(e) == e.name)]

    def _need(self, effect) -> int:
        """What the pedal charges for this effect in this preset."""
        return self.cat.chain_cost([*self.chain, effect]) - self.cat.chain_cost(self.chain)

    def _listed(self, name) -> list:
        """A group's effects after the search and the filter."""
        query = self.search.text().strip()
        found = [e for e in self._members(name) if not query or self.cat.matches(e, query)]
        if self.genre and self._has_genres(name):
            found = [e for e in found if self.genre in self.cat.story(e).get("genres", ())]
        return [e for e in found if self._need(e) <= self.free] if self.fits.isChecked() else found

    def _sorted(self, effects) -> list:
        order, name = self.sort.currentIndex(), lambda e: self.cat.label(e).lower()
        if order == BY_NAME:
            return sorted(effects, key=name)
        if order in (LIGHT_FIRST, HEAVY_FIRST):
            return sorted(effects, key=lambda e: (e.cost if order == LIGHT_FIRST else -e.cost, name(e)))
        return effects

    def _open_group(self, name):
        row = next((i for i in range(self.groups.count()) if self.groups.item(i).data(Qt.UserRole) == name), 0)
        self.groups.setCurrentRow(row)

    def _group(self) -> str:
        item = self.groups.currentItem()
        return item.data(Qt.UserRole) if item else ALL

    def _searched(self, text):
        """A search looks through everything first; the groups then show how many of the hits are theirs."""
        if text.strip() and self.group_before_search is None:
            self.group_before_search = self._group()
            self._open_group(ALL)
        elif not text.strip() and self.group_before_search is not None:
            before, self.group_before_search = self.group_before_search, None
            self._open_group(before)
        self._show_groups()
        self._fill()

    def _show_groups(self):
        for i in range(self.groups.count()):
            item = self.groups.item(i)
            name = item.data(Qt.UserRole)
            n = len(self._listed(name))
            item.setText(f"{TITLES.get(name, name)}  ({n})")
            item.setForeground(self.palette().text() if n else Qt.darkGray)

    def _fill(self):
        chosen = self._chosen() or self.current
        usable = self._has_genres(self._group())
        for chip in self.genres.buttons():
            chip.setEnabled(usable)
            chip.setToolTip("" if usable else tr("Genres are for amps, cabinets and drives"))
        self.effects.clear()
        for e in self._sorted(self._listed(self._group())):
            picture = usage_pixmap(effect_icons.pixmap(e.family, e.index, 2), self.cat.percent(self._need(e)))
            it = QListWidgetItem(QIcon(picture if self._need(e) <= self.free else _dimmed(picture)), self.cat.label(e))
            it.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            it.setSizeHint(QSize(120, 134))
            it.setToolTip(self.cat.about(e))
            it.setData(Qt.UserRole, (e.family, e.index))
            self.effects.addItem(it)
            if e == chosen:
                self.effects.setCurrentItem(it)
        empty = self.effects.count() == 0
        if empty:
            self.nothing.setText(self._why_nothing())
        elif self.effects.currentItem() is None:
            self.effects.setCurrentRow(0)
        self.effects.setVisible(not empty)
        self.nothing.setVisible(empty)
        self._show_info()

    def _why_nothing(self) -> str:
        if self.genre and self._has_genres(self._group()):
            return tr("Nothing here for this genre. “Any genre” shows everything.")
        if self.search.text().strip():
            query = self.search.text().strip()
            return (tr("No effect is called “{name}”. Effects that do not fit are hidden.", name=query) if self.fits.isChecked()
                    else tr("No effect is called “{name}”.", name=query))
        if self._group() == FAVORITES and not self.favorites:
            return tr("No favorites yet. Choose an effect and press ☆ Favorite.")
        if self._group() == self.cat.USER_FX and not self.cat.user_fx_effects():
            return tr("No effects of your own on the pedal yet. “Make your own effect…” opens the Effect builder.")
        return tr("Nothing here fits into the power the pedal has left.")

    # ---------------------------------------------------------------- the chosen effect
    def _chosen(self):
        item = self.effects.currentItem()
        return self.cat._by_index[tuple(item.data(Qt.UserRole))] if item else None

    def _show_info(self):
        e = self._chosen()
        self.star.setVisible(e is not None)
        self.add_btn.setEnabled(e is not None and self._need(e) <= self.free)
        if e is None:
            for part in (self.info, self.title, self.picture):
                part.clear()
            return
        self.picture.setPixmap(effect_icons.pixmap(e.family, e.index, 2))
        self.title.setText(self.cat.label(e))
        starred = (e.family, e.index) in self.favorites
        self.star.setText(tr("★ Favorite") if starred else tr("☆ Favorite"))
        self.star.setToolTip(tr("Remove it from the favorites") if starred else tr("Put it into the group Favorites"))
        self.info.setText(self._story(e))
        self.panel.verticalScrollBar().setValue(0)

    def _story(self, e) -> str:
        story, small = self.cat.story(e), f"color:{C['muted']}"
        part = lambda head, text: f"<p style='margin-top:12px;margin-bottom:0'><span style='{small};font-size:11px'><b>{head}</b></span><br>{text}</p>"
        text = f"<span style='{small}'>{escape(self.cat.about(e))}</span>"
        if self._need(e) > self.free:
            text += f"<p style='color:{C['accent']}'>{self._too_much(e)}</p>"
        if "genres" in story:
            text += part(tr("GOOD FOR"), " · ".join(self.cat.genres[g] for g in story["genres"]))
        if "sound" in story:
            text += part(tr("SOUND"), escape(story["sound"][language()]))
        if "known" in story:
            text += part(tr("KNOWN FOR"), escape(story["known"][language()]))
        if story.get("heard"):
            text += part(tr("THE ORIGINAL WAS PLAYED BY"), "<br>".join(
                f"<b>{escape(h['who'])}</b>" + (f"<br><span style='{small}'>{escape(h['on'])}</span>" if h["on"] else "") for h in story["heard"]))
        return text

    def _too_much(self, e) -> str:
        if e.name == "NAM" and any(x is not None and x.name == "NAM" for x in self.chain):
            return tr("The pedal can run only one NAM at a time.")
        return tr("It needs {need} % of the pedal's power, {free} % is free. Remove an effect first, or change one for a lighter one.",
                  need=self.cat.percent(self._need(e)), free=max(0, self.cat.percent(self.free)))

    def _toggle_favorite(self):
        e = self._chosen()
        if e is None:
            return
        self.favorites ^= {(e.family, e.index)}
        self.settings.setValue("effects/favorites", " ".join(f"{f}:{i}" for f, i in sorted(self.favorites)))
        self._show_groups()
        if self._group() == FAVORITES:
            self._fill()
        else:
            self._show_info()

    def eventFilter(self, watched, event):
        """Down in the search box goes on to the results."""
        if watched is self.search and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Down and self.effects.count():
            self.effects.setFocus()
            return True
        return super().eventFilter(watched, event)

    def _build_one(self):
        self.build = True
        self.reject()

    def _accept(self):
        e = self._chosen()
        if e and self._need(e) <= self.free:
            self.choice = (e.family, e.index)
            if self.group_before_search is None and not self.current:
                self.settings.setValue("effects/group", self._group())
            self.accept()
