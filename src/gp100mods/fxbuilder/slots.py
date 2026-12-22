"""Save and restore the pedal's user effect slots as recipes (a JSON file), next to the flash backup.

The flash-image backup (tools/user_data_v1.py) does not include these slots, like it does not include NAM captures; this keeps its format
unchanged. A backup made before slots existed has no "fx_slots" key and restores nothing.
"""
from __future__ import annotations

import json

from .compile import RecipeError, compile_recipe

FORMAT = "gp100-fx-slots-1"


def backup(client) -> dict:
    """Read every slot of a connected pedal. Slots that are empty or that the pedal refuses (newer firmware, damaged) are not saved."""
    recipes = client.fx_recipes()
    return {"format": FORMAT, "fx_slots": {str(i): r for i, r in recipes.items() if r and "controls" in r}}


def dumps(data: dict) -> str:
    return json.dumps(data, indent=1)


def loads(text: str) -> dict:
    data = json.loads(text)
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("fx_slots", {}), dict):
        raise ValueError("not an effect slot backup")
    return data


def restore(client, data: dict, progress=None) -> list:
    """Write the saved recipes back (slot numbers kept, so presets that use them still do). Returns the slots written.
    A slot whose recipe does not compile is skipped with its reason in the second list."""
    written, skipped = [], []
    for key, rec in sorted(data.get("fx_slots", {}).items(), key=lambda kv: int(kv[0])):
        slot = int(key)
        try:
            if not 0 <= slot < 16:
                raise RecipeError("slot out of range")
            blob = compile_recipe(rec)
        except (RecipeError, ValueError, KeyError, TypeError) as e:
            skipped.append((slot, str(e)))
            continue
        client.fx_slot_write(slot, blob)
        written.append(slot)
        if progress:
            progress(len(written), len(data["fx_slots"]))
    return written, skipped
