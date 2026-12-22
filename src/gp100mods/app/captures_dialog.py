"""NAM captures: the user's own amp captures (.nam files) stored on the pedal, played by the NAM block's Capture knob."""
from __future__ import annotations

from PySide6.QtWidgets import QPushButton

from .slot_dialog import SlotDialog


class CapturesDialog(SlotDialog):
    """Lists the pedal's capture slots; Add converts a .nam file here (no extra tools) and sends it to the chosen slot."""
    TITLE, ADD, SLOTS, WIDTH, LIST_HEIGHT = "NAM captures", "Add .nam file…", 10, 460, 330
    INTRO = ("Load your own Neural Amp Modeler captures (.nam) onto the pedal, then pick them with the Capture knob of a NAM effect.\n"
             "Only A2 captures work (older NAM captures do not). The pedal keeps 10.")
    CHOOSE, FILTER, REPLACE = "Choose a NAM capture", "NAM captures (*.nam);;All files (*)", "Replace capture"
    NAME_TITLE, NAME_QUESTION, NAME_DEFAULT, NAME_LENGTH = ("Capture name", "Name shown on the pedal (up to 24 characters):",
                                                            "Capture", 24)

    def __init__(self, page, parent=None, path=None):
        super().__init__(page, page.worker.capturesLoaded, page._loadCaptures, path, parent)

    def slot_button(self):
        self.del_btn = QPushButton("Remove")
        self.del_btn.clicked.connect(self._remove)
        return self.del_btn

    def send(self, slot, path, name):
        self.page._addCapture.emit(slot, path, name)

    def _remove(self):
        row = self.list.currentRow()
        if row < 0 or self.slots[row] is None or self.busy:
            return
        if self._ask("Remove capture", f"Remove “{self.slots[row]['name']}” from the pedal? Presets that use slot {row + 1} will be "
                                       "silent.") and self.pedal_ok:
            self._start("Removing...")
            self.page._deleteCapture.emit(row)
