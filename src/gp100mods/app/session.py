"""A practice session: sound out, guitar in, every note marked as soon as it can be, the whole marked again at the end with everything known."""
from __future__ import annotations

import statistics
import time
from collections import deque
from dataclasses import dataclass, field, replace

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from gp100mods.music import exercises, score, synth
from gp100mods.music.audio import Take

from .widgets import app_settings
from .workers import Job

LOOP = 10000                                 # a target's id is repeat * LOOP + step
AFTER = .45                                  # seconds after an attack from which on a note can be marked
DEFAULT_DELAY = .02


@dataclass
class Plan:
    """What will be played. Times are seconds from the first note; the count-in lies before it."""
    targets: list
    length: float
    sound: np.ndarray | None = None          # None = something else plays (the tab player) and tells the time with `Session.clock`
    lead: float = 0.0                        # seconds of `sound` before time 0
    tempos: list = field(default_factory=list)       # (start, BPM) of every repeat


def exercise_plan(steps, instrument, bpm: float, repeats=1, faster=0, count_in=True, metronome=True, guide=False, per_bar=4) -> Plan:
    beats = sum(s.beats for s in steps)
    lead = per_bar * 60 / bpm if count_in else .3
    events = synth.metronome(per_bar, bpm, per_bar, 0, .55) if count_in else []
    targets, tempos, at = [], [], 0.0
    for r in range(repeats):
        tempo = bpm + r * faster
        part = exercises.targets(steps, tempo, instrument, at, per_bar, r * LOOP, r * int(np.ceil(beats / per_bar - 1e-6)))
        targets += part
        tempos.append((at, tempo))
        if metronome:
            events += synth.metronome(int(round(beats)), tempo, per_bar, lead + at, .4)
        if guide:
            events += [(lead + t.time + .012 * i, synth.pluck(p, min(3.0, t.length * 1.05), seed=i + 1), .5 / len(t.pitches) ** .6)
                       for t in part for i, p in enumerate(t.pitches)]
        at += beats * 60 / tempo
    return Plan(targets, at, synth.mix(events, lead + at + .3), lead, tempos)


class Session(QObject):
    judged = Signal(int, object)             # target id, Verdict: while playing
    finished = Signal(object)                # Report, or None when nothing was marked
    failed = Signal(str)
    _started = Signal(float)

    def __init__(self, studio, marking=True, parent=None, delay_key="practice/delay"):
        super().__init__(parent)
        self.delay_key = delay_key                # the metronome and the tab player reach the ear in different ways
        self.studio, self.marking = studio, marking
        self.running, self.plan, self.player = False, None, None
        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._look)
        self._started.connect(self._begin)
        studio.listeningChanged.connect(self._listening)
        studio.volumeChanged.connect(self._volume)

    # ---- the clock
    def position(self) -> float | None:
        """Seconds from the first note (below 0 during the count-in); None before the sound has started."""
        return None if self.zero is None else time.monotonic() - self.zero

    def clock(self, position: float, when: float):
        """The tab player's clock: it was at `position` at the moment `when` (time.monotonic). Single messages come late now and then."""
        self._clock.append(when - position)
        self.zero = statistics.median(self._clock)

    # ---- running
    def start(self, plan: Plan):
        self.stop(mark=False)
        self.plan, self.zero, self._clock = plan, None, deque(maxlen=15)
        self.take, self.next, self.busy = Take(), 0, False
        self.known = app_settings().contains(self.delay_key)
        self.delay = app_settings().value(self.delay_key, DEFAULT_DELAY, float)
        self.running = True
        if self.marking:
            self.studio.listen(self, self.take.add)
            if not self.running:
                return
        if plan.sound is not None:
            self.player = self.studio.player_class(self._player_failed, to=self.studio.output())
            self.player.gain = self.studio.volume()
            self.player.start()
            self.player.add(plan.sound, self._started.emit)
        self.timer.start()

    def _volume(self):
        if self.player:
            self.player.gain = self.studio.volume()

    def _player_failed(self, text):
        try:
            self.failed.emit(text)
        except RuntimeError:
            pass

    def _begin(self, when):
        if self.running and self.plan.sound is not None:
            self.zero = when + self.plan.lead

    def _listening(self):
        if self.running and self.marking and not self.studio.listening:
            error = self.studio.error
            self.stop(mark=False)
            if error:
                self.failed.emit(error)

    def stop(self, mark=True):
        """End now. What was played so far is marked, unless `mark` is off."""
        if not self.running:
            return
        self.running = False
        self.timer.stop()
        if self.player:
            self.player.stop()
            self.player = None
        at = self.position()
        self.studio.release(self)
        done = [t for t in self.plan.targets if at is not None and t.time + min(t.length, .3) + self.delay < at]
        if not (self.marking and mark and done):
            self.finished.emit(None)
            return
        sound = self.take.since(self.zero - 1.0)
        shifted = [replace(t, time=t.time + 1.0) for t in done]
        delay = self.delay if self.known else None
        job = Job(0, lambda _: score.evaluate(sound, shifted, delay=delay, tolerance=tolerance()), self)
        job.signals.done.connect(lambda _i, report: self._marked(report))
        job.signals.failed.connect(lambda _i, text: (self.failed.emit(text), self.finished.emit(None)))
        job.start()

    def _marked(self, report):
        for v in report.verdicts:
            v.target.time -= 1.0
        report.extras = [(t - 1.0, m) for t, m in report.extras]
        if report.count(score.HIT) >= 8 and (report.notes or 0) > .6:          # good enough to learn this set-up's delay from
            app_settings().setValue(self.delay_key, report.delay)
        self.finished.emit(report)

    def _look(self):
        """In the window's thread: hand the next notes that are over to the marking, which runs in another one."""
        at = self.position()
        if at is None:
            return
        if at > self.plan.length + .35 + max(0, self.delay):
            self.stop()
            return
        if not self.marking or self.busy:
            return
        targets, end = self.plan.targets, self.next
        while end < len(targets) and targets[end].time + self.delay + AFTER < at:
            end += 1
        if end == self.next:
            return
        if not self.known and end < min(8, len(targets)):
            return                                                # a few notes are needed to find out the delay
        first, a = self.next, max(0, self.next - 3)
        start = targets[a].time - .4
        window = [replace(t, time=t.time - start) for t in targets[a:min(len(targets), end + 1)]]
        sound, delay, limit = self.take.since(self.zero + start), self.delay if self.known else None, tolerance()
        self.busy, self.next = True, end

        def mark(_progress):
            report = score.evaluate(sound, window, delay=delay, tolerance=limit)
            return report.verdicts[first - a:end - a], report.delay

        job = Job(0, mark, self)
        job.signals.done.connect(lambda _i, found: self._show(*found))
        job.signals.failed.connect(lambda _i, _t: setattr(self, "busy", False))
        job.start()

    def _show(self, verdicts, delay):
        self.busy = False
        if not self.known and sum(v.result == score.HIT for v in verdicts) >= 5:
            self.known, self.delay = True, delay
        if self.running:
            for v in verdicts:
                self.judged.emit(v.target.id, v)


def tolerance() -> float:
    return app_settings().value("practice/tolerance", 60, int) / 1000
