"""The pedal says by itself that something was changed on it, and the app reads it then instead of asking all the time."""
import os
import time

import pytest

from gp100mods import pedal
from gp100mods.editor import protocol as P

pytest.importorskip("PySide6")
from fake_og import FakeOg                                                     # noqa: E402
from test_editor_gui import qapp, wait_for                                     # noqa: E402,F401


@pytest.fixture
def port(monkeypatch):
    """A port whose other end is this test: port.say(bytes) comes from the pedal."""
    u = pedal.updater()
    midi = u.Midi(type("Device", (), {"midi": None, "port": "1", "number": "1"})())
    monkeypatch.setattr(midi, "_check_connected", lambda: None)
    midi.output = lambda data: None
    midi.say = midi._got
    return u, midi


def test_a_notice_in_the_middle_of_an_answer_is_kept(port):
    u, midi = port
    notice, answer = u.vendor_message(P.CHANGED, 0x12, u.encode(b"\0")), u.vendor_message(P.STATUS, 0x12, u.encode(bytes([0, 3, 0, 1, 2])))
    transport = P.MidiTransport(u, midi, timeout=.2)
    heard = []
    assert transport.listen(lambda: heard.append(1))
    midi.output = lambda data: midi.say(notice + answer)
    assert P.Client(transport).status()["position"] == 3
    assert heard and transport.take_change() and not transport.take_change()
    midi.output = lambda data: midi.say(answer + notice[:5])                   # behind it, and in two pieces
    assert P.Client(transport).status()["position"] == 3
    assert not transport.take_change()
    midi.say(notice[5:])
    assert transport.take_change() and not transport.take_change()
    midi.say(answer)                                                           # an answer nobody waits for any more is no notice
    assert not transport.take_change()


def test_a_port_that_was_closed_calls_nobody(port):
    u, midi = port
    P.MidiTransport(u, midi).listen(lambda: pytest.fail("called"))
    midi._close()
    midi.say(b"\xf0\xf7")


def _switch(fake, on):
    fake.exchange(P.SET_ENABLED, P.WRITE, bytes([0, on]))                      # what a footswitch does


def _page(notices):
    from gp100mods.app.editor_page import EditorPage
    fake = FakeOg()
    fake.protocol, fake.notices = P.NOTICE_PROTOCOL, notices
    fake.stored += [bytes(fake.record)] * (198 - len(fake.stored))
    page = EditorPage(connector=fake.connector)
    page.show()
    return fake, page


def _polls(fake, qapp, seconds):
    before, end = sum(c[0] == P.STATUS for c in fake.calls), time.monotonic() + seconds
    while time.monotonic() < end:
        qapp.processEvents()
        time.sleep(.005)
    return sum(c[0] == P.STATUS for c in fake.calls) - before


def test_the_editor_reads_at_once_what_the_pedal_tells_and_asks_seldom(qapp):   # noqa: F811
    fake, page = _page(True)
    try:
        assert wait_for(lambda: page.patch is not None and page.notices, qapp)
        _polls(fake, qapp, .5)
        assert _polls(fake, qapp, 1.0) <= 4                                    # ten times a second it would be twenty and more
        for on in (False, True, False):
            _switch(fake, on)
            fake.changed_by_hand()
            t = time.monotonic()
            assert wait_for(lambda: page.patch.blocks[0].enabled is on, qapp)
            assert time.monotonic() - t < .5
        fake.told = None
        _switch(fake, True)                           # a notice that got lost
        assert wait_for(lambda: page.patch.blocks[0].enabled, qapp)
    finally:
        page.shutdown()


def test_an_older_firmware_is_asked_often_as_before(qapp):                     # noqa: F811
    fake, page = _page(False)
    try:
        assert wait_for(lambda: page.patch is not None, qapp)
        assert not page.notices and _polls(fake, qapp, 1.0) >= 6
    finally:
        page.shutdown()
