"""A name that nobody imported is an error only when its line runs, for example on a page that no other test opens."""
import builtins
import dis
import importlib
import pkgutil
import sys
import types
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
import gp100mods  # noqa: E402

WINDOWS_ONLY = {"gp100mods.wasapi", "gp100mods.fast_windows"}      # they load Windows' own libraries as soon as they are imported
MODULES = [m.name for m in pkgutil.walk_packages(gp100mods.__path__, "gp100mods.")
           if not m.name.endswith("__main__") and (sys.platform == "win32" or m.name not in WINDOWS_ONLY)]


def codes(code):
    yield code
    for inner in code.co_consts:
        if isinstance(inner, types.CodeType):
            yield from codes(inner)


def test_every_name_is_there():
    missing, looked_at = [], 0
    for name in MODULES:
        try:
            module = importlib.import_module(name)
        except ImportError:                                   # for another system, or a library that is not installed
            continue
        path = Path(module.__file__ or "")
        if path.suffix != ".py":
            continue
        looked_at += 1
        whole = compile(path.read_text(encoding="utf-8"), str(path), "exec")
        given = {i.argval for i in dis.get_instructions(whole) if i.opname == "STORE_NAME"}      # also what only one system imports
        for code in codes(whole):
            missing += [f"{name}: {i.argval} in {code.co_name}" for i in dis.get_instructions(code)
                        if i.opname == "LOAD_GLOBAL" and i.argval not in given and not hasattr(module, i.argval)
                        and not hasattr(builtins, i.argval)]
    assert looked_at > 50 and not missing
