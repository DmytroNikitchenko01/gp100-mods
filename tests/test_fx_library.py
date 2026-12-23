"""The effect library on this computer (fxbuilder/library.py): examples, My effects, broken files, drafts."""
import json

from gp100mods import fxbuilder as fx
from gp100mods.fxbuilder import library
from gp100mods.fxbuilder.graph import Graph


def harm():
    return Graph.load(fx.recipes_dir() / "harm_trem.ogfx")


def test_examples_are_all_listed_and_load():
    ex = library.examples()
    assert len(ex) >= 12 and all(e.error is None for e in ex)
    assert "Harm Trem" in [e.name for e in ex]


def test_my_dir_is_created_and_starts_empty(tmp_path):
    folder = library.my_dir(tmp_path)
    assert folder.is_dir() and library.my_effects(folder) == []


def test_save_names_the_file_after_the_effect_and_never_overwrites_by_accident(tmp_path):
    folder = library.my_dir(tmp_path)
    g = harm()
    a = library.save(folder, g)
    b = library.save(folder, g)                                       # same name: a second file
    assert a.name == "Harm Trem.ogfx" and b.name == "Harm Trem 2.ogfx"
    again = library.save(folder, g, path=a)                           # an effect that came from this file replaces it
    assert again == a and len(library.my_effects(folder)) == 2


def test_a_name_with_path_characters_stays_inside_the_folder(tmp_path):
    folder = library.my_dir(tmp_path)
    g = harm()
    g.name = "../../x:y*"
    p = library.save(folder, g)
    assert p.parent == folder and "/" not in p.name and ":" not in p.name


def test_a_broken_file_is_listed_with_its_error_and_hides_nothing(tmp_path):
    folder = library.my_dir(tmp_path)
    library.save(folder, harm())
    (folder / "bad.ogfx").write_text("{not json")
    (folder / "empty.ogfx").write_text("")
    doc = json.loads((fx.recipes_dir() / "harm_trem.ogfx").read_text())
    doc["blocks"][0]["type"] = "nonsense"
    (folder / "wrong.ogfx").write_text(json.dumps(doc))
    entries = {e.path.name: e for e in library.my_effects(folder)}
    assert set(entries) == {"Harm Trem.ogfx", "bad.ogfx", "empty.ogfx", "wrong.ogfx"}
    assert entries["Harm Trem.ogfx"].error is None
    assert all(entries[n].error for n in ("bad.ogfx", "empty.ogfx", "wrong.ogfx"))


def test_rename_duplicate_delete(tmp_path):
    folder = library.my_dir(tmp_path)
    p = library.save(folder, harm())
    q = library.rename(p, "Wobble")
    assert q.name == "Wobble.ogfx" and not p.exists() and Graph.load(q).name == "Wobble"
    d = library.duplicate(folder, q)
    assert d != q and Graph.load(d).name == "Wobble copy"
    library.delete(q)
    assert [e.path for e in library.my_effects(folder)] == [d]
    library.delete(q)                                                 # deleting twice is harmless


def test_rename_onto_a_taken_name_makes_a_numbered_file(tmp_path):
    folder = library.my_dir(tmp_path)
    a = library.save(folder, harm())
    g = harm()
    g.name = "Other"
    b = library.save(folder, g)
    c = library.rename(b, "Harm Trem")
    assert c.name == "Harm Trem 2.ogfx" and a.exists()


def test_draft_round_trip_and_not_listed(tmp_path):
    folder = library.my_dir(tmp_path)
    g = Graph()
    g.add_node("vca")                                                  # unfinished: saved as a draft the editor can open
    library.draft_save(folder, g)
    assert library.my_effects(folder) == []
    e = library.draft_load(folder)
    assert e is not None and e.error is None and len(Graph.load(e.path).nodes) == 1
    library.draft_clear(folder)
    assert library.draft_load(folder) is None


def test_free_name_numbers_a_taken_name_and_fits_the_pedal(tmp_path):
    folder = library.my_dir(tmp_path)
    assert library.free_name(folder, "Harm Trem") == "Harm Trem"
    library.save(folder, harm())
    assert library.free_name(folder, "harm trem") == "harm trem 2"            # Windows file names ignore case
    g = harm()
    g.name = "Twelve chars"
    library.save(folder, g)
    assert library.free_name(folder, "Twelve chars") == "Twelve cha 2"
    g.name = "Twelve cha 2"
    library.save(folder, g)
    assert library.free_name(folder, "Twelve cha 2") == "Twelve cha 3"
