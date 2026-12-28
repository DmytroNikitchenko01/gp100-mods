"""The screen that picks an effect, to add one or to change one: the groups at the left, the effects with their sound and their cost, and the story of
the chosen one at the right.

How things are chosen and un-chosen, everywhere the same: a filter is cleared where it is set; the numbers of the groups are what a click will
show; what the person chose comes back when a filter that hid it goes; nothing is hidden without a word: what does not fit stands at the end."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QSizePolicy, QSplitter, QVBoxLayout,
                               QWidget)

from gp100mods.i18n import language, tr, trn

from . import effect_icons
from .effect_list import PLACE, STARRED, EffectList, GroupList
from .search_field import Nothing, SearchField, step
from .theme import C
from .widgets import NoWheelComboBox, app_settings, label

ALL, FAVORITES = "All effects", "Favorites"        # the names in the settings; the screen shows TITLES
TITLES = {ALL: tr("All effects"), FAVORITES: tr("Favorites")}
BY_GROUP, BY_NAME, LIGHT_FIRST = range(3)           # by group: in each one the effects most guitarists use come first
STORY_WIDTH = 286
SORTS = (tr("Popular first"), tr("By name"), tr("Least power first"))


def _view_icon(tiles: bool) -> QIcon:
    """Four squares, or three lines."""
    pm = QPixmap(32, 32)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(C["text"]))
    for box in ([(1, 1, 6, 6), (9, 1, 6, 6), (1, 9, 6, 6), (9, 9, 6, 6)] if tiles else [(1, y, 14, 2) for y in (2, 7, 12)]):
        p.drawRoundedRect(QRectF(*box), 1, 1)
    p.end()
    return QIcon(pm)


class PowerLine(QWidget):
    """What the preset uses of the pedal's power, and what the chosen effect adds."""

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.bar = QWidget()
        self.bar.setFixedSize(190, 8)
        self.bar.paintEvent = self._paint
        self.text = label("", role="small")
        self.text.setWordWrap(False)
        row.addWidget(self.bar, 0, Qt.AlignVCenter)
        row.addWidget(self.text, 1, Qt.AlignVCenter)
        self.used, self.more = 0, 0

    def show_use(self, used: int, more: int | None):
        """Percent of the pedal's power; `more`: None = nothing is chosen."""
        self.used, self.more = used, more or 0
        self.text.setText(tr("{free} % of the pedal's power is free", free=max(0, 100 - used)) if more is None else
                          tr("{used} + {more} = {sum} % of the pedal's power", used=used, more=more, sum=used + more))
        self.bar.update()

    def _paint(self, _e):
        p = QPainter(self.bar)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        w, h, whole = self.bar.width(), self.bar.height(), max(100, self.used + self.more)
        for percent, color in ((whole, "track"), (self.used + self.more, "danger" if self.used + self.more > 100 else "accent"), (self.used, "led_off")):
            if percent:
                p.setBrush(QColor(C[color]))
                p.drawRoundedRect(QRectF(0, 0, max(h, w * percent / whole), h), h / 2, h / 2)
        p.end()


class AddEffectDialog(QDialog):
    """`chain`: the effects that stay in the preset (None = an unknown one). They decide what still fits. `current`: the effect
    that is being changed."""

    def __init__(self, catalog, parent=None, position_text: str = "", chain=(), current=None):
        super().__init__(parent)
        self.cat, self.chain, self.current = catalog, list(chain), current
        self.used = catalog.chain_cost(self.chain)
        self.free = catalog.cpu_budget - self.used
        self.settings = app_settings()
        self.favorites = {tuple(map(int, k.split(":"))) for k in self._saved("favorites", "").split() if k.count(":") == 1}
        self.shown_stars = set(self.favorites)   # an effect that loses its star stays in the group until one leaves it: a slip can be undone
        self.choice = None                       # (family, algorithm index)
        self.build = False                       # closed to go to the Effect builder
        self.genre = None                        # a key of Catalog.genres, None = all
        self.picked = current                    # what the person chose, also while a filter hides it
        self.hit = None                          # what the person chose among the hits of this search; without it the best one is chosen
        self.group_before_search = None
        self.filling = False
        self.needs = {}
        title = tr("Change effect") if current else tr("Add effect")
        self.setWindowTitle(title)
        self.setMinimumSize(1060, 660)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(12)
        self.build_btn = QPushButton(tr("Make your own effect…"))
        self.build_btn.setProperty("link", True)
        self.build_btn.setCursor(Qt.PointingHandCursor)
        self.build_btn.setAutoDefault(False)
        self.build_btn.setToolTip(tr("Opens the Effect builder: effects wired from blocks, for those who like to tinker"))
        self.build_btn.clicked.connect(self._build_one)
        top = QHBoxLayout()
        top.setSpacing(14)
        head = label(title, role="h2")
        head.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        head.setWordWrap(False)
        top.addWidget(head)
        absent = sum(catalog.missing(e) for e in catalog._by_index.values() if catalog.listed(e))
        about = position_text
        if absent:
            about += " " + trn(absent, "{n} effect is not in the pedal's firmware: Firmware → Build adds it.",
                               "{n} effects are not in the pedal's firmware: Firmware → Build adds them.")
        top.addWidget(label(about.strip(), role="small"), 1)
        top.addWidget(self.build_btn)
        outer.addLayout(top)

        self.effects, self.groups = EffectList(), GroupList()
        tools = QHBoxLayout()
        tools.setSpacing(10)
        self.search = SearchField(tr("Name, sound or artist: Marshall, chorus, Metallica"), tr("Search effects"), self, self.effects)
        self.search.setMinimumHeight(36)
        self.search.textChanged.connect(self._searched)
        self.search.entered.connect(self._accept)
        tools.addWidget(self.search, 1)
        self.genre_btn = QPushButton()
        self.genre_btn.setProperty("chip", True)
        self.genre_btn.setCheckable(True)
        self.genre_btn.setMinimumHeight(34)
        self.genre_btn.setAutoDefault(False)
        self.genre_menu = QMenu(self)
        for key, text in ((None, tr("Any genre")), *catalog.genres.items()):
            action = self.genre_menu.addAction(text, lambda key=key: self.set_genre(None if key == self.genre else key))
            action.setData(key)
            action.setCheckable(True)
        self.genre_btn.clicked.connect(self._genre_clicked)
        tools.addWidget(self.genre_btn)
        self.genre_off = QPushButton("×")
        self.genre_off.setProperty("chip", True)
        self.genre_off.setFixedSize(34, 34)
        self.genre_off.setAutoDefault(False)
        self.genre_off.setToolTip(tr("Remove genre"))
        self.genre_off.setAccessibleName(tr("Remove genre"))
        self.genre_off.clicked.connect(lambda: self.set_genre(None))
        tools.addWidget(self.genre_off)
        outer.addLayout(tools)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.groups.setAccessibleName(tr("Groups"))
        self.groups.setFixedWidth(200)
        shelves = [title for title, _ in catalog.shelves()]
        for name in (ALL, FAVORITES, *shelves):
            members = next((m for t, m in catalog.shelves() if t == name), ())
            sign = "▦" if name == ALL else "★" if name == FAVORITES else (members[0].family, members[0].index) if members else "✎"
            self.groups.group(name, TITLES.get(name, name), sign, rule=name in (shelves[0], "OpenGP100"))
        row.addWidget(self.groups)
        self.split = QSplitter(Qt.Horizontal)    # the list and the story: the line between them can be dragged
        self.split.setHandleWidth(12)
        self.split.setChildrenCollapsible(False)
        listing = QWidget()
        listing.setMinimumWidth(440)
        middle = QVBoxLayout(listing)
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(6)
        above = QWidget()
        above.setFixedHeight(34)                 # the list below must not jump when the order's box goes
        status = QHBoxLayout(above)
        status.setContentsMargins(0, 0, 0, 0)
        status.setSpacing(12)
        self.count = label("", role="small")
        self.count.setWordWrap(False)
        status.addWidget(self.count)
        self.reset_btn = QPushButton(tr("Reset all"))
        self.reset_btn.setProperty("link", True)
        self.reset_btn.setAutoDefault(False)
        self.reset_btn.setToolTip(tr("No search, any genre, all groups"))
        self.reset_btn.clicked.connect(self._reset)
        status.addWidget(self.reset_btn)
        status.addStretch(1)
        self.sort = NoWheelComboBox()
        self.sort.setAccessibleName(tr("Order"))
        self.sort.addItems(SORTS)
        saved = str(self._saved("sort", 0))
        self.sort.setCurrentIndex(int(saved) if saved.isdigit() and int(saved) < len(SORTS) else BY_GROUP)
        self.sort.currentIndexChanged.connect(lambda i: (self.settings.setValue("effects/sort", i), self._fill()))
        self.best_first = label(tr("Best match first"), role="small")
        self.best_first.setWordWrap(False)
        status.addWidget(self.best_first)
        status.addWidget(self.sort)
        self.views, both = QButtonGroup(self), QHBoxLayout()
        both.setSpacing(4)
        for tiles, name in ((False, tr("List")), (True, tr("Tiles"))):
            button = QPushButton(_view_icon(tiles), "")
            button.setProperty("chip", True)
            button.setCheckable(True)
            button.setFixedSize(34, 30)
            button.setStyleSheet("padding: 0; border-radius: 8px;")
            button.setAutoDefault(False)
            button.setToolTip(name)
            button.setAccessibleName(name)
            self.views.addButton(button, int(tiles))
            both.addWidget(button)
        tiles = str(self._saved("tiles", 0)) == "1"
        self.views.button(int(tiles)).setChecked(True)
        self.effects.show_tiles(tiles)
        self.views.idClicked.connect(self._show_as)
        status.addLayout(both)
        middle.addWidget(above)
        self.effects.setAccessibleName(tr("Effects"))
        middle.addWidget(self.effects, 1)
        self.nothing = Nothing()
        self.no_genre_btn = self.nothing.way_out(tr("Remove genre"), lambda: self.set_genre(None))
        self.no_search_btn = self.nothing.way_out(tr("Clear search"), self.search.clear)
        self.all_groups_btn = self.nothing.way_out(tr("Look in all groups"), lambda: self._open_group(ALL))
        middle.addWidget(self.nothing, 1)
        self.split.addWidget(listing)
        self.split.addWidget(self._story_panel())
        self.split.setStretchFactor(0, 1)        # a wider window is for the list
        self.split.setStretchFactor(1, 0)
        saved = str(self._saved("story_width", STORY_WIDTH))
        self._set_story_width(int(saved) if saved.isdigit() else STORY_WIDTH)
        self.split.splitterMoved.connect(lambda *_: self.settings.setValue("effects/story_width", self.panel.width()))
        handle = self.split.handle(1)
        handle.setToolTip(tr("Drag to change the width. Double-click: as it was"))
        handle.installEventFilter(self)
        row.addWidget(self.split, 1)
        outer.addLayout(row, 1)

        foot = QHBoxLayout()
        foot.setSpacing(12)
        self.power = PowerLine()
        foot.addWidget(self.power, 1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        cancel = self.buttons.button(QDialogButtonBox.Cancel)
        cancel.setText(tr("Cancel"))
        cancel.setIcon(QIcon())                  # some desktops put one there
        cancel.setAutoDefault(False)
        self.add_btn = self.buttons.addButton(tr("Change") if current else tr("Add"), QDialogButtonBox.AcceptRole)
        self.add_btn.setProperty("primary", True)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        foot.addWidget(self.buttons, 0, Qt.AlignVCenter)
        outer.addLayout(foot)
        self.add_btn.setDefault(True)            # after the layout: a button outside the dialog cannot be its default

        self.groups.currentItemChanged.connect(self._group_chosen)
        self.effects.currentItemChanged.connect(self._effect_chosen)
        self.effects.itemClicked.connect(self._effect_chosen)      # a click on the best hit, which is chosen already, is a choice too
        self.effects.itemDoubleClicked.connect(lambda _: self._accept())
        self.effects.starred.connect(self._toggle_favorite)
        self.effects.typed.connect(self._typed)
        for keys, by in (("Ctrl+Down", 1), ("Ctrl+Up", -1)):
            QShortcut(QKeySequence(keys), self, lambda by=by: step(self.groups, by))
        QShortcut(QKeySequence("Ctrl+D"), self, self._toggle_favorite)
        start = ALL
        if current:                              # its own group, unless it is only in one that lists effects twice
            start = next((name for name, members in catalog.shelves() if current in members), ALL)
        self._show_genre()
        self._open_group(start)
        self.search.setFocus()

    def _story_panel(self) -> QWidget:
        """The chosen effect at the right: its picture, what it is, what it sounds like and who played it."""
        self.picture, self.title, self.info = QLabel(), label("", role="h2"), QLabel()
        self.picture.setStyleSheet("background: transparent;")
        self.title.setTextFormat(Qt.PlainText)
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.RichText)
        self.star = QPushButton()
        self.star.setProperty("link", True)
        self.star.setAutoDefault(False)          # Enter adds the effect, whatever was clicked last
        self.star.clicked.connect(lambda: self._toggle_favorite())
        inside = QWidget()
        column = QVBoxLayout(inside)
        column.setContentsMargins(16, 16, 16, 16)
        column.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(self.picture, 0, Qt.AlignTop)
        head.addWidget(self.title, 1, Qt.AlignVCenter)
        column.addLayout(head)
        column.addWidget(self.star)
        column.addWidget(self.info)
        column.addStretch(1)
        self.panel = QScrollArea()                      # a long story in a small window
        self.panel.setAccessibleName(tr("About the effect"))
        self.panel.setWidgetResizable(True)
        self.panel.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.panel.setMinimumWidth(200)
        self.panel.setFrameShape(QFrame.NoFrame)
        self.panel.setWidget(inside)
        inside.setObjectName("story")
        self.panel.setStyleSheet(f"QScrollArea, #story {{ background: {C['card']}; border-radius: 10px; }}")
        return self.panel

    def _set_story_width(self, width: int):
        self.split.setSizes([max(1, (self.split.width() if self.isVisible() else 808) - self.split.handleWidth() - width), width])

    def eventFilter(self, watched, event):
        if watched is self.split.handle(1) and event.type() == QEvent.MouseButtonDblClick:
            self._set_story_width(STORY_WIDTH)
            self.settings.setValue("effects/story_width", STORY_WIDTH)
            return True
        return super().eventFilter(watched, event)

    # ---------------------------------------------------------------- the filters
    def _saved(self, key, default):
        return self.settings.value(f"effects/{key}", default)

    def set_genre(self, key):
        self.genre = key
        self._show_genre()
        self._fill()
        self.search.setFocus()

    def _show_genre(self):
        self.genre_btn.setText((self.cat.genres[self.genre] if self.genre else tr("Any genre")) + "  ▾")
        self.genre_btn.setChecked(self.genre is not None)
        self.genre_off.setVisible(self.genre is not None)
        for action in self.genre_menu.actions():
            action.setChecked(action.data() == self.genre)

    def _genre_clicked(self):
        self.genre_btn.setChecked(self.genre is not None)     # the click has turned it over
        self.genre_menu.exec(self.genre_btn.mapToGlobal(self.genre_btn.rect().bottomLeft()))
        self._show_genre()                                    # the entry clicked may have been the one that is on

    def _reset(self):
        self.genre = None
        self._show_genre()
        self.group_before_search = None
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.groups.blockSignals(True)
        self._open_group(ALL)
        self.groups.blockSignals(False)
        self._fill()
        self.search.setFocus()

    def _open_group(self, name):
        row = next((i for i in range(self.groups.count()) if self.groups.item(i).data(Qt.UserRole) == name), 0)
        self.groups.setCurrentRow(row)

    def _group(self) -> str:
        item = self.groups.currentItem()
        return item.data(Qt.UserRole) if item else ALL

    def _group_chosen(self, *_):
        self.group_before_search = None          # chosen during a search: this one stays when the search goes
        self.shown_stars = set(self.favorites)
        self._fill()

    def _searched(self, text):
        """A search looks through everything first; the groups then show how many of the hits are theirs."""
        before = self.group_before_search
        kept, self.hit = self.hit, None
        self.groups.blockSignals(True)
        if text.strip() and before is None and not self.searching:
            self.group_before_search = self._group()
            self._open_group(ALL)
        elif not text.strip() and before is not None:
            self.group_before_search = None
            self._open_group(before if kept is None or kept in self._members(before) else ALL)      # an effect clicked in the search stays chosen
        self.groups.blockSignals(False)
        self.searching = bool(text.strip())
        self._fill()

    searching = False

    def _typed(self, text):
        self.search.setFocus()
        self.search.insert(text)

    def _show_as(self, tiles: int):
        self.settings.setValue("effects/tiles", tiles)
        self.effects.show_tiles(bool(tiles))
        self.effects.doItemsLayout()
        if self.effects.currentItem():
            self.effects.scrollToItem(self.effects.currentItem())
        self.search.setFocus()

    # ---------------------------------------------------------------- what is listed
    def _members(self, name) -> list:
        """The effects of a group that the pedal has. "All effects" has each one once; places for cabinets of your own are there once they hold one."""
        shelves = [(title, [e for e in members if e == self.current or not (self.cat.missing(e) or self.cat.is_twin(e) or self._empty_place(e))]) for title, members in self.cat.shelves()]
        if name not in (ALL, FAVORITES):
            return next((members for title, members in shelves if title == name), [])
        every = list({(e.family, e.index): e for _, members in shelves for e in members}.values())
        return [e for e in every if (e.family, e.index) in self.shown_stars] if name == FAVORITES else every

    def _empty_place(self, e) -> bool:
        """A place for a cabinet of one's own with nothing in it: only for who asks for "user"."""
        return e.name.startswith("User ") and self.cat.label(e) == e.name and not self.search.text().strip().lower().startswith("user")

    def _need(self, effect) -> int:
        """What the pedal charges for this effect in this preset."""
        key = effect.family, effect.index
        if key not in self.needs:
            self.needs[key] = self.cat.chain_cost([*self.chain, effect]) - self.used
        return self.needs[key]

    def _look(self):
        """What the search and the genre leave of all effects: {place: Hit or None}, the best first."""
        every = self._members(ALL)
        query = self.search.text().strip()
        found = self.cat.search(every, query) if query else None
        self.similar = bool(found and found.similar)
        left = {(h.key.family, h.key.index): h for h in found.hits} if found else {(e.family, e.index): None for e in every}
        if self.genre:
            left = {place: h for place, h in left.items() if self.genre in self.cat.story(self.cat._by_index[place]).get("genres", ())}
        return left

    def _sorted(self, effects, left) -> list:
        order, name = self.sort.currentIndex(), lambda e: self.cat.label(e).lower()
        if self.searching:
            rank = {place: i for i, place in enumerate(left)}
            return sorted(effects, key=lambda e: rank[e.family, e.index])
        if order == BY_NAME:
            return sorted(effects, key=name)
        if order == LIGHT_FIRST:
            return sorted(effects, key=lambda e: (self._need(e), name(e)))
        shelf = {title: i for i, (title, _) in enumerate(self.cat.shelves())}
        whole = self._group() == ALL
        return sorted(effects, key=lambda e: (shelf.get(self.cat.group(e), 99) if whole else 0, self.cat.popularity(e)))

    def _line(self, e, hit) -> str:
        """The second line: who played it if that is why it was found, else its sound, else what it is modelled on."""
        story = self.cat.story(e)
        if hit is not None and hit.kind == "artist":
            return next((f"{h['who']}, {h['on']}" if h["on"] else h["who"] for h in story.get("heard", ()) if f"{h['who']} {h['on']}" == hit.text), hit.text)
        if "sound" in story:
            return story["sound"][language()]
        return e.gear or ("" if self.cat.classic or not e.old_name else tr("Valeton calls it: {name}.", name=e.old_name))

    def _fill(self):
        self.filling = True
        left, group = self._look(), self._group()
        for i in range(self.groups.count()):
            name = self.groups.item(i).data(Qt.UserRole)
            self.groups.set_count(i, sum((e.family, e.index) in left for e in self._members(name)))
        listed = self._sorted([e for e in self._members(group) if (e.family, e.index) in left], left)
        fitting = [e for e in listed if self._need(e) <= self.free]
        heavy = [e for e in listed if self._need(e) > self.free]
        self.effects.clear()
        rows, shelf = {}, None
        headings = group == ALL and not self.searching and self.sort.currentIndex() == BY_GROUP
        for e in (*fitting, *heavy):
            if heavy and e is heavy[0]:
                self.effects.heading(tr("Does not fit: {free} % is free", free=self._percent_free()))
            elif headings and e in fitting and self.cat.group(e) != shelf:
                shelf = self.cat.group(e)
                self.effects.heading(shelf)
            place = e.family, e.index
            rows[place] = self.effects.entry(self.cat.label(e), place, self._line(e, left[place]), self._percent(e), e in fitting, place in self.favorites,
                                             e == self.current)
        wanted = self.hit if self.searching else self.picked
        choose = rows.get((wanted.family, wanted.index)) if wanted else None
        if choose is None and self.searching and listed:      # Enter takes the best hit
            choose = rows[(fitting or heavy)[0].family, (fitting or heavy)[0].index]
        self.effects.setCurrentItem(choose)
        if choose is not None:
            self.effects.scrollToItem(choose)
        self.filling = False
        self._show_state(listed, heavy)
        self._show_info()

    def _show_state(self, listed, heavy):
        text = trn(len(listed), "{n} effect", "{n} effects")
        if self.similar and listed:
            text = tr("Nothing is spelled like that. Similar: {n}", n=len(listed))
        elif heavy:
            text += "  ·  " + tr("{n} do not fit", n=len(heavy))
        self.count.setText(text)
        self.reset_btn.setVisible(sum((self.searching, self.genre is not None, self._group() != ALL)) > 1)
        self.sort.setVisible(not self.searching and bool(listed))
        self.best_first.setVisible(self.searching and len(listed) > 1)
        self.effects.setVisible(bool(listed))
        self.nothing.setVisible(not listed)
        if not listed:
            self.nothing.setText(self._why_nothing())
            elsewhere = self.groups.item(0).data(Qt.UserRole + 1) > 0 and self._group() not in (ALL, FAVORITES) and self.searching
            self.no_genre_btn.setVisible(self.genre is not None)
            self.no_search_btn.setVisible(self.searching)
            self.all_groups_btn.setVisible(elsewhere)

    def _why_nothing(self) -> str:
        query, group = self.search.text().strip(), self._group()
        if query and self.genre:
            return tr("Nothing found for “{name}” in the genre “{genre}”.", name=query, genre=self.cat.genres[self.genre])
        if query:
            return tr("Nothing found for “{name}”.", name=query)
        if self.genre and group != FAVORITES:
            return tr("Nothing here for this genre. Only amps, cabinets and drives have genres.")
        if group == FAVORITES:
            return tr("No favorites yet. Click the ☆ of an effect.")
        if group == self.cat.USER_FX:
            return tr("No effects of your own on the pedal yet. “Make your own effect…” opens the Effect builder.")
        return tr("Nothing here.")

    # ---------------------------------------------------------------- the chosen effect
    def _chosen(self):
        item = self.effects.currentItem()
        return self.cat._by_index[tuple(item.data(PLACE))] if item and item.data(PLACE) else None

    def _effect_chosen(self, *_):
        if not self.filling:
            self.picked = self._chosen() or self.picked
            self.hit = self.picked if self.searching else None
            self._show_info()

    def _percent_free(self) -> int:
        return max(0, self.cat.percent(self.free))

    def _percent(self, e) -> int:
        """Never the same number as what is free when it does not fit."""
        percent = self.cat.percent(self._need(e))
        return max(percent, self._percent_free() + 1) if self._need(e) > self.free else percent

    def _show_info(self):
        e = self._chosen()
        self.star.setVisible(e is not None)
        self.add_btn.setEnabled(e is not None and self._need(e) <= self.free and e != self.current)
        self.power.show_use(100 - self._percent_free() if self.free >= 0 else self.cat.percent(self.used), None if e is None else self._percent(e))
        self.picture.setVisible(e is not None)
        self.title.setVisible(e is not None)
        if e is None:
            self.info.setText(f"<span style='color:{C['muted']}'>{tr('Choose an effect to see what it is, what it sounds like and who played it.')}</span>")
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
            text += f"<p style='color:{C['warn']}'>{self._too_much(e)}</p>"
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
                  need=self._percent(e), free=self._percent_free())

    def _toggle_favorite(self, place=None):
        e = self.cat._by_index[tuple(place)] if place else self._chosen()
        if e is None:
            return
        place = e.family, e.index
        self.favorites ^= {place}
        self.settings.setValue("effects/favorites", " ".join(f"{f}:{i}" for f, i in sorted(self.favorites)))
        if self._group() != FAVORITES:
            self.shown_stars = set(self.favorites)
        for i in range(self.effects.count()):
            if self.effects.item(i).data(PLACE) and tuple(self.effects.item(i).data(PLACE)) == place:
                self.effects.item(i).setData(STARRED, place in self.favorites)
        left = self._look()
        self.groups.set_count(1, sum(p in left for p in self.shown_stars))
        self._show_info()

    def _build_one(self):
        self.build = True
        self.reject()

    def _accept(self):
        e = self._chosen()
        if e and self._need(e) <= self.free and e != self.current:
            self.choice = (e.family, e.index)
            self.accept()
