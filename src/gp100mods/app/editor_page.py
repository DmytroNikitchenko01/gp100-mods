"""The "Editor" tab: change the current patch on an OpenGP100 pedal while you play. Edits go to the pedal at once; they are
only stored in its memory when you press "Save" (or thrown away with "Discard")."""
from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QItemSelectionModel, QSize, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QListWidgetItem, QMenu,
                               QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QLineEdit, QVBoxLayout, QWidget)

from gp100mods import finding
from gp100mods.editor import model, preset_file
from gp100mods.editor.history import History, copy, key
from gp100mods.editor.protocol import CAPTURE_PROTOCOL, EXPRESSION_PROTOCOL, FX_SLOT_PROTOCOL, INPUT_PROTOCOL, LIMITS_PROTOCOL, OUT_VOLUME, OUTPUTS_PROTOCOL, MIDI_SWITCH_PROTOCOL, MOMENTARY_PROTOCOL, PEDAL_VOLUME_PROTOCOL, PHONES, REMOTE_PROTOCOL, SAVED_LIMITS_PROTOCOL, SETTINGS_PROTOCOL, TUNER_PROTOCOL, USB_AUDIO_PROTOCOL
from gp100mods.i18n import tr, trn

from . import effect_icons
from .look import nav_icon
from .computer_sound import ComputerSound
from . import theme
from .level_dialog import LevelDialog
from .beat_bar import BeatBar, BeatPanel
from .riff_card import RiffCard
from .side_panels import SidePanels
from .spectrum_card import SpectrumCard
from .theme import C, family_color
from .add_effect_dialog import AddEffectDialog
from .editor_widgets import (FOOT_MODES, FOOT_TIPS, FOOTSWITCH_NAMES, FOOTSWITCH_TAGS, AddTile, ChainScroll, ChainStrip, ExpressionBox, FootswitchLine,
                             KnobGrid, NoWheelComboBox, Tile, make_control, release_focus)
from .editor_worker import NO_PEDAL, EditorWorker, real_connector
from .power import PowerCard
from .pedal_presets import PedalPresets
from .preset_marks import Nameless, PresetMarks, clean_tag
from .search_field import Nothing, SearchField
from .settings_dialog import AUTO, DEFAULT_MODE, FULLPOWER, FirstRunDialog
from .widgets import PEDAL_TEXT_HINT, Card, app_settings, ask_save_path, label, pedal_name_box

STAR = "★"
STEP_MS = 400                  # a knob that rests this long has made its step for Undo
PEDAL_SETTINGS = "pedal settings"        # who wants the connection: pedal_page.py
SEND_INTERVAL_MS = 25          # knob changes are merged and sent at most this often
STATE_MS = 100                 # how often the pedal is asked what a foot or a hand changed on it, while the preset is in view; firmware that
                               # says so by itself (hello["notices"]) is asked then, and else only every OTHER_S
PEDAL_MS, PEDAL_RESTS_MS, PEDAL_RESTS_S = 40, 100, 3.0   # how often it is asked where the expression pedal stands, only while a knob in view hangs on it;
                               # and how often after it stood still for so long
OTHER_S = 1.0                  # ... and for the drums, and for what plays while another page is in view
EDIT_S = .3                    # the worker answers in order, so a poll asked for this long after an edit knows of it
SHARE = 3                      # after an answer the pedal rests this many times as long as it took: other requests go first
POWER_MS = 1000                # how often the measured load is asked for (one point of the load graph)
RETRY_MS = 1500                # while the pedal is not found, look again this often
USB_LIMIT_BEFORE_0_8 = 45      # the recommended USB limit then: saved as it was, it means "recommended", not a choice
HIGH_WINDOW = 540              # height of the area under the chain from which the heel and toe knobs are stacked
POWER_AND_FREQUENCIES = 560                          # pixels under the chain that are enough for both cards and the knobs
SCROLL_BAR = 8                 # the width of a scroll bar (theme.py)
SLOW_RETRY_MS = 3000           # the same after a problem that the user has to solve first (another firmware, recovery mode)
SOUND_BAR = "sound bar"        # in _wanted_by
LAST_PRESET, SEEN = "home/last_preset", "home/opengp100_seen"        # settings, for the Home page


def _place(effect) -> int:
    """An effect as the number a list keeps."""
    return effect.family * 1000 + effect.index


def _file_name(name: str) -> str:
    return "".join(c if c not in '\\/:*?"<>|' else "_" for c in name).strip(" .")


class EditorPage(QWidget):
    _connect = Signal()
    _disconnect = Signal()
    _refresh = Signal()
    # commands that change one preset start with its position: the worker refuses them when the pedal has switched to another one
    _setParams = Signal(int, object)
    _setEnabled = Signal(int, int, bool)
    _replace = Signal(int, int, int, int)
    _save = Signal(int)
    _saveAs = Signal(int, int, str, str)
    _recall = Signal(int)
    _deletePreset = Signal(int, int, str)
    _deletePresets = Signal(int, object)
    _copyPresets = Signal(int, object, object)
    _readPresets = Signal(int, object)
    _insert = Signal(int, int, int, int)
    _remove = Signal(int, object)
    _addBlocks = Signal(int, object)
    _loadPatch = Signal(int, object)
    _applyPatch = Signal(int, object, bool)
    _setPedalVolume = Signal(int, object)
    _setVolumeBefore = Signal(int, bool)
    _expression = Signal(int, object)
    _looper = Signal(int, object)
    _movePresets = Signal(list, list)
    _factoryReset = Signal()
    _sync = Signal()
    _move = Signal(int, int, int)
    _newPatch = Signal(int)
    _setExpression = Signal(int, object, bool)
    _setFields = Signal(int, str, int, int)
    _setFootswitch = Signal(int, int, int)
    _setMidiSwitch = Signal(int, int, int)
    _loadCaptures = Signal()
    _loadDiagnostics = Signal()
    _setLimits = Signal(object)
    _pollState = Signal()
    _pollPedal = Signal()
    _setPedalOnKnobs = Signal(int, bool)
    _setMaster = Signal(int)
    _pollMaster = Signal()
    phonesPlay = Signal(bool)             # which of the pedal's two output settings plays: headphones or jacks
    masterChanged = Signal(object)        # the pedal's MASTER, 0..99; None = no pedal (or its firmware cannot tell)
    _addCapture = Signal(int, str, str)
    _deleteCapture = Signal(int)
    _loadCabs = Signal()
    _loadFx = Signal()
    _writeFx = Signal(int, bytes)
    _deleteFx = Signal(int)
    _usageFx = Signal(int)
    _addCab = Signal(int, str, str)
    _renameCab = Signal(int, str)
    _deleteCab = Signal(int)
    _dumpMemory = Signal(object, str)
    _setSettings = Signal(object)
    presetPlays = Signal(int, str)          # the preset the pedal plays, slot (0..) and name; also when it was changed on the pedal and on any page
    presetRemembered = Signal()             # the Home page shows the last one
    pedalState = Signal(bool, str)          # connected or not, and why not ("" = still looking): for the pages in _wanted_by
    dumpProgress = Signal(str, float)       # memory dump (Pedal settings page): what is read, 0..1
    dumpFinished = Signal(bytes, str)       # the .zip, or b"" and why not ("" = cancelled)
    _loadOutput = Signal(int)
    _setOutput = Signal(int, int, object)
    _selectOutput = Signal(int, int)
    _tuner = Signal(int, object)
    _loadTunings = Signal()
    _measurePresets = Signal(object, object, object)
    _tryKnobs = Signal(object, object, object)
    _writeLevels = Signal(object)
    _stop = Signal()
    updateRequested = Signal()              # the user wants the Update pedal page
    builderRequested = Signal()             # ... the Effect builder

    LOOKING = tr("Looking for the pedal…")
    UPDATING = tr("The pedal is being updated. Wait until this is finished.")
    CAPTURES_TIP = tr("NAM captures: load your own Neural Amp Modeler captures (.nam files) onto the pedal")
    OUTPUT_TIP = tr("Volume, balance, cabinet and Global EQ of the output jacks and of headphones: two sets, one plays")
    TUNER_TIP = tr("Tune with the pedal's own tuner, on this screen")
    RIFF_TIP = tr("Play a riff once: the computer repeats it through the effects while you turn the knobs")
    TOO_OLD = tr("Needs the newest OpenGP100 firmware (Firmware → Update pedal)")
    UPDATE_TAB = tr("Firmware → Update pedal")     # a message with these words gets the button that opens it (in every language)

    def __init__(self, connector=real_connector):
        super().__init__()
        self.cat = model.catalog()
        self.patch = None
        self.position = 0
        self.modified = False
        self.connected_ok = False
        self.selected = 0
        self.names = []
        self.pending_inserts = 0
        self.pending = {}                   # (block id, parameter index) -> value: knob changes that are not sent yet
        self.sent = {}                      # the same key -> how many sent changes the pedal has not answered yet
        self.knobs = {}                     # parameter index -> knob, switch or list (of the selected block)
        self.protocol = 0                   # what the pedal speaks (2 = chain + expression editing)
        self.max_blocks = model.FIXED_BLOCKS        # how many effects a preset of this pedal can hold
        self.trying = False                 # a connect attempt is running in the worker thread
        self.blocked = False                # the Update pedal page is writing to the pedal
        self._ask_mode = False              # the first start's question about USB audio still has to be asked
        self._wanted_by = set()             # others that need the pedal while they are shown (the effect builder, the Pedal settings page)
        self.dumping = False                # a memory dump holds the connection: no polls meanwhile
        self._dump_error = ""
        self.fields_edited = set()          # of "name", "level", "tempo": typed by the user and not sent yet
        self.removing = {}                  # block id -> its name, for the effects the pedal has been asked to remove
        self.history = History()            # the states of this preset, for Undo and Redo
        self.steps = []                     # "undo", "redo", "compare", "save": asked for and not begun
        self.stepping = False               # the pedal is on its way to another state
        self.step = None                    # to which one: "undo", "redo", "compare"
        self.comparing = False              # the saved version plays (A); history.now is the edited one (B)
        self.last_knob = None               # (block id, parameter index) of the last movement
        self.saved_key = None               # what that saved version is like
        self.saved = None                   # the preset as it is stored, once the page has seen it without changes; None = not known
        self.saved_sure = False             # ... and the pedal cannot have stored another one since: no other connection was between
        self.reconnected = False            # the next patch is the first one of this connection
        self.nameless = Nameless()
        self.labels = PresetMarks()         # favorites and tags
        self.only = None                    # the list shows only presets with this tag, or favorites (STAR)
        self.marks = set()                  # ids of the effects that are copied or removed together; empty = only the selected one
        self.clipboard = []                 # copied effects: (block, its expression links)
        self.opened = None                  # the preset from a file that is on its way to the pedal: (name, notes)
        self.after_save = None              # called once the pedal has said that it saved
        self.redraw = True                  # build the page again with the next patch, even if only values changed
        self.name_slot = -1                 # the preset whose name is in the name box
        self.pending_exp = None
        self.exp_knobs = ()
        self.exp_shown = None               # (block id, knob): the link whose heel and toe are shown, of an effect with several
        self.capture_names = None           # the pedal's 10 NAM capture slots: name or None (None list = not read yet)
        self.default_limits = self.cat.default_limits
        self._pedal_config = None
        self.usb_off_ids = set()             # ids of the blocks the pedal has switched off because USB audio streams

        self.computer = ComputerSound(self)  # plays the pedal's sound on this computer when the sidebar says so

        theme.changed.signal.connect(self._fill_presets)

        # -- thread
        self.thread = QThread(self)
        self.worker = EditorWorker(connector)
        self.worker.moveToThread(self.thread)
        for sig, slot in ((self._connect, self.worker.connect_pedal), (self._disconnect, self.worker.disconnect_pedal),
                          (self._refresh, self.worker.refresh), (self._setParams, self.worker.set_params),
                          (self._setEnabled, self.worker.set_enabled), (self._replace, self.worker.replace_block),
                          (self._save, self.worker.save), (self._saveAs, self.worker.save_as), (self._recall, self.worker.recall),
                          (self._deletePreset, self.worker.delete_preset), (self._deletePresets, self.worker.delete_presets),
                          (self._copyPresets, self.worker.copy_presets), (self._readPresets, self.worker.read_presets),
                          (self._insert, self.worker.insert_block), (self._remove, self.worker.remove_blocks),
                          (self._addBlocks, self.worker.add_blocks), (self._loadPatch, self.worker.load_patch), (self._applyPatch, self.worker.apply_patch), (self._sync, self.worker.sync), (self._stop, self.worker.stop),
                          (self._setPedalVolume, self.worker.set_pedal_volume), (self._setVolumeBefore, self.worker.set_volume_before),
                          (self._expression, self.worker.expression), (self._looper, self.worker.looper),
                          (self._movePresets, self.worker.move_presets), (self._factoryReset, self.worker.factory_reset),
                          (self._move, self.worker.move_block), (self._newPatch, self.worker.new_patch),
                          (self._setExpression, self.worker.set_expression), (self._setFields, self.worker.set_fields),
                          (self._setFootswitch, self.worker.set_footswitch), (self._setMidiSwitch, self.worker.set_midi_switch), (self._loadCaptures, self.worker.load_captures), (self._loadDiagnostics, self.worker.load_diagnostics), (self._setLimits, self.worker.set_dsp_limits), (self._pollState, self.worker.poll_state), (self._pollPedal, self.worker.poll_pedal), (self._setPedalOnKnobs, self.worker.set_pedal_on_knobs),
                          (self._addCapture, self.worker.add_capture), (self._deleteCapture, self.worker.delete_capture),
                          (self._loadFx, self.worker.load_fx), (self._writeFx, self.worker.write_fx), (self._deleteFx, self.worker.delete_fx),
                          (self._usageFx, self.worker.usage_fx), (self._dumpMemory, self.worker.dump_memory),
                          (self._loadCabs, self.worker.load_cabs), (self._addCab, self.worker.add_cab), (self._renameCab, self.worker.rename_cab),
                          (self._deleteCab, self.worker.delete_cab),
                          (self._loadOutput, self.worker.load_output), (self._setOutput, self.worker.set_output), (self._pollMaster, self.worker.poll_master),
                          (self._setMaster, self.worker.set_master),
                          (self._selectOutput, self.worker.select_output), (self._tuner, self.worker.tuner),
                          (self._loadTunings, self.worker.load_tunings), (self._measurePresets, self.worker.measure_presets), (self._tryKnobs, self.worker.try_knobs),
                          (self._writeLevels, self.worker.write_levels), (self._setSettings, self.worker.set_settings)):
            sig.connect(slot)
        w = self.worker
        w.connected.connect(self._on_connected)
        w.capturesLoaded.connect(self.captures_changed)
        w.cabsLoaded.connect(self.cabs_changed)
        w.fxLoaded.connect(self.fx_changed)
        w.diagnosticsLoaded.connect(self._on_diagnostics)
        w.stateLoaded.connect(self._on_state_poll)
        w.changedOnPedal.connect(self._on_pedal_change)
        w.pedalStands.connect(self._on_pedal_stands)
        w.menuLoaded.connect(self._on_menu)
        w.settingsLoaded.connect(self._on_settings)
        w.outputLoaded.connect(self._output_loaded)
        w.positionSeen.connect(self._position_seen)
        w.masterLoaded.connect(self._master_loaded)
        w.disconnected.connect(self._on_disconnected)
        w.searching.connect(self._on_searching)
        w.unavailable.connect(self._on_unavailable)
        w.patchLoaded.connect(self._on_patch)
        w.insertFinished.connect(self._insert_finished)
        w.namesLoaded.connect(self._on_names)
        w.slotNameLoaded.connect(self._on_slot_name)
        w.applied.connect(self._on_applied)
        w.refused.connect(self._on_refused)
        w.blocksRemoved.connect(self._on_removed)
        w.blocksAdded.connect(self._blocks_added)
        w.patchOpened.connect(self._patch_opened)
        w.synced.connect(self._synced)
        w.patchApplied.connect(self._applied_patch)
        w.failed.connect(self._on_failed)
        w.dumpStage.connect(self.dumpProgress)
        w.dumpDone.connect(self._on_dump_done)
        w.saved.connect(self._on_saved)                      # methods, not lambdas: a lambda would run in the worker's thread
        w.savedAs.connect(self._on_saved_as)
        w.presetDeleted.connect(self._on_preset_deleted)
        w.presetsMoved.connect(self._on_presets_moved)
        w.presetCopied.connect(self._on_preset_copied)
        w.presetsDone.connect(self._on_presets_done)
        w.presetsRead.connect(self._on_presets_read)
        self.thread.start()
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(SEND_INTERVAL_MS)
        self.timer.timeout.connect(self._flush)
        self.state_timer = QTimer(self)                      # the pedal's patch: footswitch presses show up here
        self.state_timer.setInterval(STATE_MS)
        self.state_timer.timeout.connect(self._poll_state)
        self.pedal_timer = QTimer(self)                      # where the expression pedal stands
        self.pedal_timer.timeout.connect(self._poll_pedal)
        self.pedal_stands, self.pedal_sent, self.pedal_moved = None, 0.0, 0.0      # Client.pedal(); asked at; when it last was elsewhere
        self.poll_sent = 0.0                                 # when the last poll was asked for and not yet answered (0 = none)
        self.poll_next = self.other_next = self.safety_next = 0.0      # not before
        self.notices = self.told = False                     # the pedal says when something was changed on it; it did, and nobody has looked yet
        self.poll_seen = None                                # the last answer the page took over, and the edit it came after
        self.last_edit = 0.0                                 # when this page last sent a change (a poll answer from before it is stale)
        self.step_timer = QTimer(self)                       # a knob movement is one step for Undo: it ends when the knob rests
        self.step_timer.setSingleShot(True)
        self.step_timer.setInterval(STEP_MS)
        self.step_timer.timeout.connect(self._note_when_quiet)
        self.power_timer = QTimer(self)                      # the pedal's measured load, read every second while connected
        self.power_timer.setInterval(POWER_MS)
        self.power_timer.timeout.connect(self._poll_power)
        self.sync_timer = QTimer(self)                       # shows the pedal's values once the knob in use is let go
        self.sync_timer.setSingleShot(True)
        self.sync_timer.setInterval(350)
        self.sync_timer.timeout.connect(self._sync_controls)
        self.retry_timer = QTimer(self)
        self.retry_timer.setInterval(RETRY_MS)
        self.retry_timer.timeout.connect(self._try_connect)

        # -- layout
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self.title = label(tr("Editor"), role="h1", wrap=False)
        head = QHBoxLayout()
        head.setSpacing(10)
        self.fields_row = QWidget()
        fr = QHBoxLayout(self.fields_row)
        fr.setContentsMargins(0, 0, 0, 0)
        fr.setSpacing(8)
        self.slot_badge = QLabel("P01")
        self.slot_badge.setObjectName("slotBadge")
        fr.addWidget(self.slot_badge)
        self.name_edit = pedal_name_box()
        self.name_edit.setObjectName("presetName")
        self.name_edit.setAccessibleName(tr("Preset name"))
        self.name_edit.setMinimumWidth(150)
        self.name_edit.setMaximumWidth(260)
        self.name_edit.setPlaceholderText(tr("(no name)"))
        self.name_edit.setToolTip(tr("Click to rename: up to 11 letters, digits and symbols"))
        fr.addWidget(self.name_edit, 1)
        fr.addStretch(1)
        fr.addWidget(label("P-VOL", role="caps", wrap=False))
        self.level_spin = QSpinBox()
        self.level_spin.setAccessibleName(tr("Preset volume"))
        self.level_spin.setRange(0, 100)
        self.level_spin.setFixedWidth(74)
        fr.addWidget(self.level_spin)
        fr.addSpacing(8)
        fr.addWidget(label(tr("TEMPO"), role="caps", wrap=False))
        self.tempo_spin = QSpinBox()
        self.tempo_spin.setAccessibleName(tr("Tempo"))
        self.tempo_spin.setRange(40, 250)
        self.tempo_spin.setSuffix(tr(" BPM"))
        self.tempo_spin.setFixedWidth(108)
        fr.addWidget(self.tempo_spin)
        for box in (self.level_spin, self.tempo_spin):
            box.lineEdit().setTextMargins(8, 0, 0, 0)
        self.fields_timer = QTimer(self)
        self.fields_timer.setSingleShot(True)
        self.fields_timer.setInterval(400)
        self.fields_timer.timeout.connect(self._send_fields)
        self.name_edit.textEdited.connect(lambda _t: self._fields_changed("name"))
        self.name_edit.inputRejected.connect(self._name_refused)
        self.name_edit.editingFinished.connect(self._send_fields_now)
        self.level_spin.valueChanged.connect(self._level_changed)
        self.tempo_spin.valueChanged.connect(lambda _v: self._fields_changed("tempo"))
        self.tempo_spin.valueChanged.connect(lambda v: self.beat.set_preset_tempo(v))
        self.fields_row.hide()
        head.addWidget(self.title)
        head.addWidget(self.fields_row, 1)
        head.addStretch(0)                                  # keeps the pill small while the name row is hidden
        self.riff_btn = QPushButton(tr("Riff"))
        self.riff_btn.setCheckable(True)
        self.riff_btn.setProperty("chip", True)
        self.riff_btn.setFixedHeight(37)
        self.riff_btn.hide()
        head.addWidget(self.riff_btn)
        self.spectrum_btn = QPushButton(tr("Spectrum"))
        self.spectrum_btn.setCheckable(True)
        self.spectrum_btn.setProperty("chip", True)
        self.spectrum_btn.setFixedHeight(37)
        self.spectrum_btn.setToolTip(tr("Shows live how loud the sound is from bass to treble, behind all effects. The pedal sends its sound to the computer "
                                        "for it, which leaves less power for effects"))
        self.spectrum_btn.hide()
        head.addWidget(self.spectrum_btn)
        self.beat = BeatBar()                                # they need this page's connection to the pedal; the window shows them below every page
        self.tuner_btn = QPushButton(tr("Tuner"))
        self.tuner_btn.clicked.connect(self._open_tuner)
        self.looper_btn = QPushButton(tr("Looper"))
        self.looper_btn.clicked.connect(self._open_looper)
        self._looper_window = None
        self.tools = QWidget()
        tools = QHBoxLayout(self.tools)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(12)
        tools.addWidget(self.beat)
        tools.addWidget(self.tuner_btn)
        tools.addWidget(self.looper_btn)
        tools.addStretch(1)
        self.live = QLabel("")
        self.live.setObjectName("pill")
        head.addWidget(self.live)
        self.connect_btn = QPushButton(tr("Try now"))
        self.connect_btn.clicked.connect(self._try_now)
        head.addWidget(self.connect_btn)
        outer.addLayout(head)
        self.message = label("", role="small")               # at the bottom, where it comes and goes without moving a knob
        self.undo_btn, self.redo_btn, self.compare_btn = QPushButton("↶"), QPushButton("↷"), QPushButton("A/B")
        for b, name, tip, action in ((self.undo_btn, tr("Undo"), tr("Undo the last change (Ctrl+Z)"), self._undo),
                                     (self.redo_btn, tr("Redo"), tr("Redo what was undone (Ctrl+Shift+Z)"), self._redo),
                                     (self.compare_btn, tr("Compare with the saved version"),
                                      tr("Hear the preset as it is saved (A), press again for your changes (B). Nothing is lost (Ctrl+Shift+B)"), self._compare)):
            b.setProperty("chip", True)
            b.setProperty("step", True)
            b.setAccessibleName(name)
            b.setToolTip(tip)
            b.setEnabled(False)
            b.clicked.connect(action)
        self.compare_btn.setCheckable(True)
        self.by_keys = False                                 # the chain's tile got the keyboard from the arrow keys, not from the mouse
        space = QShortcut(QKeySequence(Qt.Key_Space), self, activated=self._space)
        space.setAutoRepeat(False)
        play = QShortcut(QKeySequence("Ctrl+M"), self.beat, activated=self.beat.toggle)
        play.setAutoRepeat(False)
        for keys, action in (("Ctrl+T", self.beat.tapped), ("Ctrl+Up", lambda: self.beat.faster(5)), ("Ctrl+Down", lambda: self.beat.faster(-5)),
                             ("Ctrl+Shift+Up", lambda: self.beat.faster(1)), ("Ctrl+Shift+Down", lambda: self.beat.faster(-1)),
                             ("Ctrl+PgUp", lambda: self.beat.step(-1)), ("Ctrl+PgDown", lambda: self.beat.step(1))):
            QShortcut(QKeySequence(keys), self.beat, activated=action)                   # on every page
        for keys, action in (("Ctrl+Shift+B", self.compare_btn.click), ("Ctrl+S", lambda: self.save_btn.click()), ("Ctrl+Z", self._undo), ("Ctrl+Shift+Z", self._redo), ("Ctrl+Y", self._redo)):
            QShortcut(QKeySequence(keys), self, activated=action)
        for box in (self.level_spin, self.tempo_spin, self.beat.bpm):      # their own Ctrl+Z only knows the typed digits
            box.installEventFilter(self)
        for keys, action in ((QKeySequence.Copy, self._copy), (QKeySequence.Cut, self._cut), (QKeySequence.Paste, self._paste),
                             (QKeySequence.SelectAll, self._mark_all)):
            QShortcut(keys, self, activated=action)
        self.unmark_key = QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self._unmark)
        self.remove_key = QShortcut(QKeySequence(Qt.Key_Delete), self, activated=self._remove_block)
        for key in (self.unmark_key, self.remove_key):      # they have other uses while nothing is marked
            key.setEnabled(False)
        QShortcut(QKeySequence(Qt.Key_F5), self, activated=self._refresh_current)

        self.offline = Card()                               # no pedal: why, and what to do about it
        self.offline.body.addStretch(1)
        icon = QLabel()
        icon.setPixmap(nav_icon("update").pixmap(QSize(56, 56), QIcon.Normal, QIcon.On))
        icon.setAlignment(Qt.AlignCenter)
        self.offline.body.addWidget(icon)
        self.offline_title, self.offline_text = label("", role="h2"), label("", role="small")
        for lb in (self.offline_title, self.offline_text):
            lb.setAlignment(Qt.AlignCenter)
            self.offline.body.addWidget(lb)
        self.open_update_btn = QPushButton(tr("Open Update pedal"))
        self.open_update_btn.setProperty("primary", True)
        self.open_update_btn.clicked.connect(self.updateRequested)
        self.offline.body.addSpacing(6)
        self.offline.body.addWidget(self.open_update_btn, 0, Qt.AlignHCenter)
        self.offline.body.addStretch(1)
        self._show_offline("")
        outer.addWidget(self.offline, 1)
        self.online = QWidget()
        online = QHBoxLayout(self.online)
        online.setContentsMargins(0, 0, 0, 0)
        self.sides = body = SidePanels(14)
        online.addWidget(body)
        presets = Card(tr("Presets"))
        presets.layout().setContentsMargins(10, 12, 6, 10)
        self.preset_list = PedalPresets()
        self.preset_list.moveAsked.connect(self._move_presets)
        self.preset_list.setAccessibleName(tr("Presets"))
        digits = QFont(self.preset_list.font())
        digits.setFeature(QFont.Tag("tnum"), 1)              # all as wide as each other: the names stand in one line
        self.preset_list.setFont(digits)
        self.preset_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.preset_list.setSelectionMode(QAbstractItemView.ExtendedSelection)      # Ctrl and Shift: several, for the menu
        self.preset_list.currentItemChanged.connect(self._preset_chosen)
        self.preset_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.preset_list.customContextMenuRequested.connect(self._preset_menu)
        self.preset_list.addAction(tr("Read everything from the pedal again (F5)"), self._refresh_current)
        self.preset_search = SearchField(tr("Find a preset"), owner=self)
        self.preset_search.setToolTip(tr("Part of a name, a number, or a tag"))
        self.preset_search.textChanged.connect(self._filter_presets)
        find = QHBoxLayout()
        find.setSpacing(4)
        find.addWidget(self.preset_search, 1)
        self.only_btn = QPushButton(STAR)
        self.only_btn.setProperty("chip", True)
        self.only_btn.setFixedHeight(32)
        self.only_btn.setMinimumWidth(38)
        self.only_btn.setMaximumWidth(96)
        self.only_btn.setAccessibleName(tr("Show favorites or a tag"))
        self.only_btn.clicked.connect(self._filter_menu)
        find.addWidget(self.only_btn)
        presets.body.addLayout(find)
        self.hide_empty = QAction(tr("Hide empty slots"), self.preset_list)
        self.hide_empty.setCheckable(True)
        self.hide_empty.setChecked(str(app_settings().value("editor/hide_empty", "false")).lower() == "true")
        self.hide_empty.toggled.connect(lambda on: (app_settings().setValue("editor/hide_empty", on), self._filter_presets()))
        self.preset_list.addAction(self.hide_empty)
        presets.body.addWidget(self.preset_list)
        self.no_preset = Nothing()                          # a list that is empty says why
        self.no_preset.way_out(tr("Clear search"), self.preset_search.clear)
        self.no_preset.hide()
        presets.body.addWidget(self.no_preset, 1)
        self.file_btn = QPushButton(tr("Preset file ▾"))
        self.file_btn.setToolTip(tr("Open a preset from a file (.ogpreset, or .prst of Valeton's editor), or save this one to a file"))
        self.file_btn.clicked.connect(self._file_menu)
        presets.body.addWidget(self.file_btn)
        body.add_panel(presets, "editor/presets_width", 168, 168)

        beside = QWidget()
        right = QVBoxLayout(beside)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(12)
        self.chain_card = chain_card = Card(tr("Signal chain"))
        chain_card.layout().setContentsMargins(14, 12, 14, 12)
        self.chain = ChainStrip()
        self.chain.setMinimumHeight(Tile.H + 4)             # a small window must not cut the switches off
        self.chain.moveRequested.connect(self._move_block)
        self.chain_scroll = ChainScroll(self.chain)
        chain_card.body.addWidget(self.chain_scroll)
        self.fs_overview = FootswitchLine()                 # what each footswitch switches, like the pedal's STOMP screen
        self.foot_mode, self.foot_sent = None, False        # "stomp" of protocol.SETTINGS; a change of it is on its way
        self.foot_btn, self.pedal_btn = QPushButton(), QPushButton()
        self.foot_btn.setToolTip(tr("What the pedal's − and + footswitches do, in every preset. Holding + on the pedal changes it too"))
        self.pedal_btn.setToolTip(tr("What the expression pedal moves now. A hard press on its toe changes it too"))
        self.foot_btn.clicked.connect(self._foot_menu)
        self.pedal_btn.clicked.connect(self._pedal_menu)
        self.foot_btn.hide()
        under_chain = QHBoxLayout()
        under_chain.setSpacing(10)
        under_chain.addWidget(self.foot_btn)
        under_chain.addWidget(self.fs_overview, 1)
        under_chain.addWidget(self.pedal_btn)
        self.chain_count = QLabel()
        self.chain_count.setProperty("role", "small")
        under_chain.addWidget(self.chain_count)
        chain_card.body.addLayout(under_chain)
        chain_card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        chain_row = QHBoxLayout()
        chain_row.setContentsMargins(0, 0, SCROLL_BAR, 0)   # in line with the cards below
        chain_row.addWidget(chain_card)
        right.addLayout(chain_row)
        below = QWidget()                                    # everything under the chain scrolls when the window is small
        under = QVBoxLayout(below)
        under.setContentsMargins(0, 0, 0, 0)
        under.setSpacing(12)
        self.lower = QScrollArea()
        self.lower.setWidgetResizable(True)
        self.lower.setFrameShape(QScrollArea.NoFrame)
        self.lower.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # The bar always keeps its place: the height of the knobs depends on the width, and a bar that takes some of the width when it
        # appears can make Qt show and hide it without end (it crashed). The theme does not draw a disabled bar.
        self.lower.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        bar = self.lower.verticalScrollBar()
        bar.setEnabled(False)
        bar.rangeChanged.connect(lambda low, high: bar.setEnabled(high > low))
        self.lower.setWidget(below)
        self.lower.viewport().installEventFilter(self)
        self.preset_list.viewport().installEventFilter(self)
        self.preset_list.installEventFilter(self)
        self.power = PowerCard()                             # what the chain uses of the pedal's power, between chain and knobs
        self.power.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        under.addWidget(self.power)
        self.power.set_mode(self.usb_mode())
        self.spectrum = SpectrumCard(self.computer)
        self.spectrum.cuts = lambda: model.cabinet_cuts(self.patch.blocks) if self.patch else []
        self.spectrum_btn.toggled.connect(self.spectrum.set_open)
        self.spectrum_btn.toggled.connect(self._show_power)
        under.addWidget(self.spectrum)
        self.riff = RiffCard()
        self.riff_btn.toggled.connect(self.riff.set_open)
        self.riff_btn.toggled.connect(self._show_power)
        self.riff.borrowSide.connect(self.worker.borrow_side)
        self.riff.findGain.connect(self.worker.find_gain)
        self.riff.setInput.connect(self.worker.set_input)
        self.worker.sideReady.connect(self.riff.side_ready)
        self.worker.gainFound.connect(self.riff.gain_ready)
        under.insertWidget(under.indexOf(self.power), self.riff)
        self.beat.begins.connect(self.riff.make_room)
        self.riff.begins.connect(self.beat.pause)
        self.riff.ends.connect(self.beat.resume)
        self.beat.drums.connect(self.worker.set_drums)
        self.worker.drumsLoaded.connect(self.beat.pedal_said)
        self._levels = None                                  # the open LevelDialog
        self.empty_btn = QPushButton(tr("Start an empty OpenGP100 preset in this slot"))
        self.empty_btn.setToolTip(tr("Replaces the working copy of this slot (nothing is stored until you press Save)"))
        self.empty_btn.clicked.connect(self._start_empty)
        self.empty_btn.hide()
        under.addWidget(self.empty_btn)
        self.panel = Card()
        self.panel.layout().setContentsMargins(14, 14, 14, 14)      # three knobs and the expression box side by side at 1040 pixels
        top = QHBoxLayout()
        top.setSpacing(10)
        head_col = QVBoxLayout()
        head_col.setSpacing(4)
        self.effect_title = label("", role="caps", wrap=False)
        self.browse_btn = QPushButton(tr("Browse all..."))
        self.browse_btn.setProperty("link", True)
        self.browse_btn.setToolTip(tr("Change this effect for any other one: search by name, see what still fits"))
        self.browse_btn.clicked.connect(self._browse_effects)
        title_row = QHBoxLayout()
        title_row.addWidget(self.effect_title, 1)
        title_row.addWidget(self.browse_btn)
        head_col.addLayout(title_row)
        self.effect_combo = NoWheelComboBox()
        self.effect_combo.setObjectName("effectTitle")
        self.effect_combo.setIconSize(QSize(30, 28))
        self.effect_combo.setMinimumWidth(230)
        self.effect_combo.setMaximumWidth(330)              # the longest name; a small window has less room
        self.effect_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.effect_combo.activated.connect(self._effect_chosen)
        head_col.addWidget(self.effect_combo)
        head = QWidget()
        head.setMaximumWidth(330)
        head_col.setContentsMargins(0, 0, 0, 0)
        head.setLayout(head_col)
        top.addWidget(head, 1)
        top.addStretch()
        self.fs_btn = QPushButton(tr("Footswitch ▾"))
        self.fs_btn.setToolTip(tr("Choose which footswitch switches this effect on and off (in the pedal's STOMP mode)"))
        self.fs_btn.clicked.connect(self._footswitch_button)
        top.addWidget(self.fs_btn, 0, Qt.AlignBottom)
        self.midi_btn = QPushButton(tr("MIDI ▾"))
        self.midi_btn.clicked.connect(self._midi_button)
        top.addWidget(self.midi_btn, 0, Qt.AlignBottom)
        self.exp_btn = QPushButton(tr("Expression pedal ▾"))
        self.exp_btn.setToolTip(tr("Let the expression pedal move one of this effect's knobs, or leave the volume alone"))
        self.exp_btn.clicked.connect(self._exp_menu)
        top.addWidget(self.exp_btn, 0, Qt.AlignBottom)
        self.panel.body.addLayout(top)
        line = QFrame()
        line.setObjectName("divider")
        self.panel.body.addWidget(line)
        self.knob_grid = KnobGrid()
        middle = QHBoxLayout()
        middle.addWidget(self.knob_grid, 1)
        self.panel.body.addLayout(middle, 1)
        self.exp_row = ExpressionBox()
        self.exp_text, self.exp_holder = self.exp_row.text, self.exp_row.knobs
        self.exp_row.chosen.connect(self._show_link)
        self.exp_row.now.linkActivated.connect(lambda _: self._pedal_moves(True))
        self.exp_row.hide()
        middle.addWidget(self.exp_row)
        under.addWidget(self.panel, 1)
        right.addWidget(self.lower, 1)
        body.add_main(beside)
        outer.addWidget(self.online, 1)

        self.footer = QWidget()
        self.footer.setStyleSheet("QPushButton { padding-left: 10px; padding-right: 10px; }")   # all fit at the minimum width
        foot = QHBoxLayout(self.footer)
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(10)
        self.state_label = QLabel("")
        self.discard_btn = QPushButton(tr("Discard"))
        self.discard_btn.clicked.connect(self._discard)
        self.save_btn = QPushButton(tr("Save"))
        self.save_btn.setProperty("primary", True)
        self.save_btn.clicked.connect(self._save_clicked)
        self.captures_btn = QPushButton(tr("Captures…"))
        self.captures_btn.setToolTip(self.CAPTURES_TIP)
        self.captures_btn.clicked.connect(self._open_captures)
        self.cabs_btn = QPushButton(tr("Cab IRs…"))
        self.cabs_btn.setToolTip(tr("Load your own cabinet impulse responses (.wav files) onto the pedal"))
        self.cabs_btn.clicked.connect(self._open_cabs)
        foot.addWidget(self.captures_btn)
        foot.addWidget(self.cabs_btn)
        self.output_btn = QPushButton(tr("Output…"))
        self.output_btn.clicked.connect(self._open_output)
        foot.addWidget(self.output_btn)
        foot.addSpacing(6)
        for b in (self.undo_btn, self.redo_btn, self.compare_btn):      # left of everything that changes its words: A/B is pressed again and
            foot.addWidget(b)                                           # again and must stay under the mouse
        foot.addStretch(1)
        foot.addWidget(self.state_label)
        foot.addSpacing(6)
        self.save_as_btn = QPushButton(tr("Save as…"))
        self.save_as_btn.setToolTip(tr("Store a copy under another name in another slot. This preset stays as it is, with its unsaved changes"))
        self.save_as_btn.clicked.connect(self._save_as)
        foot.addWidget(self.discard_btn)
        foot.addWidget(self.save_as_btn)
        foot.addWidget(self.save_btn)
        outer.addWidget(self.message)
        outer.addWidget(self.footer)
        outer.addWidget(self.beat.problem)
        outer.addWidget(self.tools)
        self.beat_panel = BeatPanel(self.beat, self)
        for b in self.findChildren(QPushButton):             # a click leaves the keyboard where it is: then Space is the beat's
            if b.focusPolicy() & Qt.ClickFocus == Qt.ClickFocus:
                b.setFocusPolicy(Qt.TabFocus)
        self._set_connected(False)

    # ---------------------------------------------------------------- connection
    def showEvent(self, e):
        super().showEvent(e)
        if self.connected_ok:
            self.told = True
            self._poll_state()                              # the preset may have changed meanwhile
            self.state_timer.start()
            self.power_timer.start()
            if self._ask_mode:
                self._ask_usb_mode()
        else:
            self._say(self.UPDATING if self.blocked else self.LOOKING)
            QTimer.singleShot(150, self, self._try_connect)      # let the window paint first
            self.retry_timer.start(RETRY_MS)

    def want_connection(self, who, on: bool):
        """Something else than this page (the effect builder, the bar below every page) needs the pedal: stay connected, or connect, for it."""
        (self._wanted_by.add if on else self._wanted_by.discard)(who)
        if on:
            if not self.connected_ok:
                self.retry_timer.start(RETRY_MS)
                QTimer.singleShot(150, self, self._try_connect)
            else:
                self.power_timer.start()
        elif not self._wanted_by and not self.isVisible():
            self._let_go()

    def _let_go(self):
        self.beat.let_go()
        self.retry_timer.stop()
        self.power_timer.stop()
        self.state_timer.stop()
        self._disconnect.emit()              # always: a connect that is still running would otherwise keep the port after we hide
                                             # (the worker handles this after any running connect, in order)

    def hideEvent(self, e):
        super().hideEvent(e)
        self.riff.stop()
        self._finish_edits()                 # what was typed or turned a moment ago is still waiting to be sent
        self._leave_compare()
        if not self._wanted_by:              # else somebody keeps the connection
            self._let_go()

    def set_blocked(self, on: bool):
        """The Update pedal page starts (or ends) writing to the pedal: until it is done the Editor leaves the pedal alone."""
        self.blocked = on
        if on:
            self.computer.stop()
            self.spectrum.stop()
            self.riff.stop()
            self.beat.leave()
            self._leave_compare()
            self._disconnect.emit()
            self._say(self.UPDATING)
        elif self._needed() and not self.connected_ok:
            self._say(self.LOOKING)
            self._try_connect()

    def _needed(self) -> bool:
        return self.isVisible() or bool(self._wanted_by)

    def _try_connect(self):
        if self.connected_ok or self.trying or self.blocked or not self._needed():
            return
        self.trying = True
        self._connect.emit()

    def _try_now(self):
        if self.blocked:
            return
        self._say(self.LOOKING)
        self.retry_timer.start()
        self._try_connect()

    def _on_searching(self, text):
        self.trying = False
        if self.blocked:
            return
        if self.retry_timer.interval() == SLOW_RETRY_MS:
            self.retry_timer.setInterval(RETRY_MS)          # the problem is solved, the pedal is on its way
        self._say(text or self.LOOKING)
        self.pedalState.emit(False, text)

    def _on_unavailable(self, text):
        self.trying = False
        if self.blocked:
            return
        self._say(text, bad=True)
        self.pedalState.emit(False, text)
        if self._needed():                                  # the user has to do something first: look again, but not so often
            self.retry_timer.start(SLOW_RETRY_MS)

    def eventFilter(self, watched, e):
        if e.type() == QEvent.KeyPress and e.key() == Qt.Key_Space and watched in (self.level_spin, self.tempo_spin, self.beat.bpm):
            if not e.isAutoRepeat():
                self.beat.toggle()                           # a number has no space in it
            return True
        if e.type() == QEvent.ShortcutOverride and watched in (self.level_spin, self.tempo_spin, self.beat.bpm):
            if e.modifiers() & Qt.ControlModifier and e.key() in (Qt.Key_Z, Qt.Key_Y):
                e.ignore()                                   # the page's Undo
                return True
        if e.type() == QEvent.Resize and watched is self.lower.viewport():
            self.exp_row.set_tall(e.size().height() >= HIGH_WINDOW)
            self._show_power()
        elif e.type() in (QEvent.ShortcutOverride, QEvent.KeyPress) and e.key() == Qt.Key_Delete and watched is self.preset_list:
            if e.type() == QEvent.KeyPress and not e.isAutoRepeat():
                self._delete_chosen()
            e.accept()                                       # the list has the keyboard: not the marked effects
            return True
        elif e.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and watched is self.preset_list.viewport():
            return e.button() == Qt.RightButton             # it opens the menu; without this it would also load the preset
        return super().eventFilter(watched, e)

    def _fit_footer(self):
        """In a narrow window the buttons need the room: Save alone says whether there is something to save."""
        foot, words = self.footer.layout(), self.state_label
        width = sum(w.sizeHint().width() + foot.spacing() for w in self.footer.findChildren(QWidget, options=Qt.FindDirectChildrenOnly)
                    if w is words or not w.isHidden())
        words.setVisible(width <= self.width())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_footer()
        if self.beat_panel.isVisible() and self.beat_panel.parentWidget() is self:
            self.beat_panel.place()

    def _space(self):
        """Play or stop, wherever the mouse was last. Somebody who goes from one control to the next with the keyboard uses it to press them."""
        w = QApplication.focusWidget()
        if isinstance(w, QAbstractButton):
            w.click()
        elif self.by_keys and w in self.chain.tiles:
            w.switch.click()
        else:
            self.beat.toggle()

    def shutdown(self):
        self.computer.stop()
        self.spectrum.stop()
        self.beat.leave()
        self.riff.stop()
        if self._levels is not None:
            self._levels.abort()
        self.retry_timer.stop()
        self.power_timer.stop()
        self.state_timer.stop()
        if self.thread.isRunning():
            self._finish_edits()
            self._leave_compare()
            self._stop.emit()                               # the thread ends after the commands that are still waiting
            if not self.thread.wait(3000):
                self.thread.quit()

    def _set_connected(self, ok: bool):
        self.connected_ok = ok
        if not ok:
            self.masterChanged.emit(None)
        self.connect_btn.setVisible(not ok)
        self.tuner_btn.setEnabled(ok)
        self.looper_btn.setEnabled(ok)
        if not ok:
            self.preset_list.may_move = False
            for b in (self.tuner_btn, self.looper_btn):
                b.setToolTip(tr("Connect the pedal first."))
        self.spectrum_btn.setVisible(ok and self.computer.POSSIBLE)
        self.riff_btn.setVisible(ok and self.computer.POSSIBLE)
        self.beat.set_connected(ok)
        self.online.setVisible(ok)
        self.footer.setVisible(ok)
        self.offline.setVisible(not ok)
        self.message.setVisible(ok and bool(self.message.text()))              # the card in the middle says it
        for b in (self.undo_btn, self.redo_btn, self.compare_btn):
            b.setVisible(ok)
        if not ok:
            self.steps.clear()
            self.comparing = False
        self._show_history()
        for b in (self.save_btn, self.save_as_btn, self.discard_btn, self.preset_list, self.panel, self.captures_btn, self.cabs_btn,
                  self.output_btn):
            b.setEnabled(ok)
        self.live.setText(f'<span style="color:{C["ok"]}">●</span>  {tr("Live")}' if ok
                          else f'<span style="color:{C["muted"]}">●</span>  {tr("Not connected")}')
        self.live.setToolTip(tr("Changes play on the pedal at once") if ok else "")
        if not ok:
            self.power_timer.stop()
            self.state_timer.stop()
            self.power.set_measured(None)
        named = ok and self.patch is not None               # the preset name replaces the page title
        self.title.setVisible(not named)
        self.fields_row.setVisible(named)
        if not ok:
            self.state_label.setText("")
            self.dumping = False                             # a lost connection ends a dump (the worker reports it too)
            self.pedalState.emit(False, self.UPDATING if self.blocked else "")

    def go_to_preset(self, slot: int):
        """From the Home page. Not connected yet: the pedal comes back with the preset it had."""
        if self.connected_ok and slot != self.position and 0 <= slot < self.preset_list.count():
            self.preset_list.setCurrentRow(slot)

    def _remember_preset(self):
        """For the Home page."""
        s = app_settings()
        for key, value in ((LAST_PRESET + "/slot", self.position), (LAST_PRESET + "/name", self.patch.name if self.patch else ""), (SEEN, True)):
            if not s.contains(key) or s.value(key, type=type(value)) != value:
                s.setValue(key, value)
        self.presetRemembered.emit()

    NOT_ON_PEDAL = tr("The pedal's firmware was made without this effect, so the block lets the sound through. Its settings are kept. "
                      "Firmware → Build puts the effect back.")

    def _on_connected(self, hello):
        self.trying = False
        if self.blocked or not self._needed():               # hidden while connecting: give the port back at once
            self._disconnect.emit()
            return
        self.protocol, self.max_blocks = hello["protocol"], hello["max_blocks"]
        self.notices = hello.get("notices", False)
        self.foot_sent = False
        self._show_foot_mode(hello.get("settings", {}).get("stomp"))
        self.computer.set_recording(hello.get("settings", {}))
        self.redraw = self.reconnected = True
        self._set_connected(True)
        self.captures_btn.setEnabled(self.protocol >= CAPTURE_PROTOCOL)
        self.captures_btn.setToolTip(self.CAPTURES_TIP if self.protocol >= CAPTURE_PROTOCOL
                                     else self.TOO_OLD)
        self.output_btn.setEnabled(self.protocol >= OUTPUTS_PROTOCOL)
        self.output_btn.setToolTip(self.OUTPUT_TIP if self.protocol >= OUTPUTS_PROTOCOL else self.TOO_OLD)
        self.tuner_btn.setEnabled(self.protocol >= TUNER_PROTOCOL)
        self.tuner_btn.setToolTip(self.TUNER_TIP if self.protocol >= TUNER_PROTOCOL else self.TOO_OLD)
        self.looper_btn.setEnabled(self.protocol >= REMOTE_PROTOCOL)
        self.looper_btn.setToolTip(self.LOOPER_TIP if self.protocol >= REMOTE_PROTOCOL else self.TOO_OLD)
        self.preset_list.may_move = self.protocol >= REMOTE_PROTOCOL
        self.riff_btn.setEnabled(self.protocol >= INPUT_PROTOCOL)
        self.riff_btn.setToolTip(self.RIFF_TIP if self.protocol >= INPUT_PROTOCOL else self.TOO_OLD)
        self._pedal_config = hello.get("saved_limits")
        moved = bool(self._pedal_config) and self._pedal_config[1] == USB_LIMIT_BEFORE_0_8
        if moved:
            standalone, _, full = self._pedal_config
            self._pedal_config = (standalone, min(standalone, self.default_limits[1]), full)
        # A configured pedal wins over this computer. Migrate existing preferences once on an unconfigured pedal.
        ask = (self.protocol >= USB_AUDIO_PROTOCOL and not self._pedal_config
               and not app_settings().value("editor/usb_mode_asked", False, type=bool))
        self._apply_usb_config(send=not self._pedal_config or moved, temporary=ask)
        if ask and PEDAL_SETTINGS not in self._wanted_by:    # that page shows the same choice: no card on top of it
            self._ask_mode = not self.isVisible()            # it belongs to this page: when it is shown
            if not self._ask_mode:
                self._ask_usb_mode()
        self.capture_names = None
        self.cat.classic = hello.get("classic_names", False)      # the same effect names as the pedal's screen
        self.cat.cab_names = {}
        self.cat.set_pedal(hello.get("effects"), self.protocol)
        self._loadCabs.emit()
        if self.protocol >= FX_SLOT_PROTOCOL:
            self._loadFx.emit()
        self._loadDiagnostics.emit()
        self.power_timer.start()
        self.state_timer.start()
        if self.protocol >= CAPTURE_PROTOCOL:
            self._loadCaptures.emit()

        self._say("")
        self.pedalState.emit(True, "")

    # ---- the USB audio mode and the two DSP limits (Pedal settings page).
    def saved_limits(self):
        """(standalone, usb) in pedal units; never above the recommended standalone limit, and the USB one never above the other."""
        if self._pedal_config:
            return self._pedal_config[:2]
        s = app_settings()
        top = self.default_limits[0]
        standalone = min(top, s.value("editor/limit_standalone", self.default_limits[0], type=int))
        usb = s.value("editor/limit_usb", self.default_limits[1], type=int)
        return standalone, min(standalone, self.default_limits[1] if usb == USB_LIMIT_BEFORE_0_8 else usb)

    def usb_mode(self) -> str:
        """How the pedal behaves while the computer plays audio through it: auto / fullpower (Pedal settings page)."""
        if self._pedal_config:
            return FULLPOWER if self._pedal_config[2] else AUTO
        st = app_settings()
        mode = st.value("editor/usb_mode", "", type=str)
        return mode if mode in (AUTO, FULLPOWER) else DEFAULT_MODE

    def _apply_usb_config(self, *, send=True, temporary=False):
        mode = self.usb_mode()
        self.power.set_mode(mode)
        if self.protocol < LIMITS_PROTOCOL:
            return
        standalone, usb = self.saved_limits()
        active = (standalone, standalone if mode == FULLPOWER else usb)
        if send:
            if self.protocol >= SAVED_LIMITS_PROTOCOL and not temporary:
                self._pedal_config = (standalone, usb, mode == FULLPOWER)
                self._setLimits.emit(self._pedal_config)
            else:
                self._setLimits.emit(active)
        self.cat.cpu_budget, self.cat.cpu_budget_usb = active
        if self.patch is not None:
            self.power.set_chain(self.patch.blocks, self.cat, self.patch.links)

    def _ask_usb_mode(self):
        self._ask_mode = False
        if app_settings().value("editor/usb_mode_asked", False, type=bool):
            return                                           # answered on the Pedal settings page meanwhile
        self._show_first_run()

    def _show_first_run(self):
        """First time: a card that explains the choice. Until it is answered the pedal runs Full power, and the card comes back with
        the next connection."""
        if hasattr(self, "_first_run") and self._first_run.isVisible():
            return                                           # still open from before the pedal was unplugged
        dlg = FirstRunDialog(self)

        def answered():
            app_settings().setValue("editor/usb_mode_asked", True)
            self._set_usb_mode(dlg.mode())
        dlg.accepted.connect(answered)
        self._first_run = dlg
        dlg.open()

    def change_usb_audio(self, mode, standalone, usb):
        """The player chose this on the Pedal settings page: no first-run card later."""
        app_settings().setValue("editor/usb_mode_asked", True)
        self._set_settings(mode, standalone, usb)

    def change_settings(self, values):
        """Settings of the pedal's Global menu; the worker answers with `settingsLoaded`. {} only reads them."""
        self._setSettings.emit(dict(values))

    # ---------------------------------------------------------------- memory dump (Pedal settings page)
    def dump_memory(self, names):
        if not self.connected_ok or self.dumping:
            self.dumpFinished.emit(b"", tr("The pedal is not connected."))
            return
        self.dumping, self._dump_error = True, ""
        self.worker.cancel_dump = False
        self._dumpMemory.emit(list(names), f"OpenGP100 (editing protocol {self.protocol})")

    def cancel_dump(self):
        if self.dumping:
            self.worker.cancel_dump = True                   # read by the worker between two memory reads

    def _on_dump_done(self, data):
        self.dumping = False
        error, self._dump_error = self._dump_error, ""
        self.dumpFinished.emit(bytes(data), error)

    def _poll_power(self):
        if not self.dumping and (self.isVisible() or self._wanted_by - {SOUND_BAR}):
            self._loadDiagnostics.emit()

    def _set_usb_mode(self, mode):
        self._set_settings(mode, *self.saved_limits())

    def _set_settings(self, mode, standalone, usb):
        s = app_settings()
        changed = (mode, standalone, usb) != (self.usb_mode(), *self.saved_limits())
        s.setValue("editor/usb_mode", mode)
        s.setValue("editor/limit_standalone", standalone)
        s.setValue("editor/limit_usb", usb)
        self.power.set_mode(mode)
        if self.connected_ok and (changed or (self.protocol >= SAVED_LIMITS_PROTOCOL and not self._pedal_config)):
            self._pedal_config = None
            self._apply_usb_config()

    def _on_disconnected(self, why):
        self.trying = False
        self.after_save = None
        self.riff.stop(connected=False)
        self._forget_edits()
        self._set_connected(False)
        if self.blocked:
            return
        self._say(why or self.LOOKING, bad=bool(why))
        if self._needed():                   # lost the pedal (unplugged?): the timer looks for it again
            self.retry_timer.start(RETRY_MS)
            if not why:                      # the user left this tab and is already back
                self._try_connect()

    def _forget_edits(self):
        """What the user changed and the pedal has not got yet does not matter any more."""
        self.timer.stop()
        self.fields_timer.stop()
        self.pending.clear()
        self.sent.clear()
        self.fields_edited.clear()
        self.pending_exp = None

    OLD_NOTE = tr("This pedal runs OpenGP100 0.3.4: you can change knobs, but adding, moving and removing effects and the "
                  "expression pedal need 0.3.5 or newer. Install the newest firmware on Firmware → Update pedal.")
    OLD_NOTE_2 = tr("This pedal's firmware can edit knobs and effects, but renaming a preset and changing its level and tempo need "
                    "0.3.6 or newer. Install the newest firmware on Firmware → Update pedal.")
    OLD_NOTE_3 = tr("Footswitches are shown only. Changing them needs OpenGP100 0.3.8 or newer: install it on Firmware → Update pedal.")
    FOOTSWITCH_PROTOCOL = 4          # the first protocol that can change a footswitch

    def _say(self, text, bad=False):
        if not text and self.connected_ok and 0 < self.protocol < self.FOOTSWITCH_PROTOCOL:
            old = {1: self.OLD_NOTE, 2: self.OLD_NOTE_2}
            text, bad = old.get(self.protocol, self.OLD_NOTE_3), True                     # stays until the pedal is updated
        self.message.setText(text)
        self.message.setVisible(self.connected_ok and bool(text))
        self.message.setStyleSheet(f"color:{C['danger']}" if bad else "")
        if not self.connected_ok:
            self._show_offline(text)

    def _show_offline(self, text):
        """The card in the middle while there is no pedal: the first sentence of `text` is its title."""
        title, _, rest = text.partition(". ")
        if not text or text.startswith((self.LOOKING, NO_PEDAL.partition(". ")[0])):
            title, rest = tr("Connect your pedal"), tr("Plug the GP-100 in by USB and switch it on.\nIt needs OpenGP100 0.3.4 or newer. "
                                                       "Close the official GP-100 app first.")
        self.offline_title.setText(title.rstrip("."))
        self.offline_text.setText(rest)
        self.open_update_btn.setVisible(self.UPDATE_TAB in text)

    # ---------------------------------------------------------------- NAM captures
    def _open_captures(self, _checked=False, path=None):
        from .captures_dialog import CapturesDialog
        CapturesDialog(self, path=path).exec()

    def _open_cabs(self, _checked=False, path=None):
        from .cabs_dialog import CabsDialog
        CabsDialog(self, path=path).exec()

    def _open_output(self):
        from .outputs_dialog import OutputsDialog
        OutputsDialog(self).exec()

    def _open_tuner(self):
        from .tuner_dialog import TunerDialog
        TunerDialog(self, self.window()).exec()

    LOOPER_TIP = tr("The pedal's Looper: record, overdub, stop, volumes and options")

    def _open_looper(self):
        """It stays open beside the Editor, so one can change the sound under the loop."""
        from .looper_dialog import LooperDialog
        if self._looper_window is None:
            self._looper_window = LooperDialog(self, self.window())
            self._looper_window.finished.connect(self._looper_closed)
            self._looper_window.show()
        self._looper_window.raise_()
        self._looper_window.activateWindow()

    def _looper_closed(self):
        self._looper_window.deleteLater()
        self._looper_window = None

    def factory_reset(self):
        """The Pedal settings page has asked already. The pedal restarts and is found again."""
        self.beat.leave()
        self._factoryReset.emit()

    def _show_output(self, status):
        """The button names the output settings that play: they change on the pedal too (hold EXIT)."""
        name = {None: tr("Output…"), PHONES: tr("Output: Phones…")}.get(status.get("output"), tr("Output: Jacks…"))
        if self.output_btn.text() != name:
            self.output_btn.setText(name)
        if status.get("output") is not None:
            self.phonesPlay.emit(status["output"] == PHONES)

    def _output_loaded(self, state, _number):
        if state is not None:
            self._show_output({"output": state["playing"]})
            if state["set"] == state["playing"]:
                self._master_loaded(round(state["values"][OUT_VOLUME]))

    def set_master(self, value: int):
        if self.connected_ok:
            self._setMaster.emit(value)

    def _master_loaded(self, value):
        if self.connected_ok:
            self.masterChanged.emit(value)

    def drop_file(self, path) -> bool:
        """A file was dropped on this page. False = it is not one for the Editor."""
        if path.suffix.lower() in (preset_file.ENDING, ".prst"):
            if self.connected_ok and self.file_btn.isEnabled():
                self._open_preset(path=str(path))
            else:
                QMessageBox.information(self, tr("Not possible now"), tr("Connect the pedal first.") if not self.connected_ok else self.TOO_OLD)
            return True
        kinds = {".nam": (self.captures_btn, self._open_captures), ".wav": (self.cabs_btn, self._open_cabs)}
        button, open_dialog = kinds.get(path.suffix.lower(), (None, None))
        if button is None:
            return False
        if self.connected_ok and button.isEnabled():
            open_dialog(path=str(path))
        else:
            QMessageBox.information(self, tr("Not possible now"), tr("Connect the pedal first.") if not self.connected_ok else button.toolTip())
        return True

    def fx_changed(self, slots):
        """The pedal's user effects were read: they get their own names and knobs."""
        same = self.comparing and self.patch is not None and key(self.patch) == self.saved_key
        self.cat.set_user_fx(slots)
        # A block holds the effect it was read with: every kept one (the page, its Undo steps, the clipboard) gets the new one
        states = [p for p in (self.patch, self.history.now, *self.history.undo, *self.history.redo) if p]
        for b in [*(b for p in states for b in p.blocks), *(b for b, _ in self.clipboard)]:
            if b.effect and model.is_user_fx(b.effect):
                b.effect = self.cat.by_id(b.family, b.algorithm_id)
        if same:                                            # an effect with other knobs is no edit of the saved version
            self.saved_key = key(self.patch)
        if self.patch and any(b.effect and model.is_user_fx(b.effect) for b in self.patch.blocks):
            self._rebuild()
            self._show_block()

    def cabs_changed(self, slots):
        """The pedal's user cab slots were read: "User 01".. show the stored names."""
        names = {i: s["name"] for i, s in enumerate(slots, 1) if s}
        changed, self.cat.cab_names = names != self.cat.cab_names, names
        if changed and self.patch and any(b.effect and b.family == 4 and (b.effect.name.startswith("User ") or model.second_cabinet(b) or len(b.effect.params) > 1) for b in self.patch.blocks):
            self._rebuild()
            self._show_block()

    def _poll_state(self):
        now = time.monotonic()
        if self._pedal_in_view() and not self.pedal_timer.isActive():
            self.pedal_timer.start(PEDAL_MS)
        others = now >= self.other_next - (.7 * OTHER_S if self.told else 0)
        if not self.isVisible():                             # nobody looks at the preset: only what the bar below every page shows
            if self.connected_ok and not self.dumping and others:
                self.other_next = now + OTHER_S * .95
                self._pollMaster.emit()
                self.beat.ask()
        elif self.connected_ok and not self.pending and not self.pending_exp and not self.dumping:
            if self.poll_sent and now - self.poll_sent < 5.0 or now < self.poll_next:
                return                                       # the last one is still queued (the worker is busy, e.g. a capture upload)
            if self.notices and not self.told and now < self.safety_next:
                return                                       # the pedal says when there is something to read
            self.told, self.safety_next = False, now + OTHER_S * .95
            self.poll_sent = now
            self._pollState.emit()
            if others:
                self.other_next = now + OTHER_S * .95
                self.beat.ask()

    def _pedal_in_view(self) -> bool:
        """A knob on the page is moved by the expression pedal now."""
        block = self.patch.blocks[self.selected] if self.patch and self.patch.blocks else None
        return (self.connected_ok and self.isVisible() and not self.dumping and self.protocol >= REMOTE_PROTOCOL
                and block is not None and self.patch.pedal_on_knobs and bool(self.patch.links_of(block.id)))

    def _poll_pedal(self):
        now = time.monotonic()
        if not self._pedal_in_view() or not self.state_timer.isActive():
            self.pedal_timer.stop()                          # _poll_state starts it again
            self.pedal_stands, self.pedal_sent = None, 0.0
            self._show_pedal()
        elif not (self.pedal_sent and now - self.pedal_sent < 5.0) and QApplication.activeModalWidget() is None:      # the calibration asks for itself
            self.pedal_sent = now
            self._pollPedal.emit()

    def _on_pedal_stands(self, stands):
        self.pedal_sent, now = 0.0, time.monotonic()
        if not self.pedal_timer.isActive():
            return                                           # asked before the knob went out of view
        if stands is None or self.pedal_stands is None or stands["now"] != self.pedal_stands["now"]:
            self.pedal_moved = now
        self.pedal_timer.setInterval(PEDAL_MS if now - self.pedal_moved < PEDAL_RESTS_S else PEDAL_RESTS_MS)
        self.pedal_stands = stands
        self._show_pedal()

    def _show_pedal(self):
        """The knobs that the expression pedal moves stand where it holds them, and the box beside them says what it does now."""
        self._show_pedal_button()
        block = self.patch.blocks[self.selected] if self.patch and self.patch.blocks else None
        shown = self._shown_link(block) if block is not None and block.effect is not None else None
        way = model.pedal_way(self.pedal_stands) if self.pedal_stands and self._pedal_in_view() else None
        text = ""
        for param in block.effect.params if shown else ():
            link = next((x for x in self.patch.links_of(block.id) if x.parameter == param.index), None)
            knob = self.knobs.get(param.index)
            if knob is None:
                continue
            live = model.pedal_value(link, way, block.view(param)) if link and way is not None else None
            knob.set_live(live)
            if link is shown and not self.patch.pedal_on_knobs:
                text = tr("Now it moves the volume.") if self.patch.pedal_moves_volume else tr("Now it moves nothing.")
                switch = tr("Switch to {knob}", knob=param.name)
                text = f"<span style='color:{C['warn']}'>{text}</span><br><a href='knobs' style='color:{C['accent']}'>{switch}</a>"
            elif link is shown and live is not None:
                text = tr("Now: {value}", value=knob.text(live))
        if self.exp_row.now.text() != text:
            self.exp_row.now.setText(text)

    def _on_pedal_change(self):
        self.told, self.poll_next = True, 0.0
        self._poll_state()                                   # still one on the way: _on_state_poll asks again

    def _position_seen(self, slot: int):
        name = self.patch.name if self.patch and slot == self.position else self.names[slot] if self.names and 0 <= slot < len(self.names) else ""
        self.presetPlays.emit(slot, name)

    def _on_state_poll(self, record, status):
        """The pedal's patch as it is now: footswitch presses and knobs turned on the pedal show up here. If the pedal switched to
        another preset or changed the chain, load it as a whole."""
        asked, self.poll_sent, now = self.poll_sent, 0.0, time.monotonic()
        if asked:
            self.poll_next = now + SHARE * (now - asked)
        if self.told:                                        # changed again while this one was read
            self.poll_next = 0.0
            QTimer.singleShot(0, self, self._poll_state)
        self._show_output(status)
        if (self.pending or self.sent or self.pending_exp or self.pending_inserts
                or self.fields_edited or (asked or now) < self.last_edit + EDIT_S):
            self.told = True
            return                                           # an answer that may predate our own change: ask again soon
        seen = bytes(record), status, self.last_edit
        if seen == self.poll_seen and self.patch is not None and status["position"] == self.position:
            return                                           # nothing happened: ten times a second is too often to look at it all again
        self.poll_seen = seen
        if status["position"] != self.position:
            self._on_patch(record, status)
            return
        try:
            now = model.parse_record(record, self.cat)
        except (model.NotNative, ValueError):
            return
        if not self._same_layout(now):
            self._on_patch(record, status)
            return
        if self.stepping:
            return
        renamed = now.name != self.patch.name
        self._note_when_quiet()
        self._take_over(now)
        if self.comparing:
            self.saved_key = key(self.patch)
        else:
            self.history.absorb(self.patch)                  # a footswitch: no step, and Undo leaves it as it is
            if not self.modified and not status["modified"]:
                self.saved = copy(self.patch)                # nor is it a change to save
        if status["modified"] != self.modified:
            if self.modified:                                # stored on the pedal itself
                self.saved = None
            self.modified = status["modified"]
        self._update_state()                                 # also a knob turned back on the pedal itself
        if renamed and self.names:
            self._fill_presets()

    def _same_layout(self, now) -> bool:
        """The page already shows these blocks, with these expression links and these footswitches: only values can differ."""
        def links(patch):
            return [(x.block_id, x.parameter) for x in patch.links]

        def layout(patch):
            return [(b.id, b.family, b.algorithm_id, b.footswitch, b.midi_switch) for b in patch.blocks]
        return self.patch is not None and layout(now) == layout(self.patch) and links(now) == links(self.patch)

    def _take_over(self, now):
        """Show the values of `now` (same layout) without building the page again: that would take a knob out of the user's hand."""
        self._keep_newer_edits(now)
        selected = self.patch.blocks[self.selected] if self.patch.blocks else None
        before = self._views(selected)
        for block, new, tile in zip(self.patch.blocks, now.blocks, self.chain.tiles):
            block.values[:] = new.values
            if block.enabled != new.enabled:
                block.enabled = new.enabled
                tile.switch.blockSignals(True)
                tile.switch.setChecked(new.enabled)
                tile.switch.blockSignals(False)
                tile.update()
        self.patch.name, self.patch.level, self.patch.tempo, self.patch.pedal_volume = now.name, now.level, now.tempo, now.pedal_volume
        self.patch.volume_before, self.patch.pedal_on_knobs = now.volume_before, now.pedal_on_knobs
        if not self.pending_exp:
            for mine, new in zip(self.patch.links, now.links):
                mine.heel, mine.toe = new.heel, new.toe
        self._show_fields()
        if self._views(selected) != before:                  # a Sync switch: other kinds of controls
            self._show_block()
        else:
            self._sync_controls()
        self._show_effect_choice()

    @staticmethod
    def _views(block):
        return [block.view(p) for p in block.effect.params] if block and block.effect else []

    def _keep_newer_edits(self, now):
        """`now` was read before the pedal got the knob changes that are still on their way: they win. The worker answers in order, so
        a change without an answer is newer than any patch that arrives."""
        old = {b.id: b for b in self.patch.blocks} if self.patch else {}
        new = {b.id: b for b in now.blocks}
        for key in {*self.pending, *self.sent}:
            block, index = key
            a, b = old.get(block), new.get(block)
            if a is None or b is None or a.algorithm_id != b.algorithm_id or b.effect is None:
                self.pending.pop(key, None)                  # that effect is gone
                self.sent.pop(key, None)
                continue
            param = next((p for p in b.effect.params if p.index == index), None)
            for p in [param, *b.synced_by(param)] if param else []:      # a Sync switch restarts what it re-purposes
                b.values[p.slot] = a.values[p.slot]

    def _sync_controls(self):
        """The controls on the page show the patch's values, except the ones the user is moving."""
        self.sync_timer.stop()
        block = self.patch.blocks[self.selected] if self.patch and self.patch.blocks else None
        if block is None or block.effect is None:
            return
        shown = [(k, block.value(p)) for p in block.effect.params if (k := self.knobs.get(p.index))
                 and (block.id, p.index) not in self.pending and (block.id, p.index) not in self.sent]
        link = self._shown_link(block)
        if self.exp_knobs and link and not self.pending_exp:
            shown += zip(self.exp_knobs, (link.heel, link.toe))
        for knob, value in shown:
            if knob.busy():                                  # an old echo would pull it back: later
                self.sync_timer.start()
            else:
                knob.set_value(value)
        self._show_pedal()

    def _show_effect_choice(self):
        """The effect list shows the selected block's effect (also after the pedal refused another one)."""
        block = self.patch.blocks[self.selected] if self.patch and self.patch.blocks else None
        if block is not None and block.effect is not None:
            self.effect_combo.blockSignals(True)
            self.effect_combo.setCurrentIndex(self.effect_combo.findData(_place(block.effect)))
            self.effect_combo.blockSignals(False)

    def _show_power(self, _on=None):
        """The frequencies or the riff take its place in a window where both would push the knobs out of sight: one wants to turn and look."""
        room = self.lower.viewport().height() >= POWER_AND_FREQUENCIES
        self.power.setVisible(self.patch is not None and (room or not (self.spectrum_btn.isChecked() or self.riff_btn.isChecked())))

    def _mark_usb_off(self):
        """Dim the blocks the pedal switched off because USB audio streams (the preset itself is unchanged)."""
        ids = self.usb_off_ids if self.patch is not None else set()
        for b, tile in zip(self.patch.blocks if self.patch is not None else [], self.chain.tiles):
            off = b.id in ids
            if tile.usb_off != off:
                tile.usb_off = off
                tile.update()

    def _on_diagnostics(self, info):
        """The pedal's own load numbers (None: this firmware does not have them, so stop asking)."""
        if info is None:
            self.power_timer.stop()
        self.power.set_measured(info)
        if info and "limit_standalone" in info and (info["limit_standalone"], info["limit_usb"]) != (self.cat.cpu_budget, self.cat.cpu_budget_usb):
            self.cat.cpu_budget, self.cat.cpu_budget_usb = info["limit_standalone"], info["limit_usb"]     # what the pedal really uses now
            if self.patch is not None:
                self.power.set_chain(self.patch.blocks, self.cat, self.patch.links)
        ids = set(info.get("usb_shed_ids", ())) if info and info.get("usb_audio") else set()
        if ids != self.usb_off_ids:
            self.usb_off_ids = ids
            self._mark_usb_off()

    CABINET_TIPS = {
        "Low Cut": tr("Takes away the bass below this frequency: less boom, more room for the bass guitar"),
        "Hi Cut": tr("Takes away the treble above this frequency: less fizz"),
        "Mic": tr("Where the microphone looks: at the edge of the speaker (darker), as recorded (0), at its middle (brighter)"),
        "Distance": tr("Moves the microphone away from the speaker: the extra bass of a close microphone goes"),
        "Cab 2": tr("A second cabinet that plays together with this one. The pedal puts both in phase and makes them equally loud"),
        "Blend": tr("How much of each cabinet: -50 is the first alone, 0 both alike, 50 the second alone"),
        "Spread": tr("Moves the two cabinets apart in stereo: the first to the left, the second to the right"),
        "Room": tr("Puts a studio room around the cabinets, in stereo"),
    }

    def captures_changed(self, slots):
        """The pedal's capture slots were read: the NAM block's Capture knob shows their names."""
        self.capture_names = [s["name"] if s else None for s in slots]
        if self.patch:
            self._show_block()

    def _capture_view(self, block, view):
        """The NAM effect's Capture knob lists the stored capture names (slots 1 to 10) instead of the built-in generic labels, and
        a cabinet's Cab 2 the names of the user's cabinets."""
        if block.family == model.CABINET_FAMILY and view.index == model.SECOND_CABINET and self.cat.cab_names:
            first = model.FACTORY_CABINETS
            return replace(view, choices=tuple(self.cat.cab_names.get(i - first) or text for i, text in enumerate(view.choices)))
        if self.capture_names is None or block.effect is None or block.effect.name != "NAM" or view.index != 0:
            return view
        labels = tuple(n if n else tr("Empty {n}", n=i) for i, n in enumerate(self.capture_names, 1))
        return replace(view, choices=labels, max=view.min + len(labels) - 1)

    # ---------------------------------------------------------------- data from the pedal
    def _on_names(self, names):
        self.names = names
        self.labels.follow(names)
        self.nameless.follow(names)
        self._fill_presets()

    def _on_failed(self, message):
        if self.dumping:
            self._dump_error = message                       # shown on the Pedal settings page
            return
        self.after_save = None
        self._say(message, bad=True)
        self._restore_selection()

    def _on_saved(self, slot, name):
        self.labels.renamed(slot, name)
        self.saved = None                                    # another one now; known again as soon as the page shows it without changes
        self._update_state()
        self._say(tr("Saved to the pedal."))
        then, self.after_save = self.after_save, None
        if then:
            then()

    def _on_saved_as(self, slot, name):
        self.nameless.note(slot, name == model.EMPTY_NAME)
        self.labels.copied(self.position, slot, name)
        self._fill_presets()
        number = f"{slot + 1:02d}"
        self._say(tr("Saved a copy as \u201c{name}\u201d in slot {slot}. This preset still has unsaved changes.", name=name, slot=number)
                  if self._has_changes() else tr("Saved a copy as \u201c{name}\u201d in slot {slot}.", name=name, slot=number))

    def _on_preset_deleted(self, slot, name):
        self.nameless.note(slot, False)
        self.labels.renamed(slot, "")
        self._fill_presets()
        number = f"{slot + 1:02d}"
        self._say(tr("Deleted \u201c{name}\u201d. Slot {slot} is empty now.", name=name, slot=number) if name
                  else tr("Slot {slot} is empty now.", slot=number))

    # ---- the order of the presets
    def _move_presets(self, rows, start):
        """The presets of these rows go to `start` and the slots after it."""
        if not (self.connected_ok and self.protocol >= REMOTE_PROTOCOL and self.names and self.preset_list.may_move):
            return
        moves = model.moves_together(len(self.names), rows, start)
        if moves:
            self.preset_list.may_move = False                # until the pedal has the new order: the numbers are not right before
            if len(moves) > 3:
                self._say(tr("Moving the presets…"))
            self._movePresets.emit(moves, rows)

    def _ask_slot(self, slot):
        rows = self.preset_list.together(slot)
        if len(rows) > 1:
            number, ok = QInputDialog.getInt(self, tr("Move presets"), trn(
                len(rows), "First slot for the {n} preset:", "First slot for the {n} presets, which then stand one after the other:"),
                rows[0] + 1, 1, len(self.names) - len(rows) + 1)
            if ok:
                self._move_presets(rows, number - 1)
            return
        number, ok = QInputDialog.getInt(self, tr("Move preset"), tr("Slot for “{name}” (the presets in between move by one):",
                                                                     name=self._preset_name(slot)), slot + 1, 1, len(self.names))
        if ok and number - 1 != slot:
            self._move_presets([slot], number - 1)

    def _on_presets_moved(self, moves, rows):
        """The same preset plays on, with its unsaved changes; only the numbers are others."""
        self.preset_list.may_move = self.connected_ok and self.protocol >= REMOTE_PROTOCOL
        if not moves or not self.names:
            return
        name, now = self._preset_name(rows[0]), list(rows)
        for source, target in moves:
            self.names.insert(target, self.names.pop(source))
            self.labels.moved(source, target)
            self.nameless.moved(source, target)
            self.position = model.moved_position(self.position, source, target)
            now = [model.moved_position(row, source, target) for row in now]
        self.slot_badge.setText(f"P{self.position + 1:02d}")
        self.spectrum.set_preset(self.position, self.patch.name if self.patch else "")
        self._position_seen(self.position)
        self._remember_preset()
        self._fill_presets()
        self._choose_rows(now if len(now) > 1 else [self.position])
        self._update_state()
        if len(now) == 1:
            self._say(tr("“{name}” is in slot {slot} now.", name=name, slot=f"{now[0] + 1:02d}"))
        elif max(now) - min(now) == len(now) - 1:            # not if the pedal refused in the middle: that is what it says then
            self._say(trn(len(now), "{n} preset moved: slots {first} to {last}.", "{n} presets moved: slots {first} to {last}.",
                          first=f"{min(now) + 1:02d}", last=f"{max(now) + 1:02d}"))

    def _choose_rows(self, rows):
        self.preset_list.blockSignals(True)
        for i in range(self.preset_list.count()):
            self.preset_list.item(i).setSelected(i in rows)
        self.preset_list.setCurrentRow(self.position, QItemSelectionModel.NoUpdate)
        self.preset_list.blockSignals(False)

    def _restore_selection(self):
        if 0 <= self.position < self.preset_list.count():
            self.preset_list.blockSignals(True)
            self.preset_list.setCurrentRow(self.position)
            self.preset_list.item(self.position).setSelected(True)
            self.preset_list.blockSignals(False)

    def _show_current(self):
        several = len(self.preset_list.selectedItems()) > 1
        self.preset_list.setCurrentRow(self.position, QItemSelectionModel.NoUpdate if several else QItemSelectionModel.ClearAndSelect)

    def _preset_chosen(self, item):
        """A click loads the preset. With Ctrl or Shift it only chooses it, together with others, for the menu."""
        if QApplication.keyboardModifiers() & (Qt.ControlModifier | Qt.ShiftModifier):
            QTimer.singleShot(0, self, self._keep_selection)
        else:
            self._preset_clicked(item)

    def _keep_selection(self):
        self.preset_list.blockSignals(True)
        if 0 <= self.position < self.preset_list.count():    # the next click without a key must be a change, whatever it hits
            self.preset_list.setCurrentRow(self.position, QItemSelectionModel.NoUpdate)
        self.preset_list.blockSignals(False)

    def _chosen_presets(self, slot) -> list:
        """The marked presets if this one is among them. Empty slots and hidden rows do not count."""
        rows = sorted(i.data(Qt.UserRole) for i in self.preset_list.selectedItems())
        return [i for i in rows if not self._is_empty(i) and not self.preset_list.isRowHidden(i)] if slot in rows else [slot]

    def _equal_loudness(self, slots):
        if not self._confirm_discard():
            return
        self.beat.stop()
        self.riff.stop()
        self._forget_edits()
        self.steps.clear()
        self.comparing = False
        self.redraw = True
        self.history.start(None)                             # every preset is loaded as it is saved
        dialog = self._levels = LevelDialog([(i, self._preset_name(i)) for i in slots], self.riff.studio, self.riff.sound, self)
        dialog.measure.connect(self._measurePresets)
        dialog.try_knobs.connect(self._tryKnobs)
        dialog.write.connect(self._write_levels)
        for signal, slot in ((self.worker.presetMeasured, dialog.preset_measured), (self.worker.measuringEnded, dialog.measuring_ended),
                             (self.worker.knobsTried, dialog.knobs_tried), (self.worker.tryingEnded, dialog.trying_ended),
                             (self.worker.presetWritten, dialog.preset_written), (self.worker.writingEnded, dialog.writing_ended)):
            signal.connect(slot)
        self.state_timer.stop()                              # the pedal goes from preset to preset meanwhile
        self.power_timer.stop()
        dialog.finished.connect(self._levels_closed)
        dialog.open()

    def _write_levels(self, changes):
        self.redraw = True
        self.history.start(None)                             # the new level of the preset that plays is no step for Undo
        self._writeLevels.emit(changes)

    def _levels_closed(self):
        self._levels.deleteLater()
        self._levels = None
        if self.connected_ok:
            self.state_timer.start()
            self.power_timer.start()

    def _on_slot_name(self, position, name):
        if position < len(self.names):
            self.names[position] = name
            self.labels.renamed(position, name)
            if position != self.position:
                self._fill_presets()

    def _fill_presets(self):
        self._note_nameless()
        self.preset_list.blockSignals(True)
        if self.preset_list.count() != len(self.names):     # keep the items otherwise: a new list scrolls back to the top
            self.preset_list.clear()
            for i in range(len(self.names)):
                item = QListWidgetItem()
                item.setData(Qt.UserRole, i)
                self.preset_list.addItem(item)
        for i, n in enumerate(self.names):
            name, empty = self._preset_name(i), self._is_empty(i)
            tags = "" if empty else " ".join("#" + t for t in self.labels.tags(i))
            gap = f" {STAR} " if self.labels.star(i) and not empty else "    "
            self.preset_list.item(i).setText(f"{i + 1:02d}{gap}{tr('Empty') if empty else tr('(no name)') if model.is_empty_name(name) else name}")
            self.preset_list.item(i).setToolTip(tags)
            self.preset_list.item(i).setForeground(QColor(C["empty"] if empty else C["text"]))
        if 0 <= self.position < self.preset_list.count() and self.preset_list.currentRow() != self.position:
            self._show_current()                            # scrolls to it: only when the preset really changed
        self.preset_list.blockSignals(False)
        self._filter_presets()

    def _filter_presets(self, _text=None):
        """Hide the rows the search does not mean, and empty slots if the list's menu says so. The preset that plays stays, unless
        a search is on."""
        words = self.preset_search.text().lower().split()
        tagged, query = [w for w in words if w.startswith("#")], " ".join(w for w in words if not w.startswith("#"))
        if self.only not in (None, STAR, *self.labels.all_tags()):
            self.only = None                                 # its last preset lost the tag
        self.only_btn.setCheckable(self.only is not None)
        self.only_btn.setChecked(self.only is not None)
        self.only_btn.setText(STAR if self.only in (None, STAR) else "#" + self.only)
        self.only_btn.setToolTip(tr("Show favorites or a tag") if self.only is None else
                                 tr("Shown: {what}", what=tr("Favorites") if self.only == STAR else "#" + self.only))
        for i in range(self.preset_list.count()):
            name = (self.patch.name if self.patch and i == self.position else self.names[i]) if i < len(self.names) else ""
            tags = self.labels.tags(i)
            texts = f"{i + 1:02d}", f"P{i + 1:02d}", name, *tags
            hidden = not self._wanted(i) or (
                not (all(any(("#" + t.lower()).startswith(w) for t in tags) for w in tagged) and (not query or finding.matches(query, *texts))) if words
                else self.hide_empty.isChecked() and self._is_empty(i) and i != self.position)
            if self.preset_list.isRowHidden(i) != hidden:
                self.preset_list.setRowHidden(i, hidden)
        nothing = bool(words) and all(self.preset_list.isRowHidden(i) for i in range(self.preset_list.count()))
        self.no_preset.setText(tr("Nothing found for “{name}”.", name=self.preset_search.text().strip()))
        self.no_preset.setVisible(nothing)
        self.preset_list.setVisible(not nothing)

    def _on_patch(self, record, status, inserted=None):
        selected_id, self.poll_seen = None, None
        self._show_output(status)
        not_saved = self.position != status["position"] and "save" in self.steps       # it waited for a step that did not come any more
        if self.position != status["position"]:
            self._forget_edits()                             # they were meant for the preset before
            self.last_edit = 0.0                             # so follow the pedal to the next one at once
            self.marks.clear()
            self.steps.clear()
            self.comparing, self.saved = False, None
            self.history.start(None)
        elif self.patch and self.patch.blocks:
            selected_id = self.patch.blocks[self.selected].id
        same_preset = self.position == status["position"]
        before = [b.id for b in self.patch.blocks] if self.patch and same_preset else []
        self.position, self.modified = status["position"], status["modified"]
        QTimer.singleShot(0, self, self._remember_preset)
        try:
            now = model.parse_record(record, self.cat)
            if same_preset and inserted is None and not self.redraw and self._same_layout(now):
                self._say("")
                self._take_over(now)
                self._first_patch()
                self._note_when_quiet()
                self._update_state()
                if self.names:
                    self._fill_presets()
                return
            self._keep_newer_edits(now)
            self.patch, self.redraw = now, False
        except model.NotNative as e:
            self.patch = None
            self._say(tr("{error} Pick another preset, or load an OpenGP100 preset into this slot first.", error=e), bad=True)
        except ValueError as e:
            self.patch = None
            self._say(tr("Could not read this preset: {error}", error=e), bad=True)
        else:
            self._say("")
        if self.patch:
            # Positions shift on move/remove. Only a successful insert selects a new block.
            fallback = min(self.selected, max(0, len(self.patch.blocks) - 1))
            if len(before) > model.FIXED_BLOCKS >= len(self.patch.blocks):
                # A long chain that became a short one has new block ids (0, 1, 2 ... in order): go by position.
                self.marks.clear()
                if selected_id not in self.removing:
                    fallback = min(fallback, max(0, self.selected - sum(b in self.removing for b in before[:self.selected])))
                selected_id = None
            self.selected = (inserted if inserted is not None and 0 <= inserted < len(self.patch.blocks)
                             else next((i for i, b in enumerate(self.patch.blocks) if b.id == selected_id), fallback))
        self.spectrum.set_preset(self.position, self.patch.name if self.patch else "")
        self._position_seen(self.position)
        self._rebuild()
        self._first_patch()
        self._note_when_quiet()
        self._update_state()
        if self.names:
            self._fill_presets()
        if not_saved:
            self.after_save = None
            self._say(tr("The preset was not saved. {error}", error=EditorWorker.SWITCHED), bad=True)

    def _first_patch(self):
        """After a new connection: the steps from before are only good for the preset they were made in."""
        if self.reconnected and self.history.now and self.patch and self.patch.name != self.history.now.name:
            self.history.start(None)
        if self.reconnected:
            self.saved_sure = False
        self.reconnected = False

    def _has_changes(self):
        return bool(self.comparing or self.pending_inserts or self.fields_edited or self.pending or self.sent or self.pending_exp
                    or self.modified and not self._as_saved())

    def _as_saved(self) -> bool:
        """Everything was turned back to what is stored. The pedal calls a preset modified after any edit, also then."""
        return self.saved_sure and None not in (self.saved, self.patch) and key(self.patch) == key(self.saved)

    def unsaved(self) -> bool:
        """The pedal is connected and its preset has changes that are not saved."""
        return self.connected_ok and self.patch is not None and self._has_changes()

    def save_and(self, then):
        """Save, and call `then` once the pedal has said that it did."""
        self.after_save = then
        self._save_current()

    def _update_state(self):
        dirty = self._has_changes()
        if not dirty and not self.modified:
            self.saved, self.saved_sure = copy(self.patch) if self.patch else None, True
        self._show_history()
        self.state_label.setText(f'<span style="color:{C["accent"]}">{tr("A: saved version")}</span>' if self.comparing else
                                 f'<span style="color:{C["warn"]}">● {tr("Unsaved")}</span>' if dirty
                                 else f'<span style="color:{C["muted"]}">{tr("All changes saved")}</span>')
        self.save_btn.setEnabled(self.connected_ok and self.patch is not None and dirty)
        self.file_btn.setEnabled(self.connected_ok and self.protocol >= self.DELETE_PROTOCOL)
        self.save_btn.setText(tr("Back to mine (B)") if self.comparing else tr("Save"))
        self.save_btn.setToolTip(tr("The saved version plays now. Go back to your changes, then you can save them") if self.comparing else
                                 tr("Save to pedal: store this preset in its slot"))
        self.discard_btn.setText(tr("Keep saved (A)") if self.comparing else tr("Discard"))
        self.discard_btn.setToolTip(tr("Stay with the saved version and drop your changes. Undo (Ctrl+Z) brings them back") if self.comparing else
                                    tr("Discard changes: go back to this preset as it was last saved on the pedal"))
        self.save_as_btn.setEnabled(self.connected_ok and self.patch is not None and self.protocol >= self.SAVE_AS_PROTOCOL)
        self.save_as_btn.setVisible(not self.comparing)      # the copy would be of the saved version
        self.discard_btn.setEnabled(self.connected_ok and dirty)
        self._fit_footer()

    # ---------------------------------------------------------------- drawing the patch
    @property
    def can_chain(self) -> bool:
        return self.connected_ok and self.protocol >= 2

    def _rebuild(self):
        keyboard = self.chain.has_focus()
        self.chain.clear()
        self.title.setVisible(self.patch is None)
        self.slot_badge.setText(f"P{self.position + 1:02d}")
        self.empty_btn.setVisible(self.patch is None and self.connected_ok and self.protocol >= 2)
        self._show_fields()
        self._show_pedal_button()
        for w in (self.chain_card, self.power, self.panel):             # nothing to show for a slot without an OpenGP100 preset
            w.setVisible(self.patch is not None)
        self._show_power()
        if self.patch is None:
            self._clear_knobs()
            self.effect_title.setText("")
            self.effect_combo.clear()
            self.panel.setEnabled(False)
            return
        self.panel.setEnabled(self.connected_ok)
        self.power.set_chain(self.patch.blocks, self.cat, self.patch.links)
        for i, b in enumerate(self.patch.blocks):
            pic = effect_icons.pixmap(b.family, b.effect.index if b.effect else None, 2)
            family = self.cat.group(b.effect) if b.effect else self.cat.families[b.family] if b.family < len(self.cat.families) else "?"
            tile = Tile(family, self.cat.label(b.effect) if b.effect else tr("Unknown"), b.enabled, i == self.selected, pic, i,
                        exp=bool(self.patch.links_of(b.id)), color=family_color(b.family), footswitch=b.footswitch)
            about = self.NOT_ON_PEDAL if self.cat.missing(b.effect) else self.cat.about(b.effect) if b.effect else ""
            if b.midi_switch:
                tile.setToolTip(tile.toolTip().replace("\n", "\n" + self._midi_name(b.midi_switch) + "\n", 1))
            if about:
                first, _, rest = tile.toolTip().partition("\n")
                tile.setToolTip(f"{first}\n{about}\n{rest}")
            tile.clicked.connect(lambda i=i: self._tile_clicked(i))
            tile.picked.connect(lambda whole_range, i=i: self._pick(i, whole_range))
            tile.toggled.connect(lambda on, b=b: self._toggle(b, on))
            tile.contextRequested.connect(lambda pos, i=i: self._tile_menu(i, pos))
            tile.keyPressed.connect(lambda what, i=i: self._tile_key(i, what))
            self.chain.add(tile)
        count = len(self.patch.blocks)
        add = AddTile(self.can_chain and count < self.max_blocks)
        add.clicked.connect(self._add_behind)
        self.chain.add(add, is_tile=False)
        self._show_count(count)
        if count >= self.max_blocks:
            add.hide()      # only after it has its parent: showing a widget without one opens a window for a moment
        self.chain.finish()
        self.chain_scroll.fit()
        self.chain_scroll.show_tile(self.selected)
        if keyboard and self.patch.blocks:                               # the arrow keys go on from the same effect
            self.chain.tiles[self.selected].setFocus()
        self._mark_usb_off()
        self._show_footswitches()
        self._show_marks()
        self._show_block()

    def _show_count(self, count):
        full = count >= self.max_blocks
        if self.max_blocks <= model.FIXED_BLOCKS:            # firmware up to 0.5.4: eight places, however much power is left
            self.chain_count.setText(tr("{n} of {limit} effects. Remove one to add another.", n=count, limit=self.max_blocks) if full
                                     else tr("{n} of {limit} effects", n=count, limit=self.max_blocks))
            self.chain_count.setToolTip(tr("With the firmware on this pedal a preset holds up to {limit} effects, also when the "
                                           "pedal has power left. Newer firmware (Firmware → Update pedal) takes as many as the power allows.",
                                           limit=self.max_blocks))
        else:
            self.chain_count.setText(trn(count, "{n} effect. A preset cannot hold more.", "{n} effects. A preset cannot hold more.") if full
                                     else trn(count, "{n} effect", "{n} effects"))
            self.chain_count.setToolTip(tr("You can add effects as long as the pedal has power left. Effects that are switched off count too."))

    def _show_footswitches(self):
        """The overview line under the chain."""
        groups = []
        for tag, values in (("−", (model.FS_MINUS, model.FS_BOTH)), ("+", (model.FS_PLUS, model.FS_BOTH)),
                            (FOOTSWITCH_TAGS[model.FS_TOE][0], (model.FS_TOE,))):
            names = [self.cat.label(b.effect) if b.effect else tr("Unknown") for b in self.patch.blocks if b.footswitch in values]
            if names:
                groups.append((tag, names))
        self.fs_overview.set_groups(groups)

    def _show_fields(self):
        """Name / level / tempo boxes follow the pedal's copy (no signals: they only send what the user types)."""
        self.fields_row.setVisible(self.patch is not None)
        self.fields_row.setEnabled(self.connected_ok and self.protocol >= 3)
        if self.protocol and self.protocol < 3:
            self.name_edit.setToolTip(tr("Renaming needs pedal firmware 0.3.6 or newer (Firmware → Update pedal)"))
        if self.patch is None:
            return
        if self.name_slot != self.position or not (self.name_edit.hasFocus() or "name" in self.fields_edited):
            self.name_slot = self.position
            if self.name_edit.text() != self.patch.name:
                self.name_edit.setText(self.patch.name)
        for field, w, v in (("level", self.level_spin, min(self.patch.level, 99)), ("tempo", self.tempo_spin, self.patch.tempo)):
            if field not in self.fields_edited:
                w.blockSignals(True)
                w.setValue(v)
                w.blockSignals(False)
        self.beat.set_preset_tempo(self.tempo_spin.value())

    def _level_changed(self, value):
        if value > 99:                                      # the pedal's P-VOL knob stops working at 100, so 99 is the top
            self.level_spin.setValue(99)                    # (re-enters here with 99)
            return
        self._fields_changed("level")

    def _fields_changed(self, field):
        self.fields_edited.add(field)
        self.fields_timer.start()
        self._update_state()

    def _name_refused(self):
        full = len(self.name_edit.text()) >= self.name_edit.maxLength()
        self._say(tr("A preset name has at most 11 characters.") if full else PEDAL_TEXT_HINT, bad=True)

    def _send_fields_now(self):
        if self.fields_edited:
            self.fields_timer.stop()
            self._send_fields(leaving=True)

    def _send_fields(self, leaving=False):
        edited, self.fields_edited = self.fields_edited, set()
        if not self.patch or self.protocol < 3:
            return
        # the pedal takes all three at once: what the user did not touch goes back as the pedal has it, not as an old box shows it
        name, level = self.patch.name, min(self.patch.level, 100)
        tempo = min(max(self.patch.tempo, self.tempo_spin.minimum()), self.tempo_spin.maximum())     # an empty slot can hold 0
        if "name" in edited:
            name = self.name_edit.text().strip()
            if not name and self.name_edit.hasFocus() and not leaving:
                self.fields_edited = {"name"}               # emptied to type a new one: wait for it
                name = self.patch.name
            elif not name and self.patch.name:
                self._say(tr("A preset needs a name: without one its slot looks empty."), bad=True)
                name = self.patch.name
                self.name_edit.setText(name)
        level = self.level_spin.value() if "level" in edited else level
        tempo = self.tempo_spin.value() if "tempo" in edited else tempo
        if not edited or (name, level, tempo) == (self.patch.name, self.patch.level, self.patch.tempo):
            self._update_state()
            return
        self._flush()
        self.patch.name, self.patch.level, self.patch.tempo = name, level, tempo
        self.modified = True
        self._update_state()
        self._setFields.emit(self.position, name, level, tempo)

    def _clear_knobs(self):
        self.knobs = {}
        self.knob_grid.clear()
        while self.exp_holder.count():
            w = self.exp_holder.takeAt(0).widget()
            if w:
                release_focus(w)
                w.hide()
                w.deleteLater()
        self.exp_row.hide()
        self.exp_knobs = ()

    def _show_block(self):
        self._clear_knobs()
        block = self.patch.blocks[self.selected] if self.patch and self.patch.blocks else None
        known = block is not None and block.footswitch < len(FOOTSWITCH_NAMES)
        self.fs_btn.setText(tr("Footswitch: {name} ▾", name=FOOTSWITCH_NAMES[block.footswitch]) if known else tr("Footswitch ▾"))
        self.fs_btn.setEnabled(known and self.protocol >= self.FOOTSWITCH_PROTOCOL)
        self.midi_btn.setText(tr("MIDI: {n} ▾", n=block.midi_switch) if block and block.midi_switch else tr("MIDI ▾"))
        has_midi = self.protocol >= MIDI_SWITCH_PROTOCOL
        self.midi_btn.setEnabled(block is not None and has_midi)
        self.midi_btn.setToolTip(tr("Choose the button of a MIDI foot controller that switches this effect on and off") if has_midi
                                 else tr("Needs newer pedal firmware (Firmware → Update pedal)"))
        self.effect_combo.blockSignals(True)
        self.effect_combo.clear()
        if block is None:
            self.browse_btn.hide()
            self.effect_title.setText(tr("No effects yet: use the + button above"))
            self.effect_combo.blockSignals(False)
            return
        self.browse_btn.show()
        fam = self.cat.families[block.family]
        group = self.cat.group(block.effect) if block.effect else fam
        absent = self.cat.missing(block.effect)
        self.effect_title.setText(group.upper() + ("  ·  " + tr("not in the pedal's firmware") if absent else ""))
        self.effect_title.setToolTip(self.NOT_ON_PEDAL if absent else "")
        self.effect_title.setStyleSheet(f"color:{family_color(block.family)}")
        # the same group as in the big list: Pitch, not the pedal's family that has half of the others in it
        effects = list(next((members for title, members in self.cat.shelves() if title == group), []))
        effects = [e for e in effects if not (self.cat.missing(e) or self.cat.is_twin(e))]
        if block.effect and block.effect not in effects:
            effects.append(block.effect)
        effects.sort(key=lambda e: (e.name.startswith("User "), self.cat.label(e).lower() if not e.name.startswith("User ") else e.name))
        for row, e in enumerate(effects):
            self.effect_combo.addItem(effect_icons.icon(e.family, e.index), self.cat.label(e), _place(e))
            self.effect_combo.setItemData(row, self.cat.about(e), Qt.ToolTipRole)
        self.effect_combo.setToolTip(self.cat.about(block.effect) if block.effect else "")
        if block.effect:
            self.effect_combo.setCurrentIndex(effects.index(block.effect))
        else:
            self.effect_combo.setCurrentIndex(-1)
            self.effect_combo.setPlaceholderText(tr("Unknown {group} effect", group=fam))
        self.effect_combo.blockSignals(False)
        if block.effect is None or absent:
            return
        for p in block.effect.params:
            k = make_control(self._capture_view(block, block.view(p)))
            k.accent = family_color(block.family)
            if block.family == model.CABINET_FAMILY and p.name in self.CABINET_TIPS:
                k.setToolTip(self.CABINET_TIPS[p.name])
            k.set_value(block.value(p))
            k.valueChanged.connect(lambda v, b=block, p=p: self._knob_changed(b, p, v))
            if self.can_chain and p.linkable:
                k.exp_state = self.patch.link_number(block.id, p.index) is not None
                k.expressionToggled.connect(lambda on, b=block, p=p: self._expression_toggled(b, p, on))
            self.knobs[p.index] = k
            self.knob_grid.add(k)
        link = self._shown_link(block)
        if link:
            names = {p.index: p.name for p in block.effect.params}
            param = next((p for p in block.effect.params if p.index == link.parameter), None)
            if param:
                linked = [(x, p) for x in self.patch.links_of(block.id) for p in block.effect.params if p.index == x.parameter]
                self.exp_text.setText(tr("Pedal moves<br>{knob}", knob=f"<b style='color:{C['text']}'>{names[link.parameter]}</b>") if len(linked) < 2
                                      else tr("Which knob to set up:"))
                self.exp_row.set_links([(p.index, p.name, tr("Heel and toe of {knob}", knob=p.name)) for _, p in linked], link.parameter)
                self.exp_row.setToolTip(tr("The expression pedal moves this knob from the heel value to the toe value. ") + (
                    tr("It can move up to three knobs of a preset, also of different effects.") if self.exp_links > 1 else
                    tr("A preset has one expression link: linking another knob moves it.")))
                view = block.view(param)
                heel = make_control(view, tr("Heel"), view.min)
                toe = make_control(view, tr("Toe"), view.max)
                heel.set_value(link.heel)
                toe.set_value(link.toe)
                for kn in (heel, toe):
                    kn.valueChanged.connect(lambda _v, b=block, p=param: self._exp_range_changed(b, p))
                    self.exp_holder.addWidget(kn)
                self.exp_knobs = (heel, toe)
                self._show_pedal()
                self.exp_row.show()

    # ---------------------------------------------------------------- user actions
    def _select(self, i):
        self._unmark()
        if self.patch and i != self.selected:
            self._finish_edits()
            self.selected = i
            self._rebuild()

    def _knob_changed(self, block, param, value):
        if self.step_timer.isActive() and (block.id, param.index) != self.last_knob:
            self._note()                                     # another knob begins another step
        self.last_knob = block.id, param.index
        self.step_timer.start()
        block.values[param.slot] = value
        if block.family == model.CABINET_FAMILY:            # its second cabinet and its room cost power
            self.power.set_chain(self.patch.blocks, self.cat, self.patch.links)
        self.pending[(block.id, param.index)] = value       # newest value per knob wins
        self.modified = True
        self._update_state()
        if not self.timer.isActive():
            self.timer.start()
        synced = block.synced_by(param)
        if synced:                                          # a Sync switch: like the pedal, restart what it re-purposes
            for p in synced:
                block.values[p.slot] = block.view(p).default
                self.pending.pop((block.id, p.index), None)
            self._show_block()
            self.knobs[param.index].setFocus()              # the panel was rebuilt: keep the keyboard on the switch

    def _save_clicked(self):
        """While the saved version plays there is nothing to save, and what Save would store is not what one hears: the button leads back."""
        if not self.comparing:
            self._save_current()
        elif not (self.stepping or self.steps):              # a second click must not go to the saved version again
            self._compare()

    def _save_current(self):
        self._finish_edits()
        if self.stepping or self.steps or self.comparing:    # save the edited version, not the saved one that plays now
            self.steps += ["compare", "save"] if self.comparing and "compare" not in self.steps else ["save"]
            if not self.stepping:
                self._next_step()
        else:
            self._save.emit(self.position)

    def _refresh_current(self):
        self._finish_edits()
        self._refresh.emit()

    def _finish_edits(self):
        # Queue all deferred writes before the next worker command.
        if self.step_timer.isActive():
            self._note()                                     # what comes next is a step of its own
        self._flush()
        self._send_fields_now()

    def _flush(self):
        self.timer.stop()
        self.last_edit = time.monotonic()
        if self.pending_exp:
            link, self.pending_exp = self.pending_exp, None
            self._setExpression.emit(self.position, link, False)
        if self.pending:
            changes = [(b, i, v) for (b, i), v in self.pending.items()]
            for key in self.pending:
                self.sent[key] = self.sent.get(key, 0) + 1
            self.pending.clear()
            self._setParams.emit(self.position, changes)

    def _answered(self, key):
        left = self.sent.get(key, 0) - 1
        if left > 0:
            self.sent[key] = left
        else:
            self.sent.pop(key, None)

    def _on_applied(self, block_id, index, value):
        """The pedal clamps; show what it really applied, unless the user is already moving that knob again."""
        key = block_id, index
        self._answered(key)
        self.modified = True
        if key in self.pending or key in self.sent or not self.patch:
            return
        block = next((b for b in self.patch.blocks if b.id == block_id), None)
        param = next((p for p in block.effect.params if p.index == index), None) if block and block.effect else None
        if param is None:
            return
        block.values[param.slot] = value
        self._sync_controls()
        self._update_state()                                 # it may be back where it was

    def _on_refused(self, block_id, index):
        self._answered((block_id, index))                    # the patch that follows has the pedal's value

    def _toggle(self, block, on):
        self._finish_edits()
        block.enabled = on
        self.modified = True
        self._update_state()
        self._setEnabled.emit(self.position, block.id, on)

    def _effect_chosen(self, row):
        block = self.patch.blocks[self.selected]
        self._replace_effect(block, *divmod(self.effect_combo.itemData(row), 1000))

    def _replace_effect(self, block, family, algorithm):
        if block.effect and (family, algorithm) == (block.effect.family, block.effect.index):
            return
        self._finish_edits()
        self._replace.emit(self.position, block.id, family, algorithm)

    def _browse_effects(self):
        """The big effect list, to change the selected effect for any other one."""
        block = self.patch.blocks[self.selected] if self.patch and self.patch.blocks else None
        if block is None:
            return
        preset = self.position
        others = [b for b in self.patch.blocks if b.id != block.id]
        dialog = AddEffectDialog(self.cat, self, tr("The new effect takes position {n}.", n=self.selected + 1), others, block.effect)
        done = dialog.exec()
        if dialog.build:
            self.builderRequested.emit()
        elif done == QDialog.Accepted and dialog.choice:
            now = next((b for b in self.patch.blocks if b.id == block.id), None) if self.patch else None
            if self.position != preset or now is None or now.algorithm_id != block.algorithm_id:   # changed on the pedal meanwhile
                self._say(tr("The preset changed on the pedal in the meantime. Nothing was changed here."), bad=True)
                return
            self._replace_effect(now, *dialog.choice)

    SAVE_AS_PROTOCOL = 5

    def _save_as(self):
        """Copy the working preset into another slot, under another name. This preset stays open and keeps its unsaved changes."""
        if not self.patch:
            return
        self._finish_edits()
        source, names = self.position, self.names.copy()
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("Save as"))
        lay = QVBoxLayout(dialog)
        lay.addWidget(QLabel(tr("Store a copy of this preset in another slot.\nThis preset stays open with its unsaved changes.")))
        name = pedal_name_box(self.patch.name)
        hint = label(tr("Up to 11 Latin letters, digits and signs."), role="small")
        name.inputRejected.connect(lambda: hint.setStyleSheet(f"color:{C['warn']}"))
        slots = QComboBox()
        for i, n in enumerate(names):
            if i != source:
                slots.addItem(f"{i + 1:02d}    {n or tr('(no name)')}", i)
        # the first slot without a name after this one is a good default: it is most likely empty
        empties = [r for r in range(slots.count()) if self._is_empty(slots.itemData(r))]
        later = [r for r in empties if slots.itemData(r) > source]
        if later or empties:
            slots.setCurrentIndex((later or empties)[0])
        lay.addWidget(QLabel(tr("Name")))
        lay.addWidget(name)
        lay.addWidget(hint)
        lay.addWidget(QLabel(tr("Slot")))
        lay.addWidget(slots)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        lay.addWidget(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        text, slot = name.text().strip(), slots.currentData()
        if not text or slot is None:
            self._say(tr("Give the copy a name (1 to 11 characters)."), bad=True)
            return
        # The pedal tells names only, and an empty slot looks the same as a preset without a name.
        number = f"{slot + 1:02d}"
        ask = QMessageBox(QMessageBox.Question, tr("Overwrite preset"),
                          tr("Slot {slot} holds \u201c{name}\u201d. Replace it with this copy?", slot=number, name=names[slot]) if names[slot] else
                          tr("Slot {slot} has no name. It looks empty, but if a preset without a name is stored there, this copy "
                             "replaces it. Continue?", slot=number), QMessageBox.Yes | QMessageBox.Cancel, self)
        if ask.exec() != QMessageBox.Yes:
            return
        self._saveAs.emit(source, slot, text, names[slot])

    DELETE_PROTOCOL = 3                      # an empty preset needs NEW_PATCH and SET_FIELDS

    def _preset_menu(self, at):
        """Right click on the list of presets."""
        menu = QMenu(self)
        self._fill_preset_menu(menu, self.preset_list.itemAt(at))
        menu.exec(self.preset_list.viewport().mapToGlobal(at))

    def _fill_preset_menu(self, menu, item):
        if item is not None and self.names:
            slot = item.data(Qt.UserRole)
            name = self._preset_name(slot)
            chosen = self._chosen_presets(slot)
            self._fill_mark_menu(menu, slot, name, chosen)
            menu.addSeparator()
            n = len(chosen)
            here = self.connected_ok and not self._is_empty(slot)
            free = sum(self._is_empty(i) for i in range(len(self.names)))
            copy = menu.addAction(trn(n, "Copy {n} preset to empty slots", "Copy {n} presets to empty slots") if n > 1 else tr("Copy to an empty slot"),
                                  lambda: self._copy_presets(chosen))
            copy.setEnabled(here and self.protocol >= self.SAVE_AS_PROTOCOL and free >= n)
            menu.addAction(trn(n, "Save {n} preset to files…", "Save {n} presets to files…") if n > 1 else tr("Save to a file…"),
                           lambda: self._export_presets(chosen)).setEnabled(here)
            level = menu.addAction(trn(len(chosen), "Equal loudness for {n} preset…", "Equal loudness for {n} presets…") if len(chosen) > 1 else
                                   tr("Equal loudness… (choose several with Ctrl or Shift)"), lambda: self._equal_loudness(chosen))
            level.setEnabled(len(chosen) > 1 and self.connected_ok and self.protocol >= INPUT_PROTOCOL and self.computer.POSSIBLE
                             and self.riff.studio is not None)
            if self.protocol < INPUT_PROTOCOL:
                level.setText(tr("Equal loudness… (needs the newest firmware)"))
            many = len(self.preset_list.together(slot))
            move = menu.addAction(trn(many, "Move {n} preset to slot…", "Move {n} presets to slot…") if many > 1 else
                                  tr("Move to slot… (or drag; choose several with Ctrl or Shift)"), lambda: self._ask_slot(slot))
            move.setEnabled(self.connected_ok and self.protocol >= REMOTE_PROTOCOL)
            menu.addSeparator()
            delete = menu.addAction(trn(n, "Delete {n} preset…", "Delete {n} presets…") if n > 1 else
                                    tr("Delete \u201c{name}\u201d\u2026", name=name) if name else
                                    tr("Delete preset {slot}\u2026", slot=f"{slot + 1:02d}"),
                                    lambda: self._delete_presets(chosen) if n > 1 else self._delete_preset(slot))
            used = not self._is_empty(slot) or slot == self.position and self.patch is None
            delete.setEnabled(self.connected_ok and self.protocol >= self.DELETE_PROTOCOL and used)
            menu.addSeparator()
        menu.addActions(self.preset_list.actions())

    def _preset_name(self, slot) -> str:
        return self.patch.name if self.patch and slot == self.position else self.names[slot]

    def _is_empty(self, slot) -> bool:
        """Is nothing in this slot? The name alone does not say it: the pedal calls every new preset "Empty"."""
        if self.patch and slot == self.position:
            return model.is_empty_name(self.patch.name) and not self.patch.blocks
        return model.is_empty_name(self.names[slot]) and slot not in self.nameless

    def _note_nameless(self):
        if self.patch and not self._has_changes():           # what is stored counts, not what is being tried
            self.nameless.note(self.position, self.patch.name == model.EMPTY_NAME and bool(self.patch.blocks))

    def _delete_preset(self, slot):
        """Empty a slot of the pedal: effects, knobs, footswitches, expression pedal, name. Another preset that plays goes on playing."""
        name, playing = self._preset_name(slot), self.position
        number = f"{slot + 1:02d}"
        text = (tr("Delete \u201c{name}\u201d from slot {slot}?", name=name, slot=number) if name else
                tr("Delete the preset in slot {slot}?", slot=number)) + "\n\n" + tr(
            "Its effects, settings and name are removed from the pedal, and the slot is empty afterwards. This cannot be undone.")
        if slot != playing and self._has_changes():
            text += "\n\n" + tr("Preset {slot}, which plays now, has changes that are not saved. They are lost too.", slot=f"{playing + 1:02d}")
        box = QMessageBox(QMessageBox.Warning, tr("Delete preset"), text, QMessageBox.Cancel, self)
        delete = box.addButton(tr("Delete"), QMessageBox.DestructiveRole)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() is not delete:
            return
        if self.position != playing or self._preset_name(slot) != name:      # a footswitch, or a save on the pedal, meanwhile
            self._say(tr("The presets changed on the pedal in the meantime. Nothing was deleted."), bad=True)
            return
        self._forget_edits()
        if slot == playing:
            self.comparing = False
            self.history.start(None)                         # this cannot be undone: the dialog says so
        self.redraw = True
        self._say(tr("Deleting\u2026"))
        self._deletePreset.emit(playing, slot, name)

    def _delete_chosen(self):
        """The Delete key in the list."""
        rows = [i.data(Qt.UserRole) for i in self.preset_list.selectedItems()]
        chosen = self._chosen_presets(rows[0]) if rows else []
        if not self.connected_ok or self.protocol < self.DELETE_PROTOCOL or not chosen or self._is_empty(chosen[0]):
            return
        if len(chosen) > 1:
            self._delete_presets(chosen)
        else:
            self._delete_preset(chosen[0])

    def _names_of(self, slots) -> str:
        some = ", ".join(f"{i + 1:02d} {self._preset_name(i)}".strip() for i in slots[:12])
        return some + (" " + tr("and {n} more", n=len(slots) - 12) if len(slots) > 12 else "")

    def _delete_presets(self, slots):
        playing, names = self.position, [(i, self._preset_name(i)) for i in slots]
        text = trn(len(slots), "Delete {n} preset?", "Delete {n} presets?") + "\n\n" + self._names_of(slots) + "\n\n" + tr(
            "Their effects, settings and names are removed from the pedal, and the slots are empty afterwards. This cannot be undone.")
        if playing not in slots and self._has_changes():
            text += "\n\n" + tr("Preset {slot}, which plays now, has changes that are not saved. They are lost too.", slot=f"{playing + 1:02d}")
        box = QMessageBox(QMessageBox.Warning, tr("Delete presets"), text, QMessageBox.Cancel, self)
        delete = box.addButton(tr("Delete"), QMessageBox.DestructiveRole)
        box.setDefaultButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() is not delete:
            return
        if self.position != playing or [(i, self._preset_name(i)) for i in slots] != names:
            self._say(tr("The presets changed on the pedal in the meantime. Nothing was deleted."), bad=True)
            return
        self._through_presets(tr("Deleting\u2026"))
        self._deletePresets.emit(playing, names)

    def _through_presets(self, text):
        """The pedal goes from preset to preset now, and comes back to this one as it is saved."""
        self._forget_edits()
        self.steps.clear()
        self.comparing = False
        self.redraw = True
        self.history.start(None)
        self._say(text)

    def _copy_presets(self, slots):
        if not self._confirm_discard():
            return
        names = [(i, self.names[i] if i != self.position else self.patch.name) for i in slots]
        # behind the last one first, then from the top
        empty = [i for i in range(len(self.names)) if self._is_empty(i)]
        self._through_presets(tr("Copying…"))
        self._copyPresets.emit(self.position, names, [i for i in empty if i > slots[-1]] + [i for i in empty if i < slots[-1]])

    def _on_preset_copied(self, source, slot, name):
        self.names[slot] = name
        self.nameless.note(slot, name == model.EMPTY_NAME)
        self.labels.copied(source, slot, name)
        self._fill_presets()

    def _on_presets_done(self, what, slots, asked, error):
        """`slots`: where something was done."""
        n = len(slots)
        text = {"deleted": trn(n, "Deleted {n} preset.", "Deleted {n} presets."),
                "copied": trn(n, "Copied {n} preset to slot {where}.", "Copied {n} presets to slots {where}.",
                              where=", ".join(f"{i + 1:02d}" for i in slots))}[what] if n else ""
        if error or n < asked:
            self._say(" ".join(x for x in (text, tr("{n} were left as they are.", n=asked - n), error) if x), bad=True)
        else:
            self._say(text)

    def _export_presets(self, slots):
        if slots == [self.position]:
            self._save_to_file()
            return
        if not self._confirm_discard():
            return
        settings = app_settings()
        folder = QFileDialog.getExistingDirectory(self, tr("Folder for the presets"), settings.value("editor/preset_dir", "", str))
        if not folder or not self.connected_ok:
            return
        settings.setValue("editor/preset_dir", folder)
        self._export_to = Path(folder)
        self._through_presets(tr("Reading the presets…"))
        self._readPresets.emit(self.position, slots)

    def _on_presets_read(self, records, asked, error):
        written, problems = 0, [error] if error else []
        for slot, record in records:
            try:
                patch = model.parse_record(record, self.cat)
                name = f"{slot + 1:02d} {_file_name(patch.name)}".strip()
                path, again = self._export_to / (name + preset_file.ENDING), 1
                while path.exists():                         # never over another file
                    again += 1
                    path = self._export_to / f"{name} ({again}){preset_file.ENDING}"
                path.write_text(preset_file.dump(patch, self.capture_names, self.cat.cab_names), encoding="utf-8")
                written += 1
            except (preset_file.PresetFileError, ValueError, OSError) as e:
                problems.append(f"{slot + 1:02d}: {e}")
        text = trn(written, "Saved {n} preset to {folder}.", "Saved {n} presets to {folder}.", folder=self._export_to.name)
        self._say(" ".join([text, *problems[:3]]), bad=bool(problems) or written < asked)

    def _confirm_discard(self) -> bool:
        if not self._has_changes():
            return True
        box = QMessageBox(QMessageBox.Question, tr("Unsaved changes"),
                          tr("This preset has changes that are not saved on the pedal. Switching presets throws them away."),
                          QMessageBox.Discard | QMessageBox.Cancel, self)
        return box.exec() == QMessageBox.Discard

    def _discard(self):
        if self.comparing:                                   # one hears what stays, and Undo brings the changes back: no question
            if not (self.stepping or self.steps):
                self._discard_and_recall(self.position)
            return
        box = QMessageBox(QMessageBox.Question, tr("Discard changes"), tr("Throw away all changes since the last save?"),
                          QMessageBox.Discard | QMessageBox.Cancel, self)
        if box.exec() == QMessageBox.Discard:
            if self.pending or self.pending_exp or self.sent:
                self._note()                                 # a knob moved a moment ago: Undo brings it back too
            self._discard_and_recall(self.position)

    def _preset_clicked(self, item):
        if item is None or not self.connected_ok:
            return
        position = item.data(Qt.UserRole)
        if position == self.position:
            return
        if self.protocol >= REMOTE_PROTOCOL and not self.preset_list.may_move:      # presets are moving: this number is another preset's soon
            QTimer.singleShot(0, self, self._restore_selection)
            return
        if not self._confirm_discard():
            # Qt finishes applying the mouse selection after currentItemChanged.
            QTimer.singleShot(0, self, self._restore_selection)
            return
        self.selected = 0
        self._discard_and_recall(position)

    def _discard_and_recall(self, position):
        self._forget_edits()
        self.steps.clear()
        self.comparing = False
        self.redraw = True                                  # also the knob that was moved a moment ago goes back at once
        self._recall.emit(position)

    # ---------------------------------------------------------------- chain editing
    def _need_chain(self) -> bool:
        if self.protocol < 2:
            self._say(tr("This pedal's firmware (0.3.4) can only change knobs. Update it to 0.3.6 or newer on Firmware → Update pedal "
                         "to add, move and remove effects."), bad=True)
            return False
        return True

    def _add_behind(self):
        """The "+": the new effect goes behind the chosen one, wherever in the chain that is."""
        self._add_menu(self.selected + 1 if self.patch.blocks else 0)

    def _add_menu(self, position, where=None):
        """Open the "Add effect" screen (group list + effect list) and insert the chosen effect at `position`."""
        if not self._need_chain():
            return
        preset = self.position
        dialog = AddEffectDialog(self.cat, self, self._where(position), self.patch.blocks)
        done = dialog.exec()
        if dialog.build:
            self.builderRequested.emit()
        elif done == QDialog.Accepted and dialog.choice:
            if self.position != preset or self.patch is None:             # a footswitch, while the dialog was open
                self._say(tr("The pedal switched to another preset. Nothing was added."), bad=True)
                return
            self._insert_block(min(position, len(self.patch.blocks)), *dialog.choice)

    def _where(self, position) -> str:
        before = self.patch.blocks[position - 1].effect if 0 < position <= len(self.patch.blocks) else None
        n, count = position + 1, len(self.patch.blocks) + 1
        if before is None:
            return tr("It goes in position {n} of {count}.", n=n, count=count)
        return tr("It goes behind {effect}, position {n} of {count}.", effect=self.cat.label(before), n=n, count=count)

    def _insert_block(self, position, family, algorithm):
        if not self._need_chain():
            return
        self._finish_edits()
        self.pending_inserts += 1
        self._update_state()
        self._insert.emit(self.position, position, family, algorithm)

    def _insert_finished(self, position, result):
        self.pending_inserts -= 1
        if result is None:
            self._update_state()
        else:
            self._on_patch(*result, inserted=position)

    def _tile_menu(self, i, pos):
        if self.patch:
            menu = QMenu(self)
            self._fill_tile_menu(menu, i, pos)
            menu.exec(pos)

    def _fill_tile_menu(self, menu, i, pos):
        if self.patch.blocks[i].id not in self.marks:
            self._unmark()                                   # the menu is about this effect only
        n = len(self.patch.blocks)
        menu.addAction(tr("Move left"), lambda: self._move_block(i, i - 1)).setEnabled(i > 0 and self.protocol >= 2)
        menu.addAction(tr("Move right"), lambda: self._move_block(i, i + 1)).setEnabled(i < n - 1 and self.protocol >= 2)
        menu.addSeparator()
        menu.addAction(tr("Add effect before"), lambda: self._add_menu(i, pos)).setEnabled(n < self.max_blocks and self.protocol >= 2)
        menu.addAction(tr("Add effect after"), lambda: self._add_menu(i + 1, pos)).setEnabled(n < self.max_blocks and self.protocol >= 2)
        menu.addSeparator()
        switches = menu.addMenu(tr("Footswitch"))
        self._fill_footswitch_menu(switches, self.patch.blocks[i])
        switches.setEnabled(self.protocol >= self.FOOTSWITCH_PROTOCOL)
        midi = menu.addMenu(tr("MIDI switch"))
        self._fill_midi_menu(midi, self.patch.blocks[i])
        midi.setEnabled(self.protocol >= MIDI_SWITCH_PROTOCOL)
        menu.addSeparator()
        for text, keys, action, possible in ((tr("Copy"), QKeySequence.Copy, lambda: self._copy(i), True),
                                             (tr("Cut"), QKeySequence.Cut, lambda: self._cut(i), True),
                                             (tr("Paste after"), QKeySequence.Paste, lambda: self._paste(i), bool(self.clipboard))):
            menu.addAction(f"{text}\t{QKeySequence(keys).toString(QKeySequence.NativeText)}", action).setEnabled(possible and self.protocol >= 2)
        menu.addSeparator()
        several = len(self.marks)
        menu.addAction(trn(several, "Remove {n} effect", "Remove {n} effects") if several > 1 else tr("Remove effect"),
                       lambda: self._remove_block(i)).setEnabled(self.protocol >= 2)

    def _move_block(self, source, target):
        if self._need_chain() and self.patch and 0 <= target < len(self.patch.blocks):
            self._finish_edits()
            self._move.emit(self.position, self.patch.blocks[source].id, target)

    # ---- several effects at once: marks, copy, cut, paste
    def _pick(self, i, whole_range):
        """Ctrl + click: this effect too, or not any more. Shift + click: all from the selected one to this one."""
        if not self.patch:
            return
        ids = [b.id for b in self.patch.blocks]
        if whole_range:
            self.marks = set(ids[min(i, self.selected):max(i, self.selected) + 1])
        else:
            self.marks = (self.marks or {ids[self.selected]}) ^ {ids[i]}
        self._show_marks()

    def _mark_all(self):
        if self.patch:
            self.marks = {b.id for b in self.patch.blocks}
            self._show_marks()

    def _unmark(self):
        if self.marks:
            self.marks.clear()
            self._show_marks()

    def _show_marks(self):
        blocks = self.patch.blocks if self.patch else []
        self.marks &= {b.id for b in blocks}
        for block, tile in zip(blocks, self.chain.tiles):
            if tile.marked != (block.id in self.marks):
                tile.marked = not tile.marked
                tile.update()
        for key in (self.unmark_key, self.remove_key):
            key.setEnabled(bool(self.marks))
        if self.marks:
            self.chain_count.setText(tr("{n} selected  ·  Ctrl+C copies, Delete removes", n=len(self.marks)))
        elif self.patch:
            self._show_count(len(blocks))

    def _chosen_places(self, i=None) -> list:
        """Positions of the marked effects, or of effect `i` (None = the selected one)."""
        if not self.connected_ok or not self.patch or not self.patch.blocks:
            return []
        return ([n for n, b in enumerate(self.patch.blocks) if b.id in self.marks]
                or [self.selected if i is None else i])

    def _with_link(self, place) -> tuple:
        block = self.patch.blocks[place]
        return replace(block, values=list(block.values)), [replace(x) for x in self.patch.links_of(block.id)]

    def _copy(self, i=None) -> bool:
        places = self._chosen_places(i)
        if any(self.patch.blocks[p].effect is None for p in places):
            self._say(tr("This app does not know one of these effects, so it cannot copy them. Update the app first."), bad=True)
            return False
        if places:
            self.clipboard = [self._with_link(p) for p in places]
            self._say(tr("Copied {name}. Ctrl+V pastes it behind the selected effect, also in another preset.",
                         name=self.cat.label(self.clipboard[0][0].effect)) if len(places) == 1 else
                      trn(len(places), "Copied {n} effect. Ctrl+V pastes them behind the selected effect, also in another preset.",
                          "Copied {n} effects. Ctrl+V pastes them behind the selected effect, also in another preset."))
        return bool(places)

    def _cut(self, i=None):
        if self._need_chain() and self._copy(i):
            self._remove_block(i)

    def _paste(self, i=None):
        if not self.connected_ok or not self.clipboard or not self._need_chain():
            return
        if self.patch is None:
            self._say(tr("Start an empty preset in this slot first, then paste."), bad=True)
            return
        if len(self.patch.blocks) + len(self.clipboard) > self.max_blocks:
            self._say(tr("Nothing was pasted: a preset holds up to {limit} effects.", limit=self.max_blocks), bad=True)
            return
        at = max(self._chosen_places(i), default=-1) + 1
        free, items = self.exp_links - len(self.patch.links), []       # the links that are there stay
        for n, (block, links) in enumerate(self.clipboard):
            items.append((at + n, block, links[:max(0, free)]))
            free -= len(items[-1][2])
        self._add(items)

    def _add(self, items):
        self._finish_edits()
        self.pending_inserts += 1
        self._update_state()
        self._addBlocks.emit(self.position, items)

    def _blocks_added(self, places, result):
        self.pending_inserts -= 1
        if result is None:
            self._update_state()
            return
        self.marks.clear()
        self._on_patch(*result, inserted=places[-1])
        if self.patch and len(places) > 1:                   # they stay marked: Delete takes them away again
            self.marks = {self.patch.blocks[p].id for p in places if p < len(self.patch.blocks)}
            self._show_marks()

    def _remove_block(self, i=None):
        places = self._chosen_places(i)
        if places and self._need_chain():
            self._finish_edits()
            for block in (self.patch.blocks[p] for p in places):
                self.removing[block.id] = self.cat.label(block.effect) if block.effect else tr("Unknown")
            self.marks.clear()
            self._remove.emit(self.position, [self.patch.blocks[p].id for p in places])

    def _on_removed(self, block_ids):
        gone = [self.removing.pop(b) for b in block_ids if b in self.removing]
        if gone:
            self._say(tr("Removed {name}.", name=gone[0]) if len(gone) == 1 else
                      trn(len(gone), "Removed {n} effect.", "Removed {n} effects."))

    # ---- undo, redo, and comparing with the saved preset (editor/history.py keeps the states)
    def _quiet(self) -> bool:
        """Everything the user did has arrived on the pedal, and no knob is in the hand."""
        return not (self.pending or self.sent or self.pending_exp or self.fields_edited or self.pending_inserts or self.stepping
                    or any(k.busy() for k in (*self.knobs.values(), *self.exp_knobs)))

    def _note_when_quiet(self):
        if self._quiet():
            self._note()
        else:
            self.step_timer.start()

    def _note(self):
        """The preset as the page shows it is a step, if it differs from the last one."""
        self.step_timer.stop()
        if self.patch is None or self.stepping:
            return
        if self.comparing:
            if key(self.patch) == self.saved_key:
                return
            self.comparing = False                           # the saved version was edited: go on from it, the other one is one Undo away
            self._update_state()
            self._say(tr("You changed the saved version, so the comparison is over. Undo (Ctrl+Z) brings your version back."))
        self.history.note(self.patch)
        self._update_state()

    def _show_history(self):
        ok = self.connected_ok
        self.undo_btn.setEnabled(ok and (self.comparing or bool(self.history.undo)))
        self.redo_btn.setEnabled(ok and not self.comparing and bool(self.history.redo))
        self.compare_btn.setEnabled(ok and self._has_changes())
        self.compare_btn.setChecked(self.comparing)

    def _undo(self):
        self._go("compare" if self.comparing else "undo")

    def _redo(self):
        if not self.comparing:
            self._go("redo")

    def _compare(self, _checked=False):
        """Play the preset as it is saved; once more: with the changes again."""
        self._show_history()                                 # the button shows what plays, not what was clicked
        self._go("compare")

    def _go(self, what):
        if self.connected_ok and self.history.now is not None:
            self.steps.append(what)
            if not self.stepping:
                self._next_step()

    def _next_step(self):
        """Steps go one after the other, and each one waits until the pedal has every change made before it."""
        if self.steps:
            self._finish_edits()
            self.stepping = True
            self._sync.emit()

    def _synced(self):
        if not self.stepping or not self.steps:
            self.stepping = False
            return
        self.stepping = False
        self._note()
        what = self.steps.pop(0)
        if what == "save":
            self._save.emit(self.position)
            self._next_step()
            return
        if what == "compare":
            target = self.history.now if self.comparing else self.saved     # None: the pedal loads it, which stops the sound for a moment
            possible = self.comparing or self._has_changes()
        else:
            states = self.history.undo if what == "undo" else self.history.redo
            possible = bool(states)
            target = states[-1] if states else None
        if not possible:
            self._show_history()
            self._next_step()
            return
        self.stepping, self.step = True, what
        self.redraw = True                                   # also the knob that was moved a moment ago
        self._applyPatch.emit(self.position, target, what == "compare" and not self.comparing)

    def _applied_patch(self, worked):
        what, self.step = self.step, None
        self.stepping = False
        if not worked:
            self.steps.clear()
            self.after_save = None
            self._note()
        elif what == "compare" and not self.comparing:
            self.comparing, self.saved_key = True, key(self.patch) if self.patch else None      # no message: its line would move the page
        elif self.patch and self.history.now is not None:
            if what in ("undo", "redo"):
                self.history.went(what == "undo", self.patch)
            else:                                            # None: the page was left while the saved version played
                self.comparing = False
                self.history.returned(self.patch)
        self._update_state()
        self._next_step()

    def _leave_compare(self):
        """The page lets go of the pedal: it gets the changes back, or they would be lost."""
        self.steps.clear()
        if self.comparing and self.connected_ok:
            self.step = None
            self._applyPatch.emit(self.position, self.history.now, False)

    # ---- favorites and tags
    def _filter_menu(self):
        menu = QMenu(self)
        choices = [(None, tr("All presets")), (STAR, STAR + "  " + tr("Favorites"))] + [(t, "#" + t) for t in self.labels.all_tags()]
        for what, text in choices:
            act = menu.addAction(text, lambda w=what: self._show_only(w))
            act.setCheckable(True)
            act.setChecked(what == self.only)
        menu.exec(self.only_btn.mapToGlobal(self.only_btn.rect().bottomLeft()))

    def _show_only(self, what):
        self.only = what
        self._fill_presets()

    def _wanted(self, slot) -> bool:
        return self.only is None or (self.labels.star(slot) if self.only == STAR else self.only in self.labels.tags(slot))

    def _fill_mark_menu(self, menu, slot, name, chosen=()):
        """What is set for the one under the mouse decides; the others follow it."""
        used = not self._is_empty(slot)
        marked = [(i, self._preset_name(i)) for i in chosen or [slot]]
        act = menu.addAction(tr("Favorite"), lambda on=not self.labels.star(slot): self._mark_presets(marked, self.labels.set_star, on))
        act.setCheckable(True)
        act.setChecked(self.labels.star(slot))
        act.setEnabled(used)
        tags = menu.addMenu(tr("Tags"))
        tags.setEnabled(used)
        for tag in self.labels.all_tags():
            on = tag in self.labels.tags(slot)
            act = tags.addAction("#" + tag, lambda t=tag, on=on: self._mark_presets(marked, self.labels.set_tag, t, not on))
            act.setCheckable(True)
            act.setChecked(on)
        tags.addSeparator()
        tags.addAction(tr("New tag…"), lambda: self._new_tag(marked))

    def _new_tag(self, marked):
        text, ok = QInputDialog.getText(self, tr("New tag"), tr("A word for presets that belong together, for example rock or clean:"))
        tag = clean_tag(text)
        if ok and tag:
            self._mark_presets(marked, self.labels.set_tag, tag, True)

    def _mark_presets(self, marked, change, *what):
        for slot, name in marked:
            change(slot, name, *what)
        self._fill_presets()

    # ---------------------------------------------------------------- one preset as a file
    def _file_menu(self):
        menu = QMenu(self)
        menu.addAction(tr("Open a preset file…"), self._open_preset)
        menu.addAction(tr("Save this preset to a file…"), self._save_to_file).setEnabled(self.patch is not None)
        menu.exec(self.file_btn.mapToGlobal(self.file_btn.rect().topLeft()))

    def _save_to_file(self):
        self._finish_edits()
        try:
            text = preset_file.dump(self.patch, self.capture_names, self.cat.cab_names)
        except preset_file.PresetFileError as e:
            self._say(str(e), bad=True)
            return
        settings = app_settings()
        name = _file_name(self.patch.name) or f"P{self.position + 1:02d}"
        path = ask_save_path(self, tr("Save this preset to a file"), str(Path(settings.value("editor/preset_dir", "", str)) / (name + preset_file.ENDING)),
                             tr("OpenGP100 preset") + f" (*{preset_file.ENDING})", preset_file.ENDING)
        if not path:
            return
        try:
            Path(path).write_text(text, encoding="utf-8")
        except OSError as e:
            self._say(tr("Could not write the file: {error}", error=e), bad=True)
            return
        settings.setValue("editor/preset_dir", str(Path(path).parent))
        self._say(tr("Saved to {file}.", file=Path(path).name))

    def _open_preset(self, _checked=False, path=None):
        """Play a preset from a file in this slot. The pedal's memory is not touched: Save keeps it, Discard brings the old one back."""
        settings = app_settings()
        path = path or QFileDialog.getOpenFileName(self, tr("Open a preset file"), settings.value("editor/preset_dir", "", str),
                                                   tr("Presets") + f" (*{preset_file.ENDING} *.prst)")[0]
        if not path or not self.connected_ok:
            return
        settings.setValue("editor/preset_dir", str(Path(path).parent))
        try:
            found, problems = preset_file.read(path, self.cat)
        except (ValueError, OSError) as e:                   # PresetError and PresetFileError are ValueErrors
            self._say(str(e), bad=True)
            return
        if not found:
            self._say(problems[0] if problems else tr("This is not a preset file of this app, or it is damaged."), bad=True)
            return
        preset, chosen = self.position, 0
        if len(found) > 1:
            names = [f"{i}. {p.name or tr('(no name)')}" for i, (p, _, _) in enumerate(found, 1)]
            name, ok = QInputDialog.getItem(self, tr("Open a preset file"), tr("The file has several presets. Which one?"), names, 0, False)
            if not ok:
                return
            chosen = names.index(name)
        patch, uses, notes = found[chosen]
        if len(patch.blocks) > self.max_blocks:
            self._say(tr("This preset has {n} effects. With the firmware on this pedal a preset holds up to {limit}.", n=len(patch.blocks),
                         limit=self.max_blocks), bad=True)
            return
        if self._has_changes() and QMessageBox(
                QMessageBox.Question, tr("Unsaved changes"), tr("This preset has changes that are not saved. The preset from the file replaces them."),
                QMessageBox.Discard | QMessageBox.Cancel, self).exec() != QMessageBox.Discard:
            return
        if self.position != preset or not self.connected_ok:       # a footswitch, while a question was open
            self._say(tr("The pedal switched to another preset. Nothing was changed."), bad=True)
            return
        notes = list(notes) + [tr("It uses your capture “{name}” in slot {slot}, which is not there on this pedal.", name=u["name"], slot=u["slot"]) if u["kind"] == "capture" else
                               tr("It uses your cabinet “{name}” in slot {slot}, which is not there on this pedal.", name=u["name"], slot=u["slot"])
                               for u in preset_file.missing(uses, self.capture_names, self.cat.cab_names)]
        if self.pending or self.pending_exp or self.sent:
            self._note()
        self._forget_edits()
        self.marks.clear()
        self.selected, self.redraw = 0, True
        self.opened = patch.name or Path(path).stem, notes
        self._say(tr("Opening the file…"))
        self._loadPatch.emit(self.position, patch)

    def _patch_opened(self, worked):
        opened, self.opened = self.opened, None
        if worked and opened:
            name, notes = opened
            self._say(" ".join([tr("“{name}” plays now. Save keeps it in slot {slot}, Discard brings the old preset back.", name=name,
                                   slot=f"{self.position + 1:02d}"), *notes]))

    def _start_empty(self):
        if self._need_chain():
            self.selected = 0
            self._newPatch.emit(self.position)

    def _tile_clicked(self, i):
        self.by_keys = False
        self._select(i)

    def _tile_key(self, i, what):
        """A key pressed while an effect of the chain has the keyboard."""
        self.by_keys = True
        step = -1 if what.endswith("left") else 1
        if what == "remove":
            self._remove_block(i)
        elif what.startswith("move-"):
            self._move_block(i, i + step)
        elif what.startswith("more-"):                       # Shift + arrow: one more, or one less again
            ends = [n for n, b in enumerate(self.patch.blocks) if b.id in self.marks]
            far = (ends[0] if ends and ends[-1] == i else ends[-1]) if ends else i
            if 0 <= far + step < len(self.patch.blocks):
                self._pick(far + step, True)
        elif 0 <= i + step < len(self.patch.blocks):
            self._select(i + step)

    # ---------------------------------------------------------------- footswitches
    def _fill_footswitch_menu(self, menu, block):
        linked = bool(self.patch.links_of(block.id))
        for value, text in ((model.FS_NONE, tr("None")), (model.FS_MINUS, tr("−  footswitch")), (model.FS_PLUS, tr("+  footswitch")),
                            (model.FS_BOTH, tr("Both")), (model.FS_TOE, tr("Toe switch (expression pedal)"))):
            if value == model.FS_TOE and not linked:
                text = tr("Toe switch: link the expression pedal first")
            act = menu.addAction(text)
            act.setCheckable(True)
            act.setChecked(block.footswitch == value)
            act.setEnabled(value != model.FS_TOE or linked)
            act.triggered.connect(lambda _checked=False, b=block, v=value: self._set_footswitch(b, v))
        menu.addSeparator()
        if self.foot_mode == 0:
            menu.addAction(tr("The footswitches change presets now. Let them switch effects"), lambda: self._set_foot_mode(1))
        elif self.foot_mode is None:
            menu.addAction(tr("Works in STOMP mode: hold + on the pedal")).setEnabled(False)

    def _footswitch_button(self):
        if not self.patch or not self.patch.blocks:
            return
        block = self.patch.blocks[self.selected]
        menu = QMenu(self)
        menu.addAction(tr("Footswitch for {name}:", name=self.cat.label(block.effect)) if block.effect
                       else tr("Footswitch for this effect:")).setEnabled(False)
        self._fill_footswitch_menu(menu, block)
        menu.exec(self.fs_btn.mapToGlobal(self.fs_btn.rect().bottomLeft()))

    def _set_footswitch(self, block, value):
        if self.protocol < self.FOOTSWITCH_PROTOCOL:
            self._say(self.OLD_NOTE_3, bad=True)
            return
        if value != block.footswitch:
            self._finish_edits()
            self._setFootswitch.emit(self.position, block.id, value)

    @staticmethod
    def _midi_name(number) -> str:
        return tr("MIDI switch {n} (CC {cc})", n=number, cc=model.MIDI_SWITCH_CC + number - 1)

    def _fill_midi_menu(self, menu, block):
        if block.family < len(self.cat.families):           # Valeton's own: one CC for each family, in every preset
            menu.addAction(tr("Always: CC {cc} (every effect of the type {family})", cc=model.FAMILY_CC + block.family,
                              family=self.cat.families[block.family])).setEnabled(False)
            menu.addSeparator()
        for number in range(model.MIDI_SWITCHES + 1):
            on_it = [self.cat.label(b.effect) if b.effect else tr("Unknown") for b in self.patch.blocks if number and b.midi_switch == number]
            text = self._midi_name(number) if number else tr("No switch of its own")
            act = menu.addAction(f"{text}:  {', '.join(on_it)}".replace("&", "&&") if on_it else text)
            act.setCheckable(True)
            act.setChecked(block.midi_switch == number)
            act.triggered.connect(lambda _checked=False, b=block, n=number: self._set_midi_switch(b, n))
        menu.addSeparator()
        menu.addAction(tr("The controller sends 0 for on and 127 for off")).setEnabled(False)

    def _midi_button(self):
        if not self.patch or not self.patch.blocks:
            return
        menu = QMenu(self)
        self._fill_midi_menu(menu, self.patch.blocks[self.selected])
        menu.exec(self.midi_btn.mapToGlobal(self.midi_btn.rect().bottomLeft()))

    def _set_midi_switch(self, block, number):
        if number != block.midi_switch:
            self._finish_edits()
            self._setMidiSwitch.emit(self.position, block.id, number)

    def _on_menu(self, settings):
        if not self.foot_sent:                               # else it may have been read before the change
            self._show_foot_mode(settings.get("stomp"))

    def _on_settings(self, settings, refused):
        """The answer to a change, from here or from the Pedal settings page."""
        if self.foot_sent and refused:
            self._say(refused, bad=True)
        self.foot_sent = False
        if settings is not None:
            self._show_foot_mode(settings.get("stomp"))

    def _show_foot_mode(self, mode):
        self.foot_mode = mode if self.protocol >= SETTINGS_PROTOCOL and mode in (0, 1, 2) else None
        self.foot_btn.setVisible(self.foot_mode is not None)
        self.fs_overview.set_works(self.foot_mode != 0)
        if self.foot_mode is not None:
            self.foot_btn.setText(tr("Footswitches: {what} ▾", what=FOOT_MODES[self.foot_mode]))

    def _foot_menu(self):
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        group = QActionGroup(menu)
        for mode, (text, tip) in enumerate(zip(FOOT_MODES, FOOT_TIPS)):
            act = group.addAction(menu.addAction(text))
            act.setCheckable(True)
            act.setChecked(mode == self.foot_mode)
            act.setToolTip(tip)
            if mode == 2 and self.protocol < MOMENTARY_PROTOCOL:
                act.setEnabled(False)
                act.setToolTip(self.TOO_OLD)
            act.triggered.connect(lambda _checked=False, m=mode: self._set_foot_mode(m))
        menu.exec(self.foot_btn.mapToGlobal(self.foot_btn.rect().bottomLeft()))

    def _set_foot_mode(self, mode):
        if self.connected_ok and mode != self.foot_mode:
            self._show_foot_mode(mode)
            self.foot_sent = True
            self.change_settings({"stomp": mode})

    # ---------------------------------------------------------------- expression pedal
    def _linked_names(self) -> str:
        blocks = {b.id: b for b in self.patch.blocks}
        return ", ".join(p.name for x in self.patch.links if (b := blocks.get(x.block_id)) and b.effect
                         for p in b.effect.params if p.index == x.parameter)

    def _show_pedal_button(self):
        if self.patch is None:
            return
        names = self._linked_names() if self.patch.pedal_on_knobs else ""
        volume = tr("Volume") if self.patch.pedal_moves_volume else tr("Nothing now")
        text = tr("Expression: {what} ▾", what=(names if len(names) <= 24 else names[:23] + "…") or volume)
        if self.pedal_btn.text() != text:
            self.pedal_btn.setText(text)

    def _pedal_menu(self):
        if self.patch is None or not self._need_chain():
            return
        menu, names = QMenu(self), self._linked_names()
        menu.addAction(tr("The expression pedal moves now:")).setEnabled(False)
        group = QActionGroup(menu)
        for on, text in ((False, tr("Volume") if self.patch.pedal_moves_volume else tr("Nothing now")),
                         (True, names or tr("A knob: choose one with the button “Expression pedal” below"))):
            act = group.addAction(menu.addAction(text))
            act.setCheckable(True)
            act.setChecked(on == self.patch.pedal_on_knobs)
            act.setEnabled(not on or bool(names))
            act.triggered.connect(lambda _checked=False, on=on: self._pedal_moves(on))
        menu.addSeparator()
        self._pedal_volume_action(menu)
        menu.exec(self.pedal_btn.mapToGlobal(self.pedal_btn.rect().bottomLeft()))

    def _pedal_moves(self, knobs):
        """What a hard press on the toe does."""
        if self._need_chain() and self.patch.links and knobs != self.patch.pedal_on_knobs:
            self._finish_edits()
            self._setPedalOnKnobs.emit(self.position, knobs)

    def _exp_menu(self):
        block = self.patch.blocks[self.selected] if self.patch and self.patch.blocks else None
        if block is None or block.effect is None or not self._need_chain():
            return
        links = self.patch.links
        menu = QMenu(self)
        menu.addAction(tr("Pedal moves this knob:")).setEnabled(False)
        for p in (p for p in block.effect.params if p.linkable):
            act = menu.addAction(p.name)
            act.setCheckable(True)
            act.setChecked(self.patch.link_number(block.id, p.index) is not None)
            act.triggered.connect(lambda checked, b=block, p=p: self._expression_toggled(b, p, checked))
        menu.addSeparator()
        menu.addAction(tr("Remove the expression link") if len(links) < 2 else
                       trn(len(links), "Remove the {n} expression link of this preset", "Remove all {n} expression links of this preset"),
                       self._clear_links).setEnabled(bool(links))
        menu.addSeparator()
        self._pedal_volume_action(menu)
        menu.exec(self.exp_btn.mapToGlobal(self.exp_btn.rect().bottomLeft()))

    def _pedal_volume_action(self, menu):
        """For swells and for a pedal that only turns a knob: without this the volume falls when the heel goes down."""
        menu.addAction(tr("What the pedal does with the volume:")).setEnabled(False)
        menu.setToolTipsVisible(True)
        now = (self.patch.pedal_moves_volume, self.patch.pedal_moves_volume and self.patch.volume_before)
        group = QActionGroup(menu)
        for text, tip, moves, before in (
                (tr("Nothing: always full"), "", False, False),
                (tr("Turns it down, the drive stays"),
                 tr("The heel is silence, the toe is full volume. The finished sound gets quieter"), True, False),
                (tr("Like the guitar's knob: quieter and cleaner"),
                 tr("The heel is silence, the toe is full volume. The guitar gets quieter before the effects: less drive, and echoes ring out"),
                 True, True)):
            act = menu.addAction(text)
            act.setToolTip(tip)
            act.setCheckable(True)
            act.setChecked(now == (moves, before))
            group.addAction(act)
            if not moves and self.protocol < PEDAL_VOLUME_PROTOCOL:
                act.setEnabled(False)
            act.triggered.connect(lambda _checked=False, m=moves, b=before: self._set_pedal_volume(m, b))
        if self.protocol < PEDAL_VOLUME_PROTOCOL:
            menu.addAction(self.TOO_OLD).setEnabled(False)

    def _set_pedal_volume(self, moves, before):
        """A range of the preset's own stays: only what differs is sent."""
        if not self._need_chain():
            return
        self._finish_edits()
        if moves and before != self.patch.volume_before:
            self._setVolumeBefore.emit(self.position, before)
        if moves != self.patch.pedal_moves_volume:
            self._setPedalVolume.emit(self.position, model.PEDAL_MOVES_VOLUME if moves else model.PEDAL_LEAVES_VOLUME)

    def _expression_toggled(self, block, param, on):
        if not self._need_chain():
            return
        number, count = self.patch.link_number(block.id, param.index), len(self.patch.links)
        if on == (number is not None):
            return
        if on and count >= self.exp_links > 1:
            self._say(tr("The expression pedal moves three knobs of this preset already. Take one of them off it first."), bad=True)
            self._show_block()                               # the knob's menu shows what is true again
            return
        self._finish_edits()
        if not on:
            self._setExpression.emit(self.position, number, True)
            return
        view = block.view(param)
        self.exp_shown = block.id, param.index
        self._setExpression.emit(self.position, (block.id, param.index, view.min, view.max, min(count, self.exp_links - 1)), True)

    def _clear_links(self):
        self._finish_edits()
        self._setExpression.emit(self.position, None, True)

    @property
    def exp_links(self) -> int:
        """How many knobs the expression pedal can move at once: one with firmware from before protocol 15."""
        return model.EXPRESSION_LINKS if self.protocol >= EXPRESSION_PROTOCOL else 1

    def _shown_link(self, block):
        """The link of this effect whose heel and toe are beside the knobs."""
        links = self.patch.links_of(block.id)
        return next((x for x in links if (x.block_id, x.parameter) == self.exp_shown), links[0] if links else None)

    def _show_link(self, parameter):
        """Another of the knobs in the expression box was chosen."""
        if self.patch and self.patch.blocks:
            self._finish_edits()
            self.exp_shown = self.patch.blocks[self.selected].id, int(parameter)
            self._show_block()

    def _exp_range_changed(self, block, param):
        heel, toe = self.exp_knobs
        number = self.patch.link_number(block.id, param.index)
        if number is None:
            return
        link = self.patch.links[number]
        link.heel, link.toe = heel.value(), toe.value()
        self._show_pedal()
        self.pending_exp = (block.id, param.index, heel.value(), toe.value(), number)
        self.step_timer.start()
        self.modified = True
        self._update_state()
        if not self.timer.isActive():
            self.timer.start()
