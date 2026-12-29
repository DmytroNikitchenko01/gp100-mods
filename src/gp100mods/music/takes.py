"""The last minutes of what was played, always at hand: nobody presses Record before the good riff. No Qt.

Kept in memory as 24-bit samples (16 MB a minute, only while it is on). Long pauses are left out, so the minutes are minutes of playing.
Each piece knows the preset it was played with."""
from __future__ import annotations

import re
import threading
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

RATE = 44100
PIECE = 4096                    # frames that are kept or left out together (93 ms)
MINUTES = 5                     # unless the player chooses another of LENGTHS
LENGTHS = (2, 5, 10, 15, 30)
STAMP = "%Y-%m-%d %H-%M-%S"       # how a file begins, for time.strftime
QUIET = 10 ** (-60 / 20)        # a peak below this is a pause; the hum of a high-gain preset may lie above it, then the pause is kept
STEP = 256                      # frames for one point of the picture
SOFT = 220                      # frames of a file that fade in, and out: it may begin in the middle of a note
PAUSE = 3.0                     # seconds of a pause that stay
REST = 2.0                      # so long without a note divides one take from the next
SOFTER = 10 ** (-30 / 20)       # below the loud notes of the same preset by this much is no note: hum, or the end of one that rings
RING = 1.5                      # seconds a last note may ring on
TAKE = 1.0                      # shorter ones are a knock or a cable
BOTH, LEFT, RIGHT, DRY = "both", "left", "right", "dry"          # which of the two USB sides has the effects; DRY = none of them


@dataclass
class Piece:
    sound: np.ndarray           # frames x 2 sides x 3 bytes
    sides: str
    loud: bool
    preset: tuple | None = None  # (slot, name), None = not known
    peaks: np.ndarray | None = None
    after_gap: bool = False      # a pause was left out before it


@dataclass
class Clip:
    """What the memory had at one moment, to look at, listen to and cut. Seconds count from its beginning."""
    pieces: list

    def __post_init__(self):
        self.starts = np.cumsum([0] + [len(p.sound) for p in self.pieces])
        self.frames = int(self.starts[-1])

    @property
    def seconds(self) -> float:
        return self.frames / RATE

    @property
    def has_dry(self) -> bool:
        return bool(self.pieces) and all(p.sides in (LEFT, RIGHT) for p in self.pieces)       # else there is no dry guitar, or nothing but it

    def stretches(self) -> list:
        """[(from, to, preset)] in seconds: what was played with which preset."""
        out = []
        for i, p in enumerate(self.pieces):
            a, b = self.starts[i] / RATE, self.starts[i + 1] / RATE
            if out and out[-1][2] == p.preset:
                out[-1] = (out[-1][0], b, p.preset)
            else:
                out.append((a, b, p.preset))
        return out

    def main_preset(self, a: float = 0, b: float = 1e9) -> tuple | None:
        """The one heard longest between two moments."""
        long = {}
        for x, y, preset in self.stretches():
            if preset is not None:
                long[preset] = long.get(preset, 0) + max(0, min(b, y) - max(a, x))
        best = max(long, key=long.get, default=None)
        return best if best is not None and long[best] > 0 else None

    def gaps(self) -> list:
        """Seconds where a long pause was left out."""
        return [self.starts[i] / RATE for i, p in enumerate(self.pieces) if p.after_gap and i]

    def takes(self) -> list:
        """[(from, to)] in seconds: what was played in one go, between two rests. A long pause that was left out is a rest too."""
        peaks, rate = self.peaks(), RATE / STEP
        played = np.zeros(len(peaks), bool)
        for a, b, _ in self.stretches():                           # a clean preset is softer than a lead
            part = slice(round(a * rate), max(round(a * rate) + 1, round(b * rate)))
            if len(peaks[part]):
                played[part] = peaks[part] >= max(QUIET, float(np.percentile(peaks[part], 95)) * SOFTER)
        at = np.flatnonzero(played) / rate
        if not len(at):
            return []
        cuts = np.asarray(self.gaps())
        new = np.diff(at) > REST
        if len(cuts):
            new |= np.searchsorted(cuts, at[1:] + .5 / rate) > np.searchsorted(cuts, at[:-1] + .5 / rate)
        first, last = np.concatenate([[True], new]), np.concatenate([new, [True]])
        spans = [(float(a), float(b) + 1 / rate) for a, b in zip(at[first], at[last]) if b - a >= TAKE]
        out = []
        for i, (a, b) in enumerate(spans):
            low = max([0.0, *(g for g in cuts if g <= a + 1 / rate), *(out[-1][1:] if out else ())])
            high = min([self.seconds, *(g for g in cuts if g >= b - 1 / rate), *((spans[i + 1][0] - .2,) if i + 1 < len(spans) else ())])
            out.append((float(max(low, a - .2)), float(min(high, b + RING))))
        return out

    def _part(self, a: float, b: float, sides) -> np.ndarray:
        """Packed frames from second a to b."""
        first, last = max(0, round(a * RATE)), min(self.frames, round(b * RATE))
        out = []
        for i in range(max(0, int(np.searchsorted(self.starts, first, "right")) - 1), len(self.pieces)):
            at, p = int(self.starts[i]), self.pieces[i]
            if at >= last:
                break
            out.append(p.sound[max(0, first - at):last - at][:, sides(p)])
        return np.concatenate(out) if out else np.zeros((0, len(sides(self.pieces[0])) if self.pieces else 2, 3), np.uint8)

    def heard(self, a: float = 0, b: float = 1e9) -> np.ndarray:
        """Packed, two sides: the side with the effects in both ears when the other one is dry."""
        return self._part(a, b, lambda p: {LEFT: [0, 0], RIGHT: [1, 1]}.get(p.sides, [0, 1]))

    def dry(self, a: float = 0, b: float = 1e9) -> np.ndarray | None:
        return self._part(a, b, lambda p: [int(p.sides == LEFT)]) if self.has_dry else None

    def cut(self, a: float = 0, b: float = 1e9) -> tuple:
        """(what was heard, the dry guitar or None), ready for `save`."""
        dry = self.dry(a, b)
        return soft_ends(self.heard(a, b)), None if dry is None else soft_ends(dry)

    def peaks(self) -> np.ndarray:
        """The loudest sample of every STEP frames, 0 to 1, to draw it."""
        out = np.zeros(-(-self.frames // STEP) + 1, np.float32)
        for i, p in enumerate(self.pieces):
            at = int(self.starts[i]) // STEP
            here = out[at:at + len(p.peaks)]
            np.maximum(here, p.peaks[:len(here)], out=here)
        return out[:-(-self.frames // STEP)]


def pack(x: np.ndarray) -> np.ndarray:
    """-1 to 1 -> 24 bits, the lowest byte first, as a WAV file has them."""
    n = np.rint(np.clip(x, -1, 1) * 8388607.0).astype("<i4")
    return n.view(np.uint8).reshape(*x.shape, 4)[..., :3].copy()


def unpack(sound: np.ndarray) -> np.ndarray:
    wide = np.zeros((*sound.shape[:2], 4), np.uint8)
    wide[..., 1:] = sound
    return wide.view("<i4")[..., 0] / 2 ** 31


def soft_ends(sound: np.ndarray) -> np.ndarray:
    """Without the click of a file that begins or ends in the middle of a note. Changes `sound`, which is packed."""
    n = min(SOFT, len(sound) // 2)
    for part, ramp in ((sound[:n], np.linspace(0, 1, n)), (sound[len(sound) - n:], np.linspace(1, 0, n))):
        part[...] = pack(unpack(part) * ramp[:, None])
    return sound


class Memory:
    """`feed` in the recording thread, everything else in any."""

    def __init__(self, seconds: float = MINUTES * 60):
        self._lock, self._pieces = threading.Lock(), deque(maxlen=self._room(seconds))
        self.preset, self._paused = None, False                   # what plays now; nothing is kept while the app itself is heard
        self.clear()

    @staticmethod
    def _room(seconds: float) -> int:
        return max(1, round(seconds * RATE / PIECE))

    def resize(self, seconds: float):
        """A shorter memory forgets the oldest."""
        with self._lock:
            self._pieces = deque(self._pieces, maxlen=self._room(seconds))

    def clear(self):
        with self._lock:
            self._pieces.clear()
            self._parts, self._count, self._sides = [], 0, None
            self._broken = self._soft = False                     # the next piece comes after a hole, and begins softly
            self._still, self._before = 0, None                   # quiet pieces in a row; the last one that was left out

    def feed(self, block: np.ndarray, sides: str = BOTH):
        with self._lock:
            if self._paused:
                return
            if self._soft and len(block):                        # what goes on after a hole begins softly
                block = block.copy()
                n = min(SOFT, len(block))
                block[:n] *= np.linspace(0, 1, n, dtype=block.dtype)[:, None]
                self._soft = False
            if sides != self._sides:
                self._close()                                     # a piece has the effects on the same side from end to end
                self._sides = sides
            while len(block):
                part, block = block[:PIECE - self._count], block[PIECE - self._count:]
                self._parts.append(part.copy())
                self._count += len(part)
                if self._count == PIECE:
                    self._close()

    def pause(self, on: bool):
        """While the app plays something itself: the pedal may send it back."""
        with self._lock:
            if on and not self._paused:
                if self._count:
                    last = self._parts[-1]
                    n = min(SOFT, len(last))
                    last[len(last) - n:] *= np.linspace(1, 0, n, dtype=last.dtype)[:, None]
                elif self._pieces:
                    end = self._pieces[-1].sound = self._pieces[-1].sound.copy()       # a Clip may have the other one
                    n = min(SOFT, len(end))
                    end[len(end) - n:] = pack(unpack(end[len(end) - n:]) * np.linspace(1, 0, n)[:, None])
                self._close()
                self._broken = self._soft = bool(self._pieces)
            self._paused = on

    def plays(self, preset: tuple | None, late: float = 0):
        """The preset that plays since `late` seconds."""
        with self._lock:
            if preset != self.preset:
                before, self.preset = self.preset, preset
                for i in range(1, min(len(self._pieces), round(late * RATE / PIECE)) + 1):
                    if self._pieces[-i].preset != before:
                        break                                     # it did not play that long
                    self._pieces[-i].preset = preset

    def _close(self):
        if not self._count:
            return
        x = np.concatenate(self._parts)
        self._parts, self._count = [], 0
        peaks = np.maximum.reduceat(np.abs(x).max(1), np.arange(0, len(x), STEP))
        piece = Piece(pack(x), self._sides, bool(peaks.max() >= QUIET), self.preset, peaks, self._broken)
        self._broken = False
        self._still = 0 if piece.loud else self._still + 1
        if self._still * PIECE > PAUSE * RATE:
            self._before, piece.after_gap = piece, True
            return
        if self._before is not None:                              # the soft beginning of a note may lie in it
            self._pieces.append(self._before)
            self._before = None
        self._pieces.append(piece)

    def _played(self) -> list:
        """Without the silence before the first note and after the last one, but for one piece each."""
        with self._lock:
            pieces = list(self._pieces)
        loud = [i for i, p in enumerate(pieces) if p.loud]
        return pieces[max(0, loud[0] - 1):loud[-1] + 2] if loud else []

    @property
    def seconds(self) -> float:
        return sum(len(p.sound) for p in self._played()) / RATE

    def clip(self) -> Clip:
        return Clip(self._played())

    def take(self, seconds: float | None = None) -> tuple:
        """(what was heard, the dry guitar or None), up to `seconds` before the last note ended. Frames x sides x 3 bytes; None = nothing was played."""
        clip = self.clip()
        if not clip.pieces:
            return None, None
        return clip.cut(0 if seconds is None else max(0, clip.seconds - seconds))


def file_name(when: str, title: str) -> str:
    """Only what every file system allows."""
    plain = re.sub(r"[^\w +#&-]", " ", title)                             # not inside the f-string: Python 3.10 refuses a backslash there
    return " ".join(f"{when} {plain}".split())


def free_name(folder: Path, name: str) -> str:
    """`name`, or with a number behind it when there is such a file."""
    out, n = name, 2
    while any((folder / f"{out}{more}.wav").exists() for more in ("", " dry")):
        out, n = f"{name} ({n})", n + 1
    return out


def write(path: Path, sound: np.ndarray):
    """Through a second file: a full disk never leaves half of it."""
    part = path.with_suffix(".part")
    try:
        with wave.open(str(part), "wb") as f:
            f.setnchannels(sound.shape[1])
            f.setsampwidth(3)
            f.setframerate(RATE)
            f.writeframes(sound.tobytes())
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)


def save(folder: Path, name: str, heard: np.ndarray, dry: np.ndarray | None) -> list:
    """The files that were written."""
    folder.mkdir(parents=True, exist_ok=True)
    name = free_name(folder, name)
    files = [(folder / f"{name}.wav", heard)] + ([(folder / f"{name} dry.wav", dry)] if dry is not None else [])
    for path, sound in files:
        write(path, sound)
    return [path for path, _ in files]
