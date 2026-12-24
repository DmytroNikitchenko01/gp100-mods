"""Effect builder: user-made effects as data (recipes). See notes/PLAN_fx_builder.md, "Format v1"."""
from .compile import (  # noqa: F401
    FORMAT_VERSION, MAX_BLOB, RecipeError, Said, block_by_name, blob_to_recipe, compile_recipe, cost_units, load_ogfx, memory_bytes, min_engine, table,
    parse_blob, plain_text, recipe_to_blob, shown, validate, why_not,
)


def recipes_dir():
    """The built-in recipes (Harm Trem, ...)."""
    from pathlib import Path
    return Path(__file__).resolve().parent.parent / "data" / "recipes"
