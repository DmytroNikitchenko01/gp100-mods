"""MIDI files as tabs. The tab player reads no MIDI, so the file is read here and written as alphaTex, which it does read.

A MIDI file knows when a key goes down and up, nothing else: note values are found by the nearest simple division of every beat, and the
places on the neck by the least movement of the hand. Times are counted in 960ths of a quarter, as the player does."""
from __future__ import annotations

import locale
from bisect import bisect_right
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from functools import lru_cache

from .fretboard import TUNINGS, fingers
from .tabs import QUARTER
from .theory import note_name

DAMAGED, UNREADABLE, EMPTY = "This MIDI file is damaged.", "This kind of MIDI file cannot be read.", "There are no notes in this MIDI file."
DRUMS, FRETS, MOST_BARS, MOST_STATES = 9, 24, 5000, 24
GUITARS, BASSES = range(24, 32), range(32, 40)             # the programs of General MIDI
FAMILIES = ("Piano", "Bells", "Organ", "Guitar", "Bass", "Strings", "Ensemble", "Brass", "Reed", "Flute", "Synth lead", "Synth pad", "Synth effects",
            "Folk", "Percussion", "Sound effects")
NO_TITLES = {"untitled", "tempo", "tempo track", "conductor", "conductor track", "master track", "control track"}


# ---- reading the file
@dataclass
class Part:
    """What one track of the file plays on one channel."""
    name: str
    channel: int
    program: int = 0
    notes: list = field(default_factory=list)              # (start, end, pitch) in 960ths of a quarter, by start


@dataclass
class Midi:
    title: str
    tempo: list                                            # (time, beats per minute)
    signatures: list                                       # (time, numerator, denominator)
    markers: list                                          # (time, text)
    parts: list


def _text(data: bytes) -> str:
    """Old files have the letters of the system they were written on, most likely the one of the player's country."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        own = locale.getpreferredencoding(False)
        text = data.decode("cp1252" if own.lower().replace("-", "") == "utf8" else own, errors="replace")
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _number(data: bytes, at: int) -> tuple[int, int]:
    """A number of up to four bytes with 7 bits each, and where it ends."""
    n = 0
    for i in range(at, at + 4):
        n = n << 7 | data[i] & 0x7F
        if data[i] < 0x80:
            return n, i + 1
    raise ValueError(DAMAGED)


def _per_minute(quarter: int) -> float:
    """Beats per minute from the microseconds of a quarter. The file rounds 137.5 to 137.500201: the shortest number it can stand for is the one meant."""
    return next((bpm for bpm in (round(60e6 / quarter, digits) for digits in range(6)) if bpm and abs(60e6 / bpm - quarter) < 1), 60e6 / quarter)


def _events(data: bytes):
    """(tick, status, data) of one track: channel messages, and 0x100 + type for the file's own ones."""
    at, tick, status = 0, 0, 0
    while at < len(data):
        wait, at = _number(data, at)
        tick += wait
        if data[at] >= 0x80:
            status, at = data[at], at + 1
        if status in (0xF0, 0xF7) or status == 0xFF:
            kind = status
            if status == 0xFF:
                kind, at = 0x100 + data[at], at + 1
            length, at = _number(data, at)
            if at + length > len(data):
                raise ValueError(DAMAGED)
            yield tick, kind, data[at:at + length]
            if kind == 0x12F:
                return
            at, status = at + length, 0
        elif 0x80 <= status < 0xF0:
            length = 1 if status >> 4 in (0xC, 0xD) else 2
            values = data[at:at + length]
            if len(values) < length or max(values) > 0x7F:
                raise ValueError(DAMAGED)
            yield tick, status, values
            at += length
        else:
            raise ValueError(DAMAGED)


def read(data: bytes) -> Midi:
    """ValueError with DAMAGED, UNREADABLE or EMPTY when it is not a MIDI file with notes."""
    try:
        return _read(data)
    except IndexError:                                     # it ends in the middle of something
        raise ValueError(DAMAGED) from None


def _read(data: bytes) -> Midi:
    if data[:4] != b"MThd" or len(data) < 14:
        raise ValueError(DAMAGED)
    size, kind, division = int.from_bytes(data[4:8], "big"), int.from_bytes(data[8:10], "big"), int.from_bytes(data[12:14], "big")
    if kind > 1 or division & 0x8000:                      # songs one after another; times in frames of a film instead of beats
        raise ValueError(UNREADABLE)
    if size < 6 or not division:
        raise ValueError(DAMAGED)
    at, tracks = 8 + size, []
    while at + 8 <= len(data):
        length = int.from_bytes(data[at + 4:at + 8], "big")
        if at + 8 + length > len(data):
            raise ValueError(DAMAGED)
        if data[at:at + 4] == b"MTrk":
            tracks.append(data[at + 8:at + 8 + length])
        at += 8 + length
    tempo, signatures, markers, programs, parts, title = [], [], [], defaultdict(list), [], ""
    for n, track in enumerate(tracks):
        name, own, sounding, t = "", {}, defaultdict(deque), 0
        for tick, status, values in _events(track):
            t = tick * QUARTER / division
            if status == 0x103:
                name = name or _text(values)
            elif status == 0x106 and _text(values):
                markers.append((t, _text(values)))
            elif status == 0x151 and len(values) == 3 and any(values):
                tempo.append((t, _per_minute(int.from_bytes(values, "big"))))
            elif status == 0x158 and len(values) >= 2 and 1 <= values[0] <= 32 and values[1] <= 6:
                signatures.append((t, values[0], 1 << values[1]))
            elif status < 0x100:
                what, channel = status >> 4, status & 15
                if what == 0xC:
                    programs[channel].append((t, values[0]))
                elif what == 9 and values[1]:
                    note = [t, None, values[0]]
                    own.setdefault(channel, Part("", channel)).notes.append(note)
                    sounding[channel, values[0]].append(note)
                elif what in (8, 9) and sounding[channel, values[0]]:
                    sounding[channel, values[0]].popleft()[1] = t      # the same key struck twice: the first one ends first
        for part in own.values():
            part.notes = [(a, t if b is None else b, p) for a, b, p in part.notes]
            part.name = name if len(own) == 1 and kind else ""
            parts.append(part)
        if n == 0 and (not own or not kind) and name.lower() not in NO_TITLES:
            title = name
    if not parts:
        raise ValueError(EMPTY if tracks else DAMAGED)
    for part in parts:
        changes = [(-1, 0)] + sorted(programs[part.channel], key=lambda x: x[0])
        times = [t for t, _ in changes]
        played = Counter(changes[bisect_right(times, n[0]) - 1][1] for n in part.notes)
        part.program = played.most_common(1)[0][0]                       # one sound for a part: the one with the most notes
        part.name = part.name or ("Drums" if part.channel == DRUMS else FAMILIES[part.program // 8])
    first = lambda x: x[0]
    return Midi(title, sorted(tempo, key=first), sorted(signatures, key=first), sorted(markers, key=first), parts)


# ---- bars and note values
@dataclass
class Bar:
    start: int
    beats: int
    unit: int

    @property
    def end(self) -> int:
        return self.start + self.beats * 4 * QUARTER // self.unit

    @property
    def beat(self) -> int:
        """6/8, 9/8 and 12/8 are counted in dotted quarters."""
        return QUARTER * 3 // 2 if self.unit == 8 and self.beats > 3 and self.beats % 3 == 0 else QUARTER


def bars(signatures, end: float) -> list[Bar]:
    """The bars up to `end`. A signature that changes inside a bar cuts it short, so that nothing moves."""
    grid = QUARTER // 8
    changes, out, at = {0: (4, 4)}, [], 0
    for t, beats, unit in signatures:
        changes[round(t / grid) * grid] = beats, unit
    times = sorted(changes)
    while at < end or not out:
        if len(out) >= MOST_BARS:
            raise ValueError(UNREADABLE)
        n = bisect_right(times, at)
        bar = Bar(at, *changes[times[n - 1]])
        if n < len(times) and times[n] < bar.end:
            beats, unit = (times[n] - at) // grid, 32
            while beats % 2 == 0 and unit > 4:
                beats, unit = beats // 2, unit // 2
            bar = Bar(at, beats, unit)
        out.append(bar)
        at = bar.end
    return out


@dataclass(frozen=True)
class Grid:
    """A stretch of a beat whose notes lie `step` apart. `tuplet`: 3 in the time of 2, 5 in the time of 4."""
    start: int
    end: int
    step: int
    tuplet: tuple = ()

    def nearest(self, t: float) -> int:
        return self.start + int((t - self.start) / self.step + .5) * self.step


# (step, tuplet, what a note of it costs): a finer division must fit clearly better, or every human player would play 32nds. An error costs its size.
HALVES = ((240, (), 0), (120, (), 25), (160, (3, 2), 30), (60, (), 90))
WHOLES = ((320, (3, 2), 12), (192, (5, 4), 40))
TOGETHER = 120                                             # what it costs when two notes fall on one place
CHORD = 50                                                 # the strings of a strum: closer than a 64th


def _best(start, end, times, choices) -> tuple[float, Grid]:
    found = []
    for step, tuplet, price in choices:
        if (end - start) % step == 0:
            grid = Grid(start, end, step, tuplet)
            places = [grid.nearest(t) for t in times]
            found.append((sum(abs(p - t) for p, t in zip(places, times)) + price * len(times) + TOGETHER * (len(places) - len(set(places))), grid))
    return min(found, key=lambda x: x[0])


def grids(bar: Bar, times) -> list[Grid]:
    """How the beats of a bar are divided, from the moments something is struck in it."""
    out = []
    for start in range(bar.start, bar.end, bar.beat):
        end = min(start + bar.beat, bar.end)
        half = [_best(a, min(a + QUARTER // 2, end), [t for t in times if a <= t < min(a + QUARTER // 2, end)], HALVES)
                for a in range(start, end, QUARTER // 2)]
        inside = [t for t in times if start <= t < end]
        whole = _best(start, end, inside, WHOLES) if inside and end - start == QUARTER else None
        out += [whole[1]] if whole and whole[0] < sum(cost for cost, _ in half) else [g for _, g in half]
    return out


@dataclass
class Stroke:
    """Notes struck together, or a rest without pitches."""
    start: int
    end: int
    pitches: tuple = ()
    places: tuple = ()


def strokes(notes, song: list[Bar], drums: bool = False) -> tuple[list[Stroke], list[list[Grid]]]:
    """One voice: every chord lasts until its end or until the next one, whichever comes first."""
    groups = []
    for start, end, pitch in sorted(notes):
        if groups and start - groups[-1][0][0] < CHORD and all(pitch != n[2] for n in groups[-1]):
            groups[-1].append((start, end, pitch))
        else:
            groups.append([(start, end, pitch)])
    times = [sum(n[0] for n in g) / len(g) for g in groups]
    division, at = [], 0
    for bar in song:
        first = at
        while at < len(times) and times[at] < bar.end:
            at += 1
        division.append(grids(bar, times[first:at]))
    flat = [g for line in division for g in line]
    starts = [g.start for g in flat]
    grid = lambda t: flat[bisect_right(starts, t) - 1]
    beats = [t for bar in song for t in range(bar.start, bar.end, bar.beat)] + [song[-1].end]
    placed = {}
    for g, t in zip(groups, times):
        placed.setdefault(grid(t).nearest(t), []).extend(g)
    order, out = sorted(placed), []
    for i, start in enumerate(order):
        notes, following = placed[start], order[i + 1] if i + 1 < len(order) else None
        end = max(n[1] for n in notes)
        if drums:
            stop = beats[bisect_right(beats, start)] if start < beats[-1] else start + QUARTER
        elif following and following - end < min(QUARTER / 4, (following - start) / 4):
            stop = following                               # a key is let go a little early, that is not a rest
        else:
            stop = grid(end).nearest(end)
        stop = max(stop, start + grid(start).step)
        out.append(Stroke(start, min(stop, following) if following else stop, tuple(sorted({n[2] for n in notes}))))
    return out, division


# length -> how it is written
VALUES = {n * w // 2: (d, "d" if n == 3 else "") for d, w in ((1, 3840), (2, 1920), (4, 960), (8, 480), (16, 240), (32, 120), (64, 60)) for n in (2, 3)
          if n == 2 or d < 64}
LENGTHS = sorted(VALUES, reverse=True)


def values(start: int, end: int, bar: Bar, division: list[Grid]) -> list[tuple[int, str]]:
    """What is written for a sound from `start` to `end` in this bar: (duration, effects), to be tied together."""
    out, at = [], start
    tuplets = [g for g in division if g.tuplet and not (start <= g.start and end >= g.end)]        # those that are filled need no triplets
    while at < end:
        inside = next((g for g in tuplets if g.start <= at < g.end), None)
        if inside:
            plain = inside.step * inside.tuplet[0] // inside.tuplet[1]
            left = (min(end, inside.end) - at) * plain // inside.step
            length = next(n for n in LENGTHS if n <= left and n % plain == 0)
            at += length * inside.step // plain
            out.append((VALUES[length][0], " ".join(x for x in (VALUES[length][1], "tu {} {}".format(*inside.tuplet)) if x)))
            continue
        left = min([end] + [g.start for g in tuplets if g.start > at]) - at
        place = (at - bar.start) % bar.beat
        if place:                                          # the beats stay visible
            left = min(left, bar.beat - place)
            for part in (120, 240):
                left = min(left, part - place % part) if place % part else left
            fits = LENGTHS
        else:
            fits = [n for n in LENGTHS if n < bar.beat or n == left or n % bar.beat == 0]
        length = next(n for n in fits if n <= left)
        out.append(VALUES[length])
        at += length
    return out


# ---- places on the neck
def _spread(places) -> tuple[int, int]:
    used = [f for _, f in places if f]
    return (min(used), max(used)) if used else (0, 0)


@lru_cache(maxsize=20000)
def _ways(strings: tuple, pitches: tuple) -> tuple:
    """The grips of a chord as (cost, places), the easiest first. A chord that no hand can hold loses notes from its middle."""
    pitches = [p for p in pitches if any(0 <= p - s <= FRETS for s in strings)]
    while pitches:
        for reach in (4, 5):
            found = []

            def put(i, places):
                if i == len(pitches):
                    found.append(tuple(sorted(places)))
                    return
                for s, open_note in enumerate(strings):
                    fret = pitches[i] - open_note
                    if 0 <= fret <= FRETS and all(s != used for used, _ in places):
                        low, high = _spread([*places, (s, fret)])
                        if high - low <= reach:
                            put(i + 1, [*places, (s, fret)])
            if len(pitches) <= len(strings):
                put(0, [])
            if found:
                costs = []
                for places in found:
                    low, high = _spread(places)
                    gaps = places[-1][0] - places[0][0] + 1 - len(places)
                    costs.append((.06 * high + .5 * (high - low) + 4 * max(0, fingers(places) - 4) + .3 * gaps, places))
                return tuple(sorted(costs)[:12])
        pitches.pop(len(pitches) // 2 if len(pitches) > 2 else 0)
    return ()


def place(chords, strings: tuple) -> tuple[list[tuple], float]:
    """Places (string from the lowest, fret) for every chord with the least movement of the hand, and what it costs. The index finger lies on
    one fret and the others reach three more without moving."""
    layers, before = [], [(0.0, None, None)]               # (cost so far, fret of the index finger, middle of the strings)
    lost = 0
    for chord in chords:
        ways = _ways(strings, tuple(chord))
        lost += len(chord) - (len(ways[0][1]) if ways else 0)
        if not ways:
            layers.append(None)
            continue
        states = []
        for own, places in ways:
            low, high = _spread(places)
            middle, opened = sum(s for s, _ in places) / len(places), sum(f == 0 for _, f in places)
            best = {}                                      # the same grip with the hand in another place is another state
            for k, (cost, hand, string) in enumerate(before):
                new = hand if not low else min(low, max(1, high - 3, hand or 1))
                cost += own + (abs(new - hand) if hand and new else 0) + (.15 * abs(middle - string) if string is not None else 0)
                cost += .6 * opened if (new or 1) > 4 else 0
                if new not in best or cost < best[new][0]:
                    best[new] = cost, new, middle, places, k
            states += best.values()
        states = sorted(states, key=lambda x: x[0])[:MOST_STATES]
        layers.append([x[3:] for x in states])
        before = [x[:3] for x in states]
    k, out = min(range(len(before)), key=lambda i: before[i][0]), []
    for line in reversed(layers):
        if line is None:
            out.append(())
            continue
        places, k = line[k]
        out.append(places)
    return out[::-1], min(b[0] for b in before) + 20 * lost


def _tunings(bass: bool) -> list[tuple]:
    if bass:
        return [t for n in (4, 5) for name, t in TUNINGS[n].items() if name.startswith("Bass")]
    return [t for n in (6, 7, 8, 9) for name, t in TUNINGS[n].items() if "Open" not in name and name not in ("DADGAD", "All fourths")]


def tuning(chords, bass: bool = False) -> tuple | None:
    """The tuning with the lowest string nearest to the lowest note; of several the one that is easiest to play. None: not for this instrument."""
    known = _tunings(bass)
    pitches = [p for c in chords for p in c]
    bottom, top = min(t[0] for t in known), max(t[-1] for t in known) + FRETS
    usable = [p for p in pitches if bottom <= p <= top]
    if len(usable) < .98 * len(pitches):                   # single keys out of reach are switches of a sampler
        return None
    nearest = max(t[0] for t in known if t[0] <= min(usable))
    known = [t for t in known if t[0] == nearest]
    return known[0] if len(known) == 1 else min(known, key=lambda t: place(chords[:400], t)[1] * (1 + .05 * len(t)))


# ---- writing
def _quoted(text: str) -> str:
    return '"' + text.replace("\\", "/").replace('"', "'") + '"'


def _head(song: Midi, line: list[Bar]) -> list[str]:
    """What stands before the notes of each bar: signature, tempo, name of the part. The first track has it for all."""
    out, last, shown, tempo, at, name = [], None, 0.0, 120.0, 0, 0
    for n, bar in enumerate(line):
        text = []
        if (bar.beats, bar.unit) != last:
            last = bar.beats, bar.unit
            text.append(f"\\ts ({bar.beats} {bar.unit})")
        names = []
        while name < len(song.markers) and (song.markers[name][0] < bar.start + (bar.end - bar.start) / 2 or n == len(line) - 1):
            names.append(song.markers[name][1])
            name += 1
        if names:
            text.append("\\section " + _quoted(names[-1]))
        changes = {} if n else {0.0: tempo}
        while at < len(song.tempo) and song.tempo[at][0] < bar.end:
            tempo = song.tempo[at][1]
            changes[max(0.0, (song.tempo[at][0] - bar.start) / (bar.end - bar.start))] = tempo
            at += 1
        for where, bpm in changes.items():
            hide = " hide" if where or abs(bpm - shown) < 1 else ""                 # a slow-down is played, not written with fifty numbers
            shown = shown if hide else bpm
            # a little more than the place: the player cuts the fraction off
            text.append(f'\\tempo ({f"{bpm:.6f}".rstrip("0").rstrip(".")} "" {f"{where + 1e-9:.9f}" if where else 0}{hide})')
        out.append(" ".join(text))
    return out


def _kind(part: Part, guitars: bool) -> str:
    if part.channel == DRUMS:
        return "drums"
    if guitars:
        return "guitar" if part.program in GUITARS else "bass" if part.program in BASSES else ""
    low, high = min(n[2] for n in part.notes), max(n[2] for n in part.notes)
    return "guitar" if low >= 38 and high <= 88 else "bass" if low >= 23 and high <= 67 else ""


def to_alphatex(data: bytes) -> str:
    """The whole file for the tab player. ValueError as in `read`."""
    song = read(data)
    line = bars(song.signatures, max(n[1] for p in song.parts for n in p.notes) + QUARTER)
    guitars = any(p.channel != DRUMS and (p.program in GUITARS or p.program in BASSES) for p in song.parts)
    tracks = [(p, _kind(p, guitars), *strokes(p.notes, line, p.channel == DRUMS)) for p in song.parts]
    last = max(s[-1].end for _, _, s, _ in tracks)
    line = [b for b in line if b.start < last]
    head = _head(song, line)
    out = ["\\title " + _quoted(song.title)] if song.title else []
    for n, (part, kind, played, division) in enumerate(tracks):
        out += _track(part, kind, played, division, line, head if n == 0 else [""] * len(line))
    return "\n".join(out) + "\n"


def _track(part, kind, played, division, line, head) -> list[str]:
    chords = [s.pitches for s in played]
    strings = tuning(chords, kind == "bass") if kind in ("guitar", "bass") else None
    clef = ""
    if kind == "drums":
        staff = "\\staff {score}"
    elif strings:
        for s, places in zip(played, place(chords, strings)[0]):
            s.places = places
        staff = "\\staff {score tabs} \\tuning (" + " ".join(note_name(n) for n in reversed(strings)) + ")"
        clef = "\\clef F4 " if kind == "bass" else ""
    else:
        pitches = sorted(p for c in chords for p in c)
        staff = "\\staff {score}"
        clef = "\\clef F4 " if pitches[len(pitches) // 2] < 57 else ""

    def written(s: Stroke, tied: bool) -> str:
        if kind == "drums":                                # a drum rings as long as it likes
            notes = [] if tied else [str(p if 33 <= p <= 87 or p == 31 else 37) for p in s.pitches]
        elif strings:
            notes = [f"{'-' if tied else fret}.{len(strings) - string}" for string, fret in s.places]
        else:
            notes = [note_name(p) + ("{t}" if tied else "") for p in s.pitches if p >= 12]
        return "(" + " ".join(dict.fromkeys(notes)) + ")" if notes else "r"

    sounds, at = [], 0                                     # the rests between the chords belong to it
    for s in played:
        if s.start > at:
            sounds.append(Stroke(at, s.start))
        sounds.append(s)
        at = s.end
    sounds.append(Stroke(at, max(at, line[-1].end)))
    out, i = [f'\\track {_quoted(part.name)} {{ instrument {"percussion" if kind == "drums" else part.program} }}', staff], 0
    for bar, before, division_here in zip(line, head, division):
        beats = []
        while i < len(sounds) and sounds[i].start < bar.end:
            s = sounds[i]
            a, b = max(s.start, bar.start), min(s.end, bar.end)
            for k, (duration, effects) in enumerate(values(a, b, bar, division_here)):
                beats.append(written(s, k > 0 or a > s.start) + f".{duration}" + (f"{{{effects}}}" if effects else ""))
            if s.end > bar.end:
                break
            i += 1
        out.append(clef + (before + " " if before else "") + " ".join(beats) + " |")
        clef = ""
    return out
