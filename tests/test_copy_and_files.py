"""Copying effects between presets, several at once, and one preset as a file."""
import json

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMenu  # noqa: E402

from gp100mods.editor import model, preset_file, protocol as P  # noqa: E402
from test_editor_gui import qapp, wait_for  # noqa: E402,F401
from test_editor_sync import page, settle  # noqa: E402,F401


def record(page):                                                                                   # noqa: F811
    return model.parse_record(bytes(page.fake.record), page.cat)


def names_in(patch):
    return [b.effect.name for b in patch.blocks]


def sound(block):
    return block.family, block.algorithm_id, block.enabled, block.values, block.footswitch


def click(page, i, keys=Qt.NoModifier):                                                             # noqa: F811
    QTest.mouseClick(page.chain.tiles[i], Qt.LeftButton, keys, QPoint(20, 60))


def key(page, k, keys=Qt.ControlModifier):                                                          # noqa: F811
    QTest.keyClick(page, k, keys)


def to_preset(page, qapp, position):                                                                # noqa: F811
    page._recall.emit(position)
    assert wait_for(lambda: page.position == position and page.patch is not None, qapp)


def dress(page, qapp):                                                                              # noqa: F811
    """Settings of its own for the first effect and the last, which also has the expression pedal and its toe switch."""
    page.knobs[0]._user_set(23)
    last = page.patch.blocks[2]
    page._expression_toggled(last, last.effect.params[1], True)
    assert wait_for(lambda: page.patch.expression is not None, qapp)
    page._set_footswitch(page.patch.blocks[2], model.FS_TOE)
    page._set_footswitch(page.patch.blocks[0], model.FS_PLUS)
    page._toggle(page.patch.blocks[2], False)
    assert wait_for(lambda: [b.footswitch for b in record(page).blocks] == [model.FS_PLUS, 0, model.FS_TOE] and not record(page).blocks[2].enabled
                    and record(page).blocks[0].values[0] == 23, qapp)
    settle(qapp, 200)


def test_ctrl_and_shift_choose_several(page, qapp):                                                 # noqa: F811
    ids = [b.id for b in page.patch.blocks]
    click(page, 2, Qt.ControlModifier)
    assert page.marks == {ids[0], ids[2]} and page.selected == 0 and [t.marked for t in page.chain.tiles] == [True, False, True]
    assert "2 selected" in page.chain_count.text()
    click(page, 2, Qt.ControlModifier)
    assert page.marks == {ids[0]}
    click(page, 1, Qt.ShiftModifier)
    assert page.marks == {ids[0], ids[1]}
    key(page, Qt.Key_Escape, Qt.NoModifier)
    assert not page.marks and "3 of 8 effects" in page.chain_count.text()
    key(page, Qt.Key_A)
    assert page.marks == set(ids)
    click(page, 1)                                         # a plain click is about one effect again
    assert not page.marks and page.selected == 1
    page.chain.tiles[1].setFocus()
    QTest.keyClick(page.chain.tiles[1], Qt.Key_Right, Qt.ShiftModifier)
    assert page.marks == {ids[1], ids[2]}
    QTest.keyClick(page.chain.tiles[1], Qt.Key_Left, Qt.ShiftModifier)
    assert page.marks == {ids[1]}


def test_effects_go_into_another_preset_with_everything(page, qapp):                                # noqa: F811
    dress(page, qapp)
    before = record(page)
    click(page, 2, Qt.ControlModifier)
    key(page, Qt.Key_C)
    assert "Copied 2 effects" in page.message.text()
    page._save.emit(page.position)
    settle(qapp, 600)
    to_preset(page, qapp, 1)
    assert not page.marks and page.clipboard
    stored = bytes(page.fake.stored[1])
    key(page, Qt.Key_V)
    assert wait_for(lambda: len(page.patch.blocks) == 3 and not page.pending_inserts, qapp)
    now = record(page)
    assert [sound(b) for b in now.blocks[1:]] == [sound(before.blocks[0]), sound(before.blocks[2])]
    assert now.expression.block_id == now.blocks[2].id and now.expression.parameter == before.expression.parameter
    assert page.marks == {b.id for b in now.blocks[1:]} and page.save_btn.isEnabled()
    assert page.fake.stored[1] == stored                   # nothing is stored without Save
    key(page, Qt.Key_Delete, Qt.NoModifier)                # wherever the keyboard is
    assert wait_for(lambda: len(page.patch.blocks) == 1, qapp)


def test_a_paste_that_does_not_fit_changes_nothing(page, qapp):                                     # noqa: F811
    key(page, Qt.Key_A)
    key(page, Qt.Key_C)
    page._unmark()
    before = record(page)
    page.fake.cpu_limit = 5                                # the third one is refused
    key(page, Qt.Key_V)
    assert wait_for(lambda: "processing power" in page.message.text() and not page.pending_inserts, qapp)
    assert record(page).blocks == before.blocks and len(page.patch.blocks) == 3


def test_a_second_expression_link_is_not_pasted(page, qapp):                                        # noqa: F811
    dress(page, qapp)
    page._copy(2)
    page._paste(0)
    assert wait_for(lambda: len(page.patch.blocks) == 4 and not page.pending_inserts, qapp)
    now = record(page)
    assert now.expression.block_id == now.blocks[3].id and now.blocks[1].footswitch == model.FS_NONE and now.blocks[3].footswitch == model.FS_TOE


def test_cut_and_undo_of_several(page, qapp):                                                       # noqa: F811
    dress(page, qapp)
    before = record(page)
    click(page, 2, Qt.ControlModifier)
    key(page, Qt.Key_X)
    assert wait_for(lambda: len(page.patch.blocks) == 1 and "Removed 2 effects" in page.message.text(), qapp)
    assert page.undo_btn.isEnabled() and len(page.clipboard) == 2
    key(page, Qt.Key_Z)
    assert wait_for(lambda: len(page.patch.blocks) == 3 and not page.pending_inserts, qapp)
    now = record(page)
    assert [sound(b) for b in now.blocks] == [sound(b) for b in before.blocks] and now.expression.block_id == now.blocks[2].id


def test_the_menu_of_an_effect_copies_and_pastes(page, qapp):                                       # noqa: F811
    def actions(i):
        menu = QMenu(page)
        page._fill_tile_menu(menu, i, QPoint())
        return {a.text().split("\t")[0]: a for a in menu.actions()}
    assert not actions(1)["Paste after"].isEnabled()
    actions(1)["Copy"].trigger()
    actions(2)["Paste after"].trigger()
    assert wait_for(lambda: len(page.patch.blocks) == 4 and not page.pending_inserts, qapp)
    assert names_in(record(page))[3] == names_in(record(page))[1]
    key(page, Qt.Key_A)
    assert "Remove 4 effects" in actions(0)


def test_ctrl_c_in_a_text_field_stays_there(page, qapp):                                            # noqa: F811
    page.activateWindow()
    page.name_edit.setFocus()
    page.name_edit.selectAll()
    if page.name_edit.hasFocus():
        QTest.keyClick(page.name_edit, Qt.Key_C, Qt.ControlModifier)
        assert not page.clipboard


# ---------------------------------------------------------------- files
def test_a_preset_goes_through_a_file(page, qapp, tmp_path, monkeypatch):                           # noqa: F811
    dress(page, qapp)
    before = record(page)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "one"), ""))
    page._save_to_file()
    file = tmp_path / "one.ogpreset"
    assert file.exists() and json.loads(file.read_text())["name"] == "ONE" and "one.ogpreset" in page.message.text()
    page._save.emit(page.position)
    settle(qapp, 600)
    to_preset(page, qapp, 1)
    stored = bytes(page.fake.stored[1])
    assert page.drop_file(file)
    assert wait_for(lambda: "plays now" in page.message.text(), qapp)
    now = record(page)
    assert [sound(b) for b in now.blocks] == [sound(b) for b in before.blocks]
    assert (now.name, now.level, now.tempo, now.expression.parameter) == ("ONE", before.level, before.tempo, before.expression.parameter)
    assert page.position == 1 and page.fake.stored[1] == stored and page.discard_btn.isEnabled()
    page._discard_and_recall(1)
    assert wait_for(lambda: page.patch.name == "TWO" and len(page.patch.blocks) == 1, qapp)


def test_a_file_that_needs_too_much_power_leaves_the_stored_preset(page, qapp, tmp_path):           # noqa: F811
    file = tmp_path / "big.ogpreset"
    file.write_text(preset_file.dump(record(page)))
    before = record(page)
    page.fake.cpu_limit = 2
    page._open_preset(path=str(file))
    assert wait_for(lambda: "processing power" in page.message.text(), qapp)
    assert record(page).blocks == before.blocks and not page.fake.modified


def test_unsaved_changes_are_asked_about(page, qapp, tmp_path, boxes):                              # noqa: F811
    file = tmp_path / "a.ogpreset"
    file.write_text(preset_file.dump(record(page)))
    page.knobs[0]._user_set(11)
    assert wait_for(lambda: page.fake.modified, qapp)
    calls = len(page.fake.calls)
    boxes.click = "Cancel"
    page._open_preset(path=str(file))
    settle(qapp)
    assert all(c[0] != P.NEW_PATCH for c in page.fake.calls[calls:]) and record(page).blocks[0].values[0] == 11


def test_files_from_other_people_are_checked():
    cat = model.catalog()
    effect = cat.effects(1)[0]
    block = model.Block(4, 1, effect.id, True, [0.0] * 15, effect)
    for p in effect.params:
        block.values[p.slot] = float(p.default)
    good = json.loads(preset_file.dump(model.Patch("N", 120, 50, [block])))
    slot = effect.params[0].slot
    good["effects"][0]["settings"][0]["value"] = 1e5
    patch, _ = preset_file.load(json.dumps(good))
    assert patch.blocks[0].values[slot] == effect.params[0].max
    for change in ({"format": "x"}, {"effects": [{}]}, {"effects": 3}, {"tempo": "NaN"}, {"tempo": float("nan")}, {"version": 2}, {"effects": good["effects"] * 33},
                   {"expression": {"effect": 7, "parameter": 0, "heel": 0, "toe": 1}}, {"effects": [{**good["effects"][0], "id": 123456}]},
                   {"effects": [{**good["effects"][0], "uses": 5}]}):
        with pytest.raises(preset_file.PresetFileError):
            preset_file.load(json.dumps({**good, **change}))
    for text in ("", "[]", "[" * 100000, "\0"):
        with pytest.raises(preset_file.PresetFileError):
            preset_file.load(text)
    assert preset_file.load(json.dumps({**good, "name": "Гитара\n too long a name"}))[0].name == " too long a"


def test_a_file_names_the_players_own_captures_and_cabinets():
    cat = model.catalog()
    nam = next(e for f in range(len(cat.families)) for e in cat.effects(f) if e.name == "NAM")
    cab = next(e for e in cat.effects(4) if e.name.startswith("User "))
    blocks = [model.Block(i, e.family, e.id, True, [0.0] * 15, e) for i, e in enumerate((nam, cab))]
    first = nam.params[0]
    blocks[0].values[first.slot] = first.min + 2
    captures, cabs = [None, None, "Plexi"] + [None] * 7, {int(cab.name[5:]): "My 4x12"}
    _, uses = preset_file.load(preset_file.dump(model.Patch("N", 120, 50, blocks), captures, cabs))
    assert [(u["kind"], u["slot"], u["name"]) for u in uses] == [("capture", 3, "Plexi"), ("cabinet", int(cab.name[5:]), "My 4x12")]
    assert not preset_file.missing(uses, captures, cabs) and len(preset_file.missing(uses, [None] * 10, {})) == 2
    assert [u["kind"] for u in preset_file.missing(uses, None, cabs)] == []


def test_a_preset_of_valetons_editor_plays_at_once(page, qapp, monkeypatch, tmp_path):                        # noqa: F811
    from test_presets import make_prst
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a: (a[3][-1], True))
    page.fake.protocol = page.protocol = 9
    page.max_blocks = 32
    page._open_preset(path=str(make_prst(tmp_path / "bank.prst", 3)))
    assert wait_for(lambda: "plays now" in page.message.text(), qapp)
    assert page.patch.name == "Test2" and page.patch.blocks and page.fake.modified
