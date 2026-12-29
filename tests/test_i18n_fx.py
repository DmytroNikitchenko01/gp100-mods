"""The Effect builder in Russian: its pages, the block table they show, and what the library behind them says."""
import ast
import json
import re
import string
from pathlib import Path

import pytest
from conftest import russian_gap

from gp100mods import fxbuilder as fx
from gp100mods import i18n
from gp100mods.fxbuilder import ai, graph

SRC = Path(i18n.__file__).parent
PAGES = [SRC / "app" / f"{name}.py" for name in ("fx_page", "fx_graph_view", "fx_library", "fx_curve", "fx_palette", "fx_guide", "fx_texts")]
LIBRARY = [SRC / "fxbuilder" / f"{name}.py" for name in ("compile", "graph", "ai", "library", "audition")]
SAYS = {"tr": 0, "trn": 2, "Said": 0, "named": 1, "RecipeError": 0, "GraphError": 0}       # the call and which argument is the text
FX = json.loads((i18n.DIR / "ru" / "fx.json").read_text(encoding="utf-8"))


def used() -> dict:
    """{English text: is it a counted one}"""
    pytest.importorskip("PySide6")
    from gp100mods.app import fx_curve, fx_guide, fx_library, fx_page, fx_palette, fx_texts
    from gp100mods.app.fx_graph_view import choices
    out = dict.fromkeys([*graph.TITLE.values(), *fx_palette.SHORT.values(), *(name for name, _ in fx_palette.GROUPS), *fx_curve.CURVE_SHAPES,
                         *fx_curve.SHAPER_SHAPES, *(t for idea in fx_library.IDEAS for t in idea), "min", "max", "default",
                         *(t for what, hint, _ in fx_texts.BLOCKS.values() for t in (what, hint)), *fx_texts.VALUES.values(), *fx_texts.SPECIAL.values(),
                         *fx_texts.EFFECTS.values(), *(t for a, b, *_ in fx_guide.RULES + fx_guide.KEYS for t in (a, b)),
                         *(t for m in fx_guide.MISSIONS for t in (m.name, m.goal, m.learned, *(s.say for s in m.steps)))], False)
    for b in fx.table()["blocks"]:
        out.update(dict.fromkeys([*(p["name"] for p in b["params"]), *(p.get("name") or side for side in ("in", "out") for p in b[side] if p)], False))
        for p in b["params"]:
            texts = [label for _, label in choices(p)] if choices(p) else [p["unit"]]
            out.update({t: False for t in texts if re.search("[A-Za-z]", t) and not re.fullmatch(r"\d+/\d+\.?T?", t)})
    out.update({u: False for u in fx_page.UNITS if re.search("[A-Za-z]{2}", u)})
    for path in PAGES + LIBRARY:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                if name in SAYS and len(node.args) > SAYS[name] and isinstance(node.args[SAYS[name]], ast.Constant):
                    out[node.args[SAYS[name]].value] = name == "trn"
    out.update({n.value: False for n in ast.walk(ast.parse((SRC / "fxbuilder" / "ai.py").read_text(encoding="utf-8")))       # _near's sentences
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.endswith("are: {names}.")})
    return out


def values(text: str) -> set:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def test_texts_without_russian_are_listed():
    russian = i18n.load("ru")
    russian_gap([t for t in used() if t not in russian])


def test_translations_fit_their_texts_and_none_is_left_over():
    texts = used()
    russian_gap(FX.keys() - texts.keys(), "Russian left over")
    for english, russian in FX.items():
        if english not in texts:
            continue
        forms = russian.split("|") if texts[english] else [russian]
        assert len(forms) == (3 if texts[english] else 1), english
        for form in forms:
            if values_used(english):
                assert form.strip() and values(form) == values(english), english
    for other in ("editor", "firmware", "studio"):
        assert not FX.keys() & json.loads((i18n.DIR / "ru" / f"{other}.json").read_text(encoding="utf-8")).keys(), other


def values_used(text: str) -> bool:
    """Not every "{" is a place for a value: "a block of text starting with { ."."""
    return bool(re.search(r"\{\w+\}", text))


@pytest.mark.parametrize("path", PAGES, ids=lambda p: p.stem)
def test_no_text_goes_to_the_screen_untranslated(path):
    """The usual ways a widget gets its text, with a plain English sentence or an f-string in them."""
    ways = {"setText", "setToolTip", "setWindowTitle", "setPlaceholderText", "addAction", "addMenu", "QPushButton", "QCheckBox", "label", "_say",
            "information", "warning", "question", "setLabelText", "setInformativeText", "addButton", "emit", "addRow", "help_button", "step", "_group", "_note"}
    found = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) in ways:
            for a in node.args:
                text = a.value if isinstance(a, ast.Constant) else "".join(p.value for p in a.values if isinstance(p, ast.Constant)) if isinstance(a, ast.JoinedStr) else ""
                if isinstance(text, str) and re.search("[A-Za-z]{3}", text) and "<" not in text and not re.fullmatch("[a-z]+", text):      # one small word: the id of a field
                    found.append((node.lineno, text))
    assert not found


@pytest.mark.parametrize("path", LIBRARY, ids=lambda p: p.stem)
def test_an_error_that_reaches_the_screen_can_be_translated(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and getattr(node.exc.func, "id", "") in ("RecipeError", "GraphError"):
            assert node.exc.args and not isinstance(node.exc.args[0], ast.JoinedStr), f"{path.name}:{node.lineno}"


@pytest.fixture
def russian():
    before = i18n.language()
    i18n.use("ru")
    yield
    i18n.use(before)
