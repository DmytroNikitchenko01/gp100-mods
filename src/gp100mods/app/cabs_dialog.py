"""Cab IRs: the user's own cabinet impulse responses (.wav files) stored in the pedal's 20 user cab slots."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QPushButton

from gp100mods.editor.protocol import CAB_DELETE_PROTOCOL
from gp100mods.i18n import tr

from .ready_cabs import FOLDER, ReadyCabsDialog
from .slot_dialog import SlotDialog


class CabsDialog(SlotDialog):
    """Lists the pedal's user cab slots; Upload converts a .wav here (no extra tools) and sends it to the chosen slot."""
    TITLE, ADD, SLOTS, WIDTH, LIST_HEIGHT = tr("Cab IRs"), tr("Upload .wav file…"), 20, 480, 400
    INTRO = tr("Load your own cabinet impulse responses (.wav) onto the pedal, then pick them by name in a Cabinet effect "
               "(they are User 01 to User 20 on the pedal's own list).\nAny sample rate works; only the first 23 ms are used.")
    CHOOSE, FILTER, REPLACE = tr("Choose an impulse response"), tr("WAV files (*.wav);;All files (*)"), tr("Replace cab IR")
    NAME_TITLE, NAME_QUESTION, NAME_DEFAULT, NAME_LENGTH = (tr("Cab name"), tr("Name shown on the pedal and in the app (up to 16 characters):"),
                                                            "Cab IR", 16)

    def __init__(self, page, parent=None, path=None):
        super().__init__(page, page.worker.cabsLoaded, page._loadCabs, path, parent)
        self.ready_btn = QPushButton(tr("Ready-made…"))
        self.ready_btn.setToolTip(tr("Cabinets that come with the app"))
        self.ready_btn.clicked.connect(self._ready)
        self.buttons.insertWidget(1, self.ready_btn)
        self._enable()

    def _enable(self):
        super()._enable()
        if hasattr(self, "ready_btn"):                      # the list is filled before the button is there
            self.ready_btn.setEnabled(self.pedal_ok and not self.busy)

    def _ready(self):
        if self.busy or not self.pedal_ok:
            return
        dialog = ReadyCabsDialog(self.slots, self)
        if dialog.exec() == QDialog.Accepted and self.pedal_ok:
            self._send_several([(str(FOLDER / c["file"]), c["name"]) for c in dialog.chosen()])

    def slot_buttons(self):
        self.rename_btn = QPushButton(tr("Rename"))
        self.rename_btn.clicked.connect(self._rename)
        self.del_btn = QPushButton(tr("Remove"))
        self.del_btn.clicked.connect(self._remove)
        if self.page.protocol < CAB_DELETE_PROTOCOL:
            self.del_btn.hide()                             # this firmware cannot empty a slot
        return [self.rename_btn, self.del_btn]

    def send(self, slot, path, name):
        self.page._addCab.emit(slot, path, name)

    def _remove(self):
        row = self.list.currentRow()
        if row < 0 or self.slots[row] is None or self.busy:
            return
        if self._ask(tr("Remove cab IR"), tr("Remove “{name}” from the pedal? Presets that use slot {slot} will be silent.",
                                           name=self.slots[row]["name"], slot=row + 1)) and self.pedal_ok:
            self._start(tr("Removing..."))
            self.page._deleteCab.emit(row)

    def _rename(self):
        row = self.list.currentRow()
        if row < 0 or self.slots[row] is None or self.busy:
            return
        name = self._ask_name(tr("Rename cab"), self.slots[row]["name"])
        if name and self.pedal_ok:
            self._start(tr("Renaming..."))
            self.page._renameCab.emit(row, name)
