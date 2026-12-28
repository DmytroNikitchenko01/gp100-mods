"""The two lists of the window that picks an effect: the groups at the left and the effects, drawn row by row."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QItemSelectionModel, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate

from gp100mods.i18n import tr

from . import effect_icons
from .theme import C

PLACE, LINE, COST, FITS, STARRED, NOW = (Qt.UserRole + i for i in range(6))       # PLACE: (family, index), None = a heading
COUNT, RULE = Qt.UserRole + 1, Qt.UserRole + 2                                    # of a group: how many effects, a line above it
ROW, HEAD, STAR, COST_WIDTH, PICTURE = 46, 30, 34, 48, 46


def _font(base: QFont, size: int, bold: bool = False) -> QFont:
    font = QFont(base)
    font.setPixelSize(size)
    font.setWeight(QFont.DemiBold if bold else QFont.Normal)
    font.setFeature(QFont.Tag("tnum"), 1)
    return font


def _picture(p: QPainter, box: QRect, family: int, index: int, faint: bool):
    """Pixel art at its own size, on whole pixels, never tinted by the row that is chosen."""
    pm = effect_icons.pixmap(family, index)
    p.setOpacity(.4 if faint else 1)
    p.drawPixmap(box.left() + (box.width() - pm.width()) // 2, box.top() + (box.height() - pm.height()) // 2, pm)
    p.setOpacity(1)


def _ground(p: QPainter, option, chosen: bool, hover: bool, focus: bool):
    r = option.rect.adjusted(0, 1, -2, -1)
    if chosen or hover:
        p.setPen(QColor(C["edge_hover"]) if chosen and focus else Qt.NoPen)
        p.setBrush(QColor(C["soft"] if chosen else C["raised"]))
        p.drawRoundedRect(r, 7, 7)
    if chosen:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["accent"]))
        p.drawRoundedRect(QRect(r.left(), r.top() + 9, 3, r.height() - 18), 1.5, 1.5)
    return r


class EffectDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(100, HEAD if index.data(PLACE) is None else ROW)

    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        place = index.data(PLACE)
        if place is None:
            p.setFont(_font(option.font, 11, True))
            p.setPen(QColor(C["muted"]))
            p.drawText(option.rect.adjusted(12, 6, -8, 0), Qt.AlignLeft | Qt.AlignVCenter, index.data().upper())
            p.restore()
            return
        chosen, hover = bool(option.state & QStyle.State_Selected), bool(option.state & QStyle.State_MouseOver)
        fits, starred, line = index.data(FITS), index.data(STARRED), index.data(LINE)
        r = _ground(p, option, chosen, hover, bool(option.state & QStyle.State_HasFocus) and option.widget.hasFocus())
        _picture(p, QRect(r.left() + 6, r.top(), PICTURE - 6, r.height()), *place, not fits)
        left, right = r.left() + PICTURE + 6, r.right() - STAR - COST_WIDTH
        bold, small = _font(option.font, 13, True), _font(option.font, 12)
        if index.data(NOW):
            badge = _font(option.font, 10, True)
            text, width = tr("NOW"), QFontMetrics(badge).horizontalAdvance(tr("NOW")) + 12
            box = QRect(right - width - 4, r.top() + (r.height() - 18) // 2, width, 18)
            p.setPen(QColor(C["accent"]))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(box, 5, 5)
            p.setFont(badge)
            p.drawText(box, Qt.AlignCenter, text)
            right = box.left() - 6
        name_box = QRect(left, r.top() + (4 if line else 0), right - left, 20 if line else r.height())
        p.setFont(bold)
        p.setPen(QColor(C["text"] if fits or chosen else C["muted"]))
        p.drawText(name_box, Qt.AlignLeft | Qt.AlignVCenter, QFontMetrics(bold).elidedText(index.data(), Qt.ElideRight, name_box.width()))
        if line:
            p.setFont(small)
            p.setPen(QColor(C["text"] if chosen else C["muted"]))
            p.drawText(QRect(left, r.top() + 23, right - left, 17), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetrics(small).elidedText(line, Qt.ElideRight, right - left))
        p.setFont(small)
        p.setPen(QColor(C["text"] if chosen and fits else C["muted"] if fits else C["warn"]))
        p.drawText(QRect(r.right() - STAR - COST_WIDTH, r.top(), COST_WIDTH - 4, r.height()), Qt.AlignRight | Qt.AlignVCenter, f"{index.data(COST)} %")
        if starred or chosen or hover:
            p.setFont(_font(option.font, 16))
            p.setPen(QColor(C["accent"] if starred else C["muted"]))
            p.drawText(QRect(r.right() - STAR, r.top(), STAR, r.height()), Qt.AlignCenter, "★" if starred else "☆")
        p.restore()


class _OneChoice(QListWidget):
    """A click chooses. Nothing a click can do takes the choice away: not Ctrl, not a heading, not the empty space below."""

    def __init__(self, delegate):
        super().__init__()
        self._drawn = delegate(self)
        self.setItemDelegate(self._drawn)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def selectionCommand(self, index, event=None):
        if event is not None and event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseMove):
            return QItemSelectionModel.ClearAndSelect if index.isValid() and index.flags() & Qt.ItemIsSelectable else QItemSelectionModel.NoUpdate
        return super().selectionCommand(index, event)


class EffectList(_OneChoice):
    starred = Signal(object)                      # the place of the effect whose star was clicked
    typed = Signal(str)                           # a letter pressed here belongs to the search

    def __init__(self):
        super().__init__(EffectDelegate)
        self.setUniformItemSizes(False)

    def heading(self, text: str):
        item = QListWidgetItem(text)
        item.setFlags(Qt.NoItemFlags)
        self.addItem(item)

    def entry(self, name: str, place: tuple, line: str, cost: int, fits: bool, starred: bool, now: bool) -> QListWidgetItem:
        item = QListWidgetItem(name)
        for role, value in ((PLACE, place), (LINE, line), (COST, cost), (FITS, fits), (STARRED, starred), (NOW, now)):
            item.setData(role, value)
        item.setData(Qt.AccessibleTextRole, f"{name}, {cost} %")
        item.setData(Qt.AccessibleDescriptionRole, line)
        self.addItem(item)
        return item

    def on_star(self, at: QPoint) -> QListWidgetItem | None:
        item = self.itemAt(at)
        return item if item is not None and item.data(PLACE) is not None and at.x() >= self.visualItemRect(item).right() - STAR - 2 else None

    def mousePressEvent(self, e):
        item = self.on_star(e.position().toPoint()) if e.button() == Qt.LeftButton else None
        if item:
            self.starred.emit(item.data(PLACE))   # the star is not the row: the choice stays where it is
        else:
            super().mousePressEvent(e)

    def mouseDoubleClickEvent(self, e):
        if self.on_star(e.position().toPoint()):
            self.mousePressEvent(e)
        else:
            super().mouseDoubleClickEvent(e)

    def mouseMoveEvent(self, e):
        self.viewport().setCursor(Qt.PointingHandCursor if self.on_star(e.position().toPoint()) else Qt.ArrowCursor)
        super().mouseMoveEvent(e)

    def keyPressEvent(self, e):
        if e.text().strip() and e.text().isprintable() and not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            self.typed.emit(e.text())
        else:
            super().keyPressEvent(e)


class GroupDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(100, 32 + (9 if index.data(RULE) else 0))

    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        if index.data(RULE):
            p.setPen(QColor(C["border"]))
            p.drawLine(option.rect.left() + 8, option.rect.top() + 4, option.rect.right() - 10, option.rect.top() + 4)
            option.rect.setTop(option.rect.top() + 9)
        chosen, hover = bool(option.state & QStyle.State_Selected), bool(option.state & QStyle.State_MouseOver)
        n, place = index.data(COUNT) or 0, index.data(PLACE + 10)
        r = _ground(p, option, chosen, hover, bool(option.state & QStyle.State_HasFocus) and option.widget.hasFocus())
        box = QRect(r.left() + 6, r.top(), 32, r.height())
        if isinstance(place, str):
            p.setFont(_font(option.font, 15))
            p.setPen(QColor(C["text"] if chosen else C["muted"]))
            p.drawText(box, Qt.AlignCenter, place)
        elif place:
            _picture(p, box, *place, not n and not chosen)
        p.setFont(_font(option.font, 13, chosen))
        p.setPen(QColor(C["text"] if n or chosen else C["muted"]))
        p.drawText(r.adjusted(44, 0, -38, 0), Qt.AlignLeft | Qt.AlignVCenter, index.data(Qt.AccessibleTextRole))
        p.setFont(_font(option.font, 12))
        p.setPen(QColor(C["text"] if chosen else C["muted"]))
        p.drawText(r.adjusted(0, 0, -10, 0), Qt.AlignRight | Qt.AlignVCenter, str(n))
        p.restore()


class GroupList(_OneChoice):
    PICTURE_ROLE = PLACE + 10

    def __init__(self):
        super().__init__(GroupDelegate)

    def group(self, key: str, title: str, picture, rule: bool = False):
        """`picture`: a sign, or the (family, index) of an effect."""
        item = QListWidgetItem(title)
        item.setData(Qt.UserRole, key)
        item.setData(Qt.AccessibleTextRole, title)
        item.setData(self.PICTURE_ROLE, picture)
        item.setData(RULE, rule)
        self.addItem(item)

    def set_count(self, row: int, n: int):
        item = self.item(row)
        item.setData(COUNT, n)
        item.setText(f"{item.data(Qt.AccessibleTextRole)}  ({n})")
