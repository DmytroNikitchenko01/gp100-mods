"""The Editor's connection to the pedal. Lives in its own thread so the window never waits for USB.

Every slot runs in that thread; results come back as signals. `connector()` -> (Client, close) so tests can use a fake pedal."""
from __future__ import annotations

import errno
import os
import time

from PySide6.QtCore import QObject, Signal, Slot

from gp100mods.editor import protocol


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
            raise NotReady("A GP-100 is plugged in, but its MIDI port is not available yet (or another program, such as the "
                           "GP-100 app, is using it). Close other MIDI software.")
        raise NotReady("No pedal found. Connect the powered GP-100 by USB.")
    if len(devices) > 1:
        raise Unavailable("More than one GP-100 is connected. Leave only one plugged in.")
    d = devices[0]
    if d.is_recovery:
        raise Unavailable("The pedal is in recovery mode. Restart it, or install firmware on the Update pedal tab.")
    if d.is_stock or not d.is_opengp100:
        raise Unavailable("The pedal runs Valeton's firmware. Live editing needs OpenGP100 (Update pedal tab).")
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
    namesLoaded = Signal(object)          # list of 99 names
    slotNameLoaded = Signal(int, str)
    applied = Signal(int, int, float)     # block id, parameter index, value the pedal applied
    saved = Signal()
    savedAs = Signal(int, str)
    capturesLoaded = Signal(object)       # list of 10: {"name", "length", "crc"} or None for an empty slot
    captureStage = Signal(str, int, int)  # what is going on ("Converting", "Sending", ...), sent bytes, total (0 = unknown)
    fxLoaded = Signal(object)             # {slot: recipe dict | {"name"} | None} for the 16 user effect slots (protocol 10)
    fxStage = Signal(str, int, int)       # sending a user effect: text, bytes sent, total
    fxWritten = Signal(int)               # slot stored (the slots were re-read: fxLoaded follows)
    fxUsage = Signal(int, object)         # slot, positions of the presets that use it
    cabsLoaded = Signal(object)           # list of 20: {"name", ...} or None for an empty user cab slot
    captureFinished = Signal()            # an add / delete ended (the slots were re-read, or `failed` said why)
    stateLoaded = Signal(bytes, object)   # a poll: the pedal's current record and status (footswitches change it by themselves)
    diagnosticsLoaded = Signal(object)    # the pedal's own load numbers (dict), or None if this firmware cannot tell
    dumpStage = Signal(str, float)        # memory dump: what is read, 0..1
    dumpDone = Signal(bytes)              # memory dump: the .zip (empty = cancelled or failed; `failed` says why)
    failed = Signal(str)

    def __init__(self, connector=real_connector):
        super().__init__()
        self._position = None
        self.connector, self.client, self._close = connector, None, None
        self.cancel_dump = False               # set from the window's thread; read between memory reads

    # -- helpers
    def _lost(self, error):
        self._drop()
        self.disconnected.emit(f"Lost the connection to the pedal ({error or 'no answer'}). Reconnect it and press Connect.")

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
            self.failed.emit(f"The pedal said: {e}.")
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
            self.searching.emit(f"Could not open the pedal's MIDI port yet: {e}"); return
        hello = None
        for _ in range(3):                                     # a pedal that just started may miss the first questions
            try:
                hello = self.client.hello()
                break
            except (TimeoutError, OSError):
                continue
            except protocol.PedalError as e:
                self._drop(); self.unavailable.emit(f"The pedal said: {e}."); return
        if hello is None:
            self._drop()
            self.searching.emit("The pedal does not answer yet. If this stays, it needs OpenGP100 0.3.4 or newer "
                                "(Update pedal tab).")
            return
        if hello["protocol"] > protocol.PROTOCOL_VERSION:
            self._drop(); self.unavailable.emit("This pedal's editing protocol is newer than this app. Update the app."); return
        if os.environ.get("GP100_EDITOR_DEBUG"):
            print(f"[editor] connected in {time.monotonic() - t0:.2f} s, protocol {hello['protocol']}", flush=True)
        self.connected.emit(hello)
        self.refresh()

    @Slot()
    def disconnect_pedal(self):
        was = self.client is not None
        self._drop()
        if was:
            self.disconnected.emit("")

    @Slot()
    def refresh(self):
        if self._send_patch():
            self._run(lambda: self.namesLoaded.emit(self.client.names(0, 99)))

    @Slot(object)
    def set_params(self, changes):
        """changes: list of (block id, parameter index, value), already merged by the window."""
        for block, index, value in changes:
            if not self._run(lambda: self.applied.emit(block, index, self.client.set_param(block, index, value))):
                return

    @Slot(int, bool)
    def set_enabled(self, block, on):
        if self._run(lambda: self.client.set_enabled(block, on)):
            self._send_patch()

    @Slot(int, int)
    def set_footswitch(self, block, value):
        if self._run(lambda: self.client.set_footswitch(block, value)):
            self._send_patch()

    @Slot(int, int, int)
    def replace_block(self, position, family, algorithm):
        if self._run(lambda: self.client.replace_block(position, family, algorithm)):
            self._send_patch()

    @Slot()
    def save(self):
        if self._run(self.client.save):
            time.sleep(0.4)                    # the pedal writes its flash after answering
            self._send_patch()
            self.saved.emit()

    @Slot(int, int, str, str)
    def save_as(self, source, slot, name, expected):
        """Only write the copy if the dialog still describes the pedal."""
        def go():
            if self.client.status()["position"] != source:
                self.failed.emit("The active preset changed. Open Save as again.")
                return
            actual = self.client.names(slot, 1)[0]
            if actual != expected:
                self.slotNameLoaded.emit(slot, actual)
                self.failed.emit(f"Slot {slot + 1:02d} changed. Nothing was written. Open Save as again.")
                return
            self.client.save_as(slot, name)
            time.sleep(0.4)                    # the pedal writes its flash after answering
            self.namesLoaded.emit(self.client.names(0, 99))
            self.savedAs.emit(slot, name)
        self._run(go)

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
        self.captureStage.emit("Converting the capture (a few seconds)...", 0, 0)
        try:
            blob = convert_nam(Path(path).read_bytes(), name)
        except OSError as e:
            self.failed.emit(f"Cannot read that file: {e}")
            self.captureFinished.emit()
            return
        except ValueError as e:
            self.failed.emit(str(e))
            self.captureFinished.emit()
            return
        def go():
            self.captureStage.emit("Sending to the pedal...", 0, len(blob))
            self.client.capture_upload(slot, blob, lambda sent, total: self.captureStage.emit("Sending to the pedal...", sent, total))
            self.capturesLoaded.emit(self.client.captures())
        self._run(go)
        self.captureFinished.emit()

    @Slot(int)
    def delete_capture(self, slot):
        def go():
            self.client.capture_delete(slot)
            self.capturesLoaded.emit(self.client.captures())
        self._run(go)
        self.captureFinished.emit()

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
        self.captureStage.emit("Converting...", 0, 0)
        try:
            record = convert_wav(Path(path).read_bytes(), name)
        except OSError as e:
            self.failed.emit(f"Cannot read that file: {e}")
            self.captureFinished.emit()
            return
        except ValueError as e:
            self.failed.emit(str(e))
            self.captureFinished.emit()
            return
        def go():
            self.captureStage.emit("Sending to the pedal...", 0, 295)
            self.client.cab_upload(slot, record, lambda sent, total: self.captureStage.emit("Sending to the pedal...", sent, total))
            self.cabsLoaded.emit([i if i["name"] else None for i in self.client.cabs()])
        self._run(go)
        self.captureFinished.emit()

    @Slot(int, str)
    def rename_cab(self, slot, name):
        def go():
            self.client.cab_rename(slot, name)
            self.cabsLoaded.emit([i if i["name"] else None for i in self.client.cabs()])
        self._run(go)
        self.captureFinished.emit()

    @Slot(object)
    def set_dsp_limits(self, limits):
        self._run(lambda: self.client.set_dsp_limits(*limits))

    @Slot(int)
    def recall(self, position):
        if self._run(lambda: self.client.recall(position)):
            self._send_patch()

    @Slot(int, int, int)
    def insert_block(self, position, family, algorithm):
        result = None

        def insert():
            nonlocal result
            self.client.insert_block(position, family, algorithm)
            result = self._read_patch()

        self._run(insert)
        self.insertFinished.emit(position, result)

    @Slot(int)
    def remove_block(self, position):
        if self._run(lambda: self.client.remove_block(position)):
            self._send_patch()

    @Slot(int, int)
    def move_block(self, source, target):
        if self._run(lambda: self.client.move_block(source, target)):
            self._send_patch()

    @Slot()
    def new_patch(self):
        if self._run(self.client.new_patch):
            self._send_patch()

    @Slot(object, bool)
    def set_expression(self, link, reread):
        """link: (block id, parameter index, heel, toe) or None to clear. reread=False while a knob is being dragged."""
        if self._run(lambda: self.client.clear_expression() if link is None else self.client.set_expression(*link)) and reread:
            self._send_patch()

    @Slot(str, int, int)
    def set_fields(self, name, level, tempo):
        if self._run(lambda: self.client.set_fields(name, level, tempo)):
            self._send_patch()
