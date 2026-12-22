"""Index of docs/recurring-mistakes.md: which entry a failing command's output matches.

Each `### N.M` entry's **Looks like:** paragraph gives code spans; a span is a needle when it is specific enough: it
contains a space, or it is at least 16 characters with something other than letters and digits in it (a file or test
name, `DISABLED-use-a-pull-request`). Spans that start with a command (`git status`) are skipped. In a needle `...` and `…`
match anything, `<x>` matches one word and a lone `N` a number.

  python3 lessons.py match 'text of an error'     # which entries match
  python3 lessons.py list                         # every needle with its section
"""
from __future__ import annotations

import re
import sys
from functools import lru_cache
from pathlib import Path

DOC = Path(__file__).resolve().parents[1] / "docs" / "recurring-mistakes.md"
LOOKS, RULE = "**Looks like:**", "**Rule:**"
COMMAND = re.compile(r"^(?:git|gh|make|cmake|python3?|pytest|pip|grep|pgrep|sudo|\.venv/\S+)\s")


def _paragraphs(block: str) -> list[str]:
    return [" ".join(line.strip() for line in p.splitlines()) for p in re.split(r"\n[ \t]*\n", block) if p.strip()]


def _spans(text: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"`([^`]+)`", text)]


def _first_sentence(text: str) -> str:
    inside = False
    for i, ch in enumerate(text):
        if ch == "`":
            inside = not inside
        elif not inside and ch in ".!?" and (i + 1 == len(text) or text[i + 1].isspace()):
            if not re.search(r"(?:\be\.g|\bi\.e|\bvs)$", text[:i]):
                return text[: i + 1]
    return text


def specific(needle: str) -> bool:
    if COMMAND.match(needle):
        return False
    if any(ch.isspace() for ch in needle):
        return True
    return len(needle) >= 16 and not needle.isalnum()


@lru_cache(maxsize=None)
def _pattern(needle: str) -> re.Pattern[str]:
    regex = ""
    for part in re.split(r"(<[^<>\s]+>|\.\.\.|…|\bN\b)", needle):
        if part in ("...", "…"):
            regex += ".*?"
        elif part == "N":
            regex += r"\d+"
        elif part.startswith("<") and part.endswith(">") and len(part) > 2:
            regex += r"\S+"
        else:
            regex += re.escape(part)
    return re.compile(regex)


def index(doc: Path = DOC) -> list[tuple[str, str, str]]:
    """(needle, "§N.M", first sentence of the Rule) for every specific Looks-like span."""
    try:
        text = doc.read_text(encoding="utf-8")
    except OSError:
        return []
    out = []
    heads = list(re.finditer(r"^(#{2,3})\s+(.*)$", text, re.MULTILINE))
    for i, head in enumerate(heads):
        number = re.match(r"(\d+\.\d+)\s", head.group(2))
        if head.group(1) != "###" or not number:
            continue
        body = text[head.end(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        paras = _paragraphs(body)
        looks = next((p for p in paras if p.startswith(LOOKS)), None)
        rule = next((p for p in paras if p.startswith(RULE)), "")
        if looks is None:
            continue
        sentence = _first_sentence(rule[len(RULE):].strip())
        seen = set()
        for needle in _spans(looks[len(LOOKS):]):
            if needle not in seen and specific(needle):
                seen.add(needle)
                out.append((needle, f"§{number.group(1)}", sentence))
    return out


def matches(text: str, limit: int = 3, doc: Path = DOC) -> list[tuple[str, str, str]]:
    """Entries whose needle occurs in `text`: one per section, at most `limit`."""
    hits, sections = [], set()
    for entry in index(doc):
        if len(hits) >= limit:
            break
        if entry[1] not in sections and _pattern(entry[0]).search(text):
            hits.append(entry)
            sections.add(entry[1])
    return hits


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "match":
        found = matches(" ".join(sys.argv[2:]), limit=10)
        for needle, section, rule in found:
            print(f"recurring-mistakes.md {section} ({needle!r}): {rule}")
        sys.exit(0 if found else 1)
    if len(sys.argv) == 2 and sys.argv[1] == "list":
        for needle, section, _ in index():
            print(f"{section:6} {needle}")
        sys.exit(0)
    sys.exit(__doc__)
