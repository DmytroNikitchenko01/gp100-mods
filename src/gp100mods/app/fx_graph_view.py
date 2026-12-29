"""The effect builder's node editor: blocks, cables, ports (Qt graphics view). Edits go through gp100mods.fxbuilder.graph.Graph.

Every parameter is a row inside the block (drag, -/+, double-click to type, drop-down for choices; right-click: pedal knob, reset).
The mouse wheel never changes a value: on the canvas it only zooms.
Game feel (all of it off with `calm`): cables snap in with a small burst; signal dots flow along cables (faster and brighter with the audio
level); LFO blocks draw their wave live; gain blocks pulse with the level."""
from __future__ import annotations

import math
import random
import re
import time

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPainterPath, QPainterPathStroker, QPen
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGraphicsItem, QGraphicsObject, QGraphicsPathItem,
                               QGraphicsScene, QGraphicsView, QLineEdit, QMenu)

from gp100mods.fxbuilder.compile import reachable, shown
from gp100mods.fxbuilder.graph import IN, OUT, TITLE, Graph, GraphError
from gp100mods.i18n import tr

from . import fx_texts, theme, tips
from .fx_curve import has_curve, paint_curve, points_of

C = theme.C
NODE_W, HEADER, ROW, PARAM_ROW = 190.0, 28.0, 22.0, 22.0
CURVE_H = 72.0                                 # the picture of a drawn curve inside its block
BTN_W = 18.0                                   # the - and + at the ends of a value row
KNOB_COLORS = ["#4fc3f7", "#f06292", "#aed581", "#ffd54f", "#ba68c8", "#ff8a65", "#4db6ac", "#90a4ae"]
KNOB_TEXT = "#14161c"
PORT_R = 6.5
PILL_W, PILL_H = 74.0, 40.0
AUDIO_COLOR = "#ff8c42"
BLOCK_MIME = "application/x-gp100-block"       # a block dragged from the panel onto the canvas
READABLE = 0.6                                 # opening an effect never zooms out further than this (the Fit button does)
LEVEL, DRIVE, TONE, TIME, CONTROL = 0, 1, 2, 6, 7                # what a block is for, in the theme's effect group colours
CATEGORY = {"split": LEVEL, "mix": LEVEL, "vca": LEVEL, "pan": LEVEL, "lfo": CONTROL, "env": CONTROL, "filter": TONE, "shaper": DRIVE, "delay": TIME,
            "allpass": TONE, "diffuse": TIME, "osc": CONTROL, "ring": DRIVE, "sh": CONTROL, "step": CONTROL, "slew": CONTROL, "math": CONTROL,
            "comp": LEVEL, "gate": LEVEL, "crush": DRIVE, "multitap": TIME, "tank": TIME, "curve": CONTROL, "pitch": TONE, "stutter": TIME}


def title(type_name: str) -> str:
    """What a block is called on the screen."""
    return tr(TITLE.get(type_name, type_name))


def block_color(type_name: str) -> QColor:
    return QColor(theme.family_color(CATEGORY.get(type_name, -1)))


def ink(alpha: int) -> QColor:
    """A faint line or dot that shows on a dark and on a light background."""
    c = QColor(C["text"])
    c.setAlpha(alpha)
    return c


def port_color(kind: str) -> QColor:
    return QColor(AUDIO_COLOR if kind == "audio" else theme.family_color(CONTROL))


def knob_color(i: int) -> QColor:
    return QColor(KNOB_COLORS[i % len(KNOB_COLORS)])


def choices(p: dict):
    """[(value, label)] for a parameter whose unit reads '0 sine, 1 triangle', else None."""
    found = re.findall(r"(\d+) ([^,]+?)(?:,|$)", p.get("unit", "")) if re.match(r"^\d+ \S", p.get("unit", "")) else []
    return [(int(v), name.strip()) for v, name in found] or None


def is_int(p: dict) -> bool:
    """Choices and counts (fixed parameters with whole-number limits) move in whole steps."""
    return choices(p) is not None or (bool(p.get("fixed")) and float(p["min"]).is_integer() and float(p["max"]).is_integer())


def is_log(p: dict) -> bool:
    return p["min"] > 0 and p["max"] / p["min"] >= 50


def to_frac(p: dict, v: float) -> float:
    lo, hi = float(p["min"]), float(p["max"])
    if is_log(p):
        return max(0.0, min(1.0, math.log(max(v, lo) / lo) / math.log(hi / lo)))
    return max(0.0, min(1.0, (v - lo) / (hi - lo))) if hi > lo else 0.0


def from_frac(p: dict, f: float) -> float:
    lo, hi = float(p["min"]), float(p["max"])
    f = max(0.0, min(1.0, f))
    v = lo * (hi / lo) ** f if is_log(p) else lo + f * (hi - lo)
    if is_int(p):
        return float(round(v))
    return float(f"{v:.3g}") if abs(v) < 100 else float(round(v))


def knob_to_param(m: dict, c: dict, k: float) -> float:
    """The parameter value a pedal knob at position k gives (the same curves the pedal uses)."""
    if m["curve"] == "steps":                               # a switch: k is the option's number
        return m["values"][min(len(m["values"]) - 1, max(0, int(k + 0.5)))]
    if m["curve"] == "direct":
        return k
    span = c["max"] - c["min"]
    t = max(0.0, min(1.0, (k - c["min"]) / span)) if span else 0.0
    if m["curve"] == "exp" and m["min"] > 0 and m["max"] > 0:
        return m["min"] * (m["max"] / m["min"]) ** t
    return m["min"] + t * (m["max"] - m["min"])


def param_to_knob(m: dict, c: dict, v: float) -> float:
    if m["curve"] == "direct":
        k = v
    else:
        lo, hi = m["min"], m["max"]
        if m["curve"] == "exp" and lo > 0 and hi > 0 and v > 0:
            t = math.log(v / lo) / math.log(hi / lo) if hi != lo else 0.0
        else:
            t = (v - lo) / (hi - lo) if hi != lo else 0.0
        k = c["min"] + max(0.0, min(1.0, t)) * (c["max"] - c["min"])
    return max(c["min"], min(c["max"], k))


def fmt(v: float) -> str:
    return f"{v:.0f}" if abs(v - round(v)) < 1e-6 or abs(v) >= 100 else f"{v:.2f}".rstrip("0").rstrip(".")


class NodeItem(QGraphicsObject):
    moved = Signal()

    def __init__(self, scene_, nid):
        super().__init__()
        self.sc, self.nid = scene_, nid
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemSendsGeometryChanges)
        self.setZValue(2)
        self._checkpointed = False
        self._rowdrag = None
        self.pulse = 0.0
        self.setAcceptHoverEvents(True)
        self.sync()

    @property
    def g(self) -> Graph:
        return self.sc.graph

    @property
    def is_pill(self):
        return self.nid in (IN, OUT)

    def _params(self):
        if self.is_pill:
            return []
        return self.g.spec(self.nid)["params"]

    def size(self):
        if self.is_pill:
            return PILL_W, PILL_H
        return NODE_W, self._rows_top() + len(self._shown()) * PARAM_ROW + 8

    def curve_rect(self) -> QRectF | None:
        """Where the drawn curve sits (also on a folded block: it says most about it); None for a block without one."""
        if self.is_pill or not has_curve(self.g.node(self.nid)):
            return None
        return QRectF(8, self._ports_bottom(), NODE_W - 16, CURVE_H)

    def _shown(self):
        return [] if self.nid in self.sc.collapsed else self._params()

    def _ports_bottom(self) -> float:
        ports = max(len(self.g.in_ports(self.nid)), len(self.g.out_ports(self.nid)), 1)
        return HEADER + 10 + ports * ROW + 6

    def _rows_top(self) -> float:
        return self._ports_bottom() + (CURVE_H + 8 if self.curve_rect() is not None else 0)

    def row_rect(self, k: int) -> QRectF:
        return QRectF(6, self._rows_top() + k * PARAM_ROW, NODE_W - 12, PARAM_ROW - 3)

    def row_at(self, pos: QPointF):
        """(param, part) under pos, part = "minus" | "bar" | "plus"; None when not on a row."""
        for k, prm in enumerate(self._shown()):
            r = self.row_rect(k)
            if r.contains(pos):
                if pos.x() < r.left() + BTN_W:
                    return prm, "minus"
                if pos.x() > r.right() - BTN_W:
                    return prm, "plus"
                return prm, "bar"
        return None

    def bar_rect(self, k: int) -> QRectF:
        r = self.row_rect(k)
        return QRectF(r.left() + BTN_W + 2, r.top(), r.width() - 2 * BTN_W - 4, r.height())

    def sync(self):
        self.prepareGeometryChange()
        x, y = self.g.pos[self.nid] if self.is_pill else (self.g.node(self.nid)["x"], self.g.node(self.nid)["y"])
        self.setPos(x, y)
        self.update()

    def boundingRect(self):
        w, h = self.size()
        return QRectF(-PORT_R - 3, -4, w + 2 * PORT_R + 6, h + 8)

    def port_pos(self, side: str, index: int) -> QPointF:
        w, h = self.size()
        if self.is_pill:
            return QPointF(w if side == "out" else 0.0, h / 2)
        slots = [i for i, _ in (self.g.out_ports(self.nid) if side == "out" else self.g.in_ports(self.nid))]
        return QPointF(w if side == "out" else 0.0, HEADER + 10 + ROW / 2 + slots.index(index) * ROW)

    def ports(self):
        """[(side, index, kind)]"""
        out = [("in", i, p["kind"]) for i, p in self.g.in_ports(self.nid)] + [("out", i, p["kind"]) for i, p in self.g.out_ports(self.nid)]
        return out

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.scene() is not None:
            if not self._checkpointed and self.sc.dragging_node:
                self._checkpointed = True
                self.g.checkpoint()
        if change == QGraphicsItem.ItemPositionHasChanged and self.scene() is not None:
            p = self.pos()
            self.g.move_node(self.nid, p.x(), p.y())
            self.sc.update_cables()
            self.sc.graph_moved.emit()
        return super().itemChange(change, value)

    def mousePressEvent(self, e):
        self._rowdrag = None
        if not self.is_pill:
            pos = e.pos()
            if self._params() and QRectF(self.size()[0] - 30, 0, 30, HEADER).contains(pos) and e.button() == Qt.LeftButton:
                self.sc.toggle_collapsed(self.nid)
                e.accept()
                return
            box = self.curve_rect()
            if box is not None and box.contains(pos) and e.button() == Qt.LeftButton:
                sc, nid = self.sc, self.nid
                QTimer.singleShot(0, sc, lambda: sc.draw_requested.emit(nid))
                e.accept()
                return
            hit = self.row_at(pos)
            if hit:
                prm, part = hit
                if e.button() == Qt.RightButton:
                    # later, not inside this event: the menu's choices can rebuild the scene (and delete this item)
                    sc, nid, pos = self.sc, self.nid, e.screenPos()
                    QTimer.singleShot(0, sc, lambda: sc.row_menu(nid, prm, pos))
                elif e.button() == Qt.LeftButton:
                    self._rowdrag = (prm, part)
                    self.sc.press_row(self.nid, prm, part, e.screenPos())
                e.accept()
                return
            if e.button() == Qt.RightButton:
                sc, nid, pos = self.sc, self.nid, e.screenPos()
                QTimer.singleShot(0, sc, lambda: sc.node_menu(nid, pos))
                e.accept()
                return
        self._checkpointed = False
        self.sc.dragging_node = True
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._rowdrag:
            prm, part = self._rowdrag
            if part == "bar" and choices(prm) is None:
                k = self._shown().index(prm)
                bar = self.bar_rect(k)
                self.sc.set_value(self.nid, prm, from_frac(prm, (e.pos().x() - bar.left()) / bar.width()), drag=True)
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseDoubleClickEvent(self, e):
        hit = None if self.is_pill else self.row_at(e.pos())
        if hit and hit[1] == "bar" and e.button() == Qt.LeftButton:
            self.sc.edit_value(self.nid, hit[0], self.mapRectToScene(self.bar_rect(self._shown().index(hit[0]))))
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def mouseReleaseEvent(self, e):
        if self._rowdrag:
            self._rowdrag = None
            self.sc.end_drag()
            e.accept()
            return
        self.sc.dragging_node = False
        super().mouseReleaseEvent(e)

    def hoverMoveEvent(self, e):
        hit = None if self.is_pill else self.row_at(e.pos())
        if hit:
            prm = hit[0]
            m = self.g.map_of(self.nid, prm["name"])
            lines = [tr(prm["name"]) + (f" ({tr(prm['unit'])})" if prm["unit"] and not choices(prm) else "")]
            if about := fx_texts.value(self.g.node(self.nid)["type"], prm["name"]):
                lines.append(about)
            if m and m["curve"] == "steps":
                c = self.g.controls[m["control"]]
                lines.append(tr("Switch {name}: each option has its own value. Drag to set it for “{option}”.", name=c["name"],
                                option=c["options"][int(self.sc.knob_position(m["control"]) + 0.5)]))
            elif m and m["curve"] != "direct" and m["control"] < len(self.g.controls):
                lines.append(tr("Knob {name}: {low} to {high}. Drag to move the knob; right-click for its range.",
                                name=self.g.controls[m["control"]]["name"], low=fmt(m["min"]), high=fmt(m["max"])))
            lines.append(tr("Right-click: pedal knob, reset.") if not prm.get("fixed") else
                         tr("Only a switch can set this one. Right-click: switch, reset.") if reachable(prm, True) else
                         tr("Cannot be put on a pedal knob."))
            self.setToolTip("\n".join(lines))
        elif (box := self.curve_rect()) is not None and box.contains(e.pos()):
            self.setToolTip(tr("Click to draw"))
        else:
            self.setToolTip(fx_texts.block_tip(self.g.node(self.nid)["type"]) if not self.is_pill else
                            tr("Your guitar comes in here.") if self.nid == IN else tr("What arrives here is what you hear."))
        super().hoverMoveEvent(e)

    def paint(self, p: QPainter, option, widget=None):
        w, h = self.size()
        p.setRenderHint(QPainter.Antialiasing)
        sel = self.isSelected()
        if self.is_pill:
            body = QRectF(0, 0, w, h)
            p.setPen(QPen(QColor(C["accent"] if sel else C["border"]), 1.5))
            p.setBrush(QColor(C["raised"]))
            p.drawRoundedRect(body, 20, 20)
            p.setPen(QColor(C["text"]))
            f = QFont(p.font()); f.setBold(True); f.setPixelSize(13); p.setFont(f)
            p.drawText(body, Qt.AlignCenter, tr("In") if self.nid == IN else tr("Out"))
        else:
            node = self.g.node(self.nid)
            color = block_color(node["type"])
            body = QRectF(0, 0, w, h)
            if self.sc.glow and self.pulse > 0.02 and node["type"] in ("vca", "mix", "pan"):
                glow = QColor(color); glow.setAlphaF(min(0.55, self.pulse * 0.6))
                p.setPen(Qt.NoPen); p.setBrush(glow)
                p.drawRoundedRect(body.adjusted(-4, -4, 4, 4), 14, 14)
            p.setPen(QPen(QColor(C["accent"]) if sel else QColor(C["border"]), 1.6 if sel else 1.0))
            p.setBrush(QColor(C["card"]))
            p.drawRoundedRect(body, 10, 10)
            head = QPainterPath(); head.addRoundedRect(QRectF(0, 0, w, HEADER), 10, 10)
            square = QPainterPath(); square.addRect(QRectF(0, HEADER - 10, w, 10))
            p.setClipPath(head.united(square)); p.fillRect(QRectF(0, 0, w, HEADER), color); p.setClipping(False)
            p.setPen(QColor(C["on_accent"]))
            f = QFont(p.font()); f.setBold(True); f.setPixelSize(12); p.setFont(f)
            p.drawText(QRectF(10, 0, w - 38, HEADER), Qt.AlignVCenter | Qt.AlignLeft, title(node["type"]))
            if self._params():
                p.drawText(QRectF(w - 28, 0, 20, HEADER), Qt.AlignCenter, "▸" if self.nid in self.sc.collapsed else "▾")
            f.setBold(False); f.setPixelSize(11); p.setFont(f)
            y = HEADER + 10
            for i, port in self.g.in_ports(self.nid):
                self._label(p, 12, y + self._row(self.g.in_ports(self.nid), i) * ROW, port, False)
            for i, port in self.g.out_ports(self.nid):
                self._label(p, w - 12, y + self._row(self.g.out_ports(self.nid), i) * ROW, port, True)
            ports = max(len(self.g.in_ports(self.nid)), len(self.g.out_ports(self.nid)), 1)
            y = HEADER + 10 + ports * ROW + 6
            if node["type"] == "lfo" and self.sc.motion:
                self._wave(p, QRectF(w - 121, HEADER + 14, 53, ports * ROW - 10), node["params"])
            if (box := self.curve_rect()) is not None:
                self._curve(p, box, node, color)
            for k, prm in enumerate(self._shown()):
                self._paint_row(p, k, prm, node)
        for side, index, kind in self.ports():
            self._port(p, side, index, kind)

    def row_info(self, prm) -> dict:
        """What a value row shows: {"name", "value", "text" (right side), "knob" (name of the pedal knob or None), "choice": bool}."""
        v = self.g.node(self.nid)["params"][prm["name"]]
        m = self.g.map_of(self.nid, prm["name"])
        ch = choices(prm)
        knob = self.g.controls[m["control"]]["name"] if m is not None and m["control"] < len(self.g.controls) else None
        if knob is not None:
            v = knob_to_param(m, self.g.controls[m["control"]], self.sc.knob_position(m["control"]))     # where the knob sits now
            named = next((tr(n) for val, n in ch or () if val == int(round(v))), None) if m["curve"] == "steps" else None
            text = f"{knob} {named or fmt(v)}"
        elif ch is not None:
            text = next((tr(n) for val, n in ch if val == int(round(v))), fmt(v)) + " ▾"
        else:
            text = fmt(v)
        return {"name": tr(prm["name"]), "value": v, "text": text, "knob": knob, "choice": ch is not None}

    def _paint_row(self, p, k, prm, node):
        r = self.row_rect(k)
        bar = self.bar_rect(k)
        info = self.row_info(prm)
        m = self.g.map_of(self.nid, prm["name"])
        v = info["value"]
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["raised"]))
        p.drawRoundedRect(bar, 5, 5)
        if m is None and not info["choice"]:                          # the fill: where the value sits in its range
            fill = block_color(node["type"])
            fill.setAlphaF(0.30)
            p.setBrush(fill)
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), bar.width() * to_frac(prm, v), bar.height()), 5, 5)
        for rect, txt in ((QRectF(r.left(), r.top(), BTN_W, r.height()), "−"), (QRectF(r.right() - BTN_W, r.top(), BTN_W, r.height()), "+")):
            p.setPen(QColor(C["muted"]))
            p.drawText(rect, Qt.AlignCenter, txt)
        inner = bar.adjusted(6, 0, -6, 0)
        if info["knob"] is not None:
            chip = QRectF(bar.left() + 2, bar.top() + 2, bar.width() - 4, bar.height() - 4)
            p.setPen(Qt.NoPen)
            fill = knob_color(m["control"])                     # a pale and a full part, both solid: dark text reads on them in every theme
            p.setBrush(QColor.fromRgbF(*((c + 1.2) / 2.2 for c in fill.getRgbF()[:3])))
            p.drawRoundedRect(chip, 4, 4)
            p.setBrush(fill)
            p.drawRoundedRect(QRectF(chip.left(), chip.top(), chip.width() * max(0.0, min(1.0, (v - m["min"]) / (m["max"] - m["min"]) if m["curve"] != "direct" and m["max"] != m["min"] else to_frac(prm, v))), chip.height()), 4, 4)
            self._name_and_value(p, chip.adjusted(6, 0, -6, 0), info, KNOB_TEXT, KNOB_TEXT)
            return
        self._name_and_value(p, inner, info, C["muted"], C["text"])

    @staticmethod
    def _name_and_value(p, r: QRectF, info, name_color, value_color):
        """The value is always whole; a name that would run into it is cut."""
        room = r.width() - p.fontMetrics().horizontalAdvance(info["text"]) - 6
        p.setPen(QColor(name_color))
        p.drawText(r, Qt.AlignVCenter | Qt.AlignLeft, p.fontMetrics().elidedText(info["name"], Qt.ElideRight, int(room)))
        p.setPen(QColor(value_color))
        p.drawText(r, Qt.AlignVCenter | Qt.AlignRight, info["text"])

    @staticmethod
    def _row(ports, index):
        return [i for i, _ in ports].index(index)

    def _label(self, p, x, y, port, right):
        p.setPen(QColor(C["muted"]))
        name = tr(port.get("name") or ("in" if not right else "out"))
        if right:
            p.drawText(QRectF(x - 80, y, 80, ROW), Qt.AlignVCenter | Qt.AlignRight, name)
        else:
            p.drawText(QRectF(x, y, 80, ROW), Qt.AlignVCenter | Qt.AlignLeft, name)

    def _wave(self, p, r: QRectF, params):
        rate, depth, shape = params.get("rate", 1.0), params.get("depth", 1.0), int(round(params.get("wave", 0)))
        phase = (time.monotonic() * min(rate, 3.0)) % 1.0 if self.sc.motion else 0.0
        path = QPainterPath()
        for k in range(0, 41):
            t = k / 40.0
            ph = (t * 2 + phase) % 1.0
            v = math.sin(2 * math.pi * ph) if shape == 0 else (4 * abs(ph - 0.5) - 1 if shape == 1 else (1.0 if ph < 0.5 else -1.0))
            v = 0.5 + 0.5 * v * max(0.1, min(1.0, depth))
            pt = QPointF(r.left() + t * r.width(), r.bottom() - v * r.height())
            path.moveTo(pt) if k == 0 else path.lineTo(pt)
        p.setPen(QPen(port_color("control"), 1.6))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def _curve(self, p, box: QRectF, node, color):
        p.setPen(QPen(QColor(C["border"]), 1))
        p.setBrush(QColor(C["input"]))
        p.drawRoundedRect(box, 6, 6)
        r = box.adjusted(6, 7, -6, -7)
        if node["type"] == "shaper":
            p.setPen(QPen(ink(26), 1))
            p.drawLine(QPointF(r.center().x(), box.top() + 1), QPointF(r.center().x(), box.bottom() - 1))
            p.drawLine(QPointF(box.left() + 1, r.center().y()), QPointF(box.right() - 1, r.center().y()))
        paint_curve(p, r, points_of(node), color, node["type"] == "shaper")

    def _port(self, p, side, index, kind):
        pos = self.port_pos(side, index)
        state = self.sc.port_state(self.nid, side, index)
        col = port_color(kind)
        if state == "no":
            col = QColor(C["off"])
        r = PORT_R + (2.5 if state == "yes" else 0)
        if state == "yes":
            halo = QColor(C["ok"]); halo.setAlphaF(0.35 + 0.25 * math.sin(time.monotonic() * 8) if self.sc.motion else 0.5)
            p.setPen(Qt.NoPen); p.setBrush(halo); p.drawEllipse(pos, r + 4, r + 4)
        connected = self.sc.port_connected(self.nid, side, index)
        p.setPen(QPen(QColor(C["bg"]), 1.5))
        p.setBrush(col if connected or state == "yes" else QColor(C["bg"]))
        if not connected and state != "yes":
            p.setPen(QPen(col, 2))
        p.drawEllipse(pos, r, r)


class CableItem(QGraphicsPathItem):
    def __init__(self, scene_, cable):
        super().__init__()
        self.sc, self.cable = scene_, cable
        self.setZValue(1)
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.phase = random.random()
        self.kind = "audio"
        self.update_path()

    def endpoints(self):
        a = self.sc.node_item(self.cable["src"]).port_pos("out", self.cable["sp"])
        b = self.sc.node_item(self.cable["dst"]).port_pos("in", self.cable["dp"])
        return self.sc.node_item(self.cable["src"]).mapToScene(a), self.sc.node_item(self.cable["dst"]).mapToScene(b)

    def update_path(self):
        a, b = self.endpoints()
        self.setPath(cable_path(a, b))
        src = self.sc.node_item(self.cable["src"])
        self.kind = dict(src.g.out_ports(self.cable["src"]))[self.cable["sp"]]["kind"]

    def shape(self):
        s = QPainterPathStroker(); s.setWidth(14)
        return s.createStroke(self.path())

    def paint(self, p: QPainter, option, widget=None):
        p.setRenderHint(QPainter.Antialiasing)
        col = port_color(self.kind)
        sel = self.isSelected()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(ink(70) if sel else QColor(0, 0, 0, 90), 6.5 if sel else 5.5, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(self.path())
        p.setPen(QPen(col, 2.6 if self.kind == "audio" else 1.8, Qt.SolidLine if self.kind == "audio" else Qt.DashLine, Qt.RoundCap))
        p.drawPath(self.path())
        n = max(2, int(self.path().length() / 46))
        level = self.sc.level
        speed = 0.18 + 0.9 * level if self.sc.motion else 0.0
        t0 = (time.monotonic() * speed + self.phase) if self.sc.motion else self.phase
        bright = 0.35 + 0.65 * level if self.sc.motion else 0.6
        for k in range(n):
            f = (t0 + k / n) % 1.0
            pt = self.path().pointAtPercent(f)
            c = QColor(col); c.setAlphaF(min(1.0, bright))
            p.setPen(Qt.NoPen); p.setBrush(QColor(255, 255, 255, int(220 * bright)))
            p.drawEllipse(pt, 2.6 + 1.6 * level, 2.6 + 1.6 * level)
            p.setBrush(c)
            p.drawEllipse(pt, 1.8, 1.8)


def cable_path(a: QPointF, b: QPointF) -> QPainterPath:
    """Horizontal tangents at both ends, no sag: the same shape at rest and while a cable is dragged."""
    dx = max(50.0, abs(b.x() - a.x()) * 0.5)
    path = QPainterPath(a)
    path.cubicTo(QPointF(a.x() + dx, a.y()), QPointF(b.x() - dx, b.y()), b)
    return path


class RangeDialog(QDialog):
    """What a pedal knob does to one parameter: knob at 0 gives the first value, knob at max the second."""

    def __init__(self, name, lo, hi, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Range of {name}", name=name))
        lay = QFormLayout(self)
        self.lo, self.hi = QDoubleSpinBox(), QDoubleSpinBox()
        for box, v in ((self.lo, lo), (self.hi, hi)):
            box.setDecimals(3)
            box.setRange(-99999, 99999)
            box.setValue(v)
        lay.addRow(tr("Knob at its lowest"), self.lo)
        lay.addRow(tr("Knob at its highest"), self.hi)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addRow(bb)

    def values(self):
        return self.lo.value(), self.hi.value()


class GraphScene(QGraphicsScene):
    graph_changed = Signal()           # the model changed (page: recompile, update cost)
    graph_moved = Signal()
    selected = Signal(object)          # node id or None
    refused = Signal(str)              # why an edit did not happen
    knob_set = Signal(int, float)      # a row on a pedal knob moved the knob: (knob index, new position)
    knobs_changed = Signal()           # a pedal knob was added or (re)assigned from a row: the side list must be rebuilt
    paste_requested = Signal()         # Ctrl+V on the canvas
    edit_requested = Signal(object, str, QRectF)    # (node id, param name, the row's bar in scene coordinates): type a value
    draw_requested = Signal(object)    # node id: open the window that draws its curve
    quick_add = Signal(QPointF, object)    # (where, the port a cable came from or None): pick a block to add there

    def __init__(self, graph: Graph):
        super().__init__()
        self.graph = graph
        self.calm = False
        self.level = 0.0
        self.glow = True
        self.dragging_node = False
        self.collapsed = set()
        self.knob_values = {}                    # set by the page: the knob positions while auditioning
        self._value_drag = False
        self.nodes, self.cables = {}, []
        self.drag = None                # {"fixed": (nid, side, idx), "pos": QPointF, "picked": cable or None}
        self.preview = None
        self.particles = []
        self._last = time.monotonic()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(33)
        self.selectionChanged.connect(self._sel)
        self.setSceneRect(-1500, -1000, 4000, 2600)
        self.rebuild()

    @property
    def motion(self) -> bool:
        return not self.calm

    # ---- items
    def node_item(self, nid) -> NodeItem:
        return self.nodes[nid]

    def rebuild(self):
        keep = self._selected_node()
        self.clear()
        self.nodes, self.cables, self.preview = {}, [], None
        for nid in [IN, OUT] + [n["id"] for n in self.graph.nodes]:
            it = NodeItem(self, nid)
            self.nodes[nid] = it
            self.addItem(it)
        for c in self.graph.cables:
            it = CableItem(self, c)
            self.cables.append(it)
            self.addItem(it)
        if keep in self.nodes:
            self.nodes[keep].setSelected(True)
        for it in self.nodes.values():
            it.sync()
        self.update_cables()
        self.fit_scene_rect(reset=True)

    def overlapping(self) -> bool:
        rects = [QRectF(it.pos().x(), it.pos().y(), *it.size()) for it in self.nodes.values()]
        return any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])

    def auto_layout(self):
        """Left to right by how many blocks sit before a block; each column is stacked with a gap. Used when blocks overlap
        (an effect drawn for smaller blocks, or one written by a chatbot)."""
        depth = {IN: 0}
        for _ in range(len(self.graph.nodes) + 2):
            for c in self.graph.cables:
                if c["dst"] != OUT:
                    depth[c["dst"]] = max(depth.get(c["dst"], 1), depth.get(c["src"], 0) + 1)
        for n in self.graph.nodes:
            depth.setdefault(n["id"], 1)
        right = max(depth.values())
        depth[OUT] = right + 1
        cols = {}
        for nid in [IN] + [n["id"] for n in self.graph.nodes] + [OUT]:
            cols.setdefault(depth[nid], []).append(nid)
        per_row = 6                                       # a long chain wraps into rows, so it stays readable and fits the window
        top = 0.0
        for first in range(0, max(cols) + 1, per_row):
            heights = {}
            for d in range(first, min(first + per_row, max(cols) + 1)):
                ids = cols.get(d, [])
                heights[d] = sum(self.nodes[i].size()[1] for i in ids) + 28 * max(0, len(ids) - 1)
            row_h = max(heights.values(), default=0.0)
            for d, ids in cols.items():
                if not first <= d < first + per_row:
                    continue
                y = top + (row_h - heights[d]) / 2
                for i in ids:
                    self.graph.move_node(i, (d - first) * (NODE_W + 70), y)
                    y += self.nodes[i].size()[1] + 28
            top += row_h + 80
        for it in self.nodes.values():
            it.sync()
        self.update_cables()

    def update_cables(self):
        for c in self.cables:
            c.update_path()
        self.fit_scene_rect()

    def fit_scene_rect(self, reset: bool = False):
        """The scene is always larger than its blocks, so every block can be reached and dropped on, however big the effect is.
        It only grows while you work (a block pulled near the edge makes room) and starts over when the effect is rebuilt."""
        base = QRectF(-1500, -1000, 4000, 2600)
        need = self.itemsBoundingRect().adjusted(-900, -700, 900, 700)
        self.setSceneRect(base.united(need) if reset else self.sceneRect().united(base).united(need))

    def _selected_node(self):
        for nid, it in self.nodes.items():
            if it.isSelected():
                return nid
        return None

    def _sel(self):
        try:
            self.selected.emit(self._selected_node())
        except RuntimeError:
            pass

    # ---- value rows
    def map_of(self, nid, prm):
        return self.graph.map_of(nid, prm["name"])

    def knob_position(self, index) -> float:
        c = self.graph.controls[index]
        return self.knob_values.get(c["name"], c["default"])

    def value_of(self, nid, prm) -> float:
        m = self.map_of(nid, prm)
        if m is not None and m["control"] < len(self.graph.controls):
            return knob_to_param(m, self.graph.controls[m["control"]], self.knob_position(m["control"]))
        return self.graph.node(nid)["params"][prm["name"]]

    def toggle_collapsed(self, nid):
        self.collapsed.symmetric_difference_update({nid})
        self.nodes[nid].prepareGeometryChange()
        self.nodes[nid].update()
        self.update_cables()
        self.update()

    def set_value(self, nid, prm, v, drag=False):
        """Set a parameter by hand. A whole drag is one undo step."""
        m = self.map_of(nid, prm)
        if m is not None and m["curve"] == "steps":                           # a row on a switch sets what the picked option gives
            if not drag or not self._value_drag:
                self.graph.checkpoint()
            self._value_drag = drag
            self.graph.set_option_value(nid, prm["name"], int(self.knob_position(m["control"]) + 0.5), v, checkpoint=False)
            self.nodes[nid].update()
            self.graph_changed.emit()
            if not drag:
                self.knobs_changed.emit()
            return
        if m is not None and m["control"] < len(self.graph.controls):          # a row on a pedal knob moves the knob
            c = self.graph.controls[m["control"]]
            k = param_to_knob(m, c, min(prm["max"], max(prm["min"], float(v))))
            if not drag or not self._value_drag:
                self.graph.checkpoint()
            self._value_drag = drag
            c["default"] = k
            self.knob_values[c["name"]] = k
            self.knob_set.emit(m["control"], k)
            self.nodes[nid].update()
            self.graph_changed.emit()
            if not drag:
                self.knobs_changed.emit()
            return
        try:
            if not drag or not self._value_drag:
                self.graph.checkpoint()
            self._value_drag = drag
            self.graph.set_param(nid, prm["name"], v, checkpoint=False)
        except GraphError as err:
            self.refused.emit(shown(err))
            return
        self._redraw(nid)
        self.graph_changed.emit()

    def _redraw(self, nid):
        """A shaper set to "drawn" grows by its picture."""
        self.nodes[nid].prepareGeometryChange()
        self.nodes[nid].update()

    def set_points(self, nid, points, drag=False):
        """The drawn curve of a block. A whole drag is one undo step."""
        if not drag or not self._value_drag:
            self.graph.checkpoint()
        self._value_drag = drag
        self.graph.set_points(nid, points, checkpoint=False)
        self.nodes[nid].update()
        self.graph_changed.emit()

    def end_drag(self):
        if self._value_drag:
            self.knobs_changed.emit()                      # the side list shows the knob's new default
        self._value_drag = False

    def press_row(self, nid, prm, part, screen_pos):
        ch = choices(prm)
        v = self.value_of(nid, prm)
        if part == "bar" and ch is not None:
            menu = QMenu()
            for val, name in ch:
                act = menu.addAction(tr(name))
                act.setCheckable(True)
                act.setChecked(val == int(round(v)))
                act.setData(val)
            picked = menu.exec(QPoint(int(screen_pos.x()), int(screen_pos.y())))
            if picked is not None:
                self.set_value(nid, prm, float(picked.data()))
        elif part in ("minus", "plus"):
            sign = -1 if part == "minus" else 1
            if ch is not None or is_int(prm):
                new = v + sign
            elif is_log(prm):
                new = v * (prm["max"] / prm["min"]) ** (sign / 50.0)
            else:
                new = v + sign * (prm["max"] - prm["min"]) / 50.0
            new = min(prm["max"], max(prm["min"], new))
            self.set_value(nid, prm, new if is_int(prm) else from_frac(prm, to_frac(prm, new)))

    def edit_value(self, nid, prm, rect):
        m = self.map_of(nid, prm)
        if m is not None and prm.get("fixed") and m["curve"] != "steps":
            return
        self.edit_requested.emit(nid, prm["name"], rect)

    def commit_text(self, nid, name, text):
        prm = next(p for p in self.graph.spec(nid)["params"] if p["name"] == name)
        try:
            v = float(text.strip().replace(",", "."))
        except ValueError:
            self.refused.emit(tr("{typed} is not a number", typed=repr(text)))
            return
        if not math.isfinite(v):
            self.refused.emit(tr("{typed} is not a number", typed=repr(text)))
            return
        self.set_value(nid, prm, float(round(v)) if is_int(prm) else v)

    def put_on_knob(self, nid, prm, which):
        """which: a knob index, -1 = take it off the knob, -2 = a new knob named after the parameter."""
        name = prm["name"]
        try:
            if which == -1:
                self.graph.clear_map(nid, name)
            else:
                if which == -2:
                    which = self.graph.add_control(name.capitalize(), prm["unit"] if len(prm["unit"]) < 6 else "", prm["min"], prm["max"],
                                                   self.value_of(nid, prm))
                self.graph.set_map(which, nid, name, "exp" if is_log(prm) else "linear", prm["min"], prm["max"])
        except GraphError as err:
            self.refused.emit(shown(err))
            return
        self.rebuild()
        self.graph_changed.emit()
        self.knobs_changed.emit()

    def node_menu(self, nid, screen_pos):
        menu = QMenu()
        remove = menu.addAction(tr("Remove this block"))
        if menu.exec(QPoint(int(screen_pos.x()), int(screen_pos.y()))) is remove and nid in self.nodes:
            self.graph.remove_node(nid)
            self.rebuild()
            self.graph_changed.emit()

    def _empty_at(self, pos: QPointF) -> bool:
        return self.port_at(pos) is None and not any(isinstance(it, (NodeItem, CableItem)) for it in self.items(pos))

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and self._empty_at(e.scenePos()):
            self.quick_add.emit(e.scenePos(), None)
            e.accept()
            return
        super().mouseDoubleClickEvent(e)

    def row_menu(self, nid, prm, screen_pos):
        m = self.map_of(nid, prm)
        menu = QMenu()
        acts = {}
        can = [(i, c) for i, c in enumerate(self.graph.controls) if reachable(prm, bool(c.get("options")))]
        if can or not prm.get("fixed"):
            sub = menu.addMenu(tr("Put on pedal knob"))
            for i, c in can:
                a = sub.addAction(c["name"])
                a.setCheckable(True)
                a.setChecked(bool(m and m["control"] == i))
                acts[a] = i
            if not prm.get("fixed"):
                sub.addSeparator()
                acts[sub.addAction(tr("New knob"))] = -2
            if m:
                acts[menu.addAction(tr("Take off the knob"))] = -1
                if m["curve"] not in ("direct", "steps"):
                    acts[menu.addAction(tr("Range on the knob…"))] = "range"
        reset = menu.addAction(tr("Reset to default"))
        picked = menu.exec(QPoint(int(screen_pos.x()), int(screen_pos.y())))
        if picked is None:
            return
        if picked is reset:
            if m:
                self.put_on_knob(nid, prm, -1)
            self.set_value(nid, prm, float(prm["default"]))
        elif acts.get(picked) == "range":
            self.edit_range(nid, prm)
        elif picked in acts:
            self.put_on_knob(nid, prm, acts[picked])

    def edit_range(self, nid, prm):
        m = self.map_of(nid, prm)
        dlg = RangeDialog(tr(prm["name"]), m["min"], m["max"], self.views()[0] if self.views() else None)
        if dlg.exec() == QDialog.Accepted:
            lo, hi = dlg.values()
            if not hi > lo:
                self.refused.emit(tr("the range needs a first value below the second one"))
                return
            try:
                self.graph.set_map(m["control"], nid, prm["name"], m["curve"], lo, hi)
            except GraphError as err:
                self.refused.emit(shown(err))
                return
            self.nodes[nid].update()
            self.graph_changed.emit()

    # ---- ports
    def port_connected(self, nid, side, index) -> bool:
        if side == "out":
            return any(c["src"] == nid and c["sp"] == index for c in self.graph.cables)
        return self.graph.cable_into(nid, index) is not None

    def port_state(self, nid, side, index):
        """While a cable is dragged: "yes" (it can go here), "no" (greyed out), or None."""
        if not self.drag:
            return None
        fn, fs, fi = self.drag["fixed"]
        if (nid, side, index) == (fn, fs, fi):
            return "yes"
        if side == fs:
            return "no"
        src, sp, dst, dp = (fn, fi, nid, index) if fs == "out" else (nid, index, fn, fi)
        ok, _ = self.graph.can_connect(src, sp, dst, dp)
        return "yes" if ok else "no"

    def port_at(self, pos: QPointF):
        for nid, it in self.nodes.items():
            for side, index, kind in it.ports():
                if (it.mapToScene(it.port_pos(side, index)) - pos).manhattanLength() < 15:
                    return nid, side, index
        return None

    # ---- mouse
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            hit = self.port_at(e.scenePos())
            if hit:
                nid, side, index = hit
                picked = None
                if side == "in" and (c := self.graph.cable_into(nid, index)) is not None:
                    picked = c                          # pull the cable out of this input and carry its other end
                    self.drag = {"fixed": (c["src"], "out", c["sp"]), "pos": e.scenePos(), "picked": c}
                    self.graph.disconnect(nid, index)
                    self.rebuild()
                else:
                    self.drag = {"fixed": (nid, side, index), "pos": e.scenePos(), "picked": None}
                self._update_preview()
                self.update()
                e.accept()
                return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self.drag:
            self.drag["pos"] = e.scenePos()
            self._update_preview()
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self.drag:
            d, self.drag = self.drag, None
            hit = self.port_at(e.scenePos())
            fn, fs, fi = d["fixed"]
            done = False
            if hit and hit[1] != fs:
                nid, side, index = hit
                src, sp, dst, dp = (fn, fi, nid, index) if fs == "out" else (nid, index, fn, fi)
                try:
                    self.graph.connect(src, sp, dst, dp)
                    done = True
                except GraphError as err:
                    self.refused.emit(shown(err))
            self._clear_preview()
            self.rebuild()
            # a new cable (not one pulled off an input) let go over empty canvas, well away from where it began
            if not done and d["picked"] is None and self._empty_at(e.scenePos()) and \
                    (e.scenePos() - self.nodes[fn].mapToScene(self.nodes[fn].port_pos(fs, fi))).manhattanLength() > 40:
                self.quick_add.emit(e.scenePos(), (fn, fs, fi))
            if done:
                self.pop(self.nodes[dst].mapToScene(self.nodes[dst].port_pos("in", dp)))
                self.graph_changed.emit()
            elif d["picked"] is not None:
                self.graph_changed.emit()               # the cable that was pulled out stays out
            self.update()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_selected()
            e.accept()
            return
        super().keyPressEvent(e)

    def delete_selected(self):
        for it in list(self.selectedItems()):
            if isinstance(it, NodeItem) and it.nid not in (IN, OUT):
                self.graph.remove_node(it.nid)
                self.rebuild()
                self.graph_changed.emit()
                return
            if isinstance(it, CableItem):
                c = it.cable
                self.graph.disconnect(c["dst"], c["dp"])
                self.rebuild()
                self.graph_changed.emit()
                return

    # ---- the pull-a-cable preview
    def _update_preview(self):
        fn, fs, fi = self.drag["fixed"]
        a = self.nodes[fn].mapToScene(self.nodes[fn].port_pos(fs, fi))
        b = self.drag["pos"]
        a, b = (a, b) if fs == "out" else (b, a)
        path = cable_path(a, b)
        if self.preview is None:
            self.preview = QGraphicsPathItem()
            self.preview.setZValue(5)
            self.addItem(self.preview)
        kind = dict(self.graph.out_ports(fn) if fs == "out" else self.graph.in_ports(fn))[fi]["kind"]
        self.preview.setPen(QPen(port_color(kind), 2.4, Qt.DashLine, Qt.RoundCap))
        self.preview.setPath(path)

    def _clear_preview(self):
        if self.preview is not None:
            self.removeItem(self.preview)
            self.preview = None

    # ---- juice
    def pop(self, at: QPointF):
        if not self.motion:
            return
        for _ in range(14):
            ang = random.random() * 2 * math.pi
            sp = 40 + random.random() * 110
            self.particles.append({"p": QPointF(at), "v": QPointF(math.cos(ang) * sp, math.sin(ang) * sp), "life": 0.5 + random.random() * 0.25,
                                   "age": 0.0, "c": random.choice([AUDIO_COLOR, "#ffd0a8", "#ffffff"])})

    def _tick(self):
        now = time.monotonic()
        dt = min(0.1, now - self._last)
        self._last = now
        if self.calm and not self.drag:
            if self.particles:
                self.particles.clear()
                self.update()
            return
        for it in self.nodes.values():
            tgt = self.level if it.nid not in (IN, OUT) else 0.0
            it.pulse += (tgt - it.pulse) * min(1.0, dt * 12)
        for pt in self.particles:
            pt["age"] += dt
            pt["p"] += pt["v"] * dt
            pt["v"] *= 0.93
        self.particles = [pt for pt in self.particles if pt["age"] < pt["life"]]
        if self.drag:
            self._update_preview()
        self.update()

    def drawForeground(self, p: QPainter, rect):
        p.setRenderHint(QPainter.Antialiasing)
        for pt in self.particles:
            a = 1.0 - pt["age"] / pt["life"]
            c = QColor(pt["c"]); c.setAlphaF(max(0.0, a))
            p.setPen(Qt.NoPen); p.setBrush(c)
            p.drawEllipse(pt["p"], 2.6 * a + 0.6, 2.6 * a + 0.6)

    def drawBackground(self, p: QPainter, rect: QRectF):
        p.fillRect(rect, QColor(C["input"]))
        p.setPen(QPen(ink(14), 2))
        step = 28
        x0, y0 = math.floor(rect.left() / step) * step, math.floor(rect.top() / step) * step
        x = x0
        while x < rect.right():
            y = y0
            while y < rect.bottom():
                p.drawPoint(QPointF(x, y))
                y += step
            x += step


class GraphView(QGraphicsView):
    block_dropped = Signal(str, QPointF)

    def __init__(self, scene_: GraphScene):
        super().__init__(scene_)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setFocusPolicy(Qt.StrongFocus)
        self._panning = False
        self.zoomed = False                      # the person zoomed: do not re-fit when the window changes size
        self._editor = None
        scene_.edit_requested.connect(self._edit)
        self.setAcceptDrops(True)

    def viewportEvent(self, e):
        """Blocks are no widgets, so the app's own tooltips do not see them; Qt's would lie under the mouse, on the block."""
        bubble = QApplication.instance().findChild(tips.Tips)
        if e.type() != QEvent.ToolTip or bubble is None:
            return super().viewportEvent(e)
        self.viewport().installEventFilter(bubble)                 # a press or leaving the canvas hides it (a second time does no harm)
        item = self.itemAt(e.pos())
        if isinstance(item, NodeItem) and item.toolTip():
            hit = None if item.is_pill else item.row_at(item.mapFromScene(self.mapToScene(e.pos())))
            part = item.row_rect(item._shown().index(hit[0])) if hit else QRectF(0, 0, *item.size())
            area = self.mapFromScene(item.mapRectToScene(part)).boundingRect()
            if (bubble.owner is not self.viewport() or bubble.text != item.toolTip()) and item.toolTip() not in bubble.used:
                bubble.hide()
                bubble.owner, bubble.text, bubble.at = self.viewport(), item.toolTip(), e.globalPos()
                bubble.area = QRect(self.viewport().mapToGlobal(area.topLeft()), area.size())
                bubble.wait()
        return True

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasFormat(BLOCK_MIME) else e.ignore()

    def dragMoveEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasFormat(BLOCK_MIME) else e.ignore()

    def dropEvent(self, e):
        if not e.mimeData().hasFormat(BLOCK_MIME):
            e.ignore()
            return
        e.acceptProposedAction()
        self.block_dropped.emit(bytes(e.mimeData().data(BLOCK_MIME)).decode(), self.mapToScene(e.position().toPoint()))

    def _edit(self, nid, name, rect):
        """A small line edit over the row: Enter keeps the number, Esc or clicking away drops it."""
        if self._editor is not None:
            self._editor.deleteLater()
        r = self.mapFromScene(rect).boundingRect()
        ed = QLineEdit(self.viewport())
        ed.setGeometry(r)
        prm = next(p for p in self.scene().graph.spec(nid)["params"] if p["name"] == name)
        ed.setText(fmt(self.scene().value_of(nid, prm)))
        ed.selectAll()
        ed.show()
        ed.setFocus()
        done = []

        def finish(commit):
            if done:
                return
            done.append(1)
            if commit:
                self.scene().commit_text(nid, name, ed.text())
            self._editor = None
            ed.deleteLater()

        ed.returnPressed.connect(lambda: finish(True))
        ed.editingFinished.connect(lambda: finish(False))        # runs after returnPressed, so Enter still commits
        self._editor = ed

    def keyPressEvent(self, e):
        if e.matches(QKeySequence.Paste) and self._editor is None:
            self.scene().paste_requested.emit()
            e.accept()
            return
        if e.key() == Qt.Key_Escape and self._editor is not None:
            self._editor.deleteLater()
            self._editor = None
            return
        super().keyPressEvent(e)

    def wheelEvent(self, e):
        f = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        z = self.transform().m11() * f
        if 0.35 <= z <= 2.2:
            self.scale(f, f)
            self.zoomed = True

    def mousePressEvent(self, e):
        if e.button() == Qt.MiddleButton:
            self._panning, self._last = True, e.position()
            self.setCursor(Qt.ClosedHandCursor)
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._panning:
            d = e.position() - self._last
            self._last = e.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(d.y()))
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._panning and e.button() == Qt.MiddleButton:
            self._panning = False
            self.unsetCursor()
            return
        super().mouseReleaseEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not self.zoomed and self.isVisible():
            self.fit(readable=True)

    def fit(self, readable: bool = False):
        """The whole effect in the window; readable=True stops at READABLE and shows the start of the chain instead."""
        self.zoomed = False
        r = self.scene().itemsBoundingRect().adjusted(-30, -30, 30, 30)
        self.resetTransform()
        self.fitInView(r, Qt.KeepAspectRatio)
        if self.transform().m11() > 1.2:
            self.resetTransform()
            self.scale(1.2, 1.2)
            self.centerOn(r.center())
        elif readable and self.transform().m11() < READABLE:
            self.resetTransform()
            self.scale(READABLE, READABLE)
            w, h = self.viewport().width() / READABLE, self.viewport().height() / READABLE
            self.centerOn(r.left() + min(w, r.width()) / 2, r.center().y() if r.height() <= h else r.top() + h / 2)
