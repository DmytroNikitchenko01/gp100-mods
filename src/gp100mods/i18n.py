"""The app's languages. English is written in the code and is the key: `tr("Save")`. Other languages are in data/i18n/<language>/*.json,
one file per part of the app, {"English text": "translation"}.

    tr("{n} effects", n=3)          the values go in after the translation, so a language can put them where it needs them
    trn(n, "{n} note", "{n} notes") for counted things; Russian has three forms, written "one|few|many"

`use()` is called before the app's modules are loaded (app/__init__.py), so constants in them can be translated too. A text without a
translation is shown in English."""
from __future__ import annotations

import json
from pathlib import Path

LANGUAGES = {"en": "English", "ru": "Русский"}
DIR = Path(__file__).resolve().parent / "data" / "i18n"
_language, _texts = "en", {}


def load(language: str) -> dict:
    texts = {}
    for f in sorted((DIR / language).glob("*.json")):
        texts.update(json.loads(f.read_text(encoding="utf-8")))
    return texts


def use(language: str):
    global _language, _texts
    _language = language if language in LANGUAGES else "en"
    _texts = {} if _language == "en" else load(_language)


def language() -> str:
    return _language


def tr(text: str, **values) -> str:
    text = _texts.get(text, text)
    return text.format(**values) if values else text


def _form(n: int) -> int:
    """Which of the Russian forms: 1 нота, 2 ноты, 5 нот."""
    n = abs(n)
    if n % 10 == 1 and n % 100 != 11:
        return 0
    return 1 if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else 2


def trn(n: int, one: str, many: str, **values) -> str:
    text = _texts.get(many)
    if text is None:
        text = one if n == 1 else many
    elif "|" in text:
        text = text.split("|")[_form(n)]
    return text.format(n=n, **values)
