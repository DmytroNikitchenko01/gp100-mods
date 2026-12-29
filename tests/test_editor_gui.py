"""The Editor tab against a fake pedal (offscreen Qt)."""
import struct
import sys
import time

import pytest
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from conftest import themed_app
from fake_og import FakeOg, make_record
from gp100mods.app import editor_page
from gp100mods.app.editor_page import EditorPage
from gp100mods.editor import model


@pytest.fixture(scope="module")
def qapp():
    return themed_app()


def wait_for(cond, qapp, ms=4000):
    end = time.time() + ms / 1000
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def page(qapp):
    fake = FakeOg()
    p = EditorPage(connector=fake.connector)
    p.fake = fake
    p.show()
    assert wait_for(lambda: p.patch is not None and p.names, qapp)
    yield p
    p.shutdown()
    p.close()


def value(fake, block_id, slot):
    return struct.unpack_from("<f", fake.record, model.BLOCK_START + model.BLOCK_SIZE * block_id + 8 + 4 * slot)[0]


def test_shows_preset_chain_and_firmware_names(page):
    assert page.patch.name == "WAH" and [b.effect.name for b in page.patch.blocks][0] == "EHX Big Muff '74"
    assert page.name_edit.text() == "WAH" and page.slot_badge.text() == "P01" and not page.title.isVisible()
    assert list(page.knobs) == [0, 1, 2] and [k.name for k in page.knobs.values()] == ["Sustain", "Tone", "Volume"]
    assert page.names[0] == "WAH" and page.preset_list.count() == 99
    assert not page.save_btn.isEnabled()


def test_knob_change_reaches_pedal_once_merged(page, qapp):
    n = len(page.fake.calls)
    for v in (60, 61, 62, 63, 64):                      # a fast drag: only the newest value has to arrive
        page.knobs[0]._user_set(v)
    assert wait_for(lambda: value(page.fake, 0, 0) == 64.0, qapp)
    sent = [c for c in page.fake.calls[n:] if c[0] == 0x4F470020]
    assert 1 <= len(sent) <= 5
    assert page.modified and page.save_btn.isEnabled()


def test_typed_value_and_clamp(page, qapp):
    k = page.knobs[1]
    k.start_typing(); k._edit.setText("77"); k._edit.editingFinished.emit()
    assert wait_for(lambda: value(page.fake, 0, 1) == 77.0, qapp)
    k._user_set(500)                                     # the knob itself never goes outside the range
    assert k.value() == 99.0


def test_switch_and_effect_change(page, qapp):
    page.chain.tiles[0].switch.click()
    assert wait_for(lambda: page.fake.record[model.BLOCK_START + 1] & 1 == 0, qapp)
    other = next(i for i in range(page.effect_combo.count()) if page.effect_combo.itemText(i) == "Arbiter Fuzz Face") \
        if any(page.effect_combo.itemText(i) == "Arbiter Fuzz Face" for i in range(page.effect_combo.count())) else 0
    page.effect_combo.setCurrentIndex(other); page.effect_combo.activated.emit(other)
    assert wait_for(lambda: page.patch.blocks[0].effect.index == page.effect_combo.itemData(other) % 1000, qapp)


def test_save_and_discard(page, qapp, boxes):
    boxes.click = "Discard"                                 # it asks first
    page.knobs[0]._user_set(10)
    assert wait_for(lambda: page.fake.modified, qapp)
    page.discard_btn.click()
    assert wait_for(lambda: not page.modified and value(page.fake, 0, 0) == 99.0, qapp)
    assert page.knobs[0].value() == 99.0
    page.knobs[0]._user_set(12)
    assert wait_for(lambda: page.fake.modified, qapp)
    page.save_btn.click()
    assert wait_for(lambda: not page.modified and struct.unpack_from("<f", page.fake.stored[0], model.BLOCK_START + 8)[0] == 12.0, qapp)


def test_switching_presets_asks_first(page, qapp, monkeypatch):
    page.fake.stored[1] = make_record("Other", [(1, page.fake.cat.effects(1)[0].id, True, {})])
    page.knobs[0]._user_set(5)
    assert wait_for(lambda: page.modified, qapp)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Cancel)
    page._preset_clicked(page.preset_list.item(1))
    qapp.processEvents()
    assert page.position == 0 and page.modified
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Discard)
    page._preset_clicked(page.preset_list.item(1))
    assert wait_for(lambda: page.patch.name == "Other" and not page.modified, qapp)


def test_old_firmware_and_stock_are_explained(qapp):
    def timeout():
        class Dead:
            def exchange(self, *a): raise TimeoutError()
        from gp100mods.editor.protocol import Client
        return Client(Dead()), lambda: None
    p = EditorPage(connector=timeout)
    p.show()
    assert wait_for(lambda: "0.3.4" in p.message.text(), qapp)
    assert not p.save_btn.isEnabled() and p.connect_btn.isVisible()
    p.shutdown()

    def stock():
        raise ConnectionError("The pedal runs Valeton's firmware. Live editing needs OpenGP100.")
    p2 = EditorPage(connector=stock)
    p2.show()
    assert wait_for(lambda: "Valeton" in p2.message.text(), qapp)
    p2.shutdown()


# ------------------------------------------------------------------ round 2: chain editing, expression, connecting
def names(page):
    return [b.effect.name for b in page.patch.blocks]


def test_tiles_have_pictures(page):
    assert all(t.picture is not None and not t.picture.isNull() for t in page.chain.tiles)


def test_add_remove_move_blocks(page, qapp):
    cat = page.cat
    page._insert_block(1, 3, cat.effects(3)[0].index)
    assert wait_for(lambda: len(page.patch.blocks) == 3, qapp)
    assert page.selected == 1 and page.modified
    order = names(page)
    page._move_block(1, 0)
    assert wait_for(lambda: names(page) != order, qapp)
    assert names(page)[0] == order[1] and page.selected == 0
    page.chain.moveRequested.emit(0, 2)                                   # what a drag and drop sends
    assert wait_for(lambda: names(page)[2] == order[1], qapp)
    page._remove_block(2)
    assert wait_for(lambda: len(page.patch.blocks) == 2, qapp)


def test_chain_full_is_explained(page, qapp):
    page.fake.protocol = page.protocol = 9         # a pedal with older firmware
    page.max_blocks = 8
    for _ in range(6):
        page._insert_block(0, 1, page.cat.effects(1)[0].index)
        wait_for(lambda: False, qapp, 80)
    assert wait_for(lambda: len(page.patch.blocks) == 8, qapp)
    page._insert_block(0, 1, page.cat.effects(1)[0].index)
    assert wait_for(lambda: "no room for another effect" in page.message.text(), qapp)


def test_long_chain_add_select_and_remove(page, qapp):
    page.fake.protocol = page.protocol = 10
    page.max_blocks = 32
    cab = page.cat.effects(3)[0]
    for i in range(10):                            # 2 + 10 effects
        page._insert_block(len(page.patch.blocks), 3, cab.index)
        assert wait_for(lambda: len(page.patch.blocks) == 3 + i, qapp)
    assert page.fake.record[14] == 2 and len({b.id for b in page.patch.blocks}) == 12
    page._select(11)
    page._toggle(page.patch.blocks[11], False)
    assert wait_for(lambda: not model.parse_record(page.fake.record, page.cat).blocks[11].enabled, qapp)
    for count in (11, 10, 9, 8, 7):                # remove from the front: the last effect stays selected
        page._remove_block(1)
        assert wait_for(lambda: len(page.patch.blocks) == count, qapp)
        assert page.selected == count - 1 and not page.patch.blocks[page.selected].enabled
    assert page.fake.record[14] == 1 and [b.id for b in page.patch.blocks] == [0, 2, 3, 4, 5, 6, 7]   # renumbered at 8, then one gap


def test_cpu_limit_is_explained(page, qapp):
    page.fake.cpu_limit = 2
    page._insert_block(0, 1, page.cat.effects(1)[0].index)
    assert wait_for(lambda: "processing power" in page.message.text(), qapp)
    assert len(page.patch.blocks) == 2


def test_expression_link_heel_toe_and_clear(page, qapp):
    block = page.patch.blocks[0]
    param = block.effect.params[0]
    page._expression_toggled(block, param, True)
    assert wait_for(lambda: page.patch.expression is not None, qapp)
    assert page.patch.expression.parameter == param.index and page.exp_row.isVisibleTo(page)
    assert page.chain.tiles[0].exp
    page.exp_knobs[0]._user_set(param.min + 10)
    assert wait_for(lambda: page.fake.record[model.EXP_START + 4:model.EXP_START + 8] == struct.pack("<f", param.min + 10), qapp)
    page._expression_toggled(block, param, False)
    assert wait_for(lambda: page.patch.expression is None, qapp)
    assert not page.exp_row.isVisibleTo(page)


def test_the_expression_pedal_moves_three_knobs(page, qapp):
    amp, muff = page.patch.blocks[1], page.patch.blocks[0]
    page._expression_toggled(muff, muff.effect.params[0], True)                # this pedal knows one link: the next one takes its place
    assert wait_for(lambda: page.patch.links, qapp)
    page._expression_toggled(muff, muff.effect.params[1], True)
    assert wait_for(lambda: page.patch.links[0].parameter == muff.effect.params[1].index, qapp) and len(page.patch.links) == 1
    page.fake.protocol = page.protocol = 19
    page.worker.client._hello = None
    page._expression_toggled(muff, muff.effect.params[0], True)
    assert wait_for(lambda: len(page.patch.links) == 2, qapp)
    page._expression_toggled(amp, amp.effect.params[0], True)
    assert wait_for(lambda: len(page.patch.links) == 3, qapp) and page.chain.tiles[0].exp and page.chain.tiles[1].exp
    page._expression_toggled(amp, amp.effect.params[1], True)
    assert "three knobs" in page.message.text() and len(page.patch.links) == 3
    # The box shows the knob that was linked last; the other one is a click away, and each has its own heel and toe.
    first, second = muff.effect.params[1], muff.effect.params[0]
    chips = [page.exp_row.choices.itemAt(i).widget() for i in range(page.exp_row.choices.count())]
    assert [(b.text(), b.isChecked()) for b in chips] == [(first.name, True), (second.name, False)]
    next(b for b in chips if b.text() == second.name).click()
    assert page.exp_shown[1] == second.index
    page.exp_knobs[0]._user_set(second.min + 7)
    assert wait_for(lambda: model.read_links(page.fake.record)[1].heel == second.min + 7, qapp)
    page._show_link(str(first.index))
    page.exp_knobs[1]._user_set(first.max - 5)
    assert wait_for(lambda: model.read_links(page.fake.record)[0].toe == first.max - 5, qapp)
    assert model.read_links(page.fake.record)[1].heel == second.min + 7
    page._expression_toggled(page.patch.blocks[0], first, False)               # one goes, the others stay
    assert wait_for(lambda: [x.parameter for x in page.patch.links] == [second.index, amp.effect.params[0].index], qapp)
    page._undo()
    assert wait_for(lambda: len(page.patch.links) == 3, qapp)
    assert {(x.parameter, x.toe) for x in page.patch.links} >= {(first.index, first.max - 5)}
    page._clear_links()
    assert wait_for(lambda: not page.patch.links and not page.chain.tiles[1].exp, qapp)


def test_empty_slot_can_be_started(page, qapp):
    assert not page.names[5]  # still available for Save as
    assert page.preset_list.item(5).text() == "06    Empty"
    page._recall.emit(5)                                                  # a slot that holds nothing
    assert wait_for(lambda: page.patch is None and page.position == 5, qapp)
    assert page.empty_btn.isVisibleTo(page)
    page.empty_btn.click()
    assert wait_for(lambda: page.patch is not None and page.patch.blocks == [], qapp)
    page._insert_block(0, 1, page.cat.effects(1)[0].index)
    assert wait_for(lambda: len(page.patch.blocks) == 1, qapp)


def test_old_firmware_gets_a_hint(qapp):
    fake = FakeOg(); fake.protocol = 1
    p = EditorPage(connector=fake.connector); p.show()
    try:
        assert wait_for(lambda: p.patch is not None, qapp)
        p._insert_block(0, 1, 0)
        assert "0.3.6" in p.message.text()
        assert not any(c[0] == 0x4F470031 for c in fake.calls)
    finally:
        p.shutdown(); p.close()


def test_keeps_looking_until_the_pedal_appears(qapp, monkeypatch):
    from gp100mods.app import editor_page, editor_worker
    monkeypatch.setattr(editor_page, "RETRY_MS", 60)
    fake, tries = FakeOg(), []

    def connector():
        tries.append(1)
        if len(tries) < 3:
            raise editor_worker.NotReady("No pedal found.")
        return fake.connector()
    p = EditorPage(connector=connector)
    p.retry_timer.setInterval(60)
    p.show()
    try:
        assert wait_for(lambda: p.patch is not None, qapp)
        assert len(tries) == 3 and p.connected_ok
    finally:
        p.shutdown(); p.close()


def test_a_real_problem_is_explained_and_checked_again_slowly(qapp, monkeypatch):
    """The user installs OpenGP100 or leaves recovery mode: the Editor must notice without a click, but not ask all the time."""
    from gp100mods.app import editor_page, editor_worker
    monkeypatch.setattr(editor_page, "SLOW_RETRY_MS", 400)
    tries = []

    def connector():
        tries.append(1)
        raise editor_worker.Unavailable("The pedal runs Valeton's firmware.")
    p = EditorPage(connector=connector)
    p.retry_timer.setInterval(40)
    p.show()
    try:
        assert wait_for(lambda: "Valeton" in p.message.text(), qapp)
        wait_for(lambda: False, qapp, 200)
        assert len(tries) == 1
        p.connect_btn.click()
        assert wait_for(lambda: len(tries) == 2, qapp, 150)
        assert wait_for(lambda: len(tries) == 3, qapp)
    finally:
        p.shutdown(); p.close()


def test_window_stays_responsive_while_connecting(qapp):
    fake, ticks = FakeOg(), []

    def slow():
        time.sleep(0.6)
        return fake.connector()
    p = EditorPage(connector=slow)
    p.show()
    try:
        end = time.time() + 0.5
        while time.time() < end:
            qapp.processEvents(); ticks.append(1); time.sleep(0.005)
        assert len(ticks) > 40            # the event loop kept running while the pedal was being opened
        assert wait_for(lambda: p.patch is not None, qapp)
    finally:
        p.shutdown(); p.close()


def test_plus_tile_click_opens_the_picker_and_adds(page, qapp, monkeypatch):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog
    from gp100mods.app import editor_page
    from gp100mods.app.editor_widgets import AddTile
    add = next(w for w in page.chain.findChildren(AddTile))
    seen = {}

    def fake_exec(self):
        seen["groups"] = [self.groups.item(i).text() for i in range(self.groups.count())]
        self.groups.setCurrentRow(2)
        self.effects.setCurrentRow(0)
        self._accept()
        return QDialog.Accepted
    monkeypatch.setattr(editor_page.AddEffectDialog, "exec", fake_exec)
    QTest.mouseClick(add, Qt.LeftButton, Qt.NoModifier, QPoint(30, 30))      # a real click, not a direct call
    assert wait_for(lambda: len(page.patch.blocks) == 3, qapp)
    assert len(seen["groups"]) >= 5 and "All effects" in seen["groups"][0]


def test_the_plus_puts_an_effect_behind_the_chosen_one(page, qapp, monkeypatch):
    from PySide6.QtWidgets import QDialog, QLabel
    from gp100mods.app import editor_page
    before, places = [b.id for b in page.patch.blocks], []

    def fake_exec(self):
        places.append(next(w.text() for w in self.findChildren(QLabel) if "position" in w.text()))
        self.choice = (1, page.cat.effects(1)[0].index)
        return QDialog.Accepted
    monkeypatch.setattr(editor_page.AddEffectDialog, "exec", fake_exec)
    page._select(0)
    page._add_behind()
    assert wait_for(lambda: len(page.patch.blocks) == len(before) + 1, qapp)
    assert [b.id for b in page.patch.blocks if b.id in before] == before and page.patch.blocks[0].id == before[0]
    assert page.selected == 1 and page.patch.blocks[1].id not in before     # the new one is chosen: the next goes behind it
    assert page.cat.label(page.patch.blocks[0].effect) in places[0] and "position 2 of" in places[0]


def test_a_full_chain_says_why_nothing_can_be_added(qapp):
    from gp100mods.app.editor_widgets import AddTile
    p = page_with(qapp, [(1, "EHX Big Muff '74", {})] * 7, size=(800, 600))
    try:
        shown = lambda: any(t.isVisible() for t in p.chain.findChildren(AddTile))
        assert p.chain_count.text() == "7 of 8 effects" and wait_for(shown, qapp)
        p._insert_block(7, 1, p.patch.blocks[0].effect.index)
        assert wait_for(lambda: len(p.patch.blocks) == 8, qapp)
        assert p.chain_count.text() == "8 of 8 effects. Remove one to add another."
        assert wait_for(lambda: not shown(), qapp)
        assert p.chain_count.width() >= p.chain_count.sizeHint().width()
    finally:
        p.shutdown(); p.close()


def test_a_long_chain_scrolls_and_the_new_effect_is_in_view(qapp):
    from gp100mods.app.editor_widgets import AddTile, Tile
    p = page_with(qapp, [(1, "EHX Big Muff '74", {})] * 7, size=(800, 600), protocol=12)
    try:
        bar = p.chain_scroll.horizontalScrollBar()
        inside = lambda i: p.chain_scroll.viewport().rect().contains(
            p.chain.tiles[i].mapTo(p.chain_scroll.viewport(), p.chain.tiles[i].rect().center()))
        assert p.chain_count.text() == "7 effects"
        for n in range(8, 13):
            p._insert_block(n - 1, 1, p.patch.blocks[0].effect.index)
            assert wait_for(lambda: len(p.patch.blocks) == n and p.selected == n - 1 and inside(n - 1), qapp)
        assert p.chain_count.text() == "12 effects" and bar.maximum() > 0
        assert all(t.width() >= Tile.MIN_W and t.height() == Tile.H for t in p.chain.tiles)
        assert p.chain_scroll.viewport().height() >= Tile.H + 4                    # the bar takes nothing from the tiles
        assert any(t.isEnabled() and not t.isHidden() for t in p.chain.findChildren(AddTile))
        value = bar.value()
        p._select(p.selected - 1)                                                  # in view already: the chain stays where it is
        assert wait_for(lambda: inside(10), qapp) and bar.value() <= value
        p._select(0)
        assert wait_for(lambda: inside(0) and bar.value() == 0, qapp)
        p._move_block(0, 11)
        assert wait_for(lambda: p.patch.blocks[11].id == 0, qapp)
        for left in range(11, 6, -1):
            p._remove_block(0)
            assert wait_for(lambda: len(p.patch.blocks) == left, qapp)
        assert wait_for(lambda: bar.maximum() == 0 and p.chain_scroll.height() == Tile.H + 4, qapp)
    finally:
        p.shutdown(); p.close()


def test_expression_button_menu_links_a_knob(page, qapp):
    block = page.patch.blocks[0]
    page._expression_toggled(block, block.effect.params[1], True)
    assert wait_for(lambda: page.patch.expression and page.patch.expression.parameter == block.effect.params[1].index, qapp)
    assert page.exp_btn.isEnabled()


def test_rename_level_and_tempo(page, qapp):
    assert page.fields_row.isVisibleTo(page) and page.name_edit.text() == "WAH"
    page.name_edit.setText("My Tone")
    page.name_edit.textEdited.emit("My Tone")
    page.level_spin.setValue(70)
    assert wait_for(lambda: bytes(page.fake.record[2:9]) == b"My Tone", qapp)
    assert wait_for(lambda: struct.unpack_from("<HH", page.fake.record, 0x272) == (120, 70), qapp)
    assert page.modified and page.name_edit.text() == "My Tone"
    page.tempo_spin.setValue(90)
    assert wait_for(lambda: struct.unpack_from("<HH", page.fake.record, 0x272)[0] == 90, qapp)
    assert wait_for(lambda: page.preset_list.item(0).text().endswith("My Tone"), qapp)


def test_level_100_becomes_99(page, qapp):
    page.level_spin.setValue(100)
    assert page.level_spin.value() == 99
    assert wait_for(lambda: struct.unpack_from("<HH", page.fake.record, 0x272)[1] == 99, qapp)


def test_empty_slot_can_be_started_and_named(page, qapp):
    page._recall.emit(5)
    assert wait_for(lambda: page.patch is None and page.position == 5, qapp)
    page.empty_btn.click()
    assert wait_for(lambda: page.patch is not None, qapp)
    page.name_edit.setText("Fresh")
    page.name_edit.textEdited.emit("Fresh")
    assert wait_for(lambda: bytes(page.fake.record[2:7]) == b"Fresh", qapp)


def test_older_pedal_cannot_rename(qapp):
    fake = FakeOg(); fake.protocol = 2
    p = EditorPage(connector=fake.connector); p.show()
    try:
        assert wait_for(lambda: p.patch is not None, qapp)
        assert not p.fields_row.isEnabled() and "0.3.6" in p.message.text()
    finally:
        p.shutdown(); p.close()


def test_hiding_the_tab_while_connecting_gives_the_port_back(qapp):
    fake, closed = FakeOg(), []

    def slow():
        time.sleep(0.5)
        client, _ = fake.connector()
        return client, lambda: closed.append(1)
    p = EditorPage(connector=slow)
    p.show()
    try:
        wait_for(lambda: p.trying, qapp, 1000)
        p.hide()                                           # the user switched to another tab while it was connecting
        assert wait_for(lambda: closed == [1], qapp)       # the connection that finished afterwards was closed again
        assert not p.connected_ok
    finally:
        p.shutdown(); p.close()


# ------------------------------------------------------------------ switches, lists, Sync, scrolling
def page_with(qapp, blocks, size=None, protocol=None):
    """A page on a fake pedal whose preset holds `blocks`: (family, effect name, {parameter name: value})."""
    fake = FakeOg()
    fake.protocol = protocol or fake.protocol
    if fake.protocol >= 14:                          # 198 presets
        fake.stored += [bytes(model.RECORD_BYTES)] * (198 - len(fake.stored))
    record = []
    for family, effect, values in blocks:
        e = next(e for e in fake.cat.effects(family) if e.name == effect)
        record.append((family, e.id, True, {p.slot: values.get(p.name, p.default) for p in e.params}))
    fake.stored[0] = make_record("T", record)
    fake.record = bytearray(fake.stored[0])
    p = EditorPage(connector=fake.connector)
    p.fake = fake
    if size:
        p.resize(*size)
    p.show()
    assert wait_for(lambda: p.patch is not None and p.names, qapp)
    return p


def stored(page, name, block=0):
    b = page.patch.blocks[block]
    return value(page.fake, b.id, next(p.slot for p in b.effect.params if p.name == name))


def control(page, name):
    return next(k for k in page.knobs.values() if k.name == name)


def click(widget, x, y):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    QTest.mouseClick(widget, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))


def scroll_wheel(widget):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    event = QWheelEvent(QPointF(20, 20), QPointF(20, 20), QPoint(0, 0), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                        Qt.NoScrollPhase, False)
    QApplication.sendEvent(widget, event)


def test_switch_and_list_parameters(qapp):
    from gp100mods.app.editor_widgets import Knob, ListControl, SwitchControl
    p = page_with(qapp, [(0, "DigiTech Whammy", {})])
    try:
        harmony, rng = control(p, "Harmony"), control(p, "Range")
        assert type(harmony) is SwitchControl and type(rng) is ListControl and type(control(p, "VOL")) is Knob
        assert harmony.text() == "Off" and rng.box.currentText() == "+1 Oct" and rng.box.count() == 6
        click(harmony, 56, 47)
        assert wait_for(lambda: stored(p, "Harmony") == 1.0, qapp) and harmony.text() == "On" and p.modified
        click(harmony, 56, 47)
        assert wait_for(lambda: stored(p, "Harmony") == 0.0, qapp)
        rng.box.setCurrentIndex(5); rng.box.activated.emit(5)
        assert wait_for(lambda: stored(p, "Range") == 5.0, qapp)
        scroll_wheel(harmony); scroll_wheel(rng.box)                     # scrolling past must not change them
        wait_for(lambda: False, qapp, 100)
        assert harmony.value() == 0.0 and rng.value() == 5.0
    finally:
        p.shutdown(); p.close()


def test_two_named_values_are_two_buttons(qapp):
    from gp100mods.app.editor_widgets import ButtonsControl
    p = page_with(qapp, [(0, "Touch Wah", {})])
    try:
        mode = control(p, "Mode")
        assert type(mode) is ButtonsControl and mode.choices == ("Guitar", "Bass")
        click(mode, 56, 63)
        assert wait_for(lambda: stored(p, "Mode") == 1.0, qapp) and mode.text() == "Bass"
        click(mode, 56, 33)
        assert wait_for(lambda: stored(p, "Mode") == 0.0, qapp)
    finally:
        p.shutdown(); p.close()


def test_sync_switch_turns_time_into_note_values(qapp):
    from gp100mods.app.editor_widgets import Knob, ListControl
    p = page_with(qapp, [(7, "Boss DM-2 Delay", {"Time": 640})])
    try:
        assert type(control(p, "Time")) is Knob and control(p, "Time").value() == 640
        click(control(p, "Sync"), 56, 47)
        time_ = control(p, "Time")
        assert type(time_) is ListControl and time_.text() == "1/4"      # the pedal restarts it at a quarter note
        assert wait_for(lambda: stored(p, "Sync") == 1.0 and stored(p, "Time") == 4.0, qapp)
        time_.box.setCurrentIndex(7); time_.box.activated.emit(7)
        assert wait_for(lambda: stored(p, "Time") == 7.0, qapp) and time_.text() == "1/8"
        block = p.patch.blocks[0]
        p._expression_toggled(block, next(q for q in block.effect.params if q.name == "Time"), True)
        assert wait_for(lambda: p.patch.expression is not None and p.exp_knobs, qapp)
        assert (p.patch.expression.heel, p.patch.expression.toe) == (0.0, 10.0)
        assert [k.text() for k in p.exp_knobs] == ["1/1", "1/16"]
        click(control(p, "Sync"), 56, 47)
        assert type(control(p, "Time")) is Knob and control(p, "Time").value() == control(p, "Time").default
        assert wait_for(lambda: stored(p, "Sync") == 0.0 and stored(p, "Time") == control(p, "Time").default, qapp)
    finally:
        p.shutdown(); p.close()


def test_a_synced_preset_is_shown_in_note_values(qapp):
    p = page_with(qapp, [(7, "Boss DM-2 Delay", {"Sync": 1, "Time": 5})])
    try:
        assert control(p, "Time").text() == "1/4D"
    finally:
        p.shutdown(); p.close()


def test_every_effect_gets_controls_that_fit_its_ranges():
    cat = model.catalog()
    for family in range(len(cat.families)):
        for effect in cat.effects(family):
            for param in effect.params:
                if param.choices:
                    assert len(param.choices) == param.max - param.min + 1, (effect.name, param.name)
                if param.sync_slot is not None:
                    selector = next(q for q in effect.params if q.slot == param.sync_slot)
                    assert selector.choices == ("Off", "On") and len(param.synced().choices) == 11
    hammy = next(e for e in cat.effects(0) if e.name == "DigiTech Whammy")
    assert [bool(q.choices) for q in hammy.params] == [True, True, False, False]


def test_a_full_chain_fits_and_switching_an_effect_off_keeps_the_scroll_position(qapp):
    p = page_with(qapp, [(1, "EHX Big Muff '74", {})] * 8, size=(800, 600))
    try:
        p.activateWindow()
        presets = p.preset_list.verticalScrollBar()
        assert wait_for(lambda: len(p.chain.tiles) == 8 and presets.maximum() > 40, qapp)
        presets.setValue(40)
        before = p.patch.blocks[0].enabled
        click(p.chain.tiles[0].switch, 18, 9)
        assert wait_for(lambda: p.fake.record[model.BLOCK_START + 1] & 1 != before, qapp)
        wait_for(lambda: False, qapp, 300)                          # the re-read patch has been drawn
        assert presets.value() == 40
        assert all(p.chain.rect().contains(t.geometry()) for t in p.chain.tiles)    # no effect is out of sight
    finally:
        p.shutdown(); p.close()


def test_without_a_pedal_only_the_connect_card_is_shown(qapp):
    from gp100mods.app.editor_worker import NotReady

    def nobody():
        raise NotReady("Looking for the pedal…")
    p = EditorPage(connector=nobody)
    try:
        p.show()
        wait_for(lambda: False, qapp, 400)
        assert p.offline.isVisible() and not p.online.isVisible() and not p.footer.isVisible()
        assert p.title.isVisible() and not p.fields_row.isVisible()
    finally:
        p.shutdown(); p.close()


@pytest.mark.parametrize("size", [(800, 600), (1400, 900)])
def test_heel_and_toe_stay_inside_their_box(qapp, size):
    p = page_with(qapp, [(1, "EHX Big Muff '74", {})], size=size)
    try:
        block = p.patch.blocks[0]
        p._expression_toggled(block, block.effect.params[0], True)
        assert wait_for(lambda: p.exp_knobs and p.exp_row.isVisible(), qapp)
        wait_for(lambda: False, qapp, 300)
        heel, toe = p.exp_knobs
        assert p.exp_row.rect().contains(heel.geometry()) and p.exp_row.rect().contains(toe.geometry())
        assert not heel.geometry().intersects(toe.geometry())
    finally:
        p.shutdown(); p.close()


def test_three_knobs_stay_on_one_row_beside_the_expression_box_in_a_small_window(qapp):
    p = page_with(qapp, [(1, "EHX Big Muff '74", {})], size=(800, 600))      # about the room the page has in the smallest window
    try:
        block = p.patch.blocks[0]
        p._expression_toggled(block, block.effect.params[0], True)
        assert wait_for(lambda: p.exp_knobs and p.exp_row.isVisible(), qapp)
        wait_for(lambda: False, qapp, 300)
        assert len({k.y() for k in p.knobs.values()}) == 1
    finally:
        p.shutdown(); p.close()


def test_drawing_does_not_lose_references(page, qapp):
    """A PySide6 bug (6.12.0, Python before 3.12) drops a reference to None per drawing call until the app crashes."""
    tile, knob = page.chain.tiles[0], page.knobs[0]
    before = sys.getrefcount(None)
    for _ in range(100):
        tile.repaint()
        knob.repaint()
    assert before - sys.getrefcount(None) < 100, "this PySide6 version leaks references while drawing"


def test_redrawing_never_flashes_a_stray_window(page, qapp):
    """A widget shown before it has a parent appears as a small window of its own for a moment."""
    stray = []

    class Watch(QObject):
        def eventFilter(self, obj, event):
            if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow() and obj is not page:
                stray.append(type(obj).__name__)
            return False
    watch = Watch()
    qapp.installEventFilter(watch)
    try:
        def settle():
            wait_for(lambda: False, qapp, 200)
        page.chain.tiles[0].switch.click(); settle()                       # bypass
        page._select(1); settle()
        block = page.patch.blocks[1]
        page._expression_toggled(block, block.effect.params[0], True); settle()
        page._expression_toggled(page.patch.blocks[1], page.patch.blocks[1].effect.params[0], False); settle()
        for _ in range(6):                                                  # up to a full chain, where the "+" is hidden
            page._insert_block(0, 1, page.cat.effects(1)[0].index); settle()
        assert len(page.patch.blocks) == 8
        page._remove_block(0); settle()
    finally:
        qapp.removeEventFilter(watch)
    assert stray == []


def test_assigning_a_footswitch_shows_on_the_tile_and_under_the_chain(page, qapp):
    from PySide6.QtWidgets import QMenu
    assert page.fs_overview.text() == "No effect is assigned to a footswitch." and page.fs_btn.isEnabled()
    assert page.fs_btn.text() == "Footswitch: None ▾"
    menu = QMenu(page)
    page._fill_footswitch_menu(menu, page.patch.blocks[0])
    choices = {a.text(): a for a in menu.actions() if a.isCheckable()}
    assert not choices["Toe switch: link the expression pedal first"].isEnabled()
    choices["+  footswitch"].trigger()
    assert wait_for(lambda: page.patch.blocks[0].footswitch == model.FS_PLUS, qapp)
    assert page.chain.tiles[0].footswitch == model.FS_PLUS and page.fs_btn.text() == "Footswitch: + ▾"
    assert "EHX Big Muff '74" in page.fs_overview.text() and page.modified and page.save_btn.isEnabled()
    page._set_footswitch(page.patch.blocks[1], model.FS_BOTH)
    assert wait_for(lambda: page.chain.tiles[1].footswitch == model.FS_BOTH, qapp)
    assert page.fs_overview.text().count(page.patch.blocks[1].effect.name) == 2      # listed under - and under +

    block = page.patch.blocks[0]
    page._expression_toggled(block, block.effect.params[0], True)
    assert wait_for(lambda: page.patch.expression is not None, qapp)
    menu = QMenu(page)
    page._fill_footswitch_menu(menu, page.patch.blocks[0])
    next(a for a in menu.actions() if a.text() == "Toe switch (expression pedal)").trigger()
    assert wait_for(lambda: page.chain.tiles[0].footswitch == model.FS_TOE, qapp)
    assert "TOE" in page.fs_overview.text()


def test_firmware_without_footswitch_editing_only_shows_them(qapp):
    from gp100mods.editor import protocol as P
    fake = FakeOg()
    fake.protocol = 3
    fake.record[model.BLOCK_START + 1] |= model.FS_MINUS << 1           # assigned on the pedal itself
    p = EditorPage(connector=fake.connector)
    try:
        p.show()
        assert wait_for(lambda: p.patch is not None and p.names, qapp)
        assert p.chain.tiles[0].footswitch == model.FS_MINUS and "EHX Big Muff '74" in p.fs_overview.text()
        assert not p.fs_btn.isEnabled() and "0.3.8" in p.message.text()
        sent = [c for c in fake.calls if c[1] == P.WRITE]
        p._set_footswitch(p.patch.blocks[0], model.FS_PLUS)
        wait_for(lambda: False, qapp, 200)
        assert [c for c in fake.calls if c[1] == P.WRITE] == sent
    finally:
        p.shutdown(); p.close()


def test_what_is_turned_back_is_no_change(page, qapp):
    def said(text):
        return wait_for(lambda: text in page.state_label.text() and page.save_btn.isEnabled() == (text == "Unsaved"), qapp)
    assert said("All changes saved")
    knob, block = page.knobs[0], page.patch.blocks[0]
    was = knob.value()                                       # 0.6 or the like: any step inside its range will do
    other = was - 1 if was >= 1 else was + 1
    knob.set_value(other)
    knob.valueChanged.emit(other)
    assert said("Unsaved") and wait_for(lambda: page.fake.modified and not page.sent and not page.pending, qapp) and page.unsaved()
    knob.set_value(was)
    knob.valueChanged.emit(was)
    assert said("All changes saved") and page.fake.modified and not page.unsaved() and not page.discard_btn.isEnabled()
    page._poll_state()                                       # the pedal still calls it modified
    wait_for(lambda: False, qapp, 300)
    assert said("All changes saved")
    page._toggle(block, not block.enabled)
    assert said("Unsaved")
    page._toggle(block, not block.enabled)
    assert said("All changes saved")
    level = page.level_spin.value()
    for value, text in ((level + 1, "Unsaved"), (level, "All changes saved")):
        page.level_spin.setValue(value)
        page._send_fields()
        assert said(text), value
    page.saved_sure = False                                  # after a new connection only the pedal's word counts
    page._update_state()
    assert said("Unsaved")


def test_save_as_keeps_the_original_modified(page, qapp, monkeypatch):
    """Edit a preset, store a copy under a new name in another slot: the original stays open and unsaved."""
    page.knobs[0]._user_set(33)
    assert wait_for(lambda: page.fake.modified, qapp)       # the edit reached the pedal
    original_name = page.patch.name

    class Fake(editor_page.QDialog):
        def exec(self):
            self.findChildren(editor_page.QLineEdit)[0].setText("Copy 1")
            combo = self.findChildren(editor_page.QComboBox)[0]
            combo.setCurrentIndex(combo.findData(5))
            return editor_page.QDialog.Accepted
    monkeypatch.setattr(editor_page, "QDialog", Fake)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Yes)
    page.save_as_btn.click()
    assert wait_for(lambda: bytes(page.fake.stored[5][2:14]).startswith(b"Copy 1\0"), qapp)
    stored_copy = page.fake.stored[5]
    assert struct.unpack_from("<f", stored_copy, model.BLOCK_START + 8)[0] == 33.0    # the edited value is in the copy
    assert wait_for(lambda: page.names[5] == "Copy 1", qapp)
    # the original: same slot, same name, still modified (on the pedal and in the window), stored slot untouched
    assert page.fake.modified and page.modified and page.position == 0 and page.patch.name == original_name
    assert struct.unpack_from("<f", page.fake.stored[0], model.BLOCK_START + 8)[0] != 33.0
    # and leaving it still warns
    asked = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: asked.append(1) or QMessageBox.Cancel)
    page._preset_clicked(page.preset_list.item(1))
    assert asked and page.position == 0


def test_save_as_needs_protocol_5(page, qapp):
    page.protocol = 4
    page._update_state()
    assert not page.save_as_btn.isEnabled()


def test_knob_ignores_pedal_echoes_while_dragging(qapp):
    from gp100mods.app.editor_widgets import Knob
    k = Knob("Gain", 0, 100, 1, 0, 50)
    k.set_value(50)
    k._drag = (0.0, 50.0)                       # a drag is in progress
    assert k.busy()
    k._drag = None
    k._user_set(60)
    assert k.busy()                              # just moved by the user: echoes are still old
    k._last_user -= 1.0
    assert not k.busy()


def test_typing_box_closes_on_click_elsewhere(qapp):
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QLineEdit
    from gp100mods.app.editor_widgets import Knob
    host = QWidget()
    k = Knob("Gain", 0, 100, 1, 0, 50)
    other = QWidget(host)
    k.setParent(host)
    host.resize(400, 200)
    host.show()
    k.start_typing()
    edit = k._edit
    assert edit is not None and edit.isVisible()
    press = QMouseEvent(QEvent.MouseButtonPress, QPointF(5, 5), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    qapp.sendEvent(other, press)                 # a click on the empty background
    assert k._edit is None and not edit.isVisible()
    # an invalid text must not leave it open either
    k.start_typing()
    edit = k._edit
    edit.setText("")
    qapp.sendEvent(other, press)
    assert k._edit is None
    # Escape cancels without changing the value
    k.start_typing()
    edit = k._edit
    edit.setText("77")
    from PySide6.QtGui import QKeyEvent
    qapp.sendEvent(edit, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    assert k._edit is None and k.value() != 77
    host.close()


def test_pedal_power_strip(qapp):
    fake = FakeOg()
    fake.load = (780, 1000)
    p = EditorPage(connector=fake.connector)
    p.show()
    try:
        assert wait_for(lambda: p.patch is not None, qapp)
        assert wait_for(lambda: not p.power.measured.isHidden(), qapp)
        assert wait_for(lambda: "highest 100%" in p.power.summary.text(), qapp, 4000)      # from the second answer on: a graph point per second
        assert len(p.power.history) >= 1
        assert p.power.percent_used > 0
        p._select(0)
        assert p.effect_title.text() in {"PRE FX", "DISTORTION", "AMPLIFIER"} or p.effect_title.text()
    finally:
        p.shutdown()
        p.close()


def test_old_firmware_has_no_measured_line(page, qapp):
    assert wait_for(lambda: not page.power_timer.isActive(), qapp)          # it answered "bad request": we stop asking
    assert page.power.measured.isHidden()


def test_footswitch_on_the_pedal_shows_in_the_editor(page, qapp):
    """A footswitch changes a block's on/off state on the pedal alone: the Editor reads the patch back and follows."""
    assert wait_for(lambda: page.state_timer.isActive(), qapp)
    block = page.patch.blocks[0]
    tile = page.chain.tiles[0]
    assert block.enabled and tile.switch.isChecked()
    offset = model.BLOCK_START + model.BLOCK_SIZE * block.id + 1
    page.fake.record[offset] &= ~1                                   # the pedal switched it off by itself
    page.last_edit = 0.0
    assert wait_for(lambda: not tile.switch.isChecked(), qapp, 3500)
    assert not page.patch.blocks[0].enabled
    page.fake.record[offset] |= 1
    assert wait_for(lambda: tile.switch.isChecked(), qapp, 3500)


def test_poll_answer_older_than_our_own_edit_is_ignored(page, qapp):
    block = page.patch.blocks[0]
    page._toggle(block, False)                                       # we switch it off ...
    page._on_state_poll(bytes(page.fake.record), {"position": page.position, "modified": True, "blocks": 3})
    assert not page.patch.blocks[0].enabled                          # ... a poll answer from just before must not flip it back


# ------------------------------------------------------------------ USB audio mode (Pedal settings page, first-run card) and the safety net's marks
def _settings():
    from gp100mods.app.widgets import app_settings
    return app_settings()                                          # an empty file per test (conftest `_isolated_settings`)


def _open(qapp, protocol, fake=None):
    fake = fake or FakeOg()
    fake.protocol = protocol
    p = EditorPage(connector=fake.connector)
    p.show()
    assert wait_for(lambda: p.patch is not None, qapp)
    return fake, p


def test_usb_mode_first_run_then_settings(qapp):
    st = _settings()
    fake, p = _open(qapp, 8)
    try:
        assert p._first_run.isVisible()                                    # asked once, Full power until answered
        assert p._first_run.mode() == "fullpower" and p.usb_mode() == "fullpower"
        assert list(p._first_run.picker.buttons) == ["fullpower", "auto"]
        p._first_run.picker.buttons["auto"].setChecked(True)
        p._first_run.accept()                                              # the user picks Auto
        assert wait_for(lambda: fake.limits == p.default_limits, qapp)
        assert st.value("editor/usb_mode", "", type=str) == "auto"
        p.change_usb_audio("fullpower", *p.saved_limits())                # the Pedal settings page: the same choice
        assert wait_for(lambda: fake.limits == (76, 76), qapp)     # the normal limit for both
    finally:
        p.shutdown(); p.close()
    fake2, p = _open(qapp, 8)                                              # next session: remembered, not asked again
    try:
        assert p.usb_mode() == "fullpower" and not hasattr(p, "_first_run")
        assert wait_for(lambda: fake2.limits == (76, 76), qapp)
    finally:
        p.shutdown(); p.close()


def test_pedal_remembers_mode_and_both_limits(qapp):
    from gp100mods.editor.protocol import SET_DSP_LIMIT
    st = _settings()
    fake, p = _open(qapp, 9)
    try:
        p._first_run.accept()  # explicitly choosing the default also saves it
        assert wait_for(lambda: fake.saved_limits == (*p.default_limits, True), qapp)
        p.change_usb_audio("fullpower", 61, 30)
        assert wait_for(lambda: fake.saved_limits == (61, 30, True), qapp)
        assert fake.limits == (61, 61)
    finally:
        p.shutdown(); p.close()

    st.clear()
    st.setValue("editor/usb_mode", "auto")
    fake.calls.clear()
    fake, p = _open(qapp, 9, fake)
    try:
        assert not hasattr(p, "_first_run") and p.usb_mode() == "fullpower"
        assert not any(addr == SET_DSP_LIMIT for addr, _, _ in fake.calls)
        assert p.saved_limits() == (61, 30)
        p.change_usb_audio("auto", 61, 30)
        assert wait_for(lambda: fake.saved_limits == (61, 30, False), qapp)
        assert fake.limits == (61, 30)
    finally:
        p.cat.cpu_budget, p.cat.cpu_budget_usb = p.default_limits
        p.shutdown(); p.close()


def test_unconfigured_pedal_imports_previous_editor_settings(qapp):
    st = _settings()
    st.setValue("editor/usb_mode_asked", True)
    st.setValue("editor/usb_mode", "auto")
    st.setValue("editor/limit_standalone", 65)
    st.setValue("editor/limit_usb", 37)
    fake, p = _open(qapp, 9)
    try:
        assert wait_for(lambda: fake.saved_limits == (65, 37, False), qapp)
    finally:
        p.cat.cpu_budget, p.cat.cpu_budget_usb = p.default_limits
        p.shutdown(); p.close()


def test_the_old_recommended_usb_limit_moves_to_the_new_one(qapp):
    """45 units were the default until 0.7.0 and got saved with it, on the pedal and in the app's settings."""
    st = _settings()
    st.setValue("editor/usb_mode_asked", True)
    fake = FakeOg()
    fake.saved_limits = (76, 45, False)
    fake, p = _open(qapp, 9, fake)
    try:
        assert wait_for(lambda: fake.saved_limits == (*p.default_limits, False), qapp)
        assert p.usb_mode() == "auto" and p.default_limits == (76, 70)
    finally:
        p.shutdown(); p.close()
    st.setValue("editor/usb_mode", "auto")
    st.setValue("editor/limit_standalone", 60)
    st.setValue("editor/limit_usb", 45)
    fake, p = _open(qapp, 9)
    try:
        assert wait_for(lambda: fake.saved_limits == (60, 60, False), qapp)
    finally:
        p.cat.cpu_budget, p.cat.cpu_budget_usb = p.default_limits
        p.shutdown(); p.close()


def test_advanced_limits(qapp):
    _settings()
    fake, p = _open(qapp, 8)
    try:
        p._first_run.picker.buttons["auto"].setChecked(True)
        p._first_run.accept()
        assert wait_for(lambda: fake.limits == p.default_limits, qapp)      # the recommended numbers in Auto
        from gp100mods.app.settings_dialog import UsbAudioCard
        card = UsbAudioCard(p.default_limits)
        card.changed.connect(lambda: p.change_usb_audio(card.mode(), *card.limits()))
        card.show_values(p.usb_mode(), p.saved_limits())
        assert (card.normal.slider.maximum(), card.normal.slider.value()) == (100, 100)   # never above the recommended limit
        assert card.limits() == p.default_limits and not card.waiting()                  # showing them is not a change
        card.normal.slider.setValue(80)
        assert card.usb.slider.maximum() == 80
        card.usb.slider.setValue(40)
        assert wait_for(lambda: fake.limits == (61, 30), qapp)
        assert p.power.bar.ref == 76 and wait_for(lambda: p.cat.cpu_budget == 61, qapp)
        card.normal.slider.setValue(30)                                    # the slider stops at 60 %, and the USB limit follows it down
        assert card.normal.slider.value() == 60 and card.usb.slider.maximum() == 60
        card.normal.reset.click()
        card.usb.reset.click()
        assert wait_for(lambda: fake.limits == p.default_limits, qapp)
    finally:
        p.cat.cpu_budget, p.cat.cpu_budget_usb = p.default_limits
        p.shutdown(); p.close()


def test_blocks_switched_off_over_usb_audio_are_marked(page, qapp):
    page._on_diagnostics({"cpu_last": 50.0, "cpu_peak": 60.0, "usb_audio": True, "usb_shed": 1, "usb_shed_ids": [page.patch.blocks[0].id]})
    assert page.chain.tiles[0].usb_off and "switched off" in page.power.usb_note.text()
    page._on_diagnostics({"cpu_last": 50.0, "cpu_peak": 60.0, "usb_audio": False, "usb_shed": 0, "usb_shed_ids": []})
    assert not page.chain.tiles[0].usb_off
    page._on_diagnostics({"cpu_last": 10.0, "cpu_peak": 20.0, "usb_audio": False, "usb_refused": True})
    assert "USB audio is off" in page.power.usb_note.text()


def test_saved_slot_keeps_name_and_requires_overwrite_confirmation(page, qapp, monkeypatch):
    page._recall.emit(5)
    assert wait_for(lambda: page.position == 5, qapp)
    page.empty_btn.click()
    assert wait_for(lambda: page.patch is not None, qapp)
    page.name_edit.setText("Fresh")
    page.name_edit.textEdited.emit("Fresh")
    assert wait_for(lambda: page.fake.modified and page.patch.name == "Fresh", qapp)
    page.save_btn.click()
    assert wait_for(lambda: not page.modified, qapp)
    page._recall.emit(0)
    assert wait_for(lambda: page.position == 0, qapp)
    assert page.preset_list.item(5).text().endswith("Fresh")

    def choose(dialog):
        slots = dialog.findChild(editor_page.QComboBox)
        assert slots.currentData() != 5
        slots.setCurrentIndex(slots.findData(5))
        return editor_page.QDialog.Accepted

    prompts = []
    monkeypatch.setattr(editor_page.QDialog, "exec", choose)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: prompts.append(box.text()) or QMessageBox.Cancel)
    page.save_as_btn.click()
    assert prompts and "Fresh" in prompts[0]


def test_save_as_rechecks_an_apparently_empty_destination(page, qapp, monkeypatch, boxes):
    boxes.click = "Yes"                                     # "Slot 02 has no name ... Continue?"
    def choose(dialog):
        assert dialog.findChild(editor_page.QComboBox).currentData() == 1
        page.fake.stored[1] = make_record("Other", [])
        return editor_page.QDialog.Accepted

    monkeypatch.setattr(editor_page.QDialog, "exec", choose)
    page.save_as_btn.click()
    assert wait_for(lambda: "Nothing was written" in page.message.text(), qapp)
    assert page.names[1] == "Other"
    assert page.fake.stored[1] == make_record("Other", [])


def test_refresh_during_rename_then_discard(page, qapp, boxes):
    page.name_edit.setText("Temp")
    page.name_edit.textEdited.emit("Temp")
    assert wait_for(lambda: page.fake.modified, qapp)
    page._refresh_current()                                # F5
    assert wait_for(lambda: page.names[0] == "Temp", qapp)
    boxes.click = "Discard"
    page.discard_btn.click()
    assert wait_for(lambda: not page.modified, qapp)
    page._recall.emit(1)
    assert wait_for(lambda: page.position == 1, qapp)
    assert page.preset_list.item(0).text().endswith("WAH")


def test_preset_arrow_keys_recall_and_respect_cancel(page, qapp, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    page.fake.stored[1] = make_record("Other", [])
    QTest.keyClick(page.preset_list, Qt.Key_Down)
    assert wait_for(lambda: page.position == 1, qapp)
    assert page.patch.name == "Other" and page.preset_list.currentRow() == 1
    page.patch.level += 1
    page.modified = True
    monkeypatch.setattr(QMessageBox, "exec", lambda box: QMessageBox.Cancel)
    QTest.keyClick(page.preset_list, Qt.Key_Up)
    lst = page.preset_list
    assert wait_for(lambda: lst.currentRow() == 1, qapp)
    QTest.mouseClick(lst.viewport(), Qt.LeftButton, pos=lst.visualItemRect(lst.item(0)).center())
    assert wait_for(lambda: lst.selectedItems() == [lst.item(1)], qapp)
    assert page.position == lst.currentRow() == page.fake.position == 1


def test_effect_title_ignores_wheel(page, qapp):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    box = page.effect_combo
    before = box.currentIndex()
    step = -120 if before + 1 < box.count() else 120
    activated = []
    box.activated.connect(activated.append)
    pos = box.rect().center()
    qapp.sendEvent(box, QWheelEvent(QPointF(pos), QPointF(box.mapToGlobal(pos)), QPoint(), QPoint(0, step),
                                    Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))
    assert box.currentIndex() == before and not activated


def test_replace_flushes_old_knob_first(page, qapp):
    from gp100mods.editor import protocol
    box = page.effect_combo
    other = next(i for i in range(box.count()) if i != box.currentIndex())
    algorithm = box.itemData(other) % 1000
    start = len(page.fake.calls)
    page.knobs[0]._user_set(73)
    page._effect_chosen(other)
    assert not page.pending
    assert wait_for(lambda: page.patch.blocks[0].effect.index == algorithm, qapp)
    commands = [c[0] for c in page.fake.calls[start:]]
    assert commands.index(protocol.SET_PARAM) < commands.index(protocol.REPLACE_BLOCK)


def test_save_immediately_includes_fields_and_knob(page, qapp):
    page.level_spin.setValue(17)
    assert page.save_btn.isEnabled()
    page.tempo_spin.setValue(90)
    page.knobs[0]._user_set(73)
    page.save_btn.click()
    assert wait_for(lambda: not page.modified, qapp)
    stored = model.parse_record(page.fake.stored[0], page.cat)
    assert (stored.level, stored.tempo, stored.blocks[0].values[0]) == (17, 90, 73)
    assert not page.fields_timer.isActive() and not page.timer.isActive()


def test_selection_keeps_pending_level(page, qapp):
    page.level_spin.setValue(17)
    page._select(1)
    assert page.level_spin.value() == 17
    assert wait_for(lambda: model.parse_record(page.fake.record, page.cat).level == 17, qapp)


def test_pending_append_guards_recall_and_keeps_valid_selection(page, qapp, monkeypatch):
    prompts = []
    monkeypatch.setattr(QMessageBox, "exec", lambda box: prompts.append(box.windowTitle()) or QMessageBox.Cancel)
    page._insert_block(2, 3, page.cat.effects(3)[0].index)
    page._on_applied(0, 0, 12)
    page._preset_clicked(page.preset_list.item(1))
    assert prompts == ["Unsaved changes"]
    assert wait_for(lambda: page.selected == 2 and page.modified, qapp)
    assert page.position == 0 and len(page.patch.blocks) == 3


def test_rejected_append_restores_clean_state(page, qapp):
    page.fake.cpu_limit = 2
    page._insert_block(2, 3, page.cat.effects(3)[0].index)
    assert wait_for(lambda: "processing power" in page.message.text() and not page.save_btn.isEnabled(), qapp)
    assert page.selected == 0 and not page._has_changes()


def test_move_across_selection_follows_block_id(page, qapp):
    selected = page.patch.blocks[0].id
    page.chain.moveRequested.emit(1, 0)
    assert wait_for(lambda: page.patch.blocks[1].id == selected, qapp)
    assert page.selected == 1
    page.chain.moveRequested.emit(0, 1)
    assert wait_for(lambda: page.patch.blocks[0].id == selected, qapp)
    assert page.selected == 0


def test_delayed_echo_cannot_change_replacement_knob(page, qapp):
    from PySide6.QtTest import QTest
    box = page.effect_combo
    other = next(i for i in range(box.count()) if i != box.currentIndex())
    algorithm = box.itemData(other) % 1000
    page.knobs[0]._user_set(73)
    page._flush()
    page._on_applied(0, 0, 12)  # echo while the old knob is still busy
    page._effect_chosen(other)
    assert wait_for(lambda: page.patch.blocks[0].effect.index == algorithm, qapp)
    expected = page.knobs[0].value()
    assert expected != 12
    QTest.qWait(450)
    assert page.knobs[0].value() == expected


def test_discard_cancels_pending_edits(page, qapp, boxes):
    boxes.click = "Discard"
    page.knobs[0]._user_set(73)
    page.level_spin.setValue(17)
    page.discard_btn.click()
    assert not page.pending and not page.fields_timer.isActive()
    assert wait_for(lambda: not page.modified, qapp)
    assert page.level_spin.value() == 50 and page.knobs[0].value() == 99


# ------------------------------------------------------------------------------------------------ deleting a preset
def preset_menu(page, row, choose=None):
    """Right-click a row of the preset list. `choose` = the start of the entry to click; returns {text: enabled}."""
    menu = editor_page.QMenu(page)
    page._fill_preset_menu(menu, page.preset_list.item(row))
    seen = {a.text(): a.isEnabled() for a in menu.actions() if a.text()}
    if choose:
        next(a for a in menu.actions() if a.text().startswith(choose)).trigger()
    return seen


def test_delete_another_preset_keeps_the_playing_one(page, qapp, boxes):
    fake = page.fake
    fake.stored[2] = make_record("LEAD", [(2, page.cat.effects(2)[0].id, True, {0: 50})])
    page._refresh_current()
    assert wait_for(lambda: page.names[2] == "LEAD", qapp)
    other = [bytes(r) for i, r in enumerate(fake.stored) if i != 2]
    boxes.click = "Delete"
    menu = preset_menu(page, 2, "Delete")
    assert menu["Delete \u201cLEAD\u201d\u2026"] and "Hide empty slots" in menu
    assert "LEAD" in boxes.texts[0] and "03" in boxes.texts[0] and "not saved" not in boxes.texts[0]
    assert wait_for(lambda: "Deleted" in page.message.text(), qapp)
    left = model.parse_record(fake.stored[2], page.cat)
    assert (left.name, left.blocks, left.expression, left.level, left.tempo) == ("Empty", [], None, 50, 120)
    assert [bytes(r) for i, r in enumerate(fake.stored) if i != 2] == other              # nothing else was written
    assert fake.position == page.position == 0 and page.patch.name == "WAH" and not page.modified
    page.hide_empty.setChecked(True)                                                    # the slot counts as empty now
    assert page.preset_list.isRowHidden(2) and page.preset_list.item(2).text().endswith("Empty")
    assert not preset_menu(page, 2)["Delete \u201cEmpty\u201d\u2026"]


def test_delete_the_playing_preset_with_unsaved_edits(page, qapp, boxes):
    page.knobs[0]._user_set(33)
    assert wait_for(lambda: page.fake.modified, qapp)
    boxes.click = "Delete"
    preset_menu(page, 0, "Delete")
    assert wait_for(lambda: "Deleted" in page.message.text(), qapp)
    assert page.fake.position == page.position == 0 and page.patch.blocks == [] and page.patch.name == "Empty"
    assert not page.fake.modified and model.parse_record(page.fake.stored[0], page.cat).blocks == []


def test_delete_asks_first_and_warns_about_the_playing_preset(page, qapp, boxes):
    page.fake.stored[2] = make_record("LEAD", [])
    page._refresh_current()
    assert wait_for(lambda: page.names[2] == "LEAD", qapp)
    page.knobs[0]._user_set(33)
    assert wait_for(lambda: page.fake.modified, qapp)
    before = [bytes(r) for r in page.fake.stored]
    preset_menu(page, 2, "Delete")                                         # nobody clicks Delete: Cancel
    wait_for(lambda: False, qapp, 200)
    assert "Preset 01, which plays now, has changes that are not saved" in boxes.texts[0]
    assert [bytes(r) for r in page.fake.stored] == before and page.fake.modified and page.fake.position == 0


def test_delete_leaves_a_slot_alone_that_changed_on_the_pedal(page, qapp, boxes):
    page.fake.stored[2] = make_record("LEAD", [])
    page._refresh_current()
    assert wait_for(lambda: page.names[2] == "LEAD", qapp)
    page.fake.stored[2] = make_record("SOLO", [])                                       # reordered on the pedal
    boxes.click = "Delete"
    preset_menu(page, 2, "Delete")
    assert wait_for(lambda: "another preset" in page.message.text(), qapp)
    assert page.fake.stored[2] == make_record("SOLO", []) and page.names[2] == "SOLO" and page.fake.position == 0


def test_a_footswitch_during_the_delete_empties_nothing(page):
    """The pedal switches to another preset after RECALL: that one must stay as it is, also in the working copy."""
    from gp100mods.editor import protocol as P
    fake = page.fake
    fake.stored[1], fake.stored[2] = make_record("CLEAN", []), make_record("LEAD", [])
    before, exchange = [bytes(r) for r in fake.stored], fake.exchange

    def stepped_on(address, cls, raw):
        answer = exchange(address, cls, raw)
        if address == P.RECALL and raw == bytes([2]):
            exchange(P.RECALL, cls, bytes([1]))
        return answer
    fake.exchange = stepped_on
    with pytest.raises(P.PedalError, match="switched to another preset"):
        P.Client(fake).clear_preset(2)
    assert [bytes(r) for r in fake.stored] == before and not fake.modified and bytes(fake.record) == before[1]


def test_a_right_click_does_not_load_the_preset(page, qapp):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    asked = []
    page.preset_list.customContextMenuRequested.disconnect()
    page.preset_list.customContextMenuRequested.connect(asked.append)
    lst = page.preset_list
    at = lst.viewport().mapTo(page.window(), lst.visualItemRect(lst.item(3)).center())
    QTest.mouseClick(page.window().windowHandle(), Qt.RightButton, Qt.NoModifier, QPoint(at))
    wait_for(lambda: False, qapp, 200)
    assert asked and lst.itemAt(asked[0]) is lst.item(3)                                 # the menu opens for that row
    assert page.position == page.fake.position == lst.currentRow() == 0                  # and the preset that plays stays


def test_198_presets(qapp):
    """Protocol 14: the list, a copy and a recall go up to P198; an older pedal has 99 (test_shows_preset_chain_and_firmware_names)."""
    fake = FakeOg()
    fake.stored += [bytes(model.RECORD_BYTES)] * 99
    fake.protocol = 14
    p = EditorPage(connector=fake.connector)
    try:
        p.show()
        assert wait_for(lambda: p.patch is not None and p.names, qapp) and p.preset_list.count() == 198
        assert p.preset_list.item(99).text().startswith("100 ") and p.preset_list.item(197).text().startswith("198 ")
        p._saveAs.emit(0, 197, "LAST", "")
        assert wait_for(lambda: p.names[197] == "LAST", qapp) and bytes(fake.stored[197][2:6]) == b"LAST"
        p.preset_list.setCurrentRow(197)
        assert wait_for(lambda: fake.position == 197 and p.slot_badge.text() == "P198", qapp)
    finally:
        p.shutdown()
        p.close()


def test_the_expression_pedal_can_leave_the_volume_alone(page, qapp):
    """Issue 40 of the author's repository: swells and a pedal that only turns a knob."""
    from PySide6.QtWidgets import QMenu

    def action():
        menu = QMenu(page)
        page._pedal_volume_action(menu)
        return menu, menu.actions()[1]                                      # "Nothing: always full"
    assert not action()[1].isEnabled()                                      # firmware 0.18 cannot
    page.fake.protocol = 16
    page.hide()
    page.show()
    assert wait_for(lambda: page.protocol == 16 and page.patch is not None, qapp)
    menu, act = action()
    assert [a.isChecked() for a in menu.actions()[1:]] == [False, True, False] and page.patch.pedal_volume == (0, 99)
    act.trigger()
    assert wait_for(lambda: page.patch.pedal_volume == (99, 99) and page.modified, qapp)
    assert struct.unpack_from("<ff", page.fake.record, 0x29E) == (99, 99) and action()[1].isChecked()
    page._undo()
    assert wait_for(lambda: page.patch.pedal_volume == (0, 99) and not action()[1].isChecked(), qapp)
    page._redo()
    assert wait_for(lambda: page.patch.pedal_volume == (99, 99), qapp)


def test_the_pedals_volume_is_in_a_preset_file():
    from dataclasses import replace
    from gp100mods.editor import preset_file
    patch = model.parse_record(FakeOg().stored[0])
    assert "pedal_volume" not in preset_file.dump(patch)                    # the usual one: the file stays as it was
    for volume in ((99.0, 99.0), (30.0, 80.0)):
        assert preset_file.load(preset_file.dump(replace(patch, pedal_volume=volume)))[0].pedal_volume == volume
    for bad in ('[1]', '[0, "x"]', 'null'):
        with pytest.raises(preset_file.PresetFileError):
            preset_file.load(preset_file.dump(replace(patch, pedal_volume=(1.0, 2.0))).replace("[\n  1.0,\n  2.0\n ]", bad))


def test_a_block_whose_effect_the_pedal_does_not_have(qapp):
    """The firmware can be made without some effects: the block stays, says why it is silent about its knobs, and nothing offers the effect."""
    p = page_with(qapp, [(1, "EHX Big Muff '74", {})])
    p.fake.protocol = 17
    try:
        muff = p.patch.blocks[0].effect
        assert p.knobs and not p.cat.missing(muff) and "firmware" not in p.effect_title.text()
        p.fake.left_out = {(muff.family, muff.index)}
        p.hide()
        p.show()
        assert wait_for(lambda: p.protocol == 17 and p.cat.missing(muff) and not p.knobs, qapp)
        assert "not in the pedal's firmware" in p.effect_title.text() and p.chain.tiles[0].toolTip().count("Firmware → Build") == 1
        shown = [p.effect_combo.itemText(i) for i in range(p.effect_combo.count())]
        assert shown.count(p.cat.label(muff)) == 1 and len(shown) > 5                 # the one that is chosen, and what can replace it
    finally:
        p.shutdown()
        p.close()
        p.cat.on_pedal = None


def test_the_playing_preset_is_told_on_every_page(page, qapp):
    """The last minutes mark it, also when a footswitch changes it while the Effects page is not shown."""
    seen = []
    page.presetPlays.connect(lambda slot, name: seen.append((slot, name)))
    page._recall.emit(1)
    assert wait_for(lambda: seen and seen[-1][0] == 1, qapp)
    page.want_connection("the sound bar", True)
    page.hide()
    page.fake.position = 0
    seen.clear()
    assert wait_for(lambda: page._poll_state() or seen and seen[-1] == (0, page.names[0]), qapp)          # like its timer
