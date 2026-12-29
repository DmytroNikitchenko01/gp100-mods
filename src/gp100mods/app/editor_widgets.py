"""Editor controls: a knob you drag, scroll or type into; switches and lists for the parameters that are not
numbers; a chain tile."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QEvent, QMimeData, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDoubleValidator, QDrag, QFont, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QApplication, QBoxLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QMenu, QPushButton, QScrollArea, QVBoxLayout, QWidget)
from shiboken6 import isValid

from gp100mods.i18n import tr

from .theme import C
from .widgets import NoWheelComboBox

DRAG_PIXELS = 220          # pixels of mouse travel for the whole range
FINE_FACTOR = 5            # Shift = this much finer


def release_focus(widget):
    """Call before hiding `widget`. Hiding the control that has the keyboard focus makes Qt hand the focus to the next one and
    scroll it into view, so a rebuilt chain or knob panel would jump to its far end."""
    focused = QApplication.focusWidget()
    if focused is not None and (focused is widget or widget.isAncestorOf(focused)):
        focused.clearFocus()


def focus_ring(p: QPainter, rect: QRectF, radius: float):
    """The accent border of whatever has the keyboard focus, on widgets that draw themselves."""
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(C["accent"]), 2))
    p.drawRoundedRect(rect, radius, radius)


def _exp_badge(p: QPainter, rect: QRectF):
    """The "EXP" tag on whatever the expression pedal moves."""
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(C["warn"]))
    p.drawRoundedRect(rect, 5, 5)
    f = QFont(p.font()); f.setPixelSize(10); f.setBold(True); p.setFont(f)
    p.setPen(QColor(C["on_accent"]))
    p.drawText(rect, Qt.AlignCenter, "EXP")


class Control(QWidget):
    """One parameter in the panel, whatever it looks like: the value, the right-click menu (reset, expression pedal), the name
    underneath and the EXP badge."""
    valueChanged = Signal(float)          # only for changes made by the user
    expressionToggled = Signal(bool)      # right-click menu: link / unlink the expression pedal

    W, H = 112, 132

    def __init__(self, name: str, minimum: float, maximum: float, step: float, decimals: int, default: float):
        super().__init__()
        self.name, self.min, self.max, self.step, self.decimals, self.default = name, minimum, maximum, step, decimals, default
        self._value = minimum
        self.live = None                  # where the expression pedal holds it now; value() stays what the preset has
        self.exp_state = None             # None = menu entry hidden, False = not linked, True = linked
        self._last_user = 0.0             # time of the last change made by the user
        self.setFixedSize(self.W, self.H)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(name)

    # -- value
    def value(self) -> float:
        return self._value

    def set_value(self, v: float):
        """Show a value from the pedal (no signal)."""
        v = min(self.max, max(self.min, v))
        if v != self._value:
            self._value = v
            self.update()

    def set_live(self, v: float | None):
        if v != self.live:
            self.live = v
            self.update()

    def text(self, value: float | None = None) -> str:
        return f"{self._value if value is None else value:.{self.decimals}f}"

    def busy(self) -> bool:
        """True while the user is moving this control (or just did): values coming back from the pedal then are old echoes and
        must not move it."""
        return getattr(self, "_drag", None) is not None or time.monotonic() - self._last_user < 0.3

    def _user_set(self, v: float):
        v = round((min(self.max, max(self.min, v)) - self.min) / self.step) * self.step + self.min
        v = round(min(self.max, max(self.min, v)), 4)
        if v != self._value:
            self._last_user = time.monotonic()
            self.set_value(v)
            self.valueChanged.emit(v)

    # -- menu
    def _menu(self) -> QMenu:
        menu = QMenu(self)
        menu.addAction(tr("Reset to {value}", value=self.text(self.default)), lambda: self._user_set(self.default))
        return menu

    def contextMenuEvent(self, e):
        menu = self._menu()
        if self.exp_state is not None:
            menu.addSeparator()
            if self.exp_state:
                menu.addAction(tr("Remove expression pedal link"), lambda: self.expressionToggled.emit(False))
            else:
                menu.addAction(tr("Control with expression pedal"), lambda: self.expressionToggled.emit(True))
        menu.exec(e.globalPos())

    # -- drawing
    def _paint_label(self, p: QPainter):
        f = QFont(self.font()); f.setPixelSize(13); p.setFont(f)
        p.setPen(QColor(C["muted"]))
        p.drawText(QRectF(0, 98, self.width(), 22), Qt.AlignCenter, self.name)
        if self.exp_state:
            _exp_badge(p, QRectF(self.width() - 34, 0, 34, 16))


class Knob(Control):
    """Drag up/down (Shift = fine), mouse wheel, arrow keys, double-click to type a number, right-click to reset."""

    W, H = 108, 124

    def __init__(self, name: str, minimum: float, maximum: float, step: float, decimals: int, default: float):
        super().__init__(name, minimum, maximum, step, decimals, default)
        self.accent = C["accent"]          # the editor sets the colour of the effect's group
        self.texts = ()                    # what the pedal shows for min, min + 1 ... instead of the number
        self._drag = None
        self._edit = None
        self.setCursor(Qt.SizeVerCursor)
        self.setToolTip(tr("Drag up/down (Shift = fine)  ·  scroll  ·  double-click to type  ·  right-click to reset"))

    def text(self, value: float | None = None) -> str:
        if not self.texts:
            return super().text(value)
        return self.texts[self._at(value)]

    def _at(self, value: float | None = None) -> int:
        return int(round((self._value if value is None else value) - self.min))

    def _hertz(self) -> list:
        """The knob's texts as numbers: "Off" 0, "80Hz" 80, "4.4kHz" 4400."""
        return [float(t[:-3]) * 1000 if t.endswith("kHz") else float(t[:-2]) if t.endswith("Hz") else 0.0 for t in self.texts]

    # -- mouse / keyboard
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._finish_typing()
            self.setFocus()
            self._drag = (e.position().y(), self._value)
        e.accept()

    def mouseMoveEvent(self, e):
        if self._drag and e.buttons() & Qt.LeftButton:
            y0, v0 = self._drag
            span = (self.max - self.min) / (DRAG_PIXELS * (FINE_FACTOR if e.modifiers() & Qt.ShiftModifier else 1))
            self._user_set(v0 + (y0 - e.position().y()) * span)

    def mouseReleaseEvent(self, e):
        self._drag = None
        self._last_user = time.monotonic()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = None
            self.start_typing()

    def _menu(self) -> QMenu:
        menu = super()._menu()
        menu.addAction(tr("Type a value…"), self.start_typing)
        return menu

    def wheelEvent(self, e):
        notches = e.angleDelta().y() / 120
        self._user_set(self._value + notches * self.step * (10 if e.modifiers() & Qt.ShiftModifier else 1))
        e.accept()

    def keyPressEvent(self, e):
        big = 10 if e.modifiers() & Qt.ShiftModifier else 1
        if e.key() in (Qt.Key_Up, Qt.Key_Right):
            self._user_set(self._value + self.step * big)
        elif e.key() in (Qt.Key_Down, Qt.Key_Left):
            self._user_set(self._value - self.step * big)
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.start_typing()
        else:
            super().keyPressEvent(e)

    def busy(self) -> bool:
        return self._edit is not None or super().busy()

    # -- typing a number
    def start_typing(self):
        if self._edit:
            return
        edit = self._edit = QLineEdit(f"{self._hertz()[self._at()]:g}" if self.texts else Control.text(self), self)      # the number, also where the knob shows words
        v = QDoubleValidator(*((0, 20000, 1) if self.texts else (self.min, self.max, self.decimals)), edit)
        v.setNotation(QDoubleValidator.StandardNotation)
        edit.setValidator(v)
        edit.setAlignment(Qt.AlignCenter)
        edit.setGeometry(self.width() // 2 - 30, 36, 60, 28)
        edit.selectAll()
        edit.editingFinished.connect(lambda: self._finish_typing(refocus=True))
        edit.show()
        edit.setFocus()
        self._watched = [self.window(), *self.window().findChildren(QWidget)]      # never the application: see tips.py
        for w in self._watched:
            w.installEventFilter(self)

    def eventFilter(self, obj, e):
        """While the number box is open: a click anywhere else, losing focus or Escape closes it (editingFinished alone does not
        fire for clicks on empty background, or when the text is not a valid number)."""
        edit = self._edit
        if edit is not None:
            if e.type() == QEvent.MouseButtonPress and obj is not edit and not edit.isAncestorOf(obj):
                self._finish_typing()
            elif e.type() == QEvent.FocusOut and obj is edit:
                self._finish_typing()
            elif e.type() == QEvent.KeyPress and obj is edit and e.key() == Qt.Key_Escape:
                self._finish_typing(apply=False, refocus=True)
                return True
        return False

    def _finish_typing(self, apply: bool = True, refocus: bool = False):
        edit, self._edit = self._edit, None
        if edit is None:
            return
        watched, self._watched = self._watched, []
        for w in watched:
            if isValid(w):
                w.removeEventFilter(self)
        text = edit.text().replace(",", ".")
        edit.hide()
        edit.deleteLater()
        if apply:
            try:
                number = float(text)
                if self.texts:                                   # 80 = 80 Hz: the step that is nearest
                    steps = self._hertz()
                    number = self.min + min(range(len(steps)), key=lambda i: abs(steps[i] - number))
                self._user_set(number)
            except ValueError:
                pass
        if refocus:
            self.setFocus()

    # -- drawing
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        cx, cy, r = self.width() / 2, 50, 44
        accent = QColor(self.accent)
        held = self.live is not None and not self.busy()         # by the expression pedal
        shown = self.live if held else self._value

        def part(value):
            return 0 if self.max == self.min else (value - self.min) / (self.max - self.min)
        frac = part(shown)
        track = QRectF(cx - r + 3, cy - r + 3, 2 * r - 6, 2 * r - 6)
        p.setPen(QPen(QColor(C["track"]), 5, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(track, 225 * 16, -270 * 16)
        if frac > 0:
            p.setPen(QPen(accent, 5, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(track, 225 * 16, int(-270 * frac * 16))
        if held:                                                 # a dot where the preset has it
            angle = math.radians(225 - 270 * part(self._value))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["text"]))
            p.drawEllipse(QPointF(cx + (r - 3) * math.cos(angle), cy - (r - 3) * math.sin(angle)), 3.5, 3.5)
        cap = QRectF(cx - 33, cy - 33, 66, 66)
        shade = QLinearGradient(cap.topLeft(), cap.bottomLeft())
        shade.setColorAt(0, QColor(C["knob_top"]))
        shade.setColorAt(1, QColor(C["knob_bottom"]))
        p.setBrush(shade)
        p.setPen(QPen(accent if self.hasFocus() else QColor(C["knob_edge"]), 1.5))
        p.drawEllipse(cap)
        angle = math.radians(225 - 270 * frac)
        dx, dy = math.cos(angle), -math.sin(angle)
        p.setPen(QPen(QColor(C["text"]), 3, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(cx + 22 * dx, cy + 22 * dy), QPointF(cx + 28 * dx, cy + 28 * dy))
        f = QFont(self.font()); f.setPixelSize(18); f.setBold(True); p.setFont(f)
        p.setPen(QColor(C["text"]))
        if len(self.text(shown)) > 5:                            # 10.9kHz
            f.setPixelSize(14); p.setFont(f)
        p.drawText(cap, Qt.AlignCenter, self.text(shown))
        self._paint_label(p)


class ChoiceControl(Control):
    """A parameter with a few named values: `choices[0]` is the value `minimum`, the next one minimum + 1, and so on."""

    def __init__(self, name: str, choices: tuple, minimum: float, default: float):
        super().__init__(name, minimum, minimum + len(choices) - 1, 1.0, 0, default)
        self.choices = tuple(choices)

    def set_value(self, v: float):
        super().set_value(float(round(v)))

    def index(self) -> int:
        return int(self._value - self.min)

    def text(self, value: float | None = None) -> str:
        return self.choices[int(round((self._value if value is None else value) - self.min))]

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Up, Qt.Key_Left):
            self._user_set(self._value - 1)
        elif e.key() in (Qt.Key_Down, Qt.Key_Right):
            self._user_set(self._value + 1)
        else:
            super().keyPressEvent(e)


class SwitchControl(ChoiceControl):
    """An on/off parameter: a click anywhere on it flips it. The mouse wheel is left to the panel, so scrolling never flips it."""

    def __init__(self, name: str, choices: tuple, minimum: float, default: float):
        super().__init__(name, choices, minimum, default)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tr("Click to switch  ·  right-click for more"))

    def flip(self):
        self._user_set(self.min if self.index() else self.max)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.setFocus()
        e.accept()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.flip()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.flip()
        elif e.key() in (Qt.Key_Up, Qt.Key_Right):
            self._user_set(self.max)
        elif e.key() in (Qt.Key_Down, Qt.Key_Left):
            self._user_set(self.min)
        else:
            Control.keyPressEvent(self, e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = bool(self.index())
        p.setPen(QPen(QColor(C["text"]), 1) if self.hasFocus() else Qt.NoPen)
        p.setBrush(QColor(C["accent"] if on else C["led_off"]))
        p.drawRoundedRect(QRectF(22, 30, 68, 34), 17, 17)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(59 if on else 25, 33, 28, 28))
        f = QFont(self.font()); f.setPointSize(11); f.setBold(True); p.setFont(f)
        p.setPen(QColor(C["text"] if on else C["muted"]))
        p.drawText(QRectF(0, 70, self.width(), 20), Qt.AlignCenter, self.text())
        self._paint_label(p)


class ButtonsControl(ChoiceControl):
    """Two named values (Cool / Hot): both are shown, a click picks one."""

    def __init__(self, name: str, choices: tuple, minimum: float, default: float):
        super().__init__(name, choices, minimum, default)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tr("Click a choice  ·  right-click for more"))

    def button_rect(self, i: int) -> QRectF:
        return QRectF(10, 19 + 30 * i, 92, 28)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.setFocus()
        e.accept()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            for i in range(len(self.choices)):
                if self.button_rect(i).contains(e.position()):
                    self._user_set(self.min + i)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font()); f.setPointSize(10); p.setFont(f)
        for i, text in enumerate(self.choices):
            r, on = self.button_rect(i), i == self.index()
            edge = C["text"] if on and self.hasFocus() else C["accent"] if on else C["border"]
            p.setPen(QPen(QColor(edge), 1))
            p.setBrush(QColor(C["accent"] if on else C["input"]))
            p.drawRoundedRect(r, 5, 5)
            p.setPen(QColor(C["on_accent"] if on else C["muted"]))
            p.drawText(r, Qt.AlignCenter, text)
        self._paint_label(p)


class ListControl(ChoiceControl):
    """Three or more named values: a drop-down list."""
    WIDE = 220

    def __init__(self, name: str, choices: tuple, minimum: float, default: float):
        super().__init__(name, choices, minimum, default)
        self.box = NoWheelComboBox(self)
        self.box.addItems(list(self.choices))
        self.box.setMaxVisibleItems(min(len(self.choices), 20))
        self.box.setContextMenuPolicy(Qt.NoContextMenu)          # right-click reaches this control's menu
        if len(self.choices) > 20:                               # every cabinet: names, not single words
            self.setFixedSize(self.WIDE, self.H)
        self.box.setGeometry(4, 36, self.width() - 8, 32)
        self.box.activated.connect(lambda i: self._user_set(self.min + i))
        self.setFocusProxy(self.box)

    def set_value(self, v: float):
        super().set_value(v)
        self.box.setCurrentIndex(self.index())

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self._paint_label(p)


def make_control(param, name: str | None = None, default: float | None = None) -> Control:
    """The control the pedal's own screen suggests for this parameter: switch, two buttons, list or knob."""
    name = param.name if name is None else name
    default = param.default if default is None else default
    if not param.choices:
        knob = Knob(name, param.min, param.max, param.step, param.decimals, default)
        knob.texts = param.texts
        return knob
    kind = SwitchControl if param.choices == ("Off", "On") else ButtonsControl if len(param.choices) == 2 else ListControl
    control = kind(name, param.choices, param.min, default)
    control.set_value(param.min)          # shows the first choice until the real value is set
    return control


class Switch(QAbstractButton):
    """A small on/off pill."""

    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self.setFixedSize(36, 18)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["ok"] if self.isChecked() else C["led_off"]))
        p.drawRoundedRect(self.rect(), 9, 9)
        p.setBrush(QColor("white"))
        x = self.width() - 16 if self.isChecked() else 2
        p.drawEllipse(QRectF(x, 2, 14, 14))


MIME = "application/x-gp100-block"

# what switches an effect on and off (model.FS_*): the short name, and the tags drawn on its tile
FOOTSWITCH_NAMES = (tr("None"), "−", "+", tr("Both"), tr("Toe"))
FOOTSWITCH_TAGS = ((), ("−",), ("+",), ("−", "+"), ("TOE",))
# what the footswitches do, by the value of the pedal's setting ("stomp" in protocol.SETTINGS)
FOOT_MODES = (tr("Change presets"), tr("Switch effects"), tr("Momentary"))
FOOT_TIPS = (tr("− and + go to the previous and next preset. The pedal calls this PATCH."),
             tr("− and + switch the effects you gave them on and off: tap for on, tap again for off. The pedal calls this STOMP."),
             tr("Like Switch effects, but you can also hold: the effects switch while your foot is down and switch back "
                "when you let go. A short tap leaves them switched. The pedal calls this MOMENTARY."))


def _footswitch_tags(p: QPainter, value: int):
    x = 4.0
    for text in FOOTSWITCH_TAGS[value] if 0 <= value < len(FOOTSWITCH_TAGS) else ():
        word = len(text) > 1
        box = QRectF(x, 13, 28 if word else 18, 18)
        p.setPen(QPen(QColor(C["input"]), 1))
        p.setBrush(QColor(C["text"]))
        p.drawRoundedRect(box, 9, 9)
        f = QFont(p.font()); f.setPixelSize(9 if word else 15); f.setBold(True); p.setFont(f)
        p.setPen(QColor(C["bg"]))
        p.drawText(box.adjusted(0, 0, 0, 0 if word else -2), Qt.AlignCenter, text)
        x += box.width() + 2


class FootswitchLine(QWidget):
    """What each footswitch switches, in one line under the chain; long lists are shortened (the tooltip has all of it)."""
    EMPTY = tr("No effect is assigned to a footswitch.")
    CHIP_GAP, GROUP_GAP = 6, 18

    def __init__(self):
        super().__init__()
        self.groups = []                       # (tag, "name, name")
        self.works = True                      # False: the footswitches change presets now
        self.setFixedHeight(20)
        self.setMinimumWidth(100)

    def set_groups(self, groups):
        self.groups = [(tag, ", ".join(names)) for tag, names in groups]
        self.setToolTip("\n".join(f"{tag}   {names}" for tag, names in self.groups))
        self.update()

    def set_works(self, works):
        if works != self.works:
            self.works = works
            self.update()

    def text(self) -> str:
        """Everything the line stands for, not shortened."""
        return "    ".join(f"{tag}: {names}" for tag, names in self.groups) or self.EMPTY

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont(self.font()); f.setPixelSize(12); p.setFont(f)
        metrics = QFontMetrics(f)
        if not self.works:
            p.setOpacity(.45)
        if not self.groups:
            p.setPen(QColor(C["muted"]))
            p.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, metrics.elidedText(self.EMPTY, Qt.ElideRight, self.width()))
            return
        chips = [34 if len(tag) > 1 else 18 for tag, _ in self.groups]
        room = self.width() - sum(chips) - len(chips) * self.CHIP_GAP - (len(chips) - 1) * self.GROUP_GAP
        widths = [0] * len(self.groups)
        natural = [metrics.horizontalAdvance(names) + 1 for _, names in self.groups]
        for left, i in enumerate(sorted(range(len(natural)), key=natural.__getitem__)):   # short lists keep their length,
            widths[i] = max(0, min(natural[i], room // (len(natural) - left)))           # long ones share what is left
            room -= widths[i]
        x = 0
        for (tag, names), chip, width in zip(self.groups, chips, widths):
            box = QRectF(x, 2, chip, 16)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["text"]))
            p.drawRoundedRect(box, 4, 4)
            bold = QFont(f); bold.setBold(True); bold.setPixelSize(10 if len(tag) > 1 else 13); p.setFont(bold)
            p.setPen(QColor(C["bg"]))
            p.drawText(box, Qt.AlignCenter, tag)
            x += chip + self.CHIP_GAP
            p.setFont(f)
            p.setPen(QColor(C["muted"]))
            p.drawText(QRectF(x, 0, width, self.height()), Qt.AlignLeft | Qt.AlignVCenter,
                       metrics.elidedText(names, Qt.ElideRight, width))
            x += width + self.GROUP_GAP


class Tile(QWidget):
    """One block of the signal chain: picture, name, bypass switch. Drag it to move it; right-click for more.
    Tiles shrink from W to MIN_W, so that eight of them fit the smallest window. A longer chain scrolls (ChainScroll)."""
    clicked = Signal()
    picked = Signal(bool)                 # Ctrl + click: this one too; True = Shift: all up to this one
    toggled = Signal(bool)
    contextRequested = Signal(object)     # global position
    keyPressed = Signal(str)              # left / right: select a neighbour, move-left / move-right, more-left / more-right, remove

    W, H, MIN_W = 112, 134, 64

    def __init__(self, family: str, name: str, enabled: bool, selected: bool, picture=None, position: int = 0, exp: bool = False,
                 color: str = "", footswitch: int = 0):
        super().__init__()
        self.family, self.name, self.selected, self.picture, self.position, self.exp = family, name, selected, picture, position, exp
        self.color, self.footswitch = color or C["muted"], footswitch
        self.marked = False        # one of several that are copied or removed together
        self.usb_off = False       # the pedal switched this block off because USB audio streams
        self._press = None
        self.setMinimumSize(self.MIN_W, self.H)
        self.setMaximumSize(self.W, self.H)
        self.setCursor(Qt.PointingHandCursor)
        # one stop for the Tab key in the whole chain, the arrow keys do the rest
        self.setFocusPolicy(Qt.StrongFocus if selected else Qt.ClickFocus)
        self.setAccessibleName(f"{family}: {name}")
        on_switch = "\n" + tr("Footswitch: {name}", name=FOOTSWITCH_NAMES[footswitch]) if 0 < footswitch < len(FOOTSWITCH_NAMES) else ""
        self.setToolTip(f"{family}: {name}{on_switch}\n" + tr("Click to edit  ·  drag to move  ·  right-click for more") + "\n"
                        + tr("Ctrl or Shift + click: several  ·  Ctrl+C, Ctrl+V: copy, also into another preset"))
        self.switch = Switch()
        self.switch.setFocusPolicy(Qt.NoFocus)                  # the tile takes the keys: Space switches it
        self.switch.setAccessibleName(tr("{name} on", name=name))
        self.switch.setParent(self)
        self.switch.setChecked(enabled)
        self.switch.toggled.connect(self.toggled)
        self.switch.toggled.connect(lambda _: self.update())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.switch.move((self.width() - self.switch.width()) // 2, self.height() - 26)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.position().toPoint()

    def mouseMoveEvent(self, e):
        if self._press is None or not e.buttons() & Qt.LeftButton:
            return
        if (e.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._press = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME, str(self.position).encode())
        drag.setMimeData(mime)
        drag.setPixmap(self.grab().scaled(self.W // 2, self.H // 2, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        drag.exec(Qt.MoveAction)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self._press is not None:
            self._press = None
            if e.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
                self.picked.emit(bool(e.modifiers() & Qt.ShiftModifier))
            else:
                self.clicked.emit()

    def contextMenuEvent(self, e):
        self.contextRequested.emit(e.globalPos())

    def keyPressEvent(self, e):
        move = "move-" if e.modifiers() & Qt.ControlModifier else "more-" if e.modifiers() & Qt.ShiftModifier else ""
        if e.key() in (Qt.Key_Left, Qt.Key_Right):
            self.keyPressed.emit(move + ("left" if e.key() == Qt.Key_Left else "right"))
        elif e.key() == Qt.Key_Delete:
            self.keyPressed.emit("remove")
        elif e.key() == Qt.Key_Space:
            self.switch.click()
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.clicked.emit()
        else:
            super().keyPressEvent(e)

    def sizeHint(self):
        return QSize(self.W, self.H)

    def _name_lines(self, width: int):
        """The effect name in at most two lines (smaller if needed, shortened as a last resort), and its font."""
        f = QFont(self.font()); f.setPixelSize(12); f.setBold(True)
        if QFontMetrics(f).horizontalAdvance(self.name) > width:
            f.setPixelSize(11)
        metrics = QFontMetrics(f)
        lines = [""]
        for word in self.name.split():
            trial = (lines[-1] + " " + word).strip()
            if metrics.horizontalAdvance(trial) < width or not lines[-1]:       # not <=: a line that fits exactly gets "..."
                lines[-1] = trial
            else:
                lines.append(word)
        if len(lines) > 2:
            lines = [lines[0], " ".join(lines[1:])]
        return "\n".join(metrics.elidedText(line, Qt.ElideRight, width) for line in lines), f

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.switch.isChecked()
        color = QColor(self.color)
        box = QRectF(1, 1, self.width() - 2, self.height() - 2)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["raised"]))
        p.drawRoundedRect(box, 10, 10)
        tint = QColor(color)
        tint.setAlpha(34 if self.selected else 0)
        p.setBrush(tint)
        p.setPen(QPen(color if self.selected else QColor(C["border"]), 2 if self.selected else 1))
        p.drawRoundedRect(box, 10, 10)
        if self.marked:
            veil = QColor(C["accent"])
            veil.setAlpha(40)
            p.setBrush(veil)
            p.setPen(QPen(QColor(C["accent"]), 2, Qt.DashLine))
            p.drawRoundedRect(box, 10, 10)
        p.setOpacity(1.0 if on else 0.35)
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(14, 6, self.width() - 28, 4), 2, 2)
        if self.picture is not None:
            p.drawPixmap(int((self.width() - self.picture.width()) / 2), 17, self.picture)
        p.setOpacity(1.0)
        area = QRectF(4, 71, self.width() - 8, 34)
        text, f = self._name_lines(int(area.width()))
        p.setFont(f)
        p.setPen(QColor(C["text"] if on else C["muted"]))
        p.drawText(area, Qt.AlignCenter, text)
        _footswitch_tags(p, self.footswitch)
        if self.exp:
            _exp_badge(p, QRectF(self.width() - 31, 50 if self.footswitch else 13, 28, 14))   # below the footswitch tags
        if self.usb_off and on:
            warn = QColor(C["warn"])
            veil = QColor(C["bg"])
            veil.setAlpha(165)
            p.setPen(Qt.NoPen)
            p.setBrush(veil)
            p.drawRoundedRect(box, 10, 10)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(warn, 1.5))
            p.drawRoundedRect(box.adjusted(1, 1, -1, -1), 9, 9)
            f = QFont(self.font()); f.setPixelSize(11); f.setBold(True)
            p.setFont(f)
            p.setPen(warn)
            p.drawText(QRectF(2, 40, self.width() - 4, 18), Qt.AlignCenter, tr("USB: off"))
        if self.hasFocus():
            focus_ring(p, box, 10)


class AddTile(QWidget):
    """The "+" at the end of the chain."""
    clicked = Signal()

    def __init__(self, enabled: bool = True):
        super().__init__()
        self.setFixedSize(44, Tile.H)
        self.setEnabled(enabled)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tr("Add an effect behind the chosen one"))
        self.setFocusPolicy(Qt.TabFocus)
        self.setAccessibleName(tr("Add an effect"))

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.clicked.emit()
        else:
            super().keyPressEvent(e)

    def mousePressEvent(self, e):
        e.accept()                                  # without this Qt never delivers the release to this widget

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        col = QColor(C["accent"] if self.isEnabled() else C["border"])
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(col, 1, Qt.DashLine))
        p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 8, 8)
        p.setPen(QPen(col, 3, Qt.SolidLine, Qt.RoundCap))
        cx, cy = self.width() / 2, self.height() / 2 - 6
        p.drawLine(int(cx - 9), int(cy), int(cx + 9), int(cy))
        p.drawLine(int(cx), int(cy - 9), int(cx), int(cy + 9))
        f = QFont(self.font()); f.setPointSize(9); p.setFont(f)
        p.drawText(QRectF(0, cy + 14, self.width(), 20), Qt.AlignCenter, tr("Add ").strip())      # a key of its own: this tile is narrow
        if self.hasFocus():
            focus_ring(p, QRectF(1, 1, self.width() - 2, self.height() - 2), 8)


class ChainStrip(QWidget):
    """The tiles in a row. Accepts a dragged tile and reports where it was dropped."""
    moveRequested = Signal(int, int)      # from position, to position (final index)
    dragged = Signal(int)                 # a tile is held over the strip at this x

    GAP = 6

    def __init__(self):
        super().__init__()
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(2, 2, 2, 2)
        self.row.setSpacing(self.GAP)
        self.tiles = []
        self._marker = None
        self.setAcceptDrops(True)

    def has_focus(self) -> bool:
        """One of the effects has the keyboard."""
        return any(t.hasFocus() for t in self.tiles)

    def clear(self):
        release_focus(self)
        self.tiles = []
        while self.row.count():
            w = self.row.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()

    def add(self, widget, is_tile=True):
        if is_tile:
            self.tiles.append(widget)
        self.row.addWidget(widget)
        widget.show()                     # now, not in a later event: ChainScroll.fit needs the width of the row

    def finish(self):
        self.row.addStretch(1)

    def _slot_at(self, x: float) -> int:
        """Insert slot (0..n) for a drop at x."""
        return sum(1 for t in self.tiles if t.geometry().center().x() < x)

    def _marker_x(self, slot: int) -> int:
        if not self.tiles:
            return 2
        if slot >= len(self.tiles):
            return self.tiles[-1].geometry().right() + self.GAP // 2
        return self.tiles[slot].geometry().left() - self.GAP // 2

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(MIME):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasFormat(MIME):
            self._marker = self._marker_x(self._slot_at(e.position().x()))
            self.update()
            self.dragged.emit(e.position().toPoint().x())
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._marker = None
        self.update()

    def dropEvent(self, e):
        self._marker = None
        self.update()
        if not e.mimeData().hasFormat(MIME):
            return
        source = int(bytes(e.mimeData().data(MIME)).decode())
        slot = self._slot_at(e.position().x())
        target = slot if slot <= source else slot - 1
        e.acceptProposedAction()
        if target != source:
            self.moveRequested.emit(source, target)

    def paintEvent(self, _):
        if self._marker is not None:
            p = QPainter(self)
            p.setPen(QPen(QColor(C["accent"]), 3, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(self._marker, 4, self._marker, self.height() - 4)


class ChainScroll(QScrollArea):
    """The chain, with a scroll bar under it when it has more effects than fit. The mouse wheel moves it sideways."""
    BAR = 12                              # the bar and the space above it
    EDGE = 40                             # a tile dragged this close to an edge scrolls the chain

    def __init__(self, strip: ChainStrip):
        super().__init__()
        self.strip = strip
        self.setWidget(strip)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setFocusPolicy(Qt.NoFocus)
        strip.dragged.connect(lambda x: self.ensureVisible(x, 0, self.EDGE, 0))
        self.fit()

    def fit(self):
        """Take the height that the tiles need, and the scroll bar when there is one. It depends on the width only."""
        needed, there = self.strip.minimumSizeHint().width(), self.viewport().width()
        self.setFixedHeight(Tile.H + 4 + (self.BAR if needed > there else 0))
        self.strip.resize(max(needed, there), Tile.H + 4)        # at once: the scroll bar has its range before `show_tile`
        self.strip.layout().activate()

    def show_tile(self, i: int):
        """Scroll so far that tile `i` and a part of its neighbours can be seen."""
        if 0 <= i < len(self.strip.tiles):
            tile = self.strip.tiles[i].geometry()
            self.ensureVisible(tile.center().x(), 0, tile.width() // 2 + self.EDGE, 0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def wheelEvent(self, e):
        bar = self.horizontalScrollBar()
        step = e.angleDelta().y() or -e.angleDelta().x()
        if bar.maximum() == 0:
            e.ignore()                    # the page under it may want to scroll
            return
        bar.setValue(bar.value() - step)
        e.accept()


class ExpressionBox(QFrame):
    """Beside the knobs: which one the expression pedal moves, and its heel and toe values (put into `knobs`). The two are
    stacked in a high window and sit side by side in a low one (`set_tall`). With several linked knobs a button for each chooses whose
    heel and toe are shown. The box must not decide that by its own height, which
    depends on how many knobs fit beside it: the two could change each other without end."""

    chosen = Signal(int)                              # a parameter's index

    def __init__(self):
        super().__init__()
        self.setObjectName("expBox")
        self.setMinimumHeight(180)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 10, 0, 8)         # the border takes 2 of the 218 pixels, the two knobs the rest
        outer.setSpacing(2)
        self.text = QLabel()
        self.text.setProperty("role", "small")
        self.text.setWordWrap(True)
        self.text.setAlignment(Qt.AlignHCenter)
        outer.addWidget(self.text)
        self.choices = QBoxLayout(QBoxLayout.LeftToRight)
        self.choices.setContentsMargins(8, 3, 8, 3)
        self.choices.setSpacing(4)
        outer.addLayout(self.choices)
        self.now = QLabel()                           # what the pedal does at this moment
        self.now.setProperty("role", "small")
        self.now.setWordWrap(True)
        self.now.setAlignment(Qt.AlignHCenter)
        self.now.setContentsMargins(8, 0, 8, 0)
        outer.addWidget(self.now)
        self.knobs = QBoxLayout(QBoxLayout.LeftToRight)
        self.knobs.setSpacing(0)
        self.knobs.setAlignment(Qt.AlignCenter)
        outer.addLayout(self.knobs)
        outer.addStretch(1)
        self.set_tall(False)

    def set_links(self, links, shown):
        """links: [(parameter index, name, tooltip)]. One needs no button."""
        while self.choices.count():
            b = self.choices.takeAt(0).widget()
            release_focus(b)
            b.hide()
            b.deleteLater()
        for index, name, tip in links if len(links) > 1 else ():
            b = QPushButton(name)
            b.setProperty("chip", True)
            b.setStyleSheet("padding:4px 6px; border-radius:12px")
            b.setCheckable(True)
            b.setChecked(index == shown)
            b.setMinimumWidth(30)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, i=index: self.chosen.emit(i))
            self.choices.addWidget(b)

    def set_tall(self, tall: bool):
        self.choices.setDirection(QBoxLayout.TopToBottom if tall else QBoxLayout.LeftToRight)
        self.knobs.setDirection(QBoxLayout.TopToBottom if tall else QBoxLayout.LeftToRight)
        self.setFixedWidth(132 if tall else 218)       # 218: three knobs still fit beside it in the smallest window


class KnobGrid(QWidget):
    """Controls in centred rows that wrap to the width they are given, so any number of parameters fits."""
    GAP = 6

    def __init__(self):
        super().__init__()
        self.knobs = []

    def clear(self):
        release_focus(self)
        for k in self.knobs:
            k.hide()
            k.setParent(None)
            k.deleteLater()
        self.knobs = []
        self.setMinimumHeight(0)

    def add(self, knob):
        knob.setParent(self)
        knob.show()
        self.knobs.append(knob)
        self.relayout()

    def relayout(self):
        if not self.knobs:
            return
        h = max(k.height() for k in self.knobs)
        count = len(self.knobs)
        wide = lambda row: sum(k.width() for k in row) + (len(row) - 1) * self.GAP
        for number in range(1, count + 1):                    # the fewest rows that fit, and even ones: 4 + 4 rather than 7 + 1
            per_row = -(-count // number)
            rows = [self.knobs[i:i + per_row] for i in range(0, count, per_row)]
            if max(map(wide, rows)) <= self.width():
                break
        total = len(rows) * h + (len(rows) - 1) * self.GAP
        top = max(0, (self.height() - total) // 2)
        for r, row in enumerate(rows):
            left = (self.width() - wide(row)) // 2
            for k in row:
                k.move(left, top + r * (h + self.GAP))
                left += k.width() + self.GAP
        self.setMinimumHeight(total)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.relayout()
