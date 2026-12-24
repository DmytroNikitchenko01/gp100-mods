"""The guitar's neck: instruments and tunings, where notes lie, and the shapes players learn (boxes, CAGED, triads, chord grips). The shapes
are computed from the tuning, so they are right for any number of strings and any tuning; CAGED exists only where its fixed grips do."""
from __future__ import annotations

import itertools
from dataclasses import asdict, dataclass, replace

from .theory import SCALES, NoteSet, note_name, parse_note, pitch_class, semitones

STRINGS, FRETS = range(4, 10), range(12, 31)


def _t(text):
    return tuple(parse_note(n) for n in text.split())


# number of strings -> {name: notes from the lowest string up}
TUNINGS = {
    6: {"Standard": _t("E2 A2 D3 G3 B3 E4"), "Drop D": _t("D2 A2 D3 G3 B3 E4"), "Half step down": _t("Eb2 Ab2 Db3 Gb3 Bb3 Eb4"),
        "Whole step down (D)": _t("D2 G2 C3 F3 A3 D4"), "Drop C#": _t("C#2 G#2 C#3 F#3 A#3 D#4"), "Drop C": _t("C2 G2 C3 F3 A3 D4"),
        "C standard": _t("C2 F2 Bb2 Eb3 G3 C4"), "Drop B": _t("B1 F#2 B2 E3 G#3 C#4"), "Drop A": _t("A1 E2 A2 D3 F#3 B3"),
        "B standard": _t("B1 E2 A2 D3 F#3 B3"), "DADGAD": _t("D2 A2 D3 G3 A3 D4"), "Open G": _t("D2 G2 D3 G3 B3 D4"),
        "Open D": _t("D2 A2 D3 F#3 A3 D4"), "Open E": _t("E2 B2 E3 G#3 B3 E4"), "Open C": _t("C2 G2 C3 G3 C4 E4"),
        "All fourths": _t("E2 A2 D3 G3 C4 F4")},
    7: {"Standard": _t("B1 E2 A2 D3 G3 B3 E4"), "Drop A": _t("A1 E2 A2 D3 G3 B3 E4"), "Half step down": _t("Bb1 Eb2 Ab2 Db3 Gb3 Bb3 Eb4"),
        "Whole step down (A)": _t("A1 D2 G2 C3 F3 A3 D4"), "Drop G": _t("G1 D2 G2 C3 F3 A3 D4")},
    8: {"Standard": _t("F#1 B1 E2 A2 D3 G3 B3 E4"), "Drop E": _t("E1 B1 E2 A2 D3 G3 B3 E4"), "Half step down": _t("F1 Bb1 Eb2 Ab2 Db3 Gb3 Bb3 Eb4")},
    9: {"Standard": _t("C#1 F#1 B1 E2 A2 D3 G3 B3 E4")},
    4: {"Bass": _t("E1 A1 D2 G2"), "Bass, drop D": _t("D1 A1 D2 G2")},
    5: {"Bass": _t("B0 E1 A1 D2 G2"), "Open G (Keith Richards)": _t("G2 D3 G3 B3 D4")},
}


@dataclass(frozen=True)
class Instrument:
    name: str = "Guitar"
    strings: tuple = TUNINGS[6]["Standard"]            # open notes from the lowest string up
    frets: int = 22
    left_handed: bool = False

    def __post_init__(self):
        if len(self.strings) not in STRINGS or self.frets not in FRETS or not all(12 <= n <= 90 for n in self.strings):
            raise ValueError("not an instrument this app can show")

    def pitch(self, string: int, fret: int) -> int:
        return self.strings[string] + fret

    def places(self, midi: int) -> list[tuple[int, int]]:
        """Every (string, fret) that sounds this note. Usually several: the sound alone does not tell which one was played."""
        return [(s, midi - n) for s, n in enumerate(self.strings) if 0 <= midi - n <= self.frets]

    @property
    def tuning_name(self) -> str:
        return next((name for name, notes in TUNINGS.get(len(self.strings), {}).items() if notes == self.strings), "")

    @property
    def tuning_notes(self) -> str:
        return " ".join(note_name(n, False) for n in self.strings)

    def to_json(self) -> dict:
        return {**asdict(self), "strings": [note_name(n) for n in self.strings]}

    @staticmethod
    def from_json(d: dict) -> Instrument:
        return Instrument(str(d["name"]), tuple(parse_note(n) for n in d["strings"]), int(d["frets"]), bool(d.get("left_handed")))

    def tuned(self, strings) -> Instrument:
        return replace(self, strings=tuple(strings))


@dataclass(frozen=True)
class Shape:
    """A part of the neck that is learned as one: `places` in playing order from the lowest note."""
    name: str
    places: tuple

    @property
    def frets(self) -> tuple[int, int]:
        used = [f for _, f in self.places if f] or [0]
        return min(used), max(used)


def scale_places(instrument: Instrument, root: str, notes: NoteSet) -> list[tuple[int, int]]:
    classes = {(pitch_class(root) + s) % 12 for s in notes.steps}
    return [(s, f) for s, n in enumerate(instrument.strings) for f in range(instrument.frets + 1) if (n + f) % 12 in classes]


def boxes(instrument: Instrument, root: str, notes: NoteSet) -> list[Shape]:
    """The positions of a scale from the nut up. Five notes: two on a string (the five pentatonic boxes, box 1 starts on the root).
    Seven notes: three on a string. Blues scales: the box of the pentatonic inside, with the blue notes that lie in it."""
    steps = sorted({s % 12 for s in notes.steps})
    extra = {"blues": "b5", "major_blues": "b3"}.get(notes.id)
    if extra:
        steps.remove(semitones(extra))
    per_string = {5: 2, 7: 3}.get(len(steps))
    if per_string is None:
        return []
    base, out = pitch_class(root), []
    classes = [(base + s) % 12 for s in steps]
    low = instrument.strings[0]
    for number, first in enumerate(classes):
        start = low + (first - low) % 12
        for start in (start, start + 12):
            midi, index, places = start, number, []
            for string in range(len(instrument.strings)):
                for _ in range(per_string):
                    places.append((string, midi - instrument.strings[string]))
                    index += 1
                    midi += (classes[index % len(classes)] - midi) % 12
            frets = [f for _, f in places]
            if min(frets) >= 0 and max(frets) <= instrument.frets and max(frets) - min(frets) <= 12:
                break
        else:
            continue
        if extra:
            blue, lo, hi = (base + semitones(extra)) % 12, min(frets), max(frets)
            places += [(s, f) for s, n in enumerate(instrument.strings) for f in range(lo, hi + 1) if (n + f) % 12 == blue
                       and any(p == s and abs(f - q) <= 2 for p, q in places)]
            places.sort(key=lambda p: (instrument.pitch(*p), p[0]))
            seen = set()
            places = [p for p in places if instrument.pitch(*p) not in seen and not seen.add(instrument.pitch(*p))]
        out.append(Shape(str(number + 1), tuple(places)))
    return out


# The five open grips that CAGED moves up the neck, for the six highest strings in standard distances: the string the root is on, and for
# every string the fret from the root's fret (None = not played)
_CAGED = {
    "maj": {"C": (1, (None, 0, -1, -3, -2, -3)), "A": (1, (None, 0, 2, 2, 2, 0)), "G": (0, (0, -1, -3, -3, -3, 0)), "E": (0, (0, 2, 2, 1, 0, 0)),
            "D": (2, (None, None, 0, 2, 3, 2))},
    "min": {"C": (1, (None, 0, -2, -3, -2, None)), "A": (1, (None, 0, 2, 2, 1, 0)), "G": (0, (0, -2, -3, -3, 0, 0)), "E": (0, (0, 2, 2, 0, 0, 0)),
            "D": (2, (None, None, 0, 2, 3, 1))},
}
_DISTANCES = (5, 5, 5, 4, 5)


def has_caged(instrument: Instrument) -> bool:
    top = instrument.strings[-6:]
    return len(top) == 6 and tuple(b - a for a, b in zip(top, top[1:])) == _DISTANCES


def caged(instrument: Instrument, root: str, minor: bool = False) -> list[Shape]:
    """The five CAGED grips of a major or minor chord, from the nut up."""
    if not has_caged(instrument):
        return []
    skip, out = len(instrument.strings) - 6, []
    for letter, (on, grip) in _CAGED["min" if minor else "maj"].items():
        fret = (pitch_class(root) - instrument.strings[skip + on]) % 12
        while fret + min(g for g in grip if g is not None) < 0:
            fret += 12
        places = tuple((skip + s, fret + g) for s, g in enumerate(grip) if g is not None)
        if max(f for _, f in places) <= instrument.frets:
            out.append(Shape(letter, places))
    return sorted(out, key=lambda s: min(f for _, f in s.places))


# The major scale around each of those grips: the string the root is on, and for every string the frets from the root's fret. In the order
# they follow each other up the neck. The E shape starts on the root, the others hold every note under the hand.
_CAGED_SCALE = {
    "E": (0, ((0, 2), (-1, 0, 2), (-1, 1, 2), (-1, 1, 2), (0, 2), (-1, 0, 2))),
    "D": (2, ((0, 2, 3), (0, 2), (-1, 0, 2), (-1, 0, 2), (0, 2, 3), (0, 2, 3))),
    "C": (1, ((-3, -2, 0), (-3, -1, 0), (-3, -1, 0), (-3, -1), (-3, -2, 0), (-3, -2, 0))),
    "A": (1, ((0, 2), (-1, 0, 2), (-1, 0, 2), (-1, 1, 2), (0, 2, 3), (0, 2))),
    "G": (0, ((-3, -1, 0), (-3, -1, 0), (-3, -1), (-4, -3, -1), (-3, -2, 0), (-3, -1, 0))),
}
# The modes are the major scale counted from another of its notes (0 = the major scale itself), so they are played in its shapes.
_MODE = {"major": 0, "ionian": 0, "dorian": 1, "phrygian": 2, "lydian": 3, "mixolydian": 4, "minor": 5, "aeolian": 5, "locrian": 6}
# A shape is named after the chord shape around the mode's own root: that many shapes on from the major one of the same notes
_SHAPES_ON = (0, 1, 2, 2, 3, 4, 0)
# The others: a mode with some of its notes (semitones above the root) one fret higher
_RAISED = {"harmonic_minor": ("minor", (10,)), "melodic_minor": ("minor", (8, 10)), "phrygian_dominant": ("phrygian", (3,))}
CAGED_SCALES = (*_MODE, *_RAISED)


def caged_scale(instrument: Instrument, root: str, letter: str, scale: str = "major") -> Shape | None:
    """One of the five CAGED positions of a seven-note scale; None where the tuning or the neck does not allow it."""
    if not has_caged(instrument):
        return None
    base, raised = _RAISED.get(scale, (scale, ()))
    degree, order = _MODE[base], "".join(_CAGED_SCALE)
    parent = order[(order.index(letter) + _SHAPES_ON[degree]) % 5]
    on, frets = _CAGED_SCALE[parent]
    if base == "locrian" and parent == "E":                          # its root is the note that the E shape leaves out
        frets = ((-1, *frets[0]), *frets[1:])
    skip = len(instrument.strings) - 6
    fret = (pitch_class(root) - SCALES["major"].steps[degree] - instrument.strings[skip + on]) % 12
    while fret + min(min(f) for f in frets) < 0:
        fret += 12
    lines = [[fret + f for f in on_string] for on_string in frets]
    moved = {(pitch_class(root) + k) % 12 for k in raised}
    for s, line in enumerate(lines):
        string = skip + s
        line[:] = sorted(f + ((instrument.strings[string] + f) % 12 in moved) for f in line)
        if s < 5 and line[-1] - line[0] >= 4:                        # too far to reach: the same note on the next string
            over = line[-1] - (instrument.strings[string + 1] - instrument.strings[string])
            if over >= 0:                                            # not below the nut
                line.pop()
                lines[s + 1].append(over)
        if s == 5 and line[-1] - line[0] > 4:                        # out of reach on the top string: the position ends before it
            line.pop()
    places = tuple((skip + s, f) for s, line in enumerate(lines) for f in line)
    return Shape(letter, places) if max(f for _, f in places) <= instrument.frets else None


def triads(instrument: Instrument, root: str, chord: NoteSet) -> list[Shape]:
    """Close voicings of a three-note chord on every three neighbouring strings."""
    if len(chord.intervals) != 3:
        return []
    classes, out = [(pitch_class(root) + s) % 12 for s in chord.steps], []
    for low in range(len(instrument.strings) - 3, -1, -1):
        for turn in range(3):
            for fret in range(instrument.frets + 1):
                midi, places = instrument.pitch(low, fret), []
                if midi % 12 != classes[turn]:
                    continue
                for k in range(3):
                    places.append((low + k, midi - instrument.strings[low + k]))
                    midi += (classes[(turn + k + 1) % 3] - midi) % 12
                frets = [f for _, f in places]
                if 0 <= min(frets) and max(frets) <= min(instrument.frets, 15) and max(frets) - min(frets) <= 4:
                    out.append(Shape(f"{low}.{turn}", tuple(places)))
    return out


def fingers(places) -> int:
    """How many fingers a grip needs, the first one laid flat (barre) where that helps."""
    fretted = [f for _, f in places if f]
    if not fretted:
        return 0
    low = min(fretted)
    barre = all(f for s, f in places if s >= min(s for s, f in places if f == low))
    return len(fretted) - (fretted.count(low) - 1 if barre else 0)


def grips(instrument: Instrument, root: str, chord: NoteSet, count: int = 12) -> list[Shape]:
    """Playable grips of a chord, easy and full ones first. The root is the lowest note; the fifth may be left out of big chords."""
    base, steps = pitch_class(root), chord.steps
    wanted = {(base + s) % 12 for s in steps}
    needed = wanted - ({(base + 7) % 12} if len(steps) > 3 else set())
    n, found = len(instrument.strings), {}
    for start in range(0, min(instrument.frets, 15) - 2):
        options = []
        for open_note in instrument.strings:
            here = [f for f in range(max(1, start), start + 4) if (open_note + f) % 12 in wanted]
            options.append([None] + ([0] if open_note % 12 in wanted and start <= 3 else []) + here)
        for bass in range(n - 2):
            for bass_fret in options[bass]:
                if bass_fret is None or instrument.pitch(bass, bass_fret) % 12 != base:
                    continue
                for rest in itertools.product(*options[bass + 1:]):
                    grip = [(bass, bass_fret)] + [(bass + 1 + k, f) for k, f in enumerate(rest) if f is not None]
                    strings = [s for s, _ in grip]
                    if len(grip) < (len(steps) if len(steps) < 4 else 4) or len(grip) != strings[-1] - bass + 1 or tuple(grip) in found:       # no gaps inside
                        continue
                    pitches = [instrument.pitch(*p) for p in grip]
                    if not needed <= {p % 12 for p in pitches} or fingers(grip) > 4 or pitches != sorted(set(pitches)):
                        continue
                    fretted = [f for _, f in grip if f] or [0]
                    spread = max(fretted) - min(fretted)
                    found[tuple(grip)] = (fingers(grip) + 1.4 * spread + .35 * min(fretted) - 1.1 * len(grip) + .8 * max(0, n - 1 - strings[-1])
                                          + (2.5 if min(fretted) > 4 and any(f == 0 for _, f in grip) else 0))
    best, used = [], []
    for grip in sorted(found, key=found.get):
        if any(set(grip) <= set(u) or set(u) <= set(grip) for u in used):
            continue
        used.append(grip)
        best.append(Shape(str(len(best) + 1), grip))
        if len(best) == count:
            break
    return best
