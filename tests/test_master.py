"""The pedal's MASTER in the sound panel: it follows the pedal's own knob and moves it."""
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from gp100mods.app import volume                                       # noqa: E402
from gp100mods.app.listening import Listening                         # noqa: E402
from gp100mods.editor import protocol as P                              # noqa: E402
from test_editor_gui import page_with, qapp, wait_for                   # noqa: E402,F401
from test_listen import sound                                           # noqa: E402,F401


@pytest.fixture
def page(qapp):                                                         # noqa: F811
    p = page_with(qapp, [(0, "Ross Compressor", {})], protocol=P.OUTPUTS_PROTOCOL)
    yield p
    p.shutdown()
    p.close()


@pytest.fixture
def panel(page, sound):                                                # noqa: F811
    editor = page
    signal = SimpleNamespace(connect=lambda f: None)
    p = volume.SoundPanel(SimpleNamespace(computer=sound, place=Listening(sound), percent=lambda: 40, set_volume=lambda v: None, volumeChanged=signal))
    p.masterMoved.connect(editor.set_master)
    editor.phonesPlay.connect(p.show_phones)
    editor.masterChanged.connect(p.show_master)
    return p


def test_it_follows_the_pedal_and_moves_it(page, panel, qapp):          # noqa: F811
    editor, fake = page, page.fake
    assert not panel.master.isEnabled()                                 # nothing known yet
    fake.outputs[fake.output][P.OUT_VOLUME] = 33.0                      # turned on the pedal
    editor._poll_state()
    assert wait_for(lambda: panel.master.isEnabled() and panel.master.value() == 33, qapp)
    for value in (40, 55, 61):                                          # dragged: only the newest value has to arrive
        panel.master.setValue(value)
    assert wait_for(lambda: fake.outputs[fake.output][P.OUT_VOLUME] == 61, qapp)
    panel.show_master(40)                                               # an answer from before the move
    assert panel.master.value() == 61


def test_without_a_pedal_it_cannot_be_moved(page, panel, qapp):         # noqa: F811
    editor = page
    editor.masterChanged.emit(20)
    assert panel.master.isEnabled()
    editor._set_connected(False)
    assert not panel.master.isEnabled()


def test_it_has_the_name_and_the_value_of_the_volume_that_plays(page, panel, qapp):          # noqa: F811
    editor, fake = page, page.fake
    fake.outputs[P.JACKS][P.OUT_VOLUME] = 33.0
    editor._poll_state()
    assert wait_for(lambda: panel.master.value() == 33, qapp) and panel.master_level.what.text() == "its jacks"
    fake.outputs[P.PHONES] = list(fake.outputs[P.JACKS])
    fake.outputs[P.PHONES][P.OUT_VOLUME] = 70.0
    fake.output = P.PHONES                                              # EXIT held on the pedal
    assert wait_for(lambda: editor._poll_state() or panel.master_level.what.text() == "its headphones" and panel.master.value() == 70, qapp)   # like its timer
    panel.master.setValue(50)
    assert wait_for(lambda: fake.outputs[P.PHONES][P.OUT_VOLUME] == 50, qapp)
    assert fake.outputs[P.JACKS][P.OUT_VOLUME] == 33                    # the other one stays


def test_each_slider_moves_only_its_own_volume(sound, qapp):            # noqa: F811
    music, pedal = [], []
    p = volume.SoundPanel(SimpleNamespace(computer=sound, place=Listening(sound), percent=lambda: music[-1] if music else 40, set_volume=music.append,
                                           volumeChanged=SimpleNamespace(connect=lambda f: None)))
    p.masterMoved.connect(pedal.append)
    p.show_master(20)
    guitar = sound.volume
    p.music.setValue(77)
    assert music == [77] and sound.volume == guitar and p.master.value() == 20 and not pedal
    p.guitar.setValue(12)
    assert sound.volume == 12 and music == [77] and p.master.value() == 20 and not pedal
    p.master.setValue(35)
    assert wait_for(lambda: pedal == [35], qapp) and sound.volume == 12 and music == [77]
