"""The expression pedal moves the sound and not the preset: the Editor asks where it stands and shows the knob there."""
import struct

import pytest

from gp100mods.editor import model
from gp100mods.editor import protocol as P

pytest.importorskip("PySide6")
from fake_og import FakeOg                                                     # noqa: E402
from test_editor_gui import qapp, wait_for                                     # noqa: E402,F401


def test_the_way_of_the_pedal_is_the_firmwares():
    stands = {"now": 0, "heel": 10, "toe": 200}
    for now, position in ((0, 0), (13, 0), (14, 1), (106, 126), (200, 255), (255, 255)):      # 3 above the heel it begins to move
        assert model.pedal_way(stands | {"now": now}) * 255 == pytest.approx(position)
    assert model.pedal_way({"now": 5, "heel": 100, "toe": 102}) is None


def test_a_linked_knob_with_few_steps_goes_from_step_to_step():
    knob = type("Param", (), {"min": 0.0, "max": 5.0})
    assert model.pedal_value(model.Expression(0, 0, 0.0, 5.0), .5, knob) == 3.0               # roundf: away from zero
    knob.max = 99.0
    assert model.pedal_value(model.Expression(0, 0, 99.0, 0.0), .25, knob) == pytest.approx(74.25)


@pytest.fixture
def page(qapp):                                                                # noqa: F811
    from gp100mods.app.editor_page import EditorPage
    from gp100mods.app.widgets import app_settings
    app_settings().setValue("editor/usb_mode_asked", True)                      # no window in front: then nobody asks for the pedal
    fake = FakeOg()
    fake.protocol, fake.notices = P.NOTICE_PROTOCOL, True
    fake.stored += [bytes(fake.record)] * (198 - len(fake.stored))
    page = EditorPage(connector=fake.connector)
    page.fake = fake
    page.show()
    assert wait_for(lambda: page.patch is not None and page.notices, qapp)
    yield page
    page.shutdown()


def _toe_switch(fake, knobs):
    struct.pack_into("<H", fake.record, model.PEDAL_MOVES_AT, knobs)
    fake.changed_by_hand()


def test_the_knob_follows_the_pedal_and_the_preset_does_not_change(page, qapp):       # noqa: F811
    fake, block = page.fake, page.patch.blocks[page.selected]
    param, other = block.effect.params[:2]
    asked = lambda: sum(c[0] == P.READ_PEDAL for c in fake.calls)              # noqa: E731
    page._expression_toggled(block, param, True)
    assert wait_for(lambda: page.patch.links, qapp)
    block, knob, own = page.patch.blocks[page.selected], page.knobs[param.index], page.knobs[param.index].value()
    assert "volume" in page.exp_row.now.text() and param.name in page.exp_row.now.text()      # as the firmware leaves a new link
    assert knob.live is None and not asked()
    _toe_switch(fake, 1)
    for now, value in ((10, param.min), (200, param.max)):
        fake.pedal[0] = now
        assert wait_for(lambda: page.knobs[param.index].live == value, qapp)
        assert page.exp_row.now.text() == f"Now: {knob.text(value)}"
    assert page.knobs[param.index].value() == own == block.value(param) and page.knobs[other.index].live is None
    page.exp_knobs[1].set_value(param.max - 9)
    page.exp_knobs[1].valueChanged.emit(param.max - 9)                         # another toe value counts at once
    assert page.knobs[param.index].live == param.max - 9
    page.grab()
    _toe_switch(fake, 0)
    assert wait_for(lambda: page.knobs[param.index].live is None and "volume" in page.exp_row.now.text(), qapp)
    assert wait_for(lambda: not page.pedal_timer.isActive(), qapp)
    before = asked()
    wait_for(lambda: False, qapp, 300)
    assert asked() == before                                                   # nothing to show: nobody asks


def test_the_pedal_is_switched_between_volume_and_knob(page, qapp):            # noqa: F811
    fake, block = page.fake, page.patch.blocks[page.selected]
    assert "Volume" in page.pedal_btn.text()
    page._pedal_moves(True)                                                    # no knob is linked: nothing to switch to
    assert not page.patch.pedal_on_knobs
    page._expression_toggled(block, block.effect.params[0], True)
    assert wait_for(lambda: page.patch.links, qapp)
    page.exp_row.now.linkActivated.emit("knobs")
    assert wait_for(lambda: page.patch.pedal_on_knobs and block.effect.params[0].name in page.pedal_btn.text(), qapp)
    cc = [c for c in fake.calls if c[0] == "cc"]
    assert cc == [("cc", 11, 127), ("cc", 13, 127)]                            # the volume first: a heel that is down would leave silence
    page._pedal_moves(False)
    assert wait_for(lambda: not page.patch.pedal_on_knobs and "Volume" in page.pedal_btn.text(), qapp)
    assert [c for c in fake.calls if c[0] == "cc"][2:] == [("cc", 13, 0)]


def test_two_control_changes_leave_in_one_piece():
    sent = []
    midi = type("Midi", (), {"send": lambda self, data: sent.append(data)})()
    transport = P.MidiTransport.__new__(P.MidiTransport)
    transport.midi = midi
    transport.control_changes((11, 127), (13, 127))
    transport.control_change(69, 0)
    assert sent == [bytes([0xB0, 11, 127, 0xB0, 13, 127]), bytes([0xB0, 69, 0])]


def test_the_footswitch_mode_is_shown_and_changed(page, qapp):                 # noqa: F811
    fake = page.fake
    fake.settings["stomp"] = 0
    fake.changed_by_hand()                                                     # + was held on the pedal
    assert wait_for(lambda: page.foot_mode == 0 and "presets" in page.foot_btn.text() and not page.fs_overview.works, qapp)
    page._set_foot_mode(2)
    assert page.foot_mode == 2 and "Momentary" in page.foot_btn.text()
    page._on_menu({"stomp": 0})                                                # read before the change
    assert page.foot_mode == 2
    assert wait_for(lambda: fake.settings["stomp"] == 2 and not page.foot_sent, qapp) and page.foot_mode == 2 and page.fs_overview.works
    fake.settings["stomp"] = 1
    fake.changed_by_hand()
    assert wait_for(lambda: page.foot_mode == 1, qapp)
