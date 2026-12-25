"""The library of scales, chords and intervals: what they are, how they sound, where they lie."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from gp100mods.i18n import tr
from gp100mods.music import exercises, synth
from gp100mods.music.fretboard import CAGED_SCALES, Shape, grips
from gp100mods.music.theory import INTERVAL_NAMES, pitch_class

from .fretboard_page import CAGED, CHORD, INTERVAL, LIBRARY, SCALE, show_system, swatches, system_box
from .learn_widgets import Grip, InstrumentBox, RootBox, Segments, bar_with_gap, button, heading, scrolled
from .neck import NOTES, Neck, scale_marks
from .theme import C, changed
from .widgets import Card, app_settings, label

GRIPS_PER_ROW = 5


def triads_in(scale, root: str) -> list[str]:
    """The chords that the notes of a seven-note scale make on each of them: C Dm Em F G Am Bdim."""
    if len(scale.steps) != 7:
        return []
    names, steps, out = scale.notes(root), scale.steps, []
    for i in range(7):
        third, fifth = (steps[(i + 2) % 7] - steps[i]) % 12, (steps[(i + 4) % 7] - steps[i]) % 12
        out.append(names[i] + {(4, 7): "", (3, 7): "m", (3, 6): "dim", (4, 8): "aug"}.get((third, fifth), "?"))
    return out


class TheoryPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio, s = studio, app_settings()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        self.root = RootBox(s.value("theory/root", "C", str))
        self.root.chosen.connect(lambda _: self._show())
        v.addLayout(heading(tr("Scales & chords"), label(tr("Root"), muted=True, wrap=False), self.root, InstrumentBox(studio)))
        body = QHBoxLayout()
        body.setSpacing(14)
        left = Card()
        left.setFixedWidth(306)
        self.kind = Segments([(SCALE, tr("Scales")), (CHORD, tr("Chords")), (INTERVAL, tr("Intervals"))], s.value("theory/kind", SCALE, str))
        self.kind.changed.connect(lambda _: self._fill())
        left.body.addWidget(self.kind)
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        bar_with_gap(self.list)
        self.list.currentItemChanged.connect(lambda *_: self._show())
        left.body.addWidget(self.list, 1)
        body.addWidget(left)

        inner = QWidget()
        rv = QVBoxLayout(inner)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.setSpacing(14)
        card = Card()
        self.title = label("", role="h2")
        card.body.addWidget(self.title)
        self.about = label("", muted=True)
        card.body.addWidget(self.about)
        self.legend = label("")
        self.legend.setTextFormat(Qt.RichText)
        card.body.addWidget(self.legend)
        self.chords = label("")
        card.body.addWidget(self.chords)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(button(tr("Hear"), self._hear))
        row.addWidget(button(tr("Show on the fretboard"), lambda: self._ask(self.studio.showScale)))
        self.practise = button(tr("Practise it"), self._practise)
        row.addWidget(self.practise)
        row.addStretch(1)
        card.body.addLayout(row)
        self.system = system_box()
        self.system.changed.connect(lambda _: self._show())
        card.body.addWidget(self.system, 0, Qt.AlignLeft)
        self.positions = Segments([])
        self.positions.changed.connect(lambda _: self._show())
        card.body.addWidget(self.positions, 0, Qt.AlignLeft)
        self.neck = Neck(studio.instrument)
        card.body.addWidget(self.neck)
        rv.addWidget(card)
        self.grips_card = Card(tr("Grips"))
        self.grips = QGridLayout()
        self.grips.setSpacing(8)
        self.grips.setColumnStretch(GRIPS_PER_ROW, 1)
        self.grips_card.body.addLayout(self.grips)
        rv.addWidget(self.grips_card)
        rv.addStretch(1)
        body.addWidget(scrolled(inner), 1)
        v.addLayout(body, 1)
        self.shape, self.cards = None, []
        studio.instrumentChanged.connect(self._instrument_changed)
        changed.signal.connect(lambda: self._fill(self.list.currentItem().data(Qt.UserRole)))        # the titles in the list have a colour of their own
        self._fill(s.value("theory/what", "major", str))

    def _fill(self, current=""):
        self.list.blockSignals(True)
        self.list.clear()
        group, chosen = None, None
        for id_, notes in LIBRARY[self.kind.value()].items():
            if notes.group != group and self.kind.value() != INTERVAL:
                group = notes.group
                head = QListWidgetItem(tr(group).upper())
                head.setFlags(Qt.NoItemFlags)
                font = head.font()
                font.setPixelSize(11)
                font.setBold(True)
                font.setLetterSpacing(QFont.AbsoluteSpacing, 1)
                head.setFont(font)
                head.setForeground(QColor(C["muted"]))
                head.setTextAlignment(Qt.AlignLeft | Qt.AlignBottom)
                head.setSizeHint(QSize(0, 36 if self.list.count() else 24))
                self.list.addItem(head)
            item = QListWidgetItem(tr(notes.name))
            item.setData(Qt.UserRole, id_)
            self.list.addItem(item)
            if chosen is None or id_ == current:
                chosen = item
        self.list.setCurrentItem(chosen)
        self.list.blockSignals(False)
        self._show()

    def notes(self):
        return LIBRARY[self.kind.value()][self.list.currentItem().data(Qt.UserRole)]

    def showEvent(self, e):
        show_system(self.system)
        self._show()
        super().showEvent(e)

    def _instrument_changed(self):
        self.neck.set_instrument(self.studio.instrument)
        self._show()

    def _show(self):
        item = self.list.currentItem()
        if item is None or not item.data(Qt.UserRole):
            return
        kind, notes, root = self.kind.value(), self.notes(), self.root.root()
        s = app_settings()
        for key, value in (("root", root), ("kind", kind), ("what", item.data(Qt.UserRole))):
            s.setValue(f"theory/{key}", value)
        self.title.setText(f"{root}{notes.symbol}  ·  {tr(notes.name)}" if kind == CHORD else f"{root}  {tr(notes.name)}")
        self.about.setText(tr(notes.about) if notes.about else ", ".join(tr(INTERVAL_NAMES[i]).lower() for i in notes.intervals))
        self.legend.setText(swatches(notes, root))
        chords = triads_in(notes, root) if kind == SCALE else []
        self.chords.setText(tr("Its chords: {chords}", chords="  ".join(chords)) if chords else "")
        self.chords.setVisible(bool(chords))
        self.shape = None
        self._choose_exercise(kind, notes, root)
        self._show_grips(grips(self.studio.instrument, root, notes) if kind == CHORD else [], root)
        self._draw()

    def _choose_exercise(self, kind, notes, root):
        """What "Practise it" opens. A scale that is learned in positions offers them, and the neck shows the chosen one."""
        scale = {"ionian": "major", "aeolian": "minor"}.get(notes.id, notes.id)          # the same scales under their mode names
        of_scale = [e for e in exercises.EXERCISES if kind == SCALE and e.scale == scale]
        built = [(e, e.build(self.studio.instrument, root)) for e in of_scale if e.position]
        positions = {e.position: (e, steps) for e, steps in built if steps}
        shaped = {p: v for p, v in positions.items() if p.isalpha()}                       # CAGED letters
        numbered = dict(sorted((p, v) for p, v in positions.items() if not p.isalpha()))   # boxes, or three notes per string
        self.system.setVisible(bool(shaped and numbered))
        positions = shaped if shaped and (self.system.value() == CAGED or not numbered) else numbered
        chosen = self.positions.value()
        self.positions.set_choices([(p, tr("{letter} shape", letter=p) if p.isalpha() else
                                     tr("Position {name}", name=p) if scale in CAGED_SCALES else tr("Box {number}", number=p)) for p in positions]
                                   if len(positions) > 1 else [], chosen)
        self.positions.setVisible(len(positions) > 1)
        self.exercise = next(iter(of_scale), None)
        if positions:
            self.exercise, steps = positions.get(self.positions.value()) or next(iter(positions.values()))
            if len(positions) > 1:
                self.shape = Shape(self.exercise.position, tuple(dict.fromkeys(p for s in steps for p in s.places)))
        self.practise.setVisible(self.exercise is not None)

    def _show_grips(self, shapes, root):
        for w in self.cards:
            self.grips.removeWidget(w)
            w.hide()
            w.deleteLater()
        self.cards = []
        for i, shape in enumerate(shapes[:10]):
            w = Grip(self.studio.instrument, shape, pitch_class(root))
            w.clicked.connect(self._pick)
            self.grips.addWidget(w, i // GRIPS_PER_ROW, i % GRIPS_PER_ROW)
            self.cards.append(w)
        self.grips_card.setVisible(bool(shapes))

    def _pick(self, shape):
        """A grip was clicked: show where it lies and let it sound. A second click shows the whole chord again."""
        self.shape = None if self.shape is shape else shape
        for w in self.cards:
            w.set_current(w.shape is self.shape)
        self._draw()
        if self.shape:
            self.studio.play(synth.strum(self.studio.instrument.pitch(*p) for p in shape.places))

    def _draw(self):
        self.neck.show_marks(scale_marks(self.studio.instrument, self.root.root(), self.notes(), NOTES, True, self.shape))

    def _hear(self):
        g, notes, kind = self.studio.instrument, self.notes(), self.kind.value()
        if self.shape:
            pitches = [g.pitch(*p) for p in self.shape.places]
        else:
            low = 48 + pitch_class(self.root.root())
            pitches = [low + k for k in notes.steps] + ([low + 12] if kind == SCALE else [])
        one_by_one = [(i * .3, synth.pluck(p, 1.0), .5) for i, p in enumerate(pitches)]
        if kind == SCALE:
            self.studio.play(synth.mix(one_by_one, len(pitches) * .3 + 1))
        else:                                                     # one by one, then together
            self.studio.play(synth.mix(one_by_one + [(len(pitches) * .3 + .2, synth.strum(pitches), 1.0)], len(pitches) * .3 + 2.6))

    def _ask(self, signal):
        from .main import FRETBOARD_PAGE
        self.studio.window.show_page(FRETBOARD_PAGE)
        signal.emit(self.notes().id if self.kind.value() != INTERVAL else self.list.currentItem().data(Qt.UserRole), self.root.root())

    def _practise(self):
        from .main import PRACTICE_PAGE
        self.studio.window.show_page(PRACTICE_PAGE)
        self.studio.practise.emit(self.exercise.id, self.root.root())
