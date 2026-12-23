"""A fake OpenGP100 that follows the OG edit protocol on a real-layout preset record (same rules as vendor_sysex_og_edit.c)."""
import struct
import sys
from pathlib import Path

from gp100mods.editor import model
from gp100mods.editor import protocol as P

sys.path.append(str(Path(__file__).resolve().parents[1] / "firmware/opengp100/sources/tools"))
import user_data_v1  # noqa: E402  (the packed block layout of chains longer than 8)


def read_chain(record):
    """The blocks in signal order: {"id", "family", "flags", "alg", "values" (15 floats)}."""
    if record[14] == 2:
        blocks = model._packed_blocks(bytes(record))
    else:
        blocks = model._fixed_blocks(bytes(record))
    return [dict(id=i, family=f, flags=fl, alg=a, values=list(v)) for i, f, fl, a, v in blocks]


def write_chain(record, blocks):
    """Stores them the way the firmware does: 8 or fewer in their fixed places (ids kept, unless the chain was packed: then
    they become 0, 1, 2 ...), more of them packed. Returns False if they do not fit."""
    was_packed = record[14] == 2
    linked = record[model.EXP_START] == model.EXP_TAG
    if len(blocks) <= model.SHORT_CHAIN:
        if was_packed:
            for new, b in enumerate(blocks):
                if linked and record[model.EXP_START + 1] == b["id"]:
                    record[model.EXP_START + 1], linked = new, False
                b["id"] = new
        area = bytearray(model.EXP_START - model.PACKED_START)
        for position, b in enumerate(blocks):
            area[position] = b["id"]
            o = model.BLOCK_START - model.PACKED_START + model.BLOCK_SIZE * b["id"]
            struct.pack_into("<2B2xI15f", area, o, b["family"] + 1, b["flags"], b["alg"], *b["values"])
        record[14] = 1
    else:
        area = bytearray()
        for b in blocks:
            bits = [struct.unpack("<I", struct.pack("<f", v))[0] for v in b["values"]]
            area += user_data_v1.pack_block(b["family"], b["flags"], b["id"], b["alg"], bits)
        if len(area) > model.EXP_START - model.PACKED_START:
            return False
        area = area.ljust(model.EXP_START - model.PACKED_START, b"\0")
        record[14] = 2
    record[15] = len(blocks)
    record[model.PACKED_START:model.EXP_START] = area
    return True


def make_record(name, blocks, cat=None):
    """blocks: list of (family, algorithm id, enabled, {slot: value}) in signal order; block ids are 0, 1, 2 ..."""
    r = bytearray(model.RECORD_BYTES)
    r[2:2 + len(name)] = name.encode()
    r[14] = 1
    assert write_chain(r, [dict(id=i, family=family, flags=int(enabled), alg=algorithm_id,
                                values=[float(values.get(slot, 0.0)) for slot in range(15)])
                           for i, (family, algorithm_id, enabled, values) in enumerate(blocks)])
    struct.pack_into("<HH", r, 0x272, 120, 50)
    r[0x308:0x30A] = b"OG"
    return bytes(r)


class FakeOg:
    def __init__(self, presets=None):
        self.cat = model.catalog()
        muff = next(e for e in self.cat.effects(1) if e.name == "Muff")
        amp = self.cat.effects(2)[0]
        self.stored = presets or [make_record("WAH", [(1, muff.id, True, {0: 99, 1: 50, 2: 45}),
                                                      (2, amp.id, True, {0: 50, 1: 50, 2: 50})])] + [bytes(model.RECORD_BYTES)] * 98
        self.record = bytearray(self.stored[0])
        self.position, self.modified, self.calls, self.protocol, self.cpu_limit = 0, False, [], 5, None
        self.usb_allowed = True
        self.max_blocks = model.MAX_BLOCKS
        self.limits = None
        self.saved_limits = None
        self.load = None                         # (last, peak) cycles out of a budget of 1000, or None = no diagnostics
        self.captures = [None] * 10          # slot -> capture file bytes
        self._stage = None                   # (slot, length, bytearray)
        self.fx_engine = 1                   # the recipe engine the fake firmware runs
        self.fx_slots = [None] * 16          # slot -> recipe blob (protocol 10)
        self._fx_stage = None
        self.fx_usage = {}                   # slot -> positions of presets that use it

    def _block(self, block_id):
        """-> (the chain, the block with this id), or (chain, None)."""
        chain = read_chain(self.record)
        return chain, next((b for b in chain if b["id"] == block_id), None)

    def _capture(self, address, raw):
        """NAM capture commands of protocol 6 (vendor_sysex_og_edit.c)."""
        if address == P.CAPTURE_LIST:
            if len(raw) != 1 or raw[0] >= 10:
                return bytes([1])
            blob = self.captures[raw[0]]
            if blob is None:
                return bytes([0, raw[0], 0]) + bytes(30)
            length, crc = struct.unpack_from("<II", blob, 4)
            return bytes([0, raw[0], 1]) + struct.pack("<HI", length, crc) + blob[44:68]
        if address == P.CAPTURE_BEGIN:
            if len(raw) != 3 or raw[0] >= 10:
                return bytes([1])
            self._stage = (raw[0], struct.unpack("<H", raw[1:])[0], bytearray())
            return bytes([0])
        if address == P.CAPTURE_DATA:
            if self._stage is None or len(raw) < 3 or struct.unpack("<H", raw[:2])[0] != len(self._stage[2]):
                return bytes([1])
            self._stage[2].extend(raw[2:])
            return bytes([0])
        if address == P.CAPTURE_COMMIT:
            if self._stage is None or raw != bytes([self._stage[0]]) or len(self._stage[2]) != self._stage[1]:
                return bytes([1])
            self.captures[raw[0]] = bytes(self._stage[2])
            return bytes([0])
        if address == P.CAPTURE_DELETE:
            if len(raw) != 1 or raw[0] >= 10:
                return bytes([1])
            self.captures[raw[0]] = None
            return bytes([0])
        return bytes([1])

    def _fx_slot(self, address, raw):
        """User effect slot commands of protocol 10 (vendor_sysex_og_edit.c)."""
        from gp100mods import fxbuilder as fx
        def info(slot):
            blob = self.fx_slots[slot]
            if blob is None:
                return bytes([0, slot, 0]) + bytes(2) + bytes([0, 0]) + bytes(13) + bytes([self.fx_engine])
            try:
                rec = fx.parse_blob(blob)
                state, cost, name, ctl = 1, fx.cost_units(rec), rec["name"], len(rec["controls"])
            except fx.RecipeError as e:
                state, cost, name, ctl = (2 if "newer" in str(e) else 3), 1, "", 0
            return bytes([0, slot, state]) + struct.pack("<H", len(blob)) + bytes([cost, ctl]) + name.encode().ljust(13, b"\0") + bytes([self.fx_engine])
        if address == P.FXSLOT_LIST:
            return bytes([1]) if len(raw) != 1 or raw[0] >= 16 else info(raw[0])
        if address == P.FXSLOT_READ:
            if len(raw) != 3 or raw[0] >= 16:
                return bytes([1])
            blob, off = self.fx_slots[raw[0]], struct.unpack("<H", raw[1:])[0]
            head = info(raw[0])[:6]
            return head + (blob[off:off + P.FXSLOT_PIECE] if blob else b"")
        if address == P.FXSLOT_BEGIN:
            if len(raw) != 3 or raw[0] >= 16 or not 16 <= struct.unpack("<H", raw[1:])[0] <= 4096:
                return bytes([1])
            self._fx_stage = (raw[0], struct.unpack("<H", raw[1:])[0], bytearray())
            return bytes([0])
        if address == P.FXSLOT_DATA:
            if self._fx_stage is None or len(raw) < 3 or struct.unpack("<H", raw[:2])[0] > len(self._fx_stage[2]):
                return bytes([1])
            off = struct.unpack("<H", raw[:2])[0]
            self._fx_stage[2][off:off + len(raw) - 2] = raw[2:]
            return bytes([0]) if len(self._fx_stage[2]) <= self._fx_stage[1] else bytes([1])
        if address == P.FXSLOT_COMMIT:
            if self._fx_stage is None or raw != bytes([self._fx_stage[0]]) or len(self._fx_stage[2]) != self._fx_stage[1]:
                return bytes([1])
            try:
                fx.parse_blob(bytes(self._fx_stage[2]))
            except fx.RecipeError:
                return bytes([4])
            self.fx_slots[raw[0]] = bytes(self._fx_stage[2])
            return bytes([0])
        if address == P.FXSLOT_USAGE:
            return bytes([1]) if len(raw) != 1 or raw[0] >= 16 else bytes([0, len(self.fx_usage.get(raw[0], []))] + self.fx_usage.get(raw[0], []))
        if address == P.FXSLOT_DELETE:
            if len(raw) != 1 or raw[0] >= 16:
                return bytes([1])
            self.fx_slots[raw[0]] = None
            return bytes([0])
        return bytes([1])

    # -- Valeton's user cab commands (vendor_sysex_cabinet.c): raw payloads, replies are raw too
    def _cab_setup(self):
        if not hasattr(self, "cab_records"):
            self.cab_records = [b"\xff" * P.CAB_RECORD for _ in range(P.CAB_SLOTS)]
            self.cab_stage, self.cab_next, self.cab_slot, self.cab_rejects = bytearray(), 0, 0, []

    # -- memory dump (MEMORY_READ in app/user_data_transfer.c): like the sim, flash and SDRAM only, no TCM/OCRAM
    def _memory_setup(self):
        if not hasattr(self, "memory"):
            flash = bytearray(b"\xff" * 0x800000)
            flash[0x80000:0x80010] = bytes(range(16))                     # some data in a block
            flash[0x6a9000:0x6a9004] = b"OGFX"                            # an effect slot
            self.memory = {0x60000000: flash, 0x80000000: bytearray(0x2000000)}

    def _memory_read(self, payload):
        n = bytes(payload)
        if len(n) != 8 or any(b > 15 for b in n):
            return b"\x00"
        address = int.from_bytes(bytes(n[i] << 4 | n[i + 1] for i in range(0, 8, 2)), "little")
        for base, mem in self.memory.items():
            if base <= address and address + 128 <= base + len(mem) and address % 128 == 0:
                at = address - base
                if address % 4096 == 0 and len(set(mem[at:at + 4096])) == 1:
                    return b"\x05" + n + bytes([mem[at] >> 4, mem[at] & 15])
                return b"\x01" + n + b"".join(bytes([b >> 4, b & 15]) for b in mem[at:at + 128])
        return b"\x00"

    def raw_exchange(self, address, cls, payload, reply=True):
        import zlib
        self._cab_setup()
        self._memory_setup()
        self.calls.append((address, cls, bytes(payload)))
        if any(b > 0x7F for b in payload):
            raise AssertionError("a SysEx payload byte above 0x7F")
        if address == 0x12002106 and cls == 0x12:
            return self._memory_read(payload)
        if address == P.CAB_DATA and cls == P.READ:
            if len(payload) != 1 or payload[0] >= P.CAB_SLOTS:
                return b""
            rec = self.cab_records[payload[0]]
            check = sum((b >> 4) + (b & 15) for b in rec[32:]) & 0xFF
            body = bytes([payload[0]]) + b"".join(bytes([b >> 4, b & 15]) for b in rec[:32]) + bytes([check >> 4, check & 15])
            crc = struct.pack("<I", zlib.crc32(body))
            return body + b"".join(bytes([b >> 4, b & 15]) for b in crc)
        if address == P.CAB_DATA and cls == P.WRITE:
            if len(payload) != 33 or payload[0] >= P.CAB_SLOTS:
                return b""
            chunk, nibbles = payload[1] << 7 | payload[2], payload[3:31]
            ok = (sum(nibbles) & 0xFF) == (payload[31] << 4 | payload[32]) and all(n < 16 for n in nibbles)
            if ok and chunk == 0:
                self.cab_stage, self.cab_next, self.cab_slot = bytearray(), 0, payload[0]
            ok = ok and chunk == self.cab_next and payload[0] == self.cab_slot
            if not ok:
                self.cab_rejects.append(chunk)
                return bytes(payload[:3]) + b"\x00"
            self.cab_stage += nibbles
            self.cab_next += 1
            if self.cab_next == P.CAB_CHUNKS:
                n = self.cab_stage[:2 * P.CAB_RECORD]
                self.cab_records[self.cab_slot] = bytes(n[i] << 4 | n[i + 1] for i in range(0, len(n), 2))
            return bytes(payload[:3]) + b"\x01"
        if address == P.CAB_RENAME:
            n = payload[:4]
            slot = (n[0] << 4 | n[1]) | (n[2] << 4 | n[3]) << 8
            if len(payload) == 36 and slot < P.CAB_SLOTS:
                self.cab_records[slot] = bytes(payload[4:]) + self.cab_records[slot][32:]
            return b""
        return b""

    def exchange(self, address, cls, raw):
        self.calls.append((address, cls, bytes(raw)))
        if P.CAPTURE_LIST <= address <= P.CAPTURE_DELETE:
            return self._capture(address, raw)
        if P.FXSLOT_LIST <= address <= P.FXSLOT_USAGE and self.protocol >= P.FX_SLOT_PROTOCOL:
            return self._fx_slot(address, raw)
        if address == P.HELLO:
            hello = bytes([0, self.protocol, self.max_blocks, 96, 9]) + struct.pack("<H", model.RECORD_BYTES)
            if self.protocol >= P.SAVED_LIMITS_PROTOCOL:
                hello += bytes(self.saved_limits or (0, 0, 0))
            return hello
        if address == P.STATUS:
            return bytes([0]) + struct.pack("<H", self.position) + bytes([int(self.modified), self.record[15]])
        if address == P.READ_PATCH:
            c = raw[0]
            return bytes([0, c]) + bytes(self.record[c * 96:(c + 1) * 96]) if c < 9 else bytes([1])
        if address == P.READ_NAMES:
            s, n = raw
            names = [bytes((self.record if i == self.position else self.stored[i])[2:14]).split(b"\0")[0]
                     for i in range(s, s + n)]
            return bytes([0, s, n]) + b"".join(x.ljust(12, b"\0") for x in names)
        if address == P.SET_PARAM:
            chain, block = self._block(raw[0])
            if block is None:
                return bytes([3])
            effect = self.cat.by_id(block["family"], block["alg"])
            param = next((p for p in effect.params if p.index == raw[1]), None)
            if param is None:
                return bytes([4])
            values = block["values"]
            current = model.Block(raw[0], block["family"], block["alg"], True, list(values), effect)
            rule = current.view(param)
            v = max(rule.min, min(rule.max, struct.unpack("<f", raw[2:])[0]))
            changed = values[param.slot] != v
            values[param.slot] = v
            current.values[param.slot] = v
            if changed:                                      # a Sync switch restarts what it re-purposes
                for p in current.synced_by(param):
                    values[p.slot] = current.view(p).default
            if not write_chain(self.record, chain):
                return bytes([8])
            self.modified = True
            return bytes([0]) + struct.pack("<f", v)
        if address == P.SET_ENABLED:
            chain, block = self._block(raw[0])
            if block is None:
                return bytes([3])
            block["flags"] = (block["flags"] & ~1) | raw[1]
            write_chain(self.record, chain)
            self.modified = True
            return bytes([0])
        if address == P.REPLACE_BLOCK:
            position, family, algorithm = raw[0], raw[1], struct.unpack("<H", raw[2:])[0]
            effect = self.cat._by_index.get((family, algorithm))
            chain = read_chain(self.record)
            if position >= len(chain) or effect is None:
                return bytes([8])
            block = chain[position]
            block["alg"] = effect.id
            for p in effect.params:
                block["values"][p.slot] = p.default
            if not write_chain(self.record, chain):
                return bytes([7])
            self.modified = True
            return bytes([0])
        if address == P.NEW_PATCH:
            self.record[14:0x240] = bytes(0x240 - 14)
            self.record[14] = 1
            self.record[0x308:0x30A] = b"OG"
            self.modified = True
            return bytes([0])
        if not self.record[0x308:0x30A] == b"OG" and address not in (P.SAVE, P.SAVE_AS, P.RECALL):
            return bytes([2])
        if address == P.SET_FOOTSWITCH:
            if len(raw) != 2 or raw[1] > model.FS_TOE:
                return bytes([1])
            chain, block = self._block(raw[0])
            if block is None:
                return bytes([3])
            e = model.EXP_START
            linked = self.record[e] == model.EXP_TAG and self.record[e + 1] == raw[0]
            if raw[1] == model.FS_TOE and not linked:
                return bytes([4])
            block["flags"] = (block["flags"] & 1) | ((raw[1] & 3) << 1)
            if linked:
                self.record[e + model.EXP_TOE_SWITCH] = int(raw[1] == model.FS_TOE)
            write_chain(self.record, chain)
            self.modified = True
            return bytes([0])
        if address == P.INSERT_BLOCK:
            position, family, algorithm = raw[0], raw[1], struct.unpack("<H", raw[2:])[0]
            effect = self.cat._by_index.get((family, algorithm))
            chain = read_chain(self.record)
            if effect is None or position > len(chain):
                return bytes([1])
            if len(chain) >= self.max_blocks:
                return bytes([7])
            if self.cpu_limit is not None and len(chain) >= self.cpu_limit:
                return bytes([5])
            used = {b["id"] for b in chain}
            values = [0.0] * 15
            for p in effect.params:
                values[p.slot] = p.default
            chain.insert(position, dict(id=next(i for i in range(32) if i not in used), family=family, flags=1,
                                        alg=effect.id, values=values))
            if not write_chain(self.record, chain):
                return bytes([7])
            self.modified = True
            return bytes([0])
        if address == P.REMOVE_BLOCK:
            chain = read_chain(self.record)
            if raw[0] >= len(chain):
                return bytes([3])
            gone = chain.pop(raw[0])
            if self.record[model.EXP_START] == model.EXP_TAG and self.record[model.EXP_START + 1] == gone["id"]:
                self.record[model.EXP_START:model.EXP_START + 12] = bytes(12)
            write_chain(self.record, chain)
            self.modified = True
            return bytes([0])
        if address == P.MOVE_BLOCK:
            chain = read_chain(self.record)
            if raw[0] >= len(chain) or raw[1] >= len(chain):
                return bytes([3])
            chain.insert(raw[1], chain.pop(raw[0]))
            write_chain(self.record, chain)
            self.modified = True
            return bytes([0])
        if address == P.SET_EXPRESSION:
            e = model.EXP_START
            if raw == b"\xff":
                self.record[e:e + 12] = bytes(12)
            else:
                _chain, block = self._block(raw[0])
                if block is None:
                    return bytes([3])
                effect = self.cat.by_id(block["family"], block["alg"])
                param = next((p for p in effect.params if p.index == raw[1]), None)
                if param is None:
                    return bytes([4])
                heel, toe = struct.unpack("<ff", raw[2:10])
                rule = model.Block(raw[0], block["family"], block["alg"], True, block["values"], effect).view(param)
                keep = int(self.record[e] == model.EXP_TAG and self.record[e + 1] == raw[0]    # the same effect keeps its
                           and self.record[e + model.EXP_TOE_SWITCH] == 1)                     # toe switch, a new one does not
                self.record[e:e + 12] = bytes([model.EXP_TAG, raw[0], raw[1], keep]) + struct.pack(
                    "<ff", max(rule.min, min(rule.max, heel)), max(rule.min, min(rule.max, toe)))
            self.modified = True
            return bytes([0])
        if address == P.SET_FIELDS:
            name = bytes(raw[:12])
            level, tempo = struct.unpack("<HH", raw[12:16])
            if not name.endswith(b"\0") or level > 100 or not 40 <= tempo <= 250:
                return bytes([1])
            self.record[2:14] = name
            struct.pack_into("<HH", self.record, 0x272, tempo, level)
            self.modified = True
            return bytes([0])
        if address == P.SAVE:
            self.stored[self.position] = bytes(self.record)
            self.modified = False
            return bytes([0])
        if address == P.SAVE_AS:
            name = bytes(raw[1:13])
            if (len(raw) != 13 or raw[0] >= len(self.stored) or raw[0] == self.position or name[0] == 0
                    or not name.endswith(b"\0")):
                return bytes([1])
            copy = bytearray(self.record)
            copy[2:14] = name
            self.stored[raw[0]] = bytes(copy)         # the working copy and its unsaved mark are left alone
            return bytes([0])
        if address == P.SET_USB_AUDIO:
            if self.protocol < P.USB_AUDIO_PROTOCOL or len(raw) != 1 or raw[0] > 1:
                return bytes([1])
            self.usb_allowed = bool(raw[0])
            return bytes([0])
        if address == P.SET_DSP_LIMIT:
            if self.protocol >= P.SAVED_LIMITS_PROTOCOL and len(raw) == 3:
                normal, usb, full = raw
                if not (8 <= usb <= normal <= 76 and full <= 1):
                    return bytes([4])
                self.saved_limits = (normal, usb, bool(full))
                self.limits = (normal, normal if full else usb)
                return bytes([0])
            if self.protocol < P.LIMITS_PROTOCOL or len(raw) != 2 or not (8 <= raw[0] <= 200 and 8 <= raw[1] <= raw[0]):
                return bytes([4])
            self.limits = (raw[0], raw[1])
            return bytes([0])
        if address == P.RECALL:
            self.position, self.record, self.modified = raw[0], bytearray(self.stored[raw[0]]), False
            return bytes([0])
        if address == P.DIAGNOSTICS:
            if self.load is None:
                return bytes([1])                                  # a firmware that does not know the question
            last, peak = self.load                                 # cycles of a 1000-cycle block budget
            body = bytearray(72)
            body[0] = 1
            struct.pack_into("<3I", body, 1, 1000, last, peak)
            return bytes([0]) + bytes(body)
        raise AssertionError(hex(address))

    def connector(self):
        return P.Client(self), lambda: None


CURRENT = None


def connect_current():
    """GP100_EDITOR_CONNECTOR="tests.fake_og:connect_current": a whole app window talks to fake_og.CURRENT."""
    return CURRENT.connector()
