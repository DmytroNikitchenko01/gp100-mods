"""Protocol 15: the expression pedal's calibration, the Looper, the order of the presets and a factory reset from the computer."""
import struct

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QMenu, QMessageBox  # noqa: E402

from fake_og import FakeOg, make_record  # noqa: E402
from gp100mods.app import expression_dialog as X  # noqa: E402
from gp100mods.app.editor_page import EditorPage  # noqa: E402
from gp100mods.app.expression_dialog import ExpressionDialog  # noqa: E402
from gp100mods.app.looper_dialog import LOOPER  # noqa: E402
from gp100mods.app.preset_marks import Nameless, PresetMarks  # noqa: E402
from gp100mods.editor import model, preset_file, protocol as P  # noqa: E402
from gp100mods.editor.history import key  # noqa: E402
from test_editor_gui import qapp, wait_for  # noqa: E402,F401
from test_editor_sync import Pedal  # noqa: E402

NAMES = ("ONE", "TWO", "THREE", "FOUR", "FIVE")


def presets():
    amp = model.catalog().effects(2)[0]
    return [make_record(n, [(2, amp.id, True, {0: 50, 1: 50, 2: 50})]) for n in NAMES] + [bytes(model.RECORD_BYTES)] * 193


def fake(protocol=20):
    f = FakeOg(presets())
    f.protocol = protocol
    return f


# ---- the client
def test_addresses_and_settings_match_the_firmware():
    assert all(b < 0x80 for a in (P.READ_PEDAL, P.SET_CALIBRATION, P.READ_LOOPER, P.LOOPER_BUTTON, P.MOVE_PRESET) for b in struct.pack(">I", a))
    header = (P.__file__.replace("\\", "/").rsplit("/src/", 1)[0] + "/firmware/opengp100/sources/protocol/midi/sysex/vendor_sysex_og_edit.h")
    text = open(header, encoding="utf-8").read()
    for name in ("READ_PEDAL", "SET_CALIBRATION", "READ_LOOPER", "LOOPER_BUTTON", "MOVE_PRESET"):
        assert f"GP100_OG_EDIT_{name} UINT32_C(0x{getattr(P, name):08x})" in text
    # one id, one meaning: the pedal's list and the app's, place by place
    listed = text[text.index("typedef enum gp100_og_edit_setting {"):text.index("} gp100_og_edit_setting_t;")]
    ids = [line.strip().split(",")[0].split()[0] for line in listed.splitlines() if line.strip().startswith("GP100_OG_EDIT_SETTING_")]
    pedal = dict(usb_left="USB_RECORD_LEFT", usb_right="USB_RECORD_RIGHT", usb_record_db="USB_RECORD_LEVEL", usb_monitor_db="USB_MONITOR_LEVEL",
                 input_db="INPUT_LEVEL", stomp="FOOTSWITCH_MODE", tap_pre="TAP_PRE", tap_mod="TAP_MODULATION", tap_delay="TAP_DELAY",
                 global_tempo="TEMPO_SOURCE", global_bpm="GLOBAL_BPM", limiter="LIMITER", limiter_threshold="LIMITER_THRESHOLD",
                 limiter_ceiling="LIMITER_CEILING", limiter_release="LIMITER_RELEASE", quick_remove="QUICK_REMOVE",
                 no_unsaved_warning="NO_UNSAVED_WARNING", count_in="COUNT_IN", after_rec="AFTER_REC", loop_sync="LOOP_SYNC",
                 click_first="CLICK_FIRST", click_other="CLICK_OTHER", click_volume="CLICK_VOLUME", loop_record="LOOPER_RECORD_LEVEL",
                 loop_play="LOOPER_PLAY_LEVEL", loop_before="LOOPER_POSITION", loop_no_drums="LOOPER_DRUMS_OUT", loop_bar="LOOPER_DRUM_BAR",
                 drums_follow="DRUM_FROM_PRESET")
    assert ids == [f"GP100_OG_EDIT_SETTING_{pedal[name]}" for name in P.SETTINGS] + ["GP100_OG_EDIT_SETTING_COUNT"]
    assert len({pedal[name] for name in P.SETTINGS}) == len(P.SETTINGS) == len(pedal)


def test_client_calibrates():
    f = fake()
    client = P.Client(f)
    assert client.pedal() == {"now": 90, "peak": 90, "heel": 10, "toe": 200, "switch": 215}
    client.calibrate(12, 180, 221)
    assert f.pedal[2:] == [12, 180, 201]
    for wrong in ((100, 100, 200), (180, 12, 221), (10, 200, 200)):
        with pytest.raises(P.PedalError):
            client.calibrate(*wrong)
    assert f.pedal[2:] == [12, 180, 201]


@pytest.mark.parametrize("source, target", [(0, 4), (4, 0), (1, 2), (2, 1)])
def test_client_moves_a_preset(source, target):
    f = fake()
    f.position, f.record = 2, bytearray(f.stored[2])
    wanted = list(NAMES)
    wanted.insert(target, wanted.pop(source))
    P.Client(f).move_preset(source, target)
    assert P.Client(f).names(0, 5) == wanted and f.position == wanted.index("THREE")
    assert [model.moved_position(i, source, target) for i in range(5)] == [wanted.index(n) for n in NAMES]


def test_a_move_the_pedal_did_not_store_is_told(monkeypatch):
    f = fake()
    monkeypatch.setattr(f, "_remote", lambda address, raw: bytes([0]))
    monkeypatch.setattr(P.time, "monotonic", iter(range(99)).__next__)
    with pytest.raises(P.PedalError, match="stor"):
        P.Client(f).move_preset(0, 3)


def test_several_go_together_with_as_few_moves_as_possible():
    import random
    dice = random.Random(1)
    for _ in range(300):
        n = dice.randint(1, 12)
        rows = sorted(dice.sample(range(n), dice.randint(1, n)))
        start = dice.randint(0, n - len(rows))
        now = list(range(n))
        moves = model.moves_together(n, rows, start)
        for source, target in moves:
            now.insert(target, now.pop(source))
        assert now[start:start + len(rows)] == rows and [x for x in now if x not in rows] == [x for x in range(n) if x not in rows]
        assert len(moves) <= min(len(rows), n - len(rows))
    assert model.moves_together(198, range(10, 40), 9) == [(9, 39)]                                 # thirty go up by one: one move
    assert model.moves_together(5, [1, 2], 1) == []


def test_a_refusal_in_the_middle_tells_what_was_moved(monkeypatch):
    f, done = fake(), []
    real, calls = f._remote, []

    def remote(address, raw):
        calls.append(raw)
        return real(address, raw) if len(calls) < 2 else bytes([1])
    monkeypatch.setattr(f, "_remote", remote)
    with pytest.raises(P.PedalError):
        P.Client(f).move_presets([(4, 0), (3, 1)], done.append)
    assert done == [(4, 0)] and P.Client(f).names(0, 5) == [NAMES[4], *NAMES[:4]]


def test_older_firmware_tells_the_settings_it_has():
    old, new = P.Client(fake(14)).settings(), P.Client(fake(22)).settings()
    assert "loop_record" not in old and len(old) == 17 and len(new) == len(P.SETTINGS)
    assert list(P.Client(fake(21)).settings()) == P.SETTINGS_20


@pytest.mark.parametrize("his", [15, 16])
def test_the_authors_firmware_counts_otherwise(his):
    """His 15 has everything that ours calls 20, with the settings in the new order; the version at the end of HELLO tells it."""
    f = fake(20)
    f.authors, f.version = his, "0.6.2"
    client = P.Client(f)
    assert client.hello()["protocol"] == P.REMOTE_PROTOCOL and client.hello()["firmware"] == "0.6.2"
    f.settings["click_volume"] = 150
    assert client.settings()["click_volume"] == 150
    client.set_setting("loop_sync", 2)
    assert f.settings["loop_sync"] == 2 and f.settings["loop_play"] == 0
    f.authors, f.protocol = False, 16                              # ours of that number does not tell its version
    assert "firmware" not in client.hello() and client.hello()["protocol"] == 16


def test_marks_go_with_a_moved_preset(qapp):                                                        # noqa: F811
    marks, nameless = PresetMarks(), Nameless()
    marks.slots, nameless.slots = {0: {"name": "A", "star": True, "tags": []}, 3: {"name": "A", "star": False, "tags": ["x"]}}, {1}
    marks.moved(0, 3)
    nameless.moved(0, 3)
    assert marks.star(3) and marks.tags(2) == ["x"] and nameless.slots == {0}
    marks.slots = {}
    marks._store()
    nameless.moved(0, 0)
    nameless.note(0, False)


def test_where_the_pedals_volume_sits_goes_into_a_file_and_counts_as_a_change():
    record = bytearray(presets()[0])
    after = model.parse_record(record)
    struct.pack_into("<H", record, model.VOLUME_BEFORE_AT, 1)
    before = model.parse_record(record)
    assert before.volume_before and not after.volume_before and key(before) != key(after)
    for patch in (before, after):
        assert preset_file.load(preset_file.dump(patch))[0].volume_before == patch.volume_before


# ---- the windows
@pytest.fixture
def opened(qapp):                                                                                   # noqa: F811
    f = Pedal(presets(), protocol=20)
    f.saved_limits = (76, 65, True)
    page = EditorPage(connector=f.connector)
    page.resize(900, 640)
    page.show()
    assert wait_for(lambda: page.patch is not None and page.names, qapp)
    yield f, page
    page.shutdown()
    page.close()


def test_calibration_step_by_step(opened, qapp):                                                    # noqa: F811
    f, page = opened
    f.pedal[0] = 7
    d = ExpressionDialog(page)
    d.show()
    assert wait_for(lambda: d.state is not None and d.state["now"] == 7, qapp)
    d.next.click()
    assert d.step == X.TOE and d.taken == [7]
    d.next.click()                                                    # not moved: it stays and says so
    assert d.step == X.TOE and d.note.text()
    f.pedal[0] = 190
    assert wait_for(lambda: d.state["now"] == 190, qapp)
    d.next.click()
    assert d.step == X.PRESS and not d.note.text()
    d.next.click()                                                    # not pressed yet
    assert d.step == X.PRESS and d.note.text() and f.pedal[2:] == [10, 200, 215]
    f.pedal[1] = 230                                                  # a short press between two questions
    assert wait_for(lambda: d.peak == 230, qapp)
    f.pedal[0] = 60                                                   # let go: the press still counts
    assert wait_for(lambda: d.state["now"] == 60, qapp)
    d.next.click()
    assert wait_for(lambda: d.step == X.DONE, qapp)
    assert f.pedal[2:] == [7, 190, 210]
    d.grab()
    d.next.click()
    assert not d.isVisible() and not d.timer.isActive()


def test_looper_window(opened, qapp):                                                               # noqa: F811
    f, page = opened
    assert page.looper_btn.isEnabled()
    page.looper_btn.click()
    d = page._looper_window
    assert wait_for(lambda: d.state is not None and d.values, qapp)
    assert d.record.isEnabled() and not d.clear.isEnabled() and LOOPER in page._wanted_by
    d.record.click()
    assert wait_for(lambda: d.state["state"] == P.LOOP_RECORD, qapp)
    f.loop.update(flags=1, beat=2)
    assert wait_for(lambda: "2" in d.what.text() and "4" in d.what.text(), qapp)
    f.loop.update(flags=0, beat=0, length=88200, at=44100)
    d.record.click()
    assert wait_for(lambda: d.state["state"] == P.LOOP_PLAY and d.time.text() == "0:01.0 / 0:02.0", qapp)
    d.grab()
    assert not d.undo.isEnabled()
    d.record.click()
    assert wait_for(lambda: d.state["state"] == P.LOOP_OVERDUB, qapp)
    d.record.click()
    assert wait_for(lambda: d.undo.isEnabled() and not d.state["undone"], qapp)
    word = d.undo.text()
    d.undo.click()
    assert wait_for(lambda: d.state["undone"] and d.undo.text() != word, qapp)
    d.undo.click()
    assert wait_for(lambda: not d.state["undone"] and d.undo.text() == word, qapp)
    d.stop.click()
    assert wait_for(lambda: d.state["state"] == P.LOOP_STOPPED and not d.stop.isEnabled(), qapp)
    d.rows["loop_play"].slider.setValue(33)
    d.rows["loop_no_drums"].toggle.click()
    assert wait_for(lambda: f.settings["loop_play"] == 33 and f.settings["loop_no_drums"] == int(not d.rows["loop_no_drums"].isChecked()), qapp)
    d.clear.click()
    assert wait_for(lambda: f.loop["length"] == 0 and d.state["state"] == P.LOOP_IDLE, qapp)
    page.looper_btn.click()                                           # one window only
    assert page._looper_window is d
    d.close()
    assert page._looper_window is None and LOOPER not in page._wanted_by


def test_dragging_a_preset_moves_it(opened, qapp):                                                  # noqa: F811
    f, page = opened
    page.preset_list.dropped([0], 0)                                    # onto itself: nothing
    page.preset_list.dropped([0], 1)
    assert not [c for c in f.calls if c[0] == P.MOVE_PRESET]
    page.labels.set_star(3, "FOUR", True)
    page.preset_list.dropped([3], 0)
    assert wait_for(lambda: page.names[:5] == ["FOUR", "ONE", "TWO", "THREE", "FIVE"], qapp)
    assert page.position == 1 and page.preset_list.currentRow() == 1 and page.patch.name == "ONE"
    assert page.labels.star(0) and not page.labels.star(3)
    assert not [c for c in f.calls if c[0] == P.RECALL], "the preset that plays is not loaded again"
    page.labels.set_star(0, "FOUR", False)
    QTest.keyClick(page.preset_list, Qt.Key_Down, Qt.AltModifier)
    assert wait_for(lambda: page.names[:3] == ["FOUR", "TWO", "ONE"] and page.position == 2, qapp)


def test_a_click_still_loads_a_preset(opened, qapp):                                                # noqa: F811
    f, page = opened
    view = page.preset_list
    where = view.visualItemRect(view.item(2)).center()
    QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, where)
    assert wait_for(lambda: page.position == 2 and page.patch.name == "THREE", qapp)
    assert view.gap_at(where + QPoint(0, 2)) == 3 and view.gap_at(view.visualItemRect(view.item(2)).topLeft() + QPoint(4, 1)) == 2


def test_volume_before_the_effects_and_back(opened, qapp):                                          # noqa: F811
    f, page = opened
    menu = QMenu(page)
    page._pedal_volume_action(menu)
    assert [a.isChecked() for a in menu.actions()[1:]] == [False, True, False]
    menu.actions()[3].trigger()                                                                     # like the guitar's knob
    assert wait_for(lambda: page.patch.volume_before, qapp)
    assert ("cc", 69, 0) in f.calls
    assert wait_for(lambda: page.history.undo, qapp)
    page._step(-1) if hasattr(page, "_step") else page.undo_btn.click()
    assert wait_for(lambda: not page.patch.volume_before and model.parse_record(bytes(f.record)).volume_before is False, qapp)


def test_chosen_presets_move_together(opened, qapp, monkeypatch):                                    # noqa: F811
    f, page = opened
    box, before = page.preset_list, list(page.names)
    n, playing = len(before), page.position
    choose = lambda *rows: [box.item(r).setSelected(r in rows) for r in range(n)]
    order = lambda *rows: [before[r] for r in rows]
    choose(1, 3)
    assert box.together(3) == [1, 3] and box.together(2) == [2]                                      # another one goes alone
    picture = box._picture(box.visualItemRect(box.item(1)), 2)
    assert not picture.isNull()
    box.dropped(box.together(3), 0)
    assert not box.may_move                                                                         # not again before the pedal is done
    rest = [r for r in range(n) if r not in (1, 3)]
    assert wait_for(lambda: page.names == order(1, 3, *rest), qapp) and box.may_move
    assert P.Client(f).names() == page.names and sorted(box.row(i) for i in box.selectedItems()) == [0, 1]
    assert page.position == f.position == [1, 3, *rest].index(playing)
    assert page.slot_badge.text() == f"P{page.position + 1:02d}"                                    # the number at the top follows too
    sent = len([c for c in f.calls if c[0] == P.MOVE_PRESET])
    box.dropped(box.together(0), 1)                                                                 # onto themselves: nothing
    assert box.may_move and len([c for c in f.calls if c[0] == P.MOVE_PRESET]) == sent
    monkeypatch.setattr("gp100mods.app.editor_page.QInputDialog.getInt", lambda *a: (n - 1, True))    # the menu: the last two slots
    page._ask_slot(0)
    assert wait_for(lambda: page.names == order(*rest, 1, 3), qapp)
    page.preset_list.item(0).setHidden(True)
    choose(0, 1, 2)
    assert box.together(1) == [1, 2]                                                                # what is not shown stays


def test_older_firmware_has_none_of_it(qapp):                                                       # noqa: F811
    f = Pedal(presets(), protocol=14)
    f.saved_limits = (76, 65, True)
    page = EditorPage(connector=f.connector)
    page.show()
    assert wait_for(lambda: page.patch is not None and page.names, qapp)
    assert not page.looper_btn.isEnabled() and not page.preset_list.may_move
    page._move_presets([0], 1)
    qapp.processEvents()
    assert not [c for c in f.calls if c[0] == P.MOVE_PRESET]
    page.shutdown()
    page.close()


@pytest.mark.parametrize("answer, erased", [("Erase everything", True), ("Back up first…", False), (None, False)])
def test_factory_reset_asks(opened, qapp, monkeypatch, answer, erased):                             # noqa: F811
    from types import SimpleNamespace

    from gp100mods.app.pedal_page import PedalPage
    f, editor = opened
    shown = []
    page = PedalPage(SimpleNamespace(computer=None, window=SimpleNamespace(show_page=shown.append)), editor)
    page.show()
    assert wait_for(lambda: page.values, qapp)

    def exec_(box):
        assert box.defaultButton() is box.escapeButton()
        box._answer = next((b for b in box.buttons() if b.text() == answer), box.escapeButton())
    monkeypatch.setattr(QMessageBox, "exec", exec_)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: box._answer)
    page._reset()
    if erased:
        assert wait_for(lambda: f.erased and not editor.connected_ok, qapp)
    else:
        qapp.processEvents()
        assert not f.erased and bool(shown) == (answer is not None)
    page.hide()
