"""What the NAM captures and the Cab IRs windows have in common: the list of the pedal's slots, and one transfer at a time."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QPushButton,
                               QVBoxLayout)

from gp100mods.i18n import tr

from .theme import C
from .widgets import ask_pedal_name, label, pedal_text


class SlotDialog(QDialog):
    TITLE = INTRO = ADD = CHOOSE = FILTER = REPLACE = ""     # texts of the window
    NAME_TITLE = NAME_QUESTION = NAME_DEFAULT = ""
    NAME_LENGTH = SLOTS = WIDTH = LIST_HEIGHT = 0

    def __init__(self, page, loaded, load, path=None, parent=None):
        """`loaded`: the worker's signal with the slots, `load`: the page's signal that asks for them. `path`: a file to add at once."""
        super().__init__(parent or page)
        self.page, self.path = page, path
        self.setWindowTitle(self.TITLE)
        self.setMinimumWidth(self.WIDTH)
        lay = QVBoxLayout(self)
        lay.addWidget(label(self.INTRO))
        self.list = QListWidget()
        self.list.setMinimumHeight(self.LIST_HEIGHT)        # all slots visible
        self.list.itemDoubleClicked.connect(lambda _i: self._add())
        self.list.currentRowChanged.connect(lambda _row: self._enable())
        lay.addWidget(self.list)
        self.status = label("")
        lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        lay.addWidget(self.bar)
        row = QHBoxLayout()
        self.add_btn = QPushButton(self.ADD)
        self.add_btn.setProperty("primary", True)
        self.add_btn.clicked.connect(lambda: self._add())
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

    def slot_buttons(self) -> list:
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
        row = self.list.currentRow()
        self.list.clear()
        for i, info in enumerate(self.slots):
            item = QListWidgetItem(f"{i + 1:2d}    {info['name'] if info else tr('(empty)')}")
            if not info:
                item.setForeground(Qt.gray)
            self.list.addItem(item)
        if 0 <= row < self.SLOTS:
            self.list.setCurrentRow(row)
        self._enable()

    def _enable(self):
        row = self.list.currentRow()
        ready = self.pedal_ok and not self.busy
        self.add_btn.setEnabled(ready)
        for b in self.slot_btns:
            b.setEnabled(ready and row >= 0 and self.slots[row] is not None)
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
            QTimer.singleShot(0, lambda: self._add(path))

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
        if ok:
            self._show(tr("Done."))                               # otherwise _failed or _lost has said why
        self._enable()

    def _failed(self, text):
        self._show(text, bad=True)

    def _lost(self, _why):
        self.pedal_ok = False
        self._show(tr("The pedal was disconnected, so this did not finish. Connect it again and check the slot.") if self.busy else
                   tr("The pedal was disconnected. Connect it again."), bad=True)
        self.busy = False
        self.bar.hide()
        self._enable()

    # ---- buttons
    def _ask(self, title, question) -> bool:
        box = QMessageBox(QMessageBox.Question, title, question, QMessageBox.Yes | QMessageBox.Cancel, self)
        return box.exec() == QMessageBox.Yes

    def _ask_name(self, title, text):
        return ask_pedal_name(self, title, self.NAME_QUESTION, text, self.NAME_LENGTH)

    def _add(self, path=None):
        if self.busy or not self.pedal_ok:
            return
        path = path or QFileDialog.getOpenFileName(self, self.CHOOSE, "", self.FILTER)[0]
        if not path:
            return
        row = self.list.currentRow()
        if row < 0:
            row = next((i for i, s in enumerate(self.slots) if s is None), 0)
        name = self._ask_name(self.NAME_TITLE, pedal_text(Path(path).stem)[:self.NAME_LENGTH].strip() or self.NAME_DEFAULT)
        if name is None:
            return
        if self.slots[row] is not None and not self._ask(
                self.REPLACE, tr("Slot {slot} holds “{name}”. Replace it?", slot=row + 1, name=self.slots[row]["name"])):
            return
        if self.pedal_ok:                                    # it may have been unplugged while the questions were open
            self._start(tr("Reading the file..."))
            self.send(row, path, name)
