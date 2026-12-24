"""The effect library on this computer: the built-in examples (read-only) and "My effects" (one .ogfx per effect in the app data folder).
A broken file is listed with its error and never hides the others."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from . import recipes_dir
from .compile import NAME_MAX, effect_name, plain_text, short_name, why_not
from .graph import Graph

DRAFT = ".draft.ogfx"                                  # the effect that was open and unsaved when the person switched away


@dataclass
class Entry:
    name: str
    path: Path
    error: str | None = None


def my_dir(base=None) -> Path:
    if base is None:
        from gp100mods.valeton import user_data_dir
        base = user_data_dir()
    folder = Path(base) / "effects"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _entry(path: Path) -> Entry:
    try:
        g = Graph.load(path)                            # a file that does not load is "broken"
        return Entry(g.name or path.stem, path)
    except Exception as e:                              # noqa: BLE001 - any failure is shown, never raised
        return Entry(path.stem, path, why_not(e))


def examples() -> list:
    return [_entry(p) for p in sorted(recipes_dir().glob("*.ogfx"))]


def my_effects(folder) -> list:
    return [_entry(p) for p in sorted(Path(folder).glob("*.ogfx"), key=lambda p: p.name.lower()) if not p.name.startswith(".")]


def file_stem(name: str) -> str:
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", name).strip(" .")
    return stem[:60] or "My FX"


def unique_path(folder, name: str) -> Path:
    folder = Path(folder)
    stem = file_stem(name)
    path, n = folder / f"{stem}.ogfx", 2
    while path.exists():
        path = folder / f"{stem} {n}.ogfx"
        n += 1
    return path


def free_name(folder, name: str) -> str:
    """The name itself, or with a number when My effects already has it ("Crusher" -> "Crusher 2"). At most 12 letters."""
    taken = {n.lower() for e in my_effects(folder) for n in (e.name, e.path.stem)}
    name = effect_name(name)
    base, n = re.sub(r" \d+$", "", name), 2
    while name.lower() in taken or file_stem(name).lower() in taken:
        name = base[:12 - len(f" {n}")].rstrip() + f" {n}"
        n += 1
    return name


def save(folder, graph: Graph, path=None) -> Path:
    """Writes the effect to `path` (replacing it) or to a new file named after it. Returns the file."""
    target = Path(path) if path else unique_path(folder, graph.name)
    graph.save(target)
    return target


def duplicate(folder, path) -> Path:
    g = Graph.load(path)
    g.name = (g.name[:7].rstrip() + " copy")[:NAME_MAX]
    g.short = short_name(g.name)
    return save(folder, g)


def rename(path, new_name: str) -> Path:
    """Renames the effect and its file (a name that is taken gets a number)."""
    g = Graph.load(path)
    g.name = effect_name(new_name) if plain_text(new_name) else g.name
    g.short = short_name(g.name)
    path = Path(path)
    target = path if file_stem(g.name) == path.stem else unique_path(path.parent, g.name)
    g.save(target)
    if target != path:
        path.unlink()
    return target


def delete(path):
    Path(path).unlink(missing_ok=True)


def draft_save(folder, graph: Graph):
    graph.save(Path(folder) / DRAFT)


def draft_keep(folder):
    """Another effect needs the one place for unsaved work: what lies there becomes a file of My effects, under its own name."""
    path = Path(folder) / DRAFT
    if path.exists():
        path.rename(unique_path(folder, _entry(path).name.lstrip(".")))


def draft_load(folder):
    path = Path(folder) / DRAFT
    return _entry(path) if path.exists() else None


def draft_clear(folder):
    (Path(folder) / DRAFT).unlink(missing_ok=True)
