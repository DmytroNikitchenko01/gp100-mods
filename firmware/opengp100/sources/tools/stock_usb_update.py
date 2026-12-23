#!/usr/bin/env python3
"""Install OpenGP100 or restore Valeton GP-100 firmware over USB MIDI."""

import argparse
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import errno
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import struct
import tempfile
import time
from zlib import crc32

from pack_stock_update import (SLOT_HEADER, SLOT_HEADER_SIZE, read_slot_schema, require,
                               sections, validate_trampoline)
import user_backup


MIDI_SYSFS = Path("/sys/class/sound")
NORMAL_PID = "0021"
RECOVERY_PID = "0022"
STOCK_PRODUCT = "VALETON GP-100 PRODUCT"
STOCK_PACKAGE_NAME = "GP-100_Firmware_V2.1.bin"
STOCK_PACKAGE_SHA256 = "13914c3c77d5ebe8fcf4a60373d3621b6fb16f82dfe935015cb5af1b03092b73"
VALETON_ERASE_WARNING = (
    "All user data on the pedal will be wiped, including presets, settings, "
    "user cabinets and amps, and expression calibration."
)
VENDOR_PREFIX = bytes.fromhex("f0 21 25 7f 47 50 2d 64")
RECOVERY_PREFIX = bytes.fromhex("f0 7e 48")
END = b"\xf7"
ACK = RECOVERY_PREFIX + b"\x03\x7f" + END
NAK = RECOVERY_PREFIX + b"\x03\x7e" + END
READ_RECORD = 0x12002002
ENTER_RECOVERY = 0x12002001
STOCK_ENTER_RECOVERY = 0x12002000
ERASE_USER_DATA = 0x12002003
PACKET_BYTES = 64
SECTOR_BYTES = 4096
RECORD_BYTES = 136
SOURCE_DIR = Path(__file__).resolve().parents[1]
USER_BACKUP_BEGIN = 0x12002100
USER_BACKUP_CHUNK = 0x12002101
USER_RESTORE_BEGIN = 0x12002102
USER_RESTORE_CHUNK = 0x12002103
USER_RESTORE_APPLY = 0x12002104
USER_TRANSFER_CLOSE = 0x12002105
USER_CHUNK_BYTES = 128
USER_BACKUP_EXTENSION = ".ogpbackup"
STOCK_RECORD_TABLE = (
    b"Rx84CvDg0Yu4rBkw9rxtZYKvBML6VeTAL7zVMdnnmKB7q55QE4BshTWekpI7fTIgI"
    b"0Lp0UBjtv2UdpJxq2XdyTEGNd78WmMad6R6FTmGPLwRGJRJYEruqkbW1N5ithjy"
)
# The factory lookup indices also appear in storage/device_identity.c.
RECORD_INDICES = bytes.fromhex(
    "66 32 76 30 3b 36 1a 75 20 19 7f 63 1c 6a 11 22"
    " 4f 0c 77 02 0f 56 20 6d 7f 36 5c 52 3c 6c 50 2e"
    " 15 13 14 57 01 5a 29 42 01 05 16 49 2f 43 36 75 2c 68"
)


@dataclass(frozen=True)
class Device:
    port: str
    number: str
    midi: Path
    pid: str
    product: str

    @property
    def is_recovery(self):
        return self.pid == RECOVERY_PID

    @property
    def is_opengp100(self):
        return self.pid == NORMAL_PID and self.product == "OpenGP100"

    @property
    def is_stock(self):
        return self.pid == NORMAL_PID and self.product == STOCK_PRODUCT


def discover(port=None):
    devices = []
    for midi_path in sorted(MIDI_SYSFS.glob("midiC*D*")):
        for usb in midi_path.resolve().parents:
            if not (usb / "idVendor").is_file():
                continue
            try:
                vendor, pid, product, number = (
                    (usb / key).read_text().strip()
                    for key in ("idVendor", "idProduct", "product", "devnum")
                )
            except OSError:
                break
            if (vendor == "84ef" and pid in (NORMAL_PID, RECOVERY_PID)
                    and (port is None or port == usb.name)):
                devices.append(Device(usb.name, number,
                                      Path("/dev/snd") / midi_path.name, pid, product))
            break
    return devices


def wait_for_device(previous, pid, product=None, timeout=25, settle=0):
    end = time.monotonic() + timeout
    seen = None
    while time.monotonic() < end:
        for device in discover(previous.port):
            if (device.pid == pid and device.number != previous.number
                    and (product is None or device.product == product)
                    and os.access(device.midi, os.R_OK | os.W_OK)):
                now = time.monotonic()
                if device != seen:
                    seen, since = device, now
                if now - since >= settle:
                    return device
                break
        else:
            seen = None
        time.sleep(0.1)
    raise TimeoutError(f"USB {pid} MIDI port {previous.port} did not become accessible")


class Midi:
    def __init__(self, device):
        self.path = device.midi
        self.frame = bytearray()
        self.messages = deque()

    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK)
        return self

    def __exit__(self, *_):
        os.close(self.fd)

    def send(self, message, timeout=5):
        remaining = memoryview(message)
        end = time.monotonic() + timeout
        while remaining:
            _, ready, _ = select.select([], [self.fd], [], max(end - time.monotonic(), 0))
            if not ready:
                raise TimeoutError("USB MIDI write timed out")
            try:
                remaining = remaining[os.write(self.fd, remaining):]
            except BlockingIOError:
                continue

    def receive(self, matches, timeout):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            while self.messages:
                message = self.messages.popleft()
                if matches(message):
                    return message
            ready, _, _ = select.select([self.fd], [], [], max(end - time.monotonic(), 0))
            if not ready:
                break
            try:
                data = os.read(self.fd, 4096)
            except BlockingIOError:
                continue
            if not data:
                raise OSError(errno.ENODEV, "Pedal disconnected")
            for byte in data:
                if byte == 0xf0:
                    self.frame[:] = b"\xf0"
                elif byte == 0xf7 and self.frame:
                    self.messages.append(bytes(self.frame) + END)
                    self.frame.clear()
                elif byte < 0x80 and self.frame and len(self.frame) < 1024:
                    self.frame.append(byte)
                elif byte < 0xf8:
                    self.frame.clear()
        raise TimeoutError("Pedal did not reply")

    def exchange(self, request, matches, timeout=3):
        self.send(request)
        return self.receive(matches, timeout)


def vendor_message(address, message_class=0x12, data=b""):
    return VENDOR_PREFIX + bytes([message_class]) + address.to_bytes(4, "big") + data + END


def vendor_reply(midi, address, message_class=0x12, data=b"", timeout=3):
    prefix = vendor_message(address)[:-1]
    reply = midi.exchange(vendor_message(address, message_class, data),
                          lambda x: x.startswith(prefix), timeout)
    return reply[len(prefix):-1]


def recovery_message(opcode, data=b""):
    return RECOVERY_PREFIX + bytes([opcode]) + data + END


def recovery_reply(midi, opcode, data=b"", timeout=3):
    prefix = recovery_message(opcode)[:-1]
    reply = midi.exchange(recovery_message(opcode, data), lambda x: x.startswith(prefix), timeout)
    return reply[len(prefix):-1]


NIBBLES = tuple(bytes([i >> 4, i & 15]) for i in range(256))


def encode(data):
    return b"".join(NIBBLES[byte] for byte in data)


def decode(data):
    require(len(data) % 2 == 0 and all(byte < 16 for byte in data),
            "invalid nibble-encoded reply")
    return bytes(hi << 4 | lo for hi, lo in zip(data[::2], data[1::2]))


def record_identity(record):
    require(len(record) == RECORD_BYTES and all(byte < 128 for byte in record[8:]),
            "expected the pedal's 136-byte device record")
    result = bytearray(record[:8])
    for i in range(8):
        for round_index in range(8):
            result[i] ^= record[8 + RECORD_INDICES[i * round_index]]
        result[i] ^= 0xff
    return bytes(result)


def make_stock_record(identity):
    # Match the Editor's encoding for the connected stock pedal's own flash ID.
    return record_identity(identity + STOCK_RECORD_TABLE) + STOCK_RECORD_TABLE


def record_path(state_dir, identity):
    return state_dir / f"{sha256(identity).hexdigest()}.bin"


def write_private_file(path, *parts):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as scratch:
        temporary = Path(scratch.name)
        try:
            for part in parts:
                scratch.write(part)
            scratch.flush()
            os.fsync(scratch.fileno())
            os.replace(temporary, path)
            directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            temporary.unlink(missing_ok=True)


def save_record(state_dir, record):
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = record_path(state_dir, record_identity(record))
    write_private_file(path, record)
    return path


def load_update(path):
    package = path.read_bytes()
    application, _, cabinets, _ = sections(package)
    slot = package[application]
    try:
        require(slot.startswith(SLOT_HEADER), "unexpected OpenGP100 slot header")
        validate_trampoline(slot[SLOT_HEADER_SIZE:])
    except ValueError as error:
        raise ValueError(
            "This package does not contain a supported OpenGP100 application. "
            "Select an OpenGP100 update package, or use Restore Valeton Firmware for the original package."
        ) from error
    schema = read_slot_schema(slot)
    user_backup.codec_for(schema)
    return slot, package[cabinets], schema


def load_valeton_update(path):
    package = path.read_bytes()
    require(sha256(package).hexdigest() == STOCK_PACKAGE_SHA256,
            f"Choose the original Valeton v2.1 package {STOCK_PACKAGE_NAME}.")
    application, _, cabinets, factory_presets = sections(package)
    return package[application], package[cabinets], package[factory_presets]


def read_opengp100_device_record(midi):
    reply = vendor_reply(midi, READ_RECORD, 0x11)
    require(len(reply) == 145 and reply[0] == 1,
            "OpenGP100 could not export its device record. The stock bootloader and recovery are required.")
    return decode(reply[1:17]) + reply[17:]


def start_recovery(device, state_dir, record, log):
    with Midi(device) as midi:
        if device.is_opengp100:
            if record is None:
                record = read_opengp100_device_record(midi)
            save_record(state_dir, record)
            try:
                reply = vendor_reply(midi, ENTER_RECOVERY)
            except OSError as e:
                if e.errno != errno.ENODEV:
                    raise
                reply = b"\x01"            # it restarted into recovery before its reply was read
            require(reply != b"\x02", "Save or discard preset edits before updating")
            require(reply == b"\x01", "OpenGP100 could not enter Valeton recovery")
        elif device.is_stock:
            midi.send(vendor_message(STOCK_ENTER_RECOVERY))
            # The vendor command has no acknowledgement. Allow its queued USB write to drain.
            time.sleep(0.25)
        else:
            raise ValueError(f"unrecognized firmware product {device.product!r}")
    log("Waiting for Valeton recovery")
    return wait_for_device(device, RECOVERY_PID), record


def check_recovery(midi):
    reply = recovery_reply(midi, 1)
    require(len(reply) == 20 and reply.startswith(b"GP100\0") and
            decode(reply[-2:]) == b"\x5a", "unsupported Valeton recovery version")
    identity = decode(recovery_reply(midi, 7))
    require(len(identity) == 8 and identity not in (bytes(8), b"\xff" * 8),
            "invalid flash chip ID from recovery")
    return identity


def expect_ack(midi, operation, data=b"", timeout=5):
    reply = midi.exchange(recovery_message(operation, data), lambda x: x in (ACK, NAK), timeout)
    if reply == NAK:
        raise ValueError(f"recovery rejected command {operation:#04x}")


def begin_transfer(midi, destination, name, size, address, limit):
    padded_size = ((size + SECTOR_BYTES - 1) // SECTOR_BYTES) * SECTOR_BYTES
    require(size > 0 and address + padded_size <= limit,
            f"{name} would overlap a protected flash region")
    count = padded_size // PACKET_BYTES
    require(recovery_reply(midi, 0x7f, bytes([destination])) == bytes([destination]),
            f"could not select {name} for transfer")
    expect_ack(midi, 2, encode(struct.pack(">II", padded_size, count)), timeout=10)
    return padded_size, count


def transfer(midi, destination, name, payload, address, limit, log):
    padded_size, count = begin_transfer(midi, destination, name, len(payload), address, limit)
    # Recovery can leave a partial sector unflushed when the last packet crosses
    # a sector boundary. End the transfer on a whole sector with erased padding.
    payload = payload.ljust(padded_size, b"\xff")
    for i in range(count):
        chunk = payload[i * PACKET_BYTES:(i + 1) * PACKET_BYTES]
        nibbles = encode(chunk)
        expect_ack(midi, 4, bytes([i & 127]) + nibbles + NIBBLES[sum(nibbles) % 256])
        if i == 0 or (i + 1) % 2048 == 0 or i + 1 == count:
            log(f"{name}: {i + 1}/{count} packets")
    expect_ack(midi, 5)


def program_recovery(device, application, cabinets, record, log, factory_presets=None):
    with Midi(device) as midi:
        require(check_recovery(midi) == record_identity(record),
                "device record belongs to a different pedal")
        # An interrupted transfer has no resumable offset. Reset its packet counters first.
        require(recovery_reply(midi, 6) == b"", "recovery did not cancel its previous transfer")
        transfer(midi, 0, "Application", application, 0x080000, 0x680000, log)
        transfer(midi, 1, "Factory cabinets", cabinets, 0x680000, 0x6c0000, log)
        if factory_presets is not None:
            transfer(midi, 2, "Factory presets", factory_presets, 0x700000, 0x778000, log)
        expect_ack(midi, 8, encode(record[:8]) + record[8:], timeout=10)
        log("Device record restored and accepted by recovery")
        midi.send(recovery_message(9))
        time.sleep(0.25)


def program_with_reconnect(device, application, cabinets, record, log, factory_presets=None):
    try:
        program_recovery(device, application, cabinets, record, log, factory_presets)
    except OSError as error:
        if error.errno not in (errno.ENODEV, errno.ENOENT, errno.EIO, errno.EPIPE):
            raise
        log("USB disconnected. Waiting for recovery to reconnect.")
        device = wait_for_device(device, RECOVERY_PID, settle=3)
        log("Starting the transfer again from packet zero")
        program_recovery(device, application, cabinets, record, log, factory_presets)
    return device


def install_plan_path(state_dir, identity):
    return record_path(state_dir, identity).with_suffix(".install.json")


def save_install_plan(path, package_hash, migration):
    plan = {"package": package_hash, "backup": migration.name if migration is not None else None}
    write_private_file(path, json.dumps(plan).encode("utf-8"))


def resume_install_plan(path, package_hash, target_schema):
    try:
        plan = json.loads(path.read_text())
        require(plan["package"] == package_hash, "Resume with the same OpenGP100 update package.")
        filename = plan["backup"]
        if filename is None:
            return None
        require(Path(filename).name == filename, "Invalid migration backup name in the install plan.")
        backup = path.parent / filename
        user_backup.restore_image(user_backup.open_backup(backup), target_schema)
        return backup
    except (KeyError, TypeError) as error:
        raise ValueError("Invalid saved OpenGP100 install plan.") from error


def install(path, port, state_dir, supplied_record=None, stock_recovery=False, log=print):
    application, cabinets, target_schema = load_update(path)
    devices = discover(port)
    require(len(devices) == 1, "connect one GP-100 or select its USB port with --port")
    device, = devices
    from_stock = device.is_stock
    from_recovery = device.is_recovery
    package_hash = sha256(application + cabinets).hexdigest()
    record = supplied_record.read_bytes() if supplied_record else None
    if record is not None:
        record_identity(record)
    log(f"GP-100 at {device.port} ({device.product}, USB {device.pid})")
    migration = prepare_migration(device, target_schema, state_dir, log) if device.is_opengp100 else None
    if device.is_opengp100:
        with Midi(device) as midi:
            actual_record = read_opengp100_device_record(midi)
        require(record is None or record_identity(record) == record_identity(actual_record),
                "The supplied device record belongs to another pedal.")
        record = actual_record
        save_record(state_dir, record)
        save_install_plan(install_plan_path(state_dir, record_identity(record)), package_hash, migration)
    if not device.is_recovery:
        device, record = start_recovery(device, state_dir, record, log)
    with Midi(device) as midi:
        identity = check_recovery(midi)
    plan_path = install_plan_path(state_dir, identity)
    if from_recovery:
        if plan_path.is_file():
            migration = resume_install_plan(plan_path, package_hash, target_schema)
        elif not stock_recovery:
            require(all(user_backup.reads_in_place(schema, target_schema) for schema in user_backup.CODECS),
                    "Start in OpenGP100 normal mode so the updater can check the installed user-data schema.")
    if record is None:
        stored = record_path(state_dir, identity)
        if stored.is_file():
            record = stored.read_bytes()
        elif from_stock or stock_recovery:
            record = make_stock_record(identity)
        else:
            raise ValueError(
                "No saved device record. Start from OpenGP100 normal mode, supply --record, "
                "or use --stock-recovery for a pedal that was running Valeton firmware")
    require(record_identity(record) == identity, "device record belongs to a different pedal")
    save_record(state_dir, record)
    if not plan_path.is_file() or from_stock:
        save_install_plan(plan_path, package_hash, migration)
    device = program_with_reconnect(device, application, cabinets, record, log)
    updated = wait_for_device(device, NORMAL_PID, "OpenGP100")
    with Midi(updated) as midi:
        reply = vendor_reply(midi, READ_RECORD, 0x11)
        require(reply == b"\x01" + encode(record[:8]) + record[8:],
                "OpenGP100 booted but the device-record readback did not match")
    log("OpenGP100 booted and device-record readback matched")
    if migration is not None:
        updated = restore_user_data(migration, updated.port, state_dir, log, expected_schema=target_schema)
    plan_path.unlink(missing_ok=True)
    return updated


def erase_user_data(device, log):
    with Midi(device) as midi:
        reply = vendor_reply(midi, ERASE_USER_DATA, data=b"WIPE")
        require(reply == b"\x01", "OpenGP100 declined the user-data erase request")
    log("Erasing user data")
    wait_for_device(device, NORMAL_PID, "OpenGP100", timeout=60)
    log("User-data erase finished and OpenGP100 rebooted")


def user_data_device(port):
    devices = discover(port)
    require(len(devices) == 1, "Connect one OpenGP100 pedal or select its USB port with --port.")
    device, = devices
    require(device.is_opengp100, "Run OpenGP100 in normal mode to back up or restore user data.")
    return device


def begin_user_backup(midi):
    try:
        reply = vendor_reply(midi, USER_BACKUP_BEGIN)
    except TimeoutError as error:
        raise ValueError("No backup response. Install a current OpenGP100 build and try again.") from error
    require(reply != b"\x02", "Save or discard preset edits before backing up user data.")
    require(len(reply) >= 14 and reply[0] == 1, "The pedal did not provide a user-data snapshot.")
    schema = reply[1]
    sectors = user_backup.codec_for(schema).SECTORS
    require(len(reply) == 14 + (sectors + 6) // 7
            and int.from_bytes(decode(reply[2:6]), "little") == sectors,
            "The pedal uses an unsupported user-data layout.")
    return schema, int.from_bytes(decode(reply[6:14]), "little"), reply[14:]


def read_user_data(midi, log, snapshot=None):
    schema, expected_crc, bitmap = begin_user_backup(midi) if snapshot is None else snapshot
    sectors = user_backup.codec_for(schema).SECTORS
    log("Reading saved user data")
    image = bytearray(b"\xff" * (sectors * SECTOR_BYTES))
    chunks_per_sector = SECTOR_BYTES // USER_CHUNK_BYTES
    try:
        for sector in range(sectors):
            if not bitmap[sector // 7] & (1 << (sector % 7)):
                continue
            for index in range(sector * chunks_per_sector, (sector + 1) * chunks_per_sector):
                token = encode(index.to_bytes(2, "little"))
                reply = vendor_reply(midi, USER_BACKUP_CHUNK, data=token)
                require(len(reply) == 5 + 2 * USER_CHUNK_BYTES and reply[:5] == b"\x01" + token,
                        "The pedal returned an invalid backup block.")
                start = index * USER_CHUNK_BYTES
                image[start:start + USER_CHUNK_BYTES] = decode(reply[5:])
        require(crc32(image) == expected_crc, "Backup checksum does not match the pedal.")
    finally:
        close_user_transfer(midi)
    log("User data read and checksum verified")
    return schema, image


def close_user_transfer(midi):
    try:
        vendor_reply(midi, USER_TRANSFER_CLOSE, timeout=1)
    except OSError:
        # The firmware also releases incomplete restore staging after a timeout.
        pass


def write_user_backup(path, image, schema):
    write_private_file(path, user_backup.create_backup(image, schema))


def create_safety_backup(state_dir, prefix, image, schema):
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    path = state_dir / f"{prefix}-{timestamp}{USER_BACKUP_EXTENSION}"
    write_user_backup(path, image, schema)
    return path


def prepare_migration(device, target_schema, state_dir, log):
    with Midi(device) as midi:
        snapshot = begin_user_backup(midi)
        source_schema = snapshot[0]
        in_place = user_backup.reads_in_place(source_schema, target_schema)
        if source_schema == target_schema or source_schema > target_schema and not in_place:
            close_user_transfer(midi)
            require(source_schema == target_schema,
                    "This update would downgrade the user-data schema. Export your data and use a compatible firmware package.")
            return None
        source_schema, image = read_user_data(midi, log, snapshot)
    path = create_safety_backup(state_dir, "before-migration", image, source_schema)
    log(f"Saved user-data migration backup to {path}")
    if in_place:
        if source_schema > target_schema:
            log("The version you install shows presets P01 to P99. P100 and up stay on the pedal for a newer version.")
        return None
    user_backup.restore_image(user_backup.open_backup(path), target_schema)
    return path


def backup_user_data(path, port, log):
    with Midi(user_data_device(port)) as midi:
        schema, image = read_user_data(midi, log)
    write_user_backup(path, image, schema)
    log(f"Saved user data to {path}")


def apply_user_image(midi, current, image, log):
    checksums = encode(struct.pack("<II", crc32(current), crc32(image)))
    reply = vendor_reply(midi, USER_RESTORE_BEGIN, data=b"REST" + checksums)
    require(reply != b"\x03", "The pedal data changed during preparation. Start again.")
    require(reply == b"\x01", "The pedal is busy. Save or discard edits and try again.")
    try:
        for offset in range(0, len(image), USER_CHUNK_BYTES):
            chunk = image[offset:offset + USER_CHUNK_BYTES]
            if chunk == b"\xff" * USER_CHUNK_BYTES:
                continue
            token = encode((offset // USER_CHUNK_BYTES).to_bytes(2, "little"))
            reply = vendor_reply(midi, USER_RESTORE_CHUNK, data=token + encode(chunk))
            require(reply == b"\x01" + token, "The pedal rejected a restore block.")
    except (OSError, ValueError, KeyboardInterrupt):
        close_user_transfer(midi)
        raise
    log("Applying user data. Keep the pedal powered.")
    reply = vendor_reply(midi, USER_RESTORE_APPLY, timeout=90)
    require(reply == b"\x01", "The pedal could not apply the user data.")


def restore_user_data(path, port, state_dir, log, expected_schema=None):
    content = user_backup.open_backup(path)
    device = user_data_device(port)
    with Midi(device) as midi:
        schema, current = read_user_data(midi, log)
        require(expected_schema is None or schema == expected_schema,
                "The running firmware reports a different schema from the update package.")
        image = user_backup.restore_image(content, schema)
        if user_backup.codec_for(schema).decode_image(current) == content:
            log("The pedal already matches this backup")
            return device
        safety_backup = create_safety_backup(state_dir, "before-restore", current, schema)
        log(f"Saved current user data to {safety_backup}")
        log("Uploading verified backup")
        apply_user_image(midi, current, image, log)
    updated = wait_for_device(device, NORMAL_PID, "OpenGP100")
    with Midi(updated) as midi:
        restored_schema, restored = read_user_data(midi, log)
    require(restored_schema == schema and user_backup.codec_for(schema).decode_image(restored) == content,
            f"Restore readback differs. The original data is saved in {safety_backup}.")
    log("User data restored and verified after reboot")
    return updated


def restore_valeton_firmware(path, port, state_dir, log=print):
    application, cabinets, presets = load_valeton_update(path)
    device = user_data_device(port)
    log(VALETON_ERASE_WARNING)
    with Midi(device) as midi:
        record = read_opengp100_device_record(midi)
        save_record(state_dir, record)
        schema, current = read_user_data(midi, log)
        erased = b"\xff" * len(current)
        if current != erased:
            log("Erasing all user data")
            apply_user_image(midi, current, erased, log)
    if current != erased:
        device = wait_for_device(device, NORMAL_PID, "OpenGP100")
        with Midi(device) as midi:
            require(read_opengp100_device_record(midi) == record,
                    "The pedal changed while user data was being erased.")
            require(read_user_data(midi, log) == (schema, erased),
                    "User-data erase could not be verified. Valeton firmware transfer was stopped.")
    log("Verified that the user-data sectors are erased")
    install_plan_path(state_dir, record_identity(record)).unlink(missing_ok=True)
    device, _ = start_recovery(device, state_dir, record, log)
    with Midi(device) as midi:
        require(check_recovery(midi) == record_identity(record),
                "The pedal changed before the firmware transfer.")
        require(recovery_reply(midi, 6) == b"", "Recovery could not cancel its previous transfer.")
        # An application start clears the device record. Reboot before sending
        # data so the bootloader starts a clean recovery session.
        begin_transfer(midi, 0, "Application", len(application), 0x080000, 0x680000)
        midi.send(recovery_message(9))
        time.sleep(0.25)
    log("Restarting the pedal into Valeton recovery")
    device = wait_for_device(device, RECOVERY_PID, settle=3)
    device = program_with_reconnect(device, application, cabinets, record, log, factory_presets=presets)
    stock = wait_for_device(device, NORMAL_PID, STOCK_PRODUCT)
    log("Valeton v2.1 booted")
    return stock


def show_gui(state_dir, port, initial_package=None):
    import queue
    from threading import Thread
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("OpenGP100 Updater")
    root.minsize(570, 330)
    frame = ttk.Frame(root, padding=16)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(5, weight=1)
    version_file = SOURCE_DIR / "VERSION"
    if initial_package is None and version_file.is_file():
        version = version_file.read_text(encoding="ascii").strip()
        package = SOURCE_DIR / "build" / f"OpenGP100-v{version}-stock-update.bin"
        if package.is_file():
            initial_package = package
    selected = tk.StringVar(value=str(initial_package) if initial_package else "")
    erase = tk.BooleanVar(value=False)
    events = queue.Queue()

    ttk.Label(frame, text="OpenGP100 update package").grid(row=0, column=0, sticky="w")
    entry = ttk.Entry(frame, textvariable=selected)
    entry.grid(row=1, column=0, sticky="ew", pady=(4, 12))

    def browse():
        current_path = selected.get().strip()
        folder = Path(current_path).expanduser().parent if current_path else Path.home()
        path = filedialog.askopenfilename(
            initialdir=folder, filetypes=[("Firmware package", "*.bin")])
        if path:
            selected.set(path)

    browse_button = ttk.Button(frame, text="Browse…", command=browse)
    browse_button.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=(4, 12))
    erase_box = ttk.Checkbutton(frame, text="Erase all user data after updating", variable=erase)
    erase_box.grid(row=2, column=0, columnspan=2, sticky="w")
    output = tk.Text(frame, height=10, width=60, state="disabled", wrap="word")
    output.grid(row=5, column=0, columnspan=2, sticky="nsew", pady=(10, 0))

    def update_controls(active):
        for widget in (entry, browse_button, erase_box, install_button,
                       backup_button, restore_button, valeton_button):
            widget.configure(state="disabled" if active else "normal")
        root.protocol("WM_DELETE_WINDOW", (lambda: None) if active else root.destroy)

    def run_update(package, wipe):
        device = install(package, port, state_dir, log=events.put)
        if wipe:
            erase_user_data(device, events.put)

    def run_task(task, args):
        try:
            task(*args)
        except (OSError, ValueError) as error:
            events.put(str(error))
        finally:
            events.put(None)

    def start_task(task, *args):
        update_controls(True)
        Thread(target=run_task, args=(task, args), daemon=True).start()

    def start():
        package = selected.get().strip()
        if not package:
            messagebox.showerror("Select a package", "Choose an OpenGP100 update package.")
            return
        wipe = erase.get()
        if wipe and not messagebox.askyesno(
                "Erase user data", "Delete all user presets, settings and expression calibration?"):
            return
        start_task(run_update, Path(package), wipe)

    backup_types = [("OpenGP100 user-data backup", "*" + USER_BACKUP_EXTENSION)]

    def choose_backup():
        path = filedialog.asksaveasfilename(
            filetypes=backup_types, defaultextension=USER_BACKUP_EXTENSION,
            initialfile="OpenGP100-" + datetime.now().strftime("%Y-%m-%d") + USER_BACKUP_EXTENSION)
        if path:
            start_task(backup_user_data, Path(path), port, events.put)

    def choose_restore():
        path = filedialog.askopenfilename(filetypes=backup_types)
        if path and messagebox.askyesno(
                "Restore user data",
                "Replace the pedal’s user data with this backup? A copy of the current data will be saved first."):
            start_task(restore_user_data, Path(path), port, state_dir, events.put)

    def choose_valeton():
        firmware_dir = Path(__file__).resolve().parents[2] / "firmware"
        path = filedialog.askopenfilename(
            initialdir=firmware_dir if firmware_dir.is_dir() else Path.home(),
            initialfile=STOCK_PACKAGE_NAME,
            filetypes=[("Valeton firmware package", "*.bin")])
        if path and messagebox.askyesno(
                "Restore Valeton Firmware",
                VALETON_ERASE_WARNING + "\n\nRestore original Valeton v2.1 firmware?",
                icon="warning", default="no"):
            start_task(restore_valeton_firmware, Path(path), port, state_dir, events.put)

    def show_events():
        while not events.empty():
            message = events.get_nowait()
            if message is None:
                update_controls(False)
                continue
            output.configure(state="normal")
            output.insert("end", message + "\n")
            output.see("end")
            output.configure(state="disabled")
        root.after(100, show_events)

    install_button = ttk.Button(frame, text="Enter Recovery and Install", command=start)
    install_button.grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))
    user_data_buttons = ttk.Frame(frame)
    user_data_buttons.grid(row=4, column=0, columnspan=2, sticky="w", pady=(10, 0))
    backup_button = ttk.Button(user_data_buttons, text="Back Up User Data", command=choose_backup)
    restore_button = ttk.Button(user_data_buttons, text="Restore User Data", command=choose_restore)
    valeton_button = ttk.Button(user_data_buttons, text="Restore Valeton Firmware", command=choose_valeton)
    backup_button.pack(side="left", padx=(0, 8))
    restore_button.pack(side="left", padx=(0, 8))
    valeton_button.pack(side="left")
    root.after(100, show_events)
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, nargs="?", help="OpenGP100 FRMW package")
    parser.add_argument("--port", help="physical USB port from --list")
    parser.add_argument("--record", type=Path, help="known 136-byte record from this pedal")
    parser.add_argument("--stock-recovery", action="store_true",
                        help="use the Valeton record format if a stock pedal is already in recovery")
    parser.add_argument("--erase-user-data", action="store_true",
                        help="erase presets, settings, and calibration after successful installation")
    parser.add_argument("--confirm-erase-user-data", action="store_true",
                        help="confirm the mandatory erase for --restore-valeton")
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument("--list", action="store_true", help="show connected GP-100 ports")
    operation.add_argument("--gui", action="store_true", help="open the desktop updater")
    operation.add_argument("--backup", type=Path, help="save OpenGP100 user data to a file")
    operation.add_argument("--restore", type=Path, help="restore OpenGP100 user data from a file")
    operation.add_argument("--restore-valeton", type=Path,
                           help="restore original Valeton v2.1 firmware and wipe all user data")
    args = parser.parse_args()
    if args.restore_valeton is not None and not args.confirm_erase_user_data:
        parser.error(VALETON_ERASE_WARNING + " Pass --confirm-erase-user-data to proceed.")
    if args.confirm_erase_user_data and args.restore_valeton is None:
        parser.error("--confirm-erase-user-data requires --restore-valeton")
    if args.list:
        for device in discover(args.port):
            print(f"{device.port} {device.pid} {device.product} {device.midi}")
        return
    state_root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    state_dir = state_root / "opengp100"
    if args.gui:
        show_gui(state_dir, args.port, args.package)
        return
    file_operation = args.backup is not None or args.restore is not None or args.restore_valeton is not None
    if args.package is None and not file_operation:
        parser.error("an OpenGP100 update package is required")
    if args.package is not None and file_operation:
        parser.error("a positional OpenGP100 update package cannot be combined with a backup or restore")
    try:
        def log(message):
            print(message, flush=True)

        if args.backup is not None:
            backup_user_data(args.backup, args.port, log)
        elif args.restore is not None:
            restore_user_data(args.restore, args.port, state_dir, log)
        elif args.restore_valeton is not None:
            restore_valeton_firmware(args.restore_valeton, args.port, state_dir, log)
        else:
            device = install(args.package, args.port, state_dir, args.record, args.stock_recovery, log)
            if args.erase_user_data:
                erase_user_data(device, log)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Operation stopped. {error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Operation interrupted.\n")


if __name__ == "__main__":
    main()
