"""The sound button at the end of the bar, and its panel: where the player listens, the output of this computer, and every volume.
This is the only place for all of that; the pages have no settings of their own for it."""
from __future__ import annotations

import time

from PySide6.QtCore import QPoint, QTimer, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from gp100mods.i18n import tr

from .editor_widgets import Switch
from .learn_widgets import Segments
from .level_meter import LevelMeter
from .listening import HERE, OTHER, PEDAL
from .sound_buffers import FAST
from .theme import C
from .widgets import NoWheelComboBox, NoWheelSlider, label

PEDAL_MS = 4            # from the string to the USB cable: converter, two blocks of 64 samples, the USB buffer. Computed, not measured

MASTER_SEND_MS = 60     # a moved MASTER slider: sent at most this often
MASTER_REST_S = 1.5     # after a move, answers of the pedal that may be older than it are not shown
LOOK_MS = 2000          # while the panel is open: outputs that are plugged in or taken away
NAME_WIDTH = 170

SAYS = {PEDAL: tr("Headphones or an amp are plugged into the pedal. The app sends metronome and tabs there too."),
        HERE: tr("The pedal is your USB sound card: the guitar, drums and tabs all play on this computer."),
        OTHER: tr("The pedal's jacks go into an interface or mixer. The app plays only drums and tabs there, so you never hear the guitar twice.")}


class SoundButton(QPushButton):
    """Says where everything is heard. `resized`: its text has another length now."""
    resized = Signal()

    def __init__(self):
        super().__init__()
        self.setCheckable(True)                               # its icon: a loudspeaker, crossed out while the guitar is off
        self.setProperty("side", True)
        self.setCursor(Qt.PointingHandCursor)
        self.full, self.short, self.shown, self.wordless = "", "", False, False

    def say(self, full: str, short: str, on: bool, tip: str):
        self.setChecked(on)
        self.setToolTip(tip)
        self.setAccessibleName(full)
        if (full, short) != (self.full, self.short):
            self.full, self.short = full, short
            self._write()
            self.resized.emit()

    def set_narrow(self, short: bool, wordless: bool):
        self.shown, self.wordless = short, wordless
        self._write()

    def _write(self):
        text = self.short if self.shown else self.full
        self.setText("" if self.wordless else self.fontMetrics().elidedText(text, Qt.ElideRight, NAME_WIDTH + (0 if self.shown else 60)))


class GuitarLight(QWidget):
    """The guitar's level in the bar, on every page: CLIP in red while the pedal cuts the tops off. A click opens the volumes."""
    clicked, resized = Signal(), Signal()
    CUT_S = 5.0                                               # longer than in the panel: the player looks at the strings

    def __init__(self):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.word, self.meter = label(tr("Guitar"), role="small", wrap=False), LevelMeter(self.CUT_S)
        self.word.setAlignment(Qt.AlignCenter)
        self.meter.setFixedWidth(64)
        self.word.setFixedWidth(64)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        column.addStretch(1)
        column.addWidget(self.word)
        column.addWidget(self.meter)
        column.addStretch(1)
        self.meter.cutChanged.connect(self._show_cut)
        self.hide()

    def _show_cut(self, cut: bool):
        self.word.setText(tr("CLIP") if cut else tr("Guitar"))
        self.word.setStyleSheet(f"color:{C['danger']}; font-weight:700" if cut else "")

    def show_for(self, playing: bool):
        if not playing:
            self.meter.clear()
        if playing == self.isHidden():
            self.setVisible(playing)
            self.resized.emit()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


class Level(QWidget):
    """One volume: its name, what it is, the slider and its number."""

    def __init__(self, name: str, what: str, slider, below: QWidget | None = None):
        super().__init__()
        self.slider = slider
        slider.setFixedSize(26, 120)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        self.name, self.what, self.number = label(name, wrap=False), label(what, role="small", wrap=False), label("", role="small", wrap=False)
        for w in (self.name, self.what, slider, self.number):
            column.addWidget(w, 0, Qt.AlignHCenter)
        if below is not None:
            column.addWidget(below, 0, Qt.AlignHCenter)
        column.addStretch(1)
        self.number.setAlignment(Qt.AlignCenter)
        self.number.setMinimumWidth(30)
        slider.valueChanged.connect(self.show_number)
        self.show_number()

    def show_number(self, _=None):
        self.number.setText(str(self.slider.value()) if self.slider.isEnabled() else "–")


class SoundPanel(QFrame):
    """It lies over the page and stays open, like the list of rhythms. `beat` is the BeatBar, whose volume has its place here."""
    masterMoved = Signal(int)
    pedalOutputs = Signal()                                   # the pedal's own output settings are wanted
    opened = Signal()
    W = 640

    def __init__(self, studio, beat=None, parent=None):
        super().__init__(parent)
        self.studio, self.computer, self.listening = studio, studio.computer, studio.place
        self.setObjectName("card")
        self.setFocusPolicy(Qt.ClickFocus)
        self.button = SoundButton()
        self.button.clicked.connect(self._clicked)
        self.light = GuitarLight()
        self.light.clicked.connect(self._clicked)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 14, 20, 14)
        column.setSpacing(10)
        row = QHBoxLayout()
        row.addWidget(label(tr("Where do you listen?"), role="h2", wrap=False), 1)
        close = QPushButton("✕")
        close.setProperty("help", True)
        close.setToolTip(tr("Close"))
        close.setAccessibleName(tr("Close"))
        close.clicked.connect(self.hide)
        row.addWidget(close)
        column.addLayout(row)
        names = {PEDAL: tr("On the pedal"), HERE: tr("On this computer"), OTHER: tr("Through another interface")}
        self.where = Segments([(w, names[w]) for w in self.listening.choices()], self.listening.where)
        self.where.row.addStretch(1)
        self.where.changed.connect(self.listening.choose)
        column.addWidget(self.where)
        self.says = label("", role="small")
        self.says.setMinimumHeight(2 * self.says.fontMetrics().lineSpacing() + 4)            # one line or two: nothing below moves
        self.says.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        column.addWidget(self.says)

        self.output_row = QWidget()
        row = QHBoxLayout(self.output_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(label(tr("Output"), wrap=False))
        self.output = NoWheelComboBox()
        self.output.setAccessibleName(tr("Output of this computer"))
        self.output.setSizeAdjustPolicy(NoWheelComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.output.activated.connect(lambda i: self.listening.choose_output(self.output.itemData(i)))
        row.addWidget(self.output, 1)
        column.addWidget(self.output_row)
        self.problem = label("", role="small")
        self.problem.setObjectName("warning")
        column.addWidget(self.problem)
        line = QFrame()
        line.setObjectName("line")
        column.addWidget(line)

        # ---- the volumes
        self.guitar = self._slider(tr("Volume of the guitar on this computer"), self.computer.volume if self.computer else 0,
                                   lambda v: self.computer.set_volume(v))
        self.guitar_on = Switch()
        self.guitar_on.setAccessibleName(tr("Guitar on this computer"))
        self.guitar_on.setToolTip(tr("Plays the guitar on this computer. The app starts the way you left it. To hear the effects, the pedal must record Effect (Global > USB Audio)"))
        self.guitar_on.clicked.connect(self._switch)
        self.music = self._slider(tr("Volume of tabs, practice, examples and the Effect builder's riff"), studio.percent(), studio.set_volume)
        self.others = self._slider(tr("Volume of the other programs. In the middle: as they are, all the way up: 12 dB louder."),
                                   self.computer.buffers.others if self.computer else 0, lambda v: self.computer.set_others(v))
        self.master = self._slider(tr("Master"), 0, self._master_moved)
        self.master.setRange(0, 99)
        self.guitar_level = Level(tr("Guitar"), tr("the pedal's sound"), self.guitar, self.guitar_on)
        self.meter = LevelMeter()                             # how loud the pedal sends the guitar, with a lamp for cut tops
        self.meter.setFixedWidth(72)
        column_of = self.guitar_level.layout()
        column_of.insertWidget(column_of.indexOf(self.guitar_on), self.meter, 0, Qt.AlignHCenter)
        self.meter.cutChanged.connect(self._show_cut)
        if self.computer is not None:
            self.computer.level.connect(self.meter.show_level)
            self.computer.level.connect(self.light.meter.show_level)
        self.others_level = Level(tr("Other programs"), tr("browser, player"), self.others)
        self.master_level = Level(tr("Pedal"), "", self.master)
        self.levels = [self.guitar_level, Level(tr("Music"), tr("tabs, examples"), self.music)]
        if beat is not None:
            self.levels.append(Level(tr("Drums"), tr("and metronome"), beat.volume))
        self.levels += [self.others_level, self.master_level]
        row = QHBoxLayout()
        row.setSpacing(6)
        for level in self.levels:
            row.addWidget(level, 1)
        column.addLayout(row)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.delay = label("", role="small", wrap=False)
        self.more = self._link(tr("Delay and buffers…"), self._open)
        row.addWidget(self.delay)
        row.addWidget(self.more)
        row.addStretch(1)
        self.outputs_btn = self._link(tr("Pedal output settings…"), self.pedalOutputs.emit)
        self.outputs_btn.setToolTip(tr("What the pedal's jacks and headphones play: sides, balance and equalizer"))
        row.addWidget(self.outputs_btn)
        column.addLayout(row)

        self.phones, self.master_at = True, 0.0
        self.master_timer = QTimer(self)
        self.master_timer.setSingleShot(True)
        self.master_timer.setInterval(MASTER_SEND_MS)
        self.master_timer.timeout.connect(lambda: self.masterMoved.emit(self.master.value()))
        self.show_phones(False)
        self.show_master(None)
        self.looking = QTimer(self)
        self.looking.setInterval(LOOK_MS)
        self.looking.timeout.connect(self._look)
        self.hide()
        self.listening.changed.connect(self._show)
        if self.computer is not None:
            self.computer.changed.connect(self._show)
            self.computer.volumeChanged.connect(self._show)
        studio.volumeChanged.connect(self._show)
        self._show()

    @staticmethod
    def _slider(name, value, moved):
        s = NoWheelSlider(Qt.Vertical)
        s.setRange(0, 100)
        s.setValue(value)
        s.setAccessibleName(name)
        s.setToolTip(name)
        s.valueChanged.connect(moved)
        return s

    def _show_cut(self, cut: bool):
        """The lamp of the guitar's level: the name of its column says it too."""
        self.guitar_level.name.setText(tr("CLIP") if cut else tr("Guitar"))
        self.guitar_level.name.setStyleSheet(f"color:{C['danger']}" if cut else "")

    @staticmethod
    def _link(text, call):
        b = QPushButton(text)
        b.setProperty("link", True)
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda _=False: call())
        return b

    # ---- the pedal's own volume
    def _master_moved(self, value):
        self.master_at = time.monotonic()
        self.master.setToolTip(self._master_tip(value))
        if not self.master_timer.isActive():
            self.master_timer.start()

    def _master_tip(self, value):
        if value is None:
            return tr("The pedal's own volume. It can be moved while the pedal is connected.")
        if self.phones:
            return tr("Phones on the pedal's screen: {value}. The volume of its headphone settings, which play now.", value=value)
        return tr("Master on the pedal's screen: {value}. The volume of its jacks, whose settings play now.", value=value)

    def show_phones(self, phones: bool):
        """The pedal keeps two volumes, for the jacks and for headphones; the slider moves the one that plays and has its name."""
        if phones == self.phones:
            return
        self.phones = phones
        self.master_level.what.setText(tr("its headphones") if phones else tr("its jacks"))
        self.master.setAccessibleName(tr("Phones") if phones else tr("Master"))
        self.master_timer.stop()                                        # a move meant for the other volume
        self.master_at = 0.0
        self.master.setToolTip(self._master_tip(self.master.value() if self.master.isEnabled() else None))

    def show_master(self, value):
        """What the pedal says: 0..99, None = not connected."""
        self.master.setEnabled(value is not None)
        self.master_level.show_number()
        if value is None:
            self.master_timer.stop()
        elif self.master.isSliderDown() or self.master_timer.isActive() or time.monotonic() - self.master_at < MASTER_REST_S:
            return
        else:
            self.master.blockSignals(True)
            self.master.setValue(value)
            self.master.blockSignals(False)
            self.master_level.show_number()
        self.master.setToolTip(self._master_tip(value))

    # ---- open and closed
    def _clicked(self):
        self.setVisible(not self.isVisible())
        self._show()                                          # the click has changed the button's look

    def showEvent(self, e):
        super().showEvent(e)
        self.opened.emit()
        self._look()
        self._show()
        self.looking.start()
        self.raise_()
        self.setFocus()                                       # for Escape; on a button it would look like a second choice

    def hideEvent(self, e):
        super().hideEvent(e)
        self.looking.stop()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.hide()
            self.button.setFocus()
        else:
            super().keyPressEvent(e)

    def place(self):
        """Above its button, at the right end."""
        over = self.parentWidget()
        if over is None or not self.button.isVisible():
            return
        self.setFixedSize(self.W, self.layout().totalHeightForWidth(self.W))
        at = self.button.mapTo(over, QPoint(self.button.width(), 0))
        self.move(max(0, min(at.x(), over.width()) - self.W), max(0, at.y() - self.height() - 14))

    def _look(self):
        self.listening.look()
        if not self.output.view().isVisible():                # somebody is choosing
            self._show()

    # ---- what it shows
    def _switch(self, on):
        if on:
            self.listening.turn_on()
        else:
            self.listening.turn_off()
        self._show()

    def _open(self):
        from .computer_sound import ComputerSoundDialog
        ComputerSoundDialog(self.computer, self.window()).exec()
        self._show()

    def _show_button(self):
        p, c = self.listening, self.computer
        silent = p.where == HERE and not c.on
        self.light.show_for(p.where == HERE and c.on)
        name = p.name()
        if silent:
            text = short = tr("Sound did not start") if c.error else tr("Guitar off")
            tip = c.error or tr("You listen on this computer ({output}), and the guitar is switched off. Click to switch it on.", output=name)
        else:
            text, short = tr("Listening: {output}", output=name), name
            tip = text + "\n" + tr("Click to choose where you listen, and for all volumes")
            if p.missing():
                tip = tr("{output} is not plugged in. Everything plays on the system's default output.", output=p.missing())
        self.button.say(text, short, not silent and not p.missing(), tip)

    def _show(self):
        self._show_button()
        if not self.isVisible():
            return
        p, c = self.listening, self.computer
        here = p.where == HERE
        self.where.set_value(p.where)
        self.says.setText(SAYS[p.where])
        self.output_row.setVisible(p.where != PEDAL)
        if p.where != PEDAL:
            self._list_outputs()
        problem = c.error if here and not c.on else ""
        if not problem and p.missing():
            problem = tr("{output} is not plugged in. Everything plays on the system's default output.", output=p.missing())
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        self.guitar_level.setVisible(here)
        self.others_level.setVisible(here and c.buffers.mode == FAST and c.state.get("fast") != "no")
        for w in (self.delay, self.more):
            w.setVisible(here)
        values = [(self.music, self.studio.percent())]
        if c is not None:
            values += [(self.guitar, c.volume), (self.others, c.buffers.others)]
        if here:
            self.guitar_on.setChecked(c.on)
            self.guitar.setEnabled(c.on)
            if not c.on:
                self.meter.clear()
            self.guitar_level.show_number()
            ms = c.delay()
            self.delay.setText(tr("Delay about {ms} ms", ms=ms + PEDAL_MS) if ms is not None else "")
        for slider, value in values:
            if slider.value() != value and not slider.isSliderDown():
                slider.blockSignals(True)
                slider.setValue(value)
                slider.blockSignals(False)
        for level in self.levels:
            level.show_number()
        self.place()

    def _list_outputs(self):
        p = self.listening
        default = dict(p.outputs).get(p.default)
        items = [("", tr("System default: {output}", output=default) if default else tr("System default"))]
        items += p.outputs
        chosen = p.chosen[p.where][0]
        if p.missing():
            items.append((chosen, tr("{output} (not plugged in)", output=p.missing())))
        if self.output.view().isVisible():
            return
        if items != [(self.output.itemData(i), self.output.itemText(i)) for i in range(self.output.count())]:
            self.output.clear()
            for id_, name in items:
                self.output.addItem(name, id_)
        self.output.setCurrentIndex(max(0, self.output.findData(chosen)))
