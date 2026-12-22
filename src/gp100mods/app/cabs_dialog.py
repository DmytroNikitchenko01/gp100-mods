"""Cab IRs: the user's own cabinet impulse responses (.wav files) stored in the pedal's 20 user cab slots."""
from __future__ import annotations

from PySide6.QtWidgets import QPushButton

from .slot_dialog import SlotDialog


class CabsDialog(SlotDialog):
    """Lists the pedal's user cab slots; Upload converts a .wav here (no extra tools) and sends it to the chosen slot."""
    TITLE, ADD, SLOTS, WIDTH, LIST_HEIGHT = "Cab IRs", "Upload .wav file…", 20, 480, 400
    INTRO = ("Load your own cabinet impulse responses (.wav) onto the pedal, then pick them by name in a Cabinet effect "
             "(they are User 01 to User 20 on the pedal's own list).\nAny sample rate works; only the first 23 ms are used.")
    CHOOSE, FILTER, REPLACE = "Choose an impulse response", "WAV files (*.wav);;All files (*)", "Replace cab IR"
    NAME_TITLE, NAME_QUESTION, NAME_DEFAULT, NAME_LENGTH = ("Cab name", "Name shown on the pedal and in the app (up to 16 characters):",
                                                            "Cab IR", 16)

    def __init__(self, page, parent=None, path=None):
        super().__init__(page, page.worker.cabsLoaded, page._loadCabs, path, parent)

    def slot_button(self):
        self.rename_btn = QPushButton("Rename")
        self.rename_btn.clicked.connect(self._rename)
        return self.rename_btn

    def send(self, slot, path, name):
        self.page._addCab.emit(slot, path, name)

    def _rename(self):
        row = self.list.currentRow()
        if row < 0 or self.slots[row] is None or self.busy:
            return
        name = self._ask_name("Rename cab", self.slots[row]["name"])
        if name and self.pedal_ok:
            self._start("Renaming...")
            self.page._renameCab.emit(row, name)
