"""Several presets at once: delete, copy, save to files, marks. And the short list of effects: only those of the same group."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from gp100mods.app import editor_page  # noqa: E402
from gp100mods.editor import model, preset_file  # noqa: E402
from test_editor_gui import make_record, page, preset_menu, qapp, wait_for  # noqa: E402,F401


@pytest.fixture
def four(page, qapp):                                                                               # noqa: F811
    for slot, name in ((2, "LEAD"), (3, "SOLO"), (5, "CLEAN")):
        page.fake.stored[slot] = make_record(name, [(2, page.cat.effects(2)[slot].id, True, {0: 50})])
    page._refresh_current()
    assert wait_for(lambda: page.names[5] == "CLEAN", qapp)
    page.choose = lambda *rows: [page.preset_list.item(r).setSelected(r in rows) for r in range(page.preset_list.count())]
    page.kept = lambda: [bytes(r) for r in page.fake.stored]
    return page


def saved(page, slot):                                                                              # noqa: F811
    return model.parse_record(bytes(page.fake.stored[slot]), page.cat)


def test_several_are_deleted_and_nothing_else(four, qapp, boxes):                                   # noqa: F811
    before = four.kept()
    four.choose(2, 5)
    preset_menu(four, 2, "Delete 2")                         # nobody clicks Delete
    wait_for(lambda: False, qapp, 150)
    assert "03 LEAD, 06 CLEAN" in boxes.texts[-1] and four.kept() == before
    boxes.click = "Delete"
    preset_menu(four, 2, "Delete 2")
    assert wait_for(lambda: four.message.text() == "Deleted 2 presets.", qapp)
    assert not saved(four, 2).blocks and not saved(four, 5).blocks and four.names[2] == four.names[5] == "Empty"
    assert [r for i, r in enumerate(four.kept()) if i not in (2, 5)] == [r for i, r in enumerate(before) if i not in (2, 5)]
    assert four.fake.position == four.position == 0 and four.patch.name == "WAH"


def test_deleting_ends_at_a_preset_that_is_another_one_by_now(four, qapp, boxes):                   # noqa: F811
    four.choose(2, 3, 5)
    four.fake.stored[3] = make_record("NEW", [])
    boxes.click = "Delete"
    preset_menu(four, 3, "Delete 3")
    assert wait_for(lambda: "Deleted 1 preset." in four.message.text(), qapp)
    assert "2 were left" in four.message.text() and saved(four, 3).name == "NEW" and saved(four, 5).name == "CLEAN"
    assert four.fake.position == 0


def test_the_delete_key_in_the_list(four, qapp, boxes):                                             # noqa: F811
    boxes.click = "Delete"
    four.choose(2, 3)
    four.preset_list.setFocus()
    QTest.keyClick(four.preset_list, Qt.Key_Delete)
    assert wait_for(lambda: four.message.text() == "Deleted 2 presets.", qapp)
    assert saved(four, 5).name == "CLEAN" and four.patch.blocks                                     # not an effect either


def test_copies_go_only_to_slots_that_are_really_empty(four, qapp, boxes):                          # noqa: F811
    four.fake.stored[6] = make_record(model.EMPTY_NAME, [(2, four.cat.effects(2)[0].id, True, {0: 50})])      # called Empty, and it is not
    for slot in (7, 8):
        four.fake.stored[slot] = make_record(model.EMPTY_NAME, [])
    four._refresh_current()
    wait_for(lambda: False, qapp, 100)
    before = four.kept()
    four.choose(3, 5)
    preset_menu(four, 3, "Copy 2")
    assert wait_for(lambda: "Copied 2" in four.message.text(), qapp)
    new = [i for i, (a, b) in enumerate(zip(before, four.kept())) if a != b]
    assert len(new) == 2 and 6 not in new and [saved(four, i).name for i in new] == ["SOLO", "CLEAN"]
    assert [saved(four, i).blocks[0].effect for i in new] == [saved(four, i).blocks[0].effect for i in (3, 5)]
    assert four.fake.position == 0 and four.patch.name == "WAH"


def test_several_go_to_files_and_never_over_another(four, qapp, boxes, tmp_path, monkeypatch):      # noqa: F811
    tmp_path = tmp_path / "presets"
    monkeypatch.setattr(editor_page.QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    tmp_path.mkdir()
    (tmp_path / f"03 LEAD{preset_file.ENDING}").write_text("mine")
    before = four.kept()
    four.choose(2, 5)
    preset_menu(four, 5, "Save 2")
    assert wait_for(lambda: "Saved 2" in four.message.text(), qapp)
    names = sorted(p.name.removesuffix(preset_file.ENDING) for p in tmp_path.iterdir())
    assert names == ["03 LEAD", "03 LEAD (2)", "06 CLEAN"] and (tmp_path / f"03 LEAD{preset_file.ENDING}").read_text() == "mine"
    assert four.kept() == before and four.fake.position == 0


def test_a_star_for_all_of_them(four):
    four.choose(2, 3)
    preset_menu(four, 2, "Favorite")
    assert four.labels.star(2) and four.labels.star(3) and not four.labels.star(5)
    preset_menu(four, 2, "Favorite")
    assert not four.labels.star(3)
    preset_menu(four, 5, "Favorite")                         # not one of the chosen
    assert four.labels.star(5) and not four.labels.star(2)


def test_the_short_list_has_the_effects_of_the_same_group(four, qapp):
    cat, box = four.cat, four.effect_combo
    bend = next(e for e in cat.effects(0) if e.name == "Pitch Bend")
    four._replace_effect(four.patch.blocks[0], bend.family, bend.index)
    assert wait_for(lambda: four.patch.blocks[0].effect == bend, qapp)
    pitch = next(members for title, members in cat.shelves() if title == "Pitch")
    listed = [box.itemText(i) for i in range(box.count())]
    assert box.currentText() == "Pitch Bend" and sorted(listed) == sorted(cat.label(e) for e in pitch if not cat.missing(e))
    assert "PITCH" == four.effect_title.text()
    other = next(e for e in pitch if e != bend)
    box.activated.emit(listed.index(cat.label(other)))
    assert wait_for(lambda: four.patch.blocks[0].effect == other, qapp)
