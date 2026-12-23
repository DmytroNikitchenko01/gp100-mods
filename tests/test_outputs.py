"""The two sets of output settings (jacks and headphones): the protocol, and the window that changes them."""
import struct

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QPushButton  # noqa: E402

from fake_og import FakeOg  # noqa: E402
from gp100mods.app.editor_page import EditorPage  # noqa: E402
from gp100mods.app.outputs_dialog import OutputsDialog  # noqa: E402
from gp100mods.editor import protocol as P  # noqa: E402
from test_editor_gui import qapp, wait_for  # noqa: E402,F401
from test_editor_sync import Pedal, settle  # noqa: E402


def values(fake, which):
    return [round(v, 2) for v in fake.outputs[which]]


def test_protocol_reads_changes_and_selects_a_set():
    fake = FakeOg()
    fake.protocol = 10
    client = P.Client(fake)
    assert client.status()["output"] == P.JACKS
    fake.outputs[P.JACKS][P.OUT_NO_CAB_LEFT] = 1
    first = client.output(P.PHONES)                                   # there is no set for the headphones yet: what they would get
    assert not first["both"] and first["playing"] == P.JACKS and first["values"][P.OUT_NO_CAB_LEFT] == 0
    assert client.set_output(P.PHONES, P.OUT_VOLUME, 500) == 99       # the pedal clamps
    state = client.output()
    assert (state["set"], state["both"], state["values"][P.OUT_VOLUME]) == (P.JACKS, True, 50)
    client.select_output(P.PHONES)
    state = client.output()
    assert (state["set"], state["playing"], state["values"][P.OUT_VOLUME]) == (P.PHONES, P.PHONES, 99)
    assert client.status()["output"] == P.PHONES and len(state["values"]) == P.OUTPUT_VALUES
    with pytest.raises(P.PedalError):
        client.set_output(P.JACKS, P.OUTPUT_VALUES, 0)


def test_protocol_of_an_older_pedal():
    fake = FakeOg()
    fake.protocol = 9
    assert P.Client(fake).status()["output"] is None


@pytest.fixture
def window(qapp):                                                                                   # noqa: F811
    fake = Pedal(protocol=10)
    fake.saved_limits = (76, 65, True)
    fake.outputs[P.JACKS][P.OUT_NO_CAB_LEFT] = 1
    page = EditorPage(connector=fake.connector)
    page.resize(800, 540)
    page.show()
    assert wait_for(lambda: page.patch is not None and page.names, qapp)
    dialog = OutputsDialog(page)
    dialog.show()
    assert wait_for(lambda: dialog.which is not None, qapp)
    yield fake, page, dialog
    dialog.close()
    page.shutdown()
    page.close()


def test_window_shows_and_changes_the_set_that_plays(window, qapp):                                 # noqa: F811
    fake, page, dialog = window
    control = {index: c for index, (c, _, _) in dialog.controls.items()}
    assert len(control) == P.OUTPUT_VALUES                            # every value of a set has its control
    assert page.output_btn.text() == "Output: Jacks…" and dialog.group.button(P.JACKS).isChecked()
    assert control[P.OUT_NO_CAB_LEFT].text() == "Off" and control[P.OUT_NO_CAB_RIGHT].text() == "On"
    assert control[P.EQ_LOW_CUT].text() == "Off" == control[P.EQ_HIGH_CUT].text()

    control[P.OUT_VOLUME]._user_set(70)
    control[P.OUT_BALANCE]._user_set(3.5)
    assert control[P.OUT_BALANCE].text() == "R+3.5"
    control[P.EQ_ENABLED].click()
    control[P.EQ_BANDS + 1].setValue(1.4)
    assert wait_for(lambda: values(fake, P.JACKS)[P.EQ_BANDS + 1] == 1.4, qapp)
    assert values(fake, P.JACKS)[:7] == [1, 0, 0, 0, 7, 70, 1] and fake.outputs[P.PHONES] is None

    dialog.group.button(P.PHONES).click()
    assert wait_for(lambda: dialog.which == P.PHONES, qapp)
    assert fake.output == P.PHONES and control[P.OUT_NO_CAB_LEFT].text() == "On" and control[P.OUT_VOLUME].value() == 70
    control[P.OUT_VOLUME]._user_set(30)
    control[P.OUT_LEFT]._user_set(1)
    control[P.EQ_LOW_CUT].setValue(80)
    control[P.EQ_BANDS + 2]._user_set(-6)
    assert wait_for(lambda: values(fake, P.PHONES)[P.EQ_BANDS + 2] == -6, qapp)
    assert values(fake, P.PHONES)[2] == 1 and values(fake, P.PHONES)[P.OUT_VOLUME] == 30 and values(fake, P.JACKS)[P.OUT_VOLUME] == 70
    dialog.flat_btn.click()
    assert wait_for(lambda: values(fake, P.PHONES)[P.EQ_LOW_CUT] == 19 and values(fake, P.PHONES)[P.EQ_BANDS + 2] == 0, qapp)     # one by one
    assert control[P.EQ_BANDS + 2].value() == 0
    assert wait_for(lambda: page.output_btn.text() == "Output: Phones…", qapp)
    assert not page.modified                                          # nothing of this belongs to the preset


def test_window_follows_the_pedal(window, qapp):                                                    # noqa: F811
    fake, page, dialog = window
    fake.outputs[P.JACKS][P.OUT_VOLUME] = 12                          # the pedal's own volume knob
    assert wait_for(lambda: dialog.controls[P.OUT_VOLUME][0].value() == 12, qapp)
    fake.outputs[P.PHONES], fake.output = list(fake.outputs[P.JACKS]), P.PHONES                      # EXIT held on the pedal
    assert wait_for(lambda: dialog.group.button(P.PHONES).isChecked() and dialog.which == P.PHONES, qapp)
    # a change that was on its way goes to the set it was made for
    knob = dialog.controls[P.OUT_VOLUME][0]
    knob._user_set(40)
    dialog.group.button(P.JACKS).click()
    assert wait_for(lambda: dialog.which == P.JACKS, qapp)
    assert values(fake, P.PHONES)[P.OUT_VOLUME] == 40 and values(fake, P.JACKS)[P.OUT_VOLUME] == 12 and knob.value() == 12


def test_a_slow_pedal_never_turns_a_knob_back(window, qapp):                                        # noqa: F811
    fake, page, dialog = window
    fake.delay = 0.03
    knob, seen = dialog.controls[P.OUT_VOLUME][0], []
    for v in range(51, 81):
        knob._user_set(v)
        settle(qapp, 25)
        seen.append(knob.value() == v)
    assert all(seen) and wait_for(lambda: values(fake, P.JACKS)[P.OUT_VOLUME] == 80, qapp)
    settle(qapp, 900)
    assert knob.value() == 80


def test_a_refusal_and_a_lost_pedal(window, qapp):                                                  # noqa: F811
    fake, page, dialog = window
    fake.refuse = {P.SET_OUTPUT: 8}
    knob = dialog.controls[P.OUT_VOLUME][0]
    knob._user_set(90)
    assert wait_for(lambda: "refused" in dialog.status.text(), qapp)
    assert wait_for(lambda: knob.value() == 50, qapp)                 # what the pedal really has
    fake.refuse, fake.dead = {}, True
    assert wait_for(lambda: not dialog.content.isEnabled(), qapp)
    knob._user_set(60)                                                # nowhere to send it
    fake.dead = False
    page._try_connect()
    assert wait_for(lambda: dialog.content.isEnabled(), qapp) and knob.value() == 50


def test_nothing_is_cut_off_and_enter_presses_no_button(window, qapp):                              # noqa: F811
    _, page, dialog = window
    for b in (page.captures_btn, page.cabs_btn, page.output_btn, page.discard_btn, page.save_as_btn, page.save_btn):
        assert b.width() >= b.sizeHint().width(), b.text()
    assert not any(b.autoDefault() for b in dialog.findChildren(QPushButton))
    for control, _, _ in dialog.controls.values():
        assert control.visibleRegion().boundingRect().size() == control.size(), control.accessibleName()
        assert control.accessibleName()
    boxes = [c for c, _, _ in dialog.controls.values()]
    for a in boxes:
        for b in boxes:
            assert a is b or not a.geometry().intersects(b.geometry()) or a.parent() is not b.parent()


def test_the_cut_box_has_an_off_end(qapp):                                                          # noqa: F811
    from gp100mods.app.outputs_dialog import CutBox
    low, high = CutBox(19, 20000, 19), CutBox(20, 20001, 20001)
    low.setValue(19)
    high.setValue(20001)
    assert (low.text(), high.text()) == ("Off", "Off")
    low.stepBy(1)
    high.stepBy(-1)
    assert (low.value(), high.value()) == (20, 20000)
    for box in (low, high):
        box.lineEdit().setText("off")
        box.interpretText()
        assert box.value() == box.off
        box.lineEdit().setText("440 Hz")
        box.interpretText()
        assert box.value() == 440


def test_an_old_firmware_has_no_output_window(qapp):                                                # noqa: F811
    fake = Pedal(protocol=9)
    page = EditorPage(connector=fake.connector)
    page.show()
    assert wait_for(lambda: page.patch is not None, qapp)
    assert not page.output_btn.isEnabled() and "newest OpenGP100" in page.output_btn.toolTip() and page.output_btn.text() == "Output…"
    assert not any(P.READ_OUTPUT <= address <= P.SELECT_OUTPUT for address, _, _ in fake.calls)
    page.shutdown()
    page.close()


def test_the_values_keep_their_places():
    """The numbers of the values are the protocol: these are the ones of the firmware (settings_record.h, vendor_sysex_global.h)."""
    assert (P.OUT_NO_CAB_LEFT, P.OUT_NO_CAB_RIGHT, P.OUT_LEFT, P.OUT_RIGHT, P.OUT_BALANCE, P.OUT_VOLUME) == (0, 1, 2, 3, 4, 5)
    assert (P.EQ_ENABLED, P.EQ_LOW_CUT, P.EQ_HIGH_CUT, P.EQ_BANDS, P.OUTPUT_VALUES) == (6, 7, 8, 9, 21)
    assert all(b < 0x80 for a in (P.READ_OUTPUT, P.SET_OUTPUT, P.SELECT_OUTPUT) for b in struct.pack(">I", a))
