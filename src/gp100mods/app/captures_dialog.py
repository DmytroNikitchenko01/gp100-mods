"""NAM captures: the user's own amp captures (.nam files) stored on the pedal, played by the NAM block's Capture knob."""
from __future__ import annotations

from PySide6.QtWidgets import QPushButton

from gp100mods.i18n import tr

from .slot_dialog import SlotDialog


class CapturesDialog(SlotDialog):
    """Lists the pedal's capture slots; Add converts a .nam file here (no extra tools) and sends it to the chosen slot."""
    TITLE, ADD, SLOTS, WIDTH, LIST_HEIGHT = tr("NAM captures"), tr("Add .nam file…"), 10, 460, 330
    INTRO = tr("Load your own Neural Amp Modeler captures (.nam) onto the pedal, then pick them with the Capture knob of a NAM effect.\n"
               "Only A2 captures work (older NAM captures do not). The pedal keeps 10.")
    CHOOSE, FILTER, REPLACE = tr("Choose a NAM capture"), tr("NAM captures (*.nam);;All files (*)"), tr("Replace capture")
    NAME_TITLE, NAME_QUESTION, NAME_DEFAULT, NAME_LENGTH = (tr("Capture name"), tr("Name shown on the pedal (up to 24 characters):"),
                                                            "Capture", 24)

    def __init__(self, page, parent=None, path=None):
        super().__init__(page, page.worker.capturesLoaded, page._loadCaptures, path, parent)

    def slot_buttons(self):
        self.del_btn = QPushButton(tr("Remove"))
        self.del_btn.clicked.connect(self._remove)
        return [self.del_btn]

    def send(self, slot, path, name):
        self.page._addCapture.emit(slot, path, name)

    def _remove(self):
        row = self.list.currentRow()
        if row < 0 or self.slots[row] is None or self.busy:
            return
        if self._ask(tr("Remove capture"), tr("Remove “{name}” from the pedal? Presets that use slot {slot} will be silent.",
                                           name=self.slots[row]["name"], slot=row + 1)) and self.pedal_ok:
            self._start(tr("Removing..."))
            self.page._deleteCapture.emit(row)
