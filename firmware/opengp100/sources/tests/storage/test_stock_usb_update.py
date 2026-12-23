"""Exercise stock recovery's sector and packet boundaries without a pedal."""

from pathlib import Path
import errno
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import stock_usb_update as update
import user_backup
import user_data_v1 as schema1
import user_data_v2 as schema2


class Recovery:
    def __init__(self, test, lose_ack=None):
        self.test = test
        self.lose_ack = lose_ack
        self.packets = 0
        self.data = bytearray()
        self.expected_bytes = 0
        self.expected_packets = 0

    def exchange(self, request, matches, timeout):
        opcode = request[3]
        payload = request[4:-1]
        if opcode == 0x7f:
            return request
        if opcode == 2:
            self.expected_bytes, self.expected_packets = struct.unpack(">II", update.decode(payload))
        elif opcode == 4:
            self.test.assertEqual(payload[0], self.packets % 128)
            self.test.assertEqual(update.decode(payload[-2:]), bytes([sum(payload[1:-2]) % 256]))
            self.data.extend(update.decode(payload[1:-2]))
            self.packets += 1
            if self.packets == self.lose_ack:
                raise TimeoutError("lost acknowledgement")
        elif opcode == 5:
            self.test.assertEqual(self.packets, self.expected_packets)
            self.test.assertEqual(len(self.data), self.expected_bytes)
            self.test.assertEqual(len(self.data) % update.SECTOR_BYTES, 0)
        else:
            self.test.fail(f"unexpected transfer opcode {opcode}")
        self.test.assertTrue(matches(update.ACK))
        return update.ACK


class StockUpdateTest(unittest.TestCase):
    def send(self, recovery, data, limit=0x680000):
        update.transfer(recovery, 0, "test", data, 0x080000, limit, lambda message: None)

    def test_partial_final_sector_is_padded_and_flushed(self):
        data = bytes(range(256)) * 16 + b"x"
        recovery = Recovery(self)
        self.send(recovery, data)
        self.assertEqual(recovery.data, data + b"\xff" * 4095)

    def test_transfer_cannot_write_past_the_protected_boundary(self):
        recovery = Recovery(self)
        with self.assertRaises(ValueError):
            self.send(recovery, bytes(4097), limit=0x081000)
        self.assertEqual(recovery.expected_bytes, 0)

    def test_lost_acknowledgement_does_not_duplicate_a_packet(self):
        data = bytes(4097)
        recovery = Recovery(self, lose_ack=2)
        with self.assertRaises(TimeoutError):
            self.send(recovery, data)
        self.assertEqual(recovery.packets, 2)
        restarted = Recovery(self)
        self.send(restarted, data)
        self.assertEqual(restarted.data[:len(data)], data)

    def test_usb_reconnect_restarts_with_the_same_original_record(self):
        messages = []
        log = messages.append
        failures = [OSError(errno.ENODEV, "USB disconnected"), None]
        with patch.object(update, "program_recovery", side_effect=failures) as program:
            with patch.object(update, "wait_for_device", return_value="new USB endpoint") as wait:
                device = update.program_with_reconnect("original endpoint", b"app", b"cab", b"record", log)
        wait.assert_called_once_with("original endpoint", update.RECOVERY_PID, settle=3)
        self.assertEqual(device, "new USB endpoint")
        self.assertEqual(program.call_count, 2)
        program.assert_called_with(device, b"app", b"cab", b"record", log, None)
        self.assertIn("Starting the transfer again from packet zero", messages)

    def test_valeton_restore_transfers_all_three_sections(self):
        with patch.object(update, "Midi"), \
             patch.object(update, "check_recovery", return_value=b"id"), \
             patch.object(update, "record_identity", return_value=b"id"), \
             patch.object(update, "recovery_reply", return_value=b""), \
             patch.object(update, "expect_ack"), \
             patch.object(update, "transfer") as transfer, \
             patch.object(update.time, "sleep"):
            update.program_recovery("device", b"app", b"cab", bytes(136), list().append, b"presets")
        destinations = [(call.args[1], call.args[3], call.args[4], call.args[5])
                        for call in transfer.call_args_list]
        self.assertEqual(destinations, [
            (0, b"app", 0x080000, 0x680000),
            (1, b"cab", 0x680000, 0x6c0000),
            (2, b"presets", 0x700000, 0x778000),
        ])

    def test_valeton_restore_stops_on_unverified_erase(self):
        current = b"x" * schema1.IMAGE_BYTES
        with patch.object(update, "load_valeton_update", return_value=(b"app", b"cab", b"preset")), \
             patch.object(update, "user_data_device"), \
             patch.object(update, "Midi"), \
             patch.object(update, "read_opengp100_device_record", return_value=b"record"), \
             patch.object(update, "save_record"), \
             patch.object(update, "read_user_data", side_effect=[(1, current), (1, current)]), \
             patch.object(update, "apply_user_image") as erase, \
             patch.object(update, "wait_for_device"), \
             patch.object(update, "start_recovery") as start:
            with self.assertRaisesRegex(ValueError, "erase could not be verified"):
                update.restore_valeton_firmware("package", None, None, list().append)
        erase.assert_called_once()
        self.assertEqual(erase.call_args.args[2], b"\xff" * schema1.IMAGE_BYTES)
        start.assert_not_called()

    def test_settings_backup_keeps_inactive_usb_limit(self):
        image = bytearray(b"\xff" * schema1.IMAGE_BYTES)
        schema1.write(image, schema1.SETTINGS_STORE, schema1.committed(bytes(0x90), b"OGS3"))
        settings = schema1.decode_settings(image)
        self.assertNotIn("dsp_limits", settings)
        settings["dsp_limits"] = [61, 30, 1]
        schema1.write(image, schema1.SETTINGS_STORE, schema1.encode_settings(settings))
        self.assertEqual(schema1.decode_settings(image), settings)

    def test_user_backup_round_trip_and_corruption(self):
        empty = b"\xff" * schema1.IMAGE_BYTES
        state, assets = schema1.decode_image(empty)
        state["preset_order"][:2] = [1, 0]
        state["expression_calibration"] = {"heel": 12, "toe": 221, "trigger": 243}
        state["cabinets"] = [{"slot": 2, "name": "Test IR", "metadata": "00" * 16}]
        assets["cabinets/2.q23"] = bytes(range(256)) * 16
        image = schema1.encode_image(state, assets)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "pedal.ogpbackup"
            update.write_user_backup(path, image, 1)
            content = user_backup.open_backup(path)
            self.assertEqual(content, (state, assets))
            self.assertEqual(user_backup.restore_image(content, 1), image)
            with ZipFile(path) as archive:
                manifest = archive.read("manifest.json")
            original = path.read_bytes()
            path.write_bytes(original[:-22])
            with self.assertRaisesRegex(ValueError, "valid portable"):
                user_backup.open_backup(path)
            with ZipFile(path, "w") as archive:
                archive.writestr("manifest.json", manifest)
                archive.writestr("cabinets/2.q23", bytes(4096))
            with self.assertRaisesRegex(ValueError, "damaged binary asset"):
                user_backup.open_backup(path)

    def test_user_backup_reads_only_nonempty_sectors(self):
        image = bytearray(b"\xff" * schema1.IMAGE_BYTES)
        image[2 * update.SECTOR_BYTES] = 0
        bitmap = bytes([4]) + bytes((schema1.SECTORS + 6) // 7 - 1)
        checksum = update.encode(struct.pack("<I", update.crc32(image)))

        def reply(midi, address, data=b"", **kwargs):
            if address == update.USER_BACKUP_BEGIN:
                return b"\x01\x01" + update.encode(struct.pack("<H", schema1.SECTORS)) + checksum + bitmap
            if address == update.USER_TRANSFER_CLOSE:
                return b"\x01"
            self.assertEqual(address, update.USER_BACKUP_CHUNK)
            offset = int.from_bytes(update.decode(data), "little") * update.USER_CHUNK_BYTES
            self.assertEqual(offset // update.SECTOR_BYTES, 2)
            return b"\x01" + data + update.encode(image[offset:offset + update.USER_CHUNK_BYTES])

        with patch.object(update, "vendor_reply", side_effect=reply) as exchange:
            self.assertEqual(update.read_user_data(object(), list().append), (1, image))
        self.assertEqual(exchange.call_count, 2 + update.SECTOR_BYTES // update.USER_CHUNK_BYTES)

    def test_forward_upgrade_prepares_a_portable_backup_before_install(self):
        empty = b"\xff" * schema1.IMAGE_BYTES
        with TemporaryDirectory() as directory, patch.dict(user_backup.CODECS, {3: schema1}), \
             patch.object(update, "Midi"), patch.object(update, "begin_user_backup", return_value=(1, 0, b"")), \
             patch.object(update, "read_user_data", return_value=(1, empty)):
            backup = update.prepare_migration("device", 3, Path(directory), list().append)
            self.assertEqual(user_backup.restore_image(user_backup.open_backup(backup), 3), empty)
            plan = Path(directory) / "install.json"
            update.save_install_plan(plan, "package", backup)
            self.assertEqual(update.resume_install_plan(plan, "package", 3), backup)
            with self.assertRaisesRegex(ValueError, "same OpenGP100 update package"):
                update.resume_install_plan(plan, "different-package", 3)

    def test_downgrade_is_blocked_before_recovery(self):
        with patch.object(update, "Midi"), patch.object(update, "close_user_transfer"), \
             patch.object(update, "begin_user_backup", return_value=(3, 0, b"")):
            with self.assertRaisesRegex(ValueError, "would downgrade"):
                update.prepare_migration("device", 1, None, list().append)

    def test_schemas_1_and_2_keep_the_data_where_it_is(self):
        for source, target in ((1, 2), (2, 1)):
            empty = b"\xff" * user_backup.codec_for(source).IMAGE_BYTES
            with TemporaryDirectory() as directory, patch.object(update, "Midi"), \
                 patch.object(update, "begin_user_backup", return_value=(source, 0, b"")), \
                 patch.object(update, "read_user_data", return_value=(source, empty)):
                self.assertIsNone(update.prepare_migration("device", target, Path(directory), list().append))
                saved, = Path(directory).glob("before-migration-*")
                self.assertEqual(user_backup.restore_image(user_backup.open_backup(saved), source), empty)

    def test_schema_2_backup(self):
        state, assets = schema1.decode_image(b"\xff" * schema1.IMAGE_BYTES)
        record = bytearray(schema1.PRESET_PAYLOAD)
        record[14], record[0x308:0x30a] = 1, b"OG"
        preset = schema1.decode_preset(schema1.append_crc(record), 0)
        state["presets"] = [{**preset, "slot": slot, "name": f"Slot {slot}"} for slot in range(99)]
        state["preset_order"][:2] = [1, 0]
        state["cabinets"] = [{"slot": 19, "name": "Test IR", "metadata": "00" * 16}]
        state["amps"] = [{"slot": 4, "descriptor": {"present": True, "metadata": "11" * 32}}]
        assets.update({"cabinets/19.q23": bytes(4096), "amps/4.model": bytes(8192)})
        old = schema1.encode_image(state, assets)
        # What schema 1 left on the pedal, with Valeton's presets still in the new sectors, reads the same.
        split = 167 * update.SECTOR_BYTES
        found = old[:split] + b"\x5a" * (50 * update.SECTOR_BYTES) + old[split:]
        self.assertEqual(schema2.decode_image(found), (state, assets))
        self.assertEqual(user_backup.restore_image((state, assets), 1), old)
        image = user_backup.restore_image((state, assets), 2)
        self.assertEqual(image, old[:split] + b"\xff" * (50 * update.SECTOR_BYTES) + old[split:])
        for slot in range(99, 198):
            state["presets"].append({**preset, "slot": slot, "name": f"Slot {slot}"})
        image = user_backup.restore_image((state, assets), 2)
        self.assertEqual(schema2.decode_image(image), (state, assets))
        state["preset_order"] = list(reversed(range(198)))
        image = user_backup.restore_image((state, assets), 2)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "pedal.ogpbackup"
            update.write_user_backup(path, image, 2)
            self.assertEqual(user_backup.open_backup(path), (state, assets))
        with self.assertRaisesRegex(ValueError, "preset slot"):
            user_backup.restore_image((state, assets), 1)

if __name__ == "__main__":
    unittest.main()
