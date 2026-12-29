"""The Editor and the pedal stay in agreement: edits on their way, refusals, footswitches, lost connections, leaving the page."""
import struct
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QPoint, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from fake_og import FakeOg, make_record  # noqa: E402
from gp100mods import fxbuilder as fx  # noqa: E402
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


def test_a_foot_on_the_pedal_shows_at_once(page, qapp):                                            # noqa: F811
    tile, asked = page.chain.tiles[0], []
    settle(qapp, 500)
    for on in (False, True, False):
        page.fake.record[model.BLOCK_START + model.BLOCK_SIZE * page.patch.blocks[0].id + 1] ^= 1
        began = time.monotonic()
        assert wait_for(lambda: tile.switch.isChecked() == on, qapp, 1500)
        assert time.monotonic() - began < .6                                                      # it was up to a second
    page.knobs[0]._user_set(40)                                                                   # an edit of our own: soon it listens again
    assert wait_for(lambda: not page.sent and not page.pending, qapp)
    page.fake.turn(0, 0, 33)
    began = time.monotonic()
    assert wait_for(lambda: page.knobs[0].value() == 33, qapp) and time.monotonic() - began < 1.2


def test_a_slow_pedal_is_asked_less_often(page, qapp):                                             # noqa: F811
    settle(qapp, 400)
    page.poll_sent, page.poll_next = time.monotonic() - .2, 0.0                                   # this answer took 200 ms
    page._on_state_poll(bytes(page.fake.record), {"position": page.position, "modified": page.modified, "blocks": 2, "output": None})
    assert .5 < page.poll_next - time.monotonic() < .7


def test_a_preset_change_between_two_pieces_is_read_again(page, qapp):                             # noqa: F811
    from gp100mods.app.editor_worker import EditorWorker
    from fake_og import FakeOg
    from gp100mods.editor.protocol import Client
    fake = FakeOg()
    fake.stored[1] = bytearray(fake.stored[0]); fake.stored[1][2:14] = b"SECOND".ljust(12, b"\0")
    worker, got, asked = EditorWorker(lambda: None), [], []
    worker.client = Client(fake)
    worker.stateLoaded.connect(lambda record, status: got.append((record, status)))
    worker.poll_state()
    plain = worker.client._call

    def call(address, *rest):
        asked.append(address)
        if len(asked) == 5:
            fake.position, fake.record = 1, bytearray(fake.stored[1])
        return plain(address, *rest)
    worker.client._call = call
    worker.poll_state()
    assert got[-1][1]["position"] == 1 and got[-1][0] == bytes(fake.stored[1])


def test_changing_the_tempo_does_not_write_back_old_values(page, qapp):                             # noqa: F811
    page.fake.record[0x274], page.fake.record[2:6] = 80, b"NEW\0"
    quiet(page)
    assert wait_for(lambda: page.level_spin.value() == 80, qapp)
    page.tempo_spin.setValue(150)
    assert wait_for(lambda: struct.unpack_from("<H", page.fake.record, 0x272)[0] == 150, qapp)
    assert page.fake.record[0x274] == 80 and bytes(page.fake.record[2:6]) == b"NEW\0"


def test_an_action_meant_for_another_preset_is_not_done(page, qapp):                                # noqa: F811
    two = bytes(page.fake.stored[1])
    page.state_timer.stop()                                # the window does not look what plays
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
    pedal, state, went = Pedal(), ["The pedal runs Valeton's firmware. Live editing needs OpenGP100: install it on Firmware → Update pedal."], []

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
    page._remove_block(2)
    assert wait_for(lambda: page.message.text().startswith("Removed "), qapp) and page.undo_btn.isEnabled()
    assert len(page.patch.blocks) == 2 and page.patch.expression is None
    if way == "button":
        page.undo_btn.click()
    else:
        QTest.keyClick(page, Qt.Key_Z, Qt.ControlModifier)
    assert wait_for(lambda: page.fake.record[15] == 3 and not page.stepping, qapp)     # the effect comes first, then its settings
    after = model.parse_record(bytes(page.fake.record), page.cat)
    assert after.blocks == before.blocks and after.expression == before.expression
    assert wait_for(page.redo_btn.isEnabled, qapp)


def test_undo_is_not_offered_in_another_preset(page, qapp):                                         # noqa: F811
    page._remove_block(0)
    assert wait_for(lambda: page.undo_btn.isEnabled(), qapp)
    page._recall.emit(1)
    assert wait_for(lambda: page.position == 1, qapp)
    assert not page.undo_btn.isEnabled() and not page.message.text()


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
    most = max((e for f in range(len(cat.families)) for e in cat.effects(f) if not e.extra), key=lambda e: len(e.params))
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


# ---------------------------------------------------------------- user effects (effect builder) in the preset
def recipe_blob(path) -> bytes:
    return fx.compile_recipe(fx.load_ogfx(path))


HARM_TREM = fx.recipes_dir() / "harm_trem.ogfx"
CHORUS = Path(__file__).parent / "data" / "chorus.ogfx"


def user_fx_page(qapp, slot0=None):
    """A preset of a booster and the effect in user slot 1, which holds `slot0` (None: nothing yet)."""
    cat = model.catalog()
    user = (6, P.FXSLOT_BASE_ID, True, {0: 4, 1: 60, 2: 50, 3: 50})
    pedal = Pedal([make_record("ONE", chain_of(cat, (1, "EHX Big Muff '74")) + [user])] + [bytes(model.RECORD_BYTES)] * 98, protocol=P.FX_SLOT_PROTOCOL)
    pedal.fx_slots[0] = slot0
    p = open_page(qapp, pedal)
    settle(qapp, 300)                                      # the slots have been read
    p._select(1)
    return p


def slot_changes(page, qapp, blob, name):
    """Slot 1 now holds `blob` and the page reads the slots again (as after Send or Delete in the Effect builder). Returns what was written."""
    n = len(page.fake.calls)
    page.fake.fx_slots[0] = blob
    page._loadFx.emit()
    assert wait_for(lambda: page.cat.by_id(6, P.FXSLOT_BASE_ID).name == name, qapp)
    settle(qapp, 200)
    return [c for c in page.fake.calls[n:] if c[1] == P.WRITE]


def shows(page):
    block = page.patch.blocks[1]
    return (block.effect.name, page.cat.label(block.effect) in page.chain.tiles[1].toolTip(), page.effect_combo.currentText(),
            [k.name for k in page.knobs.values()])


def kept(page):
    """The effect of the user block in every state kept for Undo, and in what was copied."""
    states = [page.history.now, *page.history.undo, *page.history.redo]
    return {p.blocks[1].effect.name for p in states} | {b.effect.name for b, _ in page.clipboard}


def test_a_preset_with_a_user_effect_shows_its_name_and_knobs(qapp):                                # noqa: F811
    page = user_fx_page(qapp, recipe_blob(HARM_TREM))              # the preset is read before the slots are
    assert shows(page) == ("Harm Trem", True, "Harm Trem", ["Rate", "Depth", "Tone", "VOL"])
    assert page.knobs[1].value() == 60 and not page.modified and not page.save_btn.isEnabled() and not page.undo_btn.isEnabled()
    assert kept(page) == {"Harm Trem"}
    page.shutdown(); page.close()


def test_user_effects_read_after_an_unsaved_edit_lose_nothing(qapp):                                # noqa: F811
    page = user_fx_page(qapp)
    assert shows(page)[0] == "(empty)"
    page._copy(1)
    page.chain.tiles[1].switch.click()                             # an edit of that very block, then one of the other
    assert wait_for(lambda: not page.patch.blocks[1].enabled and len(page.history.undo) == 1, qapp)
    page._select(0)
    page.knobs[0]._user_set(20)
    assert wait_for(lambda: len(page.history.undo) == 2 and not page.sent, qapp)
    page._select(1)
    assert slot_changes(page, qapp, recipe_blob(HARM_TREM), "Harm Trem") == []
    assert shows(page) == ("Harm Trem", True, "Harm Trem", ["Rate", "Depth", "Tone", "VOL"])
    assert page.selected == 1 and not page.patch.blocks[1].enabled and page.patch.blocks[0].values[0] == 20
    assert page.modified and "Unsaved" in page.state_label.text() and len(page.history.undo) == 2 and kept(page) == {"Harm Trem"}
    page.undo_btn.click()
    assert wait_for(lambda: len(page.history.undo) == 1 and not page.stepping, qapp)
    page.undo_btn.click()
    assert wait_for(lambda: not page.history.undo and not page.stepping, qapp)
    assert page.patch.blocks[1].enabled and page.patch.blocks[0].values[0] != 20 and shows(page)[0] == "Harm Trem"
    page.shutdown(); page.close()


def test_user_effects_read_while_the_saved_version_plays_keep_the_comparison(qapp):                 # noqa: F811
    page = user_fx_page(qapp)
    page._select(0)
    page.knobs[0]._user_set(20)
    assert wait_for(lambda: page.history.undo and not page.sent, qapp)
    page.compare_btn.click()
    assert wait_for(lambda: page.comparing and not page.stepping, qapp)
    assert slot_changes(page, qapp, recipe_blob(HARM_TREM), "Harm Trem") == []
    page._note()                                                   # the saved version has more knobs now: that is no edit of it
    assert page.comparing and len(page.history.undo) == 1
    page.compare_btn.click()
    assert wait_for(lambda: not page.comparing and not page.stepping, qapp)
    assert page.patch.blocks[0].values[0] == 20
    page.shutdown(); page.close()


def test_a_user_slot_overwritten_or_emptied_under_the_open_preset(qapp):                            # noqa: F811
    page = user_fx_page(qapp, recipe_blob(HARM_TREM))
    page.chain.tiles[1].switch.click()
    assert wait_for(lambda: page.history.undo and not page.sent, qapp)
    page._copy(1)
    chorus = fx.load_ogfx(CHORUS)
    assert slot_changes(page, qapp, recipe_blob(CHORUS), chorus["name"]) == []
    assert shows(page) == (chorus["name"], True, chorus["name"], [c["name"] for c in chorus["controls"]])
    assert page.selected == 1 and page.modified and len(page.history.undo) == 1 and kept(page) == {chorus["name"]}
    assert slot_changes(page, qapp, None, "(empty)") == []
    assert shows(page) == ("(empty)", True, "(empty)", ["-"])
    assert page.selected == 1 and page.modified and len(page.history.undo) == 1 and kept(page) == {"(empty)"}
    page.shutdown(); page.close()
