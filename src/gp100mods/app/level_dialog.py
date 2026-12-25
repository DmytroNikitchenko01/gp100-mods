"""Make presets equally loud: every one gets the same riff through its effects, as it is saved, and its Level is calculated from what comes out.
Where the Level is not enough, volume knobs of its effects go up, those that change nothing else: some are known to, the others are tried on the
pedal (editor/loudness.py)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QGridLayout, QHBoxLayout, QHeaderView, QProgressBar, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from gp100mods.editor import loudness, model
from gp100mods.i18n import tr
from gp100mods.music import riff
from gp100mods.music.audio import RATE

from .output_problem import OutputProblem
from .through import NoSound, Through
from .widgets import label

CHOOSE, MEASURING, RESULT, SAVING, DONE = range(5)
CLOSE_DB = .7                                                 # a step of the Level is as much as this at 13 and less above


class LevelDialog(QDialog):
    measure = Signal(object, object, object)                  # EditorWorker.measure_presets: slots, sound, Through
    try_knobs = Signal(object, object, object)                # EditorWorker.try_knobs: {slot: dB}, sound, Through
    write = Signal(object)                                    # EditorWorker.write_levels: [(slot, name, level before, new level, (loudness.Raise, ...))]

    def __init__(self, presets, studio, own_riff=None, parent=None):
        """presets: [(slot, name)]."""
        super().__init__(parent)
        self.presets, self.studio, self.own_riff = list(presets), studio, own_riff
        self.names, self.rows = dict(self.presets), {slot: i for i, (slot, _) in enumerate(self.presets)}
        self.measured, self.notes, self.new, self.found = {}, {}, {}, {}      # found: {slot: [loudness.Found]}
        self.through, self.state, self.sound = None, CHOOSE, None
        self.setWindowTitle(tr("Equal loudness"))
        self.setMinimumWidth(620)
        box = QVBoxLayout(self)
        box.setSpacing(12)
        box.addWidget(label(tr("The same riff plays through every chosen preset, exactly as it is saved: effects that are switched off stay off. "
                               "You will hear it. Nothing is changed until you press Save.") + " " +
                            tr("If a preset's own level is not enough, volume knobs of its effects go up: the pedal tries them, and only those that leave the sound "
                               "as it is are used.")))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        self.source, self.like = QComboBox(), QComboBox()
        if own_riff is not None:
            self.source.addItem(tr("My riff ({n} s)", n=round(len(own_riff) / RATE)), True)
        self.source.addItem(tr("Built-in riff"), False)
        self.like.addItem(tr("their average"), None)
        for slot, name in self.presets:
            self.like.addItem(f"{slot + 1:02d}  {name}", slot)
        self.like.currentIndexChanged.connect(self._calculate)
        for i, (text, combo) in enumerate(((tr("Play"), self.source), (tr("As loud as"), self.like))):
            combo.setAccessibleName(text)
            grid.addWidget(label(text, wrap=False), i, 0)
            grid.addWidget(combo, i, 1)
        grid.setColumnStretch(1, 1)
        box.addLayout(grid)
        self.table = QTableWidget(len(self.presets), 4)
        self.table.setAccessibleName(tr("Presets"))
        self.table.setHorizontalHeaderLabels([tr("Preset"), tr("Now"), tr("Level"), ""])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setShowGrid(False)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)      # a long note takes two lines
        head = self.table.horizontalHeader()
        head.setMinimumHeight(30)
        head.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for column, mode in enumerate((QHeaderView.ResizeToContents,) * 3 + (QHeaderView.Stretch,)):
            head.setSectionResizeMode(column, mode)
        for slot, name in self.presets:
            for column in range(4):
                self.table.setItem(self.rows[slot], column, QTableWidgetItem(f"{slot + 1:02d}  {name}" if not column else ""))
        self.table.setMinimumHeight(200)
        box.addWidget(self.table, 1)
        self.problem = OutputProblem()
        self.problem.changed.connect(lambda _good: self._set(self.state, self.text.text()))
        box.addWidget(self.problem)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximum(len(self.presets))
        box.addWidget(self.bar)
        self.text = label("", role="small")
        box.addWidget(self.text)
        row = QHBoxLayout()
        row.addStretch(1)
        self.close_btn, self.go_btn = QPushButton(), QPushButton()
        self.go_btn.setProperty("primary", True)
        self.go_btn.setDefault(True)
        self.close_btn.clicked.connect(self.reject)
        self.go_btn.clicked.connect(self._go)
        row.addWidget(self.close_btn)
        row.addWidget(self.go_btn)
        box.addLayout(row)
        self.problem.check()
        self._set(CHOOSE)

    def _set(self, state, text=""):
        self.state = state
        busy = state in (MEASURING, SAVING)
        self.bar.setVisible(busy)
        self.source.setEnabled(state in (CHOOSE, RESULT))
        self.like.setEnabled(state in (CHOOSE, RESULT))
        self.close_btn.setText(tr("Stop") if busy else tr("Close"))
        self.close_btn.setEnabled(state != SAVING)            # it takes a second for each preset; half of them saved helps nobody
        self.go_btn.setText(tr("Find more volume") if state == RESULT and self.missing() else
                            tr("Save") if state == RESULT and self.changes() else tr("Measure"))
        self.go_btn.setVisible(state != DONE)
        self.go_btn.setEnabled(not busy and (self.problem.good or state == RESULT and not self.missing() and bool(self.changes())))
        self.text.setText(text)

    def changes(self) -> list:
        return [(slot, self.names[slot], self.measured[slot][1], new.level, new.knobs) for slot, new in self.new.items()
                if new.level != self.measured[slot][1] or new.knobs]

    def missing(self) -> dict:
        """{slot: dB} of the presets whose other volume knobs should be tried."""
        like = self.like.currentData()
        return loudness.missing(self.measured, like, self.found) if len(self.measured) > 1 and (like is None or like in self.measured) else {}

    def _go(self):
        if self.state == RESULT and self.missing():
            if self.problem.check() and self._open_through():
                self._try()
            return
        if self.state == RESULT and self.changes():
            changes = self.changes()
            self.bar.setMaximum(len(changes))
            self.bar.setValue(0)
            self._set(SAVING, tr("Saving…"))
            self.write.emit(changes)
            return
        if not self.problem.check():
            return
        self.measured, self.notes, self.new, self.found = {}, {}, {}, {}
        self._fill()
        if not self._open_through():
            return
        self.bar.setMaximum(len(self.presets))
        self.bar.setValue(0)
        self._set(MEASURING, tr("Listening to the presets…"))
        sound = self.own_riff if self.source.currentData() else riff.built_in()
        self.sound = riff.busiest(sound, riff.MEASURE_S)
        self.measure.emit([slot for slot, _ in self.presets], self.sound, self.through)

    def _open_through(self) -> bool:
        self.through = Through(self.studio)
        try:
            self.through.open()
            return True
        except NoSound as e:
            self._measured_all(str(e))
            return False

    def _try(self):
        wanted = self.missing()
        self.bar.setMaximum(len(wanted))
        self.bar.setValue(0)
        self._set(MEASURING, tr("Trying the volume knobs of the effects…"))
        for slot in wanted:
            self.table.item(self.rows[slot], 3).setText(tr("Looking for more volume…"))
        self.try_knobs.emit(wanted, self.sound, self.through)

    def knobs_tried(self, slot, found):
        self.found[slot] = found
        self.bar.setValue(self.bar.value() + 1)
        self.table.item(self.rows[slot], 3).setText("")

    def trying_ended(self, error: str):
        for slot in self.missing():                           # stopped: what is known has to do
            self.found[slot] = []
        self._measured_all(error)

    def preset_measured(self, slot, result, note: str):
        """result: (loudness, level, peak, Patch) or None, with the reason in `note`."""
        if result is not None:
            self.measured[slot] = result
        self.notes[slot] = note
        self.bar.setValue(self.bar.value() + 1)
        self.table.item(self.rows[slot], 3).setText(note)
        self.table.scrollToItem(self.table.item(self.rows[slot], 0))

    def measuring_ended(self, error: str):
        if not error and self.through is not None and self.missing():
            self._try()
        else:
            self._measured_all(error)

    def _measured_all(self, error: str):
        if self.through is not None:
            self.through.close()
            self.through = None
        self._set(RESULT, error)
        self._calculate(error=error)

    def _calculate(self, _index=0, error=""):
        if self.state != RESULT:
            return
        like = self.like.currentData()
        self.new = {}
        text = error
        if like is not None and like not in self.measured:
            text = text or tr("That preset could not be measured. Choose another one.")
        elif len(self.measured) > 1:
            self.new, self.aim = loudness.equal(self.measured, like, self.found)
            if any(c.away < -CLOSE_DB for c in self.new.values()) and not self.missing():
                text = text or tr("To make them all equal, choose the softest one under “As loud as”.")
            text = text or (tr("Press Save to store the new levels on the pedal.") if self.changes() else tr("They are equally loud already."))
        else:
            text = text or tr("Fewer than two presets could be measured.")
        self._fill()
        self._set(RESULT, text)

    def _fill(self):
        for slot, row in self.rows.items():
            now = level = ""
            note = self.notes.get(slot, "")
            if slot in self.new:
                loud, before = self.measured[slot][:2]
                new, away = self.new[slot].level, self.new[slot].away
                now, level = tr("{db} dB", db=f"{round(loud - self.aim, 1) + 0.0:+.1f}"), f"{before} → {new}" if new != before else str(before)
                turned = [f"{model.catalog().label(k.effect)}: {k.name} {k.before:g} → {k.value:g}" for k in self.new[slot].knobs]
                note = "\n".join(x for x in (note, *turned) if x)
                if away < -CLOSE_DB:
                    note = "\n".join(x for x in (note, tr("Louder only with another sound. Still {db} dB softer.", db=f"{-away:.1f}")) if x)
            for column, text in ((1, now), (2, level), (3, note)):
                self.table.item(row, column).setText(text)
                self.table.item(row, column).setToolTip(text if column == 3 else "")

    def preset_written(self, slot):
        self.bar.setValue(self.bar.value() + 1)

    def writing_ended(self, count: int, error: str):
        self._set(DONE, error or tr("Saved. The presets are equally loud now."))
        if error and count:
            self.text.setText(error + " " + tr("Saved until then: {n}.", n=count))

    def abort(self):
        """The window closes, or the pedal is gone."""
        if self.through is not None:
            self.through.close()
            self.through = None

    def reject(self):
        if self.state == SAVING:
            return
        if self.state == MEASURING:
            self.through.cancelled.set()                      # the worker puts the pedal back and says when it is done
            self.close_btn.setEnabled(False)
            return
        super().reject()
