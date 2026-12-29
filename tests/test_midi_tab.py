"""MIDI files as tabs: reading them, note values, places on the neck, and the result in the real tab player."""
import importlib.util
import json
import random
import re
import time

import pytest

from gp100mods.music import midi_tab, tabs
from gp100mods.music.fretboard import TUNINGS
from gp100mods.music.midi_tab import DAMAGED, EMPTY, UNREADABLE, Bar

Q = 480                                                    # ticks of a quarter in the files made here


def number(n: int) -> bytes:
    out = [n & 0x7F]
    while n := n >> 7:
        out.append(n & 0x7F | 0x80)
    return bytes(reversed(out))


def track(*events, notes=(), channel=0, name="", program=None) -> bytes:
    """`events` = (tick, bytes), `notes` = (start, length, pitch) in ticks."""
    all_ = [(t, 0, e) for t, e in events]
    if name:
        all_.append((0, 0, b"\xff\x03" + number(len(name.encode())) + name.encode()))
    if program is not None:
        all_.append((0, 0, bytes([0xC0 | channel, program])))
    for start, length, pitch in notes:
        all_ += [(start, 2, bytes([0x90 | channel, pitch, 100])), (start + length, 1, bytes([0x80 | channel, pitch, 0]))]
    out, at = b"", 0
    for t, _, e in sorted(all_, key=lambda x: x[:2]):
        out += number(t - at) + e
        at = t
    out += b"\x00\xff\x2f\x00"
    return b"MTrk" + len(out).to_bytes(4, "big") + out


def midi(*tracks, kind=1, division=Q) -> bytes:
    return b"MThd" + bytes([0, 0, 0, 6, 0, kind, 0, len(tracks)]) + division.to_bytes(2, "big") + b"".join(tracks)


def tempo(tick, bpm):
    return tick, b"\xff\x51\x03" + round(60e6 / bpm).to_bytes(3, "big")


def signature(tick, beats, unit):
    return tick, bytes([0xFF, 0x58, 4, beats, {4: 2, 8: 3, 16: 4}[unit], 24, 8])


# ---- the file
def test_a_file_is_read_with_running_status_and_everything_that_is_skipped():
    body = (b"\x00\xff\x03\x04Riff" b"\x00\xf0\x03\x01\x02\xf7" b"\x00\xc2\x1e" b"\x00\xb2\x07\x64"
            b"\x00\x92\x28\x50" b"\x00\x2f\x50"                      # two keys, the second without its status
            b"\x83\x60\x28\x00" b"\x00\x2f\x00"                      # velocity 0 lets them go after 480 ticks
            b"\x00\xe2\x00\x40" b"\x00\x92\x28\x50"                  # the last key is never let go
            b"\x83\x60\xff\x2f\x00")
    song = midi_tab.read(midi(b"MTrk" + len(body).to_bytes(4, "big") + body, kind=0) + b"XFIH\x00\x00\x00\x02ab")
    part, = song.parts
    assert song.title == "Riff" and (part.channel, part.program, part.name) == (2, 30, "Guitar")
    assert part.notes == [(0, 960, 40), (0, 960, 47), (960, 1920, 40)]


def test_a_key_struck_again_before_it_was_let_go_is_two_notes():
    song = midi_tab.read(midi(track(notes=[(0, 300, 60), (240, 240, 60)])))
    assert song.parts[0].notes == [(0, 600, 60), (480, 960, 60)]


def test_channels_become_parts_and_the_first_track_names_the_song():
    song = midi_tab.read(midi(track(name="Мой риф"), track(notes=[(0, 9, 40)], channel=1, program=29, name="Lead"), track(notes=[(0, 9, 36)], channel=9)))
    assert song.title == "Мой риф" and [(p.name, p.program) for p in song.parts] == [("Lead", 29), ("Drums", 0)]


def test_the_tempo_is_the_one_that_was_meant_and_the_sound_the_one_with_the_most_notes():
    song = midi_tab.read(midi(track(tempo(0, 137.5), tempo(Q, 133.721), (0, b"\xc0\x07"), (Q, b"\xc0\x1e"), notes=[(i * Q, Q, 40) for i in range(4)])))
    assert song.tempo == [(0, 137.5), (960, 133.721)] and song.parts[0].program == 30


@pytest.mark.parametrize("data, why", [
    (b"", DAMAGED), (b"RIFF" + bytes(40), DAMAGED), (midi(), DAMAGED), (midi(track()), EMPTY), (midi(track(notes=[(0, 9, 40)]), division=0), DAMAGED),
    (midi(track(notes=[(0, 9, 40)]), kind=2), UNREADABLE), (midi(track(notes=[(0, 9, 40)]), division=0xE728), UNREADABLE),
    (midi(track(notes=[(0x0FFFFFF0, 9, 40)]), division=1), UNREADABLE)])
def test_what_cannot_be_read_says_why(data, why):
    with pytest.raises(ValueError) as e:
        midi_tab.to_alphatex(data)
    assert str(e.value) == why


def test_a_damaged_file_is_an_error_and_never_a_crash():
    good, dice = midi(track(tempo(0, 90), signature(0, 3, 4)), track(notes=[(i * 160, 150, 40 + i % 20) for i in range(60)], program=30)), random.Random(1)
    for cut in range(len(good)):
        with pytest.raises(ValueError):
            midi_tab.read(good[:cut])
    for _ in range(300):
        bad = bytearray(good)
        for _ in range(dice.randint(1, 6)):
            bad[dice.randrange(14, len(bad))] = dice.randrange(256)
        try:
            midi_tab.to_alphatex(bytes(bad))
        except ValueError as e:
            assert str(e) in (DAMAGED, UNREADABLE, EMPTY)


# ---- bars and note values
def test_bars_follow_the_signatures_and_one_that_changes_too_early_cuts_its_bar():
    line = midi_tab.bars([(0, 3, 4), (2880, 7, 8), (2880 + 3360 + 1200, 4, 4)], 12000)
    assert [(b.start, b.beats, b.unit) for b in line] == [(0, 3, 4), (2880, 7, 8), (6240, 5, 16), (7440, 4, 4), (11280, 4, 4)]


@pytest.mark.parametrize("at, step", [
    ((0, 240, 480, 720), (240, 240)), ((0,), (240, 240)), ((0, 320, 640), (320,)), ((0, 640), (320,)), ((0, 120, 240, 360, 480), (120, 240)),
    ((0, 240, 480, 640, 800), (240, 160)), ((0, 192, 384, 576, 768), (192,)), ((25, 210, 510, 700), (240, 240)), ((15, 300, 660), (320,)),
    ((0, 455), (240, 240)), ((930,), (240, 240))])
def test_the_simplest_division_that_fits_is_taken(at, step):
    assert tuple(g.step for g in midi_tab.grids(Bar(0, 1, 4), at)) == step


def _lengths(tex: str) -> list[list[float]]:
    """For every track how long each bar is, in quarters."""
    out = []
    for text in re.split(r"\\track .*\n", tex)[1:]:
        lines = text.splitlines()[1:]
        out.append([sum(4 / int(d) * (1.5 if re.search(r"\bd\b", e or "") else 1) * (int(t[2]) / int(t[1]) if (t := re.search(r"tu (\d) (\d)", e or "")) else 1)
                        for d, e in re.findall(r"(?:\)|\br)\.(\d+)(?:\{([^}]*)\})?", x)) for x in lines])
    return out


def test_every_bar_is_full_whatever_is_played():
    dice = random.Random(5)
    for signatures in (((0, 4, 4),), ((0, 3, 4), (4320, 7, 8), (4320 + 1680, 6, 8)), ((0, 5, 16), (600, 12, 8), (3000, 4, 4))):
        tracks = []
        for channel in (0, 1, 9):
            notes, at = [], dice.choice((0, 77, 480))
            while at < 9000:
                long = dice.choice((60, 80, 96, 120, 160, 240, 240, 480, 960, 2500, dice.randint(5, 700)))
                notes += [(at, int(long * dice.choice((.4, .9, 1, 1.5))) + 1, dice.randint(40, 80)) for _ in range(dice.choice((1, 1, 1, 3, 6)))]
                at += long
            tracks.append(track(*(signature(*s) for s in signatures), notes=notes, channel=channel, program=30))
        data = midi(*tracks)
        wanted = [(b.end - b.start) / 960 for b in midi_tab.bars(midi_tab.read(data).signatures, 40000)]
        got = _lengths(midi_tab.to_alphatex(data))
        assert len(got) == 3 and len({len(g) for g in got}) == 1
        for g in got:
            assert g == pytest.approx(wanted[:len(g)])


def _notes(tex):
    return [re.sub(r"^(\\\w+ \([^)]*\) )*", "", x) for x in tex.splitlines() if x.endswith("|")]


def test_note_values_are_written_as_one_would():
    def one(*notes, **options):
        return _notes(midi_tab.to_alphatex(midi(track(*options.get("events", ()), notes=[(a, b, 40) for a, b in notes], program=30))))
    assert one((0, 1920)) == ["(0.6).1 |"]
    assert one((0, 1440), (1440, 240)) == ["(0.6).2{d} (0.6).8 r.8 |"]
    assert one((0, 400), (480, 470), (960, 960)) == ["(0.6).4 (0.6).4 (0.6).2 |"]                  # let go a little early
    assert one((0, 160), (160, 160), (320, 160)) == ["(0.6).8{tu 3 2} (0.6).8{tu 3 2} (0.6).8{tu 3 2} r.2{d} |"]
    assert one((0, 240), (240, 480), (720, 240)) == ["(0.6).8 (0.6).8 (-.6).8 (0.6).8 r.2 |"]
    assert one((1680, 480)) == ["r.2{d} r.8 (0.6).8 |", "(-.6).8 r.8 r.2{d} |"]
    assert one((0, 720), (720, 720), events=[signature(0, 6, 8)]) == ["(0.6).4{d} (0.6).4{d} |"]


# ---- places on the neck
STANDARD = TUNINGS[6]["Standard"]


def test_places_sound_right_and_the_hand_stays_where_it_is():
    scale = [57, 60, 62, 64, 67, 69, 72, 69, 67, 64, 62, 60, 57]                 # A minor pentatonic: fits under one hand
    places, _ = midi_tab.place([(p,) for p in scale], STANDARD)
    assert [STANDARD[s] + f for (s, f), in places] == scale
    frets = [f for (_, f), in places if f]
    assert max(frets) - min(frets) <= 3
    chord, = midi_tab.place([(40, 47, 52, 56, 59, 64)], STANDARD)[0]
    assert chord == ((0, 0), (1, 2), (2, 2), (3, 1), (4, 0), (5, 0))             # E major, as everybody plays it


def test_a_chord_no_hand_can_hold_keeps_its_lowest_and_highest_note():
    for chord in ((40, 41, 42, 43, 44, 88), tuple(range(45, 75, 2)), (40, 41), (30, 50), (5,)):
        places, = midi_tab.place([chord], STANDARD)[0]
        sound = [STANDARD[s] + f for s, f in places]
        assert len({s for s, _ in places}) == len(places) and set(sound) <= set(chord)
        if chord[0] >= 40 and len(chord) > 2:
            assert min(sound) == chord[0] and max(sound) == chord[-1]


def test_the_tuning_reaches_the_lowest_note():
    by_name = lambda n, name: TUNINGS[n][name]
    for low, wanted in ((40, by_name(6, "Standard")), (45, by_name(6, "Standard")), (38, by_name(6, "Drop D")), (39, by_name(6, "Half step down")),
                        (36, by_name(6, "Drop C")), (30, by_name(8, "Standard")), (25, by_name(9, "Standard"))):
        assert midi_tab.tuning([(low, low + 7, low + 12)] * 4 + [(60,)]) == wanted, low
    assert midi_tab.tuning([(28,), (40,)], bass=True) == by_name(4, "Bass") and midi_tab.tuning([(23,), (40,)], bass=True) == by_name(5, "Bass")
    assert midi_tab.tuning([(10,), (100,)]) is None
    assert midi_tab.tuning([(40,)] * 100 + [(3,)]) == STANDARD                   # one key that switches a sampler


def test_without_a_guitar_in_the_file_what_fits_one_becomes_a_tab():
    piano = track(notes=[(0, 480, 60), (480, 480, 64)], program=0)
    tex = midi_tab.to_alphatex(midi(piano, track(notes=[(0, 480, 24), (480, 480, 100)], channel=1, program=0)))
    assert tex.count("\\tuning") == 1
    tex = midi_tab.to_alphatex(midi(piano, track(notes=[(0, 480, 40)], channel=1, program=29)))
    assert tex.count("\\tuning") == 1 and "(C4).4 (E4).4" in tex


# ---- the page
def test_the_page_takes_a_midi_file(tmp_path, monkeypatch):
    from conftest import themed_app
    themed_app()
    from PySide6.QtWidgets import QMessageBox
    from gp100mods.app import tab_view, tabs_page
    from gp100mods.app.studio import Studio
    monkeypatch.setattr(tab_view, "available", lambda: False)
    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: said.append(a[-1]))
    page = tabs_page.TabsPage(Studio(None, tmp_path / "studio"))
    good, bad = tmp_path / "Song.MID", tmp_path / "bad.midi"
    good.write_bytes(midi(track(notes=[(0, 480, 40)], program=30)))
    bad.write_bytes(good.read_bytes()[:-9])
    page.add_files([good, bad])
    (id_, song), = page.songs.all.items()
    assert song["title"] == "Song" and page.songs.path(id_).read_bytes() == good.read_bytes() and page.songs.path(id_).suffix == ".mid"
    assert len(said) == 1 and "damaged" in said[0]
    text = page.songs.for_player(id_)
    assert b"(0.6).4" in text and page.songs.for_player(id_) is text                               # converted once
    other = tmp_path / "x.atex"
    other.write_text("\\title \"x\" . 3.3")
    assert page.songs.for_player(page.songs.add(other)) == other.read_bytes()


# ---- the whole way
def _song():
    """(file, {name: notes in ticks}, tempo changes in ticks): 3/4, 7/8 and 4/4, tempo changes on and inside bars."""
    changes = [(0, 100), (3 * Q, 133.7), (4 * Q + 160, 88.8), (6 * Q + 3 * Q, 171.3), (13 * Q, 60), (13 * Q + 60, 61.5), (13 * Q + 120, 63), (20 * Q, 140)]
    signatures = [(0, 3, 4), (6 * Q, 7, 8), (13 * Q, 4, 4)]                                       # two bars of each, then the rest
    e, a, g = (40, 47, 52), (45, 52, 57), (43, 47, 50, 55, 59, 67)
    lead, at = [], 0
    for length, chord in ((240, e), (240, (40,)), (160, (52,)), (160, (55,)), (160, (57,)), (480, a),                                    # 3/4: triplets
                          (120, (64,)), (360, (67,)), (240, (69,)), (720, e),                                                             # syncopated
                          (480, g), (240, (59,)), (960, a), (240, (60,)), (240, (62,)), (1200, e),                                        # 7/8, tied over bars
                          (240, (64,)), (240, (62,)), (240, (60,)),
                          (60 * 32 + 240, g), (80, (69,)), (80, (71,)), (80, (72,)), (320, (74,)), (320, (72,)), (320, (71,)), (480, (69,)), (960, e)):
        lead += [(at, length, p) for p in chord]
        at += length
    bass = [(t, 240, 28 + (t // 240) % 12) for t in range(0, at - 240, 480)]
    drums = [(t, 60, p) for t in range(0, at, 240) for p in ((42, 36) if t % 480 == 0 else (42,))]
    keys = [(t, 960, p) for t in range(0, at - 960, 960) for p in (60, 64, 67, 72)]
    data = midi(track(*(tempo(*c) for c in changes), *(signature(*s) for s in signatures), name='The "song"'), track(notes=lead, program=30, name="Lead"),
                track(notes=bass, channel=1, program=33, name="Bass"), track(notes=keys, channel=2, program=0, name="Keys"),
                track(notes=drums, channel=9, name="Kit"))
    return data, {"Lead": lead, "Bass": bass, "Keys": keys, "Kit": drums}, changes


@pytest.mark.skipif(importlib.util.find_spec("PySide6.QtWebEngineWidgets") is None, reason="needs PySide6-Addons")
def test_a_midi_file_sounds_the_same_in_the_real_player(tmp_path):
    """In a process of its own: the web engine must be prepared before the application exists."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    data, parts, changes = _song()
    (tmp_path / "s.atex").write_text(midi_tab.to_alphatex(data), encoding="utf-8")
    code = '''
import base64, json, os, sys, time
from conftest import themed_app
from gp100mods.app import tab_view
tab_view.prepare()
app = themed_app()
view, got = tab_view.TabView(), {}
view.event.connect(lambda k, d: got.setdefault(k, d) if k != "ready" or d["bars"] else None)
view.show()
view.call("load", base64.b64encode(open(sys.argv[1], "rb").read()).decode())
end = time.time() + 40
def wait(key):
    while key not in got and "error" not in got and time.time() < end:
        app.processEvents(); time.sleep(.01)
def ask(key, code):
    view.page.runJavaScript(code, 0, lambda t: got.setdefault(key, json.loads(t)))
    wait(key)
wait("loaded"); wait("ready")
for i in range(len(got.get("loaded", {}).get("tracks", ()))):
    ask(f"targets{i}", f"track = {i}; tab.targets()")
ask("drums", "JSON.stringify(api.score.tracks[3].staves[0].bars.map(b => b.voices[0].beats.map(x => [b.masterBar.start + x.playbackStart, x.notes.map(n => "
             "api.score.tracks[3].percussionArticulations[n.percussionArticulation].outputMidiNumber)])).flat().filter(x => x[1].length))")
view.page.runJavaScript("api.playerPositionChanged.on(e => window.length_ms = e.endTime); api.tickPosition = 960")
while not got.get("length") and time.time() < end:
    got.pop("length", None); ask("length", "JSON.stringify(window.length_ms || 0)")
print("RESULT" + json.dumps(got)); sys.stdout.flush()
os._exit(0)
'''
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(Path(__file__).parents[n] / d) for n, d in ((0, ""), (1, "src")))}
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path / "s.atex")], capture_output=True, text=True, timeout=60, env=env)
    line = next((x for x in out.stdout.splitlines() if x.startswith("RESULT")), None)
    assert line, out.stderr[-2000:]
    got = json.loads(line[6:])
    assert "error" not in got, got["error"]
    about = got["loaded"]
    assert about["title"] == "The 'song'" and [t["name"] for t in about["tracks"]] == list(parts) and about["tracks"][3]["percussion"]
    assert [t["tuning"] for t in about["tracks"]] == [list(STANDARD), [28, 33, 38, 43], [], []]
    clock = tabs.Clock([(t * 2, bpm) for t, bpm in changes])                     # the file's own times: 480 ticks there, 960 here
    assert got["length"] / 1000 == pytest.approx(clock.seconds(got["targets0"]["bars"][-1][1]), abs=.002)      # what the synthesizer itself plays
    for i, (name, notes) in enumerate(parts.items()):
        wanted = {}
        for start, length, pitch in notes:
            wanted.setdefault(start, [set(), length])[0].add(pitch)
        if name == "Kit":
            assert [(t, set(p)) for t, p in got["drums"]] == [(t * 2, p) for t, (p, _) in sorted(wanted.items())]
            continue
        d = got[f"targets{i}"]
        heard, _, _ = tabs.section(d, 0, len(d["bars"]) - 1)
        assert len(heard) == len(wanted)
        for h, (start, (pitches, length)) in zip(heard, sorted(wanted.items())):
            assert set(h.pitches) == pitches and h.time == pytest.approx(clock.seconds(start * 2), abs=.002)
            assert h.time + h.length == pytest.approx(clock.seconds((start + length) * 2), abs=.002)
            tuning = about["tracks"][i]["tuning"]
            assert not tuning or sorted(tuning[s] + f for s, f in h.places) == sorted(pitches)
