"""Notes, intervals, scales and chords. Everything is built from interval names ("b3", "5"): they give the pitch and the letter a note is
written with, so E major shows G# and F major Bb."""
from __future__ import annotations

import re
from dataclasses import dataclass

LETTERS = "CDEFGAB"
NATURAL = dict(zip(LETTERS, (0, 2, 4, 5, 7, 9, 11)))
SHARPS = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
DEGREE = {1: 0, 2: 2, 3: 4, 4: 5, 5: 7, 6: 9, 7: 11, 9: 14, 10: 16, 11: 17, 13: 21}
ROOTS = ("C", "C#", "Db", "D", "D#", "Eb", "E", "F", "F#", "Gb", "G", "G#", "Ab", "A", "A#", "Bb", "B")
INTERVAL_NAMES = {"1": "Root", "b2": "Minor second", "2": "Major second", "#2": "Augmented second", "b3": "Minor third", "3": "Major third",
                  "4": "Perfect fourth", "#4": "Augmented fourth", "b5": "Diminished fifth", "5": "Perfect fifth", "#5": "Augmented fifth",
                  "b6": "Minor sixth", "6": "Major sixth", "bb7": "Diminished seventh", "b7": "Minor seventh", "7": "Major seventh",
                  "9": "Ninth", "b9": "Minor ninth", "#9": "Augmented ninth", "11": "Eleventh", "13": "Thirteenth"}


def split(interval: str) -> tuple[int, int]:
    """"b3" -> (3, -1): the degree and how far it is altered."""
    m = re.fullmatch(r"([b#]*)(\d+)", interval)
    return int(m[2]), m[1].count("#") - m[1].count("b")


def semitones(interval: str) -> int:
    degree, shift = split(interval)
    return DEGREE[degree] + shift


def pitch_class(name: str) -> int:
    return (NATURAL[name[0].upper()] + name.count("#") - name[1:].count("b")) % 12


def spell(root: str, interval: str) -> str:
    """The note an interval above `root`, with the right letter: ("E", "3") -> "G#", ("F", "4") -> "Bb"."""
    degree, _ = split(interval)
    letter = LETTERS[(LETTERS.index(root[0]) + degree - 1) % 7]
    shift = (pitch_class(root) + semitones(interval) - NATURAL[letter] + 6) % 12 - 6
    return letter + ("#" * shift if shift > 0 else "b" * -shift)


def note_name(midi: int, octave: bool = True) -> str:
    return SHARPS[midi % 12] + (str(midi // 12 - 1) if octave else "")


def parse_note(text: str) -> int:
    """"E2", "Bb1", "f#3" -> MIDI number. ValueError if it is not a note."""
    m = re.fullmatch(r"\s*([A-Ga-g])([#b♯♭]*)(-?\d)\s*", text)
    if not m:
        raise ValueError(f"not a note: {text!r}")
    alter = m[2].replace("♯", "#").replace("♭", "b")
    return (int(m[3]) + 1) * 12 + NATURAL[m[1].upper()] + alter.count("#") - alter.count("b")


def frequency(midi: float, a4: float = 440.0) -> float:
    return a4 * 2 ** ((midi - 69) / 12)


@dataclass(frozen=True)
class NoteSet:
    """A scale or a chord: what it is called and its intervals from the root."""
    id: str
    name: str
    group: str
    intervals: tuple
    about: str = ""
    symbol: str = ""                       # chords: what follows the root, "m7"

    @property
    def steps(self) -> tuple:
        return tuple(semitones(i) for i in self.intervals)

    def notes(self, root: str) -> list[str]:
        return [spell(root, i) for i in self.intervals]

    def by_pitch(self, root: str) -> dict[int, tuple[str, str]]:
        """pitch class -> (interval, note name)."""
        base = pitch_class(root)
        return {(base + semitones(i)) % 12: (i, spell(root, i)) for i in self.intervals}


def _set(kind):
    return lambda id, name, group, intervals, about="", symbol="": NoteSet(id, name, group, tuple(intervals.split()), about, symbol)


_s = _set("scale")
SCALES = {s.id: s for s in (
    _s("major", "Major", "Major & minor", "1 2 3 4 5 6 7", "Bright and settled. The scale that intervals and chords are named after."),
    _s("minor", "Natural minor", "Major & minor", "1 2 b3 4 5 b6 b7", "Darker. The same notes as the major scale three frets higher."),
    _s("harmonic_minor", "Harmonic minor", "Major & minor", "1 2 b3 4 5 b6 7", "Minor with a raised seventh that pulls to the root. Classical and neoclassical metal."),
    _s("melodic_minor", "Melodic minor", "Major & minor", "1 2 b3 4 5 6 7", "Minor below, major above. Common in jazz."),
    _s("minor_pentatonic", "Minor pentatonic", "Pentatonic & blues", "1 b3 4 5 b7", "Five notes, no semitones, hard to play a wrong one. Rock and blues solos start here."),
    _s("major_pentatonic", "Major pentatonic", "Pentatonic & blues", "1 2 3 5 6", "The same shapes three frets lower. Country, southern rock, sweet lead lines."),
    _s("blues", "Blues", "Pentatonic & blues", "1 b3 4 b5 5 b7", "Minor pentatonic with the blue note, the flat fifth. Pass through it, do not rest on it."),
    _s("major_blues", "Major blues", "Pentatonic & blues", "1 2 b3 3 5 6", "Major pentatonic with a minor third to slide out of."),
    _s("ionian", "Ionian", "Modes", "1 2 3 4 5 6 7", "The major scale by its mode name."),
    _s("dorian", "Dorian", "Modes", "1 2 b3 4 5 6 b7", "Minor with a bright sixth. Santana, funk, jazz."),
    _s("phrygian", "Phrygian", "Modes", "1 b2 b3 4 5 b6 b7", "Minor with a flat second. Spanish color and metal riffs."),
    _s("lydian", "Lydian", "Modes", "1 2 3 #4 5 6 7", "Major with a raised fourth: floating and dreamy."),
    _s("mixolydian", "Mixolydian", "Modes", "1 2 3 4 5 6 b7", "Major with a flat seventh. Fits dominant chords, blues and classic rock."),
    _s("aeolian", "Aeolian", "Modes", "1 2 b3 4 5 b6 b7", "Natural minor by its mode name."),
    _s("locrian", "Locrian", "Modes", "1 b2 b3 4 b5 b6 b7", "Diminished and restless. Rarely a home, often a passing color."),
    _s("phrygian_dominant", "Phrygian dominant", "Other", "1 b2 3 4 5 b6 b7", "The fifth mode of harmonic minor: flamenco and eastern flavours."),
    _s("whole_tone", "Whole tone", "Other", "1 2 3 #4 #5 b7", "Only whole steps, no centre."),
    _s("diminished", "Diminished", "Other", "1 2 b3 4 b5 b6 bb7 7", "Whole and half steps in turn. Repeats every three frets."),
    _s("chromatic", "Chromatic", "Other", "1 b2 2 b3 3 4 b5 5 b6 6 b7 7", "All twelve notes. For finger exercises."),
)}
_c = _set("chord")
CHORDS = {c.id: c for c in (
    _c("maj", "Major", "Triads", "1 3 5", "", ""), _c("min", "Minor", "Triads", "1 b3 5", "", "m"),
    _c("dim", "Diminished", "Triads", "1 b3 b5", "", "dim"), _c("aug", "Augmented", "Triads", "1 3 #5", "", "aug"),
    _c("power", "Power chord", "Triads", "1 5", "Root and fifth: neither major nor minor, clear with distortion.", "5"),
    _c("sus2", "Suspended second", "Suspended & added", "1 2 5", "", "sus2"), _c("sus4", "Suspended fourth", "Suspended & added", "1 4 5", "", "sus4"),
    _c("add9", "Added ninth", "Suspended & added", "1 3 5 9", "", "add9"), _c("six", "Sixth chord", "Suspended & added", "1 3 5 6", "", "6"),
    _c("min6", "Minor sixth chord", "Suspended & added", "1 b3 5 6", "", "m6"),
    _c("maj7", "Major seventh chord", "Sevenths", "1 3 5 7", "", "maj7"), _c("min7", "Minor seventh chord", "Sevenths", "1 b3 5 b7", "", "m7"),
    _c("dom7", "Dominant seventh chord", "Sevenths", "1 3 5 b7", "", "7"), _c("m7b5", "Half-diminished", "Sevenths", "1 b3 b5 b7", "", "m7b5"),
    _c("dim7", "Diminished seventh chord", "Sevenths", "1 b3 b5 bb7", "", "dim7"), _c("mmaj7", "Minor major seventh chord", "Sevenths", "1 b3 5 7", "", "m(maj7)"),
    _c("dom9", "Ninth chord", "Extended", "1 3 5 b7 9", "", "9"), _c("maj9", "Major ninth chord", "Extended", "1 3 5 7 9", "", "maj9"),
    _c("min9", "Minor ninth chord", "Extended", "1 b3 5 b7 9", "", "m9"), _c("7s9", "Seven sharp nine", "Extended", "1 3 5 b7 #9", "The Hendrix chord.", "7#9"),
)}
INTERVALS = {i: NoteSet(f"interval_{i}", INTERVAL_NAMES[i], "Intervals", ("1", i)) for i in ("b2", "2", "b3", "3", "4", "b5", "5", "b6", "6", "b7", "7")}


def identify(pitches) -> list[tuple[str, NoteSet]]:
    """Chords made of exactly these notes, the one with the lowest note as its root first: [("A", CHORDS["min7"]), ...]."""
    notes = sorted(pitches)
    if not notes:
        return []
    classes, found = {p % 12 for p in notes}, []
    for root in classes:
        for chord in CHORDS.values():
            if {(root + s) % 12 for s in chord.steps} == classes:
                name = min((r for r in ROOTS if pitch_class(r) == root), key=lambda r: (sum(len(n) - 1 for n in chord.notes(r)), "b" in r))
                found.append((root != notes[0] % 12, len(chord.intervals), name, chord))
    return [(name, chord) for *_, name, chord in sorted(found, key=lambda f: f[:3])]


def triads_in(scale, root: str) -> list[str]:
    """The chords that the notes of a seven-note scale make on each of them: C Dm Em F G Am Bdim."""
    if len(scale.steps) != 7:
        return []
    names, steps, out = scale.notes(root), scale.steps, []
    for i in range(7):
        third, fifth = (steps[(i + 2) % 7] - steps[i]) % 12, (steps[(i + 4) % 7] - steps[i]) % 12
        out.append(names[i] + {(4, 7): "", (3, 7): "m", (3, 6): "dim", (4, 8): "aug"}.get((third, fifth), "?"))
    return out
