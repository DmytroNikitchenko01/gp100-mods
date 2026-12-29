"""The effect builder's left list (Examples, My effects, On the pedal) and the "Ask an AI" window."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, QUrl, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QDrag, QFontDatabase, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QGridLayout, QHBoxLayout, QInputDialog, QLineEdit, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from gp100mods.fxbuilder import ai, library, shown
from gp100mods.fxbuilder.compile import NAME_MAX
from gp100mods.i18n import tr

from . import fx_texts, theme
from .widgets import Card, label

C = theme.C
MIME = "application/x-gp100-effect"
KIND, DATA = Qt.UserRole, Qt.UserRole + 1             # DATA + 1: the error of a broken file
OPEN = Qt.UserRole + 3
DOT = "  ●"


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
    empty_slot = Signal(int)
    changed = Signal()                               # files were renamed / duplicated / deleted
    renamed = Signal(str, str)                       # old file, new file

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
        self.pedal_note = tr("Looking for the pedal…")
        self.current, self.edited = None, False       # the entry that is open: a file (str) or a pedal slot (int)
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
        g = self._group(tr("EXAMPLES"))
        for e in library.examples():
            self._add(g, e.name, "example", e).setToolTip(0, fx_texts.effect(e.path.stem))
        g = self._group(tr("MY EFFECTS"))
        draft = library.draft_load(self.folder)
        if draft is not None and draft.error is None:
            self._add(g, tr("{name} (unsaved)", name=draft.name), "draft", draft)
        mine = library.my_effects(self.folder)
        for e in mine:
            it = self._add(g, e.name if e.error is None else tr("{name} (broken)", name=e.name), "mine", e)
            if e.error:
                it.setForeground(0, QBrush(QColor(C["off"])))
                it.setToolTip(0, e.error)
        if not mine and draft is None:
            self._note(g, tr("Saved effects show here."))
        g = self._group(tr("ON THE PEDAL"))
        if not self.pedal_ok:
            self._note(g, self.pedal_note)
        else:
            for i in range(16):
                rec = self.slots.get(i)
                if rec is None:
                    text, tip = f"{i + 1:2d}  " + tr("(empty)"), ""
                elif "blocks" in rec:
                    used = self.usage.get(i)
                    text = f"{i + 1:2d}  {rec.get('name', '?')}"
                    tip = tr("Used by presets {list}", list=", ".join(str(p + 1) for p in used)) if used else tr("No preset uses it.") if used == [] else ""
                    if used:
                        text += "  · " + tr("in {list}", list=", ".join(str(p + 1) for p in used[:3]) + ("…" if len(used) > 3 else ""))
                else:
                    text, tip = f"{i + 1:2d}  {rec.get('name', 'Bad FX')}  " + tr("(needs newer firmware)"), tr("This pedal cannot run it.")
                it = self._add(g, text, "slot", i)
                it.setToolTip(0, tip)
                if rec is None or "blocks" not in rec:
                    it.setForeground(0, QBrush(QColor(C["off"])))
        self.expandAll()
        self.blockSignals(False)
        self._mark()

    def set_current(self, current, edited=False):
        """Highlights the entry that is open; one of My effects also gets a dot while it has unsaved changes."""
        if (current, edited) != (self.current, self.edited):
            self.current, self.edited = current, edited
            self._mark()

    def _mark(self):
        for g in range(self.topLevelItemCount()):
            for i in range(self.topLevelItem(g).childCount()):
                it = self.topLevelItem(g).child(i)
                kind, data = it.data(0, KIND), it.data(0, DATA)
                on = self.current is not None and (str(data.path) if kind == "example" else data) == self.current and kind in ("example", "mine", "slot")
                was = it.data(0, OPEN)
                if on:
                    it.setData(0, OPEN, True)
                    it.setForeground(0, QBrush(QColor(C["accent"])))
                elif was:
                    it.setData(0, OPEN, False)
                    it.setData(0, Qt.ForegroundRole, None)
                if on or was:
                    f = it.font(0)
                    f.setBold(on)
                    it.setFont(0, f)
                    text = it.text(0).removesuffix(DOT)
                    it.setText(0, text + DOT if on and self.edited and kind == "mine" else text)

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

    def set_pedal(self, ok, slots=None, note=""):
        self.pedal_ok, self.pedal_note = ok, note or tr("Looking for the pedal…")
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
                QMessageBox.information(self, tr("That file is broken"), f"{Path(data).name}: {err}")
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
            ren = menu.addAction(tr("Rename…"))
            dup = menu.addAction(tr("Duplicate"))
            rem = menu.addAction(tr("Delete…"))
            for act in (ren, dup):                       # both have to read the file
                act.setEnabled(not it.data(0, DATA + 1))
            menu.addSeparator()
            folder = menu.addAction(tr("Show folder"))
            picked = menu.exec(self.viewport().mapToGlobal(pos))
            if picked is ren:
                name, ok = QInputDialog.getText(self, tr("Rename"), tr("New name (up to {n} letters):", n=NAME_MAX), QLineEdit.Normal, library._entry(path).name)
                if ok and name.strip():
                    self.renamed.emit(str(path), str(library.rename(path, name)))
                    self.changed.emit()
                    self.refresh()
            elif picked is dup:
                library.duplicate(self.folder, path)
                self.changed.emit()
                self.refresh()
            elif picked is rem:
                if QMessageBox.question(self, tr("Delete"), tr("Delete “{name}” from My effects?", name=path.stem)) == QMessageBox.Yes:
                    library.delete(path)
                    self.changed.emit()
                    self.refresh()
            elif picked is folder:
                self.show_folder()
        elif it is not None and it.data(0, KIND) == "slot":
            slot = it.data(0, DATA)
            if self.slots.get(slot) is not None:
                rem = menu.addAction(tr("Take off the pedal…"))
                if menu.exec(self.viewport().mapToGlobal(pos)) is rem:
                    self.empty_slot.emit(slot)
        else:
            folder = menu.addAction(tr("Show folder"))
            if menu.exec(self.viewport().mapToGlobal(pos)) is folder:
                self.show_folder()

    def show_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))


IDEAS = (("Swirly phaser", "a slow swirling phaser with a rate knob"),
         ("Lo-fi echo", "a dark, worn tape echo with a wobble"),
         ("Pumping tremolo", "a tremolo in time with the tempo"),
         ("Octave fuzz", "a nasty fuzz with a ring modulator edge"),
         ("Ambient wash", "a huge shimmering reverb that ducks while I play"),
         ("Surprise me", "something unusual and playable that I would not think of myself"))
CHATBOTS = (("ChatGPT", "https://chatgpt.com/"), ("Claude", "https://claude.ai/new"), ("Gemini", "https://gemini.google.com/app"))


class JsonWindow(QDialog):
    """The open effect as text, to read, copy or change. `text` is empty for an effect that is not finished: there is no recipe yet."""
    loaded = Signal(object)                          # what Apply loaded (ai.PasteResult)

    def __init__(self, parent, name: str, text: str):
        super().__init__(parent)
        self.setWindowTitle(tr("{name} as JSON", name=name))
        self.setModal(True)                          # the builder behind must not change under the text
        self.resize(860, min(680, parent.window().height() - 40))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)
        hint = (tr("The effect as text. Change it and press Apply to load it into the builder (Undo takes it back). “in” and “out” are the numbers "
                   "of the cables; 0 is the guitar and the output. Blocks are counted from 0.") if text else
                tr("Finish the effect first: there is nothing to show yet. Or paste the JSON of an effect here and press Apply."))
        self.hint = label(hint, role="small")
        lay.addWidget(self.hint)
        self.text = QPlainTextEdit()
        self.text.setStyleSheet(f"QPlainTextEdit {{ font-family: '{QFontDatabase.systemFont(QFontDatabase.FixedFont).family()}'; font-size: 12px; }}")
        self.text.setPlaceholderText(tr("The effect's JSON"))
        self.text.setPlainText(text)
        lay.addWidget(self.text, 1)
        self.error_card = Card()
        self.error_card.layout().setContentsMargins(14, 12, 14, 14)
        self.error_card.body.setSpacing(8)
        self.error_card.body.addWidget(label(tr("Not applied. The effect is as it was."), role="strong"))
        self.errors = QPlainTextEdit()
        self.errors.setReadOnly(True)
        self.errors.setFixedHeight(112)
        self.error_card.body.addWidget(self.errors)
        self.error_card.set_warn(True)
        self.error_card.hide()
        lay.addWidget(self.error_card)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.copy_btn = QPushButton(tr("Copy"))
        self.copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.text.toPlainText()))
        row.addWidget(self.copy_btn)
        row.addStretch(1)
        close = QPushButton(tr("Close"))
        close.clicked.connect(self.reject)
        row.addWidget(close)
        self.apply_btn = QPushButton(tr("Apply"))
        self.apply_btn.setProperty("primary", True)
        self.apply_btn.clicked.connect(self.apply)
        row.addWidget(self.apply_btn)
        lay.addLayout(row)
        for b in (self.copy_btn, close, self.apply_btn):
            b.setAutoDefault(False)
        self.text.textChanged.connect(self._typed)
        self._typed()

    def _typed(self):
        some = bool(self.text.toPlainText().strip())
        self.copy_btn.setEnabled(some)
        self.apply_btn.setEnabled(some)

    def apply(self):
        res = ai.load_pasted(self.text.toPlainText(), edit=True)
        if res.ok:
            self.loaded.emit(res)
            self.accept()
        else:
            self.errors.setPlainText("\n".join(f"{i + 1}. {shown(e)}" for i, e in enumerate(res.errors)) or tr("No effect was found in the text."))
            self.error_card.show()


class AskAiWindow(QDialog):
    """Non-modal: stays open while the person is in the browser and through retries."""
    loaded = Signal(object)                          # the Graph that was pasted

    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.setWindowTitle(tr("Ask an AI to make an effect"))
        self.setModal(False)
        self.setMinimumSize(560, 620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        lay.setSpacing(10)

        def step(title, hint=""):
            card = Card()
            card.layout().setContentsMargins(14, 12, 14, 14)
            card.body.setSpacing(8)
            card.body.addWidget(label(title, role="strong"))
            if hint:
                card.body.addWidget(label(hint, role="small"))
            return card

        # ---- 1: what
        card = step(tr("1.  Tell a chatbot what you want"))
        self.what = QLineEdit()
        self.what.setPlaceholderText(tr("What should it do? (optional)"))
        self.what.setClearButtonEnabled(True)
        card.body.addWidget(self.what)
        chips = QGridLayout()
        chips.setSpacing(6)
        for k, (name, text) in enumerate((tr(name), tr(text)) for name, text in IDEAS):
            b = QPushButton(name)
            b.setToolTip(text)
            b.setStyleSheet("QPushButton { padding: 4px 8px; font-size: 12px; border-radius: 11px; }")
            b.clicked.connect(lambda _=False, t=text: self.what.setText(t))
            chips.addWidget(b, k // 3, k % 3)
        card.body.addLayout(chips)
        lay.addWidget(card)

        # ---- 2: hand it over
        card = step(tr("2.  Give the prompt to a chatbot"), tr("Paste it there and send it. The answer is a block of text starting with { ."))
        row = QHBoxLayout()
        row.setSpacing(6)
        self.copy_btn = QPushButton(tr("Copy prompt"))
        self.copy_btn.setProperty("primary", True)
        self.copy_btn.clicked.connect(self.copy_prompt)
        row.addWidget(self.copy_btn)
        row.addStretch(1)
        row.addWidget(label(tr("Copy and open"), role="small", wrap=False))
        self.bot_buttons = {}
        for name, url in CHATBOTS:
            b = QPushButton(name)
            b.setStyleSheet("QPushButton { padding: 6px 10px; }")
            b.clicked.connect(lambda _=False, url=url: self.copy_and_open(url))
            self.bot_buttons[name] = b
            row.addWidget(b)
        card.body.addLayout(row)
        self.copied = label("", role="small")
        self.copied.hide()
        card.body.addWidget(self.copied)
        lay.addWidget(card)

        # ---- 3: the answer
        card = step(tr("3.  Bring its answer back"))
        self.paste = QPlainTextEdit()
        self.paste.setPlaceholderText(tr("Paste the whole answer. Extra words around it are fine."))
        self.paste.setMinimumHeight(80)
        card.body.addWidget(self.paste, 1)
        row = QHBoxLayout()
        self.status = label("", role="small")
        row.addWidget(self.status, 1)
        self.paste_btn = QPushButton(tr("Paste and load"))
        self.paste_btn.setProperty("primary", True)
        self.paste_btn.setToolTip(tr("Takes the answer from the clipboard and loads it"))
        self.paste_btn.clicked.connect(self.paste_and_load)
        row.addWidget(self.paste_btn)
        self.load_btn = QPushButton(tr("Load effect"))
        self.load_btn.clicked.connect(self.load)
        self.paste.textChanged.connect(lambda: self.load_btn.setEnabled(bool(self.paste.toPlainText().strip())))
        self.load_btn.setEnabled(False)
        row.addWidget(self.load_btn)
        card.body.addLayout(row)
        lay.addWidget(card, 1)

        # ---- only after a failed load
        self.error_card = step(tr("It did not load. Tell the chatbot what was wrong"))
        self.error_card.set_warn(True)
        self.errors = QPlainTextEdit()
        self.errors.setReadOnly(True)
        self.errors.setMaximumHeight(96)
        self.error_card.body.addWidget(self.errors)
        row = QHBoxLayout()
        row.addStretch(1)
        self.copy_err = QPushButton(tr("Copy errors for the AI"))
        self.copy_err.clicked.connect(self.copy_errors)
        row.addWidget(self.copy_err)
        self.error_card.body.addLayout(row)
        lay.addWidget(self.error_card)
        for b in self.findChildren(QPushButton):         # Enter in the text field must not press a button (it picked the first idea)
            b.setAutoDefault(False)
        self._result, self._copied_prompt = None, None
        self._show_errors(False)

    def showEvent(self, e):
        super().showEvent(e)
        self.what.setFocus()

    def _show_errors(self, on):
        self.error_card.setVisible(on)

    def prompt(self) -> str:
        return ai.prompt(self.what.text())

    def copy_prompt(self):
        text = self.prompt()
        QGuiApplication.clipboard().setText(text)
        self._copied_prompt = text
        self.copied.setText(tr("✓  Prompt copied. Paste it into a chatbot."))
        self.copied.setStyleSheet(f"color:{C['ok']}")
        self.copied.show()

    def copy_and_open(self, url):
        self.copy_prompt()
        QDesktopServices.openUrl(QUrl(url))

    def paste_and_load(self):
        text = QGuiApplication.clipboard().text()
        if "{" not in text or text == self._copied_prompt:
            self.status.setText(tr("Copy the chatbot's answer first: there is none on the clipboard."))
            return
        self.paste.setPlainText(text)
        self.load()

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
        self.errors.setPlainText("\n".join(f"{i + 1}. {shown(e)}" for i, e in enumerate(res.errors)) or tr("No effect was found in the text."))
        self._show_errors(True)
        self.status.setText("")
        return res

    def copy_errors(self):
        if self._result is not None:
            QGuiApplication.clipboard().setText(self._result.errors_for_ai())
            self.status.setText(tr("Copied. Paste it into the same chat."))
