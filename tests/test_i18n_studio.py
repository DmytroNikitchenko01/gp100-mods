"""The learning pages in Russian: their own texts and those of the library they show (scales, chords, tunings, exercises)."""
import ast
import json
import re
from pathlib import Path

from conftest import russian_gap
from gp100mods import i18n
from gp100mods.music import exercises, fretboard, theory

SRC = Path(__file__).resolve().parent.parent / "src" / "gp100mods"
PAGES = ("main", "studio", "session", "learn_widgets", "neck", "fretboard_page", "theory_page", "practice_page", "jam_page", "bend_page", "progress_page",
         "pedal_page", "app_settings_page", "tabs_page", "tab_view", "../web_engine", "memory_page", "volume", "level_meter", "last_minutes", "clip_view", "clip_dialog", "beat_bar", "song_parts", "spectrum_card", "whats_new",
         "home_page", "sound_bar", "sidebar_motion", "listening", "menu_order")


def used() -> dict:
    """{English text: is it a counted one}"""
    out = {}
    for page in PAGES:
        for node in ast.walk(ast.parse((SRC / "app" / f"{page}.py").read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("tr", "trn"):
                key = node.args[2 if node.func.id == "trn" else 0]
                if isinstance(key, ast.Constant):
                    out[key.value] = node.func.id == "trn"
    data = [t for s in (*theory.SCALES.values(), *theory.CHORDS.values()) for t in (s.name, s.group, s.about) if t]
    data += [t for e in exercises.EXERCISES for t in (e.title, e.about, e.topic)]
    data += [*theory.INTERVAL_NAMES.values(), *exercises.LEVELS.values(), *(n for t in fretboard.TUNINGS.values() for n in t)]
    data += re.findall(r'SoundError\("([^"]+)"\)', (SRC / "music" / "audio.py").read_text(encoding="utf-8"))
    data += next(ast.literal_eval(node.value) for node in ast.parse((SRC / "app" / "pedal_page.py").read_text(encoding="utf-8")).body
                 if isinstance(node, ast.Assign) and node.targets[0].id == "DRUM_SOUNDS")          # the count-in's sounds, by name
    return {**dict.fromkeys(data, False), **out}


def test_translations_take_the_same_values():
    texts, russian = used(), i18n.load("ru")
    russian_gap([t for t in texts if t not in russian])
    for english, counted in texts.items():
        if english not in russian:
            continue
        forms = russian[english].split("|") if counted else [russian[english]]
        assert len(forms) == (3 if counted else 1), english
        for form in forms:
            assert form.strip() and set(re.findall(r"\{\w+\}", form)) == set(re.findall(r"\{\w+\}", english)), english


def test_no_translation_is_left_over_or_contradicts_another_file():
    own = json.loads((SRC / "data" / "i18n" / "ru" / "studio.json").read_text(encoding="utf-8"))
    russian_gap(own.keys() - used().keys(), "Russian left over")
    for other in ("editor", "firmware"):
        assert not own.keys() & json.loads((SRC / "data" / "i18n" / "ru" / f"{other}.json").read_text(encoding="utf-8")).keys()
