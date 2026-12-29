"""What the NAM captures and the Cab IRs windows have in common: the list of the pedal's slots, and one transfer at a time."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QMessageBox, QProgressBar,
                               QPushButton, QVBoxLayout)

from gp100mods.i18n import tr

from .theme import C
from .widgets import app_settings, ask_pedal_name, label, pedal_text


class SlotDialog(QDialog):
    TITLE = INTRO = ADD = CHOOSE = FILTER = REPLACE = ""     # texts of the window
    REMOVE = ""                                              # title of the question
    NAME_TITLE = NAME_QUESTION = NAME_DEFAULT = ""
    NAME_LENGTH = SLOTS = WIDTH = LIST_HEIGHT = 0

    def __init__(self, page, loaded, load, path=None, parent=None):
        """`loaded`: the worker's signal with the slots, `load`: the page's signal that asks for them. `path`: a file to add at once."""
        super().__init__(parent or page)
        self.page, self.path = page, path
        self.setWindowTitle(self.TITLE)
        lay = QVBoxLayout(self)
        lay.addWidget(label(self.INTRO))
        self.list = QListWidget()
        self.list.setMinimumHeight(200)                     # a long message takes its lines from the list
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)      # Shift, Ctrl and Ctrl+A: several, to remove them
        QShortcut(QKeySequence(QKeySequence.Delete), self.list, self._remove, context=Qt.WidgetShortcut)
        self.list.itemDoubleClicked.connect(lambda _i: self._add())
        self.list.itemSelectionChanged.connect(self._enable)
        lay.addWidget(self.list)
        self.status = label("")
        lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        lay.addWidget(self.bar)
        self.buttons = row = QHBoxLayout()
        self.add_btn = QPushButton(self.ADD)
        self.add_btn.setProperty("primary", True)
        self.add_btn.clicked.connect(lambda: self._add())
        self.del_btn = QPushButton(tr("Remove"))
        self.del_btn.setToolTip(tr("Shift, Ctrl and Ctrl+A choose several"))
        self.del_btn.clicked.connect(self._remove)
        self.slot_btns = self.slot_buttons()                # work on the selected slot
        self.close_btn = QPushButton(tr("Close"))
        self.close_btn.clicked.connect(self.accept)
        row.addWidget(self.add_btn)
        for b in self.slot_btns:
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.close_btn)
        lay.addLayout(row)
        self.slots = [None] * self.SLOTS
        self.several = ""                                   # the file that is being sent, one of several
        self.queue, self.sent, self.wrong = [], 0, []       # (slot, path, name) still to send, how many arrived, what went wrong
        self.removing, self.gone, self.to_go = [], 0, 0     # slots still to empty, how many are, of how many
        self.busy = False
        self.pedal_ok = page.connected_ok
        self._fill()
        w = page.worker
        self._signals = ((loaded, self._loaded), (w.captureStage, self._stage), (w.captureFinished, self._finished),
                         (w.failed, self._failed), (w.disconnected, self._lost))
        for signal, slot in self._signals:
            signal.connect(slot)
        self.finished.connect(self._disconnect_signals)
        self._show(tr("Reading the pedal..."))
        load.emit()

    def fit(self):
        """After the last button: as wide as all of them need, and as high as the wrapped texts then are."""
        lay, widths = self.layout(), []
        for b in (self.buttons.itemAt(i).widget() for i in range(self.buttons.count())):
            if b is not None and not b.isHidden():
                widths.append(b.sizeHint().width())
                b.setMinimumWidth(widths[-1])                # the theme's padding is not in the smallest size Qt takes
        edges = lay.contentsMargins()
        width = max(self.WIDTH, sum(widths) + self.buttons.spacing() * len(widths) + edges.left() + edges.right())
        self.setMinimumSize(width, lay.heightForWidth(width))
        self.resize(width, self.minimumHeight() + max(0, self.LIST_HEIGHT - self.list.sizeHint().height()))

    def slot_buttons(self) -> list:
        return [self.del_btn]

    def remove(self, slot):
        raise NotImplementedError

    def remove_several(self, n) -> str:
        """The question."""
        raise NotImplementedError

    def send(self, slot, path, name):
        raise NotImplementedError

    def _disconnect_signals(self, _result=0):
        for signal, slot in self._signals:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    def reject(self):
        """Esc and the window's X: not while the pedal is writing, or nobody would see how it ended."""
        if not self.busy:
            super().reject()

    # ---- what the window shows
    def _show(self, text, bad=False):
        self.status.setText(text)
        self.status.setStyleSheet(f"color:{C['danger']}" if bad else "")

    def _fill(self):
        row, chosen = self.list.currentRow(), self._rows()
        self.list.blockSignals(True)
        self.list.clear()
        for i, info in enumerate(self.slots):
            item = QListWidgetItem(f"{i + 1:2d}    {info['name'] if info else tr('(empty)')}")
            if not info:
                item.setForeground(Qt.gray)
            self.list.addItem(item)
        if 0 <= row < self.SLOTS:
            self.list.setCurrentRow(row)
            for i in range(self.SLOTS):
                self.list.item(i).setSelected(i in chosen)
        self.list.blockSignals(False)
        self._enable()

    def _rows(self) -> list:
        return sorted(self.list.row(i) for i in self.list.selectedItems())

    def _filled(self) -> list:
        """The chosen slots that hold something."""
        return [i for i in self._rows() if self.slots[i] is not None]

    def _enable(self):
        rows, filled = self._rows(), self._filled()
        ready = self.pedal_ok and not self.busy
        self.add_btn.setEnabled(ready)
        for b in self.slot_btns:
            b.setEnabled(ready and bool(filled) and (b is self.del_btn or len(rows) == 1))
        self.list.setEnabled(not self.busy)
        self.close_btn.setEnabled(not self.busy)

    # ---- answers from the pedal
    def _loaded(self, slots):
        self.slots = list(slots)
        self.pedal_ok = True                                 # the Editor reads the slots again after a reconnect
        self._fill()
        if self.busy:
            return
        self._show("")
        if self.path:
            path, self.path = self.path, None
            QTimer.singleShot(0, self, lambda: self._add(path))

    def _stage(self, text, sent, total):
        self._show(text)
        self.bar.show()
        self.bar.setRange(0, total if total else 0)       # 0, 0 = busy bar
        if total:
            self.bar.setValue(sent)

    def _start(self, text):
        self.busy = True
        self._show(text)
        self._enable()

    def _finished(self, ok):
        self.busy = False
        self.bar.hide()
        if self.several and self.pedal_ok:
            self.sent += bool(ok)
            self._next()
        elif self.to_go and self.pedal_ok:
            self.gone += bool(ok)
            self._remove_next(ok)
        elif ok:
            self._show(tr("Done."))                               # otherwise _failed or _lost has said why
        self._enable()

    def _failed(self, text):
        if self.several and self.busy:
            self.wrong.append(f"{self.several}: {text}")
        self._show(text, bad=True)

    def _lost(self, _why):
        self.pedal_ok = False
        self._show(tr("The pedal was disconnected, so this did not finish. Connect it again and check the slot.") if self.busy else
                   tr("The pedal was disconnected. Connect it again."), bad=True)
        self.busy, self.several, self.queue, self.removing, self.to_go = False, "", [], [], 0
        self.bar.hide()
        self._enable()

    # ---- buttons
    def _ask(self, title, question) -> bool:
        box = QMessageBox(QMessageBox.Question, title, question, QMessageBox.Yes | QMessageBox.Cancel, self)
        return box.exec() == QMessageBox.Yes

    def _remove(self):
        rows = self._filled()
        if not rows or self.busy or not self.pedal_ok:
            return
        if len(rows) == 1:
            text = tr("Remove “{name}” from the pedal? Presets that use slot {slot} will be silent.", name=self.slots[rows[0]]["name"], slot=rows[0] + 1)
        else:
            text = self.remove_several(len(rows)) + "\n\n" + "\n".join(f"{i + 1}  {self.slots[i]['name']}" for i in rows) + "\n\n" + tr(
                "Presets that use these slots will be silent.")
        if not self._ask(self.REMOVE, text) or not self.pedal_ok:
            return
        self.removing, self.gone, self.to_go = rows, 0, len(rows)
        self._remove_next(True)

    def _remove_next(self, ok):
        """The next slot, or how it went. After the first one that did not work the others stay."""
        if ok and self.removing:
            self._start(tr("Removing...") + (f" {self.gone + 1}/{self.to_go}" if self.to_go > 1 else ""))
            self.remove(self.removing.pop(0))
            return
        if ok:
            self._show(tr("Done."))
        elif self.to_go > 1:
            self._show(tr("Removed {n} of {total}.", n=self.gone, total=self.to_go) + "\n" + self.status.text(), bad=True)
        self.removing, self.to_go = [], 0

    def _ask_name(self, title, text):
        return ask_pedal_name(self, title, self.NAME_QUESTION, text, self.NAME_LENGTH)

    def _add(self, path=None):
        if self.busy or not self.pedal_ok:
            return
        if path is None:
            key = f"folders/{type(self).__name__}"
            paths = QFileDialog.getOpenFileNames(self, self.CHOOSE, app_settings().value(key, "", str), self.FILTER)[0]
            if not paths:
                return
            app_settings().setValue(key, str(Path(paths[0]).parent))
            if len(paths) > 1:
                self._add_several(paths)
                return
            path = paths[0]
        rows = self._rows()
        if len(rows) != 1:                                   # not over the first of several that were chosen for something else
            rows = [i for i in rows or range(self.SLOTS) if self.slots[i] is None] or [i for i, s in enumerate(self.slots) if s is None] or [0]
        row = rows[0]
        name = self._ask_name(self.NAME_TITLE, pedal_text(Path(path).stem)[:self.NAME_LENGTH].strip() or self.NAME_DEFAULT)
        if name is None:
            return
        if self.slots[row] is not None and not self._ask(
                self.REPLACE, tr("Slot {slot} holds “{name}”. Replace it?", slot=row + 1, name=self.slots[row]["name"])):
            return
        if self.pedal_ok:                                    # it may have been unplugged while the questions were open
            self._start(tr("Reading the file..."))
            self.send(row, path, name)

    # ---- several files at once
    def _add_several(self, paths):
        """Into the empty slots, from the selected one on, under the names of the files."""
        self._send_several([(p, pedal_text(Path(p).stem)[:self.NAME_LENGTH].strip() or self.NAME_DEFAULT)
                            for p in sorted(paths, key=lambda p: Path(p).name.lower())])

    def _send_several(self, files):
        """[(path, name on the pedal)]"""
        first = max(0, self.list.currentRow())
        empty = [i for i, s in enumerate(self.slots) if s is None]
        empty = [i for i in empty if i >= first] + [i for i in empty if i < first]
        self.queue, self.sent, self.wrong = [(slot, *file) for slot, file in zip(empty, files)], 0, []
        self.asked, self.left = len(files), len(files) - len(self.queue)
        self._next()

    def _next(self):
        """The next file, or how it went."""
        if self.queue:
            row, path, name = self.queue.pop(0)
            self.several = Path(path).name
            self._start(tr("Reading the file..."))
            self.send(row, path, name)
            return
        self.several = ""
        lines = [tr("{n} of {total} files are on the pedal.", n=self.sent, total=self.asked)] + self.wrong
        if self.left:
            lines.append(tr("No empty slot was left for {n} of them.", n=self.left))
        self._show("\n".join(lines), bad=self.sent < self.asked)
