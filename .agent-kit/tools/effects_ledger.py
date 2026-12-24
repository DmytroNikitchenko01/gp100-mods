#!/usr/bin/env python3
"""effects_ledger.py [--write]: docs/effects-review.md from docs/effects-review.json and the effect catalogue.

The JSON holds one line per effect, key "family:index": [state, what was done, what is open]. States:
new (written anew), fixed (faults cured, same character), fine (checked, nothing to do), partly (checked, something open), todo (nobody looked).
Without --write it only lists what is todo or open. An effect of the catalogue without a line counts as todo."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA, PAGE = ROOT / "docs/effects-review.json", ROOT / "docs/effects-review.md"
CATALOGUE = ROOT / "src/gp100mods/data/opengp100_params.json"
STATES = {"new": "**written anew**", "fixed": "fixed", "fine": "checked, fine", "partly": "checked, something open", "todo": "**not looked at**"}


def effects():
    for family in json.loads(CATALOGUE.read_text(encoding="utf-8"))["families"]:
        for e in family["algorithms"]:
            if e["available"] and not e["user_slot"] and e["name"].strip() and e["name"] != "(empty)":
                yield family, e, f"{family['id']}:{e['index']}"


def page(ledger) -> str:
    count, parts, family_id = {}, [], None
    for family, e, key in effects():
        state, done, open_ = ledger.get(key, ["todo", "", ""])
        count[state] = count.get(state, 0) + 1
        if family["id"] != family_id:
            family_id = family["id"]
            parts.append(f"\n## {family['name']}\n\n| | Effect | State | What was done | Open |\n| --- | --- | --- | --- | --- |")
        parts.append(f"| {key} | {e['name']} | {STATES[state]} | {done} | {open_} |")
    total = ", ".join(f"{STATES[s].strip('*')}: {n}" for s, n in sorted(count.items(), key=lambda x: list(STATES).index(x[0])))
    return ("# Which effects have been gone through\n\nEvery effect against Valeton's firmware: what is rewritten, what is fixed, what is left. Made by "
            "`python3 .agent-kit/tools/effects_ledger.py --write` from [`effects-review.json`](effects-review.json): change that file, not this one. "
            "Numbers and measurements are in [compared-to-valeton.md](compared-to-valeton.md).\n\n" + total + ".\n" + "\n".join(parts) + "\n")


def main():
    ledger = json.loads(DATA.read_text(encoding="utf-8"))
    if "--write" in sys.argv:
        PAGE.write_text(page(ledger), encoding="utf-8")
        return
    for _, e, key in effects():
        state, _, open_ = ledger.get(key, ["todo", "", ""])
        if state == "todo" or open_:
            print(f"{key:5} {e['name']:24} {STATES[state].strip('*'):24} {open_}")


if __name__ == "__main__":
    main()
