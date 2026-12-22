"""The Editor and the pedal stay in agreement: edits on their way, refusals, footswitches, lost connections, leaving the page."""
import struct
import threading
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from fake_og import FakeOg, make_record  # noqa: E402
from gp100mods.app import editor_page, editor_worker  # noqa: E402
from gp100mods.app.editor_page import EditorPage  # noqa: E402
from gp100mods.app.widgets import app_settings  # noqa: E402
from gp100mods.editor import model, protocol as P  # noqa: E402
from test_editor_gui import names, page_with, qapp, value, wait_for  # noqa: E402,F401


class Pedal(FakeOg):
    """fake_og's pedal that can be slow, be unplugged, or refuse a command."""

    def __init__(self, presets=None, protocol=5):
        super().__init__(presets)
        self.protocol, self.delay, self.dead, self.refuse = protocol, 0, False, {}

    def exchange(self, address, cls, raw):
        if self.dead:
            raise OSError("unplugged")
        time.sleep(self.delay)
        if address in self.refuse and cls == P.WRITE:
            return bytes([self.refuse[address]])
        return super().exchange(address, cls, raw)

    def raw_exchange(self, address, cls, payload, reply=True):
        if self.dead:
            raise OSError("unplugged")
        time.sleep(self.delay)
        return super().raw_exchange(address, cls, payload, reply)

    def connector(self):
        if self.dead:
            raise editor_worker.NotReady("No pedal found. Connect the powered GP-100 by USB.")
        return super().connector()

    def turn(self, block, slot, v):
        """A knob turned on the pedal itself."""
        struct.pack_into("<f", self.record, model.BLOCK_START + model.BLOCK_SIZE * block + 8 + 4 * slot, v)
        self.modified = True

    def footswitch(self, position):
        """Another preset chosen on the pedal itself."""
        self.position, self.record, self.modified = position, bytearray(self.stored[position]), False


def chain_of(cat, *effects):
    """Records blocks: (family, effect name)."""
    out = []
    for family, name in effects:
        e = next(e for e in cat.effects(family) if e.name == name)
        out.append((family, e.id, True, {p.slot: p.default for p in e.params}))
    return out


def open_page(qapp, pedal, size=(1000, 760)):                                                       # noqa: F811
    p = EditorPage(connector=pedal.connector)
    p.fake = pedal
    p.resize(*size)
    p.show()
    assert wait_for(lambda: p.patch is not None and p.names, qapp)
    return p


@pytest.fixture
def page(qapp):                                                                                     # noqa: F811
    cat = model.catalog()
    presets = [make_record("ONE", chain_of(cat, (1, "EHX Big Muff '74"), (2, cat.effects(2)[0].name), (8, cat.effects(8)[0].name))),
               make_record("TWO", chain_of(cat, (2, cat.effects(2)[1].name)))] + [bytes(model.RECORD_BYTES)] * 97
    p = open_page(qapp, Pedal(presets))
    yield p
    p.fake.delay = 0
    p.shutdown()
    p.close()


def settle(qapp, ms=100):                                                                           # noqa: F811
    wait_for(lambda: False, qapp, ms)


# ---------------------------------------------------------------- edits on their way
def test_a_knob_turned_right_after_save_keeps_its_value(page, qapp):                                # noqa: F811
    page.knobs[0]._user_set(20)
    assert wait_for(lambda: value(page.fake, 0, 0) == 20, qapp)
    page.save_btn.click()
    settle(qapp, 150)                                      # the pedal writes its flash; the window has not heard back
    page.knobs[0]._user_set(77)
    assert wait_for(lambda: value(page.fake, 0, 0) == 77 and not page.sent, qapp)
    settle(qapp, 600)
    page._select(1)
    page._select(0)
    assert page.knobs[0].value() == 77 and page.patch.blocks[0].values[0] == 77
    assert page.save_btn.isEnabled() and "Unsaved" in page.state_label.text()


def test_a_value_the_pedal_clamps_or_refuses_is_corrected(page, qapp):                              # noqa: F811
    page.fake.refuse[P.SET_PARAM] = 4
    before = page.knobs[0].value()
    page.knobs[0]._user_set(11)
    assert wait_for(lambda: page.knobs[0].value() == before, qapp)
    assert "The pedal said" in page.message.text() and value(page.fake, 0, 0) == before
    page._select(1)
    page._select(0)
    assert page.knobs[0].value() == before
    page.fake.refuse.clear()


def test_a_refused_effect_does_not_stay_in_the_list(page, qapp):                                    # noqa: F811
    page.fake.refuse[P.REPLACE_BLOCK] = 5
    old = page.effect_combo.currentText()
    row = (page.effect_combo.currentIndex() + 1) % page.effect_combo.count()
    page.effect_combo.setCurrentIndex(row)                 # what a click does before `activated`
    page.effect_combo.activated.emit(row)
    assert wait_for(lambda: "processing power" in page.message.text(), qapp)
    assert page.effect_combo.currentText() == old == page.cat.label(page.patch.blocks[0].effect)


def test_a_refused_switch_goes_back(page, qapp):                                                    # noqa: F811
    page.fake.refuse[P.SET_ENABLED] = 8
    page.chain.tiles[0].switch.click()
    assert wait_for(lambda: "refused" in page.message.text(), qapp)
    assert page.chain.tiles[0].switch.isChecked() and page.patch.blocks[0].enabled


def test_a_knob_in_the_users_hand_survives_a_new_patch(page, qapp):                                 # noqa: F811
    page.level_spin.setValue(70)
    knob = page.knobs[1]
    QTest.mousePress(knob, Qt.LeftButton, pos=QPoint(knob.width() // 2, 30))
    settle(qapp, 900)                                      # the volume is sent and the patch is read again
    assert page.fake.record[0x274] == 70 and page.knobs[1] is knob
    QTest.mouseMove(knob, QPoint(knob.width() // 2, 10))
    moved = knob.value()
    QTest.mouseRelease(knob, Qt.LeftButton, pos=QPoint(knob.width() // 2, 10))
    assert moved != 50 and wait_for(lambda: abs(value(page.fake, 0, 1) - moved) < 1e-3, qapp)


def test_a_number_being_typed_survives_a_new_patch(page, qapp):                                     # noqa: F811
    knob = page.knobs[1]
    page.level_spin.setValue(71)
    knob.start_typing()
    knob._edit.setText("3")
    settle(qapp, 900)
    assert page.fake.record[0x274] == 71 and page.knobs[1] is knob and knob._edit is not None and knob._edit.text() == "3"
    knob._edit.setText("33")
    QTest.keyClick(knob._edit, Qt.Key_Return)
    assert wait_for(lambda: value(page.fake, 0, 1) == 33, qapp)


def test_the_name_box_keeps_the_cursor_and_the_text(page, qapp):                                    # noqa: F811
    page.activateWindow()
    page.name_edit.setFocus()
    page.name_edit.selectAll()
    QTest.keyClicks(page.name_edit, "Lead")
    assert wait_for(lambda: bytes(page.fake.record[2:6]) == b"Lead", qapp)
    QTest.keyClicks(page.name_edit, " 2")
    page._refresh_current()
    assert wait_for(lambda: bytes(page.fake.record[2:8]) == b"Lead 2", qapp)
    settle(qapp, 200)
    assert page.name_edit.text() == "Lead 2"


# ---------------------------------------------------------------- the pedal is used at the same time
def quiet(page):
    page.last_edit = 0.0                                   # a poll soon after an edit of our own is not used


def test_changes_made_on_the_pedal_show_up(page, qapp):                                             # noqa: F811
    knob = page.knobs[0]
    page.fake.turn(0, 0, 33)
    page.fake.record[0x274], page.fake.record[2:6] = 80, b"NEW\0"
    quiet(page)
    assert wait_for(lambda: page.knobs[0].value() == 33, qapp)
    assert page.level_spin.value() == 80 and page.name_edit.text() == "NEW" and page.knobs[0] is knob
    assert page.preset_list.item(0).text().endswith("NEW") and "Unsaved" in page.state_label.text()


def test_changing_the_tempo_does_not_write_back_old_values(page, qapp):                             # noqa: F811
    page.fake.record[0x274], page.fake.record[2:6] = 80, b"NEW\0"
    quiet(page)
    assert wait_for(lambda: page.level_spin.value() == 80, qapp)
    page.tempo_spin.setValue(150)
    assert wait_for(lambda: struct.unpack_from("<H", page.fake.record, 0x272)[0] == 150, qapp)
    assert page.fake.record[0x274] == 80 and bytes(page.fake.record[2:6]) == b"NEW\0"


def test_an_action_meant_for_another_preset_is_not_done(page, qapp):                                # noqa: F811
    two = bytes(page.fake.stored[1])
    page.fake.footswitch(1)                                # the window still shows preset 1
    page._insert_block(1, 1, page.cat.effects(1)[0].index)
    assert wait_for(lambda: "Nothing was added" in page.message.text(), qapp)
    assert bytes(page.fake.record) == two and page.position == 1 and page.patch.name == "TWO"
    for act in (lambda: page._remove_block(0), lambda: page._toggle(page.patch.blocks[0], False),
                lambda: page.tempo_spin.setValue(99), lambda: page.knobs[0]._user_set(3)):
        page.fake.footswitch(0)
        one = bytes(page.fake.record)
        page._preset_checked = 0
        settle(qapp, 300)
        act()
        assert wait_for(lambda: "switched to another preset. Nothing was changed" in page.message.text(), qapp)
        assert bytes(page.fake.record) == one and page.position == 0
        page.fake.footswitch(1)
        page._refresh.emit()
        assert wait_for(lambda: page.position == 1, qapp)


def test_a_switch_while_the_add_window_is_open(page, qapp, monkeypatch):                            # noqa: F811
    from PySide6.QtWidgets import QDialog

    def choose(dialog):
        dialog.choice = (1, page.cat.effects(1)[0].index)
        page.fake.footswitch(1)
        quiet(page)
        assert wait_for(lambda: page.position == 1, qapp)
        return QDialog.Accepted
    monkeypatch.setattr(editor_page.AddEffectDialog, "exec", choose)
    page._add_menu(3)
    assert "Nothing was added" in page.message.text()
    settle(qapp, 100)
    assert page.fake.record[15] == 1


def test_a_quick_second_action_hits_the_effect_the_user_saw(page, qapp):                            # noqa: F811
    page.fake.delay = 0.02
    muff = page.patch.blocks[0].id
    page._move_block(0, 1)
    page._remove_block(0)                                  # the window still shows Muff first
    page.fake.delay = 0
    assert wait_for(lambda: page.fake.record[15] == 2, qapp)
    assert muff not in page.fake.record[16:18]


# ---------------------------------------------------------------- leaving, losing and finding the pedal
@pytest.mark.parametrize("leave", ["hide", "shutdown"])
def test_nothing_is_lost_when_the_page_is_left_at_once(page, qapp, leave):                          # noqa: F811
    page.tempo_spin.setValue(180)
    page.knobs[0]._user_set(5)
    getattr(page, leave)()
    assert wait_for(lambda: struct.unpack_from("<H", page.fake.record, 0x272)[0] == 180 and value(page.fake, 0, 0) == 5, qapp)


def test_leaving_and_coming_back_at_once_reconnects(page, qapp):                                    # noqa: F811
    page.fake.delay = 0.05
    page.hide()
    page.show()
    page.fake.delay = 0
    assert wait_for(lambda: not page.connected_ok, qapp, 1500)
    assert wait_for(lambda: page.connected_ok, qapp, 1000)


def test_a_lost_pedal_is_explained_and_found_again(page, qapp):                                     # noqa: F811
    page.fake.dead = True
    before = page.knobs[0].value()
    page.knobs[0]._user_set(5)
    assert wait_for(lambda: not page.connected_ok, qapp)
    assert page.offline_title.text() == "Lost the connection to the pedal"
    assert page.offline_text.text() == "Reconnect the USB cable; the Editor continues by itself."
    assert page.message.isHidden() and not page.pending and not page.sent
    page.fake.dead = False
    assert wait_for(lambda: page.connected_ok and page.knobs[0].value() == before, qapp)


def test_the_reason_is_in_the_middle_and_leads_to_the_update_page(qapp, monkeypatch):               # noqa: F811
    monkeypatch.setattr(editor_page, "SLOW_RETRY_MS", 200)
    pedal, state, went = Pedal(), ["The pedal runs Valeton's firmware. Live editing needs OpenGP100: install it on the Update pedal tab."], []

    def connector():
        if state:
            raise editor_worker.Unavailable(state[0])
        return pedal.connector()
    p = EditorPage(connector=connector)
    p.updateRequested.connect(lambda: went.append(1))
    p.show()
    try:
        assert wait_for(lambda: p.offline_title.text() == "The pedal runs Valeton's firmware", qapp)
        assert "Live editing needs OpenGP100" in p.offline_text.text() and p.open_update_btn.isVisible()
        p.open_update_btn.click()
        assert went
        state.clear()                                      # solved: no click on "Try now" needed
        assert wait_for(lambda: p.connected_ok, qapp)
    finally:
        p.shutdown()
        p.close()


def test_the_window_is_only_touched_from_its_own_thread(page, qapp, monkeypatch):                   # noqa: F811
    """A lambda connected to a signal of the worker runs in the worker's thread; a method of the page does not."""
    threads = []
    say = page._say
    monkeypatch.setattr(page, "_say", lambda *a, **k: threads.append(threading.current_thread()) or say(*a, **k))
    page.knobs[0]._user_set(20)
    page.save_btn.click()
    assert wait_for(lambda: "Saved to the pedal" in page.message.text(), qapp)
    page._saveAs.emit(0, 5, "Copy", "")
    assert wait_for(lambda: "Saved a copy" in page.message.text(), qapp)
    assert set(threads) == {threading.main_thread()}


# ---------------------------------------------------------------- names
def test_a_preset_cannot_lose_its_name(page, qapp):                                                 # noqa: F811
    page.activateWindow()
    page.name_edit.setFocus()
    page.name_edit.selectAll()
    QTest.keyClick(page.name_edit, Qt.Key_Delete)
    settle(qapp, 700)                                      # empty while a new name is being typed: nothing is sent
    assert page.name_edit.text() == "" and bytes(page.fake.record[2:5]) == b"ONE"
    page.level_spin.setFocus()
    assert page.name_edit.text() == "ONE" and "needs a name" in page.message.text()


def test_letters_the_pedal_cannot_show_are_refused(page, qapp):                                     # noqa: F811
    page.activateWindow()
    page.name_edit.setFocus()
    page.name_edit.selectAll()
    for letter in "Соло":                                  # QTest.keyClicks aborts on such letters
        QApplication.sendEvent(page.name_edit, QKeyEvent(QEvent.KeyPress, 0, Qt.NoModifier, letter))
    assert "only Latin letters, digits and signs" in page.message.text()
    settle(qapp, 600)
    assert b"?" not in page.fake.record[2:14]


def test_save_as_asks_when_a_slot_only_looks_empty(page, qapp, boxes, monkeypatch):                 # noqa: F811
    page.fake.stored[1] = make_record("", chain_of(page.cat, (1, "EHX Big Muff '74")))         # a preset without a name
    page._refresh_current()
    assert wait_for(lambda: page.names[1] == "", qapp)
    monkeypatch.setattr(editor_page.QDialog, "exec", lambda dialog: editor_page.QDialog.Accepted)
    monkeypatch.setattr(QMessageBox, "exec", lambda box: boxes.run(box))
    before = page.fake.stored[1]
    page.save_as_btn.click()
    settle(qapp, 200)
    assert "Slot 02 has no name" in boxes.texts[-1] and page.fake.stored[1] == before


# ---------------------------------------------------------------- removing, undo, discard
def test_delete_removes_an_effect_only_from_the_chain(page, qapp):                                  # noqa: F811
    page.activateWindow()
    for widget in (page.preset_list, page.knobs[0], page.save_btn):
        widget.setFocus()
        QTest.keyClick(widget, Qt.Key_Delete)
    settle(qapp, 200)
    assert page.fake.record[15] == 3
    page.chain.tiles[0].setFocus()
    QTest.keyClick(page.chain.tiles[0], Qt.Key_Delete)
    assert wait_for(lambda: len(page.patch.blocks) == 2, qapp) and names(page)[0] != "EHX Big Muff '74"


@pytest.mark.parametrize("way", ["button", "keys"])
def test_undo_puts_a_removed_effect_back_as_it_was(page, qapp, way):                                # noqa: F811
    page.activateWindow()
    page._select(2)                                        # the reverb, last in the chain
    knob = page.knobs[0]
    knob._user_set(knob.view.max if hasattr(knob, "view") else 80)
    page._expression_toggled(page.patch.blocks[2], page.patch.blocks[2].effect.params[1], True)
    assert wait_for(lambda: page.patch.expression is not None, qapp)
    page._set_footswitch(page.patch.blocks[2], model.FS_TOE)
    assert wait_for(lambda: page.patch.blocks[2].footswitch == model.FS_TOE, qapp)
    page._toggle(page.patch.blocks[2], False)
    assert wait_for(lambda: not model.parse_record(bytes(page.fake.record), page.cat).blocks[2].enabled, qapp)
    settle(qapp, 200)
    before = model.parse_record(bytes(page.fake.record), page.cat)
    assert page.undo_btn.isHidden()
    page._remove_block(2)
    assert wait_for(lambda: page.undo_btn.isVisible(), qapp) and page.undo_text.text().startswith("Removed ")
    assert len(page.patch.blocks) == 2 and page.patch.expression is None
    if way == "button":
        page.undo_btn.click()
    else:
        QTest.keyClick(page, Qt.Key_Z, Qt.ControlModifier)
    assert wait_for(lambda: page.fake.record[15] == 3 and not page.pending_inserts, qapp)
    after = model.parse_record(bytes(page.fake.record), page.cat)
    assert after.blocks == before.blocks and after.expression == before.expression
    assert page.undo_btn.isHidden() and page.selected == 2


def test_undo_is_not_offered_in_another_preset(page, qapp):                                         # noqa: F811
    page._remove_block(0)
    assert wait_for(lambda: page.undo_btn.isVisible(), qapp)
    page._recall.emit(1)
    assert wait_for(lambda: page.position == 1, qapp)
    assert page.undo_btn.isHidden() and page.undo_text.text() == ""


def test_discard_asks_first(page, qapp, boxes):                                                     # noqa: F811
    page.knobs[0]._user_set(10)
    assert wait_for(lambda: value(page.fake, 0, 0) == 10, qapp)
    page.discard_btn.click()
    settle(qapp, 100)
    assert boxes.texts[-1] == "Throw away all changes since the last save?" and value(page.fake, 0, 0) == 10


# ---------------------------------------------------------------- keyboard
def test_the_chain_works_from_the_keyboard(page, qapp):                                             # noqa: F811
    page.activateWindow()
    assert wait_for(page.isActiveWindow, qapp)
    page.chain.tiles[0].setFocus()

    def key(k, mod=Qt.NoModifier):
        assert wait_for(lambda: page.chain.tiles[page.selected].hasFocus(), qapp)      # also after the chain was drawn again
        QTest.keyClick(page.chain.tiles[page.selected], k, mod)
    key(Qt.Key_Right)
    assert page.selected == 1
    key(Qt.Key_Space)
    assert wait_for(lambda: not page.fake.record[model.BLOCK_START + model.BLOCK_SIZE + 1] & 1, qapp)
    moving = page.patch.blocks[1].id
    key(Qt.Key_Left, Qt.ControlModifier)
    assert wait_for(lambda: page.patch.blocks[0].id == moving, qapp)
    assert page.selected == 0
    key(Qt.Key_Left)                                       # the first one: nothing before it
    assert page.selected == 0
    stops = [t for t in page.chain.tiles if t.focusPolicy() & Qt.TabFocus == Qt.TabFocus]
    assert stops == [page.chain.tiles[0]]                  # one Tab stop for the whole chain


def test_controls_have_names_for_screen_readers(page):
    assert page.chain.tiles[0].accessibleName().endswith("EHX Big Muff '74") and page.knobs[0].accessibleName()
    assert page.preset_list.accessibleName() and page.name_edit.accessibleName() and page.tempo_spin.accessibleName()


# ---------------------------------------------------------------- layout, first-time question
def test_nothing_is_cut_off_in_a_small_window(qapp):                                                # noqa: F811
    """1040x680 is a common size: the page itself then has about 800x620. The new smallest one is 1040x600."""
    cat = model.catalog()
    blocks = [(1, "EHX Big Muff '74", {})] + [(2, cat.effects(2)[0].name, {})]
    for size in ((800, 620), (800, 540)):
        p = page_with(qapp, blocks, size=size)
        try:
            p._expression_toggled(p.patch.blocks[0], p.patch.blocks[0].effect.params[0], True)
            assert wait_for(lambda: p.exp_knobs and p.exp_row.isVisible(), qapp)
            p.knobs[0]._user_set(3)
            settle(qapp, 300)
            for tile in p.chain.tiles:
                assert tile.switch.visibleRegion().boundingRect().size() == tile.switch.size()
            for b in (p.captures_btn, p.cabs_btn, p.output_btn, p.discard_btn, p.save_as_btn, p.save_btn):
                assert b.width() >= b.sizeHint().width(), b.text()
            bar = p.lower.verticalScrollBar()
            bar.setValue(bar.maximum())                    # everything below the chain can be scrolled into view
            settle(qapp, 50)
            for k in p.knobs.values():
                p.lower.ensureWidgetVisible(k, 0, 0)
                settle(qapp, 20)
                assert k.visibleRegion().boundingRect().size() == k.size()
            assert p.lower.widget().width() <= p.lower.viewport().width()          # there is no sideways scroll bar
        finally:
            p.shutdown()
            p.close()


def test_no_window_size_makes_the_scroll_bar_flicker(qapp, monkeypatch):                           # noqa: F811
    """A scroll bar that takes width when it appears made Qt show and hide it without end; the app crashed (stack overflow)."""
    from gp100mods.app.editor_widgets import KnobGrid
    calls, real = [0], KnobGrid.relayout

    def counted(grid):
        calls[0] += 1
        assert calls[0] < 50
        real(grid)
    cat = model.catalog()
    most = max((e for f in range(len(cat.families)) for e in cat.effects(f)), key=lambda e: len(e.params))
    p = page_with(qapp, [(1, "EHX Big Muff '74", {}), (most.family, most.name, {})], size=(1000, 700))
    try:
        monkeypatch.setattr(KnobGrid, "relayout", counted)
        for block in p.patch.blocks[::-1]:
            p._select(p.patch.blocks.index(block))
            p._expression_toggled(block, block.effect.params[0], True)
            assert wait_for(lambda: bool(p.exp_knobs), qapp)
            for height in range(540, 860, 40):
                for width in range(800, 960, 9):
                    calls[0] = 0
                    p.resize(width, height)
                    qapp.processEvents()
        assert p.lower.verticalScrollBarPolicy() == Qt.ScrollBarAlwaysOn
        p.resize(1000, 700)
        settle(qapp, 50)
        assert p.exp_knobs[0].y() == p.exp_knobs[1].y()                            # side by side: the window is low
        p.resize(1000, 1100)
        settle(qapp, 50)
        assert p.exp_knobs[0].y() < p.exp_knobs[1].y()
        assert not p.lower.verticalScrollBar().isEnabled()                         # nothing to scroll: the theme hides it
    finally:
        p.shutdown()
        p.close()


def test_the_first_time_question_comes_back_until_it_is_answered(qapp):                             # noqa: F811
    settings = app_settings()
    settings.clear()
    for _ in range(2):
        p = open_page(qapp, Pedal(protocol=8))
        try:
            assert wait_for(lambda: hasattr(p, "_first_run") and p._first_run.isVisible(), qapp)
            p._first_run.reject()                          # closed with Esc
            assert not settings.value("editor/usb_mode_asked", False, type=bool)
        finally:
            p.shutdown()
            p.close()
    p = open_page(qapp, Pedal(protocol=8))
    try:
        assert wait_for(lambda: p._first_run.isVisible(), qapp)
        card = p._first_run
        p.fake.dead = True                                 # unplugged while the question is open
        p.knobs[0]._user_set(5)
        assert wait_for(lambda: not p.connected_ok, qapp)
        p.fake.dead = False
        assert wait_for(lambda: p.connected_ok, qapp)
        settle(qapp, 100)
        assert p._first_run is card                        # not a second one on top
        card.accept()
        assert settings.value("editor/usb_mode_asked", False, type=bool)
    finally:
        p.shutdown()
        p.close()


def test_settings_can_be_cancelled(qapp):                                                           # noqa: F811
    from PySide6.QtWidgets import QPushButton
    from gp100mods.app.settings_dialog import SettingsDialog
    d = SettingsDialog("auto")
    buttons = {b.text(): b for b in d.findChildren(QPushButton)}
    assert {"Save", "Cancel"} <= set(buttons) and "Done" not in buttons
    results = []
    d.finished.connect(results.append)
    d.show()
    buttons["Cancel"].click()
    d.show()
    buttons["Save"].click()
    assert results == [0, 1]
