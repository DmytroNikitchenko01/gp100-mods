"""The page to hear the drum kits with the pedal's own rhythms and to mix one's own; and its row on the Build page. The chosen kit goes into
the firmware. The rhythms come from the user's official file, so the page needs it."""
from __future__ import annotations

import time

import numpy as np
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLineEdit, QMessageBox, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from gp100mods import drum_mix, drums
from gp100mods.editor.protocol import GENRES, STYLES
from gp100mods.i18n import tr
from gp100mods.music import beats

from .learn_widgets import button
from .look import help_button
from .theme import C, keyboard_focus
from .widgets import Card, NoWheelComboBox, NoWheelSlider, app_settings, centred, label

FIRST_STYLE = STYLES.index(("Rock", "Rock 1"))
VOLUME = "drum_kits/volume"                               # percent, of this page only
KITS_PER_ROW, STYLES_PER_ROW = 4, 8


def clear(layout):
    while layout.count():
        w = layout.takeAt(0).widget()
        if w is not None:
            w.hide()
            w.deleteLater()


def as_floats(mix: drum_mix.Mix, section0: bytes) -> list:
    return [x.astype(np.float32) / 32768 for x in drum_mix.sounds(mix, section0)]


class DrumKitRow(QWidget):
    changed = Signal()
    opened = Signal()

    def __init__(self, settings, get_parts):
        super().__init__()
        self.get_parts, self.kits = get_parts, drum_mix.Kits(settings)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(10)
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(label(tr("Drum kit"), role="strong"))
        self.about = label("", role="small")
        text.addWidget(self.about)
        row.addLayout(text, 1)
        row.addWidget(help_button(tr("The sounds of the pedal's drums. The rhythms stay the same.")), 0, Qt.AlignVCenter)
        self.button = button(tr("Listen and choose..."), self.opened.emit)
        row.addWidget(self.button, 0, Qt.AlignVCenter)
        self.refresh()

    @property
    def id(self) -> str:
        return self.kits.id

    def choose(self, id_: str):
        self.kits.choose(id_)
        self.tell()

    def tell(self):
        self.refresh()
        self.changed.emit()

    def refresh(self):
        name, loaded = self.kits.name(), self.get_parts() is not None
        self.button.setEnabled(loaded)
        about = tr("Your own kit") if self.id in self.kits.own else tr(drums.BY_ID[self.id].about)
        self.about.setText(f"{name}. {about}" if loaded else tr("{kit}. Load the official firmware to choose another", kit=name))

    def sounds(self) -> list | None:
        """For the rhythms the computer plays, as the pedal has them with this kit. None = no official file."""
        parts = self.get_parts()
        return as_floats(self.kits.mix(), parts.section0) if parts else None

    def build(self) -> drums.Kit | None:
        """For the firmware; None = Valeton's own sounds stay."""
        if self.id == drums.VALETON:
            return None
        if self.id in self.kits.own:
            return drum_mix.build(self.kits.mix(), self.get_parts().section0)
        return drums.load_kit(self.id)


class KitCard(QPushButton):
    def __init__(self, id_: str, name: str, about: str, credit: str):
        super().__init__()
        self.id = id_
        self.setProperty("segment", True)
        self.setCheckable(True)
        self.setMinimumHeight(100)
        self.setAccessibleName(f"{name}, {about}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(2)
        for text, role in ((name, "strong"), (about, "small"), (credit, "small")):
            w = label(text, role=role)
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
            lay.addWidget(w)
        lay.addStretch(1)


class Steps(QWidget):
    """The hits of the rhythm, a line for each sound, and where it is now."""
    ROW, LEFT = 20, 96

    def __init__(self):
        super().__init__()
        self.hits, self.length, self.used, self.muted, self.at = [], 1, [], [], None
        self.setAccessibleName(tr("Rhythm"))

    def show_pattern(self, pattern, muted):
        self.hits, self.length = pattern
        self.used, self.muted = sorted({slot for _, slot, _ in self.hits}), muted
        self.setFixedHeight(self.ROW * len(self.used))
        self.update()

    def set_at(self, tick):
        if tick != self.at:
            self.at = tick
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        width = self.width() - self.LEFT - 6
        x = lambda tick: self.LEFT + tick / self.length * width      # noqa: E731
        for tick in range(0, self.length + 1, beats.QUARTER):
            p.fillRect(QRectF(x(tick), 0, 1, self.height()), QColor(C["border"]))
        for i, slot in enumerate(self.used):
            p.setPen(QColor(C["muted"]))
            p.drawText(QRectF(0, i * self.ROW, self.LEFT, self.ROW), Qt.AlignVCenter, tr(drum_mix.SLOT_NAMES[slot]))
            for tick, s, gain in self.hits:
                if s == slot:
                    c = QColor(C["accent"])
                    c.setAlphaF(.15 if slot in self.muted else .3 + .7 * gain / 127)
                    p.fillRect(QRectF(x(tick), i * self.ROW + 4, 5, self.ROW - 8), c)
        if self.at is not None:
            p.fillRect(QRectF(x(self.at), 0, 2, self.height()), QColor(C["text"]))


class SoundRow:
    """One of the 13 sounds in the table: hear it, where it comes from, how loud."""

    def __init__(self, page, grid, slot: int):
        self.slot = slot
        name = tr(drum_mix.SLOT_NAMES[slot])
        self.hear = button(name, lambda: page.hear(slot), tip=tr("Click to hear it"))
        self.source = NoWheelComboBox()
        self.source.setAccessibleName(tr("{sound}: kit", sound=name))
        for kit in drums.KITS:
            self.source.addItem(kit.name, kit.id)
        self.source.activated.connect(lambda _: page.set_source(slot, self.source.currentData()))
        self.level = NoWheelSlider(Qt.Horizontal)
        self.level.setAccessibleName(tr("{sound}: level", sound=name))
        self.level.setRange(0, drum_mix.LOUDEST)
        self.level.setSingleStep(5)
        self.level.valueChanged.connect(lambda v: page.set_level(slot, v))
        self.level.sliderReleased.connect(lambda: page.hear_quietly(slot))
        self.percent = label("", role="small", wrap=False)
        self.percent.setMinimumWidth(44)
        self.mute = QPushButton(tr("Mute"))
        self.mute.setProperty("chip", True)
        self.mute.setCheckable(True)
        self.mute.setAccessibleName(tr("{sound}: mute", sound=name))
        self.mute.clicked.connect(lambda on: page.set_mute(slot, on))
        self.note = label("", role="small", wrap=False)
        self.note.setMinimumWidth(90)
        for column, w in enumerate((self.hear, self.source, self.level, self.percent, self.mute, self.note)):
            grid.addWidget(w, slot, column)

    def show(self, mix: drum_mix.Mix):
        self.source.setCurrentIndex(self.source.findData(mix.source(self.slot)))
        self.level.blockSignals(True)
        self.level.setValue(mix.levels.get(self.slot, 100))
        self.level.blockSignals(False)
        self.percent.setText(f"{self.level.value()} %")
        self.mute.setChecked(self.slot in mix.muted)


class DrumKitPage(QWidget):
    leave = Signal()
    broken = Signal(object, str)

    def __init__(self, studio, row: DrumKitRow, beat=None):
        super().__init__()
        self.studio, self.row, self.kits, self.beat = studio, row, row.kits, beat
        self.section0, self.patterns, self.style_ = b"", None, FIRST_STYLE
        self.player = self.groove = None
        self.extra, self.heard = [], []                       # sounds clicked while it plays; (time, tick) of what will be heard
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 16, 24, 0)
        outer.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(button("‹ " + tr("Firmware"), self.leave.emit, link=True))
        top.addWidget(label(tr("Drum kit"), role="h2", wrap=False))
        top.addWidget(label(tr("The selected kit goes into the firmware."), role="small"), 1)
        outer.addLayout(top)
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.play = button(tr("Play"), self.toggle, primary=True)
        self.play.setMinimumWidth(90)
        bar.addWidget(self.play)
        bar.addWidget(button("‹", lambda: self.step(-1), tip=tr("Previous rhythm")))
        self.now = label("", role="strong", wrap=False)
        self.now.setAlignment(Qt.AlignCenter)
        self.now.setMinimumWidth(170)
        bar.addWidget(self.now)
        bar.addWidget(button("›", lambda: self.step(1), tip=tr("Next rhythm")))
        bar.addSpacing(10)
        bar.addWidget(label(tr("Tempo"), wrap=False))
        self.tempo = NoWheelSlider(Qt.Horizontal)
        self.tempo.setAccessibleName(tr("Tempo"))
        self.tempo.setRange(40, 240)
        self.bpm = label("", wrap=False)
        self.bpm.setMinimumWidth(66)
        self.tempo.valueChanged.connect(self._tempo_changed)
        self.tempo.setValue(120)
        bar.addWidget(self.tempo, 1)
        bar.addWidget(self.bpm)
        bar.addWidget(label(tr("Volume"), wrap=False))
        self.volume = NoWheelSlider(Qt.Horizontal)
        self.volume.setAccessibleName(tr("Volume"))
        self.volume.setRange(0, 100)
        self.volume.setValue(app_settings().value(VOLUME, 100, int))
        self.volume.setMaximumWidth(160)
        self.volume.valueChanged.connect(self._volume_changed)
        bar.addWidget(self.volume, 1)
        outer.addLayout(bar)
        self.note = label("", role="small")
        self.note.hide()
        outer.addWidget(self.note)

        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 10, 24)
        lay.setSpacing(12)
        card = Card(tr("Kits"))
        self.cards = QGridLayout()
        self.cards.setSpacing(8)
        for c in range(KITS_PER_ROW):
            self.cards.setColumnStretch(c, 1)
        card.body.addLayout(self.cards)
        lay.addWidget(card)

        card = Card(tr("Rhythm"))
        self.genres = QHBoxLayout()
        self.genres.setSpacing(6)
        self.genre_buttons, self.genre_group = {}, QButtonGroup(self)
        for genre in GENRES:
            b = self._chip(tr(genre), self.genre_group)
            b.clicked.connect(lambda _=False, g=genre: self.set_style(next(i for i, s in enumerate(STYLES) if s[0] == g)))
            self.genre_buttons[genre] = b
            self.genres.addWidget(b)
        self.genres.addStretch(1)
        card.body.addLayout(self.genres)
        self.styles = QGridLayout()
        self.styles.setSpacing(6)
        for c in range(STYLES_PER_ROW):
            self.styles.setColumnStretch(c, 1)
        self.style_buttons, self.style_group, self.genre_shown = {}, QButtonGroup(self), None
        card.body.addLayout(self.styles)
        self.steps = Steps()
        card.body.addWidget(self.steps)
        lay.addWidget(card)

        card = Card(tr("Mix your own"))
        head = QHBoxLayout()
        self.mix_note = label("", role="small")
        head.addWidget(self.mix_note, 1)
        self.new = button(tr("New from this kit"), self.copy)
        self.rename = button(tr("Rename..."), self.ask_name)
        self.delete = button(tr("Delete"), self.ask_delete)
        for b in (self.new, self.rename, self.delete):
            head.addWidget(b)
        card.body.addLayout(head)
        table = QGridLayout()
        table.setHorizontalSpacing(12)
        table.setVerticalSpacing(6)
        table.setColumnMinimumWidth(0, 120)
        table.setColumnMinimumWidth(1, 170)
        table.setColumnStretch(2, 1)
        self.rows = [SoundRow(self, table, slot) for slot in range(drums.SLOTS)]
        card.body.addLayout(table)
        lay.addWidget(card)
        lay.addStretch(1)
        holder = QWidget()
        holder.setLayout(centred(content))
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.NoFrame)
        self.area.setWidget(holder)
        outer.addWidget(self.area, 1)

        self.kit_group = QButtonGroup(self)
        self.broken.connect(self._broken)
        self.timer = QTimer(self, interval=30)
        self.timer.timeout.connect(self._show_place)
        if beat is not None:
            beat.begins.connect(self.stop)                    # one rhythm at a time
        for signal in (getattr(studio, "performs", None), getattr(getattr(studio, "place", None), "changed", None)):
            if signal is not None:
                signal.connect(self.stop)

    @staticmethod
    def _chip(text, group) -> QPushButton:
        b = QPushButton(text.replace("&", "&&"))
        b.setProperty("chip", True)
        b.setCheckable(True)
        group.addButton(b)
        return b

    # ---- shown and left
    def showEvent(self, e):
        super().showEvent(e)
        self.load()

    def hideEvent(self, e):
        self.stop()
        super().hideEvent(e)

    def load(self):
        parts = self.row.get_parts()
        self.section0 = parts.section0 if parts else b""
        self.patterns = beats.patterns(self.section0)
        for w in (self.play, self.area):
            w.setEnabled(self.patterns is not None)
        if self.patterns is None:
            self.note.setText(tr("Load the official firmware first."))
            self.note.show()
            return
        self.note.hide()
        self.played = {slot for hits, _ in self.patterns for _, slot, _ in hits}
        self._show_cards()
        self.set_style(self.style_)

    # ---- kits
    def _show_cards(self):
        for b in self.kit_group.buttons():
            self.kit_group.removeButton(b)
        clear(self.cards)
        every = [(k.id, k.name, tr(k.about), k.credit) for k in drums.KITS]
        every += [(id_, m.name, tr("Your own kit"), tr("From {kit}", kit=drums.BY_ID[m.base].name)) for id_, m in self.kits.own.items()]
        for i, kit in enumerate(every):
            b = KitCard(*kit)
            b.setChecked(b.id == self.kits.id)
            b.clicked.connect(lambda _=False, id_=b.id: self.choose(id_))
            self.kit_group.addButton(b)
            self.cards.addWidget(b, i // KITS_PER_ROW, i % KITS_PER_ROW)
        keyboard_focus(self)
        self._show_mix()

    def _show_mix(self):
        mix, own = self.kits.mix(), self.kits.id in self.kits.own
        self.rename.setVisible(own)
        self.delete.setVisible(own)
        self.mix_note.setText(tr("Changes are kept in “{kit}”.", kit=mix.name) if own else
                              tr("Take any sound from any kit. A change makes a new kit of your own; the ready one stays as it is."))
        for r in self.rows:
            r.show(mix)
        if self.patterns is not None:
            self._show_pattern()

    def _show_pattern(self):
        pattern = self.patterns[self.style_]
        used = {slot for _, slot, _ in pattern[0]}
        self.steps.show_pattern(pattern, self.kits.mix().muted)
        for r in self.rows:
            r.note.setText(tr("in this rhythm") if r.slot in used else "" if r.slot in self.played else tr("in no rhythm"))

    def choose(self, id_: str):
        self.kits.choose(id_)
        for b in self.kit_group.buttons():
            b.setChecked(b.id == id_)
        self._show_mix()
        self._changed()

    def _changed(self):
        """The kit sounds different now: the rhythm goes on with it."""
        if self.groove is not None:
            self.groove.sounds = self._sounds()
        self.row.tell()

    def _own(self) -> drum_mix.Mix:
        """The kit to change. A ready one is copied first."""
        if self.kits.id not in self.kits.own:
            self.copy()
        return self.kits.mix()

    def _free_name(self) -> str:
        names, n = {m.name for m in self.kits.own.values()}, 1
        while tr("My kit {n}", n=n) in names:
            n += 1
        return tr("My kit {n}", n=n)

    def copy(self):
        self.kits.copy(self._free_name())
        self._show_cards()
        self._changed()

    def ask_name(self):
        name, ok = QInputDialog.getText(self, tr("Rename"), tr("Name of the kit"), QLineEdit.Normal, self.kits.mix().name)
        if ok and name.strip():
            self.kits.mix().name = name.strip()[:30]
            self.kits.save()
            self._show_cards()
            self.row.tell()

    def ask_delete(self):
        if QMessageBox.question(self, tr("Delete"), tr("Delete “{kit}”?", kit=self.kits.mix().name)) == QMessageBox.Yes:
            self.kits.delete()
            self._show_cards()
            self._changed()

    # ---- the table
    def _edited(self):
        self.kits.save()
        self._show_mix()
        self._changed()

    def set_source(self, slot: int, id_: str):
        if id_ == self.kits.mix().source(slot):
            return
        mix = self._own()
        mix.sources[slot] = id_
        if id_ == mix.base:
            del mix.sources[slot]
        self._edited()
        self.hear_quietly(slot)

    def set_level(self, slot: int, percent: int):
        self._own().levels[slot] = percent
        self._edited()

    def set_mute(self, slot: int, on: bool):
        mix = self._own()
        mix.muted = sorted({*mix.muted, slot} if on else set(mix.muted) - {slot})
        self._edited()

    def hear(self, slot: int):
        """Also in the middle of a rhythm, through the same player."""
        mix = self.kits.mix()
        loud = drum_mix.sound(drum_mix.Mix(mix.base, "", mix.sources, mix.levels), slot, self.section0)
        x = loud.astype(np.float32) / 32768 * beats.LOUDEST
        if self.player is not None:
            self.extra.append(x)
        elif self.studio is not None:
            self.studio.play(x, self._gain())

    def hear_quietly(self, slot: int):
        """After a change: only if no rhythm lets one hear it."""
        if self.player is None:
            self.hear(slot)

    # ---- the rhythm
    def set_style(self, style: int):
        self.style_ = style
        genre, name = STYLES[style]
        if genre != self.genre_shown:
            for b in self.style_group.buttons():
                self.style_group.removeButton(b)
            clear(self.styles)
            self.style_buttons, self.genre_shown = {}, genre
            for n, i in enumerate(i for i, s in enumerate(STYLES) if s[0] == genre):
                b = self.style_buttons[i] = self._chip(STYLES[i][1], self.style_group)
                b.clicked.connect(lambda _=False, i=i: self.set_style(i))
                self.styles.addWidget(b, n // STYLES_PER_ROW, n % STYLES_PER_ROW)
        self.genre_buttons[genre].setChecked(True)
        self.style_buttons[style].setChecked(True)
        self.now.setText(f"{style + 1}. {name}")
        self._show_pattern()
        if self.groove is not None:
            self.groove = beats.Groove(self.patterns[style], self.tempo.value(), self.groove.sounds)

    def step(self, by: int):
        if self.patterns is not None:
            self.set_style((self.style_ + by) % len(STYLES))

    def _tempo_changed(self, bpm):
        self.bpm.setText(f"{bpm} BPM")
        if self.groove is not None:
            self.groove.bpm = bpm

    def _gain(self) -> float:
        return (self.volume.value() / 100) ** 2

    def _volume_changed(self, percent):
        app_settings().setValue(VOLUME, percent)
        if self.player is not None:
            self.player.gain = self._gain()

    def _sounds(self) -> list:
        return as_floats(self.kits.mix(), self.section0)

    def toggle(self):
        self.stop() if self.player is not None else self.start()

    def start(self):
        if self.beat is not None:
            self.beat.stop()
        self.studio.stop_playing()
        self.note.hide()
        self.heard, self.extra = [], []
        self.groove = beats.Groove(self.patterns[self.style_], self.tempo.value(), self._sounds())
        player = self.player = self.studio.player_class(lambda text: self.broken.emit(player, text), to=self.studio.output())
        player.gain = self._gain()

        def more():                                           # in the player's thread
            groove = self.groove
            if groove is None or player is not self.player:
                return
            while self.extra:
                groove.add(self.extra.pop(0))
            tick, length = groove.tick % groove.pattern[1], groove.pattern[1]
            player.add(groove.next(), starts=lambda at: self.heard.append((at, tick, length)), done=more)
        player.start()
        more()
        self.play.setText(tr("Stop"))
        self.timer.start()

    def stop(self, *_):
        player, self.player, self.groove = self.player, None, None
        if player is not None:
            player.stop()                                     # not only silent: sound to the pedal costs it power
        self.timer.stop()
        self.steps.set_at(None)
        self.play.setText(tr("Play"))

    def _show_place(self):
        now = time.perf_counter()
        while len(self.heard) > 1 and self.heard[1][0] <= now:
            self.heard.pop(0)
        if self.heard and self.heard[0][0] <= now and self.heard[0][2] == self.steps.length:
            self.steps.set_at(self.heard[0][1])

    def _broken(self, player, text):
        if player is self.player:
            self.stop()
            self.note.setText(tr(text))
            self.note.show()
