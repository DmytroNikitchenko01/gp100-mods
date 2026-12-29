"""The pedal's tuner on the computer: the protocol, and the window that opens, shows and closes it."""
import struct

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QPushButton  # noqa: E402

from fake_og import FakeOg  # noqa: E402
from gp100mods.app.editor_page import EditorPage  # noqa: E402
from gp100mods.app.tuner_dialog import TunerDialog  # noqa: E402
from gp100mods.editor import protocol as P  # noqa: E402
from test_editor_gui import qapp, wait_for  # noqa: E402,F401
from test_editor_sync import Pedal  # noqa: E402


def test_note_names():
    assert [P.note_name(i) for i in (0, 7, 8, 24, 53, 92)] == [("E", 0), ("B", 0), ("C", 1), ("E", 2), ("A", 4), ("C", 8)]


def test_protocol():
    fake = FakeOg()
    fake.protocol = 12
    client = P.Client(fake)
    assert client.tunings() == [(name, notes) for name, notes in fake.TUNINGS]
    assert not client.tuner()["open"]
    with pytest.raises(P.PedalError):
        client.set_tuner(P.TUNER_TUNING, 1)                           # closed: nothing to set
    client.set_tuner(P.TUNER_OPEN, 1)
    client.set_tuner(P.TUNER_REFERENCE, 442)
    client.set_tuner(P.TUNER_TUNING, 2)
    client.set_tuner(P.TUNER_STRING, 1)
    fake.tuner.update(sounds=1, note=29, target=29, string=1, tuned=0b101, note_cents=-3.5, cents=-3.5)
    assert client.tuner() == {"open": True, "sounds": True, "note": 29, "target": 29, "string": 1, "chosen": 1, "tuning": 2, "output": 0,
                              "tuned": {0, 2}, "reference": 442, "note_cents": -3.5, "cents": -3.5, "capo": 0, "view": 0, "strum": []}
    assert all(b < 0x80 for a in (P.READ_TUNER, P.SET_TUNER, P.READ_TUNING) for b in struct.pack(">I", a))


@pytest.fixture
def window(qapp):                                                                                   # noqa: F811
    fake = Pedal(protocol=12)
    fake.saved_limits = (76, 65, True)
    page = EditorPage(connector=fake.connector)
    page.resize(800, 540)
    page.show()
    assert wait_for(lambda: page.patch is not None and page.names, qapp)
    dialog = TunerDialog(page)
    dialog.show()
    assert wait_for(lambda: dialog.state is not None, qapp)
    yield fake, page, dialog
    dialog.close()
    page.shutdown()
    page.close()


def test_window_opens_shows_and_closes_the_tuner(window, qapp):                                     # noqa: F811
    fake, page, dialog = window
    meter = dialog.meter
    assert fake.tuner["open"] == 1 and meter.hint == "Play a string" and not dialog.strings
    fake.tuner.update(sounds=1, note=53, target=53, note_cents=12.4, cents=12.4)
    assert wait_for(lambda: meter.cents is not None, qapp)
    assert (meter.note, meter.cents, meter.hint) == (53, 12.4, "12 cents too high: loosen the string")
    fake.tuner.update(note_cents=-2.0, cents=-2.0)
    assert wait_for(lambda: meter.hint == "In tune", qapp) and meter.accessibleName() == "A4, In tune"
    fake.tuner.update(sounds=0)
    assert wait_for(lambda: meter.hint == "Play a string", qapp)
    dialog.close()
    assert wait_for(lambda: fake.tuner["open"] == 0, qapp)
    assert not page.modified


def test_tuning_strings_sound_and_reference(window, qapp):                                          # noqa: F811
    fake, page, dialog = window
    dialog.tuning_box.activated.emit(2)
    assert wait_for(lambda: len(dialog.strings) == 6, qapp)
    assert fake.tuner["tuning"] == 2 and [b.text() for b in dialog.strings] == ["D2", "A2", "D3", "G3", "B3", "E4"]
    assert dialog.nearest_btn.isChecked() and not any(b.isChecked() for b in dialog.strings)
    fake.tuner.update(sounds=1, note=24, target=22, string=0, note_cents=0.0, cents=200.0, tuned=0b10)
    assert wait_for(lambda: dialog.strings[0].isChecked(), qapp)
    assert dialog.meter.hint == "200 cents too high: loosen the string (it sounds like E2)" and dialog.meter.note == 22
    assert dialog.strings[1].text() == "A2 ✓"
    fake.tuner.update(sounds=0, target=48)
    dialog.strings[5].click()
    assert wait_for(lambda: dialog.state["chosen"] == 5, qapp) and fake.tuner["chosen"] == 5
    assert dialog.meter.hint == "Play the E4 string" and not dialog.nearest_btn.isChecked()
    dialog.nearest_btn.click()
    assert wait_for(lambda: fake.tuner["chosen"] == P.TUNER_NEAREST, qapp)
    dialog.sound.button(P.TUNER_EFFECTS).click()
    dialog.reference.setValue(442)
    assert wait_for(lambda: (fake.tuner["output"], fake.tuner["reference"]) == (1, 442), qapp)
    fake.tuner.update(output=2, reference=438)                        # changed in the pedal's own menu
    assert wait_for(lambda: dialog.sound.checkedId() == 2 and dialog.reference.value() == 438, qapp)
    dialog.tuning_box.activated.emit(0)
    assert wait_for(lambda: not dialog.strings, qapp)


def test_leaving_the_tuner_on_the_pedal_closes_the_window(window, qapp):                            # noqa: F811
    fake, page, dialog = window
    fake.tuner["open"] = 0
    assert wait_for(lambda: not dialog.isVisible(), qapp)


def test_a_lost_pedal(window, qapp):                                                                # noqa: F811
    fake, page, dialog = window
    fake.dead = True
    assert wait_for(lambda: not dialog.controls.isEnabled(), qapp) and "Lost" in dialog.meter.hint
    fake.dead = False
    page._try_connect()
    assert wait_for(lambda: dialog.controls.isEnabled(), qapp) and dialog.meter.hint == "Play a string"


def test_nothing_is_cut_off_and_enter_presses_no_button(window, qapp):                              # noqa: F811
    _, page, dialog = window
    dialog.tuning_box.activated.emit(1)
    assert wait_for(lambda: len(dialog.strings) == 6, qapp)
    for b in (page.captures_btn, page.cabs_btn, page.output_btn, page.tuner_btn, page.discard_btn, page.save_as_btn, page.save_btn,
              *dialog.findChildren(QPushButton)):
        assert b.width() >= b.sizeHint().width(), b.text()
    assert not any(b.autoDefault() for b in dialog.findChildren(QPushButton))


def test_an_old_firmware_has_no_tuner_window(qapp):                                                 # noqa: F811
    fake = Pedal(protocol=11)
    page = EditorPage(connector=fake.connector)
    page.show()
    assert wait_for(lambda: page.patch is not None, qapp)
    assert not page.tuner_btn.isEnabled() and "newest OpenGP100" in page.tuner_btn.toolTip() and page.output_btn.isEnabled()
    page.shutdown()
    page.close()


def test_every_string_of_a_strum(qapp):                                                             # noqa: F811
    fake = Pedal(protocol=21)
    fake.stored += [bytes(782)] * 99                         # 198 presets
    fake.saved_limits = (76, 65, True)
    page = EditorPage(connector=fake.connector)
    page.show()
    assert wait_for(lambda: page.patch is not None and page.names, qapp)
    dialog = TunerDialog(page)
    dialog.show()
    try:
        assert wait_for(lambda: dialog.state is not None, qapp)
        dialog.view.activated.emit(2)                                                  # in Chromatic: chooses Standard, whose strings are known
        assert wait_for(lambda: dialog.state["view"] == 2 and dialog.meter.hint == "Strum all strings", qapp) and fake.tuner["tuning"] == 1
        fake.strum = [8.2, -1.5, 0.0, None, 30.5, -60.0]
        assert wait_for(lambda: dialog.meter.strum == [("E2", 8.2), ("A2", -1.5), ("D3", 0.0), ("G3", None), ("B3", 30.5), ("E4", -60.0)], qapp)
        dialog.grab()
        dialog.view.activated.emit(0)
        assert wait_for(lambda: not dialog.meter.strum and dialog.view.currentIndex() == 0, qapp)
    finally:
        dialog.close()
        page.shutdown()
        page.close()


def test_capo_strobe_and_a_tuning_of_ones_own(qapp):                                                # noqa: F811
    fake = Pedal(protocol=19)
    fake.stored += [bytes(782)] * 99                         # 198 presets
    fake.saved_limits = (76, 65, True)
    page = EditorPage(connector=fake.connector)
    page.show()
    assert wait_for(lambda: page.patch is not None and page.names, qapp)
    dialog = TunerDialog(page)
    dialog.show()
    try:
        assert wait_for(lambda: dialog.state is not None, qapp)
        assert dialog.tuning_box.count() == len(fake.TUNINGS) + 2 and dialog.capo.isEnabled() and not dialog.own_box.isVisible()
        dialog.capo.setValue(1)                                                        # in Chromatic: chooses Standard
        assert wait_for(lambda: [b.text() for b in dialog.strings] == ["F2", "A#2", "D#3", "G#3", "C4", "F4"], qapp)
        assert (fake.tuner["tuning"], fake.tuner["capo"], dialog.capo.value()) == (1, 1, 1)
        dialog.tuning_box.activated.emit(2)
        assert wait_for(lambda: fake.tuner["tuning"] == 2 and dialog.state["tuning"] == 2, qapp)
        dialog.capo.setValue(2)
        assert wait_for(lambda: [b.text() for b in dialog.strings] == ["E2", "B2", "E3", "A3", "C#4", "F#4"], qapp) and fake.tuner["capo"] == 2
        dialog.capo.setValue(0)
        assert dialog.view.count() == 2
        dialog.view.activated.emit(1)
        assert wait_for(lambda: dialog.meter.strobe, qapp) and fake.tuner["view"] == 1
        fake.tuner.update(sounds=1, note=22, target=22, string=0, note_cents=2.0, cents=2.0)
        assert wait_for(lambda: dialog.meter.cents == 2.0, qapp)
        phase = dialog.meter.phase
        assert wait_for(lambda: dialog.meter.phase != phase, qapp)                     # too high: the bars move
        fake.tuner.update(cents=0.0)
        assert wait_for(lambda: dialog.meter.cents == 0.0, qapp)
        phase = dialog.meter.phase
        assert not wait_for(lambda: dialog.meter.phase != phase, qapp, 300)            # in tune: they stand still
        dialog.grab()
        dialog.tuning_box.activated.emit(4)                                            # the first own one: Standard until it is changed
        assert wait_for(lambda: dialog.own_box.isVisible() and len(dialog.own_notes) == 6, qapp)
        box = dialog.own_notes[1]
        assert box.text() == "A2"
        box.setValue(28)
        assert wait_for(lambda: dialog.strings and dialog.strings[1].text().startswith("G#2"), qapp) and fake.own_tunings[0][1] == 28
        assert dialog.own_notes[1] is box and dialog.tuning_box.currentIndex() == 4    # the box in use stays
        dialog.own_count.setValue(7)
        assert wait_for(lambda: len(dialog.strings) == 7 and len(dialog.own_notes) == 7, qapp) and fake.own_tunings[1][1] == 29
        assert P.Client(fake).tunings()[4] == ("Own 1", (24, 28, 34, 39, 43, 48, 53))
    finally:
        dialog.close()
        page.shutdown()
        page.close()
