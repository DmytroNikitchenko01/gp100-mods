"""The Russian texts of the firmware pages, the update page, the output settings and what the libraries behind them say."""
import ast
import json
import re
import string
from pathlib import Path

import pytest
from conftest import russian_gap

from gp100mods import i18n

SRC = Path(i18n.__file__).parent
RU = i18n.DIR / "ru"
TOOLS = SRC.parents[1] / "firmware" / "opengp100" / "sources" / "tools"
FILES = [SRC / f"{name}.py" for name in (
    "app/pages", "app/preset_list", "app/update_page", "app/outputs_dialog", "app/settings_dialog", "app/computer_sound", "app/sound_buffers", "app/short_output", "app/screen_theme_card", "app/effect_choice_card",
    "app/widgets", "app/errors", "app/workers", "pedal/__init__", "pedal/official_transfer", "pedal/portable", "update_file", "valeton",
    "features", "frmw", "bundle", "presets", "drums", "screen_themes", "cab/convert", "nam/convert", "bootanim/encode", "bootanim/format")]
if (RU / "studio.json").exists():                            # main.py's texts about the other pages are in there
    FILES.append(SRC / "app" / "main.py")
ENGLISH_ONLY = [SRC / "listen.py", SRC / "stock" / "boot_gif.py",
                *(TOOLS / f"{name}.py" for name in ("stock_usb_update", "user_backup", "user_data_v1", "user_data_v2", "pack_stock_update"))]


def keys(path) -> list:
    """[(text, is it a counted one)] of all tr("...") and trn(n, "...", "...") in a file."""
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        name = getattr(node.func, "id", "") if isinstance(node, ast.Call) else ""
        if name in ("tr", "trn"):
            key = node.args[0 if name == "tr" else 2]
            if isinstance(key, ast.Constant):
                found.append((key.value, name == "trn"))
    return found


def written(paths) -> set:
    """All texts in these files; what an f-string puts in is written {}."""
    texts = set()
    for path in paths:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                texts.add(node.value)
            elif isinstance(node, ast.JoinedStr):
                texts.add("".join(p.value if isinstance(p, ast.Constant) else "{}" for p in node.values))
    return texts


def values(text: str) -> set:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


@pytest.fixture
def russian():
    before = i18n.language()
    i18n.use("ru")
    yield
    i18n.use(before)


def test_texts_without_russian_are_listed():
    known = i18n.load("ru")
    missing = [(path.name, text) for path in FILES for text, _ in keys(path) if text not in known]
    russian_gap(missing)


def test_placeholders_and_plural_forms_fit():
    own = json.loads((RU / "firmware.json").read_text(encoding="utf-8"))
    counted = {text for path in FILES for text, many in keys(path) if many}
    for english, translated in own.items():
        forms = translated.split("|")
        assert len(forms) == (3 if english in counted else 1), english
        for form in forms:
            assert form.strip() and values(form) == values(english), english


def test_no_translation_without_its_text():
    """A text that was changed in the code leaves its old translation behind."""
    manifest = json.loads((SRC / "data" / "firmware" / "manifest.json").read_text(encoding="utf-8"))["firmwares"]
    known = written([*FILES, SRC / "app" / "main.py", *ENGLISH_ONLY])
    known |= {fw["notes"] for fw in manifest} | {f["name"] for fw in manifest for f in fw["fills"]}
    own = json.loads((RU / "firmware.json").read_text(encoding="utf-8"))
    russian_gap([text for text in own if text not in known], "Russian left over")
    russian_gap([fw["notes"] for fw in manifest[-1:] if fw["notes"] not in own])


def test_templates_still_fit_what_the_other_programs_say():
    pytest.importorskip("PySide6")
    from gp100mods.app.computer_sound import FROM_LISTEN
    from gp100mods.app.update_page import FROM_UPDATER
    own = json.loads((RU / "firmware.json").read_text(encoding="utf-8"))
    said = written(ENGLISH_ONLY)
    for template in (*FROM_LISTEN, *FROM_UPDATER):
        russian_gap([template] if template not in own else [])
        if not template.endswith(" packets"):                # one text there, with the name of the part put in
            assert re.sub(r"\{\w+\}", "{}", template) in said, template


def test_english_only_texts_are_translated_on_arrival(russian):
    pytest.importorskip("PySide6")
    from gp100mods.app.update_page import FROM_UPDATER, explain
    from gp100mods.app.workers import tr_foreign
    assert tr_foreign("Application: 2048/9000 packets", FROM_UPDATER) == "Прошивка: пакеты 2048/9000"
    assert tr_foreign("Saved user data to /tmp/{a}.ogpbackup", FROM_UPDATER) == "Данные сохранены в /tmp/{a}.ogpbackup"
    assert tr_foreign("something else {x}", FROM_UPDATER) == "something else {x}"
    lost = explain("Pedal disconnected")
    assert lost != "Pedal disconnected" and explain("[Errno 19] " + i18n.tr("Pedal disconnected")) == lost
    assert explain("No backup response. Install a current OpenGP100 build and try again.").startswith("Процессор не ответил")


def test_a_cut_can_be_typed_in_both_languages(russian):
    pytest.importorskip("PySide6")
    from conftest import themed_app
    from PySide6.QtGui import QValidator
    from gp100mods.app.outputs_dialog import CutBox
    themed_app()
    box = CutBox(19, 20000, 19)
    assert box.textFromValue(19) == "Выкл" and box.textFromValue(80) == "80 Гц"
    for text, value in (("80 Гц", 80), ("80 hz", 80), ("90", 90), ("выкл", 19), ("off", 19)):
        assert box.validate(text, 0)[0] == QValidator.Acceptable and box.valueFromText(text) == value
    assert box.validate("вы", 0)[0] == QValidator.Intermediate and box.validate("x", 0)[0] == QValidator.Invalid
