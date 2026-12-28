"""The last minutes of what was played, always at hand: nobody presses Record before the good riff. No Qt.

Kept in memory as 24-bit samples (79 MB for five minutes, only while it is on). Long pauses are left out, so the minutes are minutes of playing."""
from __future__ import annotations

import threading
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

RATE = 44100
PIECE = 4096                    # frames that are kept or left out together (93 ms)
MINUTES = 5
QUIET = 10 ** (-60 / 20)        # a peak below this is a pause; the hum of a high-gain preset may lie above it, then the pause is kept
SOFT = 220                      # frames of a file that fade in, and out: it may begin in the middle of a note
PAUSE = 3.0                     # seconds of a pause that stay
BOTH, LEFT, RIGHT, DRY = "both", "left", "right", "dry"          # which of the two USB sides has the effects; DRY = none of them


@dataclass
class Piece:
    sound: np.ndarray           # frames x 2 sides x 3 bytes
    sides: str
    loud: bool


def pack(x: np.ndarray) -> np.ndarray:
    """-1 to 1 -> 24 bits, the lowest byte first, as a WAV file has them."""
    n = np.rint(np.clip(x, -1, 1) * 8388607.0).astype("<i4")
    return n.view(np.uint8).reshape(*x.shape, 4)[..., :3].copy()


def soft_ends(sound: np.ndarray) -> np.ndarray:
    """Without the click of a file that begins or ends in the middle of a note. Changes `sound`, which is packed."""
    n = min(SOFT, len(sound) // 2)
    for part, ramp in ((sound[:n], np.linspace(0, 1, n)), (sound[len(sound) - n:], np.linspace(1, 0, n))):
        wide = np.zeros((*part.shape[:2], 4), np.uint8)
        wide[..., 1:] = part
        part[...] = pack(wide.view("<i4")[..., 0] / 2 ** 31 * ramp[:, None])
    return sound


class Memory:
    """`feed` in the recording thread, everything else in any."""

    def __init__(self, seconds: float = MINUTES * 60):
        self._lock, self._pieces = threading.Lock(), deque(maxlen=max(1, round(seconds * RATE / PIECE)))
        self.clear()

    def clear(self):
        with self._lock:
            self._pieces.clear()
            self._parts, self._count, self._sides = [], 0, None
            self._still, self._before = 0, None                   # quiet pieces in a row; the last one that was left out

    def feed(self, block: np.ndarray, sides: str = BOTH):
        with self._lock:
            if sides != self._sides:
                self._close()                                     # a piece has the effects on the same side from end to end
                self._sides = sides
            while len(block):
                part, block = block[:PIECE - self._count], block[PIECE - self._count:]
                self._parts.append(part.copy())
                self._count += len(part)
                if self._count == PIECE:
                    self._close()

    def _close(self):
        if not self._count:
            return
        x = np.concatenate(self._parts)
        self._parts, self._count = [], 0
        piece = Piece(pack(x), self._sides, bool(np.abs(x).max() >= QUIET))
        self._still = 0 if piece.loud else self._still + 1
        if self._still * PIECE > PAUSE * RATE:
            self._before = piece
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

    def take(self, seconds: float | None = None) -> tuple:
        """(what was heard, the dry guitar or None), up to `seconds` before the last note ended. Frames x sides x 3 bytes; None = nothing was played."""
        pieces = self._played()
        if not pieces:
            return None, None
        heard = np.concatenate([p.sound[:, {LEFT: [0, 0], RIGHT: [1, 1]}.get(p.sides, [0, 1])] for p in pieces])
        dry = None
        if all(p.sides in (LEFT, RIGHT) for p in pieces):         # else there is no dry guitar, or nothing but it
            dry = np.concatenate([p.sound[:, [int(p.sides == LEFT)]] for p in pieces])
        first = 0 if seconds is None else max(0, len(heard) - round(seconds * RATE))
        return soft_ends(heard[first:]), None if dry is None else soft_ends(dry[first:])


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
