"""A fake OpenGP100 that follows the OG edit protocol on a real-layout preset record (same rules as vendor_sysex_og_edit.c)."""
import struct
from dataclasses import replace

from gp100mods.editor import model
from gp100mods.editor import protocol as P


def make_record(name, blocks, cat=None):
    """blocks: list of (family, algorithm id, enabled, {slot: value}) in signal order; block ids are 0, 1, 2 ..."""
    r = bytearray(model.RECORD_BYTES)
    r[2:2 + len(name)] = name.encode()
    model.write_chain(r, [model.Block(i, family, algorithm_id, enabled, [float(values.get(slot, 0)) for slot in range(15)],
                                      model.catalog().by_id(family, algorithm_id))
                          for i, (family, algorithm_id, enabled, values) in enumerate(blocks)])
    struct.pack_into("<HH", r, 0x272, 120, 50)
    struct.pack_into("<ff", r, model.PEDAL_VOLUME_AT, *model.PEDAL_MOVES_VOLUME)
    r[0x308:0x30A] = b"OG"
    return bytes(r)


class FakeOg:
    TUNINGS = (("Chromatic", ()), ("Standard", (24, 29, 34, 39, 43, 48)), ("Drop D", (22, 29, 34, 39, 43, 48)), ("Bass 4", (12, 17, 22, 27)))
    OUTPUT = (0, 0, 0, 0, 0, 50, 0, 19, 20001, 100, 0.71, 0, 500, 0.71, 0, 1000, 0.71, 0, 5000, 0.71, 0)
    OUTPUT_RANGES = ((0, 1), (0, 1), (0, 2), (0, 2), (-40, 40), (0, 99), (0, 1), (19, 20000), (20, 20001)) + ((20, 20000), (0.1, 10), (-20, 20)) * 4

    def __init__(self, presets=None):
        self.cat = model.catalog()
        muff = next(e for e in self.cat.effects(1) if e.name == "EHX Big Muff '74")
        amp = self.cat.effects(2)[0]
        self.stored = presets or [make_record("WAH", [(1, muff.id, True, {0: 99, 1: 50, 2: 45}),
                                                      (2, amp.id, True, {0: 50, 1: 50, 2: 50})])] + [bytes(model.RECORD_BYTES)] * 98
        self.record = bytearray(self.stored[0])
        self.position, self.modified, self.calls, self.protocol, self.cpu_limit = 0, False, [], 5, None
        self.left_out = set()                    # (family, algorithm) of the effects this firmware was made without
        self.power = None                        # refuse chains that cost more than this (the real pedal: 76)
        self.usb_allowed, self.computer_plays = True, False
        self.limits = None
        self.saved_limits = None
        self.load = None                         # (last, peak) cycles out of a budget of 1000, or None = no diagnostics
        self.settings = {name: 1 if name in ("usb_left", "usb_right") else max(0, low) for name, (low, _, _) in P.SETTINGS.items()}
        self.settings.update(count_in=1, after_rec=0, loop_sync=1, click_first=12, click_other=7, click_volume=100)
        self.outputs, self.output = [list(self.OUTPUT), None], P.JACKS       # both sets of output settings, the one that plays
        self.tuner = {"open": 0, "sounds": 0, "note": 0, "target": 0, "string": 0, "chosen": 255, "tuning": 0, "output": 0,
                      "tuned": 0, "reference": 440, "note_cents": 0.0, "cents": 0.0, "capo": 0, "view": 0}
        self.strum = []                              # cents of every string of the last strum, None = not heard
        self.own_tunings = [[24, 29, 34, 39, 43, 48], [24, 29, 34, 39, 43, 48]]
        self.version = "0.21.0"
        self.pedal = [90, 0, 10, 200, 215]       # position, highest since asked, heel, toe, where the switch acts
        self.loop = {"state": 0, "flags": 0, "beat": 0, "beats": 4, "length": 0, "at": 0, "room": 44100 * 60}
        self.erased = False
        self.drums = {"on": False, "style": 11, "tempo": 120, "volume": 50, "from_preset": 1}
        self.captures = [None] * 10          # slot -> capture file bytes
        self._stage = None                   # (slot, length, bytearray)
        self.fx_engine = 2                   # the recipe engine the fake firmware runs
        self.fx_slots = [None] * 16          # slot -> recipe blob (protocol 10)
        self._fx_stage = None
        self.fx_usage = {}                   # slot -> positions of presets that use it

    def _chain(self):
        """The working copy's effects with their catalog entries."""
        blocks = model.read_chain(self.record)
        for block in blocks:
            block.effect = self.cat.by_id(block.family, block.algorithm_id)
        return blocks

    def _store(self, blocks):
        """Like the pedal: up to 8 effects in their fixed places, more of them packed; 7 = they do not fit."""
        try:
            ids = model.write_chain(self.record, blocks)
        except ValueError:
            return bytes([7])
        links = model.read_links(self.record)
        model.write_links(self.record, [replace(x, block_id=ids[x.block_id]) for x in links], ids.get(self._toe_block()))
        self.modified = True
        return bytes([0])

    @staticmethod
    def _defaults(effect):
        defaults = {p.slot: float(p.default) for p in effect.params}
        return [defaults.get(slot, 0.0) for slot in range(15)]

    @property
    def max_blocks(self):
        return model.MAX_BLOCKS if self.protocol >= P.LONG_CHAIN_PROTOCOL else 8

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
                if self._fx_stage[2][6] > self.fx_engine:
                    raise fx.RecipeError("needs newer firmware")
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
        if address == P.SETTINGS_SNAPSHOT and cls == P.READ:
            data = bytearray(128)
            for name, (_, _, at) in P.SETTINGS.items():
                if at is not None:
                    struct.pack_into("<h", data, at, self.settings[name])
            for name, at in P.RHYTHM_AT.items():
                struct.pack_into("<h", data, at, self.drums[name])
            return bytes(n for b in data for n in (b >> 4, b & 15))
        if address == P.FACTORY_RESET and cls == P.WRITE:
            self.erased = True
            return b""
        if address == P.RUNTIME_STATUS and cls == P.READ:
            return P.nibble(struct.pack("<5H", self.drums["on"], 0, self.drums["volume"], self.modified, 0x12)) + bytes(8)
        for name, at, low, high in (("style", P.RHYTHM_STYLE, 0, 99), ("tempo", P.RHYTHM_TEMPO, 10, 250), ("volume", P.RHYTHM_VOLUME, 0, 100)):
            if address == at and cls == P.WRITE:
                value = (payload[0] << 4 | payload[1]) | (payload[2] << 4 | payload[3]) << 8
                if low <= value <= high:                     # anything else is ignored without a word
                    self.drums[name] = value
                return b""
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

    def control_change(self, number, value):
        self.calls.append(("cc", number, value))
        if number == P.RHYTHM_ENABLE_CC:
            self.drums["on"] = value < 64
        if number == P.VOLUME_POSITION_CC:
            struct.pack_into("<H", self.record, model.VOLUME_BEFORE_AT, int(value < 64))
            self.modified = True

        if number == P.EXPRESSION_TARGET_CC:
            struct.pack_into("<H", self.record, model.PEDAL_MOVES_AT, int(value >= 64 and bool(model.read_links(self.record))))

    def control_changes(self, *changes):
        for number, value in changes:
            self.control_change(number, value)

    def _output(self, address, raw):
        """The two sets of output settings of protocol 11 (settings_record.c)."""
        if self.protocol < P.OUTPUTS_PROTOCOL or len(raw) > 0 and raw[0] > 1:
            return bytes([1])
        copy = [0, 0] + self.outputs[P.JACKS][2:]                  # what the headphones start with
        if address == P.READ_OUTPUT:
            which = raw[0] if raw else self.output
            return (bytes([0, self.output, self.outputs[P.PHONES] is not None, which])
                    + struct.pack("<21f", *(self.outputs[which] or copy)))
        if address == P.SELECT_OUTPUT:
            if raw[0] != self.output:
                self.outputs[P.PHONES] = self.outputs[P.PHONES] or copy
                self.output = raw[0]
            return bytes([0])
        which, index, value = struct.unpack("<BBf", raw)
        if index >= len(self.OUTPUT):
            return bytes([4])
        low, high = self.OUTPUT_RANGES[index]
        value = max(low, min(high, value))
        self.outputs[which] = self.outputs[which] or copy
        self.outputs[which][index] = float(int(value + 0.5) if index < 4 or 5 <= index <= 6 else round(value) if index == 4 else value)
        return bytes([0]) + struct.pack("<f", self.outputs[which][index])

    def _toe_block(self):
        """The id of the effect that the toe switch switches, or None."""
        links, number = model.read_links(self.record), self.record[model.EXP_START + model.EXP_TOE_SWITCH]
        return links[number - 1].block_id if 0 < number <= len(links) else None

    def _tuner(self, address, raw):
        """The tuner of protocol 12 (vendor_sysex_og_edit.c). A test plays a string by changing `self.tuner`."""
        t = self.tuner
        if self.protocol < P.TUNER_PROTOCOL:
            return bytes([1])
        more = self.protocol >= P.TUNER_MORE_PROTOCOL
        tunings = [*self.TUNINGS, *((f"Own {i + 1}", tuple(notes)) for i, notes in enumerate(self.own_tunings if more else ()))]
        if address == P.READ_TUNING:
            name, notes = tunings[raw[0]]
            return bytes([0, raw[0], len(tunings), len(notes), *notes]).ljust(11, b"\0") + name.encode().ljust(12, b"\0")
        if address == P.READ_TUNER:
            reply = bytes([0]) + struct.pack("<9BH2f", *list(t.values())[:12])
            if raw == b"\x02" and self.protocol >= P.TUNER_STRUM_PROTOCOL:
                strum = self.strum if t["view"] == 2 else []
                return (reply + bytes([t["capo"], t["view"], len(strum), sum(1 << i for i, c in enumerate(strum) if c is not None)])
                        + struct.pack("<7h", *([round(10 * (c or 0)) for c in strum] + [0] * 7)[:7]))
            return reply + bytes([t["capo"], t["view"]]) if raw == b"\x01" and more else bytes([1]) if raw else reply
        what, value = struct.unpack("<BH", raw)
        if what == P.TUNER_OPEN:
            t["open"] = value
            return bytes([0])
        strings = len(tunings[t["tuning"]][1])
        if not t["open"]:
            return bytes([8])
        if (what == P.TUNER_TUNING and value >= len(tunings) or what == P.TUNER_OUTPUT and value > 2
                or what == P.TUNER_REFERENCE and not 435 <= value <= 445 or what == P.TUNER_STRING and value != 255 and value >= strings
                or what == P.TUNER_CAPO and value > 12 or what == P.TUNER_VIEW and value > (2 if self.protocol >= P.TUNER_STRUM_PROTOCOL else 1) or what > P.TUNER_STRING and not more):
            return bytes([4])
        own = t["tuning"] - len(self.TUNINGS)
        if what in (P.TUNER_OWN_NOTE, P.TUNER_OWN_STRINGS):
            low, high = P.TUNER_OWN_NOTES
            if own < 0 or not (4 <= value <= 7 if what == P.TUNER_OWN_STRINGS else value >> 8 < strings and low <= value & 255 <= high):
                return bytes([4])
            notes = self.own_tunings[own]
            if what == P.TUNER_OWN_NOTE:
                notes[value >> 8] = value & 255
            else:
                self.own_tunings[own] = (notes + [min(high, notes[-1] + 5 * (i + 1)) for i in range(7)])[:value]
            return bytes([0])
        if what == P.TUNER_TUNING:
            t.update(sounds=0, chosen=255, tuned=0)
        t[{P.TUNER_TUNING: "tuning", P.TUNER_OUTPUT: "output", P.TUNER_REFERENCE: "reference", P.TUNER_STRING: "chosen",
           P.TUNER_CAPO: "capo", P.TUNER_VIEW: "view"}[what]] = value
        return bytes([0])

    def _settings(self, address, raw):
        """The settings of the Global menu of protocol 13 (vendor_sysex_og_edit.c)."""
        if self.protocol < P.SETTINGS_PROTOCOL:
            return bytes([1])
        order = list(P.SETTINGS)
        if self.protocol < P.REMOTE_PROTOCOL:
            order = order[:order.index("count_in")]
        known = len(order)
        if address == P.READ_SETTINGS:
            return bytes([0, known]) + struct.pack(f"<{known}h", *(self.settings[name] for name in order))
        number, value = struct.unpack("<Bh", raw)
        if number >= known:
            return bytes([4])
        name = order[number]
        low, high, _ = P.SETTINGS[name]
        if name == "stomp" and self.protocol < P.MOMENTARY_PROTOCOL:
            high = 1                                   # Momentary came with protocol 16
        self.settings[name] = max(low, min(high, value))
        return bytes([0]) + struct.pack("<h", self.settings[name])

    def _remote(self, address, raw):
        """Protocol 15: the expression pedal, the Looper, the order of the presets."""
        if address == P.READ_PEDAL:
            now, peak = self.pedal[:2]
            self.pedal[1] = now
            return bytes([0]) + struct.pack("<5H", now, max(now, peak), *self.pedal[2:])
        if address == P.SET_CALIBRATION:
            heel, toe, pressed = struct.unpack("<3H", raw)
            if not (heel + 3 < toe < pressed <= 255):
                return bytes([4])
            self.pedal[2:] = heel, toe, (toe + pressed + 1) // 2
            return bytes([0])
        loop = self.loop
        if address == P.READ_LOOPER:
            return bytes([0]) + struct.pack("<4B3I", *loop.values())
        if address == P.LOOPER_BUTTON:
            if raw[0] == P.LOOP_UNDO:
                if not loop["flags"] & 4 or loop["state"] not in (P.LOOP_PLAY, P.LOOP_STOPPED):
                    return bytes([5])
                loop["flags"] ^= 8
            elif raw[0] == P.LOOP_CLEAR:
                loop.update(state=P.LOOP_IDLE, length=0, at=0, flags=0)
            elif raw[0] == P.LOOP_STOP:
                loop["state"] = P.LOOP_STOPPED if loop["state"] != P.LOOP_IDLE else P.LOOP_IDLE
            else:
                if loop["state"] == P.LOOP_OVERDUB:
                    loop["flags"] = 4
                loop["state"] = {P.LOOP_IDLE: P.LOOP_RECORD, P.LOOP_PLAY: P.LOOP_OVERDUB}.get(loop["state"], P.LOOP_PLAY)
            return bytes([0])
        source, target = raw
        if max(source, target) >= len(self.stored):
            return bytes([1])
        self.stored.insert(target, self.stored.pop(source))
        self.position = model.moved_position(self.position, source, target)
        return bytes([0])

    # -- a firmware that says by itself what changed on it; only for a test that sets `notices`
    notices, told, change_waits = False, None, False

    def listen(self, told):
        self.told = told
        return self.notices

    def take_change(self):
        came, self.change_waits = self.change_waits, False
        return came

    def changed_by_hand(self):
        self.change_waits = True
        self.told()

    def exchange(self, address, cls, raw):
        self.calls.append((address, cls, bytes(raw)))
        if P.READ_SETTINGS <= address <= P.SET_SETTING:
            return self._settings(address, bytes(raw))
        if P.READ_OUTPUT <= address <= P.SELECT_OUTPUT:
            return self._output(address, bytes(raw))
        if P.CAPTURE_LIST <= address <= P.CAPTURE_DELETE:
            return self._capture(address, raw)
        if P.FXSLOT_LIST <= address <= P.FXSLOT_USAGE and self.protocol >= P.FX_SLOT_PROTOCOL:
            return self._fx_slot(address, raw)
        if P.READ_TUNER <= address <= P.READ_TUNING:
            return self._tuner(address, bytes(raw))
        if address == P.HELLO:
            hello = bytes([0, self.protocol, self.max_blocks, 96, 9]) + struct.pack("<H", model.RECORD_BYTES)
            if self.protocol >= P.SAVED_LIMITS_PROTOCOL:
                hello += bytes(self.saved_limits or (0, 0, 0))
            if self.protocol >= P.EXPRESSION_PROTOCOL:
                hello += b"\0" + self.version.encode()       # which effect names it shows, then the firmware's version
            return hello
        if address in (P.READ_PEDAL, P.SET_CALIBRATION, P.READ_LOOPER, P.LOOPER_BUTTON, P.MOVE_PRESET):
            return self._remote(address, bytes(raw)) if self.protocol >= P.REMOTE_PROTOCOL else bytes([1])
        if address == P.CABINET_DELETE:
            if self.protocol < P.CAB_DELETE_PROTOCOL or len(raw) != 1 or raw[0] >= P.CAB_SLOTS:
                return bytes([1])
            self._cab_setup()
            self.cab_records[raw[0]] = b"\xff" * P.CAB_RECORD
            return bytes([0])
        if address == P.WATCH:
            return bytes([0 if self.notices else 1])
        if address == P.READ_EFFECTS:
            if self.protocol < P.EFFECTS_PROTOCOL:
                return bytes([1])
            masks = [0] * 9
            for family, index in model.catalog()._by_index:
                if (family, index) not in self.left_out:
                    masks[family] |= 1 << index
            return bytes([0, 9]) + struct.pack("<9Q", *masks)
        if address == P.STATUS:
            return (bytes([0]) + struct.pack("<H", self.position) + bytes([int(self.modified), self.record[15]])
                    + (bytes([self.output]) if self.protocol >= P.OUTPUTS_PROTOCOL else b""))
        if address == P.READ_PATCH:
            c = raw[0]
            return bytes([0, c]) + bytes(self.record[c * 96:(c + 1) * 96]) if c < 9 else bytes([1])
        if address == P.READ_NAMES:
            s, n = raw
            if s + n > len(self.stored):
                return bytes([1])
            names = [bytes((self.record if i == self.position else self.stored[i])[2:14]).split(b"\0")[0]
                     for i in range(s, s + n)]
            return bytes([0, s, n]) + b"".join(x.ljust(12, b"\0") for x in names)
        if address == P.SET_PARAM:
            blocks = self._chain()
            block = next((b for b in blocks if b.id == raw[0]), None)
            if block is None:
                return bytes([3])
            param = next((p for p in block.effect.params if p.index == raw[1]), None)
            if param is None:
                return bytes([4])
            rule = block.view(param)
            v = max(rule.min, min(rule.max, struct.unpack("<f", raw[2:])[0]))
            changed, before = block.values[param.slot] != v, self.cat.chain_cost(blocks)
            block.values[param.slot] = v
            if self.power is not None and self.cat.chain_cost(blocks) > max(self.power, before):
                return bytes([5])
            if changed:                                      # a Sync switch restarts what it re-purposes
                for p in block.synced_by(param):
                    block.values[p.slot] = block.view(p).default
            return self._store(blocks) + struct.pack("<f", v)
        if address == P.SET_ENABLED:
            blocks = self._chain()
            block = next((b for b in blocks if b.id == raw[0]), None)
            if block is None:
                return bytes([3])
            block.enabled = bool(raw[1])
            return self._store(blocks)
        if address == P.REPLACE_BLOCK:
            position, family, algorithm = raw[0], raw[1], struct.unpack("<H", raw[2:])[0]
            effect, blocks = self.cat._by_index.get((family, algorithm)), self._chain()
            if position >= len(blocks) or effect is None:
                return bytes([8])
            blocks[position].effect, blocks[position].family, blocks[position].algorithm_id = effect, family, effect.id
            blocks[position].values = self._defaults(effect)
            return self._store(blocks)
        if address == P.NEW_PATCH:
            self.record[14:0x272] = bytes(0x272 - 14)
            self.record[14] = 1
            self.record[0x308:0x30A] = b"OG"
            self.modified = True
            return bytes([0])
        if not self.record[0x308:0x30A] == b"OG" and address not in (P.SAVE, P.SAVE_AS, P.RECALL):
            return bytes([2])
        if address == P.SET_FOOTSWITCH:
            if len(raw) != 2 or raw[1] > model.FS_TOE:
                return bytes([1])
            blocks = self._chain()
            block = next((b for b in blocks if b.id == raw[0]), None)
            if block is None:
                return bytes([3])
            e = model.EXP_START
            number = next((i + 1 for i, x in enumerate(model.read_links(self.record)) if x.block_id == raw[0]), 0)
            linked = number > 0
            if raw[1] == model.FS_TOE and not linked:
                return bytes([4])
            block.footswitch = raw[1] & 3
            if linked:
                self.record[e + model.EXP_TOE_SWITCH] = number * (raw[1] == model.FS_TOE)
            return self._store(blocks)
        if address == P.SET_MIDI_SWITCH:
            if self.protocol < P.MIDI_SWITCH_PROTOCOL or len(raw) != 2 or raw[1] > model.MIDI_SWITCHES:
                return bytes([1])
            blocks = self._chain()
            block = next((b for b in blocks if b.id == raw[0]), None)
            if block is None:
                return bytes([3])
            block.midi_switch = raw[1]
            return self._store(blocks)
        if address == P.INSERT_BLOCK:
            position, family, algorithm = raw[0], raw[1], struct.unpack("<H", raw[2:])[0]
            effect, blocks = self.cat._by_index.get((family, algorithm)), self._chain()
            if effect is None or position > len(blocks):
                return bytes([1])
            if len(blocks) >= self.max_blocks:
                return bytes([7])
            if (self.cpu_limit is not None and len(blocks) >= self.cpu_limit
                    or self.power is not None and self.cat.chain_cost(blocks + [effect]) > self.power):
                return bytes([5])
            block_id = next(i for i in range(32) if i not in {b.id for b in blocks})
            blocks.insert(position, model.Block(block_id, family, effect.id, True, self._defaults(effect), effect))
            return self._store(blocks)
        if address == P.REMOVE_BLOCK:
            blocks = self._chain()
            if raw[0] >= len(blocks):
                return bytes([3])
            block = blocks.pop(raw[0])
            links = [x for x in model.read_links(self.record) if x.block_id != block.id]
            model.write_links(self.record, links, self._toe_block())
            return self._store(blocks)
        if address == P.MOVE_BLOCK:
            blocks = self._chain()
            if raw[0] >= len(blocks) or raw[1] >= len(blocks):
                return bytes([3])
            blocks.insert(raw[1], blocks.pop(raw[0]))
            return self._store(blocks)
        if address == P.SET_PEDAL_VOLUME:
            if self.protocol < P.PEDAL_VOLUME_PROTOCOL or len(raw) != 8:
                return bytes([1])
            if not all(0 <= v <= 99 for v in struct.unpack("<ff", raw)):
                return bytes([4])
            self.record[model.PEDAL_VOLUME_AT:model.PEDAL_VOLUME_AT + 8] = raw
            self.modified = True
            return bytes([0])
        if address == P.SET_EXPRESSION:
            links, toe_block = model.read_links(self.record), self._toe_block()
            most = model.EXPRESSION_LINKS if self.protocol >= P.EXPRESSION_PROTOCOL else 1
            if len(raw) not in ((1, 10) if most == 1 else (1, 2, 10, 11)) or len(raw) in (2, 11) and raw[-1] >= most:
                return bytes([1])
            if len(raw) < 3:
                links = links[:raw[1]] + links[raw[1] + 1:] if len(raw) == 2 else []
            else:
                block = next((b for b in self._chain() if b.id == raw[0]), None)
                if block is None:
                    return bytes([3])
                param = next((p for p in block.effect.params if p.index == raw[1]), None)
                if param is None:
                    return bytes([4])
                heel, toe = struct.unpack("<ff", raw[2:10])
                rule = block.view(param)
                new = model.Expression(raw[0], raw[1], *(struct.unpack("<f", struct.pack("<f", max(rule.min, min(rule.max, v))))[0]
                                                         for v in (heel, toe)))
                at = min(raw[10] if len(raw) == 11 else 0, len(links))
                links = [new if i == at else x for i, x in enumerate(links)] + ([new] if at == len(links) else [])
                links = [x for x in links if x is new or (x.block_id, x.parameter) != (raw[0], raw[1])]
                if len(links) > most:
                    return bytes([4])
            model.write_links(self.record, links, toe_block)      # an effect keeps its toe switch, a new one has none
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
            self.stored[raw[0]] = bytes(copy)   # the working copy and its unsaved mark are left alone
            return bytes([0])
        if address == P.SET_USB_AUDIO:
            if self.protocol < P.USB_AUDIO_PROTOCOL or len(raw) != 1 or raw[0] > 1:
                return bytes([1])
            self.usb_allowed = bool(raw[0])
            return bytes([0])
        if address == P.SET_INPUT:
            if self.protocol < P.INPUT_PROTOCOL or len(raw) != 1 or raw[0] > 1:
                return bytes([1])
            self.computer_plays = bool(raw[0])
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
            if raw[0] >= len(self.stored):
                return bytes([1])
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
    """GP100_EDITOR_CONNECTOR="fake_og:connect_current": a whole app window talks to fake_og.CURRENT."""
    return CURRENT.connector()
