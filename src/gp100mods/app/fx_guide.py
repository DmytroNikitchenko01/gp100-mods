"""The effect builder's guide: short missions played on the real canvas (one new thing each), the few rules, and what every block does."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget

from gp100mods import fxbuilder as fx
from gp100mods.fxbuilder import audition
from gp100mods.fxbuilder.graph import IN, OUT, Graph
from gp100mods.i18n import tr

from . import fx_texts, theme
from .fx_graph_view import CATEGORY, title
from .widgets import Card, app_settings, centred, label

C = theme.C
DONE = "fx/missions_done"


# ---------------------------------------------------------------- the missions
@dataclass
class Step:
    say: str
    done: Callable                                  # (page, what was there when the step began) -> bool
    block: str = ""                                 # lights up in the list of blocks


@dataclass
class Mission:
    key: str
    name: str
    goal: str
    start: Callable                                 # -> Graph
    steps: list = field(default_factory=list)
    learned: str = ""


def _wired(page, a, b) -> bool:
    """Is there a cable from a block of type `a` to one of type `b`?"""
    g = page.graph
    kind = {IN: IN, OUT: OUT, **{n["id"]: n["type"] for n in g.nodes}}
    return any(kind[c["src"]] == a and kind[c["dst"]] == b for c in g.cables)


def _has(name):
    return lambda page, _: any(n["type"] == name for n in page.graph.nodes)


def _wire(*pairs):
    return lambda page, _: all(_wired(page, a, b) for a, b in pairs)


def _at_least(block, name, least):
    return lambda page, _: any(n["type"] == block and n["params"][name] >= least for n in page.graph.nodes)


def _turned(block, name):
    return lambda page, before: any(n["type"] == block and n["params"][name] != before["values"].get((n["id"], name)) for n in page.graph.nodes)


def _plays(page, _):
    return not audition.available() or (page.player is not None and page.player.playing)


def _snapshot(page) -> dict:
    g = page.graph
    return {"values": {(n["id"], k): v for n in g.nodes for k, v in n["params"].items()}, "name": g.name,
            "knobs": [c["name"] for c in g.controls], "at": dict(page.knob_values), "edits": len(g._undo)}


def _chain(*blocks) -> Callable:
    """In -> the blocks in a row -> Out."""
    def make():
        g, last = Graph(), IN
        g.name, g.short = "Mission", "Missn"          # the pedal takes 6 letters at most
        for k, (name, params) in enumerate(blocks):
            nid = g.add_node(name, 60 + 230 * k, 60, params)
            g.connect(last, 0, nid, 0)
            last = nid
        g.pos = {IN: [-160.0, 80.0], OUT: [60.0 + 230 * max(1, len(blocks)) + 200, 80.0]}
        if blocks:
            g.connect(last, 0, OUT, 0)
        g._undo.clear()
        return g
    return make


def _tremolo():
    g = _chain(("vca", {}))()
    nid = g.add_node("lfo", -160, 200, {"rate": 4})
    g.connect(nid, 0, next(n["id"] for n in g.nodes if n["type"] == "vca"), 1)
    g._undo.clear()
    return g


def _example():
    return Graph.load(fx.recipes_dir() / "tape_echo.ogfx")


PLAY = "Press “Play riff” at the bottom and leave it on."
MISSIONS = [
    Mission("sound", "First sound", "Build a distortion.", _chain(), [
        Step("Click “Shaper” in the list on the left.", _has("shaper"), "shaper"),
        Step("Drag from the dot on In to the orange dot on the left of the Shaper.", _wire((IN, "shaper"))),
        Step("Now from the dot on its right side to Out.", _wire((IN, "shaper"), ("shaper", OUT))),
        Step(PLAY, _plays),
        Step("Drag “drive” on the block to the right, past 15.", _at_least("shaper", "drive", 15)),
    ], "Sound flows through the cables from In to Out. Blocks change it on the way."),
    Mission("move", "Make it move", "Build a tremolo.", _chain(("vca", {})), [
        Step(PLAY, _plays),
        Step("Add an “LFO”: a slow wave that turns things for you.", _has("lfo"), "lfo"),
        Step("Drag from the LFO's “wave” dot to the purple dot on Gain.", _wire(("lfo", "vca"))),
        Step("Drag the LFO's “rate” and hear it speed up.", _turned("lfo", "rate")),
    ], "Orange carries sound. Purple carries movement."),
    Mission("mix", "Keep the clean guitar", "Turn a lonely echo into a real delay.", _chain(("delay", {"time": 350, "feedback": 0.3, "damp": 0.3})), [
        Step(PLAY + " You hear only the echo.", _plays),
        Step("Add a “Mix”.", _has("mix"), "mix"),
        Step("Connect In to one input of the Mix and the Delay to the other. One dot can feed many cables.", _wire((IN, "mix"), ("delay", "mix"))),
        Step("Connect the Mix to Out. An input takes one cable: the new one replaces the old.", _wire(("mix", OUT))),
        Step("Drag “gain_b” on the Mix to set its second input's volume.", _turned("mix", "gain_b")),
    ], "An output called “wet” is only the effect. Mix it with the clean guitar."),
    Mission("touch", "React to your playing", "Build an auto-wah.", _chain(("filter", {"freq": 300, "q": 4})), [
        Step(PLAY, _plays),
        Step("Add an “Envelope”. It follows how hard you play.", _has("env"), "env"),
        Step("Connect In to the Envelope.", _wire((IN, "env"))),
        Step("Connect the Envelope to the purple dot on the Filter.", _wire(("env", "filter"))),
        Step("Nothing yet? “mod” sets how far a purple cable moves a block. Drag the Filter's “mod” past 2.", _at_least("filter", "mod", 2)),
    ], "A purple cable often needs “mod” above 0. More “gain” on the Envelope makes it react more."),
    Mission("knob", "Put it on the pedal's knobs", "Give a tremolo a speed knob.", _tremolo, [
        Step(PLAY, _plays),
        Step("Right-click “rate” on the LFO, then “Put on pedal knob”, “New knob”.",
             lambda page, _: any(m["param"] == "rate" for m in page.graph.maps)),
        Step("Move its slider under Pedal knobs on the right.", lambda page, before: page.knob_values != before["at"]),
        Step("Press “⋯” beside its name and call it “Speed” (or anything else).",
             lambda page, before: [c["name"] for c in page.graph.controls] != before["knobs"]),
    ], "Only values on a knob can be turned on the pedal. One knob can move several values."),
    Mission("own", "Make it yours", "Change an effect and keep it.", _example, [
        Step(PLAY, _plays),
        Step("Drag any value on any block until you like it. Undo takes it back.", lambda page, before: len(page.graph._undo) > before["edits"]),
        Step("Type a new name at the top and press Enter.", lambda page, before: page.graph.name != before["name"]),
        Step("Press “Save”.", lambda page, _: page._is_mine()),
    ], "It is in My effects now. “Send to pedal…” puts it on the pedal, in the User group."),
]

RULES = [("Orange cable", "Sound. It must get from In to Out.", "#ff8c42"),
         ("Purple cable", "Movement. It turns a value for you.", "#ba68c8"),
         ("“wet”", "Only the effect. Mix it with In to keep the clean guitar.", ""),
         ("The bars at the bottom", "What the effect costs. Red does not fit on the pedal.", "")]
KEYS = [("Add a block", "Click it on the left, or double-click the canvas"),
        ("Remove", "Click a block or cable, then Delete"),
        ("Unplug", "Pull the cable off the dot it ends in"),
        ("Type a value", "Double-click it"),
        ("Pedal knob, reset", "Right-click a value"),
        ("Zoom, move around", "Mouse wheel, drag the background")]


def done_missions() -> set:
    return set(filter(None, str(app_settings().value(DONE, "") or "").split(",")))


# ---------------------------------------------------------------- the strip over the canvas while a mission runs
class Coach(QFrame):
    """One task at a time; it sees by itself when the task is done."""
    show_guide = Signal()
    ended = Signal()                                # the person ended it: their own effect comes back
    start_next = Signal(int)

    def __init__(self, page):
        super().__init__()
        self.page, self.index, self.at, self.before = page, None, 0, {}
        self.setObjectName("coach")
        self.setStyleSheet(f"QFrame#coach {{ background: {C['raised']}; border: 1px solid {C['accent']}; border-radius: 8px; margin: 4px; }}")
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 12, 12, 12)
        row.setSpacing(10)
        text = QVBoxLayout()
        text.setSpacing(3)
        self.head = label("", role="caps")
        self.say = label("", role="h2")
        text.addWidget(self.head)
        text.addWidget(self.say)
        row.addLayout(text, 1)
        self.skip = QPushButton(tr("Skip"))
        self.skip.clicked.connect(lambda: self._go(self.at + 1))
        self.guide = QPushButton(tr("Guide"))
        self.guide.clicked.connect(self.show_guide)
        self.next = QPushButton(tr("Next mission"))
        self.next.setProperty("primary", True)
        self.next.clicked.connect(lambda: self.start_next.emit(self.index + 1))
        self.close_btn = QPushButton("✕")
        self.close_btn.setToolTip(tr("End the mission"))
        self.close_btn.setAccessibleName(tr("End the mission"))
        self.close_btn.setStyleSheet("QPushButton { padding: 6px 10px; }")
        self.close_btn.clicked.connect(self.ended)
        for b in (self.skip, self.guide, self.next, self.close_btn):
            row.addWidget(b)
        self.timer = QTimer(self, interval=200)
        self.timer.timeout.connect(self.look)
        self.hide()

    @property
    def active(self) -> bool:
        return self.index is not None

    @property
    def practice(self) -> bool:
        """Nothing of it can be saved. The last mission is about saving, so there it is real."""
        return self.active and self.index + 1 < len(MISSIONS)

    def start(self, index: int):
        self.index = index
        self.show()
        self.timer.start()
        self._go(0)

    def stop(self):
        if not self.active:
            return
        self.index = None
        self.timer.stop()
        self.hide()
        self.page.palette_panel.glow("")

    def _go(self, at: int):
        m = MISSIONS[self.index]
        self.at, self.before = at, _snapshot(self.page)
        won = at >= len(m.steps)
        marks = " ".join("●" if k < at else "○" for k in range(len(m.steps)))
        self.head.setText(tr("Mission {n}: {name}", n=self.index + 1, name=tr(m.name)) + "   " + marks)
        self.say.setText("✓  " + tr(m.learned) if won else tr(m.steps[at].say))
        self.page.palette_panel.glow("" if won else m.steps[at].block)
        self.skip.setVisible(not won)
        self.guide.setVisible(won)
        self.next.setVisible(won and self.index + 1 < len(MISSIONS))
        if won:
            self.timer.stop()
            app_settings().setValue(DONE, ",".join(sorted(done_missions() | {m.key})))

    def look(self):
        if self.active and self.page.isVisible() and MISSIONS[self.index].steps[self.at].done(self.page, self.before):
            self._go(self.at + 1)


# ---------------------------------------------------------------- beside the canvas: the block that is selected
class BlockCard(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("blockCard")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(10, 8, 8, 8)
        self.box.setSpacing(5)
        self.show_block(None)

    def show_block(self, name: str | None):
        while self.box.count():
            w = self.box.takeAt(0).widget()
            w.hide()
            w.deleteLater()
        color = theme.family_color(CATEGORY.get(name, -1)) if name else C["border"]
        self.setStyleSheet(f"QFrame#blockCard {{ background: {C['raised']}; border-radius: 8px; border-left: 3px solid {color}; }}")
        if name is None:
            self.box.addWidget(label(tr("Click a block to see what it does."), role="small"))
            return
        self.box.addWidget(label(title(name), role="strong"))
        self.box.addWidget(label(fx_texts.about(name)))
        if fx_texts.hint(name):
            self.box.addWidget(label(tr("Try:") + " " + fx_texts.hint(name), role="small"))


# ---------------------------------------------------------------- the page
class GuidePage(QFrame):
    """Lies over the builder, so the effect behind it stays as it is."""
    start = Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("fxGuide")
        self.setStyleSheet(f"QFrame#fxGuide {{ background: {C['bg']}; }}")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        self.back = QPushButton(tr("← Back to the builder"))
        self.back.clicked.connect(self.hide)
        head.addWidget(self.back)
        head.addWidget(label(tr("Guide"), role="h1", wrap=False))
        head.addStretch(1)
        outer.addLayout(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)
        body, wide = QWidget(), QWidget()
        wide.setLayout(centred(body, 1000))
        scroll.setWidget(wide)
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 8, 8, 16)
        v.setSpacing(14)

        v.addWidget(label(tr("Learn by doing: each mission takes about a minute. Only the last one can be saved, and your own effect comes back.")))
        grid = QGridLayout()
        grid.setSpacing(12)
        self.buttons, self.names = [], []
        for i, m in enumerate(MISSIONS):
            card = Card()
            name = label("", role="h2")
            card.body.addWidget(name)
            card.body.addWidget(label(tr(m.goal)))
            card.body.addStretch(1)
            b = QPushButton()
            b.clicked.connect(lambda _=False, i=i: self.start.emit(i))
            card.body.addWidget(b)
            grid.addWidget(card, i // 3, i % 3)
            grid.setColumnStretch(i % 3, 1)
            self.names.append(name)
            self.buttons.append(b)
        v.addLayout(grid)

        row = QHBoxLayout()
        row.setSpacing(12)
        for heading, lines in ((tr("The rules"), [(tr(a), tr(b), color) for a, b, color in RULES]), (tr("Controls"), [(tr(a), tr(b), "") for a, b in KEYS])):
            card = Card(heading)
            g = QGridLayout()
            g.setHorizontalSpacing(14)
            g.setVerticalSpacing(8)
            g.setColumnStretch(1, 1)
            for k, (what, how, color) in enumerate(lines):
                w = label(what, role="strong", wrap=False)
                if color:
                    w.setStyleSheet(f"color:{color}")
                g.addWidget(w, k, 0, Qt.AlignTop)
                g.addWidget(label(how), k, 1)
            card.body.addLayout(g)
            card.body.addStretch(1)
            row.addWidget(card, 1)
        v.addLayout(row)

        from .fx_palette import GROUPS, block_names
        for group, family in GROUPS:
            card = Card(tr(group))
            card.title.setStyleSheet(f"color:{theme.family_color(family)}")
            g = QGridLayout()
            g.setHorizontalSpacing(24)
            g.setVerticalSpacing(12)
            for k, name in enumerate(n for n in block_names() if CATEGORY.get(n) == family):
                cell = QVBoxLayout()
                cell.setSpacing(2)
                cell.addWidget(label(title(name), role="strong"))
                cell.addWidget(label(fx_texts.about(name)))
                cell.addWidget(label(tr("Try:") + " " + fx_texts.hint(name), role="small"))
                cell.addStretch(1)
                g.addLayout(cell, k // 2, k % 2)
            g.setColumnStretch(0, 1)
            g.setColumnStretch(1, 1)
            card.body.addLayout(g)
            v.addWidget(card)
        v.addStretch(1)
        self.hide()

    def open(self):
        done = done_missions()
        first = next((i for i, m in enumerate(MISSIONS) if m.key not in done), None)
        for i, (m, name, b) in enumerate(zip(MISSIONS, self.names, self.buttons)):
            name.setText(f"{i + 1}.  {tr(m.name)}" + ("  ✓" if m.key in done else ""))
            b.setText(tr("Play again") if m.key in done else tr("Start"))
            b.setProperty("primary", i == first)
            b.style().unpolish(b)
            b.style().polish(b)
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.back.setFocus()

    def keyPressEvent(self, e):
        self.hide() if e.key() == Qt.Key_Escape else super().keyPressEvent(e)
