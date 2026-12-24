"""The Editor's connection to the pedal. Lives in its own thread so the window never waits for USB.

Every slot runs in that thread; results come back as signals. `connector()` -> (Client, close) so tests can use a fake pedal."""
from __future__ import annotations

import errno
import os
import time

from PySide6.QtCore import QObject, Signal, Slot

from gp100mods.editor import model, protocol
from gp100mods.i18n import tr


PRESET_CHECK_S = 0.25
NO_PEDAL = tr("No pedal found. Connect the powered GP-100 by USB.")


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
    saved = Signal()
    savedAs = Signal(int, str)
    presetDeleted = Signal(int, str)      # slot, the name it had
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
    outputLoaded = Signal(object, int)    # Client.output() after a question or a change with this number; None = it did not work
    tunerLoaded = Signal(object, int)     # Client.tuner() after a question or a change with this number; None = it did not work
    tuningsLoaded = Signal(object)        # Client.tunings()
    settingsLoaded = Signal(object, str)  # Client.settings() after a question or a change (None = it did not work), and what the pedal refused
    failed = Signal(str)

    def __init__(self, connector=real_connector):
        super().__init__()
        self._position = None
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
        self.client = self._close = None
        self._position = None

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

    def _read_patch(self):
        record, status = self.client.read_patch(), self.client.status()
        # READ_NAMES returns the live edit for the active slot. Only after leaving
        # can we distinguish its saved name from a discarded edit or an empty slot.
        if self._position is not None and self._position != status["position"]:
            self.slotNameLoaded.emit(self._position, self.client.names(self._position, 1)[0])
        self._position = status["position"]
        return record, status

    def _send_patch(self):
        return self._run(lambda: self.patchLoaded.emit(*self._read_patch()))

    SWITCHED = tr("The pedal switched to another preset. Nothing was changed.")

    def _edit(self, fn, preset=None, switched=SWITCHED) -> bool:
        """Make one change to the patch, then send the window what the pedal has now, also after a refusal: it may already show the
        change. `preset`: the change was meant for this preset, and the pedal may have switched since (a footswitch)."""
        if self.client is None:
            return False
        problem = ""
        try:
            if preset is not None and self.client.status()["position"] != preset:
                problem = switched
            else:
                fn()
        except protocol.PedalError as e:
            problem = tr("The pedal said: {error}.", error=e)
        except (TimeoutError, OSError, RuntimeError) as e:
            self._lost(e)
            return False
        read = self._send_patch()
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
        try:
            from .dry_guitar import give_back
            give_back(self.client)
            hello["settings"] = self.client.settings()          # which sides are recorded dry: ComputerSound wants to know
        except Exception:                                      # noqa: BLE001 - old firmware; nothing else needs it
            pass
        self.connected.emit(hello)
        self.refresh()

    @Slot()
    def stop(self):
        """The last command: ends the thread once everything asked for before it is done."""
        self._drop()
        self.thread().quit()

    @Slot()
    def disconnect_pedal(self):
        was = self.client is not None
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
            try:
                if time.monotonic() - self._preset_checked > PRESET_CHECK_S:      # not with every step of a knob being turned
                    if self.client.status()["position"] != preset:
                        problem = self.SWITCHED
                    else:
                        self._preset_checked = time.monotonic()
                if problem == self.SWITCHED:
                    self.refused.emit(block, index)
                    continue
                self.applied.emit(block, index, self.client.set_param(block, index, value))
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

    @Slot(int, int, int, int)
    def replace_block(self, preset, block, family, algorithm):
        self._edit(lambda: self.client.replace_block(self._position_of(block), family, algorithm), preset)

    @Slot()
    def save(self):
        if self._run(self.client.save):
            time.sleep(0.4)                    # the pedal writes its flash after answering
            if self._send_patch():
                self.saved.emit()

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
            self.namesLoaded.emit(self.client.names())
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
        if self._edit(go, back):
            self.presetDeleted.emit(slot, expected)

    @Slot()
    def poll_state(self):
        """Ask for the patch again so the Editor follows footswitch presses on the pedal. Quiet: a failed poll is not an error."""
        if self.client is None:
            return
        try:
            self.stateLoaded.emit(*self._read_patch())
        except protocol.PedalError:
            pass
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
            self.fxStage.emit("Sending to the pedal...", 0, len(blob))
            self.client.fx_slot_write(slot, blob, lambda sent, total: self.fxStage.emit("Sending to the pedal...", sent, total))
            self.fxLoaded.emit(self.client.fx_recipes())
            self.fxWritten.emit(slot)
        self._run(go)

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
            switched = self.client.status()["position"] != preset
            if not switched:
                self.client.insert_block(position, family, algorithm)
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

    def _put_block(self, position, block, link) -> int:
        """Insert an effect with everything it had: `block` is a model.Block, `link` its expression pedal link or None. -> its new id"""
        self.client.insert_block(position, block.family, block.effect.index)
        new = self.client.chain()[position]
        try:
            for p in sorted(block.effect.params, key=lambda p: not block.synced_by(p)):     # a Sync switch changes others: first
                self.client.set_param(new, p.index, block.value(p))
            if link is not None:
                self.client.set_expression(new, link.parameter, link.heel, link.toe)
            if block.footswitch and (block.footswitch != model.FS_TOE or link is not None):       # the toe switch needs the link
                self.client.set_footswitch(new, block.footswitch)
            if not block.enabled:
                self.client.set_enabled(new, False)
        except protocol.PedalError:
            self.client.remove_block(self._position_of(new))
            raise
        return new

    @Slot(int, object)
    def add_blocks(self, preset, items):
        """Paste, or put back what was removed: `items` = [(position, model.Block, link or None)], first position first. All of them or,
        if the pedal refuses one, none."""
        result, places = None, []

        def add():
            nonlocal result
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

    @Slot(int, object)
    def apply_patch(self, preset, patch):
        """Make the preset that plays like `patch`, sending only what differs: the rest goes on sounding. None = as it is stored."""
        done = False

        def go():
            nonlocal done
            if patch is None:
                self.client.recall(preset)
            else:
                try:
                    before = model.parse_record(self.client.read_patch())
                except ValueError:                           # an empty slot, or a preset of Valeton's firmware
                    self.client.new_patch()
                    before = None
                try:
                    self._become(patch)
                except protocol.PedalError:
                    if before:
                        self._become(before)
                    raise
            done = True
        self._edit(go, preset)
        self.patchApplied.emit(done)

    def _become(self, patch):
        now = model.parse_record(self.client.read_patch())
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
        self._become_switches(patch, order)

    def _become_switches(self, patch, order):
        """The expression pedal, the footswitches, on and off, name, volume and tempo. `order`: the ids the blocks of `patch` have now."""
        now = model.parse_record(self.client.read_patch())
        link = patch.expression
        ids = {b.id: new for b, new in zip(patch.blocks, order)}
        wanted = (ids[link.block_id], link.parameter, link.heel, link.toe) if link and link.block_id in ids else None
        have = now.expression and (now.expression.block_id, now.expression.parameter, now.expression.heel, now.expression.toe)
        if wanted != have:
            self.client.set_expression(*wanted) if wanted else self.client.clear_expression()
            now = model.parse_record(self.client.read_patch())
        for want, block in zip(patch.blocks, now.blocks):
            if want.footswitch != block.footswitch:
                self.client.set_footswitch(block.id, want.footswitch)
            if want.enabled != block.enabled:
                self.client.set_enabled(block.id, want.enabled)
        if (patch.name, patch.level, patch.tempo) != (now.name, now.level, now.tempo):
            self.client.set_fields(patch.name, min(patch.level, 100), min(max(patch.tempo, 40), 250))

    @Slot(int, object)
    def load_patch(self, preset, patch):
        """Play a preset from a file in this slot, without storing it. If the pedal refuses a part, the stored preset comes back."""
        done = False

        def load():
            nonlocal done
            self.client.new_patch()
            try:
                for position, block in enumerate(patch.blocks):
                    link = patch.expression if patch.expression and patch.expression.block_id == block.id else None
                    self._put_block(position, block, link)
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
        """link: (block id, parameter index, heel, toe) or None to clear. reread=False while a knob is being dragged."""
        def change():
            self.client.clear_expression() if link is None else self.client.set_expression(*link)
        if reread:
            self._edit(change, preset)
        else:
            self._run(change)

    @Slot(int, str, int, int)
    def set_fields(self, preset, name, level, tempo):
        self._edit(lambda: self.client.set_fields(name, level, tempo), preset)
