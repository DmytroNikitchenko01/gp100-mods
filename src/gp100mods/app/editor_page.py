"""The "Editor" tab: change the current patch on an OpenGP100 pedal while you play. Edits go to the pedal at once; they are
only stored in its memory when you press "Save to pedal" (or thrown away with "Discard changes")."""
from __future__ import annotations

import time
from dataclasses import replace

from PySide6.QtCore import QSize, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu,
                               QMessageBox, QPushButton, QScrollArea, QSpinBox, QLineEdit, QVBoxLayout, QWidget)

from gp100mods.editor import model
from gp100mods.editor.protocol import CAPTURE_PROTOCOL, FX_SLOT_PROTOCOL, LIMITS_PROTOCOL, SAVED_LIMITS_PROTOCOL, USB_AUDIO_PROTOCOL

from . import effect_icons
from .look import nav_icon
from .theme import C, family_color
from .add_effect_dialog import AddEffectDialog
from .editor_widgets import (FOOTSWITCH_NAMES, FOOTSWITCH_TAGS, AddTile, ChainScroll, ChainStrip, ExpressionBox, FootswitchLine, KnobGrid,
                             NoWheelComboBox, Tile, make_control, release_focus)
from .editor_worker import EditorWorker, real_connector
from .power import PowerCard
from .settings_dialog import AUTO, DEFAULT_MODE, FULLPOWER, FirstRunDialog, SettingsDialog
from .widgets import Card, app_settings, label

SEND_INTERVAL_MS = 25          # knob changes are merged and sent at most this often
STATE_MS = 1000                # how often the pedal's on/off states are read back
POWER_MS = 1000                # how often the measured load is asked for (one point of the load graph)
RETRY_MS = 1500                # while the pedal is not found, look again this often
USB_LIMIT_BEFORE_0_8 = 45      # the recommended USB limit then: saved as it was, it means "recommended", not a choice



class EditorPage(QWidget):
    _connect = Signal()
    _disconnect = Signal()
    _refresh = Signal()
    _setParams = Signal(object)
    _setEnabled = Signal(int, bool)
    _replace = Signal(int, int, int)
    _save = Signal()
    _saveAs = Signal(int, int, str, str)
    _recall = Signal(int)
    _insert = Signal(int, int, int)
    _remove = Signal(int)
    _move = Signal(int, int)
    _newPatch = Signal()
    _setExpression = Signal(object, bool)
    _setFields = Signal(str, int, int)
    _setFootswitch = Signal(int, int)
    _loadCaptures = Signal()
    _loadDiagnostics = Signal()
    _setLimits = Signal(object)
    _pollState = Signal()
    _addCapture = Signal(int, str, str)
    _deleteCapture = Signal(int)
    _loadCabs = Signal()
    _loadFx = Signal()
    _writeFx = Signal(int, bytes)
    _deleteFx = Signal(int)
    _usageFx = Signal(int)
    _addCab = Signal(int, str, str)
    _renameCab = Signal(int, str)
    _dumpMemory = Signal(object, str)
    dumpProgress = Signal(str, float)       # memory dump (Settings > Pedal memory): what is read, 0..1
    dumpFinished = Signal(bytes, str)       # the .zip, or b"" and why not ("" = cancelled)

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
        self.pending = {}
        self.knobs = {}                     # parameter index -> knob, switch or list (of the selected block)
        self.protocol = 0                   # what the pedal speaks (2 = chain + expression editing)
        self.max_blocks = 8                 # effects one preset can hold (the pedal says so)
        self._removed = None                # position of the effect being removed
        self.trying = False                 # a connect attempt is running in the worker thread
        self.retry = True                   # keep looking for the pedal while this tab is shown
        self._wanted_by = set()             # other pages that need the pedal while they are shown (the effect builder)
        self.pending_exp = None
        self.exp_knobs = ()
        self.capture_names = None           # the pedal's 10 NAM capture slots: name or None (None list = not read yet)
        self.default_limits = self.cat.default_limits
        self._pedal_config = None
        self.usb_off_ids = set()             # ids of the blocks the pedal has switched off because USB audio streams

        # -- thread
        self.thread = QThread(self)
        self.worker = EditorWorker(connector)
        self.worker.moveToThread(self.thread)
        for sig, slot in ((self._connect, self.worker.connect_pedal), (self._disconnect, self.worker.disconnect_pedal),
                          (self._refresh, self.worker.refresh), (self._setParams, self.worker.set_params),
                          (self._setEnabled, self.worker.set_enabled), (self._replace, self.worker.replace_block),
                          (self._save, self.worker.save), (self._saveAs, self.worker.save_as), (self._recall, self.worker.recall),
                          (self._insert, self.worker.insert_block), (self._remove, self.worker.remove_block),
                          (self._move, self.worker.move_block), (self._newPatch, self.worker.new_patch),
                          (self._setExpression, self.worker.set_expression), (self._setFields, self.worker.set_fields),
                          (self._setFootswitch, self.worker.set_footswitch), (self._loadCaptures, self.worker.load_captures), (self._loadDiagnostics, self.worker.load_diagnostics), (self._setLimits, self.worker.set_dsp_limits), (self._pollState, self.worker.poll_state),
                          (self._addCapture, self.worker.add_capture), (self._deleteCapture, self.worker.delete_capture),
                          (self._loadCabs, self.worker.load_cabs), (self._loadFx, self.worker.load_fx), (self._writeFx, self.worker.write_fx), (self._deleteFx, self.worker.delete_fx), (self._usageFx, self.worker.usage_fx), (self._addCab, self.worker.add_cab), (self._renameCab, self.worker.rename_cab),
                          (self._dumpMemory, self.worker.dump_memory)):
            sig.connect(slot)
        w = self.worker
        w.connected.connect(self._on_connected)
        w.capturesLoaded.connect(self.captures_changed)
        w.cabsLoaded.connect(self.cabs_changed)
        w.fxLoaded.connect(self.fx_changed)
        w.diagnosticsLoaded.connect(self._on_diagnostics)
        w.stateLoaded.connect(self._on_state_poll)
        w.disconnected.connect(self._on_disconnected)
        w.searching.connect(self._on_searching)
        w.unavailable.connect(self._on_unavailable)
        w.patchLoaded.connect(self._on_patch)
        w.insertFinished.connect(self._insert_finished)
        w.namesLoaded.connect(self._on_names)
        w.slotNameLoaded.connect(self._on_slot_name)
        w.applied.connect(self._on_applied)
        w.failed.connect(self._on_failed)
        w.dumpStage.connect(self.dumpProgress)
        w.dumpDone.connect(self._on_dump_done)
        w.saved.connect(self._on_saved)                 # bound methods, not lambdas: a lambda would run in the worker thread
        w.savedAs.connect(self._on_saved_as)
        self.thread.start()
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(SEND_INTERVAL_MS)
        self.timer.timeout.connect(self._flush)
        self.state_timer = QTimer(self)                      # the pedal's patch, read every second: footswitch presses show up here
        self.state_timer.setInterval(STATE_MS)
        self.state_timer.timeout.connect(self._poll_state)
        self.poll_sent = 0.0                                 # when the last poll was asked for and not yet answered (0 = none)
        self.last_edit = 0.0                                 # when this page last sent a change (a poll answer from before it is stale)
        self.power_timer = QTimer(self)                      # the pedal's measured load, read every second while connected
        self.power_timer.setInterval(POWER_MS)
        self.power_timer.timeout.connect(self._poll_power)
        self.dumping = False                                 # a memory dump holds the connection: no polls meanwhile
        self._dump_error = ""
        self._settings = None
        self.retry_timer = QTimer(self)
        self.retry_timer.setInterval(RETRY_MS)
        self.retry_timer.timeout.connect(self._try_connect)

        # -- layout
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self.title = label("Editor", role="h1", wrap=False)
        head = QHBoxLayout()
        head.setSpacing(10)
        self.fields_row = QWidget()
        fr = QHBoxLayout(self.fields_row)
        fr.setContentsMargins(0, 0, 0, 0)
        fr.setSpacing(8)
        self.slot_badge = QLabel("P01")
        self.slot_badge.setObjectName("slotBadge")
        fr.addWidget(self.slot_badge)
        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("presetName")
        self.name_edit.setMaxLength(11)
        self.name_edit.setMinimumWidth(150)
        self.name_edit.setMaximumWidth(260)
        self.name_edit.setPlaceholderText("(no name)")
        self.name_edit.setToolTip("Click to rename: up to 11 letters, digits and symbols")
        fr.addWidget(self.name_edit, 1)
        fr.addStretch(1)
        fr.addWidget(label("P-VOL", role="caps", wrap=False))
        self.level_spin = QSpinBox()
        self.level_spin.setRange(0, 100)
        self.level_spin.setFixedWidth(74)
        fr.addWidget(self.level_spin)
        fr.addSpacing(8)
        fr.addWidget(label("TEMPO", role="caps", wrap=False))
        self.tempo_spin = QSpinBox()
        self.tempo_spin.setRange(40, 250)
        self.tempo_spin.setSuffix(" BPM")
        self.tempo_spin.setFixedWidth(108)
        fr.addWidget(self.tempo_spin)
        for box in (self.level_spin, self.tempo_spin):
            box.lineEdit().setTextMargins(8, 0, 0, 0)
        self.fields_timer = QTimer(self)
        self.fields_timer.setSingleShot(True)
        self.fields_timer.setInterval(400)
        self.fields_timer.timeout.connect(self._send_fields)
        self.name_edit.textEdited.connect(self._fields_changed)
        self.name_edit.editingFinished.connect(self._send_fields_now)
        self.level_spin.valueChanged.connect(self._level_changed)
        self.tempo_spin.valueChanged.connect(self._fields_changed)
        self.fields_row.hide()
        head.addWidget(self.title)
        head.addWidget(self.fields_row, 1)
        head.addStretch(0)                                  # keeps the pill small while the name row is hidden
        self.live = QLabel("")
        self.live.setObjectName("pill")
        head.addWidget(self.live)
        self.connect_btn = QPushButton("Try now")
        self.connect_btn.clicked.connect(self._try_now)
        head.addWidget(self.connect_btn)
        outer.addLayout(head)
        self.message = label("", role="small")
        outer.addWidget(self.message)

        self.offline = Card()
        self.offline.body.addStretch(1)
        icon = QLabel()
        icon.setPixmap(nav_icon("update").pixmap(QSize(56, 56), QIcon.Normal, QIcon.On))
        icon.setAlignment(Qt.AlignCenter)
        self.offline.body.addWidget(icon)
        for text, role in (("Connect your pedal", "h2"), ("Plug the GP-100 in by USB and switch it on.", "small"),
                           ("It needs OpenGP100 0.3.4 or newer. Close the official GP-100 app first.", "small")):
            lb = label(text, role=role)
            lb.setAlignment(Qt.AlignCenter)
            self.offline.body.addWidget(lb)
        self.offline.body.addStretch(1)
        outer.addWidget(self.offline, 1)
        self.online = QWidget()
        body = QHBoxLayout(self.online)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        presets = Card("Presets")
        presets.setFixedWidth(184)
        presets.layout().setContentsMargins(10, 14, 6, 10)
        self.preset_list = QListWidget()
        if hasattr(QFont, "setFeature"):                    # digits of one width, so the names line up (Qt 6.7+)
            digits = QFont(self.preset_list.font())
            digits.setFeature(QFont.Tag("tnum"), 1)
            self.preset_list.setFont(digits)
        self.preset_list.currentItemChanged.connect(self._preset_clicked)
        presets.body.addWidget(self.preset_list)
        body.addWidget(presets)

        right = QVBoxLayout()
        right.setSpacing(12)
        self.chain_card = chain_card = Card("Signal chain")
        chain_card.layout().setContentsMargins(14, 12, 14, 12)
        chain_card.setToolTip("Click an effect to edit it, its switch bypasses it, drag to reorder, right-click for more")
        self.chain = ChainStrip()
        self.chain.moveRequested.connect(self._move_block)
        self.chain_scroll = ChainScroll(self.chain)
        chain_card.body.addWidget(self.chain_scroll)
        self.fs_overview = FootswitchLine()                 # what each footswitch switches, like the pedal's STOMP screen
        chain_card.body.addWidget(self.fs_overview)
        right.addWidget(chain_card)
        self.power = PowerCard()                             # what the chain uses of the pedal's power, between chain and knobs
        right.addWidget(self.power)
        self.power.set_mode(self.usb_mode())
        self.empty_btn = QPushButton("Start an empty OpenGP100 preset in this slot")
        self.empty_btn.setToolTip("Replaces the working copy of this slot (nothing is stored until you press Save to pedal)")
        self.empty_btn.clicked.connect(self._start_empty)
        self.empty_btn.hide()
        right.addWidget(self.empty_btn)
        self.panel = Card()
        top = QHBoxLayout()
        top.setSpacing(10)
        head_col = QVBoxLayout()
        head_col.setSpacing(4)
        self.effect_title = label("", role="caps", wrap=False)
        head_col.addWidget(self.effect_title)
        self.effect_combo = NoWheelComboBox()
        self.effect_combo.setObjectName("effectTitle")
        self.effect_combo.setIconSize(QSize(30, 28))
        self.effect_combo.setMinimumWidth(230)
        self.effect_combo.activated.connect(self._effect_chosen)
        head_col.addWidget(self.effect_combo)
        top.addLayout(head_col)
        top.addStretch(1)
        self.fs_btn = QPushButton("Footswitch ▾")
        self.fs_btn.setToolTip("Choose which footswitch switches this effect on and off (in the pedal's STOMP mode)")
        self.fs_btn.clicked.connect(self._footswitch_button)
        top.addWidget(self.fs_btn, 0, Qt.AlignBottom)
        self.exp_btn = QPushButton("Expression pedal ▾")
        self.exp_btn.setToolTip("Let the expression pedal move one of this effect's knobs")
        self.exp_btn.clicked.connect(self._exp_menu)
        top.addWidget(self.exp_btn, 0, Qt.AlignBottom)
        self.panel.body.addLayout(top)
        line = QFrame()
        line.setObjectName("divider")
        self.panel.body.addWidget(line)
        self.knob_grid = KnobGrid()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(self.knob_grid)
        middle = QHBoxLayout()
        middle.addWidget(scroll, 1)
        self.panel.body.addLayout(middle, 1)
        self.exp_row = ExpressionBox()
        self.exp_text, self.exp_holder = self.exp_row.text, self.exp_row.knobs
        self.exp_row.hide()
        middle.addWidget(self.exp_row)
        right.addWidget(self.panel, 1)
        right.addStretch(0)
        body.addLayout(right, 1)
        outer.addWidget(self.online, 1)

        self.footer = QWidget()
        self.footer.setStyleSheet("QPushButton { padding-left: 10px; padding-right: 10px; }")   # all fit at the minimum width
        foot = QHBoxLayout(self.footer)
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(10)
        self.state_label = QLabel("")
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.setToolTip("Read everything from the pedal again (use it after turning knobs on the pedal itself)")
        self.refresh_btn.clicked.connect(self._refresh_current)
        self.discard_btn = QPushButton("Discard changes")
        self.discard_btn.clicked.connect(lambda: self._discard_and_recall(self.position))
        self.save_btn = QPushButton("Save to pedal")
        self.save_btn.setProperty("primary", True)
        self.save_btn.clicked.connect(self._save_current)
        QShortcut(QKeySequence.Save, self, activated=lambda: self.save_btn.isEnabled() and self.save_btn.click())
        self.captures_btn = QPushButton("NAM captures…")
        self.captures_btn.setToolTip("Load your own Neural Amp Modeler captures (.nam files) onto the pedal")
        self.captures_btn.clicked.connect(self._open_captures)
        foot.addWidget(self.refresh_btn)
        self.cabs_btn = QPushButton("Cab IRs…")
        self.cabs_btn.setToolTip("Load your own cabinet impulse responses (.wav files) onto the pedal")
        self.cabs_btn.clicked.connect(self._open_cabs)
        foot.addWidget(self.captures_btn)
        foot.addWidget(self.cabs_btn)
        foot.addStretch(1)
        foot.addWidget(self.state_label)
        foot.addSpacing(6)
        self.save_as_btn = QPushButton("Save as…")
        self.save_as_btn.setToolTip("Store a copy under another name in another slot. This preset stays as it is, with its unsaved changes")
        self.save_as_btn.clicked.connect(self._save_as)
        foot.addWidget(self.discard_btn)
        foot.addWidget(self.save_as_btn)
        foot.addWidget(self.save_btn)
        outer.addWidget(self.footer)
        self._set_connected(False)

    # ---------------------------------------------------------------- connection
    def showEvent(self, e):
        super().showEvent(e)
        self.retry = True
        if self.connected_ok:
            self.state_timer.start()
        if not self.connected_ok:
            self._say("Looking for the pedal…")
            QTimer.singleShot(150, self._try_connect)       # let the window paint first
            self.retry_timer.start()

    def want_connection(self, who, on: bool):
        """Another page (the effect builder) needs the pedal while it is shown: stay connected, or connect, for it."""
        (self._wanted_by.add if on else self._wanted_by.discard)(who)
        if on:
            self.retry = True
            if not self.connected_ok:
                self.retry_timer.start()
                QTimer.singleShot(150, self._try_connect)
            else:
                self.power_timer.start()
        elif not self._wanted_by and not self.isVisible():
            self.retry_timer.stop()
            self.power_timer.stop()
            self.state_timer.stop()
            self._disconnect.emit()

    def hideEvent(self, e):
        super().hideEvent(e)
        if self._wanted_by:
            self.state_timer.stop()          # another page keeps the connection; no polling of the preset while nobody looks at it
            return
        self.retry_timer.stop()
        self.power_timer.stop()
        self.state_timer.stop()
        self._disconnect.emit()              # always: a connect that is still running would otherwise keep the port after we hide
                                             # (the worker handles this after any running connect, in order)

    def _try_connect(self):
        if self.connected_ok or self.trying or not self.retry or not (self.isVisible() or self._wanted_by):
            return
        self.trying = True
        self._connect.emit()

    def _try_now(self):
        self.retry = True
        self._say("Looking for the pedal…")
        self.retry_timer.start()
        self._try_connect()

    def _on_searching(self, text):
        self.trying = False
        self._say(text or "Looking for the pedal…")
        self._settings_state(text)

    def _on_unavailable(self, text):
        self.trying = False
        self.retry = False                   # a real problem: wait for "Try now"
        self.retry_timer.stop()
        self._say(text, bad=True)
        self._settings_state(text)

    def shutdown(self):
        self.retry_timer.stop()
        self.power_timer.stop()
        self.state_timer.stop()
        if self.thread.isRunning():
            self._disconnect.emit()
            self.thread.quit()
            self.thread.wait(3000)

    def _set_connected(self, ok: bool):
        self.connected_ok = ok
        self.connect_btn.setVisible(not ok)
        self.online.setVisible(ok)
        self.footer.setVisible(ok)
        self.offline.setVisible(not ok)
        for b in (self.save_btn, self.save_as_btn, self.discard_btn, self.refresh_btn, self.preset_list, self.panel,
                  self.captures_btn, self.cabs_btn):
            b.setEnabled(ok)
        self.live.setText(f'<span style="color:{C["ok"]}">●</span>  Live' if ok
                          else f'<span style="color:{C["muted"]}">●</span>  Not connected')
        self.live.setToolTip("Changes play on the pedal at once" if ok else "")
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
        self._settings_state()

    def _on_connected(self, hello):
        self.trying = False
        if not (self.isVisible() or self._wanted_by):    # hidden while connecting: give the port back at once
            self._disconnect.emit()
            return
        self.protocol = hello["protocol"]
        self.max_blocks = hello.get("max_blocks", 8)
        self._set_connected(True)
        self.captures_btn.setEnabled(self.protocol >= CAPTURE_PROTOCOL)
        self.captures_btn.setToolTip("Load your own Neural Amp Modeler captures (.nam files) onto the pedal" if self.protocol >= CAPTURE_PROTOCOL
                                     else "Needs the newest OpenGP100 firmware (Update pedal tab)")
        self._pedal_config = hello.get("saved_limits")
        moved = bool(self._pedal_config) and self._pedal_config[1] == USB_LIMIT_BEFORE_0_8
        if moved:
            standalone, _, full = self._pedal_config
            self._pedal_config = (standalone, min(standalone, self.default_limits[1]), full)
        # A configured pedal wins over this computer. Migrate existing preferences once on an unconfigured pedal.
        ask = (self.protocol >= USB_AUDIO_PROTOCOL and not self._pedal_config
               and not app_settings().value("editor/usb_mode_asked", False, type=bool))
        self._apply_usb_config(send=not self._pedal_config or moved, temporary=ask)
        if ask and self._settings is None:                   # the Settings window shows the same choice: no card on top of it
            self._ask_usb_mode()
        self.capture_names = None
        self.cat.cab_names = {}
        self._loadCabs.emit()
        if self.protocol >= FX_SLOT_PROTOCOL:
            self._loadFx.emit()
        self._loadDiagnostics.emit()
        self.power_timer.start()
        self.state_timer.start()
        if self.protocol >= CAPTURE_PROTOCOL:
            self._loadCaptures.emit()

        self._say("")

    # ---- the USB audio mode and the two DSP limits (settings window).
    def _saved_limits(self):
        """(standalone, usb) in pedal units; never above the recommended standalone limit, and the USB one never above the other."""
        if self._pedal_config:
            return self._pedal_config[:2]
        s = app_settings()
        top = self.default_limits[0]
        standalone = min(top, s.value("editor/limit_standalone", self.default_limits[0], type=int))
        usb = s.value("editor/limit_usb", self.default_limits[1], type=int)
        return standalone, min(standalone, self.default_limits[1] if usb == USB_LIMIT_BEFORE_0_8 else usb)

    def usb_mode(self) -> str:
        """How the pedal behaves while the computer plays audio through it: auto / fullpower (settings window)."""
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
        standalone, usb = self._saved_limits()
        active = (standalone, standalone if mode == FULLPOWER else usb)
        if send:
            if self.protocol >= SAVED_LIMITS_PROTOCOL and not temporary:
                self._pedal_config = (standalone, usb, mode == FULLPOWER)
                self._setLimits.emit(self._pedal_config)
            else:
                self._setLimits.emit(active)
        self.cat.cpu_budget, self.cat.cpu_budget_usb = active
        if self.patch is not None:
            self.power.set_chain(self.patch.blocks, self.cat)

    def _ask_usb_mode(self):
        """First time: a card that explains the choice. Until it is answered the pedal runs Full power."""
        app_settings().setValue("editor/usb_mode_asked", True)
        dlg = FirstRunDialog(self)
        dlg.accepted.connect(lambda: self._set_usb_mode(dlg.mode()))
        self._first_run = dlg
        dlg.open()

    def open_settings(self, parent=None):
        """The Settings window (sidebar button, any tab). It keeps the pedal connected while it is open."""
        dlg = SettingsDialog(self.usb_mode(), self._saved_limits(), self.default_limits, parent or self, editor=self)
        dlg.accepted.connect(lambda: self._settings_accepted(dlg))
        dlg.finished.connect(lambda _r: self._settings_closed(dlg))
        self._settings = dlg
        self._settings_state()
        self.want_connection("settings", True)
        dlg.open()
        return dlg

    def _settings_accepted(self, dlg):
        if dlg.settings_ok:
            app_settings().setValue("editor/usb_mode_asked", True)    # the USB audio page was answered: no first-run card later
            self._set_settings(dlg.mode(), *dlg.limits())

    def _settings_closed(self, dlg):
        if self._settings is dlg:
            self._settings = None
        self.cancel_dump()
        self.want_connection("settings", False)

    def _settings_state(self, why=""):
        if self._settings is not None:
            self._settings.set_pedal(self.connected_ok, self.connected_ok and self.protocol >= USB_AUDIO_PROTOCOL, why)

    # ---------------------------------------------------------------- memory dump (Settings > Pedal memory)
    def dump_memory(self, names):
        if not self.connected_ok or self.dumping:
            self.dumpFinished.emit(b"", "The pedal is not connected.")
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
        if not self.dumping:
            self._loadDiagnostics.emit()

    def _set_usb_mode(self, mode):
        self._set_settings(mode, *self._saved_limits())

    def _set_settings(self, mode, standalone, usb):
        s = app_settings()
        changed = (mode, standalone, usb) != (self.usb_mode(), *self._saved_limits())
        s.setValue("editor/usb_mode", mode)
        s.setValue("editor/limit_standalone", standalone)
        s.setValue("editor/limit_usb", usb)
        self.power.set_mode(mode)
        if self.connected_ok and (changed or (self.protocol >= SAVED_LIMITS_PROTOCOL and not self._pedal_config)):
            self._pedal_config = None
            self._apply_usb_config()

    def _on_disconnected(self, why):
        self.trying = False
        self._set_connected(False)
        self.pending.clear()
        self.pending_exp = None
        self.fields_timer.stop()
        if why:
            self._say(why, bad=True)
            self.retry = True                # lost the pedal (unplugged?): the timer looks for it again
            if self.isVisible() or self._wanted_by:
                self.retry_timer.start()
        elif self.isVisible() or self._wanted_by:
            # Disconnected on purpose (the Editor was hidden) but the Effect builder came in meanwhile and needs the pedal
            self.retry = True
            self.retry_timer.start()
            QTimer.singleShot(150, self._try_connect)

    OLD_NOTE = ("This pedal runs OpenGP100 0.3.4: you can change knobs, but adding, moving and removing effects and the "
                "expression pedal need 0.3.5 or newer. Install the newest firmware on the Update pedal tab.")
    OLD_NOTE_2 = ("This pedal's firmware can edit knobs and effects, but renaming a preset and changing its level and tempo need "
                  "0.3.6 or newer. Install the newest firmware on the Update pedal tab.")
    OLD_NOTE_3 = ("Footswitches are shown only. Changing them needs OpenGP100 0.3.8 or newer: install it on the Update pedal tab.")
    FOOTSWITCH_PROTOCOL = 4          # the first protocol that can change a footswitch

    def _on_saved(self):
        self._say("Saved to the pedal.")

    def _on_saved_as(self, slot, name):
        self._say(f"Saved a copy as \u201c{name}\u201d in slot {slot + 1:02d}." + (" This preset still has unsaved changes." if self.modified else ""))

    def _say(self, text, bad=False):
        if not text and self.connected_ok and 0 < self.protocol < self.FOOTSWITCH_PROTOCOL:
            old = {1: self.OLD_NOTE, 2: self.OLD_NOTE_2}
            text, bad = old.get(self.protocol, self.OLD_NOTE_3), True                     # stays until the pedal is updated
        self.message.setText(text)
        self.message.setStyleSheet(f"color:{C['danger']}" if bad else "")

    # ---------------------------------------------------------------- NAM captures
    def _open_captures(self):
        from .captures_dialog import CapturesDialog
        CapturesDialog(self).exec()

    def _open_cabs(self):
        from .cabs_dialog import CabsDialog
        CabsDialog(self).exec()

    def fx_changed(self, slots):
        """The pedal's user effects were read: they get their own names and knobs."""
        self.cat.set_user_fx(slots)
        if self.patch and any(b.effect and b.effect.family == 6 and b.effect.index >= 14 for b in self.patch.blocks):
            self._rebuild()
            self._show_block()

    def cabs_changed(self, slots):
        """The pedal's user cab slots were read: "User 01".. show the stored names."""
        names = {i: s["name"] for i, s in enumerate(slots, 1) if s}
        changed, self.cat.cab_names = names != self.cat.cab_names, names
        if changed and self.patch and any(b.effect and b.family == 4 and b.effect.name.startswith("User ") for b in self.patch.blocks):
            self._rebuild()
            self._show_block()

    def _poll_state(self):
        if self.connected_ok and self.patch is not None and not self.pending and not self.pending_exp and not self.dumping:
            if self.poll_sent and time.monotonic() - self.poll_sent < 5.0:
                return                                       # the last one is still queued (the worker is busy, e.g. a capture upload)
            self.poll_sent = time.monotonic()
            self._pollState.emit()

    def _on_state_poll(self, record, status):
        """The pedal's patch as it is now. Footswitch presses change a block's on/off state on the pedal alone: show it. If the
        pedal switched to another preset or changed the chain, load it as a whole."""
        self.poll_sent = 0.0
        if (self.patch is None or self.pending or self.pending_exp or self.pending_inserts
                or self.fields_timer.isActive() or time.monotonic() - self.last_edit < 1.5):
            return                                           # an answer that may predate our own change
        try:
            now = model.parse_record(record, self.cat)
        except (model.NotNative, ValueError):
            return
        same = (status["position"] == self.position and len(now.blocks) == len(self.patch.blocks)
                and all((a.id, a.family, a.algorithm_id) == (b.id, b.family, b.algorithm_id)
                        for a, b in zip(now.blocks, self.patch.blocks)))
        if not same:
            self._on_patch(record, status)
            return
        for block, new, tile in zip(self.patch.blocks, now.blocks, self.chain.tiles):
            if block.enabled != new.enabled:
                block.enabled = new.enabled
                tile.switch.blockSignals(True)
                tile.switch.setChecked(new.enabled)
                tile.switch.blockSignals(False)
                tile.update()
        if status["modified"] != self.modified:
            self.modified = status["modified"]
            self._update_state()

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
                self.power.set_chain(self.patch.blocks, self.cat)
        ids = set(info.get("usb_shed_ids", ())) if info and info.get("usb_audio") else set()
        if ids != self.usb_off_ids:
            self.usb_off_ids = ids
            self._mark_usb_off()

    def captures_changed(self, slots):
        """The pedal's capture slots were read: the NAM block's Capture knob shows their names."""
        self.capture_names = [s["name"] if s else None for s in slots]
        if self.patch:
            self._show_block()

    def _capture_view(self, block, view):
        """The NAM effect's Capture knob lists the stored capture names (slots 1 to 10) instead of the built-in generic labels."""
        if self.capture_names is None or block.effect is None or block.effect.name != "NAM" or view.index != 0:
            return view
        labels = tuple(n if n else f"Empty {i}" for i, n in enumerate(self.capture_names, 1))
        return replace(view, choices=labels, max=view.min + len(labels) - 1)

    # ---------------------------------------------------------------- data from the pedal
    def _on_names(self, names):
        self.names = names
        self._fill_presets()

    def _on_failed(self, message):
        if self.dumping:
            self._dump_error = message                       # shown on the Pedal memory page
            return
        self._say(message, bad=True)
        self._restore_selection()

    def _restore_selection(self):
        if 0 <= self.position < self.preset_list.count():
            self.preset_list.blockSignals(True)
            self.preset_list.setCurrentRow(self.position)
            self.preset_list.item(self.position).setSelected(True)
            self.preset_list.blockSignals(False)

    def _on_slot_name(self, position, name):
        if position < len(self.names):
            self.names[position] = name
            if position != self.position:
                self._fill_presets()

    def _fill_presets(self):
        self.preset_list.blockSignals(True)
        if self.preset_list.count() != len(self.names):     # keep the items otherwise: a new list scrolls back to the top
            self.preset_list.clear()
            for i in range(len(self.names)):
                item = QListWidgetItem()
                item.setData(Qt.UserRole, i)
                self.preset_list.addItem(item)
        for i, n in enumerate(self.names):
            name = self.patch.name if self.patch and i == self.position else n
            empty = not name
            self.preset_list.item(i).setText(f"{i + 1:02d}    {name or 'Empty'}")
            self.preset_list.item(i).setForeground(QColor("#4d5463" if empty else C["text"]))
        if 0 <= self.position < self.preset_list.count() and self.preset_list.currentRow() != self.position:
            self.preset_list.setCurrentRow(self.position)   # scrolls to it: only when the preset really changed
        self.preset_list.blockSignals(False)

    def _on_patch(self, record, status, inserted=None):
        selected_id, old_count = None, 0
        if self.patch and self.patch.blocks and self.position == status["position"]:
            selected_id = self.patch.blocks[self.selected].id
            old_count = len(self.patch.blocks)
        removed, self._removed = self._removed, None
        self.position, self.modified = status["position"], status["modified"]
        try:
            self.patch = model.parse_record(record, self.cat)
        except model.NotNative as e:
            self.patch = None
            self._say(f"{e} Pick another preset, or load an OpenGP100 preset into this slot first.", bad=True)
        except ValueError as e:
            self.patch = None
            self._say(f"Could not read this preset: {e}", bad=True)
        else:
            self._say("")
        self.pending.clear()
        if self.patch:
            # Positions shift on move/remove. Only a successful insert selects a new block.
            fallback = min(self.selected, max(0, len(self.patch.blocks) - 1))
            if old_count > model.SHORT_CHAIN >= len(self.patch.blocks):
                # A long chain that became a short one has new block ids (0, 1, 2 ... in order): go by position.
                selected_id = None
                if removed is not None and removed < self.selected:
                    fallback = max(0, self.selected - 1)
            self.selected = (inserted if inserted is not None and 0 <= inserted < len(self.patch.blocks)
                             else next((i for i, b in enumerate(self.patch.blocks) if b.id == selected_id), fallback))
        self._rebuild()
        self._update_state()
        if self.names:
            self._fill_presets()

    def _has_changes(self):
        return self.modified or bool(self.pending_inserts) or self.fields_timer.isActive()

    def _update_state(self):
        dirty = self._has_changes()
        self.state_label.setText(f'<span style="color:{C["warn"]}">● Unsaved changes</span>' if dirty
                                 else f'<span style="color:{C["muted"]}">All changes saved</span>')
        self.save_btn.setEnabled(self.connected_ok and self.patch is not None and dirty)
        self.save_as_btn.setEnabled(self.connected_ok and self.patch is not None and self.protocol >= self.SAVE_AS_PROTOCOL)
        self.discard_btn.setEnabled(self.connected_ok and dirty)

    # ---------------------------------------------------------------- drawing the patch
    @property
    def can_chain(self) -> bool:
        return self.connected_ok and self.protocol >= 2

    def _rebuild(self):
        self.chain.clear()
        self.title.setVisible(self.patch is None)
        self.slot_badge.setText(f"P{self.position + 1:02d}")
        self.empty_btn.setVisible(self.patch is None and self.connected_ok and self.protocol >= 2)
        self._show_fields()
        for w in (self.chain_card, self.power, self.panel):             # nothing to show for a slot without an OpenGP100 preset
            w.setVisible(self.patch is not None)
        if self.patch is None:
            self._clear_knobs()
            self.effect_title.setText("")
            self.effect_combo.clear()
            self.panel.setEnabled(False)
            return
        self.panel.setEnabled(self.connected_ok)
        self.power.set_chain(self.patch.blocks, self.cat)
        exp = self.patch.expression
        for i, b in enumerate(self.patch.blocks):
            family = self.cat.families[b.family] if b.family < len(self.cat.families) else "?"
            pic = effect_icons.pixmap(b.family, b.effect.index if b.effect else None, 2)
            tile = Tile(family, self.cat.label(b.effect) if b.effect else "Unknown", b.enabled, i == self.selected, pic, i,
                        exp=bool(exp and exp.block_id == b.id), color=family_color(b.family), footswitch=b.footswitch)
            tile.clicked.connect(lambda i=i: self._select(i))
            tile.toggled.connect(lambda on, b=b: self._toggle(b, on))
            tile.contextRequested.connect(lambda pos, i=i: self._tile_menu(i, pos))
            self.chain.add(tile)
        add = AddTile(self.can_chain and len(self.patch.blocks) < self.max_blocks)
        add.clicked.connect(lambda: self._add_menu(len(self.patch.blocks), add.mapToGlobal(add.rect().bottomLeft())))
        self.chain.add(add, is_tile=False)
        if len(self.patch.blocks) >= self.max_blocks:
            add.hide()      # only after it has its parent: showing a widget without one opens a window for a moment
        self.chain.finish()
        self.chain_scroll.follow(self.selected, len(self.patch.blocks))
        self._mark_usb_off()
        self._show_footswitches()
        self._show_block()

    def _show_footswitches(self):
        """The overview line under the chain."""
        groups = []
        for tag, values in (("−", (model.FS_MINUS, model.FS_BOTH)), ("+", (model.FS_PLUS, model.FS_BOTH)),
                            (FOOTSWITCH_TAGS[model.FS_TOE][0], (model.FS_TOE,))):
            names = [self.cat.label(b.effect) if b.effect else "Unknown" for b in self.patch.blocks if b.footswitch in values]
            if names:
                groups.append((tag, names))
        self.fs_overview.set_groups(groups)

    def _show_fields(self):
        """Name / level / tempo boxes follow the pedal's copy (no signals: they only send what the user types)."""
        self.fields_row.setVisible(self.patch is not None)
        self.fields_row.setEnabled(self.connected_ok and self.protocol >= 3)
        if self.protocol and self.protocol < 3:
            self.name_edit.setToolTip("Renaming needs pedal firmware 0.3.6 or newer (Update pedal tab)")
        if self.patch is None:
            return
        for w, v in ((self.name_edit, self.patch.name), (self.level_spin, min(self.patch.level, 99)), (self.tempo_spin, self.patch.tempo)):
            w.blockSignals(True)
            if w is self.name_edit:
                if not w.hasFocus():
                    w.setText(v)
            else:
                w.setValue(v)
            w.blockSignals(False)

    def _level_changed(self, value):
        if value > 99:                                      # the pedal's P-VOL knob stops working at 100, so 99 is the top
            self.level_spin.setValue(99)                    # (re-enters here with 99)
            return
        self._fields_changed()

    def _fields_changed(self):
        self.fields_timer.start()
        self._update_state()

    def _send_fields_now(self):
        if self.fields_timer.isActive():
            self.fields_timer.stop()
            self._send_fields()

    def _send_fields(self):
        if not self.patch or self.protocol < 3:
            return
        name, level, tempo = self.name_edit.text().strip(), self.level_spin.value(), self.tempo_spin.value()
        if (name, level, tempo) == (self.patch.name, self.patch.level, self.patch.tempo):
            self._update_state()
            return
        self._flush()
        self.patch.name, self.patch.level, self.patch.tempo = name, level, tempo
        self.modified = True
        self._update_state()
        self._setFields.emit(name, level, tempo)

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
        self.fs_btn.setText(f"Footswitch: {FOOTSWITCH_NAMES[block.footswitch]} ▾" if known else "Footswitch ▾")
        self.fs_btn.setEnabled(known and self.protocol >= self.FOOTSWITCH_PROTOCOL)
        self.effect_combo.blockSignals(True)
        self.effect_combo.clear()
        if block is None:
            self.effect_title.setText("This preset has no effects yet: use the + button above")
            self.effect_combo.blockSignals(False)
            return
        fam = self.cat.families[block.family]
        own = block.effect is not None and any((block.family, block.effect.index) == (e.family, e.index) for e in self.cat.og_effects())
        self.effect_title.setText("OPENGP100" if own else fam.upper())       # OpenGP100's own effects are not a stock family
        self.effect_title.setStyleSheet(f"color:{family_color(block.family)}")
        effects = self.cat.effects(block.family)
        for e in effects:
            self.effect_combo.addItem(effect_icons.icon(block.family, e.index), self.cat.label(e), e.index)
        if block.effect:
            self.effect_combo.setCurrentIndex(next(i for i, e in enumerate(effects) if e.index == block.effect.index))
        else:
            self.effect_combo.setCurrentIndex(-1)
            self.effect_combo.setPlaceholderText(f"Unknown {fam} effect")
        self.effect_combo.blockSignals(False)
        if block.effect is None:
            return
        exp = self.patch.expression
        for p in block.effect.params:
            k = make_control(self._capture_view(block, block.view(p)))
            k.accent = family_color(block.family)
            k.set_value(block.value(p))
            k.valueChanged.connect(lambda v, b=block, p=p: self._knob_changed(b, p, v))
            if self.can_chain:
                k.exp_state = bool(exp and exp.block_id == block.id and exp.parameter == p.index)
                k.expressionToggled.connect(lambda on, b=block, p=p: self._expression_toggled(b, p, on))
            self.knobs[p.index] = k
            self.knob_grid.add(k)
        if exp and exp.block_id == block.id:
            param = next((p for p in block.effect.params if p.index == exp.parameter), None)
            if param:
                self.exp_text.setText(f"Pedal moves<br><b style='color:{C['text']}'>{param.name}</b>")
                self.exp_row.setToolTip("The expression pedal moves this knob from the heel value to the toe value. "
                                        "A preset has one expression link: linking another knob moves it.")
                view = block.view(param)
                heel = make_control(view, "Heel", view.min)
                toe = make_control(view, "Toe", view.max)
                heel.set_value(exp.heel)
                toe.set_value(exp.toe)
                for kn in (heel, toe):
                    kn.valueChanged.connect(lambda _v, b=block, p=param: self._exp_range_changed(b, p))
                    self.exp_holder.addWidget(kn)
                self.exp_knobs = (heel, toe)
                self.exp_row.show()

    # ---------------------------------------------------------------- user actions
    def _select(self, i):
        if self.patch and i != self.selected:
            self._finish_edits()
            self.selected = i
            self._rebuild()

    def _knob_changed(self, block, param, value):
        block.values[param.slot] = value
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

    def _save_current(self):
        self._finish_edits()
        self._save.emit()

    def _refresh_current(self):
        self._finish_edits()
        self._refresh.emit()

    def _finish_edits(self):
        # Queue all deferred writes before the next worker command.
        self._flush()
        self._send_fields_now()

    def _flush(self):
        self.timer.stop()
        self.last_edit = time.monotonic()
        if self.pending_exp:
            link, self.pending_exp = self.pending_exp, None
            self._setExpression.emit(link, False)
        if self.pending:
            changes = [(b, i, v) for (b, i), v in self.pending.items()]
            self.pending.clear()
            self._setParams.emit(changes)

    def _on_applied(self, block_id, index, value):
        """The pedal clamps; show what it really applied, unless the user is already moving that knob again."""
        if (block_id, index) in self.pending or not self.patch:
            return
        block = self.patch.blocks[self.selected] if self.patch.blocks else None
        knob = self.knobs.get(index)
        if block and block.id == block_id and knob and abs(knob.value() - value) > 1e-6:
            if knob.busy():       # being dragged: an old echo would pull it back (jerky); show the final one afterwards
                # Replacement can reuse both the block ID and the parameter index.
                def retry():
                    if self.knobs.get(index) is knob:
                        self._on_applied(block_id, index, value)

                QTimer.singleShot(350, retry)
                return
            knob.set_value(value)

    def _toggle(self, block, on):
        self._finish_edits()
        block.enabled = on
        self.modified = True
        self._update_state()
        self._setEnabled.emit(block.id, on)

    def _effect_chosen(self, row):
        block = self.patch.blocks[self.selected]
        algorithm = self.effect_combo.itemData(row)
        if block.effect and algorithm == block.effect.index:
            return
        self._finish_edits()
        self._replace.emit(self.selected, block.family, algorithm)

    SAVE_AS_PROTOCOL = 5

    def _save_as(self):
        """Copy the working preset into another slot, under another name. This preset stays open and keeps its unsaved changes."""
        if not self.patch:
            return
        self._finish_edits()
        source, names = self.position, self.names.copy()
        dialog = QDialog(self)
        dialog.setWindowTitle("Save as")
        lay = QVBoxLayout(dialog)
        lay.addWidget(QLabel("Store a copy of this preset in another slot.\nThis preset stays open with its unsaved changes."))
        name = QLineEdit(self.patch.name)
        name.setMaxLength(11)
        slots = QComboBox()
        for i, n in enumerate(names):
            if i != source:
                slots.addItem(f"{i + 1:02d}    {n or '(empty)'}", i)
        # the first empty slot after this one is a good default
        empties = [r for r in range(slots.count()) if not names[slots.itemData(r)]]
        later = [r for r in empties if slots.itemData(r) > source]
        if later or empties:
            slots.setCurrentIndex((later or empties)[0])
        lay.addWidget(QLabel("Name"))
        lay.addWidget(name)
        lay.addWidget(QLabel("Slot"))
        lay.addWidget(slots)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        lay.addWidget(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        text, slot = name.text().strip(), slots.currentData()
        if not text or slot is None:
            self._say("Give the copy a name (1 to 11 characters).", bad=True)
            return
        if names[slot]:
            ask = QMessageBox(QMessageBox.Question, "Overwrite preset",
                              f"Slot {slot + 1:02d} holds \u201c{names[slot]}\u201d. Replace it with this copy?",
                              QMessageBox.Yes | QMessageBox.Cancel, self)
            if ask.exec() != QMessageBox.Yes:
                return
        self._saveAs.emit(source, slot, text, names[slot])

    def _confirm_discard(self) -> bool:
        if not self._has_changes():
            return True
        box = QMessageBox(QMessageBox.Question, "Unsaved changes",
                          "This preset has changes that are not saved on the pedal. Switching presets throws them away.",
                          QMessageBox.Discard | QMessageBox.Cancel, self)
        return box.exec() == QMessageBox.Discard

    def _preset_clicked(self, item):
        if item is None or not self.connected_ok:
            return
        position = item.data(Qt.UserRole)
        if position == self.position:
            return
        if not self._confirm_discard():
            # Qt finishes applying the mouse selection after currentItemChanged.
            QTimer.singleShot(0, self._restore_selection)
            return
        self.selected = 0
        self._discard_and_recall(position)

    def _discard_and_recall(self, position):
        self.timer.stop()
        self.pending.clear()
        self.pending_exp = None
        self.fields_timer.stop()
        self._recall.emit(position)

    # ---------------------------------------------------------------- chain editing
    def _need_chain(self) -> bool:
        if self.protocol < 2:
            self._say("This pedal's firmware (0.3.4) can only change knobs. Update it to 0.3.6 or newer on the Update pedal tab "
                      "to add, move and remove effects.", bad=True)
            return False
        return True

    def _add_menu(self, position, where=None):
        """Open the "Add effect" screen (group list + effect list) and insert the chosen effect at `position`."""
        if not self._need_chain():
            return
        dialog = AddEffectDialog(self.cat, self, f"It goes in position {position + 1} of {len(self.patch.blocks) + 1}.")
        if dialog.exec() == QDialog.Accepted and dialog.choice:
            self._insert_block(position, *dialog.choice)

    def _insert_block(self, position, family, algorithm):
        if not self._need_chain():
            return
        self._finish_edits()
        self.pending_inserts += 1
        self._update_state()
        self._insert.emit(position, family, algorithm)

    def _insert_finished(self, position, result):
        self.pending_inserts -= 1
        if result is None:
            self._update_state()
        else:
            self._on_patch(*result, inserted=position)

    def _tile_menu(self, i, pos):
        if not self.patch:
            return
        menu = QMenu(self)
        n = len(self.patch.blocks)
        menu.addAction("Move left", lambda: self._move_block(i, i - 1)).setEnabled(i > 0 and self.protocol >= 2)
        menu.addAction("Move right", lambda: self._move_block(i, i + 1)).setEnabled(i < n - 1 and self.protocol >= 2)
        menu.addSeparator()
        menu.addAction("Add effect before", lambda: self._add_menu(i, pos)).setEnabled(n < self.max_blocks and self.protocol >= 2)
        menu.addAction("Add effect after", lambda: self._add_menu(i + 1, pos)).setEnabled(n < self.max_blocks and self.protocol >= 2)
        menu.addSeparator()
        switches = menu.addMenu("Footswitch")
        self._fill_footswitch_menu(switches, self.patch.blocks[i])
        switches.setEnabled(self.protocol >= self.FOOTSWITCH_PROTOCOL)
        menu.addSeparator()
        menu.addAction("Remove effect", lambda: self._remove_block(i)).setEnabled(self.protocol >= 2)
        menu.exec(pos)

    def _move_block(self, source, target):
        if self._need_chain() and self.patch and 0 <= target < len(self.patch.blocks):
            self._finish_edits()
            self._move.emit(source, target)

    def _remove_block(self, i):
        if self._need_chain():
            self._finish_edits()
            self._removed = i
            self._remove.emit(i)

    def _start_empty(self):
        if self._need_chain():
            self.selected = 0
            self._newPatch.emit()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Delete and self.patch and self.patch.blocks and self.protocol >= 2:
            self._remove_block(self.selected)
        else:
            super().keyPressEvent(e)

    # ---------------------------------------------------------------- footswitches
    def _fill_footswitch_menu(self, menu, block):
        linked = bool(self.patch.expression and self.patch.expression.block_id == block.id)
        for value, text in ((model.FS_NONE, "None"), (model.FS_MINUS, "−  footswitch"), (model.FS_PLUS, "+  footswitch"),
                            (model.FS_BOTH, "Both"), (model.FS_TOE, "Toe switch (expression pedal)")):
            if value == model.FS_TOE and not linked:
                text = "Toe switch: link the expression pedal first"
            act = menu.addAction(text)
            act.setCheckable(True)
            act.setChecked(block.footswitch == value)
            act.setEnabled(value != model.FS_TOE or linked)
            act.triggered.connect(lambda _checked=False, b=block, v=value: self._set_footswitch(b, v))
        menu.addSeparator()
        menu.addAction("Works in STOMP mode: hold + on the pedal").setEnabled(False)

    def _footswitch_button(self):
        if not self.patch or not self.patch.blocks:
            return
        block = self.patch.blocks[self.selected]
        menu = QMenu(self)
        menu.addAction(f"Footswitch for {self.cat.label(block.effect) if block.effect else 'this effect'}:").setEnabled(False)
        self._fill_footswitch_menu(menu, block)
        menu.exec(self.fs_btn.mapToGlobal(self.fs_btn.rect().bottomLeft()))

    def _set_footswitch(self, block, value):
        if self.protocol < self.FOOTSWITCH_PROTOCOL:
            self._say(self.OLD_NOTE_3, bad=True)
            return
        if value != block.footswitch:
            self._finish_edits()
            self._setFootswitch.emit(block.id, value)

    # ---------------------------------------------------------------- expression pedal
    def _exp_menu(self):
        block = self.patch.blocks[self.selected] if self.patch and self.patch.blocks else None
        if block is None or block.effect is None or not self._need_chain():
            return
        exp = self.patch.expression
        menu = QMenu(self)
        menu.addAction("Pedal moves this knob:").setEnabled(False)
        for p in block.effect.params:
            act = menu.addAction(p.name)
            act.setCheckable(True)
            act.setChecked(bool(exp and exp.block_id == block.id and exp.parameter == p.index))
            act.triggered.connect(lambda checked, b=block, p=p: self._expression_toggled(b, p, checked))
        menu.addSeparator()
        menu.addAction("Remove the expression link", lambda: self._expression_toggled(block, block.effect.params[0], False)
                       ).setEnabled(exp is not None)
        menu.exec(self.exp_btn.mapToGlobal(self.exp_btn.rect().bottomLeft()))

    def _expression_toggled(self, block, param, on):
        if not self._need_chain():
            return
        self._finish_edits()
        view = block.view(param)
        self._setExpression.emit((block.id, param.index, view.min, view.max) if on else None, True)

    def _exp_range_changed(self, block, param):
        heel, toe = self.exp_knobs
        self.patch.expression.heel, self.patch.expression.toe = heel.value(), toe.value()
        self.pending_exp = (block.id, param.index, heel.value(), toe.value())
        self.modified = True
        self._update_state()
        if not self.timer.isActive():
            self.timer.start()
