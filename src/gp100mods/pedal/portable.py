"""The pedal's USB side for ALL platforms (Windows, macOS, Linux): finding the pedal, MIDI input/output (winmidi on Windows, python-rtmidi on macOS, the kernel's raw MIDI files on Linux), safe file writes.

The updater decides what it may send from the pedal's USB product ID and product name (for example, the message that makes
Valeton's firmware enter recovery means "factory reset" to OpenGP100). So both are read from the operating system's USB
device list, exactly as the Linux version does, and never guessed from MIDI port names, which a vendor driver may change.
"""
from __future__ import annotations

import ctypes
import errno
import os
import plistlib
import queue
import re
import select
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ..i18n import tr

VENDOR_ID = 0x84EF
PORT_PATTERN = re.compile(r"gp[- ]?100|valeton", re.I)
SECOND_PORT = re.compile(r"^MIDI(IN|OUT)\d", re.I)
PORT_WAIT_S = 8              # how long one part of the app waits for another to give the pedal's port back
SETTLE_S = 1.0               # how long a re-appeared pedal must stay before it is used (drivers need a moment)
MIN_WAIT_S = 40              # re-enumeration (new USB device, new driver) can take a while


@dataclass(frozen=True)
class UsbPedal:
    pid: str                 # "0021" or "0022"
    product: str             # USB product string, as reported by the pedal itself
    port: str                # physical USB port: the same in normal and recovery mode
    session: str             # changes every time the pedal re-connects


# ------------------------------------------------------------------------------------------------ Windows device list
class _Guid(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _Guid), ("pid", ctypes.c_uint32)]


def _key(guid: str, pid: int) -> _PropertyKey:
    return _PropertyKey(_Guid((ctypes.c_ubyte * 16)(*uuid.UUID(guid).bytes_le)), pid)


PRODUCT_KEY = ("540b947e-8b40-45bc-a8a2-6a0b894cbda2", 4)       # DEVPKEY_Device_BusReportedDeviceDesc
LOCATION_KEY = ("a45c254e-df1c-4efd-8020-67d146a850e0", 15)     # DEVPKEY_Device_LocationInfo
ARRIVAL_KEY = ("83da6326-97a6-4088-9453-a1923f573b29", 102)     # DEVPKEY_Device_LastArrivalDate
# The whole device only: its interfaces ("...&MI_03\...") report their own names.
WINDOWS_ID = re.compile(r"^USB\\VID_84EF&PID_(0021|0022)\\", re.I)


def windows_pedals(instance_ids, read_property) -> list:
    """read_property(instance_id, key) -> str or None."""
    found = []
    for instance_id in instance_ids:
        match = WINDOWS_ID.match(instance_id)
        if match:
            found.append(UsbPedal(match[1], (read_property(instance_id, PRODUCT_KEY) or "").strip(),
                                  read_property(instance_id, LOCATION_KEY) or "usb",
                                  read_property(instance_id, ARRIVAL_KEY) or instance_id))
    return found


def _windows_usb() -> list:
    cm = ctypes.WinDLL("cfgmgr32")
    flags = 0x1 | 0x100                                         # this enumerator ("USB"), present devices only
    size = ctypes.c_ulong()
    if cm.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), "USB", flags):
        raise OSError(tr("Windows could not list the USB devices"))
    ids = ctypes.create_unicode_buffer(size.value)
    if cm.CM_Get_Device_ID_ListW("USB", ids, size, flags):
        raise OSError(tr("Windows could not list the USB devices"))

    def read_property(instance_id, key):
        node = ctypes.c_uint32()
        if cm.CM_Locate_DevNodeW(ctypes.byref(node), ctypes.c_wchar_p(instance_id), 0):
            return None
        kind, length = ctypes.c_uint32(), ctypes.c_ulong(1024)
        data = (ctypes.c_ubyte * 1024)()
        if cm.CM_Get_DevNode_PropertyW(node, ctypes.byref(_key(*key)), ctypes.byref(kind), data, ctypes.byref(length), 0):
            return None
        raw = bytes(data[:length.value])
        if kind.value == 0x12:                                  # DEVPROP_TYPE_STRING
            return raw.decode("utf-16-le").split("\0", 1)[0]
        return raw.hex()

    return windows_pedals(ids[:].split("\0"), read_property)


# ------------------------------------------------------------------------------------------------ macOS device list
def mac_pedals(ioreg_plist: bytes) -> list:
    if not ioreg_plist.strip():
        return []
    found, pending = [], [plistlib.loads(ioreg_plist)]
    while pending:
        entry = pending.pop()
        if isinstance(entry, list):
            pending.extend(entry)
            continue
        pending.extend(entry.get("IORegistryEntryChildren", []))
        pid = entry.get("idProduct")
        if entry.get("idVendor") == VENDOR_ID and pid in (0x21, 0x22):
            product = entry.get("USB Product Name") or entry.get("kUSBProductString") or ""
            found.append(UsbPedal(f"{pid:04x}", product.strip(), f"{entry.get('locationID', 0):08x}",
                                  str(entry.get("sessionID") or entry.get("IORegistryEntryID"))))
    return found


def _mac_usb() -> list:
    result = subprocess.run(["/usr/sbin/ioreg", "-p", "IOUSB", "-l", "-a"], capture_output=True, timeout=10)
    if result.returncode:
        raise OSError(tr("macOS could not list the USB devices"))
    return mac_pedals(result.stdout)


SYSFS_USB = Path("/sys/bus/usb/devices")


def linux_pedals(root: Path | None = None) -> list:
    """The pedal as the kernel lists it (product string, id and bus position come from sysfs, never from MIDI port names)."""
    root = root or SYSFS_USB
    found = []
    for entry in sorted(root.glob("*")):
        try:
            vendor, pid, number = ((entry / key).read_text().strip() for key in ("idVendor", "idProduct", "devnum"))
        except OSError:
            continue                                    # interfaces ("1-2:1.0") and root hubs have no such files
        try:
            ids = int(vendor, 16), int(pid, 16)
        except ValueError:
            continue                                    # still enumerating: the files exist but are empty
        if ids[0] == VENDOR_ID and ids[1] in (0x21, 0x22):
            try:
                product = (entry / "product").read_text().strip()
            except OSError:
                product = ""
            found.append(UsbPedal(f"{int(pid, 16):04x}", product, entry.name, number))
    return found


SYSFS_SOUND = Path("/sys/class/sound")
DEV_SND = Path("/dev/snd")


def linux_midi_paths(sound: Path | None = None, dev: Path | None = None, usb_root: Path | None = None) -> dict:
    """{USB device name (e.g. "2-1"): its raw MIDI device file} from the kernel's sound devices."""
    sound, dev, usb_root = sound or SYSFS_SOUND, dev or DEV_SND, usb_root or SYSFS_USB
    found = {}
    for card in sorted(sound.glob("midiC*D*")):
        for parent in card.resolve().parents:
            if (parent / "idVendor").is_file():
                found.setdefault(parent.name, dev / card.name)
                break
            if parent == usb_root.resolve():
                break
    return found


def who_has_open(path: Path) -> list:
    """Names of the processes that have this device file open (Linux; other users' processes need root and are not listed)."""
    names, target = [], str(path)
    me = os.getpid()
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if not any(os.readlink(fd) == target for fd in proc.glob("fd/*")):
                continue
            name = (proc / "comm").read_text().strip()
        except OSError:
            continue
        names.append(tr("this app itself") if int(proc.name) == me else tr("{program} (process {number})", program=name, number=proc.name))
    return names


def usb_pedals() -> list:
    if sys.platform == "win32":
        return _windows_usb()
    return _mac_usb() if sys.platform == "darwin" else linux_pedals()


# ------------------------------------------------------------------------------------------------ MIDI ports
def pick_port(names, product: str):
    """The one port that belongs to the pedal, or None if there is none or it is ambiguous."""
    matches = [n for n in names if product and product.lower() in n.lower()]
    matches = matches or [n for n in names if PORT_PATTERN.search(n)]
    if len(matches) > 1:
        matches = [n for n in matches if not SECOND_PORT.match(n)]
    return matches[0] if len(matches) == 1 else None


class _System:
    """The USB list, the MIDI library and Linux's device files; tests replace them."""

    def __init__(self, usb=usb_pedals, rtmidi=None, raw_midi=None):
        """raw_midi: None = MIDI through python-rtmidi; a function = the kernel's raw MIDI device files (Linux; works in WSL too,
        which has no ALSA sequencer)."""
        self.usb = usb
        self.raw_midi = raw_midi
        self._rtmidi = rtmidi
        self._probes = None
        self.lock = threading.Lock()

    @property
    def rtmidi(self):
        if self._rtmidi is None:
            if sys.platform == "win32":
                from . import winmidi as rtmidi          # python-rtmidi freezes the app when the pedal takes no data
            else:
                import rtmidi
            self._rtmidi = rtmidi
        return self._rtmidi

    def port_names(self) -> tuple:
        with self.lock:
            if self._probes is None:      # kept alive: macOS only reports new ports to a program that already uses MIDI
                self._probes = self.rtmidi.MidiIn(), self.rtmidi.MidiOut()
            return tuple(p.get_ports() for p in self._probes)


_port_lock = threading.Lock()
_holder = None                     # the thread that keeps the port over several Midi sessions (hold_port)
PORT_IN_USE = tr("Another part of this app is still using the pedal (for example the Effects page). Switch to another page for a moment, "
                 "then try again.")


@contextmanager
def hold_port():
    """Keep the pedal for this thread until the end of the block. The updater opens and closes the port several times in one
    operation; without this another part of the app could take the port in between and stop it half way."""
    global _holder
    if not _port_lock.acquire(timeout=PORT_WAIT_S):
        raise OSError(errno.EBUSY, PORT_IN_USE)
    _holder = threading.get_ident()
    try:
        yield
    finally:
        _holder = None
        _port_lock.release()


_system = _System(raw_midi=linux_midi_paths if sys.platform.startswith("linux") else None)


def pedals_without_midi() -> list:
    """Pedals visible on USB (for a helpful message when no MIDI port can be matched)."""
    return _system.usb()


def install(updater, system: _System | None = None):
    """Replace the platform-specific names in the updater module."""
    global _system
    if system is not None:
        _system = system

    def discover(port=None):
        pedals = _system.usb()
        use_raw = _system.raw_midi is not None
        raw = _system.raw_midi() if pedals and use_raw else {}
        inputs, outputs = _system.port_names() if pedals and not use_raw else ([], [])
        devices = []
        for pedal in pedals:
            if port is not None and port != pedal.port:
                continue
            midi = None
            if use_raw:                   # Linux: the kernel says which device file belongs to which USB device
                midi = raw.get(pedal.port)
                if midi is None:
                    continue
            elif len(pedals) == 1:        # MIDI ports cannot be told apart between two pedals
                pair = pick_port(inputs, pedal.product), pick_port(outputs, pedal.product)
                if None in pair:
                    continue              # a pedal without its MIDI port is not ready yet
                midi = pair
            devices.append(updater.Device(pedal.port, pedal.session, midi, pedal.pid, pedal.product))
        return devices

    def wait_for_device(previous, pid, product=None, timeout=25, settle=0):
        end = time.monotonic() + max(timeout, MIN_WAIT_S)
        settle = max(settle, SETTLE_S)
        seen = None
        while time.monotonic() < end:
            found = updater.discover()
            same_port = [d for d in found if d.port == previous.port]
            # normally it comes back on the same USB port; in a virtual machine the pedal is attached again under a new port,
            # so a single pedal anywhere counts too (the app refuses to work with two)
            for device in same_port or (found if len(found) == 1 else []):
                if (device.pid == pid and device.number != previous.number
                        and (product is None or device.product == product) and device.midi is not None
                        and (not isinstance(device.midi, Path) or os.access(device.midi, os.R_OK | os.W_OK))):
                    now = time.monotonic()
                    if device != seen:
                        seen, since = device, now
                    if now - since >= settle:
                        return device
                    break
            else:
                seen = None
            time.sleep(0.2)
        mode = tr("recovery mode") if pid == "0022" else tr("normal mode")
        try:
            visible = [d for d in _system.usb() if d.pid == pid]
        except Exception:                                      # noqa: BLE001 - only used to choose the message
            visible = []
        if visible:
            raise TimeoutError(
                tr("The pedal is on USB in {mode} ({pid}), but its MIDI port could not be opened. Close the GP-100 app and other "
                   "MIDI software, make sure the pedal is not shared with WSL/usbipd (`usbipd list`: it must say Not shared), "
                   "then unplug and replug the pedal and try again.", mode=mode, pid=pid))
        raise TimeoutError(tr("The pedal did not come back on USB ({pid}). Check the cable, then replug the pedal and try again.",
                              pid=pid))

    class Midi:
        """The same interface as the updater's Linux class. One program can hold the pedal's port only once, so inside this
        app a lock makes the Editor, the Update tab's checks and the updater take turns instead of failing with "busy"."""

        def __init__(self, device):
            self.device = device
            self.frame = bytearray()
            self.messages = deque()
            self.chunks = queue.Queue()
            self.on_data = None                            # called from the port's own thread whenever something came
            self.ports = []

        def __enter__(self):
            if self.device.midi is None:
                raise OSError(errno.ENODEV, tr("The pedal's MIDI port is not available"))
            if _holder != threading.get_ident():           # this thread may already have it for a whole operation
                if not _port_lock.acquire(timeout=PORT_WAIT_S):
                    raise OSError(errno.EBUSY, PORT_IN_USE)
                self.locked = True
            try:
                if isinstance(self.device.midi, Path):
                    self._open_raw(self.device.midi)
                else:
                    self._open_rtmidi(self.device.midi)
            except PermissionError as error:
                self.__exit__()
                raise OSError(errno.EACCES, tr("Linux does not let this user use the pedal's MIDI port. Add yourself to the "
                                               "'audio' group (sudo usermod -aG audio $USER), then log out and in again.")) from error
            except Exception as error:                     # noqa: BLE001 - the library raises its own types
                self.__exit__()
                raise OSError(errno.EBUSY, tr("Could not open the pedal's MIDI port. Close the GP-100 app and other MIDI "
                                              "software, then try again. ({error})", error=error)) from error
            return self

        def _open_rtmidi(self, names):
            source, target = _system.rtmidi.MidiIn(), _system.rtmidi.MidiOut()
            self.ports = [source, target]
            source.ignore_types(sysex=False, timing=True, active_sense=True)
            source.set_callback(lambda event, _=None: self._got(bytes(event[0])))
            source.open_port(source.get_ports().index(names[0]))
            target.open_port(target.get_ports().index(names[1]))
            self.output = target.send_message

        def _open_raw(self, path):
            for attempt in range(6):                       # a quick check by another thread may hold it for a moment
                try:
                    self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
                    break
                except OSError as error:
                    if error.errno != errno.EBUSY or attempt == 5:
                        if error.errno == errno.EBUSY:
                            holders = who_has_open(path)
                            raise OSError(errno.EBUSY, tr("{path} is already open in {programs}", path=path, programs=", ".join(holders))
                                          if holders else tr("{path} is already open in another program (run `sudo fuser -v {path}` "
                                                             "to see which)", path=path)) from error
                        raise
                    time.sleep(0.25)
            self.stop = threading.Event()
            self.output = lambda data: self._write_raw(data)
            threading.Thread(target=self._read_raw, daemon=True).start()

        def _got(self, data):
            self.chunks.put(data)
            told = self.on_data
            if told is not None:
                told()

        def _write_raw(self, data):
            view = memoryview(data)
            end = time.monotonic() + 5
            while view:
                try:
                    view = view[os.write(self.fd, view):]
                except BlockingIOError:
                    if time.monotonic() > end:
                        raise
                    time.sleep(0.002)

        def _read_raw(self):
            fd = self.fd
            while not self.stop.is_set():
                try:
                    ready, _, _ = select.select([fd], [], [], 0.1)
                    if ready:
                        data = os.read(fd, 1024)
                        if data:
                            self._got(data)
                except (OSError, ValueError):             # the pedal went away or the port was closed
                    return

        def __exit__(self, *_):
            try:
                self._close()
            finally:
                if getattr(self, "locked", False):
                    self.locked = False
                    _port_lock.release()

        def _close(self):
            self.on_data = None
            stop = getattr(self, "stop", None)
            if stop is not None:
                stop.set()
            fd, self.fd = getattr(self, "fd", None), None
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            for port in self.ports:
                try:
                    port.close_port()
                    port.delete()
                except Exception:                          # noqa: BLE001 - the device may already be gone
                    pass
            self.ports = []

        def _check_connected(self):
            if not any(p.port == self.device.port and p.session == self.device.number for p in _system.usb()):
                raise OSError(errno.ENODEV, tr("Pedal disconnected"))

        def send(self, message, timeout=5):
            try:
                self.output(bytes(message))
            except Exception as error:                     # noqa: BLE001
                self._check_connected()
                raise OSError(errno.EIO, tr("USB MIDI write failed ({error})", error=error)) from error

        def take(self) -> list:
            """Every message that is there already, without waiting for one."""
            while True:
                try:
                    self._frame(self.chunks.get_nowait())
                except queue.Empty:
                    break
            messages = list(self.messages)
            self.messages.clear()
            return messages

        def _frame(self, data):
            for byte in data:                              # the updater's framing: long messages may arrive in pieces
                if byte == 0xf0:
                    self.frame[:] = b"\xf0"
                elif byte == 0xf7 and self.frame:
                    self.messages.append(bytes(self.frame) + updater.END)
                    self.frame.clear()
                elif byte < 0x80 and self.frame and len(self.frame) < 1024:
                    self.frame.append(byte)
                elif byte < 0xf8:
                    self.frame.clear()

        def receive(self, matches, timeout):
            end = time.monotonic() + timeout
            while True:
                while self.messages:
                    message = self.messages.popleft()
                    if matches(message):
                        return message
                remaining = end - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    data = self.chunks.get(timeout=remaining)
                except queue.Empty:
                    break
                self._frame(data)
            self._check_connected()                        # a silent port may mean the pedal re-connected
            raise TimeoutError(tr("Pedal did not reply"))

        def exchange(self, request, matches, timeout=3):
            self.send(request)
            return self.receive(matches, timeout)

    def write_private_file(path: Path, *parts):
        """Windows cannot replace an open file or sync a folder, so: write, sync, close, then rename into place."""
        handle, name = tempfile.mkstemp(dir=path.parent)
        temporary = Path(name)
        try:
            with os.fdopen(handle, "wb") as scratch:
                for part in parts:
                    scratch.write(part)
                scratch.flush()
                os.fsync(scratch.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    updater.discover = discover
    updater.wait_for_device = wait_for_device
    updater.Midi = Midi
    if sys.platform in ("win32", "darwin"):          # Linux keeps the updater's own (it also syncs the folder)
        updater.write_private_file = write_private_file
    return updater
