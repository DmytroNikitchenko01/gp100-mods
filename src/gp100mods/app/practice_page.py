"""Practice: the exercises, and playing one with a metronome while the app listens and marks."""
from __future__ import annotations

import random
import time

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QFrame, QGridLayout, QHBoxLayout, QPushButton, QSpinBox, QStackedWidget, QVBoxLayout,
                               QWidget)

from gp100mods.i18n import tr
from gp100mods.music.exercises import BEGINNER, BY_ID, EXERCISES, LEVELS, TOPICS, suggest
from gp100mods.music.theory import SCALES, SHARPS

from .bend_page import BendPage
from .jam_page import JamPage
from .learn_widgets import InstrumentBox, ResultCard, RootBox, Segments, TabStrip, button, heading, percent, scrolled
from .neck import Mark, Neck, scale_marks
from .session import Session, exercise_plan
from .studio import report_entry
from .theme import C, changed
from .widgets import Card, NoWheelSlider, app_settings, label

ANY_LEVEL, FAVOURITES = 0, -1
QUESTIONS = 12
JAM = "jam"                                  # opens the page without exercises: playing freely over chords


class Tile(QFrame):
    clicked = Signal(str)

    def __init__(self, id_: str, title: str, about: str, star=""):
        super().__init__()
        self.id = id_
        self.setObjectName("card")
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(title)
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 11, 14, 11)
        v.setSpacing(3)
        v.addWidget(label(star + title, role="strong"))
        v.addWidget(label(about, role="small", wrap=False))
        v.addStretch(1)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit(self.id)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.clicked.emit(self.id)
        else:
            super().keyPressEvent(e)


class ExerciseTile(Tile):
    def __init__(self, exercise, best, favourite: bool):
        done = tr("best {result}", result=percent(best)) if best is not None else tr("new")
        super().__init__(exercise.id, tr(exercise.title), f"{tr(LEVELS[exercise.level])}  ·  {done}", "★ " if favourite else "")


class PracticePage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)
        self.library = Library(studio)
        self.library.chosen.connect(self.open)
        self.stack.addWidget(self.library)
        self.player = ExercisePlayer(studio)
        self.player.back.connect(self._back)
        self.stack.addWidget(self.player)
        self.bends = BendPage(studio)
        self.bends.back.connect(self._back)
        self.stack.addWidget(self.bends)
        self.jam = JamPage(studio)
        self.jam.back.connect(self._back)
        self.stack.addWidget(self.jam)
        studio.practise.connect(self.open)

    def open(self, id_: str, root: str = ""):
        if id_ == JAM:
            self.jam.open(root)
            self.stack.setCurrentWidget(self.jam)
        elif id_ in BY_ID and BY_ID[id_].bends:
            self.bends.open(BY_ID[id_])
            self.stack.setCurrentWidget(self.bends)
        elif id_ in BY_ID:
            self.player.open(BY_ID[id_], root)
            self.stack.setCurrentWidget(self.player)

    def _back(self):
        self.library.refresh()
        self.stack.setCurrentWidget(self.library)


class Library(QWidget):
    chosen = Signal(str)

    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        v.addLayout(heading(tr("Practice"), InstrumentBox(studio)))
        self.jam = Tile(JAM, tr("Play over chords"), tr("Improvise over a chord loop. Nothing is marked."))
        self.jam.setProperty("choice", "main")                       # it stands out: no level, no topic, always there
        self.jam.clicked.connect(self.chosen)
        v.addWidget(self.jam)
        self.level = Segments([(ANY_LEVEL, tr("All levels"))] + [(k, tr(t)) for k, t in LEVELS.items()] + [(FAVOURITES, tr("★ Favourites"))],
                              app_settings().value("practice/level", BEGINNER, int))
        self.level.changed.connect(self._level_chosen)
        v.addWidget(self.level, 0, Qt.AlignLeft)
        self.inside = QWidget()
        self.list = QVBoxLayout(self.inside)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(8)
        v.addWidget(scrolled(self.inside), 1)
        self.refresh()

    def _level_chosen(self, level):
        app_settings().setValue("practice/level", level)
        self.refresh()

    def refresh(self):
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        level, liked = self.level.value(), favourites()
        self.best = {}
        for h in self.studio.history:
            if h.get("overall") is not None:
                self.best[h["id"]] = max(self.best.get(h["id"], 0), h["overall"])
        if level != FAVOURITES:
            self._group(tr("Next for you"), suggest(self.studio.history, level or 3, 3), liked)
            self._group(tr("Bends and vibrato"), [e for e in EXERCISES if e.bends], liked)      # for every level: it was not found below
        for topic in TOPICS:
            self._group(tr(topic), [e for e in EXERCISES if e.topic == topic and (level == FAVOURITES or e.listed and not e.bends) and (level == ANY_LEVEL or e.level == level or level == FAVOURITES and e.id in liked)], liked)
        if level == FAVOURITES and not liked:
            self.list.addWidget(label(tr("Open an exercise and click the star to find it here."), muted=True))
        self.list.addStretch(1)

    def _group(self, title, exercises, liked):
        if not exercises:
            return
        self.list.addWidget(label(title.upper(), role="caps"))
        box = QWidget()
        grid = QGridLayout(box)
        grid.setContentsMargins(0, 0, 0, 18)
        grid.setSpacing(10)
        for i in range(3):
            grid.setColumnStretch(i, 1)
        for i, e in enumerate(exercises):
            tile = ExerciseTile(e, self.best.get(e.id), e.id in liked)
            tile.clicked.connect(self.chosen)
            grid.addWidget(tile, i // 3, i % 3)
        for i in range(len(exercises), 3):                     # keeps the columns of all groups equally wide
            grid.addWidget(QWidget(), 0, i)
        self.list.addWidget(box)


def favourites() -> list:
    return [x for x in app_settings().value("practice/favourites", "", str).split(",") if x]


class ExercisePlayer(QWidget):
    back = Signal()

    def __init__(self, studio):
        super().__init__()
        self.studio, self.exercise, self.steps, self.quiz = studio, None, [], None
        inner = QWidget()
        v = QVBoxLayout(inner)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(button("‹ " + tr("All exercises"), self._leave, link=True))
        top.addStretch(1)
        top.addWidget(InstrumentBox(studio))
        v.addLayout(top)
        card = Card()
        row = QHBoxLayout()
        self.title = label("", role="h1")
        row.addWidget(self.title, 1)
        self.star = QPushButton("☆")
        self.star.setCheckable(True)
        self.star.setProperty("chip", True)
        self.star.setAccessibleName(tr("Favourite"))
        self.star.setToolTip(tr("Favourite"))
        self.star.clicked.connect(self._star)
        row.addWidget(self.star)
        card.body.addLayout(row)
        self.about = label("", muted=True)
        card.body.addWidget(self.about)

        self.options = QWidget()
        row = QHBoxLayout(self.options)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(label(tr("Root"), muted=True, wrap=False))
        self.root = RootBox()
        self.root.chosen.connect(lambda _: self._build())
        row.addWidget(self.root)
        row.addWidget(label(tr("Tempo"), muted=True, wrap=False))
        self.tempo = NoWheelSlider(Qt.Horizontal)
        self.tempo.setRange(40, 240)
        self.tempo.setAccessibleName(tr("Tempo"))
        self.bpm = QSpinBox()
        self.bpm.setRange(40, 240)
        self.bpm.setSuffix(" BPM")
        self.bpm.setAccessibleName(tr("Tempo"))
        self.tempo.valueChanged.connect(self.bpm.setValue)
        self.bpm.valueChanged.connect(self.tempo.setValue)
        self.bpm.valueChanged.connect(lambda _: self._show_steps())
        row.addWidget(self.tempo, 1)
        row.addWidget(self.bpm)
        row.addWidget(label(tr("Repeats"), muted=True, wrap=False))
        self.repeats = QSpinBox()
        self.repeats.setRange(1, 20)
        self.repeats.setAccessibleName(tr("Repeats"))
        row.addWidget(self.repeats)
        self.faster = QSpinBox()
        self.faster.setRange(0, 20)
        self.faster.setPrefix("+")
        self.faster.setSuffix(" BPM")
        self.faster.setAccessibleName(tr("Faster after every repeat"))
        self.faster.setToolTip(tr("Faster after every repeat"))
        row.addWidget(self.faster)
        for box in (self.bpm, self.repeats, self.faster):
            box.setAlignment(Qt.AlignCenter)
            box.setFixedWidth(100)
        card.body.addWidget(self.options)
        self.checks = QWidget()
        row = QHBoxLayout(self.checks)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(18)
        s = app_settings()
        self.count_in, self.click, self.guide = (QCheckBox(t) for t in (tr("Count-in"), tr("Metronome"), tr("Play the notes along")))
        for box, key, default in ((self.count_in, "count_in", True), (self.click, "metronome", True), (self.guide, "guide", False)):
            box.setChecked(s.value(f"practice/{key}", default, bool))
            box.toggled.connect(lambda on, k=key: app_settings().setValue(f"practice/{k}", on))
            row.addWidget(box)
        row.addStretch(1)
        card.body.addWidget(self.checks)
        self.neck = Neck(studio.instrument)
        card.body.addWidget(self.neck)
        self.strip = TabStrip()
        card.body.addWidget(self.strip)
        self.ask = label("", role="ask")
        self.ask.setAlignment(Qt.AlignCenter)
        card.body.addWidget(self.ask)
        self.note = label("", muted=True)
        card.body.addWidget(self.note)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.start_btn = button(tr("Start"), self.toggle, primary=True)
        row.addWidget(self.start_btn)
        self.hear_btn = button(tr("Hear it"), self._hear)
        row.addWidget(self.hear_btn)
        self.skip_btn = button(tr("Show the answer"), lambda: self.quiz and self.quiz.skip())
        row.addWidget(self.skip_btn)
        row.addStretch(1)
        card.body.addLayout(row)
        v.addWidget(card)
        self.result = ResultCard()
        self.slower = button(tr("Again, slower"), lambda: self._again(-10))
        self.again = button(tr("Again"), lambda: self._again(0))
        self.quicker = button(tr("Again, faster"), lambda: self._again(+5))
        for b in (self.slower, self.again, self.quicker):
            self.result.buttons.addWidget(b)
        self.result.buttons.addStretch(1)
        self.result.hide()
        v.addWidget(self.result)
        v.addStretch(1)
        out = QVBoxLayout(self)
        out.setContentsMargins(0, 0, 0, 0)
        self.area = scrolled(inner)
        out.addWidget(self.area)

        self.session = Session(studio, parent=self)
        self.session.judged.connect(self._judged)
        self.session.finished.connect(self._finished)
        self.session.failed.connect(self._failed)
        self.frame = QTimer(self)
        self.frame.setInterval(16)
        self.frame.timeout.connect(self._tick)
        studio.instrumentChanged.connect(self._instrument_changed)
        changed.signal.connect(self._draw)

    # ---- choosing
    def open(self, exercise, root=""):
        self.stop()
        self.exercise, self.steps = exercise, []             # setting the tempo draws the steps: not those of the one before
        self.title.setText(tr(exercise.title))
        self.about.setText(tr(exercise.about))
        s = app_settings()
        self.root.set_root(root or s.value(f"practice/root/{exercise.id}", exercise.root, str))
        self.bpm.setValue(s.value(f"practice/bpm/{exercise.id}", exercise.bpm, int))
        self.repeats.setValue(1)
        self.faster.setValue(0)
        self.star.setChecked(exercise.id in favourites())
        self.star.setText("★" if self.star.isChecked() else "☆")
        for w in (self.options, self.checks, self.strip, self.hear_btn):
            w.setVisible(not exercise.quiz)
        self.ask.setVisible(exercise.quiz)
        self.skip_btn.hide()
        self.result.hide()
        self._build()
        self.area.verticalScrollBar().setValue(0)

    def _star(self, on):
        liked = [x for x in favourites() if x != self.exercise.id] + ([self.exercise.id] if on else [])
        app_settings().setValue("practice/favourites", ",".join(liked))
        self.star.setText("★" if on else "☆")

    def _instrument_changed(self):
        self.stop()
        self.neck.set_instrument(self.studio.instrument)
        if self.exercise:
            self._build()

    def _build(self):
        self.stop()
        g = self.studio.instrument
        self.steps = self.exercise.build(g, self.root.root())
        possible = bool(self.steps)
        self.start_btn.setEnabled(possible)
        self.hear_btn.setEnabled(possible)
        self.ask.setText(tr("Ready?") if self.exercise.quiz else "")
        self.note.setText("" if possible else tr("This exercise does not exist in the tuning of this instrument."))
        self._show_steps()
        self._draw()

    def _show_steps(self):
        if self.exercise is None or self.exercise.quiz or self.session.running:
            return
        plan = exercise_plan(self.steps, self.studio.instrument, self.bpm.value(), count_in=False, metronome=False) if self.steps else None
        self.strip.show_targets(self.studio.instrument, plan.targets if plan else [], plan.tempos if plan else [])

    def _draw(self):
        """The neck: the notes of the exercise, on top of its scale if it has one."""
        if self.exercise is None:
            return
        if self.exercise.quiz:
            self.neck.show_marks({})
            return
        g, root = self.studio.instrument, self.root.root()
        used = {p for s in self.steps for p in s.places}
        notes = SCALES.get(self.exercise.scale)
        marks = scale_marks(g, root, notes) if notes else {}
        for place, m in marks.items():
            m.dim = place not in used
        for s, f in used:
            marks.setdefault((s, f), Mark(SHARPS[g.pitch(s, f) % 12], C["accent"]))
        self.neck.show_marks(marks)

    # ---- playing
    def toggle(self):
        if self.session.running or self.quiz:
            self.stop()
        elif self.exercise.quiz:
            self._start_quiz()
        else:
            self.start()

    def _plan(self, **more):
        return exercise_plan(self.steps, self.studio.instrument, self.bpm.value(), self.repeats.value(), self.faster.value(),
                             self.count_in.isChecked(), self.click.isChecked(), **more)

    def _hear(self):
        if self.session.running:
            self.stop()
            return
        self._begin(marking=False, guide=True)

    def start(self):
        s = app_settings()
        s.setValue(f"practice/root/{self.exercise.id}", self.root.root())
        s.setValue(f"practice/bpm/{self.exercise.id}", self.bpm.value())
        self._begin(marking=True, guide=self.guide.isChecked())

    def _begin(self, marking, guide):
        self.studio.stop_playing()
        plan = self._plan(guide=guide)
        self.result.hide()
        self.note.setText(tr("Play when the first note reaches the line.") if marking else "")
        self.strip.show_targets(self.studio.instrument, plan.targets, plan.tempos)
        self.strip.set_position(-plan.lead)
        self.session.marking = marking
        self.began = time.time()
        self.plan = plan
        self.session.start(plan)
        self._show_running()

    def _show_running(self):
        running = self.session.running or self.quiz is not None
        self.start_btn.setText(tr("Stop") if running else tr("Start"))
        for w in (self.options, self.checks, self.hear_btn):
            w.setEnabled(not running)
        self.skip_btn.setVisible(self.quiz is not None)
        if self.session.running:
            self.frame.start()
        else:
            self.frame.stop()
            self.neck.show_sounding({})

    def _tick(self):
        at = self.session.position()
        if at is None:
            return
        self.strip.set_position(at)
        now = {}
        for t in self.plan.targets:
            if t.time <= at < t.time + t.length:
                now = {p: 1.0 for p in t.places}
            elif t.time > at:
                break
        self.neck.show_sounding(now)
        if at < 0:
            beats = -at * self.bpm.value() / 60
            self.note.setText(tr("Starts in {beats}", beats=int(beats) + 1))
        elif self.note.text():
            self.note.setText("")

    def _judged(self, id_, verdict):
        self.strip.set_verdict(id_, verdict)

    def _failed(self, text):
        self.note.setText(tr(text))
        self._show_running()

    def _finished(self, report):
        self._show_running()
        if report is None:
            self._show_steps()
            return
        for v in report.verdicts:
            self.strip.set_verdict(v.target.id, v)
        self.strip.set_position(0)
        self.result.show_report(report)
        self.result.show()
        good = report.overall is not None and report.overall >= .9
        for b, main in ((self.slower, not good and (report.overall or 0) < .7), (self.quicker, good)):
            b.setProperty("primary", main)
            b.style().unpolish(b)
            b.style().polish(b)
        QTimer.singleShot(0, self, lambda: self.area.ensureWidgetVisible(self.result))
        if len(report.verdicts) >= 4:
            self.studio.remember(report_entry("exercise", self.exercise.id, self.exercise.title, report, time.time() - self.began, self.bpm.value(),
                                              root=self.root.root(), tuning=self.studio.instrument.tuning_notes))

    def _again(self, change):
        self.bpm.setValue(self.bpm.value() + change)
        self.start()

    def stop(self):
        if self.quiz:
            self.quiz.end()
        if self.session.running:
            self.session.stop()

    def _leave(self):
        self.stop()
        self.back.emit()

    def hideEvent(self, e):
        self.stop()
        super().hideEvent(e)

    # ---- finding notes
    def _start_quiz(self):
        self.result.hide()
        self.began = time.time()
        self.quiz = Quiz(self)
        self.quiz.begin()
        self._show_running()

    def quiz_over(self, right, asked, seconds):
        self.quiz = None
        self.neck.show_marks({})
        self._show_running()
        if not asked:
            self.ask.setText(tr("Ready?"))
            self.note.setText(self.studio.error)
            return
        self.ask.setText(f"{right} / {asked}")
        self.note.setText(tr("{seconds} seconds for a note on average.", seconds=f"{seconds:.1f}"))
        if asked >= 4:
            self.studio.remember({"kind": "exercise", "id": self.exercise.id, "title": self.exercise.title, "seconds": round(time.time() - self.began),
                                  "overall": round(right / asked, 4), "notes": round(right / asked, 4), "timing": None, "targets": asked,
                                  "answer_seconds": round(seconds, 2)})


class Quiz(QObject):
    """Asks for notes until enough were asked. A note counts when it was heard steadily; the string cannot be heard, so only notes that
    this string does not have are refused. A QObject: `heard` comes from the recording thread, and only for one of these Qt drops what is still
    on its way when the quiz is over."""

    def __init__(self, page: ExercisePlayer):
        super().__init__(page)
        self.page, self.studio = page, page.studio
        pool = list(page.steps)
        random.shuffle(pool)
        while len(pool) < QUESTIONS:
            pool += random.sample(page.steps, len(page.steps))
        self.questions, self.at = pool[:QUESTIONS], -1
        self.right, self.times, self.slips, self.steady, self.last = 0, [], False, 0, None
        self.waiting, self.begun, self.shift = False, False, 0          # shift: semitones a Pitch Shifter adds to what is heard
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.next)

    def begin(self):
        if self.studio.ear is None:
            self._go(None, 0)
        else:
            self.page.ask.setText("")
            self.page.note.setText(tr("Asking the pedal for the dry guitar…"))
            self.studio.ear.borrow(self._go)

    def _go(self, side, shift):
        if self.page.quiz is not self:
            return
        self.begun, self.shift = True, shift if side is None else 0
        self.studio.heard.connect(self.heard)
        self.studio.listen(self)
        self.studio.listeningChanged.connect(self._lost)
        self.next()

    def _lost(self):
        if not self.studio.listening:
            self.end()

    def next(self):
        self.at += 1
        if self.at == len(self.questions):
            self.end()
            return
        string, note = self.questions[self.at]
        name = random.choice([SHARPS[note], NATURALLY[note]])
        self.page.ask.setText(name.replace("#", "♯").replace("b", "♭"))
        self.page.neck.show_marks({})
        self.page.note.setText(tr("{at} of {count}", at=self.at + 1, count=len(self.questions))
                               + ("  ·  " + tr("on string {string}", string=len(self.studio.instrument.strings) - string) if string is not None else ""))
        self.waiting, self.slips, self.steady, self.since = True, False, 0, time.perf_counter()

    def heard(self, h):
        if not self.waiting or not h.midi:
            self.steady = 0
            return
        played = h.note - self.shift
        self.steady = self.steady + 1 if played == self.last else 1
        self.last = played
        if self.steady < 5:
            return
        string, note = self.questions[self.at]
        if played % 12 != note or string is not None and string not in [s for s, _ in self.studio.instrument.places(played)]:
            if time.perf_counter() - self.since > .8:                # the note before may still ring
                self.slips = True
            return
        self.right += not self.slips
        self.times.append(time.perf_counter() - self.since)
        self._reveal(C["ok"])

    def skip(self):
        if self.waiting:
            self.times.append(time.perf_counter() - self.since)
            self._reveal(C["warn"], 2200)

    def _reveal(self, color, wait=900):
        self.waiting = False
        string, note = self.questions[self.at]
        g = self.studio.instrument
        self.page.neck.show_marks({(s, f): Mark(SHARPS[note], color) for s in range(len(g.strings)) if string in (None, s)
                                   for f in range(g.frets + 1) if g.pitch(s, f) % 12 == note})
        self.timer.start(wait)

    def end(self):
        if self.page.quiz is not self:
            return
        self.timer.stop()
        self.waiting = False
        if self.begun:
            self.studio.heard.disconnect(self.heard)
            self.studio.listeningChanged.disconnect(self._lost)
            self.studio.release(self)
        if self.studio.ear is not None:
            self.studio.ear.release()
        self.page.quiz_over(self.right, len(self.times), sum(self.times) / max(1, len(self.times)))
        self.deleteLater()


NATURALLY = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
