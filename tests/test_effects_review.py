"""docs/effects-review.md says of every effect whether it was gone through."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def tool():
    spec = importlib.util.spec_from_file_location("effects_ledger", ROOT / ".agent-kit/tools/effects_ledger.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_page_is_made_from_the_list():
    ledger = tool()
    lines = json.loads(ledger.DATA.read_text(encoding="utf-8"))
    assert ledger.PAGE.read_text(encoding="utf-8") == ledger.page(lines), "run .agent-kit/tools/effects_ledger.py --write"


def test_every_line_belongs_to_an_effect():
    ledger = tool()
    lines = json.loads(ledger.DATA.read_text(encoding="utf-8"))
    assert set(lines) == {key for _, _, key in ledger.effects()}
    assert all(state in ledger.STATES and done is not None for state, done, _ in lines.values())
