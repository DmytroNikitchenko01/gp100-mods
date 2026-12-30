"""One preset as a file (.ogpreset), to keep and to share. JSON that a person can read: effects in signal order, every setting with its
name and its storage slot. The slot counts when it is read, so a setting that gets another name keeps its value."""
from __future__ import annotations

import json
import math
from pathlib import Path

from gp100mods.i18n import tr

from . import model

ENDING, FORMAT, VERSION = ".ogpreset", "opengp100-preset", 1
MAX_BYTES = 200_000
NAM, CAB_FAMILY = "NAM", 4


class PresetFileError(ValueError):
    pass


def own_sound(block, captures, cabs) -> dict | None:
    """The user's capture or cabinet this block plays: it stays on the pedal, the file only names it."""
    if block.effect is None:
        return None
    if block.effect.name == NAM:
        first = block.effect.params[0]
        slot = round(block.value(first) - first.min)
        return {"kind": "capture", "slot": slot + 1, "name": (captures or [])[slot] or ""} if 0 <= slot < len(captures or []) else None
    if block.family == CAB_FAMILY and block.effect.name.startswith("User ") and block.effect.name[5:].isdigit():
        slot = int(block.effect.name[5:])
        return {"kind": "cabinet", "slot": slot, "name": (cabs or {}).get(slot, "")}
    return None


def own_second(block, cabs) -> dict | None:
    """The user's cabinet that is the second one of a cabinet block."""
    slot = model.second_cabinet(block) - model.FACTORY_CABINETS
    return {"kind": "cabinet", "slot": slot, "name": (cabs or {}).get(slot, "")} if slot > 0 else None


def dump(patch: model.Patch, captures=None, cabs=None) -> str:
    if any(b.effect is None for b in patch.blocks):
        raise PresetFileError(tr("This preset has an effect that this app does not know. Update the app first."))
    effects = []
    for b in patch.blocks:
        e = {"effect": b.effect.name, "family": b.family, "id": b.algorithm_id, "on": b.enabled, "footswitch": b.footswitch,
             "settings": [{"slot": p.slot, "name": p.name, "value": round(b.value(p), 4)} for p in b.effect.params]}
        own = own_sound(b, captures, cabs)
        second = own_second(b, cabs)
        effects.append({**e, **({"midi_switch": b.midi_switch} if b.midi_switch else {}), **({"uses": own} if own else {}), **({"uses_second": second} if second else {})})
    out = {"format": FORMAT, "version": VERSION, "name": patch.name, "volume": patch.level, "tempo": patch.tempo, "effects": effects}
    at = {b.id: i for i, b in enumerate(patch.blocks)}
    links = [{"effect": at[x.block_id], "parameter": x.parameter, "heel": round(x.heel, 4), "toe": round(x.toe, 4)}
             for x in patch.links if x.block_id in at]
    if links:
        out["expression"] = links[0]
    if links[1:]:                                    # apart from the first: an older app reads that one and leaves these out
        out["expression_more"] = links[1:]
    if patch.pedal_volume != model.PEDAL_MOVES_VOLUME:
        out["pedal_volume"] = [round(v, 4) for v in patch.pedal_volume]
    if patch.volume_before:
        out["pedal_volume_before"] = True
    return json.dumps(out, ensure_ascii=False, indent=1) + "\n"


def _number(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError
    return max(low, min(high, value))


def load(text: str, cat: model.Catalog | None = None) -> tuple:
    """-> (Patch, the captures and cabinets it names). Files come from other people: everything is checked. Raises PresetFileError."""
    cat = cat or model.catalog()
    try:
        d = json.loads(text)
        if not isinstance(d, dict) or d.get("format") != FORMAT:
            raise ValueError
        if _number(d["version"], 0, 999) > VERSION:
            raise PresetFileError(tr("This file was made by a newer version of the app. Update the app first."))
        name = "".join(c for c in str(d["name"]) if " " <= c <= "~")[:11]
        patch = model.Patch(name, round(_number(d["tempo"], 40, 250)), round(_number(d["volume"], 0, 100)))
        uses = []
        if len(d["effects"]) > model.MAX_BLOCKS:
            raise ValueError
        for i, e in enumerate(d["effects"]):
            effect = cat.by_id(int(e["family"]), int(e["id"]))
            if effect is None:
                raise PresetFileError(tr("This app does not know the effect \u201c{name}\u201d. Update the app first.", name=str(e.get("effect"))[:40]))
            given = {int(s["slot"]): _number(s["value"], -1e6, 1e6) for s in e["settings"]}
            values = [0.0] * 15
            for p in effect.params:
                values[p.slot] = float(given.get(p.slot, p.default))
            block = model.Block(i, effect.family, effect.id, bool(e["on"]), values, effect, int(_number(e["footswitch"], 0, model.FS_TOE)),
                                int(_number(e.get("midi_switch", 0), 0, model.MIDI_SWITCHES)))
            for p in effect.params:
                view = block.view(p)
                values[p.slot] = max(float(view.min), min(float(view.max), values[p.slot]))
            patch.blocks.append(block)
            for own in (e.get("uses"), e.get("uses_second")):
                if own and own["kind"] in ("capture", "cabinet") and own["name"]:
                    uses.append({"kind": own["kind"], "slot": int(own["slot"]), "name": str(own["name"])[:40]})
        links = [d["expression"]] if d.get("expression") else []
        for x in (links + list(d.get("expression_more") or []))[:model.EXPRESSION_LINKS]:
            at = int(x["effect"])
            block = patch.blocks[at] if at >= 0 else None
            param = next(p for p in block.effect.params if p.index == int(x["parameter"]))
            view = block.view(param)
            if patch.link_number(at, param.index) is None:
                patch.links.append(model.Expression(at, param.index, float(_number(x["heel"], view.min, view.max)),
                                                    float(_number(x["toe"], view.min, view.max))))
        heel, toe = d.get("pedal_volume", model.PEDAL_MOVES_VOLUME)
        patch.pedal_volume = float(_number(heel, 0, 99)), float(_number(toe, 0, 99))
        patch.volume_before = d.get("pedal_volume_before") is True
        return patch, uses
    except PresetFileError:
        raise
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, StopIteration, RecursionError, OverflowError):
        raise PresetFileError(tr("This is not a preset file of this app, or it is damaged.")) from None


def read(path, cat: model.Catalog | None = None) -> tuple:
    """-> ([(Patch, uses, warnings)], problems) of an .ogpreset file or of Valeton's .prst, which can hold several."""
    path = Path(path)
    if path.suffix.lower() == ".prst":
        from gp100mods import presets
        found, problems = presets.read_prst(path)
        patches = [(model.parse_record(p.record, cat), [], p.warnings) for p in found]
        return [p for p in patches if all(b.effect for b in p[0].blocks)], problems
    try:
        if path.stat().st_size > MAX_BYTES:
            raise PresetFileError(tr("This is not a preset file of this app, or it is damaged."))
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise PresetFileError(tr("This is not a preset file of this app, or it is damaged.")) from None
    return [(*load(text, cat), [])], []


def missing(uses, captures, cabs) -> list:
    """Which of them the pedal does not have in that slot, under that name. `captures` None = not read yet, so nobody knows."""
    def there(u):
        if u["kind"] == "capture":
            return (captures or [])[u["slot"] - 1] if 0 < u["slot"] <= len(captures or []) else None
        return (cabs or {}).get(u["slot"])
    return [u for u in uses if there(u) != u["name"] and not (u["kind"] == "capture" and captures is None)]
