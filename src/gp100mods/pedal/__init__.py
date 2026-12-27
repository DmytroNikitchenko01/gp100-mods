"""Talk to a pedal over USB with the updater that comes with OpenGP100.

The updater is firmware/opengp100/sources/tools/stock_usb_update.py by Aleksey Khristolyubov. Its safety checks, device
record handling, backups and reconnecting are used unchanged, with two replacements:

* the firmware data is sent to recovery the way the official GP-100 app does it (official_transfer.py), on every system;
* its own Linux-only finding of the pedal and MIDI bytes is replaced on every system by portable.py (python-rtmidi).

`python -m gp100mods pedal --help` is his command line, on all three systems.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from pathlib import Path

from ..editor.protocol import HELLO
from ..i18n import tr

_updater = None
# his modules the updater imports, dependencies first
MODULES = ("compose_factory_assets", "pack_stock_update", "user_data_v1", "user_data_v2", "user_backup", "stock_usb_update")


def _load_packaged(root: Path):
    """In the packaged app the tools are data files laid out like sources/, because one of them reads a firmware header
    relative to its own location. (PyInstaller also analyses them, so what they import is packaged.)"""
    for name in MODULES:
        spec = importlib.util.spec_from_file_location(name, root / "tools" / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)


def updater():
    """The updater module, ready for this operating system."""
    global _updater
    if _updater is None:
        if getattr(sys, "frozen", False):
            _load_packaged(Path(sys._MEIPASS) / "opengp100")
        else:
            from ..opengp100.build import default_sources
            tools = default_sources() / "tools"
            if not (tools / "stock_usb_update.py").is_file():
                raise RuntimeError(tr("The pedal updater was not found in {folder}. Run the app from the repository.", folder=tools))
            if str(tools) not in sys.path:
                sys.path.append(str(tools))
        import stock_usb_update
        from . import portable                       # the same USB/MIDI code on Windows, macOS and Linux
        portable.install(stock_usb_update, _simulator_system())
        from . import official_transfer
        official_transfer.install(stock_usb_update)
        _updater = stock_usb_update
    return _updater


def state_dir() -> Path:
    """Where the updater keeps device records and automatic backups: the same folder its own command line uses."""
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "opengp100"


# what is connected right now: (state, one line for the user)
NONE, OPENGP100, OPENGP100_OLD, STOCK, RECOVERY, OTHER = "none", "opengp100", "opengp100-old", "stock", "recovery", "other"
OPENGP100_NO_RECOVERY = "opengp100-no-recovery"    # 0.3.3+, but it cannot hand out its record or enter recovery by itself

_firmware = {}                 # (port, connection) -> the version the firmware told, or None
_versions = {}                 # (port, connection) -> (a state or the number of unanswered questions, when it was last asked)
OLD_RECHECK_S = 5              # a pedal that did not answer is asked again this often: it may only have been slow to start


def _opengp100_state(u, device):
    """What this OpenGP100 can do over USB, as one of the states above. None = not known yet.

    Asks for the device record, which only reads. Versions before 0.3.3 ignore the question (two unanswered ones mean old).
    One that answers later was only slow to start, so the question is repeated now and then.
    A refusal means this firmware cannot enter recovery on this pedal: the first 0.3.3 build only knew one version of the
    bootloader. Newer builds refuse only if the device record is unreadable."""
    key = (device.port, device.number)
    known, asked = _versions.get(key, (0, 0.0))
    if isinstance(known, str) and (known != OPENGP100_OLD or time.monotonic() - asked < OLD_RECHECK_S):
        return known
    try:
        with u.Midi(device) as midi:
            reply = u.vendor_reply(midi, u.READ_RECORD, 0x11, timeout=0.5)
    except TimeoutError:
        old = known == OPENGP100_OLD or known + 1 >= 2
        _versions[key] = (OPENGP100_OLD if old else known + 1, time.monotonic())
        return OPENGP100_OLD if old else None
    except OSError:                              # the MIDI port is busy or just disappeared: ask again later
        return known if isinstance(known, str) else None
    state = OPENGP100 if reply[:1] == b"\x01" else OPENGP100_NO_RECOVERY
    _versions[key] = (state, time.monotonic())
    return state


def version() -> str | None:
    """The version of the OpenGP100 on the pedal that is connected ("0.20.0"), None = there is none, or it is too old to tell."""
    u = updater()
    devices = u.discover()
    if len(devices) != 1 or not devices[0].is_opengp100:
        return None
    key = (devices[0].port, devices[0].number)
    if key not in _firmware:
        try:
            with u.Midi(devices[0]) as midi:
                hello = u.decode(u.vendor_reply(midi, HELLO, 0x11, timeout=0.5))
        except (OSError, ValueError, RuntimeError):         # busy, or it does not know the question
            return None
        text = hello[11:].split(b"\0")[0].decode("ascii", "replace")        # behind protocol, sizes, limits and names (protocol 19)
        _firmware[key] = text or None
    return _firmware[key]


def kind() -> str:
    """What is on the cable, only by its USB name: no port is opened, so it may be asked while the app itself uses the pedal."""
    devices = updater().discover()
    if not devices:
        return NONE
    d = devices[0]
    return OTHER if len(devices) > 1 else RECOVERY if d.is_recovery else OPENGP100 if d.is_opengp100 else STOCK if d.is_stock else OTHER


def _simulator_system():
    """Dev only: with GP100_EDITOR_CONNECTOR=module:function set and that module offering system() (the PC simulator), the updater
    talks to the simulated pedal's USB identity instead of real USB."""
    name = os.environ.get("GP100_EDITOR_CONNECTOR")
    if not name:
        return None
    import importlib
    module = importlib.import_module(name.partition(":")[0])
    return module.system() if hasattr(module, "system") else None


def status() -> tuple:
    u = updater()
    devices = u.discover()
    if not devices:
        from . import portable
        if portable.pedals_without_midi():
                return OTHER, tr("A GP-100 is connected by USB, but its MIDI port was not found. Close the GP-100 app and other "
                                 "MIDI software, then reconnect the pedal.")
        return NONE, tr("No pedal found. Connect the powered GP-100 by USB.")
    if len(devices) > 1:
        return OTHER, tr("More than one GP-100 is connected. Leave only one plugged in.")
    d = devices[0]
    if d.is_recovery:
        return RECOVERY, tr("Pedal in recovery mode.")
    if d.is_opengp100:
        state = _opengp100_state(u, d)
        if state is None:
            return OTHER, tr("Pedal running OpenGP100, checking its version… If this stays, close the GP-100 app and other MIDI "
                             "software.")
        return state, {OPENGP100: tr("Pedal running OpenGP100."),
                       OPENGP100_OLD: tr("Pedal running OpenGP100 0.3.2 or older."),
                       OPENGP100_NO_RECOVERY: tr("Pedal running OpenGP100. It cannot enter recovery by itself.")}[state]
    if d.is_stock:
        return STOCK, tr("Pedal running Valeton's firmware.")
    return OTHER, tr("Unknown product on the pedal's USB port: {name}", name=repr(d.product))


NO_RECORD = "No saved device record"           # his updater's error when it has no device record to write back
REBUILT = tr("This computer has no copy of this pedal's device record, so it was rebuilt from the pedal's memory chip ID, "
             "the same way the official GP-100 app does.")


OTHER_PACKAGE = "Resume with the same OpenGP100 update package"     # his error when another file was being installed before


class InterruptedInstall(ValueError):
    """The last install on this pedal broke off, and it was another file. Nothing was written now."""


def _forget_interrupted_install(u, state, allowed):
    """A pedal left in recovery by a broken install is only given the same file again, because his plan may hold a backup of the
    user data to put back afterwards. Without such a backup any other file will do: drop the plan if the user agreed."""
    with u.Midi(u.discover()[0]) as midi:
        plan = u.install_plan_path(state, u.check_recovery(midi))
    try:
        backup = json.loads(plan.read_text())["backup"]
    except (KeyError, TypeError, ValueError):
        backup = None                             # a damaged plan names no backup either
    if backup is not None:
        raise ValueError(tr("The last install was interrupted, and your presets are waiting in a backup to be put back "
                            "({path}). Install the same file as last time to finish it.", path=plan.parent / backup))
    if not allowed:
        raise InterruptedInstall(tr("The last install was interrupted. It was another file."))
    plan.unlink()


def install(path, log, erase=False, state=None, replace=False):
    """Install an OpenGP100 update file on the connected pedal.

    Valeton's bootloader only starts the main firmware if the device record (136 bytes at the end of the flash, made from the
    memory chip's ID) is valid. An update erases it and writes it back. His updater writes back the record it read from the
    pedal or saved on this computer. Without either (a pedal already in recovery mode, never updated from this computer) it
    stops before writing anything, and the record is rebuilt instead, as the official GP-100 app does on every update.

    `replace`: the user agreed to install this file although another one was interrupted (see InterruptedInstall)."""
    u = updater()
    state = state_dir() if state is None else state

    def attempt():
        try:
            return u.install(path, None, state, log=log)
        except ValueError as error:
            if NO_RECORD not in str(error):
                raise
            log(REBUILT)
            return u.install(path, None, state, stock_recovery=True, log=log)

    try:
        device = attempt()
    except ValueError as error:
        if OTHER_PACKAGE not in str(error):
            raise
        _forget_interrupted_install(u, state, replace)
        log(tr("The interrupted install is dropped; this file is installed instead."))
        device = attempt()
    if erase:
        u.erase_user_data(device, log)
    return device


def main(argv=None):
    """The updater's own command line."""
    u = updater()
    old = sys.argv
    sys.argv = ["gp100-mods pedal", *(sys.argv[1:] if argv is None else argv)]
    try:
        u.main()
    finally:
        sys.argv = old
