"""The Editor's connection to the pedal. Lives in its own thread so the window never waits for USB.

Every slot runs in that thread; results come back as signals. `connector()` -> (Client, close) so tests can use a fake pedal."""
from __future__ import annotations

import errno
import os
import time

from PySide6.QtCore import QObject, Qt, Signal, Slot

from gp100mods.editor import loudness, model, protocol
from gp100mods.editor.history import copy, key
from gp100mods.i18n import tr
from gp100mods.music import riff

from .sides import BORROWED, SETTLE_S, dry_side, give_back
from .through import NoSound
from .widgets import app_settings
from .workers import Cancelled

MASTER_S = 0.9                 # the volume is asked for this seldom beside the preset
WATCH_S = 2.0                  # the pedal says for 5 s what changes on it, then it has to be asked again
PRESET_CHECK_S = 0.25
CHANGED_S = .4                         # after a preset change: its sound has begun and the echoes of the one before are gone
NO_PEDAL = tr("No pedal found. Connect the powered GP-100 by USB.")


class Draft:
    """The unsaved state of one preset, in case the pedal switches away (which drops it) before it is stored: the last record read
    with changes (None = as stored), and by key what was done since: calls that make those changes once more."""
    def __init__(self, preset, record=None):
        self.preset, self.record, self.since = preset, record, {}


class NotReady(ConnectionError):
    """The pedal is not there yet (unplugged, starting up, port busy): the Editor keeps trying quietly."""


class Unavailable(ConnectionError):
    """Trying again will not help (other firmware, no permission): the Editor stops and tells the user."""


def real_connector():
    """Find the pedal by its USB product string (never by the MIDI port name), open its MIDI port. Runs in the worker thread."""
    if os.environ.get("GP100_EDITOR_CONNECTOR"):               # dev only: "module:function" returning (Client, close), e.g. the PC simulator
        import importlib
        module, _, name = os.environ["GP100_EDITOR_CONNECTOR"].partition(":")
        return getattr(importlib.import_module(module), name)()
    from gp100mods import pedal
    u = pedal.updater()
    devices = u.discover()
    if not devices:
        if pedal.portable.pedals_without_midi():
            raise NotReady(tr("The pedal's MIDI port is not available yet. Another program, such as the GP-100 app, may be using it: "
                              "close it."))
        raise NotReady(NO_PEDAL)
    if len(devices) > 1:
        raise Unavailable(tr("More than one GP-100 is connected. Leave only one plugged in."))
    d = devices[0]
    if d.is_recovery:
        raise Unavailable(tr("The pedal is in recovery mode. Install firmware on Firmware → Update pedal, or restart the pedal."))
    if d.is_stock or not d.is_opengp100:
        raise Unavailable(tr("The pedal runs Valeton's firmware. Live editing needs OpenGP100: install it on Firmware → Update pedal."))
    midi = u.Midi(d)
    try:
        midi.__enter__()
    except OSError as e:
        if e.errno == errno.EACCES:
            raise Unavailable(str(e)) from e
        raise NotReady(str(e)) from e
    return protocol.Client(protocol.MidiTransport(u, midi, timeout=0.7)), lambda: midi.__exit__(None, None, None)


class EditorWorker(QObject):
    connected = Signal(object)            # hello dict
    disconnected = Signal(str)            # why ("" = on request)
    searching = Signal(str)               # not connected yet, still trying (text for the user)
    unavailable = Signal(str)             # not connected, trying again will not help
    patchLoaded = Signal(bytes, object)   # record, status dict
    insertFinished = Signal(int, object)  # requested position, (record, status) or None on failure
    namesLoaded = Signal(object)          # list of the names of all presets, 99 or 198
    slotNameLoaded = Signal(int, str)
    applied = Signal(int, int, float)     # block id, parameter index, value the pedal applied
    refused = Signal(int, int)            # the same, for a value the pedal did not take
    blocksRemoved = Signal(object)        # block ids
    blocksAdded = Signal(object, object)  # positions, (record, status) or None if nothing was added
    synced = Signal()                     # everything asked for before `sync` is done and was told
    patchApplied = Signal(bool)           # the state that `apply_patch` was given plays now
    patchOpened = Signal(bool)            # a preset from a file plays now, or (False) `failed` said why not
    saved = Signal(int, str)              # the preset that was stored, its name
    savedAs = Signal(int, str)
    presetDeleted = Signal(int, str)      # slot, the name it had
    presetCopied = Signal(int, int, str)  # from, to, name
    presetsDone = Signal(str, object, int, str)      # "deleted" or "copied", the slots it worked for, how many were asked for, "" or what went wrong
    presetsRead = Signal(object, int, str)           # [(slot, record)], how many were asked for, "" or what went wrong
    capturesLoaded = Signal(object)       # list of 10: {"name", "length", "crc"} or None for an empty slot
    captureStage = Signal(str, int, int)  # what is going on ("Converting", "Sending", ...), sent bytes, total (0 = unknown)
    fxLoaded = Signal(object)             # {slot: recipe dict | {"name"} | None} for the 16 user effect slots (protocol 10)
    fxStage = Signal(str, int, int)       # sending a user effect: text, bytes sent, total
    fxWritten = Signal(int)               # slot stored (the slots were re-read: fxLoaded follows)
    fxUsage = Signal(int, object)         # slot, positions of the presets that use it
    cabsLoaded = Signal(object)           # list of 20: {"name", ...} or None for an empty user cab slot
    captureFinished = Signal(bool)        # an add / delete ended. True = it worked and the slots were re-read; False = `failed` or
                                          # `disconnected` said why
    stateLoaded = Signal(bytes, object)   # a poll: the pedal's current record and status (footswitches change it by themselves)
    diagnosticsLoaded = Signal(object)    # the pedal's own load numbers (dict), or None if this firmware cannot tell
    dumpStage = Signal(str, float)        # memory dump: what is read, 0..1
    dumpDone = Signal(bytes)              # memory dump: the .zip (empty = cancelled or failed; `failed` says why)
    positionSeen = Signal(int)             # the preset that plays, asked for while no page shows it
    outputLoaded = Signal(object, int)    # Client.output() after a question or a change with this number; None = it did not work
    tunerLoaded = Signal(object, int)     # Client.tuner() after a question or a change with this number; None = it did not work
    tuningsLoaded = Signal(object)        # Client.tunings()
    sideReady = Signal(object, str)       # borrow_side: the side that records without effects (0, 1; None = it did not work), why not
    gainFound = Signal(object, object, str)       # find_gain: its Through, the gain or None, why not
    knobsTried = Signal(int, object)              # try_knobs: slot, [loudness.Found]
    tryingEnded = Signal(str)                     # an error or ""
    presetMeasured = Signal(int, object, str)     # measure_presets: slot, (loudness, level, peak) or None, a note
    measuringEnded = Signal(str)          # "" or what went wrong
    presetWritten = Signal(int)
    changedOnPedal = Signal()             # a hand or a foot changed something there: read it again (firmware that says so)
    _heard = Signal()                     # from the port's thread: something came
    writingEnded = Signal(int, str)       # write_levels: how many were stored, "" or what went wrong
    drumsLoaded = Signal(object)          # Client.drums()
    masterLoaded = Signal(int)            # MASTER, 0..99, of the output settings that play
    settingsLoaded = Signal(object, str)  # Client.settings() after a question or a change (None = it did not work), and what the pedal refused
    menuLoaded = Signal(object)           # Client.settings(), read beside the preset: a foot changes what the footswitches do, too
    pedalStands = Signal(object)          # Client.pedal() after poll_pedal, None = it did not work
    pedalLoaded = Signal(object, int)     # Client.pedal() after a question or a calibration with this number; None = it did not work
    looperLoaded = Signal(object, int)    # Client.looper() after a question or a button with this number; None = it did not work
    presetsMoved = Signal(list, list)     # [(from, to)] as they were stored, one after the other; the presets that were to move
    failed = Signal(str)

    def __init__(self, connector=real_connector):
        super().__init__()
        self._position, self._computer_plays = None, False
        self._draft = None
        self._polled, self._master_told = None, 0.0
        self._watched = None                  # when the pedal was last asked to say what changes; None = it cannot
        self._heard.connect(self._look, Qt.QueuedConnection)
        self._preset_checked = 0.0            # when the pedal last said that it still plays the preset the window shows
        self.connector, self.client, self._close = connector, None, None
        self.cancel_dump = False               # set from the window's thread; read between memory reads

    # -- helpers
    def _lost(self, error):
        self._drop()
        if os.environ.get("GP100_EDITOR_DEBUG"):
            print(f"[editor] lost the connection: {error or 'no answer'}", flush=True)
        self.disconnected.emit(tr("Lost the connection to the pedal. Reconnect the USB cable; the Editor continues by itself."))

    def _drop(self):
        if self._close:
            try:
                self._close()
            except Exception:                                  # noqa: BLE001
                pass
        self.client = self._close = self._watched = None
        self._position = self._draft = self._polled = None
        self._master_told = 0.0

    def _run(self, fn):
        """Run one pedal call; report a pedal refusal or a lost connection. Returns True if it worked."""
        if self.client is None:
            return False
        try:
            fn()
            return True
        except protocol.PedalError as e:
            self.failed.emit(tr("The pedal said: {error}.", error=e))
        except (TimeoutError, OSError, RuntimeError) as e:
            self._lost(e)
        return False

    def _read_patch(self, record=None):
        record, status = record or self.client.read_patch(), self.client.status()
        # READ_NAMES returns the live edit for the active slot. Only after leaving
        # can we distinguish its saved name from a discarded edit or an empty slot.
        if self._position is not None and self._position != status["position"]:
            self.slotNameLoaded.emit(self._position, self.client.names(self._position, 1)[0])
            self._preset_checked = 0.0
        self._position = status["position"]
        if status["modified"]:
            self._draft = Draft(self._position, record)
        elif self._draft and self._draft.preset == self._position:
            self._draft = None
        return record, status

    def _remember(self, preset, change, key=None):
        """This was changed in `preset`, or should have been and the pedal had switched away already: save() may have to do it again."""
        if self._draft is None or self._draft.preset != preset:
            self._draft = Draft(preset)
        key = key or object()
        self._draft.since.pop(key, None)                       # the newest value goes last
        self._draft.since[key] = change

    def _send_patch(self, record=None):
        return self._run(lambda: self.patchLoaded.emit(*self._read_patch(record)))

    def _change(self, preset, change, key=None) -> bool:
        """Make a change that save() may have to make again. False = the pedal plays another preset by now."""
        there = self.client.status()["position"] == preset
        if there:
            try:
                change()
            except protocol.PedalError:
                there = self.client.status()["position"] == preset       # refused because it met another preset?
                if there:
                    raise
        self._remember(preset, change, key)
        return there

    SWITCHED = tr("The pedal switched to another preset. Nothing was changed.")

    def _edit(self, fn, preset=None, switched=SWITCHED, known=lambda: None, again=True) -> bool:
        """Make one change to the patch, then send the window what the pedal has now, also after a refusal: it may already show the
        change. `preset`: the change was meant for this preset, and the pedal may have switched since (a footswitch). `known()`: the
        record, if `fn` has read it after its last change. `again`: save() may do it once more."""
        if self.client is None:
            return False
        problem = ""
        try:
            if preset is None or not again:
                if preset is not None and self.client.status()["position"] != preset:
                    problem = switched
                else:
                    fn()
            elif not self._change(preset, fn):
                problem = switched
        except protocol.PedalError as e:
            problem = tr("The pedal said: {error}.", error=e)
        except (TimeoutError, OSError, RuntimeError) as e:
            self._lost(e)
            return False
        read = self._send_patch(known())
        if problem and self.client is not None:
            self.failed.emit(problem)              # last: a new patch clears the window's message
        return read and not problem

    def _position_of(self, block):
        """Where the block with this id is in the chain now: earlier commands may have moved it."""
        ids = self.client.chain()
        if block not in ids:
            raise protocol.PedalError(3)
        return ids.index(block)

    # -- slots
    @Slot()
    def connect_pedal(self):
        """One attempt. Not there yet -> `searching` (the window tries again); a real problem -> `unavailable`."""
        if self.client is not None:
            return
        t0 = time.monotonic()
        try:
            self.client, self._close = self.connector()
        except NotReady as e:
            self.searching.emit(str(e)); return
        except Unavailable as e:
            self.unavailable.emit(str(e)); return
        except ConnectionError as e:
            self.unavailable.emit(str(e)); return
        except Exception as e:                                 # noqa: BLE001
            self.searching.emit(tr("The pedal's MIDI port did not open yet. {error}", error=e)); return
        hello = None
        for _ in range(3):                                     # a pedal that just started may miss the first questions
            try:
                hello = self.client.hello()
                break
            except (TimeoutError, OSError):
                continue
            except protocol.PedalError as e:
                self._drop(); self.unavailable.emit(tr("The pedal said: {error}.", error=e)); return
        if hello is None:
            self._drop()
            self.searching.emit(tr("The pedal does not answer yet. If this stays, it needs OpenGP100 0.3.4 or newer "
                                   "(Firmware → Update pedal)."))
            return
        if hello["protocol"] > protocol.PROTOCOL_VERSION:
            self._drop(); self.unavailable.emit(tr("This pedal's editing protocol is newer than this app. Update the app.")); return
        if os.environ.get("GP100_EDITOR_DEBUG"):
            print(f"[editor] connected in {time.monotonic() - t0:.2f} s, protocol {hello['protocol']}", flush=True)
        if hello["protocol"] >= protocol.EFFECTS_PROTOCOL:
            try:
                hello["effects"] = self.client.effects()
            except (TimeoutError, OSError, protocol.PedalError):
                pass                                            # then every effect counts as there; the pedal refuses what is not
        try:
            give_back(self.client)
            hello["settings"] = self.client.settings()          # which sides are recorded dry: ComputerSound wants to know
        except Exception:                                      # noqa: BLE001 - old firmware; nothing else needs it
            pass
        try:
            if self.client.listen(self._heard.emit):
                hello["notices"], self._watched = True, time.monotonic()
        except (TimeoutError, OSError):
            pass                                                # then the window asks often instead
        self.connected.emit(hello)
        self.refresh()

    @Slot()
    def _look(self):
        if self.client is not None and self._watched is not None and self.client.take_change():
            self.changedOnPedal.emit()

    def _keep_watching(self):
        if self._watched is not None and time.monotonic() - self._watched > WATCH_S:
            self.client.watch()
            self._watched = time.monotonic()

    @Slot()
    def stop(self):
        """The last command: ends the thread once everything asked for before it is done."""
        self._guitar_back()
        self._drop()
        self.thread().quit()

    @Slot()
    def disconnect_pedal(self):
        was = self.client is not None
        self._guitar_back()
        self._drop()
        if was:
            self.disconnected.emit("")

    @Slot()
    def refresh(self):
        if self._send_patch():
            self._run(lambda: self.namesLoaded.emit(self.client.names()))

    @Slot(int, object)
    def set_params(self, preset, changes):
        """changes: list of (block id, parameter index, value), already merged by the window."""
        problem = ""
        for block, index, value in changes:
            if self.client is None:
                return

            def change(block=block, index=index, value=value):
                return self.client.set_param(block, index, value)
            try:
                if time.monotonic() - self._preset_checked > PRESET_CHECK_S:      # not with every step of a knob being turned
                    if self.client.status()["position"] != preset:
                        problem = self.SWITCHED
                    else:
                        self._preset_checked = time.monotonic()
                if problem == self.SWITCHED:
                    self.refused.emit(block, index)
                    self._remember(preset, change, (block, index))
                    continue
                self.applied.emit(block, index, change())
                self._remember(preset, change, (block, index))
            except protocol.PedalError as e:                   # the other knobs are still worth sending
                self.refused.emit(block, index)
                problem = tr("The pedal said: {error}.", error=e)
            except (TimeoutError, OSError, RuntimeError) as e:
                self._lost(e)
                return
        if problem and self._send_patch():
            self.failed.emit(problem)

    @Slot(int, int, bool)
    def set_enabled(self, preset, block, on):
        self._edit(lambda: self.client.set_enabled(block, on), preset)

    @Slot(int, int, int)
    def set_footswitch(self, preset, block, value):
        self._edit(lambda: self.client.set_footswitch(block, value), preset)

    @Slot(int, int, int)
    def set_midi_switch(self, preset, block, value):
        self._edit(lambda: self.client.set_midi_switch(block, value), preset)

    @Slot(int, int, int, int)
    def replace_block(self, preset, block, family, algorithm):
        self._edit(lambda: self.client.replace_block(self._position_of(block), family, algorithm), preset)

    @Slot(int)
    def save(self, preset):
        """Store `preset` with its changes, also if the pedal has switched to another one since."""
        if self.client is None:
            return
        name = ""

        def go():
            nonlocal name
            self._store(preset)
            name = self.client.names(preset, 1)[0]
        error = self._attempt(go)
        if not self._send_patch():
            return
        if error:
            self.failed.emit(tr("The preset was not saved. {error}", error=error))
        else:
            self.slotNameLoaded.emit(preset, name)
            self.saved.emit(preset, name)

    def _store(self, preset):
        """SAVE stores whatever plays, and a footswitch may change that at any moment. So look before and after it; if the pedal was
        on another preset, go back, make the changes again, store them and return to where the player went."""
        draft, self._draft = self._draft, None
        if draft and draft.preset != preset:
            draft = None
        switched = protocol.PedalError(protocol.SWITCHED)
        at = self.client.status()
        back = at["position"]
        try:
            for _ in range(self.SAVE_TRIES):
                if at["position"] != preset or draft and not at["modified"]:
                    if draft is None or at["position"] != preset and at["modified"]:
                        raise switched                         # nothing to store, or it would cost the changes made over there
                    found = self._make_again(draft, at["position"] != preset)
                    if found == self.STORED:
                        break
                    if found != self.READY:
                        at = self.client.status()
                        if at["position"] != preset:
                            back = at["position"]
                            if at["modified"]:                 # some of the changes went here
                                self.client.recall(back)
                                at["modified"] = False
                        continue
                self.client.save()
                for tries in range(40):                        # the pedal writes its flash after answering
                    try:
                        at = self.client.status()
                    except TimeoutError:                       # still writing
                        if tries == 2:
                            raise
                        continue
                    if at["position"] != preset or not at["modified"]:
                        break
                    time.sleep(0.05)
                if at["position"] == preset and not at["modified"]:
                    break
                if at["position"] != preset:                   # before or after it was stored? The next round finds out
                    back = at["position"]
            else:
                raise switched if at["position"] != preset else protocol.PedalError(protocol.NOT_STORED)
        finally:
            if back != preset and self.client.status()["position"] == preset:
                self.client.recall(back)

    SAVE_TRIES = 4
    READY, STORED = "ready", "stored"

    def _make_again(self, draft, away):
        """Load the preset of `draft` and change it like that. -> READY to be stored, STORED already, None = the pedal switched again."""
        try:
            if away:
                self.client.recall(draft.preset)
            wanted = model.parse_record(draft.record) if draft.record else None
            if wanted:
                try:
                    model.parse_record(self.client.read_patch())
                except ValueError:                             # an empty slot, or a preset of Valeton's firmware
                    self.client.new_patch()
                self._become(wanted)
                if not self._plays(self.client.read_patch(), wanted) or draft.since and self.client.chain() != [b.id for b in wanted.blocks]:
                    raise protocol.PedalError(protocol.NOT_STORED)
            for change in list(draft.since.values()):
                change()
            at = self.client.status()
        except protocol.PedalError:
            if self.client.status()["position"] == draft.preset:
                raise
            return None
        if at["position"] != draft.preset:
            return None
        if at["modified"]:
            return self.READY
        return self.STORED if wanted and self._plays(self.client.read_patch(), wanted) else None

    @Slot(int, int, str, str)
    def save_as(self, source, slot, name, expected):
        """Only write the copy if the dialog still describes the pedal."""
        def go():
            if self.client.status()["position"] != source:
                self.failed.emit(tr("The active preset changed. Open Save as again."))
                return
            actual = self.client.names(slot, 1)[0]
            if actual != expected:
                self.slotNameLoaded.emit(slot, actual)
                self.failed.emit(tr("Slot {slot} changed. Nothing was written. Open Save as again.", slot=f"{slot + 1:02d}"))
                return
            self.client.save_as(slot, name)
            time.sleep(0.4)                    # the pedal writes its flash after answering
            self.slotNameLoaded.emit(slot, self.client.names(slot, 1)[0])
            self.savedAs.emit(slot, name)
        self._run(go)

    @Slot(int, int, str)
    def delete_preset(self, back, slot, expected):
        """Empty a slot for good and go on with preset `back`, which plays now. `expected`: the name the user has confirmed."""
        def go():
            if slot != back:
                actual = self.client.names(slot, 1)[0]
                if actual != expected:                         # reordered or saved on the pedal since
                    self.slotNameLoaded.emit(slot, actual)
                    raise protocol.PedalError(protocol.SLOT_CHANGED)
            try:
                self.client.clear_preset(slot)
            finally:
                if self.client.status()["position"] == slot != back:
                    self.client.recall(back)
            if slot != back:
                self.slotNameLoaded.emit(slot, self.client.names(slot, 1)[0])
        if self._edit(go, back, again=False):
            self.presetDeleted.emit(slot, expected)

    def _many(self, back, go) -> str:
        """Do something that leads through several presets, and come back to the one that plays. What went wrong, "" = nothing."""
        def there_and_back():
            if self.client.status()["position"] != back:
                raise protocol.PedalError(protocol.SWITCHED)
            try:
                go()
            finally:
                if self.client.status()["position"] != back:
                    self.client.recall(back)
        error = self._attempt(there_and_back)
        self._send_patch()
        return error

    @Slot(int, object)
    def delete_presets(self, back, presets):
        """presets: [(slot, name)] as the user has confirmed them. Ends at the first one that is another preset by now."""
        done = []

        def go():
            for slot, name in presets:
                if slot != back and self.client.names(slot, 1)[0] != name:
                    raise protocol.PedalError(protocol.SLOT_CHANGED)
                self.client.clear_preset(slot)
                done.append(slot)
                if slot != back:
                    self.slotNameLoaded.emit(slot, self.client.names(slot, 1)[0])
                self.presetDeleted.emit(slot, name)
        error = self._many(back, go)
        self.presetsDone.emit("deleted", done, len(presets), error)

    @Slot(int, object, object)
    def copy_presets(self, back, presets, empty):
        """presets: [(slot, name)]; `empty`: slots that look empty, in the order to use them. Whether one is, only its effects tell."""
        done, empty = [], list(empty)

        def go():
            for slot, name in presets:
                target = None
                while empty and target is None:
                    self.client.recall(empty[0])
                    there = model.parse_record(self.client.read_patch())
                    if model.is_empty_name(there.name) and not there.blocks:
                        target = empty[0]
                    empty.pop(0)
                if target is None:
                    raise protocol.PedalError(protocol.SLOT_CHANGED)
                self.client.recall(slot)
                saved = model.parse_record(self.client.read_patch()).name
                if slot != back and saved.strip() != name.strip():        # the one that plays may have had a new name that was not saved
                    raise protocol.PedalError(protocol.SLOT_CHANGED)
                if self.client.status()["position"] != slot:   # a footswitch meanwhile
                    raise protocol.PedalError(protocol.SWITCHED)
                self.client.save_as(target, saved)
                time.sleep(0.4)                                # the pedal writes its flash after answering
                done.append(target)
                self.presetCopied.emit(slot, target, saved)
        error = self._many(back, go)
        self.presetsDone.emit("copied", done, len(presets), error)

    @Slot(int, object)
    def read_presets(self, back, slots):
        records = []

        def go():
            for slot in slots:
                self.client.recall(slot)
                record = self.client.read_patch()
                if self.client.status()["position"] != slot:
                    raise protocol.PedalError(protocol.SWITCHED)
                records.append((slot, record))
        error = self._many(back, go)
        self.presetsRead.emit(records, len(slots), error)

    @Slot()
    def poll_state(self):
        """Ask for the patch again so the Editor follows footswitch presses on the pedal. Quiet: a failed poll is not an error."""
        if self.client is None:
            return
        try:
            self._keep_watching()
            self.stateLoaded.emit(*self._read_whole())
            seldom = time.monotonic() - self._master_told > MASTER_S
            if seldom:
                self._master_told = time.monotonic()
                self._tell_master()
            if (seldom or self._watched is not None) and self.client.hello(cached=True)["protocol"] >= protocol.SETTINGS_PROTOCOL:
                self.menuLoaded.emit(self.client.settings())
        except protocol.PedalError:
            pass
        except (TimeoutError, OSError, RuntimeError) as e:
            self._lost(e)

    def _read_whole(self):
        """A record comes in pieces, and a foot may change the preset between two of them. So one that differs from the last is read again
        until it holds still; a knob that is being turned never does, that one is taken as it is."""
        for _ in range(3):
            before, record = self.client.status(), self.client.read_patch()
            still, self._polled = record == self._polled, record
            if still and self.client.status()["position"] == before["position"]:
                break
        return self._read_patch(record)

    @Slot()
    def poll_pedal(self):
        """Where the expression pedal stands: it moves the sound, not the preset, so the patch does not show it. Quiet, like poll_state."""
        if self.client is None:
            return
        try:
            self.pedalStands.emit(self.client.pedal())
        except protocol.PedalError:
            self.pedalStands.emit(None)
        except (TimeoutError, OSError, RuntimeError) as e:
            self._lost(e)

    def _tell_master(self):
        if self.client.hello(cached=True)["protocol"] >= protocol.OUTPUTS_PROTOCOL:
            self.masterLoaded.emit(round(self.client.output()["values"][protocol.OUT_VOLUME]))

    @Slot()
    def poll_master(self):
        """Only the volume and which preset plays, while another page than the Effects is shown. Quiet, like poll_state."""
        if self.client is None:
            return
        try:
            self._keep_watching()
            self.positionSeen.emit(self.client.status()["position"])
            if self.client.hello(cached=True)["protocol"] >= protocol.OUTPUTS_PROTOCOL:
                self.outputLoaded.emit(self.client.output(), 0)           # also which of the two volumes plays
        except protocol.PedalError:
            pass
        except (TimeoutError, OSError, RuntimeError) as e:
            self._lost(e)

    @Slot(int)
    def set_master(self, value):
        def go():
            self.client.set_output(self.client.output()["playing"], protocol.OUT_VOLUME, value)
            self._tell_master()
        if self.client is not None:
            self._run(go)

    @Slot(object)
    def set_drums(self, change):
        """`change`: the arguments of Client.set_drums; {} only asks. Then the window is told what the pedal has."""
        if self.client is None:
            return
        try:
            if change:
                self.client.set_drums(**change)
            self.drumsLoaded.emit(self.client.drums())
        except protocol.PedalError:
            self.drumsLoaded.emit(None)
        except (TimeoutError, OSError, RuntimeError) as e:
            self._lost(e)

    @Slot()
    def load_diagnostics(self):
        """How busy the pedal really is. Quiet on purpose: an older firmware just does not know the question."""
        if self.client is None:
            return
        try:
            self.diagnosticsLoaded.emit(self.client.diagnostics(reset_peaks=True))      # peak = the busiest block since the last question
        except protocol.PedalError:
            self.diagnosticsLoaded.emit(None)
        except (TimeoutError, OSError, RuntimeError) as e:
            self._lost(e)

    @Slot()
    def load_captures(self):
        self._run(lambda: self.capturesLoaded.emit(self.client.captures()))

    @Slot(int, str, str)
    def add_capture(self, slot, path, name):
        """Convert a .nam file (slow, a few seconds) and store it in capture slot `slot` (0-9)."""
        from pathlib import Path
        from gp100mods.nam.convert import convert_nam
        self.captureStage.emit(tr("Converting the capture (a few seconds)..."), 0, 0)
        try:
            blob = convert_nam(Path(path).read_bytes(), name)
        except Exception as e:                                 # noqa: BLE001 - a damaged file can break anything in there
            self._cannot_convert(e, tr("It is not an A2 capture, or it is damaged."))
            return

        def go():
            self.captureStage.emit(tr("Sending to the pedal..."), 0, len(blob))
            self.client.capture_upload(slot, blob, lambda sent, total: self.captureStage.emit(tr("Sending to the pedal..."), sent, total))
            self.capturesLoaded.emit(self.client.captures())
        self.captureFinished.emit(self._run(go))

    def _cannot_convert(self, error, why):
        self.failed.emit(tr("Cannot read that file: {error}", error=error) if isinstance(error, OSError)
                         else str(error) if type(error) is ValueError                # the converters' own words
                         else tr("This file could not be converted. {why}", why=why))
        self.captureFinished.emit(False)

    @Slot(int)
    def delete_capture(self, slot):
        def go():
            self.client.capture_delete(slot)
            self.capturesLoaded.emit(self.client.captures())
        self.captureFinished.emit(self._run(go))

    @Slot(int, bytes)
    def write_fx(self, slot, blob):
        def go():
            self.fxStage.emit(tr("Sending to the pedal..."), 0, len(blob))
            try:
                self.client.fx_slot_replace(slot, blob, lambda sent, total: self.fxStage.emit(tr("Sending to the pedal..."), sent, total))
            except ValueError as e:
                self.failed.emit(str(e))
                return
            self.fxLoaded.emit(self.client.fx_recipes())
            self.fxWritten.emit(slot)
        self._run(go)
        self._send_patch()                  # its knobs may have moved

    @Slot(int)
    def delete_fx(self, slot):
        def go():
            self.client.fx_slot_delete(slot)
            self.fxLoaded.emit(self.client.fx_recipes())
            self.fxWritten.emit(slot)
        self._run(go)

    @Slot(int)
    def usage_fx(self, slot):
        self._run(lambda: self.fxUsage.emit(slot, self.client.fx_slot_usage(slot)))

    @Slot(object, str)
    def dump_memory(self, names, pedal):
        """Read the pedal's memory (pedal/memory_dump.py) over this connection. Read only."""
        from gp100mods.pedal import memory_dump
        self.cancel_dump = False
        result = []

        def go():
            try:
                result.append(memory_dump.dump(self.client.t, tuple(names), pedal,
                                               lambda text, f: self.dumpStage.emit(text, f), lambda: self.cancel_dump))
            except memory_dump.Cancelled:
                pass
            except ValueError as e:
                self.failed.emit(str(e))
        self._run(go)
        self.dumpDone.emit(result[0] if result else b"")

    @Slot()
    def load_fx(self):
        self._run(lambda: self.fxLoaded.emit(self.client.fx_recipes()))

    @Slot()
    def load_cabs(self):
        self._run(lambda: self.cabsLoaded.emit([i if i["name"] else None for i in self.client.cabs()]))

    @Slot(int, str, str)
    def add_cab(self, slot, path, name):
        """Convert an impulse-response .wav and store it in user cab slot `slot` (0-19). Uses the capture dialog's signals."""
        from pathlib import Path
        from gp100mods.cab.convert import convert_wav
        self.captureStage.emit(tr("Converting..."), 0, 0)
        try:
            record = convert_wav(Path(path).read_bytes(), name)
        except Exception as e:                                 # noqa: BLE001 - a damaged file can break anything in there
            self._cannot_convert(e, tr("It is not a WAV file, or it is damaged."))
            return

        def go():
            self.captureStage.emit(tr("Sending to the pedal..."), 0, 295)
            self.client.cab_upload(slot, record, lambda sent, total: self.captureStage.emit(tr("Sending to the pedal..."), sent, total))
            self.cabsLoaded.emit([i if i["name"] else None for i in self.client.cabs()])
        self.captureFinished.emit(self._run(go))

    @Slot(int)
    def delete_cab(self, slot):
        def go():
            self.client.cab_delete(slot)
            self.cabsLoaded.emit([i if i["name"] else None for i in self.client.cabs()])
        self.captureFinished.emit(self._run(go))

    @Slot(int, str)
    def rename_cab(self, slot, name):
        def go():
            self.client.cab_rename(slot, name)
            self.cabsLoaded.emit([i if i["name"] else None for i in self.client.cabs()])
        self.captureFinished.emit(self._run(go))

    @Slot(object)
    def set_dsp_limits(self, limits):
        self._run(lambda: self.client.set_dsp_limits(*limits))

    @Slot(object)
    def set_settings(self, values):
        """Change settings of the Global menu ({name in protocol.SETTINGS: value}, {} = only read), then tell what the pedal has."""
        if self.client is None:
            return
        refused, now = "", None
        try:
            try:
                for name, value in values.items():
                    self.client.set_setting(name, value)
            except protocol.PedalError as e:
                refused = tr("The pedal said: {error}.", error=e)
            now = self.client.settings()
        except protocol.PedalError:                            # an old firmware that cannot tell them
            pass
        except (TimeoutError, OSError, RuntimeError) as e:
            self._lost(e)
            return
        self.settingsLoaded.emit(now, refused)

    @Slot(int, object)
    def expression(self, number, values):
        """values: (heel, toe, pressed) to calibrate the expression pedal, None to only read it."""
        self._answer(self.pedalLoaded, number, lambda: values and self.client.calibrate(*values), lambda client: client.pedal())

    @Slot(int, object)
    def looper(self, number, button):
        """button: protocol.LOOP_PRESS, LOOP_STOP or LOOP_CLEAR, None to only read the Looper."""
        self._answer(self.looperLoaded, number, lambda: button is not None and self.client.looper_press(button), lambda client: client.looper())

    @Slot(list, list)
    def move_presets(self, moves, rows):
        """The page hears what was moved also when the pedal refused in the middle: the list must show the order there is."""
        done = []

        def go():
            self.client.move_presets(moves, done.append)
            self._position = self.client.status()["position"]        # the same preset under another number
        if self.client is not None and not self._run(go) and self._position is not None:
            for source, target in done:
                self._position = model.moved_position(self._position, source, target)
        for source, target in done if self._draft else ():
            self._draft.preset = model.moved_position(self._draft.preset, source, target)
        self.presetsMoved.emit(done, rows)

    @Slot()
    def factory_reset(self):
        if self._run(lambda: self.client.factory_reset()):
            self._drop()
            self.disconnected.emit(tr("The pedal erases its memory and restarts. Do not unplug it."))

    # -- the output settings: the window numbers its questions, so it can tell which answer is older than its last change
    def _answer(self, signal, number, change, read):
        state = None

        def go():
            nonlocal state
            change()
            state = read(self.client)
        self._run(go)
        signal.emit(state, number)

    def _output(self, number, change=lambda: None):
        self._answer(self.outputLoaded, number, change, lambda client: client.output())

    @Slot(int)
    def load_output(self, number):
        self._output(number)

    @Slot(int, int, object)
    def set_output(self, number, which, changes):
        """changes: list of (value number, value) for the set `which`."""
        self._output(number, lambda: [self.client.set_output(which, index, value) for index, value in changes])

    @Slot(int, int)
    def select_output(self, number, which):
        self._output(number, lambda: self.client.select_output(which))

    @Slot(int, object)
    def tuner(self, number, changes):
        """changes: list of (protocol.TUNER_..., value), empty to only read the tuner."""
        self._answer(self.tunerLoaded, number, lambda: [self.client.set_tuner(what, value) for what, value in changes],
                     lambda client: client.tuner())

    # -- the computer plays through the effects (protocol 15)
    def _guitar_back(self):
        """Before the connection ends. The pedal would do the first by itself, ten seconds later."""
        if self.client is None:
            return
        try:
            if self._computer_plays:
                self._input(False)
            give_back(self.client)
        except (protocol.PedalError, TimeoutError, OSError, RuntimeError):
            pass

    def _input(self, computer):
        self.client.set_input(computer)
        self._computer_plays = computer

    def _borrow(self) -> int:
        """A side of the USB recording that has the sound from before the effects; `give_back` ends it."""
        side = dry_side(self.client.settings())
        if side is None:
            app_settings().setValue(BORROWED, "usb_left")
            self.client.set_setting("usb_left", protocol.DRY)
            side = 0
            time.sleep(SETTLE_S)
        return side

    def _attempt(self, fn) -> str:
        """Run it; "" or what to tell the user."""
        if self.client is None:
            return tr("The pedal is not connected.")
        try:
            fn()
            return ""
        except Cancelled:
            return tr("Stopped.")
        except NoSound as e:
            return str(e)
        except protocol.PedalError as e:
            return tr("The pedal said: {error}.", error=e)
        except (TimeoutError, OSError, RuntimeError) as e:
            self._lost(e)
            return tr("Lost the connection to the pedal.")

    @Slot(bool)
    def borrow_side(self, on):
        if not on:
            self._attempt(lambda: give_back(self.client))
            return
        side = []
        error = self._attempt(lambda: side.append(self._borrow()))
        self.sideReady.emit(side[0] if side else None, error)

    @Slot(bool)
    def set_input(self, computer):
        if self.client is not None and (computer or self._computer_plays):
            self._run(lambda: self._input(computer))

    def _find_gain(self, through, sound, like=1.0) -> float:
        side = self._borrow()
        try:
            self._input(True)
            return through.find_gain(sound, side, like)
        finally:
            if give_back(self.client):
                time.sleep(SETTLE_S)

    @Slot(object, object)
    def find_gain(self, through, sound):
        """Leaves the pedal listening to the computer."""
        gain = []
        error = self._attempt(lambda: gain.append(self._find_gain(through, sound)))
        self.gainFound.emit(through, gain[0] if gain else None, error)

    @Slot(object, object, object)
    def measure_presets(self, slots, sound, through):
        """Play `sound` through each of these presets as it is saved and tell how loud it comes out. The pedal is left as it was."""
        self._as_saved = {}                                    # slot: its record and what it sounded like, for try_knobs

        def one(slot, hear):
            self.client.recall(slot)
            try:
                record = self.client.read_patch()
                patch = model.parse_record(record)
            except ValueError:                                 # also model.NotNative
                return None, tr("Not an OpenGP100 preset.")
            if not patch.level:
                return None, tr("Its Level is 0.")
            heard, note = hear(slot)
            if heard is None:
                return None, note
            self._as_saved[slot] = record, heard
            return (heard.loud, patch.level, heard.peak, patch), ""

        def each(slot, hear):
            try:
                self.presetMeasured.emit(slot, *one(slot, hear))
            except protocol.PedalError as e:
                self.presetMeasured.emit(slot, None, tr("The pedal said: {error}.", error=e))
        self.measuringEnded.emit(self._through_presets(slots, sound, through, each))

    @Slot(object, object, object)
    def try_knobs(self, wanted, sound, through):
        """wanted: {slot: dB}. Turn up volume knobs of these presets, listen, and tell which of them leave the sound as it is. Nothing is saved."""
        def each(slot, hear):
            before, found = self._as_saved.get(slot), []
            try:
                self.client.recall(slot)
                record = self.client.read_patch()
                if before is not None and record == before[0]:
                    def turned(raises):
                        self.client.recall(slot)
                        for k in raises:
                            self.client.set_param(k.block, k.index, k.value)
                        return hear(slot)[0]
                    found = loudness.explore(model.parse_record(record), before[1], wanted[slot], turned)
            except protocol.PedalError:                        # it does not take one of the values: then there is nothing to win here
                found = []
            self.knobsTried.emit(slot, found)
        self.tryingEnded.emit(self._through_presets(wanted, sound, through, each))

    def _through_presets(self, slots, sound, through, each) -> str:
        """each(slot, hear) for every preset, with the pedal set up for it. hear(slot) -> loudness.Heard of what is loaded, or None and the reason."""
        def go():
            client, start = self.client, self.client.status()["position"]
            settings, limits = client.settings(), client.diagnostics()
            sides = [i for i, n in enumerate(("usb_left", "usb_right")) if settings[n] == protocol.EFFECT]
            if not sides:
                raise NoSound(tr("The pedal sends the computer only the guitar without effects. Set one USB side to the effects on the Pedal page."))
            recorded = 10 ** (settings["usb_record_db"] / 20)
            normal, usb = limits.get("limit_standalone"), limits.get("limit_usb")
            try:
                gain = self._find_gain(through, sound, recorded)
                gain = min(gain, 1 / max(1e-6, float(abs(sound).max())))
                if normal and usb != normal:
                    client.set_dsp_limits(normal, normal)      # else a big preset loses effects while the computer plays
                for slot in slots:
                    each(slot, lambda slot: self._hear(slot, sound, gain, through, sides, recorded))
            finally:
                self._input(False)
                if normal and usb != normal:
                    client.set_dsp_limits(normal, usb)
                client.recall(start)
        error = self._attempt(go)
        self._send_patch()
        return error

    def _hear(self, slot, sound, gain, through, sides, recorded):
        self._input(True)                                      # for the next ten seconds
        if through.cancelled.wait(CHANGED_S):
            raise Cancelled
        heard = through.play(sound, gain)[:, sides]
        if self.client.status()["position"] != slot:
            return None, tr("The preset was switched on the pedal.")
        if self.client.diagnostics().get("usb_shed_ids"):
            return None, tr("Too big: the pedal switches effects off while the computer plays.")
        loud, character = riff.loudness(heard), riff.character(heard)
        if loud is None or character is None:
            return None, tr("No sound came out.")
        return loudness.Heard(loud, float(abs(heard).max()) / recorded, character), ""

    @Slot(object)
    def write_levels(self, changes):
        """changes: [(slot, name, level that was measured, new level, (loudness.Raise, ...))]. A preset that is another one by now is left alone."""
        done = []

        def go():
            start = self.client.status()["position"]
            try:
                for slot, name, before, level, knobs in changes:
                    self.client.recall(slot)
                    patch = model.parse_record(self.client.read_patch())
                    now = {(b.id, p.index): (b.effect, b.value(p)) for b in patch.blocks if b.effect for p in b.effect.params}
                    if (patch.name.strip(), patch.level) != (name.strip(), before) or any(now.get((k.block, k.index)) != (k.effect, k.before) for k in knobs):
                        raise protocol.PedalError(protocol.SLOT_CHANGED)
                    for k in knobs:
                        self.client.set_param(k.block, k.index, k.value)
                    self.client.set_fields(patch.name, level, patch.tempo)
                    self.client.save()
                    self.client.wait_saved()
                    done.append(slot)
                    self.presetWritten.emit(slot)
            finally:
                self.client.recall(start)
        error = self._attempt(go)
        self._send_patch()
        self.writingEnded.emit(len(done), error)

    @Slot()
    def load_tunings(self):
        self._run(lambda: self.tuningsLoaded.emit(self.client.tunings()))

    @Slot(int)
    def recall(self, position):
        if self._run(lambda: self.client.recall(position)):
            self._send_patch()

    NOT_ADDED = tr("The pedal switched to another preset. Nothing was added.")

    @Slot(int, int, int, int)
    def insert_block(self, preset, position, family, algorithm):
        result = None
        switched = False

        def insert():
            nonlocal result, switched
            switched = not self._change(preset, lambda: self.client.insert_block(position, family, algorithm))
            result = self._read_patch()

        self._run(insert)
        if switched and result:
            self.patchLoaded.emit(*result)
            self.failed.emit(self.NOT_ADDED)
            result = None
        self.insertFinished.emit(position, result)

    @Slot(int, object)
    def remove_blocks(self, preset, blocks):
        """Remove the effects with these ids."""
        gone = []

        def remove():
            chain = self.client.chain()
            if any(block not in chain for block in blocks):
                raise protocol.PedalError(3)
            for block in sorted(blocks, key=chain.index, reverse=True):       # from the end: a chain of 8 or fewer gets new ids
                self.client.remove_block(chain.index(block))
                gone.append(block)
        self._edit(remove, preset)
        if gone and self.client is not None:
            self.blocksRemoved.emit(gone)

    def _put_block(self, position, block, links) -> int:
        """Insert an effect with everything it had: `block` is a model.Block, `links` its expression pedal links. -> its new id"""
        self.client.insert_block(position, block.family, block.effect.index)
        new = self.client.chain()[position]
        try:
            for p in sorted(block.effect.params, key=lambda p: not block.synced_by(p)):     # a Sync switch changes others: first
                self.client.set_param(new, p.index, block.value(p))
            for link in links[:self.client.expression_links]:
                self.client.set_expression(new, link.parameter, link.heel, link.toe, self.client.expression_links - 1)     # a free one
            if block.footswitch and (block.footswitch != model.FS_TOE or links):       # the toe switch needs the link
                self.client.set_footswitch(new, block.footswitch)
            if block.midi_switch and self.client.midi_switches:
                self.client.set_midi_switch(new, block.midi_switch)
            if not block.enabled:
                self.client.set_enabled(new, False)
        except protocol.PedalError:
            self.client.remove_block(self._position_of(new))
            raise
        return new

    @Slot(int, object)
    def add_blocks(self, preset, items):
        """Paste, or put back what was removed: `items` = [(position, model.Block, its links)], first position first. All of them or,
        if the pedal refuses one, none."""
        result, places = None, []

        def add():
            nonlocal result
            places.clear()
            new, count = [], len(self.client.chain())
            try:
                for position, block, link in items:
                    places.append(min(position, count + len(new)))
                    new.append(self._put_block(places[-1], block, link))
            except protocol.PedalError:
                for position in reversed(places[:len(new)]):                  # by position: the ids may be new ones
                    self.client.remove_block(position)
                raise
            result = self._read_patch()

        self._edit(add, preset, self.NOT_ADDED)
        self.blocksAdded.emit(places, result)

    @Slot()
    def sync(self):
        self.synced.emit()

    @Slot(int, object, bool)
    def apply_patch(self, preset, patch, stored=False):
        """Make the preset that plays like `patch`, sending only what differs: the rest goes on sounding. None = as it is stored.
        `stored`: `patch` is what the slot holds. Loading it would silence the pedal and start every effect anew, which is heard as a
        click; it is only done when the changes alone do not lead there."""
        done, record = False, None

        def go():
            nonlocal done, record
            if patch is None:
                self.client.recall(preset)
            else:
                try:
                    before = model.parse_record(self.client.read_patch())
                except ValueError:                           # an empty slot, or a preset of Valeton's firmware
                    self.client.new_patch()
                    before = None
                try:
                    self._become(patch, before)
                    if stored:
                        record = self.client.read_patch()
                        if not self._plays(record, patch):
                            record = None
                            self.client.recall(preset)
                except protocol.PedalError:
                    if stored:
                        self.client.recall(preset)
                    else:
                        if before:
                            self._become(before)
                        raise
            done = True
        self._edit(go, preset, known=lambda: record)
        self.patchApplied.emit(done)

    def _plays(self, record, patch) -> bool:
        """The pedal's working copy, just read, is like `patch`."""
        now = model.parse_record(record)
        for block, want in zip(now.blocks, patch.blocks):    # the page may know effects that this thread does not
            if block.algorithm_id == want.algorithm_id:
                block.effect = want.effect
        return key(now) == key(patch)

    def _become(self, patch, now=None):
        """`now`: what the pedal has, if it was read a moment ago."""
        now = copy(now) if now else model.parse_record(self.client.read_patch())          # a copy: its ids are changed below
        left, same = list(now.blocks), {}                    # position in `patch` -> the block that is there already
        for alike in (lambda a, b: (a.id, a.algorithm_id) == (b.id, b.algorithm_id), lambda a, b: a.algorithm_id == b.algorithm_id):
            for i, want in enumerate(patch.blocks):
                found = next((b for b in left if alike(b, want)), None) if i not in same else None
                if found:
                    same[i] = found
                    left.remove(found)
        if any(want.effect is None for i, want in enumerate(patch.blocks) if i not in same):
            raise protocol.PedalError(8)                     # an effect this app does not know cannot be added again
        order = [b.id for b in now.blocks]
        same_chain = len(same) == len(patch.blocks) and not left and [same[i].id for i in range(len(same))] == order
        for block in left:                                   # first: it makes room for what comes
            self.client.remove_block(order.index(block.id))
            order.remove(block.id)
        if left:                                             # a chain that was longer than 8 and no longer is has new ids
            new = dict(zip(order, self.client.chain()))
            order = [new[b] for b in order]
            for block in same.values():
                block.id = new[block.id]
        for i, want in enumerate(patch.blocks):
            have = same.get(i)
            if have is None:
                self.client.insert_block(i, want.family, want.effect.index)
                order.insert(i, self.client.chain()[i])
            elif order[i] != have.id:
                self.client.move_block(order.index(have.id), i)
                order.remove(have.id)
                order.insert(i, have.id)
            if want.effect is None:
                continue
            fresh = set()                                    # what a Sync switch has just restarted
            for p in sorted(want.effect.params, key=lambda p: not want.synced_by(p)):
                if have is None or p.slot in fresh or abs(have.value(p) - want.value(p)) > 0.004:
                    self.client.set_param(order[i], p.index, want.value(p))
                    fresh |= {q.slot for q in want.synced_by(p)}
        self._become_switches(patch, order, now if same_chain else None)

    def _become_switches(self, patch, order, now=None):
        """The expression pedal, the footswitches, on and off, name, volume and tempo. `order`: the ids the blocks of `patch` have now.
        `now`: what was read before, if only knobs were turned since. They change nothing of all this; another chain does."""
        now = now or model.parse_record(self.client.read_patch())
        ids = {b.id: new for b, new in zip(patch.blocks, order)}
        wanted = {(ids[x.block_id], x.parameter): (x.heel, x.toe) for x in patch.links if x.block_id in ids}
        wanted = dict(list(wanted.items())[:self.client.expression_links])
        have = {(x.block_id, x.parameter): (x.heel, x.toe) for x in now.links}
        if wanted != have:
            if wanted.keys() != have.keys():
                self.client.clear_expression()
                have = {}
            numbers = list(have) or list(wanted)
            for knob in numbers:
                if wanted[knob] != have.get(knob):
                    self.client.set_expression(*knob, *wanted[knob], numbers.index(knob))
            now = model.parse_record(self.client.read_patch())
        for want, block in zip(patch.blocks, now.blocks):
            if want.footswitch != block.footswitch:
                self.client.set_footswitch(block.id, want.footswitch)
            if want.midi_switch != block.midi_switch and self.client.midi_switches:
                self.client.set_midi_switch(block.id, want.midi_switch)
            if want.enabled != block.enabled:
                self.client.set_enabled(block.id, want.enabled)
        if patch.pedal_volume != now.pedal_volume:
            self.client.set_pedal_volume(*patch.pedal_volume)
        if patch.volume_before != now.volume_before:
            self.client.set_volume_before(patch.volume_before)
        if (patch.name, patch.level, patch.tempo) != (now.name, now.level, now.tempo):
            self.client.set_fields(patch.name, min(patch.level, 100), min(max(patch.tempo, 40), 250))

    @Slot(int, object)
    def load_patch(self, preset, patch):
        """Play a preset from a file in this slot, without storing it. If the pedal refuses a part, the stored preset comes back."""
        done = False

        def load():
            nonlocal done
            self.client.new_patch()
            used = 0
            try:
                for position, block in enumerate(patch.blocks):
                    room = max(0, self.client.expression_links - used)
                    links = patch.links_of(block.id)[:room]
                    used += len(links)
                    self._put_block(position, block, links)
                self.client.set_pedal_volume(*patch.pedal_volume)
                self.client.set_volume_before(patch.volume_before)
                self.client.set_fields(patch.name, patch.level, patch.tempo)
            except protocol.PedalError:
                self.client.recall(preset)
                raise
            done = True

        self._edit(load, preset)
        if self.client is not None:
            self.patchOpened.emit(done)

    @Slot(int, int, int)
    def move_block(self, preset, block, target):
        self._edit(lambda: self.client.move_block(self._position_of(block), target), preset)

    @Slot(int)
    def new_patch(self, preset):
        self._edit(lambda: self.client.new_patch(), preset)

    @Slot(int, object, bool)
    def set_expression(self, preset, link, reread):
        """link: (block id, parameter index, heel, toe, number of the link), a number to remove that link or None to remove them all.
        reread=False while a knob is being dragged."""
        def change():
            self.client.clear_expression(link) if link is None or isinstance(link, int) else self.client.set_expression(*link)
        if reread:
            self._edit(change, preset)
            return

        def go():
            if not self._change(preset, change, ("expression", link if link is None or isinstance(link, int) else link[4:])):
                raise protocol.PedalError(protocol.SWITCHED)
        self._run(go)

    @Slot(int, object)
    def set_pedal_volume(self, preset, volume):
        self._edit(lambda: self.client.set_pedal_volume(*volume), preset)

    @Slot(int, bool)
    def set_volume_before(self, preset, on):
        self._edit(lambda: self.client.set_volume_before(on), preset)

    @Slot(int, bool)
    def set_pedal_on_knobs(self, preset, on):
        self._edit(lambda: self.client.set_pedal_on_knobs(on), preset)

    @Slot(int, str, int, int)
    def set_fields(self, preset, name, level, tempo):
        self._edit(lambda: self.client.set_fields(name, level, tempo), preset)
