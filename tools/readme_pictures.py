"""Takes the pictures of the app in the README (docs/img/app-*.png): the real windows with a made-up pedal and a made-up song.

From the repository root, with the app, tabs and dev parts installed:
    python tools/readme_pictures.py [directory]
Nothing of the user's is touched or shown: the settings, songs and progress live in a temporary directory, and no pedal is looked for.
The pictures of the pedal's screen (docs/img/screen-*.png) come from firmware/opengp100/sources/tools/dump_screens.c, four times enlarged.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = tempfile.TemporaryDirectory()
for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
    os.environ[name] = HOME.name
os.environ["QT_SCALE_FACTOR"] = "2"
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "src")]

from PySide6.QtWidgets import QPushButton                             # noqa: E402
from conftest import themed_app                                        # noqa: E402  offscreen, English, no pedal, no network
from fake_og import FakeOg, make_record                                # noqa: E402
from gp100mods.app import main                                         # noqa: E402
from gp100mods.app.editor_page import EditorPage                       # noqa: E402
from gp100mods import fxbuilder as fx                                   # noqa: E402
from gp100mods.editor import model                                     # noqa: E402
from gp100mods.fxbuilder.graph import Graph                             # noqa: E402

NAMES = ("Blues Lead", "Glass Clean", "Edge Break", "Big Fuzz", "Slap Twang", "Blue Hour", "Wide Chorus", "Solo Boost",
         "Dotted 8th", "Shimmer Pad", "Funk Wah", "Tight Metal", "Warm Jazz", "Surf Spring", "Octave Riff", "Ambient")      # at most 12 characters
CHAIN = ("Ross Compressor", "Ibanez TS-808", "Fender '65 Twin Reverb", "Fender '65 Twin 2x12", "Tube Tape Echo", "Plate")


def presets():
    catalog = model.catalog()
    effects = {e.name: (family, e) for family in range(9) for e in catalog.effects(family)}
    chain = [(effects[n][0], effects[n][1].id, True, {p.slot: p.default for p in effects[n][1].params}) for n in CHAIN]
    return [make_record(n, chain) for n in NAMES] + [bytes(model.RECORD_BYTES)] * (198 - len(NAMES))


def song(path: Path):
    """Eight bars in A minor, written for this picture."""
    names = {0: ("C", 0), 2: ("D", 0), 4: ("E", 0), 5: ("F", 0), 7: ("G", 0), 8: ("G", 1), 9: ("A", 0), 11: ("B", 0)}
    strings = {1: 64, 2: 59, 3: 55, 4: 50, 5: 45, 6: 40}
    chords = (((5, 0), (4, 2), (3, 2), (2, 1), (1, 0), (2, 1), (3, 2), (4, 2)), ((6, 1), (4, 3), (3, 2), (2, 1), (1, 1), (2, 1), (3, 2), (4, 3)),
              ((5, 3), (4, 2), (3, 0), (2, 1), (1, 0), (2, 1), (3, 0), (4, 2)), ((6, 0), (5, 2), (4, 2), (3, 1), (2, 0), (3, 1), (4, 2), (5, 2)))
    bars = []
    for number, chord in enumerate(chords * 2, 1):
        notes = ""
        for string, fret in chord:
            midi = strings[string] + fret + 12                          # a guitar is written an octave higher than it sounds
            step, alter = names[midi % 12]
            notes += (f"<note><pitch><step>{step}</step><alter>{alter}</alter><octave>{midi // 12 - 1}</octave></pitch><duration>1</duration>"
                      f"<type>eighth</type><notations><technical><string>{string}</string><fret>{fret}</fret></technical></notations></note>")
        head = "" if number > 1 else (
            "<attributes><divisions>2</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>"
            "<clef><sign>G</sign><line>2</line><clef-octave-change>-1</clef-octave-change></clef><staff-details><staff-lines>6</staff-lines>"
            + "".join(f'<staff-tuning line="{i}"><tuning-step>{s}</tuning-step><tuning-octave>{o}</tuning-octave></staff-tuning>'
                      for i, (s, o) in enumerate((("E", 2), ("A", 2), ("D", 3), ("G", 3), ("B", 3), ("E", 4)), 1))
            + '</staff-details><transpose><diatonic>0</diatonic><chromatic>0</chromatic><octave-change>-1</octave-change></transpose></attributes>'
              '<direction><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>96</per-minute></metronome></direction-type>'
              '<sound tempo="96"/></direction>')
        bars.append(f'<measure number="{number}">{head}{notes}</measure>')
    path.write_text('<?xml version="1.0" encoding="UTF-8"?><score-partwise version="3.1"><work><work-title>Evening Etude</work-title></work>'
                    '<identification><creator type="composer">OpenGP100</creator></identification><part-list><score-part id="P1">'
                    '<part-name>Guitar</part-name><score-instrument id="I1"><instrument-name>Guitar</instrument-name></score-instrument>'
                    '<midi-instrument id="I1"><midi-program>26</midi-program></midi-instrument></score-part></part-list>'
                    f'<part id="P1">{"".join(bars)}</part></score-partwise>')


def run(out: Path):
    app = themed_app()

    def wait(condition=lambda: False, seconds=2.0):
        end = time.time() + seconds
        while time.time() < end and not condition():
            app.processEvents()
            time.sleep(0.01)

    fake = FakeOg(presets())
    fake.protocol, fake.load = 15, (430, 450)
    main.EditorPage = lambda: EditorPage(connector=fake.connector)
    window = main.MainWindow()
    window.resize(1280, 800)
    window.show()

    def picture(name, page, seconds=1.5):
        window.show_page(page)
        wait(seconds=seconds)
        window.grab().save(str(out / f"app-{name}.png"))
        print(name)

    editor = window.editor_page
    window.show_page(main.EDITOR_PAGE)
    wait(lambda: editor.patch is not None and editor.names, 10)
    for slot in (0, 3, 7):
        editor.labels.set_star(slot, NAMES[slot], True)
    editor._fill_presets()
    editor._select(1)
    picture("editor", main.EDITOR_PAGE, 4)
    window.show_page(main.FX_PAGE)
    wait(seconds=2)
    builder = window.made[main.FX_PAGE]
    builder.load_graph(Graph.load(fx.recipes_dir() / "ducking_verb.ogfx"))
    wait(seconds=1)
    builder.view.fit()
    picture("effect-builder", main.FX_PAGE)
    file = Path(HOME.name) / "Evening Etude.musicxml"
    song(file)
    window.show_page(main.TABS_PAGE)
    tabs = window.made[main.TABS_PAGE]
    tabs.add_files([file])
    wait(seconds=2)
    for b in tabs.findChildren(QPushButton):
        if b.text() == "\u23ee":                         # few Linux fonts have this sign: they show an empty box
            b.setText("|\u25c0")
    picture("tabs", main.TABS_PAGE, 12)
    editor.shutdown()
    window.close()


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs/img"
    target.mkdir(parents=True, exist_ok=True)
    run(target)
    sys.stdout.flush()
    HOME.cleanup()
    os._exit(0)                                            # the browser of the tabs page does not always end by itself
