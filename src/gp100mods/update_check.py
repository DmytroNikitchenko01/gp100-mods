"""Ask GitHub once whether a newer release exists. Quiet by design: any problem just means "no news"."""
from __future__ import annotations

import json
import os
import re
import urllib.request
from pathlib import Path

def _repository() -> str:
    """Where this app came from: the packaged app is told by the workflow that built it (data/repository), so the same source works in a fork."""
    try:
        name = (Path(__file__).resolve().parent / "data" / "repository").read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        name = ""
    return name if re.fullmatch(r"[\w.-]+/[\w.-]+", name) else "JonSnow1337/gp100-mods"


REPOSITORY = _repository()
API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"   # skips drafts and pre-releases
RELEASES_URL = f"https://github.com/{REPOSITORY}/releases/latest"    # always redirects to the newest release


def _parse(tag: str):
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", tag.strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def newer_than(tag: str, current: str) -> bool:
    a, b = _parse(tag), _parse(current)
    return a is not None and b is not None and a > b


def latest_newer(current: str, timeout: float = 3.0) -> str | None:
    """The tag of a newer release (for example "v0.5.3"), or None if up to date, offline or anything goes wrong."""
    current = os.environ.get("GP100_FAKE_VERSION") or current    # for trying the button: GP100_FAKE_VERSION=0.5.1
    if os.environ.get("GP100_NO_UPDATE_CHECK"):
        return None
    try:
        req = urllib.request.Request(API, headers={"User-Agent": "gp100-mods", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            tag = str(json.load(r).get("tag_name", ""))
    except Exception:                                  # noqa: BLE001 - never bother the user
        return None
    return tag if newer_than(tag, current) else None
