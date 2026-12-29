"""Shared pieces of the new look: toggle rows, help buttons, folding cards, step numbers, nav icons."""
from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QPushButton, QToolTip, QVBoxLayout, QWidget

from .theme import C
from .widgets import Card, label


class Toggle(QAbstractButton):
    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self.setFixedSize(38, 22)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["accent"] if self.isChecked() else C["off"]))
        if not self.isEnabled():
            p.setOpacity(0.4)
        p.drawRoundedRect(QRectF(self.rect()), 11, 11)
        p.setBrush(QColor("white"))
        p.drawEllipse(QRectF(self.width() - 19 if self.isChecked() else 3, 3, 16, 16))
        if self.hasFocus():                       # the accent colour is already the colour of "on"
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(C["text"]), 2))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)


HELP_WIDTH = 300 + 30                      # the text width plus the tooltip's own padding


def show_help_tip(button: QPushButton):
    """Show the button's tooltip under it, moved left if it would stick out of the window on the right (a tooltip at the right edge)."""
    window = button.window()
    left = button.mapToGlobal(button.rect().bottomLeft())
    edge = window.mapToGlobal(window.rect().topRight()).x() - 6
    if left.x() + HELP_WIDTH > edge:
        left.setX(max(window.mapToGlobal(window.rect().topLeft()).x(), edge - HELP_WIDTH))
    QToolTip.showText(left, button.toolTip(), button)


class _HelpTipFilter(QObject):
    """Hovering does the same as clicking: our own position instead of Qt's, which does not keep it inside the window under WSLg."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.ToolTip:
            show_help_tip(obj)
            return True
        return False


def hover_hint(b: QPushButton, text: str):
    """A longer hint when the mouse is over the button, kept inside the window."""
    b.setToolTip(f"<div style='width:300px'>{text}</div>")
    if not hasattr(b, "_tip_filter"):
        b._tip_filter = _HelpTipFilter(b)
        b.installEventFilter(b._tip_filter)


def help_button(text: str) -> QPushButton:
    b = QPushButton("?")
    b.setProperty("help", True)
    b.setCursor(Qt.PointingHandCursor)
    hover_hint(b, text)
    b.clicked.connect(lambda: show_help_tip(b))
    return b


class ToggleRow(QWidget):
    """Title and one short line on the left, a "?" with the whole story, the switch on the right."""

    def __init__(self, title: str, short: str, long: str = ""):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 2, 0, 2)
        row.setSpacing(10)
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(label(title, role="strong"))
        if short:
            text.addWidget(label(short, role="small"))
        row.addLayout(text, 1)
        if long:
            row.addWidget(help_button(long), 0, Qt.AlignVCenter)
        self.toggle = Toggle()
        self.toggle.setAccessibleName(title)
        self.toggle.setAccessibleDescription(short)
        row.addWidget(self.toggle, 0, Qt.AlignVCenter)

    def isChecked(self):
        return self.toggle.isChecked()

    def setChecked(self, on):
        self.toggle.setChecked(on)


class FoldCard(Card):
    """A card whose content is hidden until its title is clicked."""

    def __init__(self, title: str, text: str, open_: bool = False):
        super().__init__()
        self.title = title
        self.button = QPushButton()
        self.button.setProperty("fold", True)
        self.button.setCursor(Qt.PointingHandCursor)
        self.body.addWidget(self.button)
        self.text = label(text, role="small")
        self.body.addWidget(self.text)
        self.button.clicked.connect(lambda: self.set_open(not self.text.isVisibleTo(self)))
        self.set_open(open_)

    def set_open(self, on: bool):
        self.text.setVisible(on)
        self.button.setText(("▾   " if on else "▸   ") + self.title)


class Dot(QWidget):
    def __init__(self, color: str = "", size: int = 12):
        super().__init__()
        self.color = color or C["muted"]
        self.setFixedSize(size + 10, size + 10)

    def set_color(self, color):
        self.color = color
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        c = QColor(self.color)
        c.setAlpha(50)
        p.setBrush(c)
        p.drawEllipse(QRectF(self.rect()))
        p.setBrush(QColor(self.color))
        p.drawEllipse(QRectF(self.rect()).adjusted(5, 5, -5, -5))


class StepNumber(QWidget):
    def __init__(self, number: int):
        super().__init__()
        self.number, self.state = number, "todo"      # todo / now / done
        self.setFixedSize(28, 28)

    def set_state(self, s):
        self.state = s
        self.update()

    def set_number(self, number: int):
        self.number = number
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        done, now = self.state == "done", self.state == "now"
        edge = C["ok"] if done else C["accent"] if now else C["border"]
        p.setPen(QPen(QColor(edge), 2))
        p.setBrush(QColor(C["ok_soft"] if done else C["soft"] if now else C["input"]))
        p.drawEllipse(QRectF(1, 1, 26, 26))
        if done:
            p.setPen(QPen(QColor(C["ok"]), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline([QPointF(9, 14.5), QPointF(12.5, 18), QPointF(19, 10.5)])
        else:
            f = QFont(self.font()); f.setPixelSize(13); f.setBold(True); p.setFont(f)
            p.setPen(QColor(C["accent"] if now else C["muted"]))
            p.drawText(QRectF(0, 0, 28, 28), Qt.AlignCenter, str(self.number))


class Step(QWidget):
    """Number, title and the step's own content."""

    def __init__(self, number: int, title: str):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.number = StepNumber(number)
        row.addWidget(self.number, 0, Qt.AlignTop)
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        t = label(title, role="strong")
        t.setMinimumHeight(28)
        self.body.addWidget(t)
        row.addLayout(self.body, 1)


def nav_icon(kind: str, size: int = 44) -> QIcon:
    """Drawn for 20 points, at `size` pixels."""
    icon = QIcon()
    for state, color in ((QIcon.Off, C["text"] if kind in ("sound", "record", "tuner", "looper") else C["muted"]), (QIcon.On, C["accent"])):      # those are buttons, not places
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(size / 20, size / 20)
        p.setPen(QPen(QColor(color), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        if kind == "build":                                  # a chip
            p.drawRoundedRect(QRectF(5, 5, 10, 10), 2, 2)
            for v in (8, 12):
                for a, b in (((v, 2), (v, 5)), ((v, 15), (v, 18)), ((2, v), (5, v)), ((15, v), (18, v))):
                    p.drawLine(QPointF(*a), QPointF(*b))
        elif kind == "home":
            p.drawPolyline([QPointF(2.5, 10), QPointF(10, 3), QPointF(17.5, 10)])
            p.drawPolyline([QPointF(4.7, 8.5), QPointF(4.7, 17), QPointF(15.3, 17), QPointF(15.3, 8.5)])
        elif kind == "update":                               # arrow into the pedal
            p.drawPolyline([QPointF(6, 8), QPointF(10, 12), QPointF(14, 8)])
            p.drawLine(QPointF(10, 3), QPointF(10, 12))
            p.drawPolyline([QPointF(3.5, 13), QPointF(3.5, 17), QPointF(16.5, 17), QPointF(16.5, 13)])
        elif kind == "fx":                                   # two nodes and a cable
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(2.5, 3.5, 6, 5), 1.5, 1.5)
            p.drawRoundedRect(QRectF(11.5, 11.5, 6, 5), 1.5, 1.5)
            p.drawLine(QPointF(8.5, 6), QPointF(10, 6))
            p.drawLine(QPointF(10, 6), QPointF(10, 14))
            p.drawLine(QPointF(10, 14), QPointF(11.5, 14))
        elif kind == "settings":                             # a gear
            import math
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(10, 10), 5, 5)
            p.drawEllipse(QPointF(10, 10), 1.8, 1.8)
            for k in range(8):
                a = k * math.pi / 4
                p.drawLine(QPointF(10 + 5 * math.cos(a), 10 + 5 * math.sin(a)), QPointF(10 + 7.5 * math.cos(a), 10 + 7.5 * math.sin(a)))
        elif kind == "sound":                                # a loudspeaker: with waves when on, crossed out when off
            p.drawPolygon([QPointF(2.5, 8), QPointF(5.5, 8), QPointF(9.5, 4.5), QPointF(9.5, 15.5), QPointF(5.5, 12), QPointF(2.5, 12)])
            if state == QIcon.On:
                p.drawArc(QRectF(8, 7, 6, 6), -55 * 16, 110 * 16)
                p.drawArc(QRectF(6, 4, 12, 12), -55 * 16, 110 * 16)
            else:
                p.drawLine(QPointF(12.5, 8), QPointF(16.5, 12))
                p.drawLine(QPointF(16.5, 8), QPointF(12.5, 12))
        elif kind == "record":
            p.drawEllipse(QPointF(10, 10), 7, 7)
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(10, 10), 3, 3)
        elif kind == "tuner":                                # a tuning fork
            p.drawPolyline([QPointF(6.5, 2.5), QPointF(6.5, 9)])
            p.drawPolyline([QPointF(13.5, 2.5), QPointF(13.5, 9)])
            p.drawArc(QRectF(6.5, 5.5, 7, 7), 180 * 16, 180 * 16)
            p.drawLine(QPointF(10, 12.5), QPointF(10, 17.5))
        elif kind == "looper":                               # round and round
            p.drawArc(QRectF(3.5, 3.5, 13, 13), 60 * 16, -330 * 16)
            p.drawPolyline([QPointF(9.5, 1.5), QPointF(13.5, 4.3), QPointF(10.6, 8)])
        elif kind == "tabs":                                 # strings with fret numbers on them
            for y in (4, 8, 12, 16):
                p.drawLine(QPointF(2, y), QPointF(18, y))
            p.setBrush(QColor(color))
            for x, y in ((6, 12), (10, 8), (14, 4)):
                p.drawEllipse(QPointF(x, y), 1.6, 1.6)
        elif kind == "practice":                             # a metronome
            p.drawPolygon([QPointF(7.5, 3), QPointF(12.5, 3), QPointF(16, 17), QPointF(4, 17)])
            p.drawLine(QPointF(10, 13), QPointF(15.5, 5))
        elif kind == "fretboard":
            p.drawRoundedRect(QRectF(2, 5, 16, 10), 1.5, 1.5)
            for x in (6, 10, 14):
                p.drawLine(QPointF(x, 5), QPointF(x, 15))
            p.setBrush(QColor(color))
            p.drawEllipse(QPointF(12, 10), 1.3, 1.3)
        elif kind == "theory":                               # a note
            p.drawPolyline([QPointF(8, 15), QPointF(8, 4), QPointF(15.5, 3), QPointF(15.5, 13)])
            p.setBrush(QColor(color))
            for x, y in ((6, 15), (13.5, 13)):
                p.drawEllipse(QPointF(x, y), 2.1, 1.7)
        elif kind == "progress":
            for x, y in ((4, 12), (8, 9), (12, 10), (16, 4)):
                p.drawLine(QPointF(x, 17), QPointF(x, y))
        elif kind == "pedal":                                # a pedal: knobs and a footswitch
            p.drawRoundedRect(QRectF(3.5, 2.5, 13, 15), 2, 2)
            for x in (7, 13):
                p.drawEllipse(QPointF(x, 7), 1.5, 1.5)
            p.drawEllipse(QPointF(10, 13), 2.2, 2.2)
        elif kind == "settings":                             # half light, half dark
            p.drawEllipse(QPointF(10, 10), 7, 7)
            p.setBrush(QColor(color))
            p.drawPie(QRectF(3, 3, 14, 14), 90 * 16, 180 * 16)
        else:                                                # sliders
            for x, y in ((5, 12), (10, 7), (15, 10)):
                p.drawLine(QPointF(x, 3), QPointF(x, 17))
                p.setBrush(QColor(C["sidebar"]))
                p.drawEllipse(QPointF(x, y), 2.4, 2.4)
        p.end()
        icon.addPixmap(pm, QIcon.Normal, state)
    return icon


def app_icon() -> QIcon:
    """The window icon: a "GP" monogram with an orange underline, drawn at several sizes."""
    icon = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(s, s)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["card"]))
        p.drawRoundedRect(QRectF(0, 0, s, s), s * .22, s * .22)
        f = QFont("Inter")
        f.setBold(True)
        f.setPixelSize(int(s * .46))
        p.setFont(f)
        p.setPen(QColor(C["text"]))
        p.drawText(QRectF(0, 0, s, s * .84), Qt.AlignCenter, "GP")
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["accent"]))
        p.drawRoundedRect(QRectF(s * .22, s * .74, s * .56, s * .07), s * .035, s * .035)
        p.end()
        icon.addPixmap(pm)
    return icon


def update_icon() -> QIcon:
    """Up-arrow in a circle, green: a newer release exists."""
    pm = QPixmap(40, 40)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(2, 2)
    p.setPen(QPen(QColor(C["ok"]), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawEllipse(QPointF(10, 10), 8, 8)
    p.drawLine(QPointF(10, 14), QPointF(10, 6))
    p.drawPolyline([QPointF(6.5, 9), QPointF(10, 5.5), QPointF(13.5, 9)])
    p.end()
    return QIcon(pm)
