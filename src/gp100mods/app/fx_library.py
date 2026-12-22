"""The effect builder's left list (Examples, My effects, On the pedal) and the "Ask an AI" window."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, QUrl, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QDrag, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QHBoxLayout, QInputDialog, QLineEdit, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from gp100mods.fxbuilder import ai, library

from . import theme
from .widgets import label

C = theme.C
MIME = "application/x-gp100-effect"
KIND, DATA = Qt.UserRole, Qt.UserRole + 1


class _Tree(QTreeWidget):
    """Drag a My effects entry onto a pedal slot to send it."""
    dropped = Signal(str, int)                       # file, slot

    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)

    def startDrag(self, actions):
        it = self.currentItem()
        if it is None or it.data(0, KIND) != "mine" or it.data(0, DATA + 1):
            return
        mime = QMimeData()
        mime.setData(MIME, str(it.data(0, DATA)).encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction)

    def _slot_at(self, pos):
        it = self.itemAt(pos)
        return it if it is not None and it.data(0, KIND) == "slot" else None

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasFormat(MIME) else e.ignore()

    def dragMoveEvent(self, e):
        if e.mimeData().hasFormat(MIME) and self._slot_at(e.position().toPoint()):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):
        it = self._slot_at(e.position().toPoint())
        if it is None or not e.mimeData().hasFormat(MIME):
            e.ignore()
            return
        e.acceptProposedAction()
        self.dropped.emit(bytes(e.mimeData().data(MIME)).decode(), it.data(0, DATA))


class LibraryWidget(_Tree):
    open_example = Signal(object)                    # Entry
    open_mine = Signal(object)
    open_draft = Signal(object)
    open_slot = Signal(int)
    send_file = Signal(str, int)                     # a file dropped on a slot
    changed = Signal()                               # files were renamed / duplicated / deleted

    def __init__(self, folder: Path):
        super().__init__()
        self.folder = Path(folder)
        self.setHeaderHidden(True)
        self.setIndentation(12)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.itemClicked.connect(self._clicked)
        self.dropped.connect(self.send_file)
        self.slots, self.usage, self.pedal_ok = {}, {}, False
        self.current_path = None
        self.refresh()

    # ---- content
    def _group(self, text):
        g = QTreeWidgetItem([text])
        f = g.font(0)
        f.setBold(True)
        g.setFont(0, f)
        g.setFlags(Qt.ItemIsEnabled)
        g.setData(0, KIND, "group")
        self.addTopLevelItem(g)
        return g

    def refresh(self):
        self.blockSignals(True)
        self.clear()
        g = self._group("EXAMPLES")
        for e in library.examples():
            self._add(g, e.name, "example", e)
        g = self._group("MY EFFECTS")
        draft = library.draft_load(self.folder)
        if draft is not None and draft.error is None:
            self._add(g, f"{draft.name} (unsaved)", "draft", draft)
        mine = library.my_effects(self.folder)
        for e in mine:
            it = self._add(g, e.name if e.error is None else f"{e.name} (broken)", "mine", e)
            if e.error:
                it.setForeground(0, QBrush(QColor(C["off"])))
                it.setToolTip(0, e.error)
        if not mine and draft is None:
            self._note(g, "Saved effects show here.")
        g = self._group("ON THE PEDAL")
        if not self.pedal_ok:
            self._note(g, "Connect the pedal (Editor tab) to see its 16 slots.")
        else:
            for i in range(16):
                rec = self.slots.get(i)
                if rec is None:
                    text, tip = f"{i + 1:2d}  (empty)", ""
                elif "blocks" in rec:
                    used = self.usage.get(i)
                    text = f"{i + 1:2d}  {rec.get('name', '?')}"
                    tip = ("Used by presets " + ", ".join(str(p + 1) for p in used)) if used else ("No preset uses it." if used == [] else "")
                    if used:
                        text += "  · in " + ", ".join(str(p + 1) for p in used[:3]) + ("…" if len(used) > 3 else "")
                else:
                    text, tip = f"{i + 1:2d}  {rec.get('name', 'Bad FX')}  (needs newer firmware)", "This pedal cannot run it."
                it = self._add(g, text, "slot", i)
                it.setToolTip(0, tip)
                if rec is None or "blocks" not in rec:
                    it.setForeground(0, QBrush(QColor(C["off"])))
        self.expandAll()
        self.blockSignals(False)

    def _add(self, parent, text, kind, data):
        it = QTreeWidgetItem(parent, [text])
        it.setData(0, KIND, kind)
        it.setData(0, DATA, data if kind != "mine" else str(data.path))
        if kind == "mine":
            it.setData(0, DATA + 1, data.error)
        if kind == "example":
            it.setData(0, DATA, data)
        return it

    def _note(self, parent, text):
        it = QTreeWidgetItem(parent, [text])
        it.setFlags(Qt.NoItemFlags)
        it.setData(0, KIND, "note")

    def set_pedal(self, ok, slots=None):
        self.pedal_ok = ok
        if slots is not None:
            self.slots = slots
        self.refresh()

    def set_usage(self, slot, positions):
        self.usage[slot] = positions
        self.refresh()

    # ---- picking
    def _clicked(self, it, _col):
        kind, data = it.data(0, KIND), it.data(0, DATA)
        if kind == "example":
            self.open_example.emit(data)
        elif kind == "mine":
            err = it.data(0, DATA + 1)
            if err:
                QMessageBox.information(self, "That file is broken", f"{Path(data).name}: {err}")
            else:
                self.open_mine.emit(library._entry(Path(data)))
        elif kind == "draft":
            self.open_draft.emit(data)
        elif kind == "slot":
            self.open_slot.emit(data)

    def _menu(self, pos):
        it = self.itemAt(pos)
        menu = QMenu(self)
        if it is not None and it.data(0, KIND) == "mine":
            path = Path(it.data(0, DATA))
            ren = menu.addAction("Rename…")
            dup = menu.addAction("Duplicate")
            rem = menu.addAction("Delete…")
            menu.addSeparator()
            folder = menu.addAction("Show folder")
            picked = menu.exec(self.viewport().mapToGlobal(pos))
            if picked is ren:
                name, ok = QInputDialog.getText(self, "Rename", "New name (up to 12 letters):", QLineEdit.Normal, library._entry(path).name)
                if ok and name.strip():
                    library.rename(path, name)
                    self.changed.emit()
                    self.refresh()
            elif picked is dup:
                library.duplicate(self.folder, path)
                self.changed.emit()
                self.refresh()
            elif picked is rem:
                if QMessageBox.question(self, "Delete", f"Delete “{path.stem}” from My effects?") == QMessageBox.Yes:
                    library.delete(path)
                    self.changed.emit()
                    self.refresh()
            elif picked is folder:
                self.show_folder()
        else:
            folder = menu.addAction("Show folder")
            if menu.exec(self.viewport().mapToGlobal(pos)) is folder:
                self.show_folder()

    def show_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))


class AskAiWindow(QDialog):
    """Non-modal: stays open while the person is in the browser and through retries."""
    loaded = Signal(object)                          # the Graph that was pasted

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.setWindowTitle("Ask an AI to make an effect")
        self.setModal(False)
        self.setMinimumSize(560, 600)
        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        lay.addWidget(label("1.  Tell a chatbot what you want", role="strong"))
        self.what = QLineEdit()
        self.what.setPlaceholderText("What should it do? (optional)")
        self.what.setToolTip("For example: a slow swirling phaser with a rate knob")
        lay.addWidget(self.what)
        row = QHBoxLayout()
        self.start_from = QCheckBox("Start from the effect that is open")
        row.addWidget(self.start_from)
        row.addStretch(1)
        self.copy_btn = QPushButton("Copy prompt")
        self.copy_btn.clicked.connect(self.copy_prompt)
        row.addWidget(self.copy_btn)
        lay.addLayout(row)
        lay.addWidget(label("Paste the prompt into any chatbot (ChatGPT, Claude, Gemini, ...). It answers with a block of text starting with { .",
                            role="small"))
        lay.addWidget(label("2.  Paste its answer here", role="strong"))
        self.paste = QPlainTextEdit()
        self.paste.setPlaceholderText("Paste the whole answer. Extra words around it are fine.")
        lay.addWidget(self.paste, 1)
        row = QHBoxLayout()
        self.status = label("", role="small")
        row.addWidget(self.status, 1)
        self.load_btn = QPushButton("Load effect")
        self.load_btn.setProperty("primary", True)
        self.load_btn.clicked.connect(self.load)
        row.addWidget(self.load_btn)
        lay.addLayout(row)
        self.err_title = label("3.  It did not load. Tell the chatbot what was wrong", role="strong")
        lay.addWidget(self.err_title)
        self.errors = QPlainTextEdit()
        self.errors.setReadOnly(True)
        self.errors.setMaximumHeight(150)
        lay.addWidget(self.errors)
        self.copy_err = QPushButton("Copy errors for the AI")
        self.copy_err.clicked.connect(self.copy_errors)
        lay.addWidget(self.copy_err)
        self._result = None
        self._show_errors(False)

    def _show_errors(self, on):
        for w in (self.err_title, self.errors, self.copy_err):
            w.setVisible(on)

    def prompt(self) -> str:
        return ai.prompt(self.what.text(), self.page.graph if self.start_from.isChecked() else None)

    def copy_prompt(self):
        try:
            text = self.prompt()
        except Exception as e:                          # an unfinished graph cannot be given as the start
            self.status.setText(f"Cannot start from the open effect: {e}")
            text = ai.prompt(self.what.text(), None)
        QGuiApplication.clipboard().setText(text)
        self.status.setText("Prompt copied. Paste it into a chatbot.")

    def load(self, text=None):
        text = self.paste.toPlainText() if not isinstance(text, str) else text
        res = ai.load_pasted(text)
        self._result = res
        if res.ok:
            self._show_errors(False)
            self.status.setText("")
            self.loaded.emit(res)
            self.close()
            return res
        self.errors.setPlainText("\n".join(f"{i + 1}. {e}" for i, e in enumerate(res.errors)) or "No effect was found in the text.")
        self._show_errors(True)
        self.status.setText("")
        return res

    def copy_errors(self):
        if self._result is not None:
            QGuiApplication.clipboard().setText(self._result.errors_for_ai())
            self.status.setText("Copied. Paste it into the same chat.")
