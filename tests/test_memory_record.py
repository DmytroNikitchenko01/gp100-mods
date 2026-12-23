"""docs/memory.md has a row for the current firmware (a fourth number is for the app alone), and its map of the flash chip has no holes and no overlaps."""
import re
from pathlib import Path

import gp100mods

DOC = (Path(__file__).resolve().parents[1] / "docs/memory.md").read_text(encoding="utf-8")


def test_the_current_version_has_its_row():
    history = DOC.split("<!-- history -->")[1].split("<!-- /history -->")[0]
    versions = re.findall(r"^\| (\d+\.\d+\.\d+) \|", history, re.M)
    firmware = ".".join(gp100mods.__version__.split(".")[:3])
    assert versions[0] == firmware, "run .agent-kit/tools/memreport.py VERSION --write"
    assert f"## What fills them ({firmware})" in DOC


def test_the_flash_map_covers_the_chip():
    table = DOC.split("## The flash chip")[1].split("## The processor")[0]
    areas = [(int(a, 16), float(kb.replace(",", ""))) for a, kb in re.findall(r"^\| `0x([0-9A-F]+)` \| ([\d,.]+) \|", table, re.M)]
    assert areas[0][0] == 0
    for (start, kb), (end, _) in zip(areas, areas[1:] + [(0x800000, 0)]):
        assert abs((end - start) / 1024 - kb) <= 1, hex(start)
