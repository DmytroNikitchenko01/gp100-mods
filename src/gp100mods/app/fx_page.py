"""Effect builder page: wire blocks into your own effect, hear it on a riff, send it to a user effect slot on the pedal (OpenGP100)."""
from __future__ import annotations

import html
import math
import random
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QEvent, QObject, QPoint, QPointF, QPropertyAnimation, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QMenu, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QVBoxLayout,
                               QWidget, QWidgetAction)

from gp100mods import fxbuilder as fx
from gp100mods.editor import model as editor_model
from gp100mods.editor.protocol import FX_SLOT_PROTOCOL as FX_PROTOCOL
from gp100mods.fxbuilder import ai, audition, library
from gp100mods.fxbuilder.graph import Graph, GraphError, block_said
from gp100mods.i18n import tr
from gp100mods.music import audio

from . import fx_texts, theme
from .fx_curve import CurveDialog
from .fx_graph_view import KNOB_COLORS, GraphScene, GraphView, choices, is_int
from .fx_guide import MISSIONS, BlockCard, Coach, GuidePage
from .fx_library import AskAiWindow, JsonWindow, LibraryWidget
from .fx_palette import BlockPalette, QuickAdd, block_names
from .side_panels import SidePanels
from .widgets import app_settings, ask_save_path, label

C = theme.C
UNITS = ["", "Hz", "ms", "%", "dB", "x"]


class CpuBar(QWidget):
    """The effect's cost as a health bar: fills, turns amber past half and red (and shakes) when it does not fit."""

    def __init__(self, what: str):
        super().__init__()
        self.setFixedHeight(26)
        self.setMinimumWidth(150)
        self.what = what
        self.cost, self.limit, self.calm = 0, 76, False
        self._shake = 0.0
        self._t = QTimer(self)
        self._t.timeout.connect(self._tick)
        self._t.start(33)

    def set_cost(self, cost, limit):
        self.cost, self.limit = cost, limit
        self.update()

    @property
    def over(self):
        return self.cost > self.limit

    def _tick(self):
        want = self.over and not self.calm
        if want or self._shake:
            self._shake = math.sin(time.monotonic() * 55) * 3.0 if want else 0.0
            self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        frac = min(1.0, self.cost / self.limit) if self.limit else 0.0
        pct = round(100 * self.cost / self.limit) if self.limit else 0
        col = QColor(C["danger"] if self.over else C["warn"] if frac > 0.5 else C["ok"])
        r = self.rect().adjusted(2, 3, -2, -3)
        r.translate(int(self._shake), 0)
        p.setPen(QPen(QColor(C["border"]), 1))
        p.setBrush(QColor(C["input"]))
        p.drawRoundedRect(r, 9, 9)
        if frac > 0:
            fill = r.adjusted(2, 2, -2, -2)
            fill.setWidth(max(14, int(fill.width() * frac)))
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(fill, 7, 7)
        p.setPen(QColor(C["text"]))
        text = self.what.format(pct=pct) + ("  " + tr("too much: it does not fit") if self.over else "")
        p.drawText(r.adjusted(12, 0, -12, 0), Qt.AlignVCenter | Qt.AlignRight, text)


class SendDialog(QDialog):
    """Pick a user effect slot; says what is in it and which presets use it."""
    pick_usage = Signal(int)

    def __init__(self, page, blob: bytes, name: str, slots: dict, slot: int | None = None):
        super().__init__(page)
        self.setWindowTitle(tr("Send to the pedal"))
        self.setMinimumWidth(460)
        self.blob, self.name, self.slots = blob, name, {}
        self.usage = {}
        self.picked = slot is not None                # the person chose the slot: a fresh list from the pedal does not move it
        self.sending = False
        lay = QVBoxLayout(self)
        lay.addWidget(label(tr("Put “{name}” into one of the pedal's 16 user effect slots. It then shows in the User group, "
                               "on the pedal and in the Editor.", name=name)))
        self.combo = QComboBox()
        self.combo.addItems([str(i + 1) for i in range(16)])
        self.combo.setCurrentIndex(slot or 0)
        lay.addWidget(self.combo)
        self.warn = label("", role="small")
        self.warn.setWordWrap(True)
        lay.addWidget(self.warn)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        lay.addWidget(self.bar)
        self.status = label("", role="small")
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.send_btn = QPushButton(tr("Send"))
        self.send_btn.setProperty("primary", True)
        self.cancel_btn = QPushButton(tr("Cancel"))
        self.cancel_btn.clicked.connect(self.reject)
        row.addStretch(1)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.send_btn)
        lay.addLayout(row)
        self.combo.currentIndexChanged.connect(self._pick)
        self.set_slots(slots)

    def set_slots(self, slots: dict):
        """What the pedal holds; {} = not read yet, and then nothing can be sent: it might replace an effect without a word."""
        self.slots = slots
        for i in range(16):
            rec = slots.get(i)
            self.combo.setItemText(i, f"{i + 1:2d}    " + ("" if i not in slots else tr("(empty)") if rec is None else rec.get("name", "?")))
        if slots and not self.picked and not self.sending:
            free = next((i for i in range(16) if slots.get(i) is None), 0)
            same = next((i for i in range(16) if slots.get(i) and slots[i].get("name") == self.name), None)
            self.combo.blockSignals(True)
            self.combo.setCurrentIndex(free if same is None else same)
            self.combo.blockSignals(False)
        if not self.sending:
            self.send_btn.setEnabled(bool(slots))
            self.status.setText("" if slots else tr("Reading the slots…"))
        self._changed()

    def _pick(self):
        self.picked = True
        self._changed()

    def set_sending(self, on: bool, why: str = ""):
        """While it is written the window stays: closing it would not stop the pedal. `why`: what went wrong."""
        self.sending = on
        self.send_btn.setEnabled(not on and bool(self.slots))
        self.cancel_btn.setEnabled(not on)
        self.combo.setEnabled(not on)
        if not on:
            self.bar.hide()
        self.status.setText(why)

    def reject(self):
        if not self.sending:
            super().reject()

    def slot(self) -> int:
        return self.combo.currentIndex()

    def set_usage(self, slot, positions):
        self.usage[slot] = positions
        self._changed()

    def _changed(self):
        s = self.slot()
        rec = self.slots.get(s)
        if rec is None:
            self.warn.setText("")
            self.warn.setStyleSheet("")
            return
        used = self.usage.get(s)
        text = tr("Slot {slot} holds “{name}”. Replacing it changes every preset that uses it.", slot=s + 1, name=rec.get("name", "?"))
        if used:
            text += "  " + tr("Used by presets {list}", list=", ".join(str(p + 1) for p in used)) + ". " + tr("Their values follow knobs you moved.")
        elif used == []:
            text += "  " + tr("No preset uses it.")
        self.warn.setText(text)
        self.warn.setStyleSheet(f"color:{C['warn']}")
        if s not in self.usage:
            self.pick_usage.emit(s)

    def progress(self, text, sent, total):
        self.status.setText(text)
        self.bar.show()
        self.bar.setRange(0, total or 0)
        if total:
            self.bar.setValue(sent)


class _WheelGuard(QObject):
    """Spin boxes, sliders and drop-downs only take the mouse wheel when they have keyboard focus; otherwise the wheel scrolls the panel."""

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Wheel and not obj.hasFocus():
            e.ignore()
            return True
        return False


_WHEEL_GUARD = _WheelGuard()


def guard_wheel(root):
    """Apply the wheel guard to every spin box, slider and drop-down under `root` (call after building the widgets)."""
    for kind in (QDoubleSpinBox, QSpinBox, QSlider, QComboBox):
        for w in root.findChildren(kind):
            w.setFocusPolicy(Qt.StrongFocus)
            w.removeEventFilter(_WHEEL_GUARD)
            w.installEventFilter(_WHEEL_GUARD)


def _segment(text, group, on, clicked):
    """One of the buttons of a row of choices in the knobs panel."""
    b = QPushButton(text.replace("&", "&&"))
    b.setCheckable(True)
    b.setProperty("segment", True)
    b.setChecked(on)
    group.addButton(b)
    b.setStyleSheet("QPushButton { padding: 5px 2px; font-size: 12px; }")
    b.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    b.clicked.connect(lambda _=False: clicked())
    return b


def _row_frame(frame, index):
    frame.setObjectName("knobRow")
    frame.setStyleSheet(f"QFrame#knobRow {{ background: {C['raised']}; border-radius: 8px; "
                        f"border-left: 3px solid {KNOB_COLORS[index % len(KNOB_COLORS)]}; }}")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(10, 6, 6, 6)
    return lay


def _more_button(tip):
    b = QPushButton("⋯")
    b.setCheckable(True)
    b.setToolTip(tip)
    b.setStyleSheet(f"QPushButton {{ padding: 0 6px; border: none; background: transparent; }} QPushButton:checked {{ color: {C['accent']}; }}")
    return b


def _kind_toggle(row, switch: bool):
    """Knob | Switch, at the top of a control's settings."""
    lay = QHBoxLayout()
    lay.setSpacing(3)
    group = QButtonGroup(row)
    row.kind_buttons = {}
    for kind, text in (("knob", tr("Knob")), ("switch", tr("Switch"))):
        b = row.kind_buttons[kind] = _segment(text, group, (kind == "switch") == switch,
                                              lambda kind=kind: (kind == "switch") != switch and row.edited.emit(row.index, "kind", kind))
        lay.addWidget(b)
    return lay


def _wide(widget):
    widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)        # as wide as the panel, never wider (Windows fonts are)
    return widget


class _ControlRow(QFrame):
    """A knob or switch in the panel. Dragging its box (not a slider or button) up or down changes the order: the box follows the
    mouse, and the others slide out of its way."""
    dropped = Signal(int, int)              # from, to

    column = None                           # the layout the rows stand in, set by the page
    _press = None                           # where in the box it was taken (global y of the press)
    _gap = None                             # holds the dragged box's place in the column
    _settling = False                       # let go, on its way into the gap

    def _draggable(self, *keep_arrow):
        self.setCursor(Qt.OpenHandCursor)
        for w in keep_arrow:                # they inherit the hand otherwise
            w.setCursor(Qt.ArrowCursor)

    def _slide(self, widget, to, done=None):
        anim = getattr(widget, "_anim", None)
        if anim is None:
            anim = widget._anim = QPropertyAnimation(widget, b"pos", widget)
            anim.setDuration(140)
            anim.setEasingCurve(QEasingCurve.OutCubic)
        anim.stop()
        anim.setStartValue(widget.pos())
        anim.setEndValue(to)
        if done is not None:
            anim.finished.connect(done)
        anim.start()

    def _others(self) -> list:
        items = [self.column.itemAt(i).widget() for i in range(self.column.count())]
        return [w for w in items if isinstance(w, _ControlRow)]

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and not self._settling:
            self._press = e.globalPosition().y()
        e.accept()

    def mouseMoveEvent(self, e):
        if self._press is None or self.column is None:
            return
        y = e.globalPosition().y()
        box = self.parentWidget()
        if self._gap is None:
            if abs(y - self._press) < QApplication.startDragDistance():
                return
            self._grab = self.mapFromGlobal(QPoint(0, int(self._press))).y()
            self._home = self.y()
            at = self.column.indexOf(self)
            self._gap = QWidget(box)
            self._gap.setFixedHeight(self.height())
            self.column.removeWidget(self)
            self.column.insertWidget(at, self._gap)
            self._gap.show()
            self.column.activate()
            self.raise_()
            self.setCursor(Qt.ClosedHandCursor)
        others = self._others()
        top = self.column.geometry().top()
        bottom = self.column.geometry().bottom() - self.height()
        here = box.mapFromGlobal(e.globalPosition().toPoint()).y() - self._grab
        self.move(self.x(), min(max(here, top), max(bottom, top)))
        ends = {w: (w._anim.endValue() if getattr(w, "_anim", None) is not None and w._anim.state() == QAbstractAnimation.Running
                    else w.pos()) for w in others}
        at = self.column.indexOf(self._gap)
        to = at                                         # an edge past a neighbour's middle changes places with it
        while to < len(others) and self.geometry().bottom() > ends[others[to]].y() + others[to].height() / 2:
            to += 1
        while to == at and to > 0 and self.y() < ends[others[to - 1]].y() + others[to - 1].height() / 2:
            to, at = to - 1, at - 1
        if to != self.column.indexOf(self._gap):
            before = {w: w.pos() for w in others}
            self.column.removeWidget(self._gap)
            self.column.insertWidget(to, self._gap)
            self.column.invalidate()
            self.column.activate()
            for w in others:
                new = w.pos()
                w.move(before[w])
                self._slide(w, new)
        area = box
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is not None:
            p = area.widget().mapFromGlobal(e.globalPosition().toPoint())
            area.ensureVisible(0, p.y(), 0, 30)

    def mouseReleaseEvent(self, e):
        self._press = None
        if self._gap is None or self._settling:
            return
        self._settling = True
        self.setCursor(Qt.OpenHandCursor)
        self._slide(self, self._gap.pos(), self._landed)

    def _landed(self):
        to = self.column.indexOf(self._gap)
        if to < 0:                                      # the list was built anew meanwhile
            return
        self.column.removeWidget(self._gap)
        self._gap.hide()
        self._gap.deleteLater()
        self._gap, self._settling = None, False
        self.column.insertWidget(to, self)
        if to != self.index:
            self.dropped.emit(self.index, to)


class SwitchRow(_ControlRow):
    """One switch of the effect: its options as buttons (which one plays with the riff); "..." opens its settings. `links`:
    [(block id, parameter, what it is called, what the picked option sets)]."""
    edited = Signal(int, str, object)       # index, what, value
    moved = Signal(int, float)
    removed = Signal(int)

    def __init__(self, index, c, picked, links, open_=False):
        super().__init__()
        self.index, names = index, c["options"]
        lay = _row_frame(self, index)
        lay.setSpacing(4)
        head = QHBoxLayout()
        title = label(c["name"], role="strong", wrap=False)
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        head.addWidget(title, 1)
        self.more = _more_button(tr("Name, options, remove"))
        head.addWidget(self.more)
        lay.addLayout(head)
        grid = QGridLayout()
        grid.setSpacing(3)
        across = 2 if len(names) in (2, 4) or max(map(len, names)) > 6 else 3
        group = QButtonGroup(self)
        self.option_buttons = []
        for i, name in enumerate(names):
            b = _segment(name, group, i == picked, lambda i=i: self.moved.emit(index, float(i)))
            grid.addWidget(b, i // across, i % across)
            self.option_buttons.append(b)
        lay.addLayout(grid)

        self.details = QWidget()
        d = QVBoxLayout(self.details)
        d.setContentsMargins(0, 4, 0, 0)
        d.setSpacing(6)
        d.addLayout(_kind_toggle(self, True))
        self.name = _wide(QLineEdit(c["name"]))
        self.name.setMaxLength(fx.compile.CONTROL_NAME_MAX)
        self.name.editingFinished.connect(lambda: self.edited.emit(index, "name", self.name.text().strip() or c["name"]))
        d.addWidget(self.name)
        d.addWidget(label(tr("OPTIONS"), role="caps", wrap=False))
        self.option_names, self.option_removes = [], []
        for i, name in enumerate(names):
            line = QHBoxLayout()
            line.setSpacing(3)
            e = _wide(QLineEdit(name))
            e.setMaxLength(fx.compile.OPTION_MAX)
            e.editingFinished.connect(lambda i=i, e=e: self.edited.emit(index, "rename", (i, e.text().strip())))
            line.addWidget(e, 1)
            x = QPushButton("✕")
            x.setFixedWidth(30)
            x.setStyleSheet("QPushButton { padding: 5px 0; }")
            x.setToolTip(tr("Remove this option"))
            x.setEnabled(len(names) > fx.compile.MIN_OPTIONS)
            x.clicked.connect(lambda _=False, i=i: self.edited.emit(index, "remove", i))
            line.addWidget(x)
            d.addLayout(line)
            self.option_names.append(e)
            self.option_removes.append(x)
        self.add = _wide(QPushButton(tr("Add option")))
        self.add.setEnabled(len(names) < fx.compile.MAX_OPTIONS)
        self.add.clicked.connect(lambda _=False: self.edited.emit(index, "add", None))
        d.addWidget(self.add)
        line = QHBoxLayout()
        line.addWidget(label(tr("starts on"), role="small", wrap=False))
        self.start = _wide(QComboBox())
        self.start.addItems(names)
        self.start.setCurrentIndex(int(c["default"]))
        self.start.activated.connect(lambda i: self.edited.emit(index, "default", float(i)))
        line.addWidget(self.start, 1)
        d.addLayout(line)

        d.addSpacing(4)
        self.sets = {}
        if links:
            d.addWidget(label(tr("“{option}” SETS", option=names[picked].upper()), role="caps", wrap=False))
        else:
            d.addWidget(label(tr("Right-click a value on a block and put it on this switch: each option then has its own."), role="small"))
        for nid, prm, text, value in links:
            line = QHBoxLayout()
            line.setSpacing(6)
            what = label(text, role="small", wrap=False)
            what.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            what.setToolTip(text)
            line.addWidget(what, 1)
            listed = choices(prm)
            if listed:
                w = QComboBox()
                for v, name in listed:
                    w.addItem(tr(name), float(v))
                w.setCurrentIndex(max(0, w.findData(float(round(value)))))
                w.activated.connect(lambda _, key=(nid, prm["name"]), w=w: self.edited.emit(index, "value", (*key, w.currentData())))
            else:
                w = QDoubleSpinBox()
                w.setRange(prm["min"], prm["max"])
                w.setDecimals(0 if is_int(prm) else 2)
                w.setStyleSheet("QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 0; }"
                                "QDoubleSpinBox::up-arrow, QDoubleSpinBox::down-arrow { image: none; width: 0; }")
                w.lineEdit().setTextMargins(8, 0, 0, 0)
                w.setValue(value)
                shown = w.value()                       # leaving the box must not round what it holds
                w.editingFinished.connect(lambda key=(nid, prm["name"]), w=w, shown=shown:
                                          w.value() != shown and self.edited.emit(index, "value", (*key, w.value())))
            w.setFixedWidth(78)
            line.addWidget(w)
            d.addLayout(line)
            self.sets[(nid, prm["name"])] = w
        rm = _wide(QPushButton(tr("Remove")))
        rm.setToolTip(tr("Remove this switch"))
        rm.clicked.connect(lambda _=False: self.removed.emit(index))
        d.addWidget(rm)
        lay.addWidget(self.details)
        self.more.setChecked(open_)
        self.details.setVisible(open_)
        self.more.toggled.connect(self.details.setVisible)
        self._draggable(self.more, self.details, *self.option_buttons)


class KnobRow(_ControlRow):
    """One knob of the effect: its name and a slider to try it while the riff plays; name, unit and range open with "..."."""
    edited = Signal(int, str, object)       # index, field, value
    moved = Signal(int, float)
    removed = Signal(int)

    def __init__(self, index, c, open_=False):
        super().__init__()
        self.setObjectName("knobRow")
        self.setStyleSheet(f"QFrame#knobRow {{ background: {C['raised']}; border-radius: 8px; "
                           f"border-left: 3px solid {KNOB_COLORS[index % len(KNOB_COLORS)]}; }}")
        self.index = index
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 6, 6)
        lay.setSpacing(2)
        self.lo, self.hi, self.unit_text = c["min"], c["max"], c.get("unit", "")
        head = QHBoxLayout()
        head.setSpacing(6)
        title = label(c["name"], role="strong", wrap=False)
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)     # gets what the value and "..." leave
        head.addWidget(title, 1)
        self.value = label(self._fmt(c["default"]), role="small", wrap=False)
        head.addWidget(self.value)
        self.more = QPushButton("⋯")
        self.more.setCheckable(True)
        self.more.setToolTip(tr("Name, unit, range, remove"))
        self.more.setStyleSheet(f"QPushButton {{ padding: 0 6px; border: none; background: transparent; }} "
                                f"QPushButton:checked {{ color: {C['accent']}; }}")
        head.addWidget(self.more)
        lay.addLayout(head)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setValue(self._pos(c["default"]))
        self.slider.valueChanged.connect(self._slid)
        lay.addWidget(self.slider)

        self.details = QWidget()
        d = QVBoxLayout(self.details)
        d.setContentsMargins(0, 4, 0, 0)
        d.setSpacing(6)
        d.addLayout(_kind_toggle(self, False))
        top = QHBoxLayout()
        top.setSpacing(4)
        self.name = QLineEdit(c["name"])
        self.name.setMaxLength(fx.compile.CONTROL_NAME_MAX)
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)     # the panel is narrow: share what there is
        self.name.editingFinished.connect(lambda: self.edited.emit(index, "name", self.name.text().strip() or c["name"]))
        top.addWidget(self.name, 1)
        self.unit = QComboBox()
        self.unit.addItems([tr(u) if u else tr("no unit") for u in UNITS])
        self.unit.setCurrentIndex(UNITS.index(c.get("unit", "")))
        self.unit.currentIndexChanged.connect(lambda i: self.edited.emit(index, "unit", UNITS[i]))
        self.unit.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        top.addWidget(self.unit, 1)
        d.addLayout(top)
        rng = QHBoxLayout()
        rng.setSpacing(4)
        self.spins = {}
        for field in ("min", "max", "default"):
            col = QVBoxLayout()
            col.setSpacing(2)
            cap = label(tr(field), role="small")
            cap.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)       # share the width like the boxes under them (Windows fonts are wide)
            col.addWidget(cap)
            s = QDoubleSpinBox()
            s.setRange(-99999, 99999)
            s.setDecimals(2)
            # no arrows (NoButtons would squeeze the text to nothing under the app's stylesheet)
            s.setStyleSheet("QDoubleSpinBox { padding: 0 2px; } QDoubleSpinBox::up-button, QDoubleSpinBox::down-button { width: 0; }"
                            "QDoubleSpinBox::up-arrow, QDoubleSpinBox::down-arrow { image: none; width: 0; }")
            s.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            s.setValue(c[field])
            s.editingFinished.connect(lambda f=field, s=s: self.edited.emit(index, f, s.value()))
            self.spins[field] = s
            col.addWidget(s)
            rng.addLayout(col)
        d.addLayout(rng)
        rm = QPushButton(tr("Remove"))
        rm.setToolTip(tr("Remove this knob"))
        rm.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)            # as wide as the panel, never wider (Windows fonts are)
        rm.clicked.connect(lambda: self.removed.emit(index))
        d.addWidget(rm)
        lay.addWidget(self.details)
        self.more.setChecked(open_)
        self.details.setVisible(open_)
        self.more.toggled.connect(self.details.setVisible)
        self._draggable(self.slider, self.more, self.details)

    def _pos(self, v):
        return int(round(1000 * (v - self.lo) / (self.hi - self.lo))) if self.hi > self.lo else 0

    def _fmt(self, v):
        return f"{v:.2f}".rstrip("0").rstrip(".") + (f" {tr(self.unit_text)}" if self.unit_text else "")

    def current(self):
        return self.lo + (self.hi - self.lo) * self.slider.value() / 1000.0

    def _slid(self, _):
        v = self.current()
        self.value.setText(self._fmt(v))
        self.moved.emit(self.index, v)


class FxPage(QWidget):
    leave = Signal()                                  # back to the effects

    def __init__(self, editor_page=None, library_dir=None, studio=None):
        super().__init__()
        self.editor, self.studio = editor_page, studio
        if studio is not None:
            studio.place.changed.connect(self._listens_elsewhere)
            studio.volumeChanged.connect(self._volume)
        self.lib_dir = library.my_dir(library_dir)
        self.ask_window = None
        self.json_window = None
        self.pasted_text = ""                         # kept when the Ask an AI window closes
        self.graph = Graph()
        self.path: Path | None = None
        self.dirty = False
        self.origin = "new"                           # "new", "mine", "ai", "draft", an example's file, or a pedal slot (int)
        self.saved_name = ""                          # the name in the file that is open
        self.engine = None
        self.player = None
        self.source = None
        self.source_name = "riff"
        self.knob_values = {}                         # knob name -> value while auditioning
        self.last_blob = None
        self.slots = {}                               # what the pedal holds (names), once read
        self._last_edit = None
        self.calm = bool(app_settings().value("fx/calm", False, type=bool))
        self.scene = GraphScene(self.graph)
        self.scene.knob_values = self.knob_values
        self.view = GraphView(self.scene)
        self._build()
        self.scene.graph_changed.connect(self._changed)
        self.scene.graph_moved.connect(lambda: self._mark_dirty())
        self.curve_window = None
        self.scene.draw_requested.connect(self.draw_curve)
        self.scene.refused.connect(lambda why: self._say(why, bad=True))
        self.scene.knobs_changed.connect(self._rebuild_knobs)
        self.scene.knob_set.connect(self._knob_moved)
        self.draft_is_this = False                    # the draft on the disk belongs to the effect that is open
        self.emptying = None                          # a slot of the pedal that is being emptied
        self._draft_timer = QTimer(self)
        self._draft_timer.setSingleShot(True)
        self._draft_timer.timeout.connect(lambda: self.dirty and self._save_draft())
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.timeout.connect(self._reload_engine)
        self._meter = QTimer(self)
        self._meter.timeout.connect(self._level)
        self._meter.start(50)
        self.scene.paste_requested.connect(self.paste_effect)
        for seq, fn in (("Ctrl+Z", self.undo), ("Ctrl+Shift+Z", self.redo), ("Ctrl+Y", self.redo)):
            QShortcut(QKeySequence(seq), self, activated=fn)
        if editor_page is not None:
            w = editor_page.worker
            w.fxLoaded.connect(self._slots_read)
            w.fxStage.connect(self._send_stage)          # bound methods, not lambdas: a lambda would run in the worker thread
            w.fxUsage.connect(self._send_usage)
            w.fxWritten.connect(self._written)
            w.failed.connect(self._send_failed)
            w.connected.connect(self._pedal_state)
            w.disconnected.connect(self._pedal_state)
        self.send_dialog = None
        self._set_calm(self.calm)
        self.origin = str(fx.recipes_dir() / "harm_trem.ogfx")
        self.load_graph(self._starter())

    # ------------------------------------------------------------ building the page
    def set_in_menu(self, on: bool):
        """With an entry of its own in the menu the page needs no way back."""
        self.back_btn.setVisible(not on)

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.back_btn = QPushButton("←")
        self.back_btn.setToolTip(tr("Back to the effects"))
        self.back_btn.setAccessibleName(tr("Back to the effects"))
        self.back_btn.setStyleSheet("QPushButton { padding-left: 10px; padding-right: 10px; }")
        self.back_btn.clicked.connect(self.leave)
        head.addWidget(self.back_btn)
        title = self.title = label(tr("Effect builder"), role="h1", wrap=False)
        title.setContentsMargins(0, 0, 10, 0)
        head.addWidget(title)
        self.name = QLineEdit()
        self.name.setMaxLength(fx.compile.NAME_MAX)
        self.name.setFixedWidth(110)
        self.name.setPlaceholderText(tr("Effect name"))
        self.name.editingFinished.connect(self._name_edited)
        head.addWidget(self.name)
        self.btn = {}

        def button(key, text, fn=None, tip=""):
            b = QPushButton(text)
            if fn is not None:
                b.clicked.connect(lambda _=False, fn=fn: fn())
            b.setStyleSheet("QPushButton { padding-left: 8px; padding-right: 8px; }")          # the title fits beside them
            b.setToolTip(tip)
            self.btn[key] = b
            head.addWidget(b)
            return b

        button("undo", tr("Undo"), self.undo, tr("Undo (Ctrl+Z)"))
        button("redo", tr("Redo"), self.redo, tr("Redo (Ctrl+Shift+Z)"))
        button("fit", tr("Fit ").strip(), lambda: self.view.fit(), tr("Show the whole effect"))      # "Fit" alone is the size of a picture elsewhere
        head.addStretch(1)
        button("guide", tr("Guide"), self.show_guide, tr("Learn the builder in six short missions, and what every block does"))
        self.btn["guide"].setProperty("primary", True)
        button("file", tr("File"))
        button("save", tr("Save"), self.save, tr("Keep it in My effects (Ctrl+S)"))
        button("save_new", tr("Save as new…"), self.save_as_new).hide()          # only for an effect that is already in My effects
        button("panels", tr("Panels"))
        self.file_menu = QMenu(self)
        self.file_menu.addAction(tr("Empty ").strip(), self.new)                 # not the "Empty" of a slot
        self.examples_menu = self.file_menu.addMenu(tr("From an example"))
        for e in library.examples():
            self.examples_menu.addAction(e.name, lambda e=e: self.open_entry(e)).setToolTip(fx_texts.effect(e.path.stem))
        self.examples_menu.setToolTipsVisible(True)
        self.file_menu.addAction(tr("Ask an AI…"), self.show_ask_ai)
        self.file_menu.addAction(tr("View or edit as JSON…"), self.show_json)
        self.file_menu.addSeparator()
        self.file_menu.addAction(tr("Open…"), self.open)
        export = self.file_menu.addAction(tr("Export…"), self.export_file)
        export.setToolTip(tr("Save a copy of the effect as a file anywhere (to share it)."))
        self.file_menu.setToolTipsVisible(True)
        self.btn["file"].setMenu(self.file_menu)
        outer.addLayout(head)

        self.sides = mid = SidePanels(8)

        # ---- left: the blocks, or the effects
        self.left = QWidget()
        lv = QVBoxLayout(self.left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(6)
        tabs = QHBoxLayout()
        tabs.setSpacing(4)
        self.left_stack = QStackedWidget()
        self.tabs = []
        for i, text in enumerate((tr("Blocks"), tr("Effects"))):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setStyleSheet(f"QPushButton {{ padding: 6px 4px; border: none; border-radius: 6px; font-weight: 600; background: transparent; "
                            f"color: {C['muted']}; }} QPushButton:checked {{ background: {C['raised']}; color: {C['accent']}; }}")
            b.clicked.connect(lambda _=False, i=i: self.show_tab(i))
            tabs.addWidget(b, 1)
            self.tabs.append(b)
        lv.addLayout(tabs)
        self.palette_panel = BlockPalette()
        self.palette_panel.picked.connect(self.add_block)
        self.add_buttons = self.palette_panel.buttons
        self.left_stack.addWidget(self.palette_panel)
        self.library = LibraryWidget(self.lib_dir)
        self.library.open_example.connect(self.open_entry)
        self.library.open_mine.connect(self.open_entry)
        self.library.open_draft.connect(self._open_draft)
        self.library.open_slot.connect(self.open_slot)
        self.library.send_file.connect(self.send_file)
        self.library.empty_slot.connect(self.empty_slot)
        self.library.renamed.connect(self._file_renamed)
        self.library.changed.connect(self._show_open_effect)
        self.left_stack.addWidget(self.library)
        lv.addWidget(self.left_stack, 1)
        ask = QPushButton(tr("Ask an AI…"))                 # under both tabs: always in sight
        ask.setToolTip(tr("Let a chatbot design an effect for you."))
        ask.setStyleSheet(f"QPushButton {{ border-color: {C['accent']}; color: {C['accent']}; font-weight: 600; }}")
        ask.clicked.connect(self.show_ask_ai)
        self.btn["ask"] = ask
        lv.addWidget(ask)
        mid.add_panel(self.left, "fx/left_width", 206, 206)

        # ---- the canvas
        frame = QFrame()
        frame.setObjectName("graphFrame")
        frame.setStyleSheet(f"QFrame#graphFrame {{ border: 1px solid {C['border']}; border-radius: 12px; }}")
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(2, 2, 2, 2)
        fl.setSpacing(0)
        self.open_tag = QLabel()                      # which effect is open, always in sight
        self.open_tag.setTextFormat(Qt.RichText)
        self.open_tag.setStyleSheet(f"QLabel {{ background: {C['raised']}; border: none; border-left: 3px solid {C['accent']}; "
                                    "border-top-left-radius: 10px; border-top-right-radius: 10px; padding: 6px 12px; }")
        self.open_tag.setWordWrap(True)
        fl.addWidget(self.open_tag)
        self.coach = Coach(self)
        self.coach.ended.connect(self.end_mission)
        self.coach.show_guide.connect(lambda: (self.end_mission(), self.show_guide()))
        self.coach.start_next.connect(self.start_mission)
        fl.addWidget(self.coach)
        fl.addWidget(self.view, 1)
        mid.add_main(frame, 260)
        self.scene.quick_add.connect(self.quick_add)
        self.view.block_dropped.connect(self.add_block)

        # ---- right: the pedal knobs
        kn = QWidget()
        kl = QVBoxLayout(kn)
        kl.setContentsMargins(0, 2, 4, 0)
        kl.setSpacing(6)
        self.block_card = BlockCard()
        kl.addWidget(self.block_card)
        self.scene.selected.connect(self._show_block)
        cap = label(tr("PEDAL KNOBS"), role="caps", wrap=False)
        cap.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)           # must not widen the panel (Windows fonts are wide)
        kl.addWidget(cap)
        self.knobs = QVBoxLayout()
        self.knobs.setSpacing(6)
        kl.addLayout(self.knobs)
        add = QPushButton(tr("Add knob"))
        add.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        add.clicked.connect(self.add_knob)
        kl.addWidget(add)
        kl.addStretch(1)
        self.right = QScrollArea()
        self.right.setWidgetResizable(True)
        self.right.setFrameShape(QFrame.NoFrame)
        self.right.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.right.setWidget(kn)
        mid.add_panel(self.right, "fx/right_width", 214, 214)
        outer.addWidget(mid, 1)

        self.panels_menu = QMenu(self)
        self.panel_actions = {}
        for key, text, widget in (("left", tr("Blocks and effects"), self.left), ("right", tr("Pedal knobs"), self.right)):
            act = self.panels_menu.addAction(text)
            act.setCheckable(True)
            on = app_settings().value(f"fx/panel_{key}", True, type=bool)
            act.setChecked(on)
            widget.setVisible(on)
            act.toggled.connect(lambda on, key=key, w=widget: (w.setVisible(on), app_settings().setValue(f"fx/panel_{key}", on)))
            self.panel_actions[key] = act
        self.btn["panels"].setMenu(self.panels_menu)
        self.show_tab(int(app_settings().value("fx/tab", 0)))

        self.problem = label("", role="small")
        outer.addWidget(self.problem)

        # ---- bottom: hear it, what it costs, send it
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.play = QPushButton(tr("▶  Play riff"))
        self.play.setFixedWidth(108)
        self.play.clicked.connect(self.toggle_play)
        bar.addWidget(self.play)
        self.source_box = QComboBox()
        self.source_box.addItems([tr("Built-in riff"), tr("My WAV file…")])
        self.source_box.activated.connect(self._source_picked)
        self.source_box.setFixedWidth(max(130, self.source_box.sizeHint().width()))
        bar.addWidget(self.source_box)
        riff = QWidget()                              # the rarer settings of the riff player, in a menu
        rl = QVBoxLayout(riff)
        rl.setContentsMargins(10, 8, 10, 8)
        rl.setSpacing(8)
        self.amp = QCheckBox(tr("Amp-ish"))
        self.amp.setChecked(True)
        self.amp.setToolTip(tr("A little drive and a cab-like roll-off before the effect, so a modulation effect does not sound thin."))
        self.amp.toggled.connect(lambda on: self.engine and self.engine.set_amp(on))
        rl.addWidget(self.amp)
        self.calm_box = QCheckBox(tr("Calm"))
        self.calm_box.setToolTip(tr("Turns the motion off: no wobbling cables, flowing dots, bursts or shaking."))
        self.calm_box.setChecked(self.calm)
        self.calm_box.toggled.connect(self._set_calm)
        rl.addWidget(self.calm_box)
        self.export_btn = QPushButton(tr("Save sound…"))
        self.export_btn.setToolTip(tr("Render the riff through the effect into a WAV file."))
        rl.addWidget(self.export_btn)
        self.riff_menu = QMenu(self)
        act = QWidgetAction(self.riff_menu)
        act.setDefaultWidget(riff)
        self.riff_menu.addAction(act)
        self.export_btn.clicked.connect(lambda: (self.riff_menu.close(), self.export_wav()))
        more = QPushButton(tr("Riff options"))
        more.setToolTip(tr("Amp, motion, save the sound as a file"))
        more.setMenu(self.riff_menu)
        self.btn["riff"] = more
        bar.addWidget(more)
        bars = QVBoxLayout()
        bars.setSpacing(0)
        self.cpu = CpuBar(tr("{pct}% of the DSP"))
        self.mem = CpuBar(tr("{pct}% echo memory"))
        self.mem.setToolTip(tr("Delays and diffusers keep their sound in memory: longer times need more. The pedal has a fixed amount for one effect."))
        bars.addWidget(self.cpu)
        bars.addWidget(self.mem)
        bar.addLayout(bars, 1)
        self.send_btn = QPushButton(tr("Send to pedal…"))
        self.send_btn.setProperty("primary", True)
        self.send_btn.clicked.connect(lambda: self.send())      # not the click's `checked` value: False would mean slot 1
        bar.addWidget(self.send_btn)
        outer.addLayout(bar)
        self.guide = None                             # made when it is opened
        guard_wheel(self)
        QShortcut(QKeySequence.Save, self, activated=self.save)

    def _fit_title(self):
        """In a small window the buttons need the room of the page's title: half a title helps nobody, the menu has it too."""
        lay = self.layout().itemAt(0).layout()
        others = sum(lay.itemAt(i).sizeHint().width() + lay.spacing() for i in range(1, lay.count()) if lay.itemAt(i).widget() is None or
                     not lay.itemAt(i).widget().isHidden())
        self.title.setVisible(self.title.sizeHint().width() + others <= self.width())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_title()
        if self.guide is not None:
            self.guide.setGeometry(self.rect())

    # ------------------------------------------------------------ the guide
    def show_guide(self):
        if self.guide is None:
            self.guide = GuidePage(self)
            self.guide.start.connect(self.start_mission)
        self.guide.open()

    def start_mission(self, index):
        """The mission's own small effect on the canvas. Only the last mission's can be saved. What was open comes back at the end."""
        if not self.coach.active:
            self._name_edited()                       # a name still being typed
            self._confirm_discard()                   # also on the disk, should the app close during the mission
            self.before_mission = {k: getattr(self, k) for k in ("path", "origin", "dirty", "saved_name", "draft_is_this")}
            self.before_mission.update(graph=self.graph, knobs=dict(self.knob_values))
        if self.guide is not None:
            self.guide.hide()
        for act in self.panel_actions.values():
            act.setChecked(True)
        self.show_tab(0)
        self.path, self.origin = None, "new"
        self.load_graph(MISSIONS[index].start())
        self.coach.start(index)
        self._show_open_effect()

    def end_mission(self):
        """Back to the effect that was open before the missions, as it was."""
        if self._is_mine():                           # the last mission's effect was saved: go on with that one
            self.coach.stop()
            if self.dirty:
                self._draft_timer.start(2500)
            self._show_open_effect()
            return
        was = self.before_mission
        self.path, self.origin = was["path"], was["origin"]
        self.load_graph(was["graph"])                 # ends the mission
        self.knob_values.update(was["knobs"])
        self._rebuild_knobs()
        self._changed(rebuild=False)
        self.dirty, self.saved_name, self.draft_is_this = was["dirty"], was["saved_name"], was["draft_is_this"]
        if not self.dirty:
            self._draft_timer.stop()
        self._show_open_effect()

    def _practice(self) -> bool:
        """True, and the line says so, while a practice mission runs: nothing is saved or sent."""
        if self.coach.practice:
            self._say(tr("This is practice: nothing is saved or sent."))
        return self.coach.practice

    def _show_block(self, nid):
        self.block_card.show_block(self.graph.node(nid)["type"] if any(n["id"] == nid for n in self.graph.nodes) else None)

    def show_tab(self, i):
        i = 1 if i == 1 else 0
        self.tabs[i].setChecked(True)
        self.left_stack.setCurrentIndex(i)
        app_settings().setValue("fx/tab", i)

    # ------------------------------------------------------------ quick add
    def quick_add(self, scene_pos, source):
        """A small search list at the spot; with a cable (source = the port it came from) only blocks that can take it."""
        names = block_names()
        if source is not None:
            nid, side, index = source
            kind = dict(self.graph.out_ports(nid) if side == "out" else self.graph.in_ports(nid))[index]["kind"]
            other = "in" if side == "out" else "out"
            fits = {b["name"] for b in fx.table()["blocks"] if any(p and p["kind"] == kind for p in b[other])}
            names = [n for n in names if n in fits]
        popup = QuickAdd(self, names)
        popup.picked.connect(lambda name: self.add_block_at(name, scene_pos, source))
        self.popup = popup
        popup.open_at(self.view.viewport().mapToGlobal(self.view.mapFromScene(scene_pos)))

    def add_block_at(self, name, scene_pos, source=None):
        nid = self.add_block(name, scene_pos)
        if nid is None or source is None:
            return
        src, side, index = source
        kind = dict(self.graph.out_ports(src) if side == "out" else self.graph.in_ports(src))[index]["kind"]
        port = next(i for i, p in (self.graph.in_ports(nid) if side == "out" else self.graph.out_ports(nid)) if p["kind"] == kind)
        try:
            self.graph.connect(src, index, nid, port) if side == "out" else self.graph.connect(nid, port, src, index)
        except GraphError as e:
            self._say(fx.shown(e), bad=True)
            return
        self.scene.rebuild()
        self._changed(rebuild=False)

    # ------------------------------------------------------------ small helpers
    def _say(self, text, bad=False):
        self.problem.setText(text)
        self.problem.setStyleSheet(f"color:{C['danger'] if bad else C['muted']}")

    def _set_calm(self, on):
        self.calm = on
        self.scene.calm = on
        self.cpu.calm = on
        self.mem.calm = on
        app_settings().setValue("fx/calm", on)
        self.scene.update()

    def _starter(self) -> Graph:
        try:
            return Graph.load(fx.recipes_dir() / "harm_trem.ogfx")
        except Exception:
            return Graph()

    def limit(self) -> int:
        return editor_model.catalog().cpu_budget

    def _mark_dirty(self):
        self.dirty = True
        self._draft_timer.start(2500)                   # unsaved work is kept as a draft even if the app closes
        self._show_open_effect()

    def _edit_group(self, key):
        """A run of edits of the same field (typing in a spin box) is one undo step."""
        now = time.monotonic()
        fresh = self._last_edit is None or self._last_edit[0] != key or now - self._last_edit[1] > 1.5
        self._last_edit = (key, now)
        return fresh

    # ------------------------------------------------------------ the graph as a document
    def load_graph(self, graph: Graph):
        self.coach.stop()                             # another effect is opened: the mission is over
        if self.curve_window is not None:             # it draws a block of the effect that was open
            self.curve_window.close()
        self.knob_values.clear()                      # the knobs of the new effect start where it says
        self.scene.collapsed.clear()
        self.graph = graph
        self.scene.graph = graph
        self.scene.rebuild()
        if self.scene.overlapping():
            self.scene.auto_layout()
        self.name.setText(graph.name)
        self._rebuild_knobs()
        self._changed(rebuild=False)
        self.dirty = False
        self.draft_is_this = self.origin == "draft"
        self.saved_name = graph.name
        self._show_open_effect()
        QTimer.singleShot(0, self.view, lambda: self.view.fit(readable=True))

    def new(self):
        self._confirm_discard()
        self.path, self.origin = None, "new"
        self.load_graph(Graph())
        self._say(tr("Add blocks from the left, then connect the dots from In to Out."))

    def open_entry(self, entry):
        """An example or a My effects file."""
        self._confirm_discard()
        try:
            g = Graph.load(entry.path)
        except Exception as e:                                  # noqa: BLE001 - a damaged file can fail anywhere
            QMessageBox.warning(self, tr("Cannot open that file"), fx.why_not(e))
            return
        mine = Path(entry.path).parent == self.lib_dir
        self.origin = "mine" if mine else str(entry.path)
        self.path = Path(entry.path) if mine else None          # an example is read-only: Save makes a copy in My effects
        self.load_graph(g)
        if not mine:
            self._say(tr("{name} is an example. Change it and press Save to keep your own copy.", name=g.name))

    def _open_draft(self, entry):
        self._confirm_discard()
        try:
            g = Graph.load(entry.path)
        except Exception as e:                                  # noqa: BLE001 - a damaged file can fail anywhere
            QMessageBox.warning(self, tr("Cannot open that file"), fx.why_not(e))
            return
        self.path, self.origin = None, "draft"
        self.load_graph(g)
        self._mark_dirty()

    def open_slot(self, slot):
        """Read an effect back from the pedal."""
        rec = self.slots.get(slot)
        if rec is None or "blocks" not in rec:
            QMessageBox.information(self, tr("On the pedal"), tr("Slot {slot} is empty.", slot=slot + 1) if rec is None else
                                    tr("This pedal cannot run that effect: update the pedal's firmware."))
            return
        self._confirm_discard()
        try:
            g = Graph.from_recipe(rec)
        except Exception as e:                                  # noqa: BLE001
            QMessageBox.warning(self, tr("Cannot open that effect"), fx.why_not(e))
            return
        self.path, self.origin = None, slot
        self.load_graph(g)
        self._say(tr("Read “{name}” back from slot {slot}. Press Save to keep a copy on this computer.", name=g.name, slot=slot + 1))

    def open(self, path=None):
        """Open… from a file anywhere: a copy goes into My effects."""
        self._confirm_discard()
        copy = path is None
        if path is None:
            path, _ = QFileDialog.getOpenFileName(self, tr("Open an effect"), app_settings().value("fx/dir", ""),
                                                  tr("Effect recipes") + " (*.ogfx);;" + tr("All files") + " (*)")
        if not path:
            return
        try:
            g = Graph.load(path)
        except Exception as e:                                  # noqa: BLE001 - a damaged file can fail anywhere
            QMessageBox.warning(self, tr("Cannot open that file"), fx.why_not(e))
            return
        app_settings().setValue("fx/dir", str(Path(path).parent))
        if copy:
            path = library.save(self.lib_dir, g)
            self.library.refresh()
        self.path, self.origin = Path(path), "mine"
        self.load_graph(g)

    def save(self, path=None):
        """Save: into My effects (an effect that came from there replaces its file). With a path: writes that file."""
        self._name_edited()                                    # Ctrl+S while still typing the name
        if self._practice():
            return
        if path is not None:
            self.graph.save(path)
            app_settings().setValue("fx/dir", str(Path(path).parent))
            self._saved(path)
        elif not self._is_mine():
            self._save_new(self.graph.name)
        elif self.graph.name == self.saved_name:
            self._saved(library.save(self.lib_dir, self.graph, self.path))
        else:
            answer = self._ask_renamed()
            if answer == "both":
                self._save_new(self.graph.name)
            elif answer == "replace":
                others = [e.name.lower() for e in library.my_effects(self.lib_dir) if e.path != self.path]
                if self.graph.name.lower() in others:
                    self._set_name(library.free_name(self.lib_dir, self.graph.name))
                else:
                    self._set_name(self.graph.name)
                self._saved(library.rename(library.save(self.lib_dir, self.graph, self.path), self.graph.name))

    def save_as_new(self):
        """Keeps the effect in My effects as it was and goes on with a new one."""
        self._name_edited()
        name = self._ask_new_name(library.free_name(self.lib_dir, self.graph.name))
        if name:
            self._save_new(name)

    def _is_mine(self) -> bool:
        return self.path is not None and self.path.parent == self.lib_dir and self.path.exists()

    def _save_new(self, name):
        wanted = self.graph.name
        self._set_name(library.free_name(self.lib_dir, name))
        self._saved(library.save(self.lib_dir, self.graph), renamed=self.graph.name != wanted)

    def _set_name(self, name):
        self.graph.set_name(name)
        self.name.setText(name)

    def _saved(self, path, renamed=False):
        self.path, self.dirty, self.saved_name, self.origin = Path(path), False, self.graph.name, "mine"
        if self.path.parent == self.lib_dir:
            if self.draft_is_this:
                library.draft_clear(self.lib_dir)
            self.draft_is_this = False
            self.library.refresh()
        self._show_open_effect()
        done = tr("Saved as “{name}”.", name=self.graph.name) if renamed else tr("Saved.")
        self._say(done if self._finished() else done + " " + tr("It is not finished yet, so it is a draft and cannot go to the pedal."))

    def _ask_new_name(self, name):
        d = QInputDialog(self)
        d.setWindowTitle(tr("Save as new"))
        d.setLabelText(tr("“{name}” stays as it is. Name of the new effect (up to {n} letters):", name=self.saved_name, n=fx.compile.NAME_MAX))
        d.setTextValue(name)
        d.setOkButtonText(tr("Save"))
        d.findChild(QLineEdit).setMaxLength(fx.compile.NAME_MAX)
        return d.textValue().strip() if d.exec() == QDialog.Accepted else ""

    def _ask_renamed(self):
        """The name was changed and Save pressed: "both", "replace" or None (cancel)."""
        box = QMessageBox(QMessageBox.Question, tr("Save"), tr("You renamed “{old}” to “{new}”.", old=self.saved_name, new=self.graph.name),
                          parent=self)
        box.setInformativeText(tr("Keep “{name}” too, or replace it?", name=self.saved_name))
        both = box.addButton(tr("Keep both"), QMessageBox.AcceptRole)
        replace = box.addButton(tr("Replace “{name}”", name=self.saved_name), QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(both)
        box.exec()
        return {both: "both", replace: "replace"}.get(box.clickedButton())

    def _file_renamed(self, old, new):
        """The open effect was renamed in the list: go on with the renamed file."""
        if self.path is not None and self.path == Path(old):
            self.path = Path(new)
            self.saved_name = library._entry(self.path).name
            self._set_name(self.saved_name)

    def _show_open_effect(self):
        """The strip over the canvas, the highlighted list entry and the save buttons."""
        mine = self._is_mine()
        example = isinstance(self.origin, str) and self.origin.endswith(".ogfx")
        where = (tr("in My effects") if mine else tr("example") if example else
                 tr("from pedal slot {slot}", slot=self.origin + 1) if isinstance(self.origin, int) else
                 tr("from an AI") if self.origin == "ai" else tr("practice, nothing is saved") if self.coach.practice else tr("new effect"))
        text = (f"<span style='font-size:16px; font-weight:700'>{html.escape(self.graph.name)}</span>"
                f"&nbsp;&nbsp;<span style='color:{C['muted']}; font-size:12px'>{where}</span>")
        if self.dirty and not self.coach.practice:
            text += f"&nbsp;&nbsp;<span style='color:{C['accent']}; font-size:12px'>● {tr('not saved')}</span>"
        if example and (about := fx_texts.effect(Path(self.origin).stem)):
            text += f"<br><span style='font-size:12px'>{html.escape(about)}</span>"
        self.open_tag.setText(text)
        self.library.set_current(str(self.path) if mine else self.origin if example or isinstance(self.origin, int) else None, self.dirty)
        self.btn["save_new"].setVisible(mine)
        self.btn["save_new"].setToolTip(tr("Keep “{name}” as it is and save this as another effect", name=self.saved_name) if mine else "")
        self._fit_title()
        self.btn["save"].setToolTip(tr("Replaces “{name}” in My effects (Ctrl+S)", name=self.saved_name) if mine else tr("Keep it in My effects (Ctrl+S)"))

    def _finished(self) -> bool:
        try:
            self.graph.to_recipe()
            return True
        except fx.RecipeError:
            return False
        except Exception:                                      # noqa: BLE001 - GraphError: unfinished
            return False

    def export_file(self):
        if self._practice():
            return
        start = str(Path(app_settings().value("fx/dir", "")) / f"{self.graph.name}.ogfx")
        path = ask_save_path(self, tr("Save a copy of the effect"), start, tr("Effect recipes") + " (*.ogfx)", ".ogfx")
        if path:
            try:
                self.graph.save(path)
            except OSError as e:
                self._say(tr("Could not write the file: {error}", error=e), bad=True)
                return
            app_settings().setValue("fx/dir", str(Path(path).parent))
            self._say(tr("Copy saved."))

    def _confirm_discard(self):
        """Switching effects never loses work: unsaved changes are kept as a draft (listed under My effects)."""
        if self.dirty:
            self._save_draft()
        return True

    def _save_draft(self):
        if self.coach.active:                                    # a mission's exercise must not take the place of real unsaved work
            return
        try:
            new = not self.draft_is_this
            if new:
                library.draft_keep(self.lib_dir)                 # of another effect, or from the last time the app ran
            library.draft_save(self.lib_dir, self.graph)
            self.draft_is_this = True
            if new:
                self.library.refresh()
        except OSError:
            pass

    # ---- the effect as text
    def _recipe(self, graph):
        """The graph's recipe, None while it is not finished."""
        try:
            return graph.to_recipe() if graph.nodes else None
        except Exception:                                      # noqa: BLE001 - RecipeError, GraphError: unfinished
            return None

    def show_json(self):
        self._name_edited()                                    # a name still being typed
        recipe = self._recipe(self.graph)
        w = self.json_window = JsonWindow(self, self.graph.name, ai.recipe_text(recipe) if recipe else "")
        w.loaded.connect(self._json_loaded)
        w.show()

    def _json_loaded(self, res):
        """Apply: one undo step; the open file stays the open file, so Save replaces it and an example is still only copied."""
        recipe = self._recipe(self.graph)
        same = recipe is not None and recipe == self._recipe(res.graph)
        if not same:
            if self.curve_window is not None:
                self.curve_window.close()
            self.graph.take(res.graph)
            self.knob_values.clear()
            self.scene.collapsed.clear()
            self.scene.clearSelection()
            self.scene.rebuild()
            if res.arranged and self.scene.overlapping():       # positions the person wrote are left alone
                self.scene.auto_layout()
            self.name.setText(self.graph.name)
            self._rebuild_knobs()
            self._changed(rebuild=False)
            QTimer.singleShot(0, self.view, lambda: self.view.fit(readable=True))
        said = [tr("Nothing changed.") if same else tr("Applied.")] + [fx.shown(n) for n in res.notes]
        over = self.graph.cost() > self.limit()
        if over:
            said.append(tr("This effect needs more DSP than the pedal has: remove a block."))
        self._say(" ".join(said), bad=over)

    # ---- Ask an AI
    def show_ask_ai(self):
        if self.ask_window is None:
            self.ask_window = AskAiWindow(self)
            self.ask_window.loaded.connect(self._ai_loaded)
        w = self.ask_window
        if self.pasted_text and not w.paste.toPlainText():
            w.paste.setPlainText(self.pasted_text)
        w.show()
        w.raise_()
        w.activateWindow()

    def _ai_loaded(self, res):
        self.pasted_text = self.ask_window.paste.toPlainText() if self.ask_window else ""
        self._confirm_discard()
        self.path, self.origin = None, "ai"
        self.load_graph(res.graph)
        self._mark_dirty()
        self._say("  ".join([tr("Loaded “{name}” from the AI's answer. It is not saved yet.", name=res.graph.name), " ".join(map(fx.shown, res.notes))]).strip())

    def paste_effect(self):
        """Ctrl+V on the canvas: JSON on the clipboard is loaded, anything else is left alone."""
        text = QApplication.clipboard().text()
        if "{" not in text:
            return
        self.pasted_text = text
        self.show_ask_ai()
        self.ask_window.paste.setPlainText(text)
        self.ask_window.load()

    def draw_curve(self, nid):
        """The window that draws a block's curve; one at a time."""
        if self.curve_window is not None:
            self.curve_window.close()
        w = self.curve_window = CurveDialog(self, nid)
        w.finished.connect(lambda _=0, w=w: self._curve_closed(w))
        w.show()

    def _curve_closed(self, w):
        if self.curve_window is w:
            self.curve_window = None

    def _defaults(self) -> dict:
        return {c["name"]: c["default"] for c in self.graph.controls}

    def undo(self):
        before = self._defaults()
        if self.graph.undo():
            self._after_history(before)

    def redo(self):
        before = self._defaults()
        if self.graph.redo():
            self._after_history(before)

    def _after_history(self, before):
        keep = self.scene._selected_node()
        for c in self.graph.controls:                 # a step that moved a knob shows: not hidden by where the knob was turned to
            if before.get(c["name"]) != c["default"]:
                self.knob_values.pop(c["name"], None)
        self.scene.rebuild()
        self.name.setText(self.graph.name)
        self._rebuild_knobs()
        if keep in self.scene.nodes:
            self.scene.nodes[keep].setSelected(True)
        self._changed(rebuild=False)

    def _name_edited(self):
        typed = self.name.text().strip()
        name = fx.compile.effect_name(typed)
        if name != self.graph.name:
            self.graph.checkpoint()
            self.graph.name = name
            self.graph.short = fx.compile.short_name(name)
            self._changed(rebuild=False)
        if typed != name:
            self.name.setText(name)
            if typed:
                self._say(tr("The pedal shows only Latin letters: the effect is called “{name}”.", name=name))

    def add_block(self, name, at=None):
        """At a spot on the canvas, or near the middle of what is shown. Returns the new block's id, or None."""
        spread = 30 if at is None else 0
        sel = self.view.mapToScene(self.view.viewport().rect().center()) if at is None else at
        x = sel.x() - 90 + random.randint(-spread, spread)
        y = sel.y() - 40 + random.randint(-spread, spread)
        try:
            nid = self.graph.add_node(name, x, y)
        except GraphError as e:
            self._say(fx.shown(e), bad=True)
            return
        self.scene.rebuild()
        self.scene.nodes[nid].setSelected(True)
        self.scene.pop(self.scene.nodes[nid].mapToScene(QPointF(90, 20)))
        self._changed(rebuild=False)
        return nid

    def add_knob(self):
        try:
            self.graph.add_control(f"Knob{len(self.graph.controls) + 1}", "", 0, 99, 50)
        except GraphError as e:
            self._say(fx.shown(e), bad=True)
            return
        self._rebuild_knobs()
        self._changed(rebuild=False)

    # ------------------------------------------------------------ knobs panel
    def _clear(self, layout):
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
            elif item.layout():
                self._clear(item.layout())

    def _rebuild_knobs(self):
        panel = self.right.widget()
        panel.setUpdatesEnabled(False)                  # one repaint with the new rows in place: no flash
        try:
            self._build_knobs()
            self.knobs.activate()
        finally:
            panel.setUpdatesEnabled(True)

    def _build_knobs(self):
        opened = {r.index for r in getattr(self, "knob_rows", []) if r.more.isChecked()}
        for r in getattr(self, "knob_rows", []):       # also one that is being dragged, which is not in the layout
            r.hide()
        self._clear(self.knobs)
        for r in getattr(self, "knob_rows", []):
            if r.parent() is not None:
                r.setParent(None)
                r.deleteLater()
        self.knob_rows = []
        for i, c in enumerate(self.graph.controls):
            val = self.knob_values.get(c["name"])
            if val is not None and not c["min"] <= val <= c["max"]:
                del self.knob_values[c["name"]]                           # outside the new range: an option that is gone
                val = None
            if c.get("options"):
                picked = int((c["default"] if val is None else val) + 0.5)
                row = SwitchRow(i, c, picked, self._links(i, picked), open_=i in opened)
            else:
                row = KnobRow(i, c, open_=i in opened)
            if val is not None and not c.get("options"):
                row.slider.blockSignals(True)
                row.slider.setValue(row._pos(val))
                row.slider.blockSignals(False)
                row.value.setText(row._fmt(val))
            row.edited.connect(self._knob_edited)
            row.moved.connect(self._knob_moved)
            row.removed.connect(self._knob_removed)
            row.dropped.connect(self._knob_dropped)
            row.column = self.knobs
            self.knobs.addWidget(row)
            row.show()                                  # now, not on the next turn of the event loop
            self.knob_rows.append(row)
        if not self.graph.controls:
            self.knobs.addWidget(label(tr("No knobs yet: the effect has nothing to turn on the pedal."), role="small"))
        guard_wheel(self)

    def _links(self, index, picked) -> list:
        """What a switch sets: [(block id, parameter, "Shaper drive", the picked option's value)]."""
        names = [block_said(n["type"]).shown() for n in self.graph.nodes]
        out = []
        for m in self.graph.maps:
            if m["control"] == index and m["curve"] == "steps":
                at = next(k for k, n in enumerate(self.graph.nodes) if n["id"] == m["node"])
                name = names[at] if names.count(names[at]) == 1 else f"{names[at]} {names[:at + 1].count(names[at])}"
                prm = next(p for p in self.graph.spec(m["node"])["params"] if p["name"] == m["param"])
                out.append((m["node"], prm, f"{name} {tr(m['param'])}", m["values"][picked]))
        return out

    def _switch_edited(self, index, what, value):
        """An edit in a switch's row, or a change between knob and switch."""
        c = self.graph.controls[index]
        name, picked = c["name"], int(self.knob_values.get(c["name"], c["default"]) + 0.5)
        try:
            if what == "kind":
                (self.graph.make_switch if value == "switch" else self.graph.make_knob)(index)
                self.knob_values.pop(name, None)
            elif what == "add":
                self.graph.add_option(index)
                self.knob_values[name] = float(len(c["options"]) - 1)          # the new one, ready to be set
            elif what == "remove":
                self.graph.remove_option(index, value)
                self.knob_values.pop(name, None)
            elif what == "rename":
                which, typed = value
                if typed == c["options"][which]:
                    return
                self.graph.rename_option(index, which, typed or c["options"][which])
            else:                                                               # "value": (block, parameter, number)
                nid, param, number = value
                if self.graph.map_of(nid, param)["values"][picked] == number:
                    return
                self.graph.set_option_value(nid, param, picked, number)
        except GraphError as e:
            self._say(fx.shown(e), bad=True)
            return
        self._changed(rebuild=False)
        if what == "rename" and self.graph.controls[index]["options"][value[0]] != value[1] and value[1]:
            self._say(tr("The pedal shows up to {n} plain letters: {name}", n=fx.compile.OPTION_MAX,
                         name=self.graph.controls[index]["options"][value[0]]))
        QTimer.singleShot(0, self, self._rebuild_knobs)                              # not from inside one of the row's own signals

    def _knob_edited(self, index, field, value):
        if index >= len(self.graph.controls):
            return
        c = self.graph.controls[index]
        if field in ("kind", "add", "remove", "rename", "value"):
            self._switch_edited(index, field, value)
            return
        if c.get(field) == value:
            return
        if field in ("min", "max", "default") and not c.get("options"):
            trial = dict(c, **{field: value})
            if not trial["max"] > trial["min"] or not trial["min"] <= trial["default"] <= trial["max"]:
                self._say(tr("Knob {name}: needs min < max and min <= default <= max", name=c["name"]), bad=True)
                self._rebuild_knobs()
                return
        if field == "name" and any(o["name"] == value for k, o in enumerate(self.graph.controls) if k != index):
            self._say(tr("Two knobs cannot have the same name."), bad=True)
            self._rebuild_knobs()
            return
        old = c["name"]
        self.graph.update_control(index, **{field: value})
        if field == "default":
            self.knob_values.pop(old, None)                                 # the slider goes to where the effect will start
        elif field == "name" and old in self.knob_values:
            self.knob_values[c["name"]] = self.knob_values.pop(old)
        if field != "name":
            if c.get("options"):
                QTimer.singleShot(0, self, self._rebuild_knobs)
            else:
                self._rebuild_knobs()
        self._changed(rebuild=False)
        if field == "name" and c["name"] != value:                          # fitted to what the pedal can show
            self._say(tr("The pedal shows up to {n} plain letters: {name}", n=fx.compile.CONTROL_NAME_MAX, name=c["name"]))
            QTimer.singleShot(0, self, self._rebuild_knobs)                       # not from inside the text field's own signal

    def _knob_moved(self, index, value):
        c = self.graph.controls[index]
        self.knob_values[c["name"]] = value
        if self.engine is not None:
            self.engine.set_control(index, value)          # live, no restart
        if c.get("options"):                               # the blocks and the row show what this option sets
            for it in self.scene.nodes.values():
                it.update()
            QTimer.singleShot(0, self, self._rebuild_knobs)

    def _knob_dropped(self, index, to):
        opened = [r.more.isChecked() for r in self.knob_rows]
        opened.insert(to, opened.pop(index))
        self.graph.move_control(index, to)
        panel = self.right.widget()
        panel.setUpdatesEnabled(False)
        for row, on in zip(self.knob_rows, opened):               # what is open goes with its knob
            row.more.setChecked(on)
        self._rebuild_knobs()                                     # at once: this comes from the slide's end, not a mouse event
        self._changed(rebuild=False)

    def _knob_removed(self, index):
        self.graph.remove_control(index)
        self._rebuild_knobs()
        self._changed(rebuild=False)

    # ------------------------------------------------------------ after every edit
    def _changed(self, rebuild=True):
        self._mark_dirty()
        self.scene.update_cables()
        for it in self.scene.nodes.values():
            it.update()
        cost = self.graph.cost()
        if self.curve_window is not None:
            self.curve_window.refresh()
        self.cpu.set_cost(cost, self.limit())
        self.mem.set_cost(self.graph.memory(), fx.compile.MEMORY_BUDGET)
        problems = self.graph.problems()
        err = None
        if not problems:
            try:
                self.last_blob = self.graph.check()
            except fx.RecipeError as e:
                err, self.last_blob = fx.shown(e), None
        else:
            self.last_blob = None
        if problems:
            self._say(fx.shown(problems[0]))
        elif err:
            self._say(err, bad=True)
        elif cost > self.limit():
            self._say(tr("This effect needs more DSP than the pedal has: remove a block."), bad=True)
        else:
            self._say(tr("Ready: {name}, {blocks} blocks, {knobs} knobs.", name=self.graph.name, blocks=len(self.graph.nodes),
                         knobs=len(self.graph.controls)))
        self.send_btn.setEnabled(self.last_blob is not None and cost <= self.limit())
        self.btn["undo"].setEnabled(bool(self.graph._undo))
        self.btn["redo"].setEnabled(bool(self.graph._redo))
        self._debounce.start(120)

    # ------------------------------------------------------------ audition
    def _reload_engine(self):
        if not audition.available():
            return
        if self.last_blob is None:
            if self.engine is not None:
                self.engine.set_enabled(False)          # an unfinished effect plays the plain guitar, not the last good version
            return
        if self.engine is None:
            self.engine = audition.Engine()
        values = [self.knob_values.get(c["name"], c["default"]) for c in self.graph.controls]
        values = [min(c["max"], max(c["min"], v)) for v, c in zip(values, self.graph.controls)]
        try:
            self.engine.load(self.last_blob, values)
            self.engine.set_enabled(True)
            self.engine.set_amp(self.amp.isChecked())
            self.engine.set_tempo(audition.RIFF_BPM if self.source_box.currentIndex() == 0 else 120.0)
        except fx.RecipeError as e:
            self._say(fx.shown(e), bad=True)

    def _source_samples(self):
        if self.source is None:
            self.source = audition.builtin_riff()
        return self.source

    def _source_picked(self, i):
        if i == 0:
            self.source, self.source_name = None, "riff"
        else:
            path, _ = QFileDialog.getOpenFileName(self, tr("Play a WAV file through the effect"), app_settings().value("fx/wav_dir", ""),
                                                  tr("WAV files") + " (*.wav)")
            if not path:
                self.source_box.setCurrentIndex(0 if self.source_name == "riff" else 1)
                return
            try:
                self.source = audition.load_wav(path)
                if len(self.source) < 4410:
                    raise ValueError(fx.Said("that file is too short"))
            except Exception as e:
                QMessageBox.warning(self, tr("Cannot use that file"), fx.shown(e))
                self.source_box.setCurrentIndex(0)
                self.source, self.source_name, i = None, "riff", 0
            else:
                self.source_name = Path(path).name
                app_settings().setValue("fx/wav_dir", str(Path(path).parent))
        if self.engine is not None:
            self.engine.set_tempo(audition.RIFF_BPM if i == 0 else 120.0)
        if self.player is not None:
            self.player.play(self._source_samples())

    def _output(self, failed):
        """The riff plays where the player listens (the sound button in the bar)."""
        player = self.studio.player_class(lambda text: failed(tr(text)), to=self.studio.output())
        player.gain = self.studio.volume()
        return player

    def _listens_elsewhere(self):
        if self.player is None or self.way in (None, self.studio.place.way()):
            return
        plays = not self.player.releasing                    # it goes on there
        self._stop_player()
        if plays:
            self.toggle_play()

    def _volume(self):
        if self.player is not None and self.player.output is not None:
            self.player.stream.gain = self.studio.volume()

    def toggle_play(self):
        if self.player is not None and self.player.playing:
            if not self.player.releasing:                        # stop playing: the effect rings out (see _level)
                self.player.release()
                self.play.setText(tr("▶  Play riff"))
                return
            if not self.player.error:
                self.player.resume()                             # played again while it still rings
                self.play.setText(tr("■  Stop"))
                return
            self._stop_player()
        if not audition.available():
            self._say(tr("Hearing the effect needs the audition library (built from a development checkout)."), bad=True)
            return
        ours = self.studio is not None and audio.POSSIBLE
        if not ours and not audition.audio_output_available():
            self._say(tr("To hear it, install the optional 'sounddevice' package (pip install sounddevice). Save sound… works without it."), bad=True)
            return
        if not self._playable():
            return
        self._reload_engine()
        self.player = audition.Player(self.engine, self._source_samples(), output=self._output if ours else None)
        self.way = self.studio.place.way() if ours else None
        try:
            self.player.start()
        except Exception as e:
            self._say(fx.shown(e), bad=True)
            self.player = None
            return
        self.play.setText(tr("■  Stop"))

    def _playable(self) -> bool:
        """False, and the line says what is missing: it must not be replaced by "see the line above"."""
        if self.last_blob is None:
            problems = self.graph.problems()
            if problems:
                self._say(tr("Finish the effect first.") + " " + fx.shown(problems[0]), bad=True)
            return False
        return True

    def _level(self):
        if self.player is not None and self.player.error:
            self._say(tr("The sound stopped: {error}", error=self.player.error), bad=True)
            self._stop_player()
        elif self.player is not None and self.player.done:
            self._stop_player()
        self.scene.level = self.player.level if self.player is not None and self.player.playing else 0.0

    def _stop_player(self):
        """Silence now (no ring-out, only a short fade)."""
        if self.player is not None:
            self.player.stop()
            self.player = None
            self.engine.forget()
        self.play.setText(tr("▶  Play riff"))

    def export_wav(self):
        if not audition.available():
            self._say(tr("Hearing the effect needs the audition library (built from a development checkout)."), bad=True)
            return
        if not self._playable():
            return
        path = ask_save_path(self, tr("Save the sound"), str(Path(app_settings().value("fx/dir", "")) / f"{self.graph.name}.wav"), "WAV (*.wav)", ".wav")
        if not path:
            return
        values = [self.knob_values.get(c["name"], c["default"]) for c in self.graph.controls]
        y = audition.render(self.last_blob, self._source_samples(), values, amp=self.amp.isChecked())
        import wave
        try:
            with open(path, "wb") as file, wave.open(file, "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(audition.RATE)
                w.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())
        except OSError as e:
            self._say(tr("Could not write the file: {error}", error=e), bad=True)
            return
        self._say(tr("Saved the sound."))

    # ------------------------------------------------------------ the pedal
    @property
    def protocol(self) -> int:
        return self.editor.protocol if self.editor is not None and getattr(self.editor, "connected_ok", False) else 0

    def showEvent(self, e):
        super().showEvent(e)
        self.library.refresh()                               # files may have changed while another page was shown
        if self.editor is not None:
            self.editor.want_connection(self, True)          # the Editor page connects only while it is shown
            if self.editor.connected_ok and self.protocol >= FX_PROTOCOL:
                self.editor._loadFx.emit()

    def _slots_read(self, slots):
        self.slots = slots
        self.library.set_pedal(True, slots)
        if self.send_dialog is not None:
            self.send_dialog.set_slots(slots)
        if self.editor is not None and getattr(self.editor, "connected_ok", False):
            for i, rec in slots.items():
                if rec is not None and "blocks" in rec:
                    self.editor._usageFx.emit(i)                 # "used by presets ..." in the list

    def _pedal_state(self, *_):
        """Connected or not: the list of the pedal's slots must not show old ones, or a wrong reason."""
        if not getattr(self.editor, "connected_ok", False):
            self.slots = {}                                      # another pedal, or the same with other effects, may come next
            self.library.set_pedal(False)
            if self.send_dialog is not None:
                self.send_dialog.set_slots({})
                self.send_dialog.set_sending(False, tr("Lost the connection to the pedal.") + " " + tr("Connect it again to send the effect."))
        elif self.protocol < FX_PROTOCOL:
            self.library.set_pedal(False, note=tr("Needs newer firmware."))
        elif not self.library.pedal_ok:
            self.library.set_pedal(False, note=tr("Reading the slots…"))
            if self.isVisible():
                self.editor._loadFx.emit()

    def _send_stage(self, text, sent, total):
        if self.send_dialog is not None:
            self.send_dialog.progress(text, sent, total)

    def _send_usage(self, slot, usage):
        self.library.set_usage(slot, usage)
        if self.send_dialog is not None:
            self.send_dialog.set_usage(slot, usage)

    def send(self, slot=None):
        if self.last_blob is None or self._practice():
            return
        self._open_send(self.last_blob, self.graph.name, self.graph.cost(), slot)

    def send_file(self, path, slot):
        """A My effects entry dropped on a slot of the pedal."""
        try:
            g = Graph.load(path)
            blob = g.check()
        except Exception as e:                                  # noqa: BLE001
            QMessageBox.warning(self, tr("Cannot send that effect"), fx.why_not(e))
            return
        self._open_send(blob, g.name, g.cost(), slot)

    def _open_send(self, blob, name, cost, slot=None):
        if self.editor is None or not getattr(self.editor, "connected_ok", False) or self.protocol < FX_PROTOCOL:
            QMessageBox.information(self, tr("Send to the pedal"),
                                    tr("Connect the pedal first (Effects page; it needs the newest OpenGP100 firmware)."))
            return
        if cost > self.limit():
            self._say(tr("This effect needs more DSP than the pedal has: remove a block."), bad=True)
            return
        d = SendDialog(self, blob, name, self.slots, slot)
        self.send_dialog = d
        d.pick_usage.connect(self.editor._usageFx.emit)
        d.send_btn.clicked.connect(lambda: self._do_send(d))
        self.editor._loadFx.emit()
        d.exec()
        self.send_dialog = None

    def _do_send(self, d):
        d.set_sending(True)
        self.editor._writeFx.emit(d.slot(), d.blob)

    def _written(self, slot):
        if self.send_dialog is not None:
            self.send_dialog.accept()
        if self.emptying == slot:
            self.emptying = None
            self._say(tr("Slot {slot} is empty.", slot=slot + 1))
            return
        self._say(tr("Sent to slot {slot} on the pedal. Find it in the User group.", slot=slot + 1))

    def empty_slot(self, slot):
        used = self.library.usage.get(slot)
        text = tr("Take “{name}” off the pedal? Slot {slot} is empty then.", name=self.slots[slot].get("name", "?"), slot=slot + 1)
        if used:
            text += "\n\n" + tr("Used by presets {list}", list=", ".join(str(p + 1) for p in used)) + ". " + tr("They play without it.")
        if QMessageBox.question(self, tr("On the pedal"), text) == QMessageBox.Yes and getattr(self.editor, "connected_ok", False):
            self.emptying = slot
            self.editor._deleteFx.emit(slot)

    def _send_failed(self, text):
        self.emptying = None
        if self.send_dialog is not None:
            self.send_dialog.set_sending(False, text)

    def hideEvent(self, e):
        if self.editor is not None:
            self.editor.want_connection(self, False)
        self._stop_player()
        if self.dirty:                                           # also when the app closes before the timer
            self._save_draft()
        super().hideEvent(e)
