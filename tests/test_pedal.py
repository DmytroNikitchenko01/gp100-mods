"""The Update pedal feature without a pedal: OpenGP100's updater with the Windows/macOS parts swapped in, talking to a fake
pedal that answers its USB MIDI messages."""
import errno
import hashlib
import importlib
import os
import plistlib
import queue
import struct
import sys
import time
from pathlib import Path
from zlib import crc32

import pytest

from conftest import make_opengp_update
from gp100mods import pedal, update_file, valeton
from gp100mods.opengp100.build import default_sources
from gp100mods.pedal import official_transfer, portable

TOOLS = default_sources() / "tools"
SECTOR = 4096


@pytest.fixture
def u(monkeypatch):
    """A fresh copy of the updater module, so patching it here does not leak into other tests."""
    monkeypatch.syspath_prepend(str(TOOLS))
    monkeypatch.delitem(sys.modules, "stock_usb_update", raising=False)
    module = importlib.import_module("stock_usb_update")
    monkeypatch.setattr(portable, "_system", portable._system)
    monkeypatch.setattr(portable, "SETTLE_S", 0)
    monkeypatch.setattr(portable, "MIN_WAIT_S", 5)
    for name in ("time", "queue"):                        # connect() replaces them: given back after the test
        monkeypatch.setattr(portable, name, getattr(portable, name))
    yield module
    sys.modules.pop("stock_usb_update", None)


class FakePedal:
    """Answers like OpenGP100 0.3.3, Valeton's firmware and Valeton's recovery."""
    NAMES = {"opengp100": ("0021", "OpenGP100"), "stock": ("0021", "VALETON GP-100 PRODUCT"),
             "recovery": ("0022", "VALETON GP100 PRODUCT")}

    def __init__(self, u, mode="opengp100"):
        self.u, self.mode, self.session = u, mode, 1
        self.identity = bytes(range(1, 9))
        self.record = u.make_stock_record(self.identity)
        self.image = bytearray(b"\xff" * (u.user_backup.codec_for(1).SECTORS * SECTOR))
        self.staging = None
        self.flashed = {}
        self.destination = None
        self.sent = []
        self.old = False                                  # OpenGP100 0.3.2 and older ignore the updater's questions
        self.announced = False                            # recovery refuses a transfer the official app did not announce
        self.record_written = False
        self.drop_after_packets = None
        self.leaves_at_the_last_step = None               # the mode it restarts in, once, instead of answering
        self.packets = 0
        self.receiver = None

    # -- what the operating system reports
    def usb(self):
        pid, product = self.NAMES[self.mode]
        return [portable.UsbPedal(pid, product, "port-1", str(self.session))]

    def port_name(self):
        return self.NAMES[self.mode][1] + " 0"

    def reboot(self, mode):
        self.mode, self.session, self.receiver = mode, self.session + 1, None

    def rtmidi(self):
        fake = self

        class Port:
            def __init__(self):
                self.callback = None

            def get_ports(self):
                return ["Some keyboard 0", fake.port_name()]

            def ignore_types(self, **_):
                pass

            def set_callback(self, callback):
                self.callback = callback

            def open_port(self, index):
                assert index == 1
                if self.callback:
                    fake.receiver = self.callback

            def close_port(self):
                pass

            def delete(self):
                pass

            def send_message(self, message):
                fake.handle(bytes(message))

        class Library:
            MidiIn = MidiOut = Port

        return Library

    def reply(self, message):
        if self.receiver:
            half = len(message) // 2                      # long messages may arrive in pieces
            for part in (message[:half], message[half:]):
                self.receiver((list(part), 0.0), None)

    def handle(self, message):
        self.sent.append((self.mode, message))
        if self.mode == "recovery" and message.startswith(self.u.VENDOR_PREFIX):
            assert message == self.u.vendor_message(self.u.STOCK_ENTER_RECOVERY)
            self.reboot(self.installed_mode())            # the official app's restart
        elif self.mode == "recovery":
            self.recovery(message[3], message[4:-1])
        else:
            u = self.u
            address = int.from_bytes(message[9:13], "big")
            data = message[13:-1]
            if self.mode == "stock":
                if address == u.STOCK_ENTER_RECOVERY:
                    self.reboot("recovery")
                return
            if not self.old:
                self.opengp100(address, data)

    def vendor(self, address, payload):
        self.reply(self.u.vendor_message(address, 0x12, bytes(payload)))

    def opengp100(self, address, data):
        u = self.u
        assert address != u.STOCK_ENTER_RECOVERY, "that message is a factory reset on OpenGP100"
        sectors = len(self.image) // SECTOR
        if address == u.READ_RECORD:
            self.vendor(address, b"\x01" + u.encode(self.record[:8]) + self.record[8:])
        elif address == u.ENTER_RECOVERY:
            self.vendor(address, b"\x01")
            self.reboot("recovery")
        elif address == u.USER_BACKUP_BEGIN:
            bitmap = bytearray((sectors + 6) // 7)
            for s in range(sectors):
                if self.image[s * SECTOR:(s + 1) * SECTOR] != b"\xff" * SECTOR:
                    bitmap[s // 7] |= 1 << (s % 7)
            self.vendor(address, bytes([1, 1]) + u.encode(struct.pack("<H", sectors))
                        + u.encode(struct.pack("<I", crc32(self.image))) + bitmap)
        elif address == u.USER_BACKUP_CHUNK:
            start = int.from_bytes(u.decode(data), "little") * 128
            self.vendor(address, b"\x01" + data + u.encode(self.image[start:start + 128]))
        elif address == u.USER_RESTORE_BEGIN:
            self.staging = bytearray(b"\xff" * len(self.image))
            self.vendor(address, b"\x01")
        elif address == u.USER_RESTORE_CHUNK:
            start = int.from_bytes(u.decode(data[:4]), "little") * 128
            self.staging[start:start + 128] = u.decode(data[4:])
            self.vendor(address, b"\x01" + data[:4])
        elif address == u.USER_RESTORE_APPLY:
            self.image = self.staging
            self.vendor(address, b"\x01")
            self.reboot("opengp100")
        elif address == u.USER_TRANSFER_CLOSE:
            self.vendor(address, b"\x01")
        else:
            raise AssertionError(f"unexpected address {address:#x}")

    def installed_mode(self):                             # an unfinished install leaves the pedal in recovery
        installed = "stock" if 2 in self.flashed else "opengp100"
        return installed if self.record_written else "recovery"

    def recovery(self, opcode, data):
        u = self.u
        message = u.recovery_message
        if opcode == 1:
            self.reply(message(1, b"GP100\0" + bytes(12) + u.encode(b"\x5a")))
        elif opcode == 7:
            self.reply(message(7, u.encode(self.identity)))
        elif opcode == 6:
            self.announced = False
            self.reply(message(6))
        elif opcode == 0x0B:
            assert data == b"\x01V210"
            self.announced = True
        elif opcode == 0x7f:
            self.destination = data[0]
            self.flashed[self.destination] = bytearray()
            self.reply(message(0x7f, data))
        elif opcode == 4:
            self.packets += 1
            if self.packets == self.drop_after_packets:
                self.reboot("recovery")                   # the cable was pulled and plugged in again
                return
            self.flashed[self.destination] += u.decode(data[1:-2])
            self.reply(u.ACK)
        elif opcode == 2 and not self.announced:
            self.reply(u.NAK)
        elif opcode in (2, 5):
            self.announced = False
            self.record_written = False
            self.reply(u.ACK)
        elif opcode == 8:
            if self.leaves_at_the_last_step:
                mode, self.leaves_at_the_last_step = self.leaves_at_the_last_step, None
                self.reboot(mode)
                return
            self.record_written = True
            self.reply(u.ACK)
        else:
            raise AssertionError(f"unexpected recovery opcode {opcode}")


class FastTime:
    """time for the updater: a sleep moves the clock on instead of waiting."""
    def __init__(self):
        self.skipped = 0.0

    def monotonic(self):
        return time.monotonic() + self.skipped

    def sleep(self, seconds):
        self.skipped += seconds


def connect(u, fake):
    """The updater talks to `fake`, without real waiting: the fake answers inside send(), so a reply that is not there yet never comes."""
    clock = FastTime()

    class Queue(queue.Queue):
        def get(self, block=True, timeout=None):
            try:
                return super().get(block=False)
            except queue.Empty:
                clock.sleep(timeout or 0)
                raise
    portable.time = u.time = clock
    portable.queue = type("queue", (), {"Queue": Queue, "Empty": queue.Empty})
    portable.install(u, portable._System(usb=fake.usb, rtmidi=fake.rtmidi()))
    official_transfer.install(u)
    return fake


@pytest.fixture
def package(tmp_path):
    """An update file as this app writes it: composed from a bundled section 0 that carries the schema tag."""
    raw = tmp_path / "raw.bin"
    make_opengp_update(raw)
    from gp100mods.opengp100 import finish
    done = finish.finish(raw.read_bytes())
    sec0 = bytearray(update_file.section0_of(done))
    # the synthetic image needs startup vectors the updater accepts: ITCM stub redirecting to the reset handler in flash
    struct.pack_into("<2I", sec0, 0x20, 0x20020000, 9)
    struct.pack_into("<2I", sec0, 0x30, 0x60080000 + 0x20 + 24 | 1, 0x60083101)
    struct.pack_into("<2I", sec0, 0x3000, 0x20020000, 0x60083101)
    parts = valeton.Parts(done[:0x30], tuple(bytes([i]) * n for i, n in enumerate((0x4000, 0x28500, 0x78000), 2)))
    path = tmp_path / "update.bin"
    path.write_bytes(update_file.compose(bytes(sec0), parts))
    return path


def test_composed_file_keeps_the_schema_tag_the_updater_needs(u, package):
    slot, cabinets, schema = u.load_update(package)
    assert schema == 1 and slot[-12:-4] == update_file.SCHEMA_MAGIC
    assert len(slot) == update_file.SEC0_SIZE and len(cabinets) == 0x28500


def test_a_build_without_the_tag_is_refused_by_the_updater(u, package):
    data = package.read_bytes()
    sections = [data[o:o + s] for o, s in update_file._sections(data)[1]]
    sections[0] = sections[0][:-12] + b"\xff" * 12
    package.write_bytes(update_file._seal(data, sections))
    with pytest.raises(ValueError, match="schema"):
        u.load_update(package)


def test_bundle_stores_the_tag_compactly(tmp_path, package):
    from gp100mods import bundle
    from gp100mods.opengp100 import finish
    raw = tmp_path / "build.bin"
    make_opengp_update(raw)
    raw.write_bytes(finish.finish(raw.read_bytes()))
    fw = bundle.add_firmware(raw, label="OpenGP100", version="9", directory=tmp_path / "fw", fills_spec=[])
    stored = fw.load()
    assert len(stored) == update_file.AREA_REL + update_file.F.HEADER_BYTES + update_file.SCHEMA_BYTES
    assert update_file.split_schema(stored)[1][:8] == update_file.SCHEMA_MAGIC


def test_install_from_running_opengp100(u, package, tmp_path):
    fake = connect(u, FakePedal(u))
    log = []
    device = u.install(package, None, tmp_path / "state", log=log.append)
    slot, cabinets, _ = u.load_update(package)
    assert device.is_opengp100 and fake.mode == "opengp100"
    assert fake.flashed[0][:len(slot)] == slot and fake.flashed[1][:len(cabinets)] == cabinets
    assert 2 not in fake.flashed and any("record readback matched" in line for line in log)


def test_install_from_valeton_firmware(u, package, tmp_path):
    fake = connect(u, FakePedal(u, "stock"))
    u.install(package, None, tmp_path / "state", log=lambda _: None)
    assert fake.mode == "opengp100"
    assert fake.sent[0] == ("stock", u.vendor_message(u.STOCK_ENTER_RECOVERY))


def test_pedal_in_recovery_without_a_saved_record(u, package, tmp_path, monkeypatch):
    """His updater stops before writing anything; the app then rebuilds the record like the official app and installs."""
    fake = connect(u, FakePedal(u, "recovery"))
    with pytest.raises(ValueError, match="No saved device record"):
        u.install(package, None, tmp_path / "state", log=lambda _: None)
    assert not fake.flashed and not any(m[3] in (2, 4, 8) for _, m in fake.sent)   # nothing written
    monkeypatch.setattr(pedal, "_updater", u)
    log = []
    pedal.install(package, log.append, state=tmp_path / "state")
    assert fake.mode == "opengp100" and pedal.REBUILT in log


def test_saved_record_is_used_without_rebuilding(u, package, tmp_path, monkeypatch):
    fake = connect(u, FakePedal(u))
    monkeypatch.setattr(pedal, "_updater", u)
    pedal.install(package, lambda _: None, state=tmp_path / "state")      # from OpenGP100: the record is read and saved
    fake.reboot("recovery")                                               # later: the pedal is put in recovery by hand
    log = []
    pedal.install(package, log.append, state=tmp_path / "state")
    assert fake.mode == "opengp100" and pedal.REBUILT not in log


def test_transfer_restarts_after_a_disconnect(u, package, tmp_path):
    fake = connect(u, FakePedal(u))
    fake.drop_after_packets = 100
    log = []
    u.install(package, None, tmp_path / "state", log=log.append)
    slot = u.load_update(package)[0]
    assert fake.mode == "opengp100" and fake.flashed[0][:len(slot)] == slot
    assert any("packet zero" in line for line in log)


def test_a_pedal_that_starts_before_it_confirms_the_last_step_is_done(u, package, tmp_path):
    fake = connect(u, FakePedal(u))
    fake.leaves_at_the_last_step = "opengp100"
    log = []
    device = u.install(package, None, tmp_path / "state", log=log.append)
    slot = u.load_update(package)[0]
    assert device.is_opengp100 and fake.flashed[0][:len(slot)] == slot
    assert not any("packet zero" in line for line in log) and any("before it confirmed" in line for line in log)
    assert any("readback matched" in line for line in log) and not list((tmp_path / "state").glob("*.install.json"))


def test_a_pedal_that_falls_back_at_the_last_step_gets_everything_again(u, package, tmp_path, monkeypatch):
    fake = connect(u, FakePedal(u))
    wait = u.wait_for_device

    def wait_less(previous, pid, *args, **kwargs):
        if pid == u.NORMAL_PID and fake.mode == "recovery":
            raise TimeoutError("not waited for in a test")
        return wait(previous, pid, *args, **kwargs)

    monkeypatch.setattr(u, "wait_for_device", wait_less)
    fake.leaves_at_the_last_step = "recovery"
    log = []
    u.install(package, None, tmp_path / "state", log=log.append)
    assert fake.mode == "opengp100" and fake.record_written and any("packet zero" in line for line in log)


def test_data_is_sent_like_the_official_app(u, package, tmp_path):
    fake = connect(u, FakePedal(u))
    u.install(package, None, tmp_path / "state", log=lambda _: None)
    slot, cabinets, _ = u.load_update(package)
    for destination, data in ((0, slot), (1, cabinets)):               # exact data, 90-byte packets, 0xFF filler
        sent = fake.flashed[destination]
        assert len(sent) == -(-len(data) // 90) * 90 and sent[:len(data)] == data and set(sent[len(data):]) <= {0xFF}
    recovery = [m for mode, m in fake.sent if mode == "recovery"]
    packets = [m for m in recovery if m.startswith(u.recovery_message(4)[:4])]
    assert {len(m) for m in packets} == {len(u.recovery_message(4)) + 1 + 180 + 2}
    announce = u.recovery_message(official_transfer.ANNOUNCE, official_transfer.ANNOUNCE_DATA)
    assert recovery.count(announce) == 2 and recovery.count(u.recovery_message(5, b"\x7b")) == 2
    assert recovery[-1] == u.vendor_message(u.STOCK_ENTER_RECOVERY) and u.recovery_message(9) not in recovery


@pytest.mark.parametrize("size", (update_file.SEC0_SIZE, 0x28500, 0x78000))
def test_no_firmware_data_can_stay_unwritten(size):
    """Recovery writes whole 4 KiB sectors. Where the last packet crosses a sector boundary, what lies beyond it may stay
    unwritten (the updater's author saw this): for the real section sizes only filler is ever beyond such a boundary."""
    last = (size - 1) // official_transfer.PACKET_BYTES * official_transfer.PACKET_BYTES
    boundary = (last + official_transfer.PACKET_BYTES) // SECTOR * SECTOR
    assert not last < boundary < size


def test_backup_restore_and_valeton_restore(u, tmp_path, monkeypatch):
    fake = connect(u, FakePedal(u))
    codec = u.user_backup.codec_for(1)
    empty = codec.decode_image(bytes(fake.image))
    state, assets = empty
    state["genre_names"] = [f"G{i}" for i in range(61)]
    fake.image = bytearray(codec.encode_image(state, assets))
    saved = bytes(fake.image)

    backup = tmp_path / "pedal.ogpbackup"
    u.backup_user_data(backup, None, lambda _: None)
    assert backup.stat().st_size

    fake.image = bytearray(b"\xff" * len(saved))
    u.restore_user_data(backup, None, tmp_path / "state", lambda _: None)
    assert bytes(fake.image) == saved
    assert list((tmp_path / "state").glob("before-restore-*.ogpbackup"))

    sections = (b"A" * 5000, b"C" * 0x28500, b"P" * 0x78000)
    monkeypatch.setattr(u, "load_valeton_update", lambda path: sections)
    u.restore_valeton_firmware(Path("official.bin"), None, tmp_path / "state", lambda _: None)
    assert fake.mode == "stock" and fake.image == bytearray(b"\xff" * len(saved))
    assert fake.flashed[2][:0x78000] == sections[2]


def test_safe_write_replaces_a_file(u, tmp_path):
    connect(u, FakePedal(u))
    target = tmp_path / "record.bin"
    u.write_private_file(target, b"one")
    u.write_private_file(target, b"two", b"three")
    assert target.read_bytes() == b"twothree" and list(tmp_path.iterdir()) == [target]


def test_port_that_cannot_be_opened(u):
    fake = FakePedal(u)
    library = fake.rtmidi()

    def busy(self, index):
        raise RuntimeError("in use")
    library.MidiIn.open_port = busy
    portable.install(u, portable._System(usb=fake.usb, rtmidi=library))
    with pytest.raises(OSError) as error:
        with u.Midi(u.discover()[0]):
            pass
    assert error.value.errno == errno.EBUSY and "GP-100 app" in str(error.value)


def test_two_pedals_are_refused(u, package, tmp_path):
    fake = FakePedal(u)
    two = lambda: fake.usb() + [portable.UsbPedal("0021", "OpenGP100", "port-2", "7")]          # noqa: E731
    portable.install(u, portable._System(usb=two, rtmidi=fake.rtmidi()))
    with pytest.raises(ValueError, match="connect one GP-100"):
        u.install(package, None, tmp_path / "state", log=lambda _: None)
    assert not fake.sent


def test_pick_port():
    assert portable.pick_port(["Keys 0", "OpenGP100 1"], "OpenGP100") == "OpenGP100 1"
    assert portable.pick_port(["Valeton GP-100 0"], "OpenGP100") == "Valeton GP-100 0"        # a vendor driver's own name
    assert portable.pick_port(["OpenGP100 0", "MIDIIN2 (OpenGP100) 1"], "OpenGP100") == "OpenGP100 0"
    assert portable.pick_port(["Keys 0"], "OpenGP100") is None
    assert portable.pick_port(["GP-100 A", "GP-100 B"], "OpenGP100") is None


def test_windows_device_list():
    values = {(r"USB\VID_84EF&PID_0021\123", portable.PRODUCT_KEY): "OpenGP100",
              (r"USB\VID_84EF&PID_0021\123", portable.LOCATION_KEY): "Port_#0002.Hub_#0001",
              (r"USB\VID_84EF&PID_0021\123", portable.ARRIVAL_KEY): "aabb"}
    ids = [r"USB\VID_046D&PID_C52B\1", r"USB\VID_84EF&PID_0021&MI_03\6&1", r"USB\VID_84EF&PID_0021\123", ""]
    found = portable.windows_pedals(ids, lambda i, k: values.get((i, k)))
    assert found == [portable.UsbPedal("0021", "OpenGP100", "Port_#0002.Hub_#0001", "aabb")]


def test_mac_device_list():
    tree = {"IORegistryEntryChildren": [{"idVendor": 0x05AC, "idProduct": 1, "IORegistryEntryChildren": [
        {"idVendor": 0x84EF, "idProduct": 0x22, "USB Product Name": "VALETON GP100 PRODUCT", "locationID": 0x01100000,
         "sessionID": 42}]}]}
    assert portable.mac_pedals(plistlib.dumps(tree)) == [
        portable.UsbPedal("0022", "VALETON GP100 PRODUCT", "01100000", "42")]
    assert portable.mac_pedals(b"") == []


def test_old_opengp100_is_recognised_without_changing_anything(u, monkeypatch):
    monkeypatch.setattr(pedal, "_updater", u)
    monkeypatch.setattr(pedal, "_versions", {})
    fake = connect(u, FakePedal(u))
    fake.old = True
    assert pedal.status()[0] == pedal.OTHER                           # first unanswered question: not decided yet
    assert pedal.status()[0] == pedal.OPENGP100_OLD
    assert pedal.status()[0] == pedal.OPENGP100_OLD
    asked = u.vendor_message(u.READ_RECORD, 0x11)
    assert [m for _, m in fake.sent] == [asked, asked] and fake.mode == "opengp100"
    fake.old = False
    fake.reboot("opengp100")                                          # updated: a new connection is asked again
    assert pedal.status()[0] == pedal.OPENGP100


def test_pedal_that_cannot_enter_recovery(u, monkeypatch):
    """Its firmware refuses (the first 0.3.3 build on an unknown bootloader): it answers every recovery question with 0."""
    monkeypatch.setattr(pedal, "_updater", u)
    monkeypatch.setattr(pedal, "_versions", {})
    fake = connect(u, FakePedal(u))
    fake.opengp100 = lambda address, data: fake.vendor(address, b"\x00")
    assert pedal.status()[0] == pedal.OPENGP100_NO_RECOVERY
    assert pedal.status()[0] == pedal.OPENGP100_NO_RECOVERY and len(fake.sent) == 1


def test_status_lines(u, monkeypatch):
    monkeypatch.setattr(pedal, "_updater", u)
    monkeypatch.setattr(pedal, "_versions", {})
    for mode, expected in (("opengp100", pedal.OPENGP100), ("stock", pedal.STOCK), ("recovery", pedal.RECOVERY)):
        pedal._versions.clear()
        connect(u, FakePedal(u, mode))
        assert pedal.status()[0] == expected


def test_wait_message_when_the_pedal_is_on_usb_but_has_no_midi_port(u, monkeypatch):
    fake = connect(u, FakePedal(u, "opengp100"))
    monkeypatch.setattr(portable, "MIN_WAIT_S", 0.3)
    previous = u.discover()[0]
    fake.reboot("recovery")
    fake.port_name = lambda: "Something else 0"            # Windows has no MIDI port for it (e.g. shared with usbipd)
    with pytest.raises(TimeoutError, match="MIDI port could not be opened"):
        u.wait_for_device(previous, "0022", timeout=0.3)


def test_wait_message_when_the_pedal_never_appears(u, monkeypatch):
    fake = connect(u, FakePedal(u, "opengp100"))
    monkeypatch.setattr(portable, "MIN_WAIT_S", 0.3)
    previous = u.discover()[0]
    portable._system.usb = lambda: []                       # nothing on USB at all
    with pytest.raises(TimeoutError, match="did not come back on USB"):
        u.wait_for_device(previous, "0022", timeout=0.3)


# ------------------------------------------------------------------ Linux: the kernel's USB list and raw MIDI device files
# These need what only Linux has (sysfs names with ":", symlinks, pseudo terminals, /proc); elsewhere they are skipped.
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs Linux")


def make_sysfs(tmp_path, devices):
    """devices: [(name, vendor, pid, product)] -> a fake /sys/bus/usb/devices with a sound card below each device."""
    usb, sound = tmp_path / "sys/bus/usb/devices", tmp_path / "sys/class/sound"
    usb.mkdir(parents=True), sound.mkdir(parents=True)
    for n, (name, vendor, pid, product) in enumerate(devices):
        d = usb / name
        d.mkdir()
        (d / "idVendor").write_text(vendor + "\n"), (d / "idProduct").write_text(pid + "\n"), (d / "devnum").write_text(f"{n + 5}\n")
        if product:
            (d / "product").write_text(product + "\n")
        card = d / f"{name}:1.1" / "sound" / f"card{n}" / f"midiC{n}D0"
        card.mkdir(parents=True)
        (sound / f"midiC{n}D0").symlink_to(card)
        (usb / f"{name}:1.1").mkdir()                                   # an interface entry: has no idVendor
    return usb, sound


@linux_only
def test_linux_lists_the_pedal_from_sysfs(tmp_path):
    usb, sound = make_sysfs(tmp_path, [("1-4", "046d", "c52b", "Receiver"), ("2-1", "84ef", "0021", "OpenGP100"),
                                       ("2-2", "84ef", "0022", "VALETON GP100 PRODUCT")])
    pedals = portable.linux_pedals(usb)
    assert [(p.pid, p.product, p.port) for p in pedals] == [("0021", "OpenGP100", "2-1"), ("0022", "VALETON GP100 PRODUCT", "2-2")]
    assert portable.linux_pedals(tmp_path / "nothing") == []
    paths = portable.linux_midi_paths(sound, Path("/dev/snd"), usb)
    assert paths == {"1-4": Path("/dev/snd/midiC0D0"), "2-1": Path("/dev/snd/midiC1D0"), "2-2": Path("/dev/snd/midiC2D0")}


@linux_only
def test_linux_discover_needs_the_midi_file(u, tmp_path):
    usb, sound = make_sysfs(tmp_path, [("2-1", "84ef", "0021", "OpenGP100")])
    paths = portable.linux_midi_paths(sound, tmp_path, usb)
    portable.install(u, portable._System(usb=lambda: portable.linux_pedals(usb), raw_midi=lambda: paths))
    (device,) = u.discover()
    assert device.is_opengp100 and device.midi == tmp_path / "midiC0D0" and device.port == "2-1"
    portable.install(u, portable._System(usb=lambda: portable.linux_pedals(usb), raw_midi=lambda: {}))
    assert u.discover() == []                                           # on USB, but its MIDI device is not there yet


def _pty_pedal(fake_og):
    """A pseudo terminal that answers like the pedal: returns (device file path, stop function)."""
    import threading
    import tty
    master, slave = os.openpty()
    tty.setraw(slave)
    path = os.ttyname(slave)
    done = threading.Event()

    def run():
        from gp100mods.pedal import updater
        u = updater()
        buffer = bytearray()
        while not done.is_set():
            import select
            if not select.select([master], [], [], 0.05)[0]:
                continue
            buffer += os.read(master, 1024)
            while 0xF7 in buffer:
                end = buffer.index(0xF7)
                message, buffer = bytes(buffer[:end + 1]), buffer[end + 1:]
                address, cls = int.from_bytes(message[9:13], "big"), message[8]
                raw = u.decode(message[13:-1])
                reply = fake_og.exchange(address, cls, raw)
                os.write(master, u.vendor_message(address, 0x12, u.encode(reply)))
    thread = threading.Thread(target=run, daemon=True)
    thread.start()

    def stop():
        done.set(); thread.join(2); os.close(master); os.close(slave)
    return Path(path), stop


@linux_only
def test_editor_protocol_over_a_raw_midi_device_file(u, tmp_path):
    from fake_og import FakeOg
    from gp100mods.editor import protocol
    path, stop = _pty_pedal(FakeOg())
    try:
        portable.install(u, portable._System(usb=lambda: [portable.UsbPedal("0021", "OpenGP100", "2-1", "5")],
                                             raw_midi=lambda: {"2-1": path}))
        (device,) = u.discover()
        with u.Midi(device) as midi:
            client = protocol.Client(protocol.MidiTransport(u, midi, timeout=2))
            assert client.hello()["protocol"] == 5
            record = client.read_patch()                                # several messages, nibble coded, in order
            assert len(record) == 782 and record[2:5] == b"WAH"
            client.insert_block(1, 3, 0)
            assert client.status()["blocks"] == 3
    finally:
        stop()


@linux_only
@pytest.mark.skipif(getattr(os, "geteuid", lambda: -1)() == 0, reason="root can open anything")
def test_linux_permission_problem_is_explained(u, tmp_path):
    locked = tmp_path / "midiC0D0"
    locked.write_bytes(b"")
    locked.chmod(0)
    portable.install(u, portable._System(usb=lambda: [portable.UsbPedal("0021", "OpenGP100", "2-1", "5")],
                                         raw_midi=lambda: {"2-1": locked}))
    device = u.Device("2-1", "5", locked, "0021", "OpenGP100")
    with pytest.raises(OSError, match="audio"):
        u.Midi(device).__enter__()


@linux_only
def test_busy_midi_file_names_who_holds_it(u, tmp_path, monkeypatch):
    device_file = tmp_path / "midiC0D0"
    device_file.write_bytes(b"")
    held = open(device_file, "rb")                                       # something (here: this very process) holds it
    assert any("this app itself" in n for n in portable.who_has_open(device_file))
    real_open = os.open

    def busy(path, flags, *a):
        if Path(path) == device_file:
            raise OSError(errno.EBUSY, "Device or resource busy")
        return real_open(path, flags, *a)
    monkeypatch.setattr(os, "open", busy)
    monkeypatch.setattr(portable.time, "sleep", lambda _: None)
    portable.install(u, portable._System(usb=lambda: [portable.UsbPedal("0021", "OpenGP100", "2-1", "5")],
                                         raw_midi=lambda: {"2-1": device_file}))
    with pytest.raises(OSError, match="already open in this app itself"):
        u.Midi(u.Device("2-1", "5", device_file, "0021", "OpenGP100")).__enter__()
    held.close()


@linux_only
def test_midi_file_that_is_busy_for_a_moment_is_retried(u, tmp_path, monkeypatch):
    path, stop = _pty_pedal(__import__("fake_og").FakeOg())
    real_open, tries = os.open, []

    def flaky(p, flags, *a):
        if Path(p) == path and len(tries) < 2:
            tries.append(1)
            raise OSError(errno.EBUSY, "Device or resource busy")
        return real_open(p, flags, *a)
    monkeypatch.setattr(os, "open", flaky)
    try:
        portable.install(u, portable._System(usb=lambda: [portable.UsbPedal("0021", "OpenGP100", "2-1", "5")],
                                             raw_midi=lambda: {"2-1": path}))
        (device,) = u.discover()
        with u.Midi(device):
            pass
        assert len(tries) == 2
    finally:
        stop()


def test_two_parts_of_the_app_take_turns_on_the_port(u, monkeypatch):
    import threading
    fake = connect(u, FakePedal(u, "opengp100"))
    device = u.discover()[0]
    monkeypatch.setattr(portable, "PORT_WAIT_S", 3)
    order = []
    first = u.Midi(device)
    first.__enter__()

    def second():
        with u.Midi(device):                          # waits for the first one instead of failing with "busy"
            order.append("second")
    t = threading.Thread(target=second)
    t.start()
    t.join(0.3)
    assert t.is_alive() and order == []
    first.__exit__()
    t.join(3)
    assert order == ["second"]
    monkeypatch.setattr(portable, "PORT_WAIT_S", 0.2)
    holder = u.Midi(device)
    holder.__enter__()
    with pytest.raises(OSError, match="Another part of this app"):
        u.Midi(device).__enter__()
    holder.__exit__()


def test_pedal_that_comes_back_on_another_usb_port_is_found(u, monkeypatch):
    fake = connect(u, FakePedal(u, "opengp100"))
    previous = u.discover()[0]
    fake.reboot("recovery")
    moved = fake.usb
    portable._system.usb = lambda: [portable.UsbPedal(p.pid, p.product, "port-2", p.session) for p in moved()]   # a VM attaches it anew
    device = u.wait_for_device(previous, "0022", timeout=5)
    assert device.pid == "0022" and device.port == "port-2"


def test_backup_keeps_the_global_tempo_and_dsp_limits(monkeypatch):
    """A settings record from the pedal (OGS5) survives decode + encode: global tempo and USB limits are not dropped."""
    monkeypatch.syspath_prepend(str(TOOLS))
    ud = importlib.import_module("user_data_v1")
    settings = {name: 0 for name in ud.SETTINGS_FIELDS.values() if name}
    settings.update(limiter_release_db_per_sec=15, global_eq={name: 0.0 for name in ud.EQ_FIELDS},
                    dsp_limits=[76, 45, 1], tempo=[1, 133])
    image = bytearray(b"\xff" * ud.IMAGE_BYTES)
    ud.write(image, ud.SETTINGS_STORE, ud.encode_settings(settings))
    back = ud.decode_settings(bytes(image))
    assert back["tempo"] == [1, 133] and back["dsp_limits"] == [76, 45, 1] and "balance" not in back
    ud.write(image, ud.SETTINGS_STORE, ud.encode_settings({**settings, "balance": -7}))         # OGS6
    back = ud.decode_settings(bytes(image))
    assert back["balance"] == -7 and back["tempo"] == [1, 133] and back["dsp_limits"] == [76, 45, 1]
    other = dict(no_cab_left=1, no_cab_right=0, output_left=0, output_right=2, balance=12, master_volume=64, is_jacks=True,
                 global_eq={name: float(i) for i, name in enumerate(ud.EQ_FIELDS)})
    ud.write(image, ud.SETTINGS_STORE, ud.encode_settings({**settings, "other_output": other}))       # OGS7
    back = ud.decode_settings(bytes(image))
    assert back["other_output"] == other and back["balance"] == 0 and back["tempo"] == [1, 133]


@pytest.mark.parametrize("mode", [0, 1, 2])                                         # patch, stomp, momentary
def test_backup_keeps_the_footswitch_mode(monkeypatch, tmp_path, mode):
    monkeypatch.syspath_prepend(str(TOOLS))
    ud = importlib.import_module("user_data_v1")
    user_backup = importlib.import_module("user_backup")
    settings = {name: 0 for name in ud.SETTINGS_FIELDS.values() if name}
    settings.update(footswitch_mode=mode, limiter_release_db_per_sec=15, global_eq={name: 0.0 for name in ud.EQ_FIELDS})
    image = bytearray(b"\xff" * ud.IMAGE_BYTES)
    ud.write(image, ud.SETTINGS_STORE, ud.encode_settings(settings))
    state, assets = ud.decode_image(bytes(image))
    assert state["settings"]["footswitch_mode"] == mode
    restored = ud.encode_image(state, assets)
    path = tmp_path / "pedal.ogpbackup"
    path.write_bytes(user_backup.create_backup(restored, 1))
    again = user_backup.restore_image(user_backup.open_backup(path), 1)
    assert again == restored and ud.decode_settings(again)["footswitch_mode"] == mode


# ---- chains of more than 8 effects (chain version 2) and backups made before them -------------------------------------
def _long_preset(u, slot, count, effect_id=None, knobs=None):
    codec = u.user_backup.codec_for(1)
    preset = codec.decode_preset(_valid_preset(codec, b"LONG"), slot)
    effect = {"family_id": 3, "effect_id": effect_id or 0x0A000000, "enabled": True, "footswitch_mask": 1,
              "parameters": {str(i): (knobs or {}).get(i, 0.0) for i in range(15)}}
    preset["chain"] = [dict(effect, parameters=dict(effect["parameters"])) for _ in range(count)]
    preset["expression"] = None
    return preset


def _valid_preset(codec, name):
    record = bytearray(codec.PRESET_PAYLOAD)
    record[2:2 + len(name)] = name
    record[14] = 1
    record[0x308:0x30a] = b"OG"
    return codec.append_crc(record)


def test_a_backup_made_before_long_chains_restores_to_the_same_image(u):
    """tests/data/backup_v1_chains.ogpbackup was written by the code before chain version 2; so was the image hash."""
    content = u.user_backup.open_backup(Path(__file__).parent / "data" / "backup_v1_chains.ogpbackup")
    image = u.user_backup.restore_image(content, 1)
    assert hashlib.sha256(image).hexdigest() == "95641ab669737b75d19d5b530c307432120fc1f60008bf553b578cea2311b3c0"


def test_backup_round_trip_of_long_chains(u):
    backup = u.user_backup
    codec = backup.codec_for(1)
    state, assets = codec.decode_image(b"\xff" * codec.IMAGE_BYTES)
    f32 = lambda v: struct.unpack("<f", struct.pack("<f", v))[0]     # a backup holds what the pedal's floats hold
    awkward = {0: f32(47.3), 1: -50.0, 2: f32(43.7283), 3: 44100.0, 4: 123456.0, 5: {"float32_bits": 0x7fc00001}, 9: f32(0.1)}
    long = _long_preset(u, 3, 32)
    long["chain"][20]["parameters"] = {str(i): awkward.get(i, 0.0) for i in range(15)}
    long["chain"][31]["effect_id"] = 0x7F0000AA                      # an effect this app does not know
    long["expression"] = {"effect_position": 30, "parameter_id": 0, "toe_switch": True, "heel": 0.0, "toe": 99.0}
    state["presets"] = [_long_preset(u, 0, 8), _long_preset(u, 1, 9), _long_preset(u, 2, 0), long, _long_preset(u, 98, 20)]
    image = backup.restore_image((state, assets), 1)
    again, _ = codec.decode_image(image)
    assert [len(p["chain"]) for p in again["presets"]] == [8, 9, 0, 32, 20]
    stored = again["presets"][3]["chain"][20]["parameters"]
    assert stored["0"] == f32(47.3) and stored["2"] == f32(43.7283) and stored["4"] == 123456.0 and stored["5"] == {"float32_bits": 0x7fc00001}
    assert again["presets"][3]["expression"]["effect_position"] == 30
    assert backup.restore_image((again, assets), 1) == image          # stable
    reopened = backup.create_backup(image, 1)
    assert backup.restore_image((again, assets), 1) == image and reopened[:2] == b"PK"


def test_backup_refuses_what_cannot_be_stored(u):
    codec = u.user_backup.codec_for(1)
    with pytest.raises(ValueError, match="too many"):
        codec.encode_preset(_long_preset(u, 0, 33))
    with pytest.raises(ValueError, match="fit"):                     # 32 effects of 15 awkward values each
        codec.encode_preset(_long_preset(u, 0, 32, knobs={i: 1.2345678 for i in range(15)}))
    good = codec.encode_preset(_long_preset(u, 0, 9))
    for offset, value in ((0x0f, 33), (0x0f, 8), (0x10, 0xff), (0x23f, 1), (0x0e, 3)):
        damaged = bytearray(good[:codec.PRESET_PAYLOAD])
        damaged[offset] = value
        with pytest.raises(ValueError):
            codec.decode_preset(codec.append_crc(damaged), 0)


@linux_only
def test_linux_skips_a_device_that_is_still_enumerating(tmp_path):
    """Right after a re-enumeration sysfs has idProduct, but it reads empty."""
    usb, _ = make_sysfs(tmp_path, [("2-1", "84ef", "", None), ("2-2", "84ef", "0022", "VALETON GP100 PRODUCT")])
    assert [p.pid for p in portable.linux_pedals(usb)] == ["0022"]


def test_opengp100_that_restarts_before_its_enter_recovery_reply(u, tmp_path, monkeypatch):
    """The pedal may drop off USB before its reply is read (raw MIDI reports ENODEV): that is the jump into recovery."""
    error = {"errno": errno.ENODEV}

    class Gone:
        def __init__(self, device): pass
        def __enter__(self): return self
        def __exit__(self, *exc): return False
        def exchange(self, request, matches, timeout=3):
            raise OSError(error["errno"], "Pedal disconnected")

    connect(u, FakePedal(u))                       # with the app's replacements: the updater's own file writing is for Linux only
    monkeypatch.setattr(u, "Midi", Gone)
    monkeypatch.setattr(u, "wait_for_device", lambda previous, pid, *a, **k: ("waited", pid))
    device = type("Device", (), {"is_opengp100": True, "is_stock": False})()
    record = bytes(range(128)) + bytes(8)
    got, kept = u.start_recovery(device, tmp_path / "state", record, lambda _: None)
    assert got == ("waited", u.RECOVERY_PID) and kept == record
    error["errno"] = errno.EIO
    with pytest.raises(OSError):
        u.start_recovery(device, tmp_path / "state", record, lambda _: None)


def test_backup_keeps_the_count_in_sounds(monkeypatch):
    """OGS8, with and without a second output set; a record from before has no such key and is written as it was."""
    monkeypatch.syspath_prepend(str(TOOLS))
    ud = importlib.import_module("user_data_v1")
    settings = {name: 0 for name in ud.SETTINGS_FIELDS.values() if name}
    settings.update(limiter_release_db_per_sec=15, global_eq={name: 0.0 for name in ud.EQ_FIELDS}, dsp_limits=[76, 45, 1], tempo=[1, 133])
    other = dict(no_cab_left=1, no_cab_right=0, output_left=0, output_right=2, balance=12, master_volume=64, is_jacks=True,
                 global_eq={name: float(i) for i, name in enumerate(ud.EQ_FIELDS)})
    image = bytearray(b"\xff" * ud.IMAGE_BYTES)

    def round_trip(extra):
        image[:] = b"\xff" * ud.IMAGE_BYTES
        ud.write(image, ud.SETTINGS_STORE, ud.encode_settings({**settings, **extra}))
        return ud.decode_settings(bytes(image))

    assert "count_in_clicks" not in round_trip({})
    back = round_trip({"count_in_clicks": [3, 0, 180]})
    assert back["count_in_clicks"] == [3, 0, 180] and "other_output" not in back and back["tempo"] == [1, 133]
    back = round_trip({"count_in_clicks": [0, 13, 0], "other_output": other})
    assert back["count_in_clicks"] == [0, 13, 0] and back["other_output"] == other
    for wrong in ([14, 0, 0], [0, 0, 24], [0, 0, 201], [1, 2]):
        with pytest.raises(ValueError):
            round_trip({"count_in_clicks": wrong})


def test_backup_and_the_settings_records_of_both_sides(monkeypatch):
    """One OGS8 of 253 bytes holds the count-in and the tuner. The count-in's alone (235) and the one of the fork's 0.19.0 to
    0.21.0 with the tuner at the count-in's place (247) are read. As settings_store.c reads them."""
    monkeypatch.syspath_prepend(str(TOOLS))
    ud = importlib.import_module("user_data_v1")
    settings = {name: 0 for name in ud.SETTINGS_FIELDS.values() if name}
    settings.update(limiter_release_db_per_sec=15, global_eq={name: 0.0 for name in ud.EQ_FIELDS})
    tuner = {"capo": 2, "view": 1, "own_tunings": [[7, 12, 17, 22], []]}
    image = bytearray(b"\xff" * ud.IMAGE_BYTES)

    def store(slot, payload, tag, generation):
        checksum = ud.crc32(payload)
        trailer = struct.pack("<4s4I", tag, generation, generation ^ 0xffffffff, checksum, checksum ^ 0xffffffff)
        ud.write(image, ud.SETTINGS_STORE + 512 * slot, bytes(payload).ljust(256, b"\xff") + trailer)

    def payload(extra, size):
        return ud.encode_settings({**settings, **extra})[:size]

    store(0, payload({"balance": 3, "other_output": None}, 0x99), b"OGS6", 1)
    seven = payload({"count_in_clicks": [0, 0, 0]}, 0xe5)                              # the OGS7 size: no other output set
    store(1, seven, b"OGS7", 2)
    back = ud.decode_settings(bytes(image))
    assert "count_in_clicks" not in back and "tuner_more" not in back

    ours = payload({"count_in_clicks": [3, 5, 180]}, ud.CLICK_END)
    store(2, ours, b"OGS8", 3)
    back = ud.decode_settings(bytes(image))
    assert back["count_in_clicks"] == [3, 5, 180] and "tuner_more" not in back

    his = bytes(seven) + bytes((5, 1, 4, 7, 12, 17, 22, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0))
    assert len(his) == 0xf7
    store(3, his, b"OGS8", 4)
    moved = ud.decode_settings(bytes(image))
    assert moved["tuner_more"] == {"capo": 5, "view": 1, "own_tunings": [[7, 12, 17, 22], []]} and "count_in_clicks" not in moved

    whole = ud.encode_settings({**back, "tuner_more": tuner})
    assert whole[256:260] == b"OGS8" and ud.crc32(whole[:ud.TUNER_END]) == struct.unpack_from("<I", whole, 268)[0]
    image[:] = b"\xff" * ud.IMAGE_BYTES
    ud.write(image, ud.SETTINGS_STORE, whole)
    again = ud.decode_settings(bytes(image))
    assert again["count_in_clicks"] == [3, 5, 180] and again["tuner_more"] == tuner
    for wrong in ({"capo": 13, "view": 0, "own_tunings": [[], []]}, {"capo": 0, "view": 3, "own_tunings": [[], []]},
                  {"capo": 0, "view": 0, "own_tunings": [[1, 2, 3, 4], []]}):
        with pytest.raises(ValueError):
            ud.encode_settings({**settings, "tuner_more": wrong})
