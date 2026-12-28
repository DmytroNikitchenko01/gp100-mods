"""Finding things by what people type: case, spaces and signs do not count ("ts 808" = "TS-808"), Russian words and slang find the English names,
the best hit comes first, and a slip of the finger still finds something. No Qt in here; the search fields are in app/search_field.py.

    find([("key", [(100, "name", "Marshall JCM800"), ...]), ...], "маршал 800") -> Found
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

INSIDE = 10                       # points for a hit in the middle of a word: "rat" in "Vibrato". Listed only when there is nothing better
SMALL_WORDS = {"the", "a", "an", "and", "of", "with", "и", "с", "как", "у"}

# The beginning of a Russian word -> what to look for. A few English nicknames below.
RUSSIAN = {
    "усил": "amp", "голов": "amp", "кабинет": "cabinet", "колонк": "cabinet", "динамик": "cabinet", "перегруз": "drive", "овердрайв": "drive overdrive",
    "драйв": "drive", "дисторш": "distortion drive", "дист": "distortion drive", "фуз": "fuzz", "буст": "boost", "дилей": "delay", "дилэй": "delay", "делей": "delay", "задержк": "delay",
    "эхо": "echo delay", "ревер": "reverb", "холл": "hall", "комнат": "room", "церк": "church", "пружин": "spring", "пластин": "plate", "плейт": "plate",
    "шиммер": "shimmer", "хорус": "chorus", "корус": "chorus", "фленжер": "flanger", "флэнжер": "flanger", "флянжер": "flanger", "фейзер": "phase smallstone",
    "фэйзер": "phase smallstone", "фазер": "phase smallstone", "тремоло": "trem", "вибрато": "vibrato", "вау": "wah", "квак": "wah", "компресс": "comp", "лимитер": "limiter",
    "шумодав": "gate decimator", "шумоподав": "gate decimator", "гейт": "gate", "эквал": "eq", "октав": "octav", "питч": "pitch", "гармон": "harmony harmonic", "модуля": "modulation",
    "динамич": "dynamics", "синт": "synth", "лесли": "rotary", "ротор": "rotary", "вертуш": "rotary", "лента": "tape", "ленточ": "tape", "акуст": "acoustic", "бас": "bass", "чист": "clean",
    "маршал": "marshall", "фендер": "fender", "меса": "mesa", "месса": "mesa", "буги": "boogie", "бугги": "boogie", "вокс": "vox", "оранж": "orange", "орандж": "orange",
    "пиви": "peavey", "пеави": "peavey", "солдано": "soldano", "дизель": "diezel", "диезел": "diezel", "энгл": "engl", "фридман": "friedman", "босс": "boss",
    "ибанез": "ibanez", "клон": "klon", "кентавр": "centaur", "рэт": "rat", "крыса": "rat", "маф": "muff", "биг": "big", "данлоп": "dunlop", "роланд": "roland", "ампег": "ampeg",
    "хайват": "hiwatt", "богнер": "bogner", "ректо": "rectifier", "ректиф": "rectifier", "тюб": "tube", "туб": "tube", "скример": "screamer", "скрим": "screamer",
    "металлик": "metallica", "хендрикс": "hendrix", "корн": "korn", "слипнот": "slipknot", "нирван": "nirvana", "флойд": "floyd", "гилмор": "gilmour", "хэтфилд": "metallica",
    "хетфилд": "metallica", "эдж": "edge", "квин": "queen", "цеппелин": "zeppelin", "кобейн": "nirvana cobain",
}
NICKNAMES = {
    "метал": "metal",
    "plexi": "jmp50", "recto": "rectifier", "evh": "5150 vanhalen", "ts9": "tubescreamer", "hetfield": "metallica", "leslie": "rotary", "overdrive": "drive", "distortion": "drive",
    "compressor": "comp", "equalizer": "eq", "phaser": "phase smallstone", "tremolo": "trem", "octaver": "octav", "echo": "delay", "amplifier": "amp", "speaker": "cabinet",
    "slo": "soldano", "tubescreamer": "ts808", 
}
_LETTERS = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                    "a b v g d e e zh z i y k l m n o p r s t u f h c ch sh sh  y  e yu ya".split(" ")))
_KEYS = dict(zip("йцукенгшщзхъфывапролджэячсмитьбю", "qwertyuiop[]asdfghjkl;'zxcvbnm,."))
_TOKEN = re.compile(r"\d+|[^\W\d_]+")


def squeeze(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalnum())


@lru_cache(maxsize=8192)
def _parts(text: str) -> tuple:
    """(letters and digits in one piece, {where a word or a number begins}, the words)"""
    words = _TOKEN.findall(text.lower())
    at, starts = 0, set()
    for w in words:
        starts.add(at)
        at += len(w)
    return "".join(words), frozenset(starts), tuple(words)


@lru_cache(maxsize=1024)
def _meanings(word: str) -> tuple:
    """(what to look for, how well it means the word)"""
    out = [(word, 1.0)]
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        out.append((word[:-1], .98))                          # "delays"
    for w in (word, word[:-1] if word.endswith("s") else word):
        out += [(m, .9) for m in NICKNAMES.get(w, "").split() if m != word]
    if re.search("[а-яё]", word):
        for stem, means in RUSSIAN.items():
            if word.startswith(stem) or len(word) > 2 and stem.startswith(word):
                out += [(m, 1.0 - .03 * i) for i, m in enumerate(means.split())]
    return tuple(dict.fromkeys(out))


def _points(word: str, text: str) -> float:
    """1 at the beginning of the text, a little less at a later word or for a part of one, 0 = not there, -1 = only inside a word."""
    whole, starts, _ = _parts(text)
    at = whole.find(word)
    if at < 0:
        return 0
    best = -1.0 if len(word) > 2 else 0
    while at >= 0:
        if at in starts:
            best = max(best, (1.0 if at == 0 else .9) * (1 if at + len(word) in starts or at + len(word) == len(whole) else .93))
        at = whole.find(word, at + 1)
    return best


def _distance(a: str, b: str, most: int) -> int:
    """Letters to change, add, drop or swap; more than `most` is not counted out."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    before, row = None, list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row, older = row, [i], before
        for j, y in enumerate(b, 1):
            cost = min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (x != y))
            if older and i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, older[j - 2] + 1)
            row.append(cost)
        before = last
    return row[-1]


def _similar(word: str, text: str) -> float:
    if not word.isalpha() or len(word) < 4:
        return 0
    most = 1 if len(word) < 7 else 2
    best = most + 1
    for token in _parts(text)[2]:
        if token.isalpha() and len(token) > 3 and token[0] == word[0]:
            best = min(best, _distance(word, token, most), _distance(word, token[:len(word)], most) if len(token) > len(word) else best)
    return 0 if best > most else .8 - .2 * best


@dataclass
class Hit:
    key: object
    points: float
    kind: str                     # which text said yes: the kind given with it
    text: str
    weakest: float = 0            # the points of the word that fits worst


@dataclass
class Found:
    hits: list = field(default_factory=list)      # best first
    similar: bool = False                         # nothing is spelled like this: these are the nearest


def _search(things, words, points) -> list:
    hits = []
    for key, texts in things:
        total, reason = 0, None
        for word in words:
            best = max(((weight * p if p > 0 else INSIDE if p else 0, kind, text)
                        for weight, kind, text in texts for p in (points(word, text),)), default=(0, "", ""), key=lambda x: x[0])
            if best[0] <= 0:
                break
            total += best[0]
            if reason is None or best[0] < reason[0]:         # the weakest word says why it is here
                reason = best
        else:
            hits.append(Hit(key, total / len(words), reason[1], reason[2], reason[0]))
    good = [h for h in hits if h.weakest > INSIDE] or hits
    return sorted(good, key=lambda h: -h.points)              # equal ones stay in their order


def _best_meaning(word, text):
    return max((p * good if p > 0 else p for meaning, good in _meanings(word) for p in (_points(meaning, text),)), key=lambda p: (p > 0, abs(p)))


def _words(query: str) -> list:
    words = [w for w in (squeeze(w) for w in query.split()) if w]
    return [w for w in words if w not in SMALL_WORDS] or words


def find(things, query: str, guess: bool = True) -> Found:
    """`things`: [(key, [(weight, kind, text)])]. Every word of the query has to be in one of a thing's texts. `guess`: if nothing is, try the
    wrong keyboard layout and slips of the finger."""
    things, words = list(things), _words(query)
    if not words:
        return Found([Hit(key, 0, "", "") for key, _ in things])
    hits = _search(things, words, _best_meaning)
    if hits or not guess:
        return Found(hits)
    if re.search("[а-яё]", query.lower()):
        typed = "".join(_KEYS.get(c, c) for c in query.lower())
        if _words(typed) and (hits := _search(things, _words(typed), _best_meaning)):
            return Found(hits)
        words = _words("".join(_LETTERS.get(c, c) for c in query.lower()))
        if hits := _search(things, words, lambda w, t: max(_points(w, t), 0)):
            return Found(hits)
    near = lambda w, t: max(_best_meaning(w, t), _similar(w, t), 0)
    hits = _search(things, words, near)
    if not hits and len(words) > 1:                           # "mesa boogie oversized": the ones with all words but one
        hits = max((_search(things, words[:i] + words[i + 1:], near) for i in reversed(range(len(words)))), key=len)
    return Found(hits, True)


def matches(query: str, *texts: str) -> bool:
    """For lists that keep their order: is every word in one of the texts, also inside of a word?"""
    return bool(find([(0, [(100, "", t) for t in texts])], query, guess=False).hits)
