"""Undo and redo for everything in the Editor, the saved version against the edited one, favorites and tags."""
import random

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QMetaObject, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QMenu  # noqa: E402

from fake_og import make_record  # noqa: E402
from gp100mods.app.editor_worker import EditorWorker  # noqa: E402
from gp100mods.app.preset_marks import Nameless, PresetMarks, clean_tag  # noqa: E402
from gp100mods.editor import model, protocol as P  # noqa: E402
from gp100mods.editor.history import History, copy, key  # noqa: E402
from test_editor_gui import qapp, value, wait_for  # noqa: E402,F401
from test_editor_sync import Pedal, chain_of, open_page, page, settle  # noqa: E402,F401


def on_pedal(page):                                                                                 # noqa: F811
    return key(model.parse_record(bytes(page.fake.record), page.cat))


def still(page):                                                                                    # noqa: F811
    return page._quiet() and not page.steps and not page.step_timer.isActive()


def go(page, qapp, action):                                                                         # noqa: F811
    action()
    for _ in range(2):
        assert wait_for(lambda: still(page), qapp, 5000)
        QMetaObject.invokeMethod(page.worker, "sync", Qt.BlockingQueuedConnection)                  # the thread has done everything
        qapp.processEvents()
    assert wait_for(lambda: still(page), qapp, 5000)


def turn(page, v, knob=0):                                                                          # noqa: F811
    page.knobs[knob]._user_set(v)


# ---------------------------------------------------------------- undo and redo
def test_a_knob_movement_is_one_step(page, qapp):                                                   # noqa: F811
    first = on_pedal(page)
    for v in (10, 20, 30, 40):
        turn(page, v)
        settle(qapp, 30)
    go(page, qapp, lambda: None)
    assert len(page.history.undo) == 1 and value(page.fake, 0, 0) == 40
    go(page, qapp, page._undo)
    assert on_pedal(page) == first and not page.undo_btn.isEnabled()
    go(page, qapp, page._redo)
    assert value(page.fake, 0, 0) == 40 and page.knobs[0].value() == 40 and not page.redo_btn.isEnabled()


def test_two_knobs_are_two_steps_and_quick_presses_are_all_done(page, qapp):                        # noqa: F811
    first = on_pedal(page)
    turn(page, 11, 0)
    turn(page, 22, 1)
    page._undo()                                             # nothing was sent yet
    page._undo()
    assert wait_for(lambda: still(page), qapp)
    assert on_pedal(page) == first and len(page.history.redo) == 2


def test_only_the_difference_is_sent(page, qapp):                                                   # noqa: F811
    go(page, qapp, lambda: turn(page, 11))
    sent, real = [], page.fake.exchange

    def spy(address, cls, raw):
        if cls == P.WRITE:
            sent.append(address)
        return real(address, cls, raw)
    page.fake.exchange = spy
    go(page, qapp, page._undo)
    assert sent == [P.SET_PARAM]


@pytest.mark.parametrize("seed", range(6))
def test_random_edits_all_the_way_back_and_forward(page, qapp, seed):                               # noqa: F811
    rnd = random.Random(seed)
    if seed >= 3:                                            # a pedal with up to three expression links
        page.fake.protocol = page.protocol = 19
        page.worker.client._hello = None
    page.step_timer.setInterval(20)
    states = [on_pedal(page)]
    small = [(f, e.index) for f in (1, 2, 8) for e in page.cat.effects(f)[:4]]

    def edit():
        blocks = page.patch.blocks
        at = rnd.randrange(len(blocks))
        kind = rnd.choice(["knob", "switch", "move", "remove", "insert", "replace", "name", "volume", "foot", "link", "unlink"])
        if kind == "knob":
            page._select(at)
            knob = rnd.choice(list(page.knobs.values()))
            knob._user_set(rnd.uniform(knob.min, knob.max))
        elif kind == "switch":
            page.chain.tiles[at].switch.click()
        elif kind == "move":
            page._move_block(at, rnd.randrange(len(blocks)))
        elif kind == "remove" and len(blocks) > 1:
            page._remove_block(at)
        elif kind == "insert" and len(blocks) < 5:
            page._insert_block(at, *rnd.choice(small))
        elif kind == "replace":
            page._replace_effect(blocks[at], *rnd.choice(small))
        elif kind == "name":
            page.name_edit.setText(f"N{rnd.randrange(999)}")
            page._fields_changed("name")
        elif kind == "volume":
            page.level_spin.setValue(rnd.randrange(99))
        elif kind == "foot":
            page._set_footswitch(blocks[at], rnd.choice([model.FS_NONE, model.FS_MINUS, model.FS_PLUS]))
        elif kind == "link":
            page._expression_toggled(blocks[at], rnd.choice(blocks[at].effect.params), True)
        elif kind == "unlink":
            page._expression_toggled(blocks[at], blocks[at].effect.params[0], False)
    for _ in range(12):
        go(page, qapp, edit)
        if on_pedal(page) != states[-1]:
            states.append(on_pedal(page))
    assert len(page.history.undo) == len(states) - 1 > 3
    for want in reversed(states[:-1]):
        go(page, qapp, page._undo)
        assert on_pedal(page) == want == key(page.patch)
    for want in states[1:]:
        go(page, qapp, page._redo)
        assert on_pedal(page) == want == key(page.patch)


def test_a_footswitch_is_no_step_and_stays_as_the_foot_left_it(page, qapp):                         # noqa: F811
    go(page, qapp, lambda: turn(page, 11))
    page.fake.record[model.BLOCK_START + model.BLOCK_SIZE + 1] ^= 1                                 # the second effect, on the pedal
    page.last_edit = 0
    page._poll_state()
    assert wait_for(lambda: not page.patch.blocks[1].enabled, qapp)
    assert len(page.history.undo) == 1
    go(page, qapp, page._undo)
    assert value(page.fake, 0, 0) != 11 and not page.patch.blocks[1].enabled


def test_discard_can_be_undone(page, qapp):                                                         # noqa: F811
    go(page, qapp, lambda: turn(page, 11))
    go(page, qapp, lambda: page._discard_and_recall(0))
    assert value(page.fake, 0, 0) != 11
    go(page, qapp, page._undo)
    assert value(page.fake, 0, 0) == 11 and page.unsaved()


def test_undo_that_the_pedal_refuses_leaves_what_plays(page, qapp):                                 # noqa: F811
    go(page, qapp, lambda: page._remove_block(0))
    go(page, qapp, lambda: page._move_block(0, 1))
    go(page, qapp, page._undo)
    now = on_pedal(page)
    page.fake.refuse[P.INSERT_BLOCK] = 5
    go(page, qapp, page._undo)
    assert "power" in page.message.text() and on_pedal(page) == now == key(page.patch)
    page.fake.refuse.clear()
    go(page, qapp, page._undo)
    assert len(page.patch.blocks) == 3


def test_ctrl_z_in_the_volume_box_is_the_pages(page, qapp):                                         # noqa: F811
    page.activateWindow()
    before = page.level_spin.value()
    page.level_spin.setFocus()
    go(page, qapp, lambda: page.level_spin.setValue(before - 7))
    QTest.keyClick(page.level_spin, Qt.Key_Z, Qt.ControlModifier)
    assert wait_for(lambda: page.level_spin.value() == before and still(page), qapp)
    QTest.keyClick(page.level_spin, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    assert wait_for(lambda: page.level_spin.value() == before - 7, qapp)


def test_a_lost_cable_keeps_the_steps(page, qapp):                                                  # noqa: F811
    go(page, qapp, lambda: turn(page, 11))
    page.hide()
    settle(qapp, 100)
    page.show()
    assert wait_for(lambda: page.connected_ok and page.patch is not None and still(page), qapp, 5000)
    assert page.undo_btn.isEnabled()
    go(page, qapp, page._undo)
    assert value(page.fake, 0, 0) != 11


def test_the_preset_is_read_only_after_something_was_written(page):                                 # noqa: F811
    """Each reading is nine requests, during which the player waits. Another chain has other ids: there it is read once more."""
    worker, fake, applied = EditorWorker(connector=page.fake.connector), page.fake, []
    worker.connect_pedal()
    worker.patchApplied.connect(applied.append)
    first = model.parse_record(bytes(fake.record), page.cat)
    turned, shorter, switched = copy(first), copy(first), copy(first)
    turned.blocks[0].values[0] += 7
    del shorter.blocks[1]
    switched.blocks[0].enabled, switched.blocks[1].footswitch, switched.tempo = False, model.FS_PLUS, 99
    for patch, stored, readings in ((turned, False, 2), (first, True, 2), (switched, False, 2), (first, True, 2), (shorter, False, 3), (first, False, 3)):
        fake.calls.clear()
        worker.apply_patch(0, patch, stored)
        assert applied.pop() and key(model.parse_record(bytes(fake.record), page.cat)) == key(patch)
        whole = [raw for address, _, raw in fake.calls if address == P.READ_PATCH and raw[0] == 8]            # the last piece
        assert len(whole) == readings


def test_save_as_reads_one_name(page):                                                              # noqa: F811
    worker, names = EditorWorker(connector=page.fake.connector), []
    worker.connect_pedal()
    worker.slotNameLoaded.connect(lambda slot, name: names.append((slot, name)))
    page.fake.calls.clear()
    worker.save_as(0, 5, "COPY", "")
    assert names == [(5, "COPY")] and [raw for address, _, raw in page.fake.calls if address == P.READ_NAMES] == [bytes([5, 1])] * 2


def test_ids_that_come_back_do_not_mix_effects_up():
    def patch(*ids):
        return model.Patch("X", 120, 50, [model.Block(i, 1, 1, True, [float(i)] * 15) for i in ids], [model.Expression(ids[0], 0, 0, 1)])
    h = History()
    for p in (patch(3, 4), patch(4), patch(4, 3)):
        h.note(p)
    h.went(True, patch(4))
    h.went(True, patch(7, 4))                                # the effect that was 3 is 7 now
    assert h.redo[-1].blocks[0].id == 4 and {b.id for b in h.redo[0].blocks} == {4, 7}
    h.now.blocks[0].id = 4                                   # an id that another effect has in the other states
    h.returned(patch(9, 5))
    assert all(len({b.id for b in s.blocks}) == len(s.blocks) for s in h.redo)


# ---------------------------------------------------------------- the saved version against the edited one
def test_compare_goes_there_and_back(page, qapp):                                                   # noqa: F811
    saved = on_pedal(page)
    assert not page.compare_btn.isEnabled()
    go(page, qapp, lambda: turn(page, 11))
    go(page, qapp, lambda: page._remove_block(1))
    mine = on_pedal(page)
    for _ in range(2):
        go(page, qapp, page.compare_btn.click)
        assert on_pedal(page) == saved and page.compare_btn.isChecked() and page.unsaved() and "A:" in page.state_label.text()
        go(page, qapp, page.compare_btn.click)
        assert on_pedal(page) == mine and not page.compare_btn.isChecked() and page.unsaved()
    assert len(page.history.undo) == 2


def recalls(page):                                                                                  # noqa: F811
    return sum(1 for c in page.fake.calls if c[0] == P.RECALL)


def test_compare_does_not_load_the_preset_again(page, qapp):                                        # noqa: F811
    """Loading silences the pedal and starts every effect anew: a click. The differences alone do not."""
    before = recalls(page)
    go(page, qapp, lambda: turn(page, 11))
    for _ in range(4):
        go(page, qapp, page.compare_btn.click)
    assert recalls(page) == before
    go(page, qapp, page.save_btn.click)
    saved = on_pedal(page)
    go(page, qapp, lambda: turn(page, 77))
    go(page, qapp, page.compare_btn.click)
    assert on_pedal(page) == saved == key(model.parse_record(bytes(page.fake.stored[0]), page.cat)) and recalls(page) == before


def test_compare_loads_what_the_page_has_never_seen_saved(qapp):                                    # noqa: F811
    cat = model.catalog()
    pedal = Pedal([make_record("ONE", chain_of(cat, (1, "EHX Big Muff '74")))] + [bytes(model.RECORD_BYTES)] * 98)
    P.Client(pedal).set_param(0, 0, 33)                      # changed before the app was opened
    p = open_page(qapp, pedal)
    try:
        stored = key(model.parse_record(bytes(pedal.stored[0]), p.cat))
        for _ in range(2):                                   # the second time it is known
            go(p, qapp, p.compare_btn.click)
            assert on_pedal(p) == stored and sum(1 for c in pedal.calls if c[0] == P.RECALL) == 1
            go(p, qapp, p.compare_btn.click)
            assert value(pedal, 0, 0) == 33
    finally:
        p.shutdown()
        p.close()


@pytest.mark.parametrize("width", (800, 1500))
def test_the_button_stays_under_the_mouse(page, qapp, width):                                       # noqa: F811
    page.resize(width, 640)
    go(page, qapp, lambda: turn(page, 11))
    seen = set()
    for _ in range(4):
        go(page, qapp, page.compare_btn.click)
        seen.add((page.compare_btn.mapTo(page, page.compare_btn.rect().topLeft()).toTuple(), page.compare_btn.size().toTuple(),
                  page.panel.mapTo(page, page.panel.rect().topLeft()).toTuple(), page.message.isVisible()))
    assert len(seen) == 1, seen


def test_save_while_the_saved_version_plays_saves_the_changes(page, qapp):                          # noqa: F811
    go(page, qapp, lambda: turn(page, 11))
    mine = on_pedal(page)
    go(page, qapp, page.compare_btn.click)
    done = []
    page.save_and(lambda: done.append(1))
    assert wait_for(lambda: done, qapp, 5000)
    assert key(model.parse_record(bytes(page.fake.stored[0]), page.cat)) == mine and not page.unsaved()


def test_the_save_button_leads_back_while_the_saved_version_plays(page, qapp):                      # noqa: F811
    stored = bytes(page.fake.stored[0])
    go(page, qapp, lambda: turn(page, 11))
    mine, text = on_pedal(page), page.save_btn.text()
    go(page, qapp, page.compare_btn.click)
    assert page.save_btn.text() != text and page.save_btn.isEnabled() and page.save_as_btn.isHidden()

    def twice():
        page.save_btn.click()
        page.save_btn.click()
    go(page, qapp, twice)
    assert on_pedal(page) == mine and not page.comparing and bytes(page.fake.stored[0]) == stored and page.unsaved()
    assert page.save_btn.text() == text and not page.save_as_btn.isHidden()
    page.save_btn.click()
    assert wait_for(lambda: not page.unsaved(), qapp, 5000)
    assert key(model.parse_record(bytes(page.fake.stored[0]), page.cat)) == mine


def test_the_saved_version_can_be_kept(page, qapp):                                                 # noqa: F811
    saved = on_pedal(page)
    go(page, qapp, lambda: turn(page, 11))
    mine, text = on_pedal(page), page.discard_btn.text()
    go(page, qapp, page.compare_btn.click)
    assert page.discard_btn.text() != text
    go(page, qapp, page.discard_btn.click)
    assert on_pedal(page) == saved and not page.comparing and not page.unsaved() and page.discard_btn.text() == text
    go(page, qapp, page._undo)
    assert on_pedal(page) == mine and page.unsaved()


def test_an_edit_of_the_saved_version_does_not_lose_the_other(page, qapp):                          # noqa: F811
    go(page, qapp, lambda: turn(page, 11))
    go(page, qapp, page.compare_btn.click)
    go(page, qapp, lambda: turn(page, 77, 1))
    assert not page.comparing and value(page.fake, 0, 0) != 11 and "Ctrl+Z" in page.message.text()
    go(page, qapp, page._undo)
    assert value(page.fake, 0, 0) == 11 and value(page.fake, 0, 1) != 77


def test_leaving_the_page_gives_the_changes_back(page, qapp):                                       # noqa: F811
    go(page, qapp, lambda: turn(page, 11))
    go(page, qapp, page.compare_btn.click)
    page.hide()
    assert wait_for(lambda: value(page.fake, 0, 0) == 11 and not page.connected_ok, qapp)


def test_a_preset_begun_in_an_empty_slot_can_be_compared(qapp):                                     # noqa: F811
    cat = model.catalog()
    pedal = Pedal([make_record("ONE", chain_of(cat, (1, "EHX Big Muff '74")))] + [bytes(model.RECORD_BYTES)] * 98)
    p = open_page(qapp, pedal)
    try:
        p._recall.emit(3)
        assert wait_for(lambda: p.position == 3, qapp)
        go(p, qapp, p._start_empty)
        go(p, qapp, lambda: p._insert_block(0, 1, 0))
        mine = on_pedal(p)
        go(p, qapp, p.compare_btn.click)
        assert p.comparing
        go(p, qapp, p.compare_btn.click)
        assert on_pedal(p) == mine and not p.comparing
    finally:
        p.shutdown()
        p.close()


# ---------------------------------------------------------------- favorites and tags
def shown(page):                                                                                    # noqa: F811
    return [i for i in range(page.preset_list.count()) if not page.preset_list.isRowHidden(i)]


def test_favorites_and_tags_filter_the_list(page, qapp, monkeypatch):                               # noqa: F811
    from PySide6.QtWidgets import QInputDialog
    menu = QMenu()
    page._fill_preset_menu(menu, page.preset_list.item(1))
    next(a for a in menu.actions() if a.text() == "Favorite").trigger()
    assert "★" in page.preset_list.item(1).text()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("#Big  Rock,", True))
    page._new_tag([(0, "ONE")])
    page._show_only("★")
    assert shown(page) == [1] and page.only_btn.isChecked()
    page._show_only("big rock")
    assert shown(page) == [0]
    page._show_only(None)
    page.preset_search.setText("#big")
    assert shown(page) == [0] and page.preset_list.item(0).toolTip() == "#big rock"
    page.preset_search.clear()
    page._show_only("big rock")
    page._mark_presets([(0, "ONE")], page.labels.set_tag, "big rock", False)                     # the last one with it
    assert page.only is None and len(shown(page)) == 99
    menu = QMenu()
    page._fill_preset_menu(menu, page.preset_list.item(5))
    assert not next(a for a in menu.actions() if a.text() == "Favorite").isEnabled()                # an empty slot


def test_marks_follow_their_preset(page):                                                           # noqa: F811
    m = PresetMarks()
    m.set_star(0, "ONE", True)
    m.set_tag(1, "TWO", "clean", True)
    m.follow(["TWO", "ONE", ""])                             # reordered on the pedal
    assert m.star(1) and m.tags(0) == ["clean"]
    m.follow(["TWO", "NEW", ""])                             # another name in the same slot
    m.copied(0, 2, "COPY")
    assert m.star(1) and m.tags(2) == ["clean"]
    m.renamed(1, "")                                         # deleted
    m.follow(["", "", "COPY"])
    again = PresetMarks()                                    # as after a restart
    assert not again.star(1) and again.tags(2) == ["clean"] and again.all_tags() == ["clean"] and not again.tags(0)
    assert clean_tag("  #Lead, ") == "lead" and clean_tag(" , ") == ""


# ---------------------------------------------------------------- presets the pedal calls "Empty" that are not
def test_a_preset_without_a_name_is_not_shown_as_empty(page, qapp):                                 # noqa: F811
    from gp100mods.app.theme import C
    fake, item = page.fake, lambda: page.preset_list.item(1)
    amp = page.cat.effects(2)[0].id
    fake.stored[1] = make_record("Empty", [(2, amp, True, {0: 50})])
    fake.stored[2] = make_record("Empty", [])
    page._refresh_current()
    assert wait_for(lambda: page.names[1] == "Empty", qapp)
    assert item().text().endswith("Empty")                                    # nobody has looked into it yet
    for slot in (1, 2, 0):
        fake.footswitch(slot)
        page._refresh_current()
        assert wait_for(lambda: page.position == slot, qapp)
        settle(qapp, 30)
    assert item().text().endswith("(no name)") and item().foreground().color().name() == QColor(C["text"]).name()
    assert page.preset_list.item(2).text().endswith("Empty")
    page.hide_empty.setChecked(True)
    assert not page.preset_list.isRowHidden(1) and page.preset_list.isRowHidden(2)
    page.hide_empty.setChecked(False)
    assert 1 in Nameless()                                                    # also after the app was closed
    menu = QMenu()
    page._fill_preset_menu(menu, item())
    assert next(a for a in menu.actions() if a.text().startswith("Delete")).isEnabled()
    page._on_names(["WAH", "", "Empty"] + [""] * 96)
    assert 1 not in Nameless() and item().text().endswith("Empty")
