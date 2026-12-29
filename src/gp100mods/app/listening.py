"""Where the player listens: the one choice that decides where the guitar and everything the app plays is heard. Every page asks here
(`Studio.place`), and only the panel of the sound button (volume.SoundPanel) changes it."""
from __future__ import annotations

from PySide6.QtCore import QObject, QTimer, Signal

from gp100mods.i18n import tr
from gp100mods.music import audio

from .sound_buffers import FAST
from .widgets import app_settings

PEDAL, HERE, OTHER = "pedal", "computer", "interface"        # the pedal's jacks; this computer, over USB; the jacks go into another interface
WHERE, OUTPUT, OUTPUT_NAME, GUITAR = "sound/where", "sound/output_{}", "sound/output_name_{}", "sound/guitar"      # GUITAR: it was on last time


class Listening(QObject):
    changed = Signal()                                        # sounds that play have to move

    def __init__(self, computer=None, parent=None):
        super().__init__(parent)
        self.computer = computer
        s = app_settings()
        self.where = s.value(WHERE, "", str)
        if self.where not in self.choices():                  # never chosen: what 0.6.0 had in its App settings
            self.where = OTHER if s.value("practice/output", "", str) == "system" else PEDAL
        self.chosen = {w: (s.value(OUTPUT.format(w), "", str), s.value(OUTPUT_NAME.format(w), "", str)) for w in (HERE, OTHER)}      # "" = the system's
        self._outputs, self.default = None, None
        self._way = None
        if computer is not None:
            computer.changed.connect(self._computer_changed)

    def choices(self) -> tuple:
        return (PEDAL, HERE, OTHER) if self.computer is not None and self.computer.POSSIBLE else (PEDAL, OTHER)

    # ---- the outputs of this computer
    @property
    def outputs(self) -> list:
        """[(the system's name, what people call it)], as they were when somebody looked last."""
        if self._outputs is None:
            self.look()
        return self._outputs

    def look(self) -> bool:
        """What is plugged in now. True, and `changed` a moment later, if that moves a sound."""
        before = self._outputs, self.default
        self._outputs, default = audio.outputs(), audio.default_output()
        if default in dict(self._outputs) or not (self.computer is not None and self.computer.on):
            self.default = default                            # else the pedal only passes for the default (fast_windows)
        if before[0] is None or before == (self._outputs, self.default):
            return False
        QTimer.singleShot(0, self, self.changed.emit)         # later: the one who asks is about to play
        return True

    def device(self) -> str:
        """The chosen output if it is there, "" = the system's own choice."""
        id_ = self.chosen.get(self.where, ("", ""))[0]
        return id_ if id_ and id_ in dict(self.outputs) else ""

    def missing(self) -> str:
        """The name of the chosen output if it is not plugged in."""
        id_, name = self.chosen.get(self.where, ("", ""))
        return (name or id_) if id_ and not self.device() else ""

    def name(self) -> str:
        """Where it is heard, for people."""
        if self.where == PEDAL:
            return tr("Pedal")
        return dict(self.outputs).get(self.device() or self.default) or tr("Computer")

    # ---- for those who play
    def _fast(self) -> bool:
        """The headphones belong to the process that plays the guitar; it brings along what goes to the system's default output."""
        c = self.computer
        return c is not None and c.on and c.buffers.mode == FAST and c.state.get("fast") != "no"

    def way(self) -> tuple:
        """Changes when a sound has to move. Costs nothing, unlike `output`."""
        return self.where, "" if self.where == PEDAL else self.device(), self._fast()

    def output(self) -> str | None:
        """The system's name of the output for everything the app plays, None = the system's own choice."""
        if self.where == PEDAL:
            return audio.pedal_output()
        self.look()
        return (not self._fast() and self.device()) or audio.default_output()

    # ---- the player's choice
    def choose(self, where: str):
        self.where = where
        app_settings().setValue(WHERE, where)
        if where == HERE:
            self.turn_on()
        elif self.computer is not None:
            self.computer.stop()
        self._tell()

    def choose_output(self, id_: str):
        if self.where == PEDAL:
            return
        name = dict(self.outputs).get(id_, "")
        self.chosen[self.where] = id_, name
        s = app_settings()
        s.setValue(OUTPUT.format(self.where), id_)
        s.setValue(OUTPUT_NAME.format(self.where), name)
        if self.where == HERE and self.computer is not None and self.computer.output != self.device():
            self.computer.output = self.device()
            self.computer.restart()
        self._tell()

    def turn_on(self):
        """The guitar on this computer."""
        app_settings().setValue(GUITAR, True)
        self.look()
        if not self.computer.on:
            self.computer.output = self.device()
            self.computer.start()

    def turn_off(self):
        app_settings().setValue(GUITAR, False)
        self.computer.stop()

    def resume(self) -> bool:
        """After the start of the app: the guitar as it was left. False = the pedal is not there yet, ask again."""
        if self.where != HERE or self.computer.on or not app_settings().value(GUITAR, False, type=bool):
            return True
        if not audio.pedal_is_here():
            return False
        self.turn_on()
        return True

    def _computer_changed(self):
        """Twice a second while the guitar plays here."""
        if self.where == HERE and self.way() != self._way:
            self._tell()

    def _tell(self):
        self._way = self.way()
        self.changed.emit()
