"""The Russian texts of the Editor and its windows, data/i18n/ru/editor.json."""
import ast
import json
import string
from pathlib import Path

import pytest
from conftest import russian_gap

SOURCE = Path(__file__).resolve().parent.parent / "src" / "gp100mods"
FILES = [SOURCE / "app" / f"{name}.py" for name in ("editor_page", "editor_widgets", "editor_worker", "add_effect_dialog", "side_panels", "power",
                                                    "slot_dialog", "tuner_dialog", "expression_dialog", "looper_dialog", "riff_card", "level_dialog", "through", "output_problem", "captures_dialog", "cabs_dialog", "ready_cabs", "effect_icons", "effect_list",
                                                    "search_field")]
FILES += [SOURCE / "pedal" / "memory_dump.py", SOURCE / "editor" / "protocol.py", SOURCE / "editor" / "model.py", SOURCE / "editor" / "preset_file.py"]


def once(pairs):
    assert len(dict(pairs)) == len(pairs), "a key is there twice"
    return dict(pairs)


RUSSIAN = json.loads((SOURCE / "data" / "i18n" / "ru" / "editor.json").read_text(encoding="utf-8"), object_pairs_hook=once)


def used() -> dict:
    """{English text: is it a counted one} for every tr() and trn()."""
    found = {}
    for file in FILES:
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("tr", "trn"):
                counted = node.func.id == "trn"
                key = node.args[2 if counted else 0]
                assert isinstance(key, ast.Constant) and isinstance(key.value, str), f"{file.name}:{node.lineno}: not a plain text"
                assert found.setdefault(key.value, counted) == counted, key.value
    return found


def fields(text: str) -> set:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name is not None}


def test_every_text_is_translated_and_no_translation_is_left_over():
    texts = used()
    russian_gap(texts.keys() - RUSSIAN.keys())
    russian_gap(RUSSIAN.keys() - texts.keys(), "Russian left over")


@pytest.mark.parametrize("english, counted", used().items())
def test_translation_takes_the_same_values(english, counted):
    if english not in RUSSIAN:
        return
    forms = RUSSIAN[english].split("|") if counted else [RUSSIAN[english]]
    assert len(forms) == (3 if counted else 1)
    for form in forms:
        assert form.strip() and fields(form) == fields(english)


def test_messages_that_offer_the_update_page_name_it():
    """The page looks for these words to show the button that opens it (EditorPage._show_offline)."""
    for english, russian in RUSSIAN.items():
        assert ("Firmware → Update pedal" in english) == (RUSSIAN["Firmware → Update pedal"] in russian), english
