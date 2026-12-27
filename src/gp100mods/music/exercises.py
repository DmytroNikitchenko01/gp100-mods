"""The exercises. Every one is computed for the instrument and the key, so it is right in any tuning and on seven or eight strings.

An exercise makes Steps: what to play for how many beats. Titles and texts are in English here and translated where they are shown."""
from __future__ import annotations

from dataclasses import dataclass

from .fretboard import CAGED_SCALES, Instrument, boxes, caged, caged_scale, grips, scale_places, triads
from .score import Target
from .theory import CHORDS, SCALES, pitch_class

BEGINNER, MIDDLE, ADVANCED = 1, 2, 3
LEVELS = {BEGINNER: "Beginner", MIDDLE: "Intermediate", ADVANCED: "Expert"}


@dataclass(frozen=True)
class Step:
    beats: float
    places: tuple                       # (string, fret), all at once; () = a rest
    slur: bool = False


@dataclass(frozen=True)
class Exercise:
    id: str
    topic: str
    level: int
    title: str
    about: str
    build: object                       # (instrument, root) -> list[Step]; an empty list = not possible on this instrument
    bpm: int = 80
    root: str = "A"
    minor: bool | None = None           # which scale to show with it: None = only the notes of the exercise
    scale: str = ""
    quiz: bool = False                  # find notes instead of playing in time
    bends: bool = False                 # any note, bent or shaken: it has a page of its own
    position: str = ""                  # which part of the neck, where a scale has several: a box or position number, or a CAGED letter
    listed: bool = True                 # False: not among the Practice tiles, it is opened from Scales & chords


def _run(places, beats, back=True):
    places = list(places)
    return [Step(beats, (p,)) for p in places + (places[-2::-1] if back else [])]


def _fill(steps, per_bar=4.0):
    """Hold the last note until the bar is full, so that a repeat starts on one."""
    total = sum(s.beats for s in steps)
    rest = (-total) % per_bar
    if steps and rest > 1e-6:
        steps = steps[:-1] + [Step(steps[-1].beats + rest, steps[-1].places, steps[-1].slur)]
    return steps


def _box(scale, number, beats=.5):
    def build(g: Instrument, root):
        shape = next((b for b in boxes(g, root, SCALES[scale]) if b.name == str(number)), None)
        return _fill(_run(shape.places, beats)) if shape else []
    return build


def _position(scale, letter, beats=.5):
    def build(g: Instrument, root):
        shape = caged_scale(g, root, letter, scale)
        return _fill(_run(shape.places, beats)) if shape else []
    return build


def _first_shape(g, root, scale):
    """Where the patterns through a scale are played: the E shape, else the first position."""
    shape = caged_scale(g, root, "E", scale) if scale in CAGED_SCALES else None
    return shape or next(iter(boxes(g, root, SCALES[scale])), None)


def _all_boxes(scale, beats=.5):
    def build(g, root):
        out = []
        for i, b in enumerate(sorted(boxes(g, root, SCALES[scale]), key=lambda b: b.frets)):
            out += _fill([Step(beats, (p,)) for p in (b.places if i % 2 == 0 else b.places[::-1])])
        return out
    return build


def _groups(scale, size, beats):
    """The scale in overlapping groups: 1234 2345 3456 ..."""
    def build(g, root):
        shape = _first_shape(g, root, scale)
        if not shape:
            return []
        p = shape.places
        return _fill([Step(beats, (p[i + k],)) for i in range(len(p) - size + 1) for k in range(size)])
    return build


def _thirds(scale):
    def build(g, root):
        shape = _first_shape(g, root, scale)
        p = shape.places if shape else ()
        return _fill([Step(.5, (p[i + k],)) for i in range(len(p) - 2) for k in (0, 2)]) if p else []
    return build


def _spider(order, beats=.25, frets=5):
    def build(g, root):
        n = len(g.strings)
        up = [Step(beats, ((s, frets + f - 1),)) for s in range(n) for f in order]
        return _fill(up + [Step(beats, ((s, frets + f - 1),)) for s in range(n - 1, -1, -1) for f in order])
    return build


def _one_string(beats, frets=(5, 7, 8, 7)):
    def build(g, root):
        s = len(g.strings) - 2
        return [Step(beats, ((s, f),)) for _ in range(4) for f in frets for _ in range(1 if beats < .3 else 1)]
    return build


def _skipping(g, root):
    s = len(g.strings)
    pairs = [(s - 4, s - 2), (s - 3, s - 1)]
    return [Step(.5, ((k, f),)) for a, b in pairs for _ in range(2) for k, f in ((a, 5), (b, 5), (a, 7), (b, 8))]


def _gallop(g, root):
    low = (pitch_class(root) - g.strings[0]) % 12
    return [Step(b, ((0, f),)) for f in (low, low, (low + 3), (low + 5)) for _ in range(4) for b in (.5, .25, .25)]


def _legato(g, root):
    shape = next(iter(boxes(g, root, SCALES["minor_pentatonic"])), None)
    if not shape:
        return []
    p = shape.places
    return _fill([s for i in range(0, len(p) - 1, 2) for s in (Step(.5, (p[i],)), Step(.5, (p[i + 1],), True))])


def _changes(chords, beats=4, strums=1):
    def build(g, root):
        base, out = pitch_class(root), []
        from .theory import ROOTS
        names = {pitch_class(r): r for r in reversed(ROOTS)}
        for shift, kind in chords:
            shapes = grips(g, names[(base + shift) % 12], CHORDS[kind], 1)
            if not shapes:
                return []
            out += [Step(beats / strums, shapes[0].places)] * strums
        return out
    return build


def _power(g, root):
    """Root and fifth on the two lowest strings, whatever they are tuned to."""
    low, second = g.strings[0], g.strings[1]
    out = []
    for shift in (0, 3, 5, 3):
        f = (pitch_class(root) + shift - low) % 12
        fifth = low + f + 7 - second
        if fifth < 0:
            f, fifth = f + 12, fifth + 12
        out += [Step(1, ((0, f), (1, fifth)))] * 4
    return out


def _arpeggio(kind):
    def build(g, root):
        shapes = caged(g, root, kind == "min")
        shape = next((s for s in shapes if s.name == "E"), None) or next(iter(shapes), None)
        if shape:
            return _fill(_run(shape.places, .5))
        places = [p for p in scale_places(g, root, CHORDS[kind]) if 3 <= p[1] <= 8]
        places.sort(key=lambda p: g.pitch(*p))
        return _fill(_run(places, .5)) if places else []
    return build


def _triads(kind):
    def build(g, root):
        top = len(g.strings) - 3
        return _fill([Step(2, s.places) for s in triads(g, root, CHORDS[kind]) if s.name.startswith(f"{top}.")])
    return build


def _interval(steps):
    """The root and the note `steps` above it, along the neck on two strings."""
    def build(g, root):
        out, s = [], len(g.strings) - 4
        classes = [(pitch_class(root) + k) % 12 for k in SCALES["major"].steps]
        for f in range(0, min(13, g.frets - 4)):
            if g.pitch(s, f) % 12 in classes:
                other = next(((t, g.pitch(s, f) + k - g.strings[t]) for k in steps if (g.pitch(s, f) + k) % 12 in classes
                              for t in range(s + 1, len(g.strings)) if 0 <= g.pitch(s, f) + k - g.strings[t] <= f + 4), None)
                if other:
                    out += [Step(1, ((s, f),)), Step(1, (other,)), Step(2, ((s, f), other))]
        return _fill(out)
    return build


def _find(naturals, strings=None):
    """Which notes the quiz asks for: (string or None, pitch class)."""
    def build(g, root):
        classes = (0, 2, 4, 5, 7, 9, 11) if naturals else range(12)
        return [(s, c) for s in (strings(len(g.strings)) if strings else (None,)) for c in classes]
    return build


_MP, _MA = "minor_pentatonic", "major"
# The seven-note scales, each in its five CAGED shapes: (scale, what the title calls it, topic, root, the level of the E and A shapes)
_SHAPED = (("major", "Major scale", "Scales", "A", BEGINNER), ("minor", "Natural minor scale", "Scales", "A", BEGINNER),
           ("harmonic_minor", "Harmonic minor", "Scales", "A", ADVANCED), ("melodic_minor", "Melodic minor", "Scales", "A", ADVANCED),
           ("phrygian_dominant", "Phrygian dominant", "Scales", "E", ADVANCED), ("dorian", "Dorian mode", "Modes", "D", MIDDLE),
           ("phrygian", "Phrygian mode", "Modes", "E", MIDDLE), ("lydian", "Lydian mode", "Modes", "F", MIDDLE),
           ("mixolydian", "Mixolydian mode", "Modes", "G", MIDDLE), ("locrian", "Locrian mode", "Modes", "B", ADVANCED))


def _shapes(scale, name, topic, root, level):
    return [Exercise(f"{scale}_caged_{c}", topic, level if c in "EA" else max(level, MIDDLE), f"{name}, {c} shape",
                     "The scale around one of the five CAGED chord shapes. Find the chord inside it.", _position(scale, c), 70, root,
                     scale=scale, position=c) for c in "EDCAG"]


def _per_string(scale, name, topic, root):
    """The other system: seven positions with three notes on every string. Major and natural minor have their first as a tile already."""
    return [Exercise(f"{scale}_nps_{i}", topic, ADVANCED, f"{name}, 3 notes per string, position {i}",
                     "Three notes on every string: wider stretches than the CAGED shapes, but the picking repeats itself.", _box(scale, i), 70, root,
                     scale=scale, position=str(i), listed=False) for i in range(2 if scale in ("major", "minor") else 1, 8)]


EXERCISES = [
    Exercise("find_low", "The neck", BEGINNER, "Notes on the two lowest strings", "Most chords and power chords are named after a note on these strings. The app names a note, you play it anywhere on them.", _find(True, lambda n: (0, 1)), quiz=True),
    Exercise("find_natural", "The neck", BEGINNER, "Find the natural notes", "The app names a note, you play it anywhere on the neck. Say its name aloud.", _find(True), quiz=True),
    Exercise("find_all", "The neck", MIDDLE, "Find any note", "Sharps and flats too. Try to find every note in two places.", _find(False), quiz=True),
    Exercise("find_strings", "The neck", ADVANCED, "One note on every string", "The app names a note and a string. Octaves (two strings up, two frets up) are the fast way.", _find(True, lambda n: range(n)), quiz=True),

    Exercise("spider", "Technique", BEGINNER, "Finger exercise 1-2-3-4", "One finger per fret, strict alternate picking. Keep the fingers down close to the strings.", _spider((1, 2, 3, 4), .5), 70),
    Exercise("spider_mix", "Technique", MIDDLE, "Finger exercise 1-3-2-4", "The same with crossed fingers. Slow and even is worth more than fast.", _spider((1, 3, 2, 4)), 60),
    Exercise("alternate", "Technique", BEGINNER, "Alternate picking on one string", "Down and up in turn, from the wrist. Accent the first of every four.", _one_string(.25), 70),
    Exercise("skipping", "Technique", MIDDLE, "String skipping", "Jump over a string without touching it.", _skipping, 80),
    Exercise("gallop", "Technique", MIDDLE, "Gallop on the low string", "One long, two short: down, down-up. The rhythm of metal riffs.", _gallop, 100, "E"),
    Exercise("legato", "Technique", MIDDLE, "Hammer-ons through the pentatonic", "Pick only the first note on every string, the second one comes from the finger.", _legato, 80, scale=_MP),
    Exercise("bends", "Technique", BEGINNER, "Bends and vibrato", "Play a note, let it ring for a moment, then bend it or shake it. The app shows how far the string goes, whether it arrives in tune, and how even the vibrato is.", _find(False), quiz=True, bends=True),

    Exercise("pent1", "Pentatonic", BEGINNER, "Minor pentatonic, box 1", "The most used shape on the guitar. The root is under the first finger on the lowest string.", _box(_MP, 1), 80, scale=_MP, position="1"),
    *(Exercise(f"pent{i}", "Pentatonic", BEGINNER if i < 3 else MIDDLE, f"Minor pentatonic, box {i}", "Same five notes, next place on the neck. Notice where the roots are.", _box(_MP, i), 75, scale=_MP, position=str(i)) for i in range(2, 6)),
    Exercise("pent_all", "Pentatonic", ADVANCED, "All five boxes", "Up one box, down the next, along the whole neck.", _all_boxes(_MP), 80, scale=_MP),
    Exercise("pent_groups", "Pentatonic", MIDDLE, "Pentatonic in groups of three", "123 234 345: how scales become licks.", _groups(_MP, 3, 1 / 3), 70, scale=_MP),
    Exercise("blues", "Pentatonic", MIDDLE, "Blues scale", "Box 1 with the blue note. Lean on it, then move on.", _box("blues", 1), 80, scale="blues", position="1"),
    *(Exercise(f"blues{i}", "Pentatonic", MIDDLE, f"Blues scale, box {i}", "The pentatonic box with the blue note. Pass through it, do not rest on it.", _box("blues", i), 75, scale="blues", position=str(i)) for i in range(2, 6)),
    *(Exercise(f"majblues{i}", "Pentatonic", MIDDLE, f"Major blues scale, box {i}", "The major box with a minor third to slide out of.", _box("major_blues", i), 75, "G", scale="major_blues", position=str(i)) for i in range(1, 6)),

    *(Exercise(f"majpent{i}", "Pentatonic", BEGINNER if i < 3 else MIDDLE, f"Major pentatonic, box {i}", "The bright sister of the minor boxes. Notice where the roots are.", _box("major_pentatonic", i), 75, "G", scale="major_pentatonic", position=str(i)) for i in range(1, 6)),

    *(e for scale, name, topic, key, level in _SHAPED for e in _shapes(scale, name, topic, key, level)),
    *(e for scale, name, topic, key, _ in _SHAPED for e in _per_string(scale, name, topic, key)),
    Exercise("major", "Scales", ADVANCED, "Major scale, three notes per string", "Every string gets three notes: the picking repeats itself.", _box(_MA, 1), 70, "G", scale=_MA, position="1"),
    Exercise("minor", "Scales", ADVANCED, "Natural minor, three notes per string", "Wider stretches than the CAGED shapes, but the picking repeats itself.", _box("minor", 1), 70, scale="minor", position="1"),
    Exercise("major_thirds", "Scales", MIDDLE, "Major scale in thirds", "Leave one note out, go back one. Trains the ear and the crossing of strings.", _thirds(_MA), 70, "G", scale=_MA),
    Exercise("major_groups", "Scales", MIDDLE, "Major scale in groups of four", "1234 2345 3456, in sixteenths.", _groups(_MA, 4, .25), 60, "G", scale=_MA),

    Exercise("chords_em_am", "Chords", BEGINNER, "First chords: minor one and four", "Change on the beat. Move all fingers together, lift late.", _changes([(0, "min"), (5, "min")]), 60, "E"),
    Exercise("chords_145", "Chords", BEGINNER, "Three chords: one, four, five", "Thousands of songs use only these.", _changes([(0, "maj"), (5, "maj"), (7, "maj"), (0, "maj")]), 60, "A"),
    Exercise("chords_pop", "Chords", MIDDLE, "Four chords: one, five, six, four", "The pop progression, two strums per bar.", _changes([(0, "maj"), (7, "maj"), (9, "min"), (5, "maj")], 4, 2), 70, "C"),
    Exercise("chords_blues7", "Chords", MIDDLE, "Seventh chords for a blues", "Dominant sevenths on one, four and five.", _changes([(0, "dom7"), (5, "dom7"), (0, "dom7"), (7, "dom7")], 4, 2), 70, "E"),
    Exercise("power", "Chords", BEGINNER, "Moving power chords", "The hand keeps its shape, the arm moves. Mute the other strings.", _power, 90, "A"),
    Exercise("chords_251", "Chords", ADVANCED, "Two, five, one", "The jazz cadence with sevenths.", _changes([(2, "min7"), (7, "dom7"), (0, "maj7"), (0, "maj7")], 4, 2), 80, "C"),

    Exercise("arp_minor", "Arpeggios & intervals", MIDDLE, "Minor arpeggio", "The notes of the chord one by one. Lift every finger after its note.", _arpeggio("min"), 70, "A"),
    Exercise("arp_major", "Arpeggios & intervals", MIDDLE, "Major arpeggio", "The notes of the chord one by one.", _arpeggio("maj"), 70, "A"),
    Exercise("triads", "Arpeggios & intervals", MIDDLE, "Triads on the high strings", "One chord in all its places on three strings.", _triads("maj"), 60, "C"),
    Exercise("thirds", "Arpeggios & intervals", MIDDLE, "Thirds along the neck", "Low note, high note, both. Major and minor thirds feel different under the fingers.", _interval((3, 4)), 70, "G"),
    Exercise("sixths", "Arpeggios & intervals", ADVANCED, "Sixths along the neck", "Sweet pairs for soul and country fills.", _interval((8, 9)), 70, "G"),
]
BY_ID = {e.id: e for e in EXERCISES}
SAME_SCALE = {"ionian": "major", "aeolian": "minor"}                 # under their mode names


def of_scale(id_: str) -> list:
    return [e for e in EXERCISES if e.scale == SAME_SCALE.get(id_, id_)]


TOPICS = list(dict.fromkeys(e.topic for e in EXERCISES))


def targets(steps, bpm: float, instrument: Instrument, start: float = 0.0, per_bar: float = 4, first: int = 0, first_bar: int = 0) -> list[Target]:
    out, beat = [], 0.0
    for i, s in enumerate(steps):
        if s.places:
            out.append(Target(start + beat * 60 / bpm, tuple(instrument.pitch(*p) for p in s.places), s.beats * 60 / bpm, first + i,
                              first_bar + int(beat / per_bar + 1e-6), s.places, slur=s.slur))
        beat += s.beats
    return out


def suggest(history: list, level: int, count: int = 4) -> list[Exercise]:
    """What to do next: what went badly lately, what waits for a repeat, then something new of the player's level."""
    last, best = {}, {}
    for h in history:
        if h.get("kind") == "exercise" and h.get("id") in BY_ID and h.get("overall") is not None:
            last[h["id"]], best[h["id"]] = h, max(best.get(h["id"], 0), h["overall"])
    weak = sorted((i for i in last if last[i]["overall"] < .8), key=lambda i: last[i]["overall"])
    fresh = [e.id for e in EXERCISES if e.id not in last and e.listed and e.level <= level]
    fresh.sort(key=lambda i: -BY_ID[i].level)
    topics, new = set(), []
    for i in fresh:                                                  # one from every topic first
        if BY_ID[i].topic not in topics:
            topics.add(BY_ID[i].topic)
            new.append(i)
    old = sorted((i for i in last if i not in weak), key=lambda i: last[i]["when"])
    order = weak[:2] + new + old
    return [BY_ID[i] for i in dict.fromkeys(order)][:count]
