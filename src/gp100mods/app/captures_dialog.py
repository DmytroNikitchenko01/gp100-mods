"""NAM captures: the user's own amp captures (.nam files) stored on the pedal, played by the NAM block's Capture knob."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QProgressBar, QPushButton, QVBoxLayout)

from gp100mods.nam.convert import capture_name_from_file

SLOTS = 10


class CapturesDialog(QDialog):
    """Lists the pedal's capture slots; Add converts a .nam file here (no extra tools) and sends it to the chosen slot."""

    def __init__(self, page, parent=None):
        super().__init__(parent or page)
        self.page = page
        self.setWindowTitle("NAM captures")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        intro = QLabel(
            "Load your own Neural Amp Modeler captures (.nam) onto the pedal, then pick them with the Capture knob of a NAM effect.\n"
            "Only A2 captures work (older NAM captures do not). The pedal keeps 10.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.list = QListWidget()
        self.list.setMinimumHeight(330)           # all ten slots visible
        self.list.itemDoubleClicked.connect(lambda _i: self._add())
        lay.addWidget(self.list)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.hide()
        lay.addWidget(self.bar)
        row = QHBoxLayout()
        self.add_btn = QPushButton("Add .nam file…")
        self.add_btn.setProperty("primary", True)
        self.add_btn.clicked.connect(self._add)
        self.del_btn = QPushButton("Remove")
        self.del_btn.clicked.connect(self._remove)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        for b in (self.add_btn, self.del_btn):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)
        self.slots = [None] * SLOTS
        self.busy = False
        self.had_error = False
        self._fill()
        w = page.worker
        w.capturesLoaded.connect(self._loaded)
        w.captureStage.connect(self._stage)
        w.captureFinished.connect(self._finished)
        w.failed.connect(self._failed)
        self.finished.connect(self._disconnect_signals)
        self.status.setText("Reading the pedal...")
        page._loadCaptures.emit()

    def _disconnect_signals(self, _result=0):
        w = self.page.worker
        for sig, slot in ((w.capturesLoaded, self._loaded), (w.captureStage, self._stage),
                          (w.captureFinished, self._finished), (w.failed, self._failed)):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass

    def _fill(self):
        row = self.list.currentRow()
        self.list.clear()
        for i, info in enumerate(self.slots):
            text = f"{i + 1:2d}    {info['name']}" if info else f"{i + 1:2d}    (empty)"
            item = QListWidgetItem(text)
            if not info:
                item.setForeground(Qt.gray)
            self.list.addItem(item)
        if 0 <= row < SLOTS:
            self.list.setCurrentRow(row)
        self._enable()

    def _enable(self):
        has = self.list.currentRow() >= 0
        self.add_btn.setEnabled(not self.busy)
        self.del_btn.setEnabled(not self.busy and has and self.slots[self.list.currentRow()] is not None)
        self.list.setEnabled(not self.busy)

    def _loaded(self, slots):
        self.slots = list(slots)
        self._fill()
        if not self.busy:
            self.status.setText("")

    def _stage(self, text, sent, total):
        self.busy = True
        self.status.setText(text)
        self.bar.show()
        self.bar.setRange(0, total if total else 0)       # 0, 0 = busy bar
        if total:
            self.bar.setValue(sent)
        self._enable()

    def _finished(self):
        self.busy = False
        self.bar.hide()
        if not self.had_error:
            self.status.setText("Done.")                   # not "Sending to the pedal..." for ever
        self._enable()

    def _failed(self, text):
        self.had_error = True
        self.busy = False
        self.bar.hide()
        self.status.setText(text)
        self.status.setStyleSheet("color:#ff6b6b")
        self._enable()

    def _add(self):
        if self.busy:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Choose a NAM capture", "", "NAM captures (*.nam);;All files (*)")
        if not path:
            return
        from pathlib import Path
        row = self.list.currentRow()
        if row < 0:
            row = next((i for i, s in enumerate(self.slots) if s is None), 0)
        name, ok = QInputDialog.getText(self, "Capture name", "Name shown on the pedal (up to 24 letters):",
                                        text=capture_name_from_file(Path(path).stem))
        if not ok:
            return
        name = capture_name_from_file(name)
        if self.slots[row] is not None:
            ask = QMessageBox(QMessageBox.Question, "Replace capture",
                              f"Slot {row + 1} holds “{self.slots[row]['name']}”. Replace it?",
                              QMessageBox.Yes | QMessageBox.Cancel, self)
            if ask.exec() != QMessageBox.Yes:
                return
        self.status.setStyleSheet("")
        self.had_error = False
        self.busy = True
        self._enable()
        self.page._addCapture.emit(row, path, name)

    def _remove(self):
        row = self.list.currentRow()
        if row < 0 or self.slots[row] is None or self.busy:
            return
        ask = QMessageBox(QMessageBox.Question, "Remove capture",
                          f"Remove “{self.slots[row]['name']}” from the pedal? Presets that use slot {row + 1} will be silent.",
                          QMessageBox.Yes | QMessageBox.Cancel, self)
        if ask.exec() != QMessageBox.Yes:
            return
        self.status.setStyleSheet("")
        self.had_error = False
        self.busy = True
        self._enable()
        self.page._deleteCapture.emit(row)
