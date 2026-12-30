"""Client for the OpenGP100 live-edit SysEx commands (firmware vendor_sysex_og_edit.c).

Wire format: vendor envelope `F0 21 25 7F 47 50 2D 64 <class> <addr:4> <payload> F7`; class 0x11 = read, 0x12 = write.
Payloads are nibble coded. Every reply starts with a status byte (0 = OK).

`Transport` is any object with `exchange(address, message_class, raw) -> raw_reply`; `MidiTransport` is the real one.
Only talk to a pedal whose USB product string is OpenGP100 (see gp100mods.pedal.status()).
"""
from __future__ import annotations

import struct
from dataclasses import replace
from types import SimpleNamespace
import time
import zlib

from gp100mods.i18n import tr

from . import model

BASE = 0x4F470000
HELLO, STATUS, READ_PATCH, READ_NAMES = BASE + 0x00, BASE + 0x01, BASE + 0x10, BASE + 0x12
DIAGNOSTICS = BASE + 0x02
READ_EFFECTS = BASE + 0x03
WATCH, CHANGED = BASE + 0x04, BASE + 0x05    # NOTICE_PROTOCOL: CHANGED comes by itself for 5 s after each WATCH
SET_PARAM, SET_ENABLED, REPLACE_BLOCK = BASE + 0x20, BASE + 0x21, BASE + 0x30
SET_FOOTSWITCH, SET_MIDI_SWITCH = BASE + 0x22, BASE + 0x23
INSERT_BLOCK, REMOVE_BLOCK, MOVE_BLOCK, NEW_PATCH = BASE + 0x31, BASE + 0x32, BASE + 0x33, BASE + 0x34
SET_EXPRESSION, SET_FIELDS, SET_PEDAL_VOLUME = BASE + 0x40, BASE + 0x41, BASE + 0x42
SET_USB_AUDIO, SET_DSP_LIMIT = BASE + 0x50, BASE + 0x51
READ_OUTPUT, SET_OUTPUT, SELECT_OUTPUT = BASE + 0x52, BASE + 0x53, BASE + 0x54
SAVE, SAVE_AS, RECALL = BASE + 0x60, BASE + 0x61, BASE + 0x62
CAPTURE_LIST, CAPTURE_BEGIN, CAPTURE_DATA = BASE + 0x70, BASE + 0x71, BASE + 0x72
CAPTURE_COMMIT, CAPTURE_DELETE = BASE + 0x73, BASE + 0x74
FXSLOT_LIST, FXSLOT_READ, FXSLOT_BEGIN = BASE + 0x78, BASE + 0x79, BASE + 0x7a
FXSLOT_DATA, FXSLOT_COMMIT, FXSLOT_DELETE = BASE + 0x7b, BASE + 0x7c, BASE + 0x7d
FXSLOT_USAGE = BASE + 0x7e
FXSLOT_SLOTS, FXSLOT_PIECE, FXSLOT_BASE_ID = 16, 64, 0x4F470100   # user effect slots; bytes per FXSLOT_DATA message; algorithm id of slot 0
FXSLOT_MAX_BLOB = 4096                      # one slot sector
FXSLOT_STATES = {0: "empty", 1: "ok", 2: "needs newer firmware", 3: "damaged"}
READ_TUNER, SET_TUNER, READ_TUNING = BASE + 0x55, BASE + 0x56, BASE + 0x57
READ_SETTINGS, SET_SETTING = BASE + 0x58, BASE + 0x59
SET_INPUT = BASE + 0x5A
CAPTURE_SLOTS, CAPTURE_PIECE = 10, 64      # user capture slots on the pedal; bytes per CAPTURE_DATA message
CAPTURE_PROTOCOL = 6                       # the first protocol that has capture commands
USB_AUDIO_PROTOCOL = 7                     # the first protocol that can switch the USB sound card off
LIMITS_PROTOCOL = 8                        # the first protocol that can change the DSP limits (experiments)
SAVED_LIMITS_PROTOCOL = 9                  # the pedal stores both limits and the USB mode
FX_SLOT_PROTOCOL = 10                      # the first protocol that has user effect slots (effect builder) ...
LONG_CHAIN_PROTOCOL = 10                   # ... and more than 8 effects in a preset ("max_blocks" of hello)
OUTPUTS_PROTOCOL = 11                      # the first protocol with the two sets of output settings
TUNER_PROTOCOL = 12                        # the first protocol that opens and reads the pedal's tuner
SETTINGS_PROTOCOL = 13                     # the first protocol that changes the settings of the Global menu
MORE_PRESETS_PROTOCOL = 14                 # the first protocol with 198 presets instead of 99
INPUT_PROTOCOL = 15                        # the first protocol that lets the computer play through the effects
V15_PROTOCOL = model.V15_PROTOCOL          # everything new after 0.6.0 ...
PEDAL_VOLUME_PROTOCOL = V15_PROTOCOL       # ... changes what the expression pedal does to the volume
EFFECTS_PROTOCOL = V15_PROTOCOL            # ... says which effects the firmware has
EXPRESSION_PROTOCOL = V15_PROTOCOL         # ... moves up to three knobs with the expression pedal
CAB_DELETE_PROTOCOL = V15_PROTOCOL         # ... empties a user cab slot
TUNER_MORE_PROTOCOL = V15_PROTOCOL         # ... has a capo, a strobe and tunings of one's own in the tuner
REMOTE_PROTOCOL = V15_PROTOCOL             # ... calibrates the expression pedal, runs the Looper and moves presets
CABINET_PROTOCOL = model.CABINET_PROTOCOL  # ... and whose cabinets have more knobs than VOL
V16_PROTOCOL = 16                          # everything new after 0.6.1 ...
TUNER_STRUM_PROTOCOL = V16_PROTOCOL        # ... hears every string of a strum at once, and undoes in the Looper
NOTICE_PROTOCOL = V16_PROTOCOL             # ... says by itself that something was changed on it
MOMENTARY_PROTOCOL = V16_PROTOCOL          # ... has momentary footswitches
MIDI_SWITCH_PROTOCOL = V16_PROTOCOL        # ... switches effects by the preset's MIDI switches
INPUT_S = 10                               # after so many seconds the guitar is back, unless it is asked for again
READ, WRITE = 0x11, 0x12
CABINET_DELETE = BASE + 0x75
READ_PEDAL, SET_CALIBRATION, READ_LOOPER, LOOPER_BUTTON, MOVE_PRESET = (BASE + n for n in (0x5B, 0x5C, 0x5D, 0x5E, 0x63))
PROTOCOL_VERSION = 16         # the newest this app speaks; the pedal may answer 1 (knobs only), 2 (+ chain, expression),
                              # 3 (+ name, level, tempo), 4 (+ footswitches) 5 (+ save as) 6 (+ NAM captures), 7 (+ USB sound card switch), 8 (+ DSP limits),
                              # 9 (+ saved DSP limits), 10 (+ user effect slots, up to 32 effects), 11 (+ output settings), 12 (+ tuner),
                              # 13 (+ the settings of the Global menu), 14 (198 presets), 15 (+ the computer as input, the volume pedal,
                              # which effects the firmware has, the cabinets' new knobs, three expression links, emptying a cab slot,
                              # the firmware's version, the tuner's capo, strobe and own tunings, calibrating the expression pedal,
                              # the Looper and its settings, moving a preset) or 16 (+ momentary footswitches, notices, every string
                              # of a strum in the tuner, undo in the Looper, MIDI switches)
NAME_BYTES, NAMES_MAX = 12, 8
SWITCHED, NOT_STORED, SLOT_CHANGED = 100, 101, 102      # this app's own reasons for a PedalError; the pedal's are below 100
# The two sets of output settings, and the numbers of the values in a set (settings_record.h: gp100_settings_get_output_values)
JACKS, PHONES = 0, 1
OUT_NO_CAB_LEFT, OUT_NO_CAB_RIGHT, OUT_LEFT, OUT_RIGHT, OUT_BALANCE, OUT_VOLUME = range(6)      # the balance is in half decibels
EQ_ENABLED, EQ_LOW_CUT, EQ_HIGH_CUT, EQ_BANDS = 6, 7, 8, 9      # from EQ_BANDS on: frequency, Q and gain of four bands
OUTPUT_VALUES = EQ_BANDS + 4 * 3
EQ_FLAT = {EQ_LOW_CUT: 19.0, EQ_HIGH_CUT: 20001.0, **{EQ_BANDS + 3 * band + 2: 0.0 for band in range(4)}}     # both cuts off, 0 dB
# What SET_TUNER can set, and what the tuner plays while it is open
TUNER_OPEN, TUNER_TUNING, TUNER_OUTPUT, TUNER_REFERENCE, TUNER_STRING = range(5)
TUNER_CAPO, TUNER_VIEW, TUNER_OWN_NOTE, TUNER_OWN_STRINGS = range(5, 9)      # TUNER_MORE_PROTOCOL
TUNER_OWN = 2                              # so many tunings at the end of the list are the player's own
TUNER_OWN_NOTES, TUNER_CAPO_MAX = (7, 60), 12                                # B0 to E5
TUNER_MUTE, TUNER_EFFECTS, TUNER_DRY = range(3)
TUNER_NEAREST = 0xFF                       # TUNER_STRING: no string chosen, the tuner follows the one that is played
# The settings of the Global menu, in the order of the firmware's gp100_og_edit_setting_t: name -> (lowest, highest value, where
# Valeton's settings snapshot has it: older firmware can at least be read)
SETTINGS = {"usb_left": (0, 1, 0x24), "usb_right": (0, 1, 0x26), "usb_record_db": (-20, 20, 0x2A), "usb_monitor_db": (-20, 6, 0x22),
            "input_db": (-20, 20, 0x20), "stomp": (0, 2, 0x02), "tap_pre": (0, 1, 0x2E), "tap_mod": (0, 1, 0x3A),
            "tap_delay": (0, 1, 0x3C), "global_tempo": (0, 1, None), "global_bpm": (40, 250, None), "limiter": (0, 1, None),
            "limiter_threshold": (-60, 12, None), "limiter_ceiling": (-60, 0, None), "limiter_release": (1, 120, None),
            "quick_remove": (0, 1, 0x16), "no_unsaved_warning": (0, 1, 0x18),
            # protocol 15: the pedal's Drum & Loop menu (count-in, after recording, sync), the count-in's sounds and volume in percent,
            # and the Looper's volumes, position and options
            "count_in": (0, 1, None), "after_rec": (0, 1, None), "loop_sync": (0, 3, None),
            "click_first": (1, 13, None), "click_other": (1, 13, None), "click_volume": (25, 200, None),
            "loop_record": (0, 99, None), "loop_play": (0, 99, None), "loop_before": (0, 1, None), "loop_no_drums": (0, 1, None),
            "loop_bar": (0, 2, None), "drums_follow": (0, 1, None)}
PEDAL_RANGE, PEDAL_LEAST_WAY = 255, 4      # the expression pedal's positions; heel and toe are at least so far apart
LOOP_PRESS, LOOP_STOP, LOOP_CLEAR, LOOP_UNDO = range(4)                      # the Looper's footswitches: -, +, hold +; and undo
LOOP_IDLE, LOOP_RECORD, LOOP_PLAY, LOOP_OVERDUB, LOOP_STOPPED = range(5)
LOOP_RATE = 44100
EXPRESSION_VALUE_CC, EXPRESSION_TARGET_CC, VOLUME_POSITION_CC = 11, 13, 69
FACTORY_RESET = 0x12002000                 # Valeton's own command, without an answer
DRY, EFFECT = 0, 1                         # "usb_left" and "usb_right": what the computer records on this side
SETTINGS_SNAPSHOT = 0x13000000             # Valeton's own command, read only
# The drum machine, by Valeton's own commands: every OpenGP100 has them. The names are those on the pedal's screen (drum_screen.c)
RHYTHM_STYLE, RHYTHM_TEMPO, RHYTHM_VOLUME, RUNTIME_STATUS = 0x00010201, 0x00010203, 0x00010204, 0x13020007
RHYTHM_ENABLE_CC = 59
RHYTHM_AT = {"style": 0x06, "tempo": 0x0A, "volume": 0x0C, "from_preset": 0x30}      # in the settings snapshot
RHYTHM_TEMPOS = (10, 250)
GENRES = {
    "Electronic": ("D&B", "Electr01", "Electr02", "Techno", "TripHop", "E-POP", "Break", "H-Hop1", "H-Hop2", "H-Hop3", "H-Hop4"),
    "Rock": ("Prog", "Rock 1", "Rock 2", "Rock 3", "Surfin", "Shuffle", "R'n'R", "Ballad", "SF3/4", "Rock5/4", "Classic", "SF4/4",
        "Garag", "Hard 1", "Hard 2", "Nu 1", "Nu 2", "Metal 1", "Metal 2", "Punk 1", "Punk 2", "Punk 3", "Punk 4", "Punk 5",
        "P Punk 1", "P Punk 2", "EMO", "Core", "Nwave", "P Rock 1", "P Rock 2", "P Rock 3", "Hard 3"),
    "Funk": ("Funk 1", "Funk 2", "Funk 3", "Funk 4"),
    "Pop": ("Pub", "Pop 1", "Pop 2", "Pop 3"),
    "Blues": ("Blues 1", "Blues 2", "Blues 3", "B-grass", "Country", "Folk", "Blues 4"),
    "World": ("Latin 1", "Latin 2", "Latin 3", "Pop 1", "Pop 2", "Bossa1", "Bossa2", "Beguine", "Mazuke", "Samba", "Army",
        "March 1", "March 2", "Musette", "NuAge1", "NuAge2", "Polka", "Tango", "Ska", "Waltz", "RAG1", "RAG2", "World"),
    "Jazz": ("Jazz 1", "Jazz 2", "Jazz 3", "Jazz 4", "Funk 1", "Funk2", "Funk3", "Fusion"),
    "Metro": ("1/4", "2/4", "3/4", "4/4", "5/4", "6/4", "7/4", "6/8", "7/8", "9/8"),
}
STYLES = [(genre, name) for genre, names in GENRES.items() for name in names]
NOTES = ("E", "F", "F#", "G", "G#", "A", "A#", "B", "C", "C#", "D", "D#")
# Valeton's own user cab commands (class 0x12 = write, 0x11 = read); payloads are raw, not nibble coded here
CAB_RENAME, CAB_RESET, CAB_DATA = 0x12001000, 0x12001001, 0x12001002
CAB_SLOTS, CAB_RECORD, CAB_CHUNKS, CAB_CHUNK_NIBBLES = 20, 0x1020, 295, 28

STATUS_TEXT = {10: tr("the pedal did not accept the impulse response (try again)"), 1: tr("bad request"), 2: tr("this is not a native OpenGP100 preset"), 3: tr("no such block"),
               4: tr("no such parameter or bad value"), 5: tr("the pedal does not have enough processing power for that effect in this preset. Remove or change another effect first (the limit is lower while your computer plays audio through the pedal)"),
               9: tr("the pedal did not store the capture (check it is an A2-Lite capture and try again)"), 6: tr("the pedal does not have enough memory for that effect in this preset. Remove or change another effect first"), 7: tr("there is no room for another effect in this preset"), 8: tr("the pedal refused it"),
               11: tr("its firmware is too old for this effect. Update the pedal's firmware to use it"),
               SWITCHED: tr("it switched to another preset in the meantime. Nothing was changed"), NOT_STORED: tr("it did not store the preset"),
               SLOT_CHANGED: tr("this slot holds another preset now. Nothing was changed")}


def note_name(index: int) -> tuple[str, int]:
    """The tuner counts notes from E0 = 0: 24 -> ("E", 2), 53 -> ("A", 4)."""
    return NOTES[index % 12], (index + 4) // 12


class PedalError(Exception):
    def __init__(self, status: int):
        self.status = status
        super().__init__(STATUS_TEXT.get(status, tr("error {number}", number=status)))


class MidiTransport:
    """Real pedal: `u` is the updater module (gp100mods.pedal.updater()), `midi` an open `u.Midi(device)`."""

    def __init__(self, u, midi, timeout: float = 2.0):
        self.u, self.midi, self.timeout = u, midi, timeout
        self._notice = u.vendor_message(CHANGED)[:-1]
        self._changed = False                          # a notice came in the middle of an answer
        self._port = SimpleNamespace(exchange=self._ask)

    def _ask(self, request, matches, timeout):
        def look(message):
            if message.startswith(self._notice):
                self._changed = True
                return False
            return matches(message)
        return self.midi.exchange(request, look, timeout)

    def listen(self, told) -> bool:
        """`told()` is called from another thread when something came: then ask take_change(). None = no more."""
        if not hasattr(self.midi, "take"):
            return False
        self.midi.on_data = told
        return True

    def take_change(self) -> bool:
        """Did the pedal say since the last question that something was changed on it?"""
        came = [m for m in self.midi.take() if m.startswith(self._notice)]
        changed, self._changed = self._changed or bool(came), False
        return changed

    def exchange(self, address: int, message_class: int, raw: bytes) -> bytes:
        reply = self.u.vendor_reply(self._port, address, message_class, self.u.encode(raw), timeout=self.timeout)
        return self.u.decode(reply)

    def raw_exchange(self, address: int, message_class: int, payload: bytes, reply: bool = True) -> bytes:
        """Valeton's own commands: the payload goes out as it is and the reply comes back as it is."""
        if not reply:
            self.midi.send(self.u.vendor_message(address, message_class, payload))
            return b""
        return self.u.vendor_reply(self._port, address, message_class, payload, timeout=self.timeout)

    def control_change(self, number: int, value: int):
        """An ordinary MIDI message, as from a foot controller: no answer."""
        self.control_changes((number, value))

    def control_changes(self, *changes):
        """Several at once: nothing else happens on the pedal between them."""
        self.midi.send(b"".join(bytes([0xB0, number, value]) for number, value in changes))


class Client:
    def __init__(self, transport):
        self.t = transport

    def _call(self, address, message_class, raw=b"") -> bytes:
        reply = self.t.exchange(address, message_class, bytes(raw))
        if not reply:
            raise PedalError(1)
        if reply[0] != 0:
            raise PedalError(reply[0])
        return reply[1:]

    def hello(self, cached: bool = False) -> dict:
        if cached and getattr(self, "_hello", None):
            return self._hello
        r = self._call(HELLO, READ)
        if len(r) < 6 or (r[0] == SAVED_LIMITS_PROTOCOL and len(r) < 9):
            raise PedalError(1)
        version, blocks, chunk, chunks, size = r[0], r[1], r[2], r[3], struct.unpack("<H", r[4:6])[0]
        self._hello = {"protocol": version, "max_blocks": blocks, "chunk_bytes": chunk, "chunks": chunks, "record_bytes": size}
        if version >= SAVED_LIMITS_PROTOCOL and len(r) >= 9 and r[6]:
            self._hello["saved_limits"] = (r[6], r[7], bool(r[8]))
        if len(r) >= 10:                               # which effect names the pedal shows (a choice made when it was built)
            self._hello["classic_names"] = bool(r[9])
        if len(r) > 10:                                # the firmware's own version, "0.6.0" (protocol 15)
            self._hello["firmware"] = r[10:].split(b"\0")[0].decode("ascii", "replace")
        return self._hello

    def listen(self, told) -> bool:
        """Have the pedal say by itself when something is changed on it (MidiTransport.listen). False = it cannot: keep asking."""
        listen = getattr(self.t, "listen", None)
        if self.hello(cached=True)["protocol"] < NOTICE_PROTOCOL or listen is None or not listen(told):
            return False
        try:
            self.watch()
        except PedalError:
            listen(None)
            return False
        return True

    def watch(self):
        """The notices go on for five more seconds."""
        self._call(WATCH, READ)

    def take_change(self) -> bool:
        return self.t.take_change()

    def effects(self) -> set:
        """{(family, algorithm)} of the effects this firmware has: the player chooses them when the update file is made."""
        r = self._call(READ_EFFECTS, READ)
        if len(r) < 1 or len(r) < 1 + 8 * r[0]:
            raise PedalError(1)
        masks = struct.unpack_from(f"<{r[0]}Q", r, 1)
        return {(family, i) for family, mask in enumerate(masks) for i in range(64) if mask >> i & 1}

    def status(self) -> dict:
        r = self._call(STATUS, READ)
        return {"position": struct.unpack("<H", r[0:2])[0], "modified": bool(r[2]),
                "blocks": None if r[3] == 0xFF else r[3],      # None = not a native patch
                "output": r[4] if len(r) > 4 else None}        # the output settings that play: JACKS or PHONES (protocol 11)

    def diagnostics(self, reset_peaks: bool = False) -> dict:
        """Load and health numbers (firmware with NAM support; older firmware answers 'bad request').
        Percentages are of one 64-frame audio block."""
        r = self._call(DIAGNOSTICS, READ, [1] if reset_peaks else [])
        if len(r) < 45 or r[0] != 1:
            raise PedalError(1)
        (budget, last, peak, nam_peak, over, late, ms, loops, blocks, errors) = struct.unpack_from("<10I", r, 1)
        pct = (lambda v: round(100.0 * v / budget, 1)) if budget else (lambda v: 0.0)
        out = {"cpu_last": pct(last), "cpu_peak": pct(peak), "nam_peak": pct(nam_peak), "over_budget_blocks": over,
                "late_tx_blocks": late, "uptime_ms": ms, "main_loops": loops, "audio_blocks": blocks,
                "audio_errors": errors, "nam_guard_tripped": bool(r[41]), "nam_trip_percent": r[42],
                "nam_loaded": r[43], "nam_running": bool(r[44]), "budget_cycles": budget,
                "nam_in_peak": round(struct.unpack_from("<f", r, 45)[0], 6) if len(r) >= 53 else None,
                "nam_out_peak": round(struct.unpack_from("<f", r, 49)[0], 6) if len(r) >= 53 else None}
        if len(r) >= 72:
            errors, fault, init = struct.unpack_from("<3I", r, 53)
            out.update({"peripheral_errors": hex(errors), "fault": fault, "initialized": hex(init),
                        "app_audio_running": bool(r[65]), "binding_running": bool(r[66]), "mpu_regions": r[67],
                        "mpu_r8_rasr": hex(struct.unpack_from("<I", r, 68)[0])})
        if len(r) >= 74:     # firmware with the USB-aware DSP limit
            out.update({"usb_audio": bool(r[72]), "usb_shed": r[73]})
        if len(r) >= 75:     # firmware with the USB sound card switch
            out["usb_refused"] = bool(r[74])
        if len(r) >= 78:
            out["limit_standalone"], out["limit_usb"] = r[76], r[77]       # the pedal's DSP limits now (charge units)
        if len(r) >= 86:     # the main loop's longest pass since the peaks were reset: so long can a knob or a request wait
            out["longest_pass_ms"] = round(struct.unpack_from("<I", r, 82)[0] / 600e3, 2)              # sent as cycles
        if len(r) >= 91:     # a start of the sound that failed: where, how often it was tried again, what the converter took
            steps = ("", "preset", "clock", "converter", "engine")
            out["audio_failed_at"], out["audio_retries"] = steps[r[86]] if r[86] < len(steps) else str(r[86]), r[87]
            out["converter"] = {"address": hex(r[88]), "registers": r[89], "lines": r[90]}
        if len(r) >= 76:
            mask = struct.unpack_from("<I", r, 78)[0] if len(r) >= 82 else r[75]       # protocol 10: 32 blocks
            out["usb_shed_ids"] = [i for i in range(32) if mask >> i & 1]      # ids of the blocks that are off over USB audio
        return out

    def read_patch(self) -> bytes:
        info = self.hello(cached=True)
        data = bytearray()
        for chunk in range(info["chunks"]):
            r = self._call(READ_PATCH, READ, [chunk])
            if r[0] != chunk:
                raise PedalError(1)
            data += r[1:]
        if len(data) != info["record_bytes"]:
            raise PedalError(1)
        return bytes(data)

    def chain(self) -> list:
        """The ids of the preset's blocks in signal order. The first piece of the record holds them up to 8 effects."""
        r = self._call(READ_PATCH, READ, [0])
        if r[0] != 0 or len(r) < 25:
            raise PedalError(1)
        if r[1 + model.CHAIN_AT] == model.CHAIN_FIXED:
            return list(r[17:17 + min(r[16], model.FIXED_BLOCKS)])
        return [b.id for b in model.read_chain(self.read_patch())]

    @property
    def preset_count(self) -> int:
        return 198 if self.hello(cached=True)["protocol"] >= MORE_PRESETS_PROTOCOL else 99

    def names(self, start: int = 0, count: int | None = None) -> list:
        """The names of `count` presets, or of all from `start` on."""
        out = []
        if count is None:
            count = self.preset_count - start
        while count > 0:
            n = min(count, NAMES_MAX)
            r = self._call(READ_NAMES, READ, [start, n])
            if r[0] != start or r[1] != n:
                raise PedalError(1)
            for i in range(n):
                out.append(r[2 + i * NAME_BYTES: 2 + (i + 1) * NAME_BYTES].split(b"\0")[0].decode("ascii", "replace"))
            start, count = start + n, count - n
        return out

    def set_param(self, block_id: int, index: int, value: float) -> float:
        """Returns the value the pedal applied (it clamps to the parameter's range)."""
        r = self._call(SET_PARAM, WRITE, bytes([block_id, index]) + struct.pack("<f", value))
        return struct.unpack("<f", r[:4])[0]

    def set_enabled(self, block_id: int, on: bool):
        self._call(SET_ENABLED, WRITE, [block_id, 1 if on else 0])

    def set_usb_audio(self, allowed: bool):
        """Protocol 7. False: the pedal refuses to start USB audio streams (a stream that already runs is not stopped).
        The pedal forgets it when it powers off, so the app sends it again whenever it connects."""
        self._call(SET_USB_AUDIO, WRITE, [1 if allowed else 0])

    def set_dsp_limits(self, standalone: int, usb: int, full_power: bool | None = None):
        """Two values are temporary (protocol 8). Include the mode to save both slider values (protocol 9)."""
        raw = [standalone, usb]
        if full_power is not None:
            raw.append(int(full_power))
        self._call(SET_DSP_LIMIT, WRITE, raw)
        if full_power is not None and getattr(self, "_hello", None):
            self._hello["saved_limits"] = (standalone, usb, full_power)

    # -- the two sets of output settings (protocol 11)
    def output(self, which: int | None = None) -> dict:
        """One set of output settings, JACKS or PHONES (None = the one that plays): {"set", "playing", "both" (False = there is no
        set for headphones yet), "values" (OUTPUT_VALUES numbers)}."""
        r = self._call(READ_OUTPUT, READ, [] if which is None else [which])
        if len(r) != 3 + 4 * OUTPUT_VALUES or r[0] > 1 or r[2] > 1:
            raise PedalError(1)
        return {"playing": r[0], "both": bool(r[1]), "set": r[2], "values": struct.unpack(f"<{OUTPUT_VALUES}f", r[3:])}

    def set_output(self, which: int, index: int, value: float) -> float:
        """Change one value of a set, also of the one that does not play. Returns what the pedal stored (it clamps)."""
        return struct.unpack("<f", self._call(SET_OUTPUT, WRITE, bytes([which, index]) + struct.pack("<f", value))[:4])[0]

    def select_output(self, which: int):
        """Let this set play."""
        self._call(SELECT_OUTPUT, WRITE, [which])

    # -- the settings of the Global menu (protocol 13)
    def settings(self) -> dict:
        """{name in SETTINGS: value}. Firmware before protocol 13 tells some of them (and cannot change any)."""
        if self.hello(cached=True)["protocol"] < SETTINGS_PROTOCOL:
            data = self._snapshot()
            return {name: struct.unpack_from("<h", data, at)[0] for name, (_, _, at) in SETTINGS.items() if at is not None}
        r = self._call(READ_SETTINGS, READ)
        if not r or len(r) != 1 + 2 * r[0]:
            raise PedalError(1)
        return dict(zip(self._settings_order(), struct.unpack(f"<{r[0]}h", r[1:])))       # a newer pedal may know more of them

    def _settings_order(self) -> list:
        """The names of the settings, each at its number on this pedal."""
        hello = self.hello(cached=True)
        return list(SETTINGS)

    def set_setting(self, name: str, value: int) -> int:
        """Returns what the pedal stored (it keeps the value in its range)."""
        return struct.unpack("<h", self._call(SET_SETTING, WRITE, struct.pack("<Bh", self._settings_order().index(name), value))[:2])[0]

    # -- the expression pedal, the Looper and the order of the presets (protocol 15)
    def pedal(self) -> dict:
        """Where the expression pedal stands ("now"), the highest position since the last question ("peak"), and its calibration."""
        r = self._call(READ_PEDAL, READ)
        if len(r) != 10:
            raise PedalError(1)
        return dict(zip(("now", "peak", "heel", "toe", "switch"), struct.unpack("<5H", r)))

    def calibrate(self, heel: int, toe: int, pressed: int):
        """The positions with the heel down, the toe down, and the toe pressed as hard as it takes to switch. Stored on the pedal."""
        self._call(SET_CALIBRATION, WRITE, struct.pack("<3H", heel, toe, pressed))
        wanted = heel, toe, (toe + pressed + 1) // 2
        self._until(lambda: tuple(self.pedal()[k] for k in ("heel", "toe", "switch")) == wanted)

    def _until(self, there, seconds=3.0):
        """The pedal stores after its answer: ask until it is done."""
        end = time.monotonic() + seconds
        while not there():
            if time.monotonic() > end:
                raise PedalError(NOT_STORED)
            time.sleep(0.03)

    def looper(self) -> dict:
        """"state" (LOOP_...), "waits" = the take waits for the count-in or the drums, "drums" play, "undo" = the last overdub can be taken back ("undone":
        brought back), "beat" of "beats" of the count-in, and in
        frames (LOOP_RATE a second) the "length" of the loop, where it is ("at") and the "room"."""
        r = self._call(READ_LOOPER, READ)
        if len(r) != 16:
            raise PedalError(1)
        state, flags, beat, beats, length, at, room = struct.unpack("<4B3I", r)
        return {"state": state, "waits": bool(flags & 1), "drums": bool(flags & 2), "undo": bool(flags & 4), "undone": bool(flags & 8), "left_out": bool(flags & 16), "beat": beat, "beats": beats, "length": length, "at": at,
                "room": room}

    def looper_press(self, button: int):
        self._call(LOOPER_BUTTON, WRITE, [button])

    def move_preset(self, source: int, target: int):
        """The preset at position `source` goes to `target`, those between move up by one. Only the order is written, and in one piece."""
        self.move_presets([(source, target)])

    def move_presets(self, moves, done=lambda move: None):
        """One after the other; `done` hears of each that is stored."""
        if not moves:
            return
        first = min(map(min, moves))
        names = self.names(first, max(map(max, moves)) + 1 - first)
        for source, target in moves:
            before = list(names)
            names.insert(target - first, names.pop(source - first))
            self._call(MOVE_PRESET, WRITE, [source, target])
            other = next((i for i, name in enumerate(names) if name != before[i]), None)      # the order is stored in one piece: one place tells
            if other is not None:
                self._until(lambda: self.names(first + other, 1) == [names[other]])
            done((source, target))
        self._until(lambda: self.names(first, len(names)) == names)

    def factory_reset(self):
        """Erases the player's presets, cabinets and settings; the pedal restarts. It does not answer."""
        self.t.raw_exchange(FACTORY_RESET, WRITE, b"", reply=False)

    def set_input(self, computer: bool):
        """Protocol 15. True: what the computer plays goes through the effects instead of the guitar, for INPUT_S seconds."""
        self._call(SET_INPUT, WRITE, [int(computer)])

    # -- the drum machine
    def _snapshot(self) -> bytes:
        reply = self.t.raw_exchange(SETTINGS_SNAPSHOT, READ, b"")
        data = bytes(a << 4 | b for a, b in zip(reply[0:256:2], reply[1:256:2]))
        if len(data) != 128:
            raise PedalError(1)
        return data

    def drums(self) -> dict:
        """"on", "style" (index in STYLES), "tempo" (its own; only heard when "from_preset" is off), "volume"."""
        data, now = self._snapshot(), self.t.raw_exchange(RUNTIME_STATUS, READ, b"")
        if len(now) < 20:
            raise PedalError(1)
        out = {name: struct.unpack_from("<h", data, at)[0] for name, at in RHYTHM_AT.items() if at + 2 <= len(data)}
        return {**out, "on": bool(now[0] << 4 | now[1]), "from_preset": out["from_preset"] == 1}

    def set_drums(self, on: bool | None = None, style: int | None = None, tempo: int | None = None, volume: int | None = None):
        """The pedal does not answer these: `drums()` tells what it made of them."""
        for address, value in ((RHYTHM_STYLE, style), (RHYTHM_TEMPO, tempo), (RHYTHM_VOLUME, volume)):
            if value is not None:
                self.t.raw_exchange(address, WRITE, nibble(struct.pack("<H", value)), reply=False)
        if on is not None:                                   # last: it begins with what was just chosen
            self.t.control_change(RHYTHM_ENABLE_CC, 0 if on else 127)

    # -- the tuner (protocol 12)
    def tuner(self) -> dict:
        """What the pedal's tuner hears. "note" and "target" count from E0 (note_name); "cents" is from the target: the note itself
        (chromatic) or a string of the tuning. "chosen" = the string that was chosen, None = the nearest; "tuned" = set of strings.
        "strum" = how far each string of the last strum is off, None = it was not heard; empty = no strum is shown."""
        more = self.hello(cached=True)["protocol"] >= TUNER_MORE_PROTOCOL
        strum = self.hello(cached=True)["protocol"] >= TUNER_STRUM_PROTOCOL
        r = self._call(READ_TUNER, READ, [2] if strum else [1] if more else [])
        if len(r) != (37 if strum else 21 if more else 19):
            raise PedalError(1)
        off = struct.unpack("<7h", r[23:37])[:r[21]] if strum else ()
        cents, target_cents = struct.unpack("<2f", r[11:19])
        return {"open": bool(r[0]), "sounds": bool(r[1]), "note": r[2], "target": r[3], "string": r[4],
                "chosen": None if r[5] == TUNER_NEAREST else r[5], "tuning": r[6], "output": r[7],
                "tuned": {i for i in range(7) if r[8] >> i & 1}, "reference": r[9] | r[10] << 8,
                "note_cents": cents, "cents": target_cents, "capo": r[19] if more else 0, "view": r[20] if more else 0,
                "strum": [cents / 10 if r[22] >> i & 1 else None for i, cents in enumerate(off)]}

    def set_tuner(self, what: int, value: int):
        """TUNER_OPEN with 1 or 0, or, while it is open, one of the other TUNER_ values."""
        self._call(SET_TUNER, WRITE, struct.pack("<BH", what, value))

    def tunings(self) -> list:
        """[(name, notes of the strings from the lowest up)]; the first one, without strings, is chromatic."""
        out, count = [], 1
        while len(out) < count:
            r = self._call(READ_TUNING, READ, [len(out)])
            if len(r) != 22 or r[2] > 7:
                raise PedalError(1)
            count = r[1]
            out.append((r[10:].split(b"\0")[0].decode("ascii", "replace"), tuple(r[3:3 + r[2]])))
        return out

    def set_footswitch(self, block_id: int, value: int):
        """model.FS_*: none, -, +, both, or the toe switch (only for the block the expression pedal is linked to)."""
        self._call(SET_FOOTSWITCH, WRITE, [block_id, value])

    @property
    def midi_switches(self) -> bool:
        return self.hello(cached=True)["protocol"] >= MIDI_SWITCH_PROTOCOL

    def set_midi_switch(self, block_id: int, value: int):
        """1 to model.MIDI_SWITCHES, 0 = none."""
        self._call(SET_MIDI_SWITCH, WRITE, [block_id, value])

    def replace_block(self, position: int, family: int, algorithm: int):
        self._call(REPLACE_BLOCK, WRITE, bytes([position, family]) + struct.pack("<H", algorithm))

    def insert_block(self, position: int, family: int, algorithm: int):
        self._call(INSERT_BLOCK, WRITE, bytes([position, family]) + struct.pack("<H", algorithm))

    def remove_block(self, position: int):
        self._call(REMOVE_BLOCK, WRITE, [position])

    def move_block(self, source: int, target: int):
        self._call(MOVE_BLOCK, WRITE, [source, target])

    def new_patch(self):
        """Make the current slot an empty OpenGP100 patch (keeps its name and levels)."""
        self._call(NEW_PATCH, WRITE)

    @property
    def expression_links(self) -> int:
        """How many knobs the expression pedal of this firmware can move at once."""
        return model.EXPRESSION_LINKS if self.hello(cached=True)["protocol"] >= EXPRESSION_PROTOCOL else 1

    def set_expression(self, block_id: int, index: int, heel: float, toe: float, number: int = 0):
        """Change link `number`, or add one with a number that is not there yet. A knob has one link: another one on it goes."""
        self._call(SET_EXPRESSION, WRITE, bytes([block_id, index]) + struct.pack("<ff", heel, toe) + bytes([number] if number else []))

    def clear_expression(self, number: int | None = None):
        """Remove link `number` (the later ones move up), or all of them."""
        self._call(SET_EXPRESSION, WRITE, [0xFF] if number is None or self.expression_links == 1 else [0xFF, number])

    def set_pedal_volume(self, heel: float, toe: float):
        """The volume of this preset with the expression pedal's heel down, and with its toe down (0-99); twice 99 = the pedal leaves it alone.
        Older firmware cannot: nothing happens."""
        if self.hello(cached=True)["protocol"] >= PEDAL_VOLUME_PROTOCOL:
            self._call(SET_PEDAL_VOLUME, WRITE, struct.pack("<ff", heel, toe))

    def set_volume_before(self, on: bool):
        """Where the expression pedal's volume sits: before the effects or behind them. Valeton's own MIDI message, without an answer."""
        self.t.control_change(VOLUME_POSITION_CC, 0 if on else 127)

    def set_pedal_on_knobs(self, on: bool):
        """What a hard press on the toe does: the expression pedal moves the linked knobs (True) or the volume. The volume stays where the
        pedal left it, and with the heel down that is silence. A foot that presses is at the toe, so the volume goes there first."""
        if (struct.unpack_from("<H", self.read_patch(), model.PEDAL_MOVES_AT)[0] == 1) != on:
            self.t.control_changes(*([(EXPRESSION_VALUE_CC, 127), (EXPRESSION_TARGET_CC, 127)] if on else [(EXPRESSION_TARGET_CC, 0)]))

    def set_fields(self, name: str, level: int, tempo: int):
        """Name (at most 11 printable ASCII characters), level 0-100, tempo 40-250."""
        raw = name.encode("ascii", "replace")
        if len(raw) > NAME_BYTES - 1:
            raise ValueError("a preset name has at most 11 characters")
        self._call(SET_FIELDS, WRITE, raw.ljust(NAME_BYTES, b"\0") + struct.pack("<HH", level, tempo))

    def save(self):
        """Save the current preset into its own slot (the only command that writes flash)."""
        self._call(SAVE, WRITE)

    def wait_saved(self) -> bool:
        """After save(): the pedal answers first and writes its flash then, 20 to 90 ms later. False = not within 2 s."""
        end = time.monotonic() + 2.0
        while self.status()["modified"]:
            if time.monotonic() > end:
                return False
            time.sleep(0.02)
        return True

    def save_as(self, slot: int, name: str):
        """Store a copy of the current preset under `name` in another slot (protocol 5). The current preset keeps its name and
        its unsaved changes."""
        raw = name.encode("ascii", "replace")
        if not raw or len(raw) > NAME_BYTES - 1:
            raise ValueError("a preset name has 1 to 11 characters")
        self._call(SAVE_AS, WRITE, bytes([slot]) + raw.ljust(NAME_BYTES, b"\0"))

    def recall(self, position: int):
        """Load a stored preset; with the current position this discards unsaved edits."""
        self._call(RECALL, WRITE, [position])

    def clear_preset(self, slot: int):
        """Store an empty preset in this slot, in place of everything it held; the slot becomes the current one. The pedal has no
        command that erases a slot, so this writes what it makes for one that was never used: no effects, level 50, 120 BPM."""
        self.recall(slot)
        try:
            self.new_patch()
            self.set_fields(model.EMPTY_NAME, 50, 120)
            if self.status()["position"] != slot:      # a footswitch in the meantime: the preset it chose must not be emptied
                raise PedalError(SWITCHED)
            self.save()
            if not self.wait_saved():
                raise PedalError(NOT_STORED)
        except PedalError:
            self.recall(self.status()["position"])     # as it is stored: nothing half empty stays in the working copy
            raise

    # -- NAM captures (protocol 6)
    def capture_info(self, slot: int):
        """What slot `slot` (0-9) holds: {"name", "length", "crc"}, or None when it is empty."""
        r = self._call(CAPTURE_LIST, READ, [slot])
        if len(r) < 32 or r[0] != slot:
            raise PedalError(1)
        if not r[1]:
            return None
        length, crc = struct.unpack("<HI", r[2:8])
        return {"name": r[8:32].split(b"\0")[0].decode("utf-8", "replace"), "length": length, "crc": crc}

    def captures(self) -> list:
        return [self.capture_info(i) for i in range(CAPTURE_SLOTS)]

    def capture_upload(self, slot: int, blob: bytes, progress=None):
        """Send a capture file (gp100mods.nam.convert_nam) into slot 0-9 and check the pedal stored it.
        progress(sent, total) is called after every piece."""
        if not 0 <= slot < CAPTURE_SLOTS or not 68 <= len(blob) <= 0x2000 or blob[:4] != b"A2F1":
            raise ValueError("not a capture file")
        self._call(CAPTURE_BEGIN, WRITE, bytes([slot]) + struct.pack("<H", len(blob)))
        for offset in range(0, len(blob), CAPTURE_PIECE):
            self._call(CAPTURE_DATA, WRITE, struct.pack("<H", offset) + blob[offset:offset + CAPTURE_PIECE])
            if progress:
                progress(min(offset + CAPTURE_PIECE, len(blob)), len(blob))
        self._call(CAPTURE_COMMIT, WRITE, [slot])
        crc = struct.unpack_from("<I", blob, 8)[0]
        for _ in range(40):                    # the pedal writes its flash after answering
            time.sleep(0.1)
            info = self.capture_info(slot)
            if info and info["crc"] == crc and info["length"] == len(blob):
                return
        raise PedalError(9)

    def capture_delete(self, slot: int):
        self._call(CAPTURE_DELETE, WRITE, [slot])
        for _ in range(40):
            time.sleep(0.1)
            if self.capture_info(slot) is None:
                return
        raise PedalError(9)

    # -- user effect slots (protocol 10): effect-builder recipes, see gp100mods.fxbuilder
    def fx_slot_info(self, slot: int) -> dict:
        """What user effect slot `slot` (0-15) holds: {"slot", "state" (0 empty, 1 ok, 2 needs newer firmware, 3 damaged), "length",
        "cost" (DSP units), "controls", "name"}."""
        r = self._call(FXSLOT_LIST, READ, [slot])
        if len(r) < 19 or r[0] != slot:
            raise PedalError(1)
        return {"slot": slot, "state": r[1], "length": struct.unpack("<H", r[2:4])[0], "cost": r[4], "controls": r[5],
                "name": r[6:19].split(b"\0")[0].decode("ascii", "replace"), "engine": r[19] if len(r) > 19 else 1}

    def fx_slot_usage(self, slot: int) -> list:
        """Positions (0-based) of the stored presets that use user effect slot `slot`."""
        r = self._call(FXSLOT_USAGE, READ, [slot])
        if not r or len(r) < 1 + r[0]:
            raise PedalError(1)
        return list(r[1:1 + r[0]])

    def fx_slots(self) -> list:
        return [self.fx_slot_info(i) for i in range(FXSLOT_SLOTS)]

    def fx_slot_blob(self, slot: int) -> bytes | None:
        """The recipe blob stored in the slot (None when empty)."""
        info = self.fx_slot_info(slot)
        if info["state"] == 0:
            return None
        out = b""
        while len(out) < info["length"]:
            r = self._call(FXSLOT_READ, READ, bytes([slot]) + struct.pack("<H", len(out)))
            if len(r) < 6 or r[0] != slot or len(r) == 5:
                raise PedalError(1)
            out += bytes(r[5:])
        return out[:info["length"]]

    def fx_slot_write(self, slot: int, blob: bytes, progress=None):
        """Send a recipe blob (gp100mods.fxbuilder.compile_recipe) into slot 0-15 and check the pedal stored it."""
        if not 0 <= slot < FXSLOT_SLOTS or not 16 <= len(blob) <= FXSLOT_MAX_BLOB or blob[:4] != b"OGFX":
            raise ValueError("not an effect recipe")
        if struct.unpack_from("<H", blob, 6)[0] > self.fx_slot_info(slot)["engine"]:
            raise PedalError(11)              # the recipe needs a newer engine than the pedal's firmware has
        self._call(FXSLOT_BEGIN, WRITE, bytes([slot]) + struct.pack("<H", len(blob)))
        for offset in range(0, len(blob), FXSLOT_PIECE):
            self._call(FXSLOT_DATA, WRITE, struct.pack("<H", offset) + blob[offset:offset + FXSLOT_PIECE])
            if progress:
                progress(min(offset + FXSLOT_PIECE, len(blob)), len(blob))
        self._call(FXSLOT_COMMIT, WRITE, [slot])
        for _ in range(40):                    # the pedal writes its flash after answering
            time.sleep(0.1)
            info = self.fx_slot_info(slot)
            if info["state"] != 0 and info["length"] == len(blob) and self.fx_slot_blob(slot) == blob:
                return
        raise PedalError(9)

    def fx_slot_replace(self, slot: int, blob: bytes, progress=None):
        """fx_slot_write(), and the presets that use the slot follow knobs that moved. A preset stores knob values and expression
        links by position, so each of them is loaded, changed and saved; then the current one is loaded again.
        ValueError = the current preset has unsaved changes, which that would throw away: nothing was written."""
        came_from = self._knobs_came_from(slot, blob)
        usage = self.fx_slot_usage(slot) if came_from else []
        if not usage:
            self.fx_slot_write(slot, blob, progress)
            return
        status = self.status()
        if status["modified"]:
            raise ValueError(tr("The knobs moved, so the presets that use this effect are changed too. Save or discard the changes "
                                "to the current preset first."))
        back, before = status["position"], {}
        try:
            for position in usage:                       # all read before the new effect is there: it could change what they load as
                self.recall(position)
                record = self.read_patch()
                blocks = [b for b in model.read_chain(record) if (b.family, b.algorithm_id) == (model.MODULATION_FAMILY, FXSLOT_BASE_ID + slot)]
                before[position] = (blocks, model.read_links(record), struct.unpack_from("<H", record, model.PEDAL_MOVES_AT)[0] == 1,
                                    record[model.EXP_START + model.EXP_TOE_SWITCH])
            self.fx_slot_write(slot, blob, progress)
            for position, (blocks, links, on_knobs, toe) in before.items():
                self.recall(position)
                self._move_knobs(came_from, blocks, links, on_knobs, toe)
                if self.status()["position"] != position:         # a footswitch: do not save into another preset
                    raise PedalError(SWITCHED)
                self.save()
                if not self.wait_saved():
                    raise PedalError(NOT_STORED)
        finally:
            self.recall(back)

    def _knobs_came_from(self, slot: int, blob: bytes) -> list | None:
        """For each knob of the new effect: (its place in the one the slot holds now, or None for a new knob; its default).
        None = nothing to move: an empty slot, another effect, or every knob where it was."""
        from ..fxbuilder import blob_to_recipe
        try:
            old, new = blob_to_recipe(self.fx_slot_blob(slot)), blob_to_recipe(blob)
        except Exception:                                        # noqa: BLE001  (empty or unreadable slot)
            return None
        names, knobs = [c["name"] for c in old["controls"]], new["controls"]
        same_names = sorted(names) == sorted(c["name"] for c in knobs)
        if not same_names and old["name"] != new["name"]:
            return None
        found = [names.index(c["name"]) if c["name"] in names else None for c in knobs]
        if len(names) == len(knobs):                             # a renamed knob stayed where it was
            found = [i if i is not None or i_new in found else i_new for i_new, i in enumerate(found)]
        if found == list(range(len(names))):
            return None
        return [(i, c["default"]) for i, c in zip(found, knobs)]

    def _move_knobs(self, came_from, blocks, links, on_knobs, toe):
        """In the loaded preset: what `blocks` and `links` (read before) held goes to the knobs' new places."""
        for b in blocks:
            for new, (old, default) in enumerate(came_from):
                self.set_param(b.id, new, default if old is None else b.values[old])
        ids = {b.id for b in blocks}
        places = {old: new for new, (old, _) in enumerate(came_from) if old is not None}
        moved = [replace(x, parameter=places.get(x.parameter)) if x.block_id in ids else x for x in links]
        if moved == links:
            return
        self.clear_expression()                                  # one by one they would push each other out
        kept = [x for x in moved if x.parameter is not None]
        for number, x in enumerate(kept):
            self.set_expression(x.block_id, x.parameter, x.heel, x.toe, number)
        if 0 < toe <= len(links) and any(x.block_id == links[toe - 1].block_id for x in kept):
            self.set_footswitch(links[toe - 1].block_id, model.FS_TOE)
        if on_knobs and kept:
            self.set_pedal_on_knobs(True)

    def fx_recipes(self) -> dict:
        """All user effect slots as recipes: {slot: recipe dict (gp100mods.fxbuilder.blob_to_recipe), {"name"} if the pedal refuses
        it (newer firmware / damaged), None if empty}."""
        from ..fxbuilder import blob_to_recipe
        out = {}
        for i in range(FXSLOT_SLOTS):
            info = self.fx_slot_info(i)
            if info["state"] == 0:
                out[i] = None
                continue
            try:
                out[i] = blob_to_recipe(self.fx_slot_blob(i)) if info["state"] == 1 else {"name": info["name"]}
            except Exception:
                out[i] = {"name": "Bad FX"}
        return out

    def fx_slot_delete(self, slot: int):
        self._call(FXSLOT_DELETE, WRITE, [slot])
        for _ in range(40):
            time.sleep(0.1)
            if self.fx_slot_info(slot)["state"] == 0:
                return
        raise PedalError(9)

    # -- user cab IRs (Valeton's commands, also on stock firmware)
    def cab_info(self, slot: int):
        """What user cab slot `slot` (0-19) holds: {"name", "checksum", "metadata"}, or None when it has no name."""
        r = self.t.raw_exchange(CAB_DATA, READ, bytes([slot]))
        if len(r) != 75 or r[0] != slot or any(b > 15 for b in r[1:]):
            raise PedalError(1)
        crc = struct.unpack("<I", bytes(r[67 + 2 * i] << 4 | r[68 + 2 * i] for i in range(4)))[0]
        if crc != zlib.crc32(r[:67]):
            raise PedalError(1)
        meta = bytes(r[1 + 2 * i] << 4 | r[2 + 2 * i] for i in range(32))
        checksum = r[65] << 4 | r[66]
        if meta == bytes(32) or meta == b"\xff" * 32:
            return {"name": None, "checksum": checksum, "metadata": meta}
        return {"name": meta[:16].split(b"\0")[0].decode("ascii", "replace"), "checksum": checksum, "metadata": meta}

    def cabs(self) -> list:
        return [self.cab_info(i) for i in range(CAB_SLOTS)]

    def cab_upload(self, slot: int, record: bytes, progress=None):
        """Send a cab record (gp100mods.cab.convert_wav) into user slot 0-19 and wait until the pedal reports it stored."""
        if not 0 <= slot < CAB_SLOTS or len(record) != CAB_RECORD:
            raise ValueError("not a cab record")
        nibbles = bytearray()
        for b in record:
            nibbles += bytes([b >> 4, b & 15])
        nibbles += bytes([15]) * (CAB_CHUNKS * CAB_CHUNK_NIBBLES - len(nibbles))
        for chunk in range(CAB_CHUNKS):
            part = bytes(nibbles[chunk * CAB_CHUNK_NIBBLES:(chunk + 1) * CAB_CHUNK_NIBBLES])
            total = sum(part) & 0xFF
            payload = bytes([slot, chunk >> 7, chunk & 0x7F]) + part + bytes([total >> 4, total & 15])
            ack = self.t.raw_exchange(CAB_DATA, WRITE, payload)
            if ack != payload[:3] + b"\x01":
                raise PedalError(10)
            if progress:
                progress(chunk + 1, CAB_CHUNKS)
        want = sum((b >> 4) + (b & 15) for b in record[32:]) & 0xFF
        self._wait_cab(slot, lambda info: info["checksum"] == want and info["metadata"] == record[:32])

    def _wait_cab(self, slot, done):
        for _ in range(40):                    # the pedal writes its flash after answering
            time.sleep(0.1)
            if done(self.cab_info(slot)):
                return
        raise PedalError(9)

    def cab_delete(self, slot: int):
        """Empty user cab slot `slot` (0-19). A cabinet in a preset that plays it is silent then."""
        if not 0 <= slot < CAB_SLOTS:
            raise ValueError("no such cab slot")
        self._call(CABINET_DELETE, WRITE, [slot])
        self._wait_cab(slot, lambda info: info["metadata"] == b"\xff" * 32)

    def cab_rename(self, slot: int, name: str):
        if not 0 <= slot < CAB_SLOTS:
            raise ValueError("no such cab slot")
        raw = name.encode("ascii", "replace")
        if not raw or len(raw) > 16:
            raise ValueError("a cab name has 1 to 16 letters")
        old = self.cab_info(slot)["metadata"]
        meta = raw.ljust(16, b"\0") + (old[16:] if old != b"\xff" * 32 else bytes(16))
        meta = meta[:16] + bytes(b & 0x7F for b in meta[16:])
        self.t.raw_exchange(CAB_RENAME, WRITE, nibble(struct.pack("<H", slot)) + meta, reply=False)
        self._wait_cab(slot, lambda info: info["metadata"] == meta)


def nibble(data: bytes) -> bytes:
    return b"".join(bytes([b >> 4, b & 15]) for b in data)
