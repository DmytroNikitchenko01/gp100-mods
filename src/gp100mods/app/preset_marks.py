"""The player's own marks on the pedal's presets: favorites and tags. They are kept in the app, by slot and name, and follow a preset that
was moved on the pedal."""
from __future__ import annotations

import json

from gp100mods.editor.model import EMPTY_NAME, is_empty_name, moved_position

from .widgets import app_settings

KEY = "editor/preset_marks"
NAMELESS = "editor/nameless"
TAG_LENGTH = 20


def clean_tag(text: str) -> str:
    return " ".join(text.replace("#", " ").replace(",", " ").split())[:TAG_LENGTH].strip().lower()


class PresetMarks:
    def __init__(self):
        self.slots = {}                                     # slot -> {"name", "star", "tags"}
        try:
            for slot, m in json.loads(app_settings().value(KEY, "{}", str)).items():
                self.slots[int(slot)] = {"name": str(m["name"]), "star": bool(m["star"]), "tags": sorted({str(t) for t in m["tags"]})}
        except (ValueError, KeyError, TypeError, AttributeError):
            self.slots = {}                                  # damaged: start again

    def _store(self):
        self.slots = {s: m for s, m in self.slots.items() if m["star"] or m["tags"]}
        app_settings().setValue(KEY, json.dumps(self.slots, ensure_ascii=False))

    def star(self, slot) -> bool:
        return self.slots.get(slot, {}).get("star", False)

    def tags(self, slot) -> list:
        return self.slots.get(slot, {}).get("tags", [])

    def all_tags(self) -> list:
        return sorted({t for m in self.slots.values() for t in m["tags"]})

    def _of(self, slot, name):
        return self.slots.setdefault(slot, {"name": name, "star": False, "tags": []})

    def set_star(self, slot, name, on):
        self._of(slot, name)["star"] = on
        self._store()

    def set_tag(self, slot, name, tag, on):
        m = self._of(slot, name)
        m["tags"] = sorted({*m["tags"], tag} if on else {*m["tags"]} - {tag})
        self._store()

    def renamed(self, slot, name):
        """What is stored in this slot has this name now ("" = nothing is)."""
        if slot in self.slots and self.slots[slot]["name"] != name:
            if is_empty_name(name):
                del self.slots[slot]
            else:
                self.slots[slot]["name"] = name
            self._store()

    def moved(self, source, target):
        self.slots = {moved_position(s, source, target): m for s, m in self.slots.items()}
        self._store()

    def copied(self, source, slot, name):
        """A copy was saved into another slot, over what was there: it has the same tags, but is not a favorite yet."""
        tags = list(self.tags(source))
        self.slots.pop(slot, None)
        if tags:
            self._of(slot, name)["tags"] = tags
        self._store()

    def follow(self, names):
        """The names on the pedal were read. A mark whose name is now in exactly one other slot goes there; if its slot is empty now, the
        preset is gone; otherwise it got another name."""
        lost = {s: m for s, m in self.slots.items() if s >= len(names) or names[s] != m["name"]}
        if not lost:
            return
        kept = {s: m for s, m in self.slots.items() if s not in lost}
        for slot, m in list(lost.items()):
            there = [i for i, n in enumerate(names) if n == m["name"] and i not in kept]
            if m["name"] and len(there) == 1:
                kept[there[0]] = lost.pop(slot)
        for slot, m in lost.items():
            if slot < len(names) and not is_empty_name(names[slot]) and slot not in kept:
                kept[slot] = {**m, "name": names[slot]}
        self.slots = kept
        self._store()


class Nameless:
    """Slots that are called "Empty" and hold effects all the same. The pedal gives every new preset that name and tells effects only of the
    preset that plays, so the app remembers what it has seen there."""

    def __init__(self):
        try:
            self.slots = {int(s) for s in json.loads(app_settings().value(NAMELESS, "[]", str))}
        except (ValueError, TypeError):
            self.slots = set()

    def __contains__(self, slot):
        return slot in self.slots

    def note(self, slot, used: bool):
        if used != (slot in self.slots):
            (self.slots.add if used else self.slots.discard)(slot)
            app_settings().setValue(NAMELESS, json.dumps(sorted(self.slots)))

    def moved(self, source, target):
        self.slots = {moved_position(s, source, target) for s in self.slots}
        app_settings().setValue(NAMELESS, json.dumps(sorted(self.slots)))

    def follow(self, names):
        """A slot that has a name now, or nothing stored, needs no note."""
        for slot in list(self.slots):
            if slot >= len(names) or names[slot] != EMPTY_NAME:
                self.note(slot, False)
