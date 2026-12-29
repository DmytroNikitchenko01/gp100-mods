"""Which effects the firmware gets: a card on Firmware > Build, and the window with a tick box for every effect. Both show how much
room the choice leaves in the pedal; the numbers come from really packing the firmware (gp100mods/effect_choice.py)."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QListWidget, QListWidgetItem, QProgressBar,
                               QPushButton, QVBoxLayout, QWidget)

from gp100mods import effect_choice
from gp100mods.editor import model
from gp100mods.i18n import tr, trn

from . import effect_icons
from .look import help_button
from .search_field import Nothing, SearchField, TickList
from .theme import C
from .widgets import Card, label

SETTING = "options/left_out"
ALL = "All effects"


def _kb(size: int) -> int:
    return round(size / 1024)


class Choices:
    """The effects of one firmware that can be ticked, by group."""

    def __init__(self, section0: bytes, effect_map):
        self.section0, self.map, self.cat = section0, effect_map, model.catalog()
        self.groups = []                                  # [(title, [Effect])], as in the Editor; "OpenGP100" lists some a second time
        for title, members in self.cat.shelves():
            members = [e for e in members if self.key(e) in effect_map.effects]
            if members:
                self.groups.append((title, members))
        self.effects = {self.key(e): e for _, members in self.groups for e in members}
        by_name = {e.name: key for key, e in self.effects.items()}
        self.twins = {}                                   # two boosters are in two families, the groups show each of them once
        for key in effect_map.effects:
            e = self.cat._by_index.get(tuple(map(int, key.split(":"))))
            if key not in self.effects and e is not None and e.name in by_name:
                self.twins.setdefault(by_name[e.name], []).append(key)

    @staticmethod
    def key(effect) -> str:
        return f"{effect.family}:{effect.index}"

    def with_twins(self, left_out) -> set:
        return {k for key in left_out for k in (key, *self.twins.get(key, ()))}

    def build(self, left_out) -> bytes:
        return effect_choice.apply(self.section0, self.map, self.with_twins(left_out))

    def free(self, left_out) -> int:
        return effect_choice.free_bytes(self.build(left_out), self.map)

    def size(self, key: str) -> int:
        """About how much flash this effect takes by itself, 0 when nearly all of its code is shared with others."""
        return self.map.guess(self.with_twins([key]))


class Meter(QWidget):
    """How full the pedal's room for the firmware's code is."""

    def __init__(self):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.text = label("", role="strong")
        column.addWidget(self.text)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName(tr("Pedal memory used"))
        column.addWidget(self.bar)

    def show_free(self, free: int, saved: int):
        total = effect_choice.CODE_BYTES
        self.bar.setValue(round(1000 * (total - free) / total))
        text = tr("Pedal memory: {used} of {total} KB used, {free} KB free", used=_kb(total - free), total=_kb(total), free=_kb(free))
        if saved > 0:
            text += "  ·  " + tr("{n} KB saved", n=_kb(saved))
        self.text.setText(text)


class EffectChoiceDialog(QDialog):
    def __init__(self, choices: Choices, left_out, parent=None):
        super().__init__(parent)
        self.choices, self.left_out = choices, set(left_out) & set(choices.effects)
        self.full = choices.free(())
        self.setWindowTitle(tr("Effects in the firmware"))
        self.setMinimumSize(640, 420)                             # a small or scaled screen: OK stays on it
        self.resize(QSize(860, 640).boundedTo(self.screen().availableGeometry().size() - QSize(40, 60)))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        outer.setSpacing(12)
        outer.addWidget(label(tr("Effects in the firmware"), role="h2"))
        outer.addWidget(label(tr("Untick what you do not need. To bring an effect back later, generate and install the firmware again."),
                              role="small"))
        tools = QHBoxLayout()
        tools.setSpacing(12)
        self.list = TickList()
        self.search = SearchField(tr("Name, sound or artist: Marshall, chorus, Metallica"), tr("Search effects"), self, self.list)
        self.search.textChanged.connect(self._searched)
        self.group_before_search = None
        tools.addWidget(self.search, 1)
        self.tick_all, self.tick_none = QPushButton(tr("Tick these")), QPushButton(tr("Untick these"))
        for button, on in ((self.tick_all, True), (self.tick_none, False)):
            button.setAutoDefault(False)
            button.setToolTip(tr("All effects in the list below"))
            button.clicked.connect(lambda _=False, on=on: self._set_shown(on))
            tools.addWidget(button)
        outer.addLayout(tools)

        row = QHBoxLayout()
        self.groups = QListWidget()
        self.groups.setAccessibleName(tr("Groups"))
        self.groups.setFixedWidth(220)
        for name in (ALL, *(title for title, _ in choices.groups)):
            item = QListWidgetItem()
            item.setData(Qt.UserRole, name)
            self.groups.addItem(item)
        self.groups.setCurrentRow(0)
        self.groups.currentItemChanged.connect(self._group_chosen)
        row.addWidget(self.groups)
        self.list.setAccessibleName(tr("Effects"))
        self.list.setToolTip(tr("Shift and a click: all lines up to there. Ctrl+A: all"))
        self.list.setIconSize(QSize(36, 34))
        self.list.itemChanged.connect(self._ticked)
        row.addWidget(self.list, 1)
        self.nothing = Nothing()
        self.nothing.way_out(tr("Clear search"), self.search.clear)
        self.all_groups_btn = self.nothing.way_out(tr("Look in all groups"), lambda: self.groups.setCurrentRow(0))
        row.addWidget(self.nothing, 1)
        outer.addLayout(row, 1)

        self.meter = Meter()
        outer.addWidget(self.meter)
        foot = QHBoxLayout()
        self.everything = QPushButton(tr("Tick everything"))
        self.everything.setProperty("link", True)
        self.everything.setAutoDefault(False)
        self.everything.clicked.connect(self._everything)
        foot.addWidget(self.everything)
        foot.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        foot.addWidget(buttons)
        outer.addLayout(foot)
        self._later = QTimer(self, singleShot=True, interval=60)          # several ticks in a row are packed once
        self._later.timeout.connect(self.measure)
        self._fill()
        self.measure()

    def _members(self, name) -> list:
        return (list(self.choices.effects.values()) if name == ALL
                else next(members for title, members in self.choices.groups if title == name))

    def _group_chosen(self, *_):
        self.group_before_search = None                                  # chosen during a search: it stays when the search goes
        self._fill()

    def _searched(self, text):
        """A search looks through everything; without it one is back in the group from before."""
        self.groups.blockSignals(True)
        if text.strip() and not self.searching:
            self.group_before_search = self.groups.currentRow()
            self.groups.setCurrentRow(0)
        elif not text.strip() and self.group_before_search is not None:
            self.groups.setCurrentRow(self.group_before_search)
            self.group_before_search = None
        self.groups.blockSignals(False)
        self.searching = bool(text.strip())
        self._fill()

    searching = False

    def _found(self) -> list:
        """The keys the search leaves, the best first; None without a search."""
        query = self.search.text().strip()
        return [self.choices.key(h.key) for h in self.choices.cat.search(list(self.choices.effects.values()), query).hits] if query else None

    def _fill(self, *_):
        name, self.found = self.groups.currentItem().data(Qt.UserRole), self._found()
        members = self._members(name)
        if self.found is not None:
            rank = {key: i for i, key in enumerate(self.found)}
            members = sorted((e for e in members if self.choices.key(e) in rank), key=lambda e: rank[self.choices.key(e)])
        self.list.setVisible(bool(members))
        self.nothing.setVisible(not members)
        self.nothing.setText(tr("Nothing found for “{name}”.", name=self.search.text().strip()))
        self.all_groups_btn.setVisible(name != ALL and bool(self.found))
        for button in (self.tick_all, self.tick_none):
            button.setEnabled(bool(members))
        self.list.blockSignals(True)
        self.list.clear()
        for e in members:
            key = self.choices.key(e)
            size = _kb(self.choices.size(key))
            item = QListWidgetItem(effect_icons.icon(e.family, e.index),
                                   self.choices.cat.label(e) + (f"   {size} " + tr("KB") if size else ""))
            item.setToolTip(self.choices.cat.about(e))
            item.setData(Qt.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked if key in self.left_out else Qt.Checked)
            self.list.addItem(item)
        self.list.blockSignals(False)
        self._count()

    def _count(self):
        for i in range(self.groups.count()):
            item = self.groups.item(i)
            name = item.data(Qt.UserRole)
            members = self._members(name)
            n = sum(self.choices.key(e) not in self.left_out for e in members)
            item.setText(f"{tr(name) if name == ALL else name}   {n} / {len(members)}")        # the groups are called as on the pedal
            hits = self.found is None or any(self.choices.key(e) in self.found for e in members)
            item.setForeground(QColor(C["text"] if hits else C["muted"]))
        self.everything.setVisible(bool(self.left_out))

    def _ticked(self, item):
        key = item.data(Qt.UserRole)
        (self.left_out.discard if item.checkState() == Qt.Checked else self.left_out.add)(key)
        self._count()
        self._later.start()

    def _set_shown(self, on: bool):
        shown = {self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())}
        self.left_out = self.left_out - shown if on else self.left_out | shown
        self._fill()
        self._later.start()

    def _everything(self):
        self.left_out = set()
        self._fill()
        self._later.start()

    def measure(self):
        free = self.choices.free(self.left_out)
        self.meter.show_free(free, free - self.full)


class EffectChoiceCard(Card):
    changed = Signal()

    def __init__(self, settings):
        super().__init__(tr("Effects"))
        self.settings, self.choices, self.left_out, self.presets = settings, None, set(), []
        top = QHBoxLayout()
        self.count = label("", role="strong")
        top.addWidget(self.count, 1)
        top.addWidget(help_button(
            tr("Every effect takes some of the pedal's memory for the firmware. Leave out what you never use and there is room for "
               "new ones. The rest sounds and works as before.\n\nA preset with an effect you left out still plays: that block just "
               "lets the sound through. Its settings stay in the preset, and it works again when you install a firmware with the "
               "effect. Cabinets take no room here: unticking them only makes the list on the pedal shorter.")))
        self.button = QPushButton(tr("Choose effects…"))
        self.button.clicked.connect(self.choose)
        top.addWidget(self.button)
        self.body.addLayout(top)
        self.meter = Meter()
        self.body.addWidget(self.meter)
        self.warning = label("", role="small")
        self.body.addWidget(self.warning)

    def set_firmware(self, firmware):
        effect_map = firmware.effect_map() if firmware else None
        self.choices = Choices(firmware.load(), effect_map) if effect_map else None
        self.setVisible(self.choices is not None)
        if self.choices:
            saved = str(self.settings.value(SETTING, "") or "").split()
            self.left_out = set(saved) & set(self.choices.effects)
            self._show()

    def set_presets(self, records):
        """The presets that go into the file: the card says when one of them needs an effect that is left out."""
        self.presets = [model.parse_record(r) for r in records]
        if self.choices:
            self._show()

    def choose(self):
        dialog = EffectChoiceDialog(self.choices, self.left_out, self)
        if dialog.exec():
            self.set_left_out(dialog.left_out)

    def set_left_out(self, left_out):
        self.left_out = set(left_out)
        self.settings.setValue(SETTING, " ".join(sorted(self.left_out)))
        self._show()
        self.changed.emit()

    def missing(self) -> dict:
        """{name of an effect that is left out: the presets that use it}"""
        out, gone = {}, self.choices.with_twins(self.left_out) if self.choices else set()
        for patch in self.presets:
            for block in patch.blocks:
                if block.effect and Choices.key(block.effect) in gone:
                    names = out.setdefault(self.choices.cat.label(block.effect), [])
                    if patch.name not in names:
                        names.append(patch.name)
        return out

    def section0(self, section0: bytes) -> bytes:
        return self.choices.build(self.left_out) if self.choices else section0

    def _show(self):
        total = len(self.choices.effects)
        n = total - len(self.left_out)
        self.count.setText(tr("All {n} effects", n=total) if n == total else tr("{n} of {total} effects", n=n, total=total))
        free = self.choices.free(self.left_out)
        self.meter.show_free(free, free - self.choices.free(()) if self.left_out else 0)
        missing = self.missing()
        self.warning.setVisible(bool(missing))
        if missing:
            self.warning.setText("⚠ " + trn(len(missing), "Your presets use {n} effect you left out:", "Your presets use {n} effects you left out:")
                                 + " " + "; ".join(f"{e} ({', '.join(names)})" for e, names in sorted(missing.items())))
        self.set_warn(bool(missing))
