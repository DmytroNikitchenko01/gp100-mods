"""The level of the guitar below its volume: what the listening process says, and when the lamp for cut-off tops comes on."""
import sys

import pytest

pytest.importorskip("PySide6")
from gp100mods import listen as L  # noqa: E402
from gp100mods.app import level_meter as M  # noqa: E402
from gp100mods.app.computer_sound import ComputerSound  # noqa: E402
from gp100mods.app.level_meter import LevelMeter  # noqa: E402
from test_editor_gui import qapp, wait_for  # noqa: E402,F401
from test_listen import Cards  # noqa: E402

SAYS = """
import json, sys
for n in (0.05, 0.5, 0.49):
    print(json.dumps({"level": n}), flush=True)
print(json.dumps({"playing": True, "delay_ms": 8.6, "peak": 0.1, "gaps": 0}), flush=True)
sys.stdin.read()
"""


@pytest.fixture
def clock(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(M.time, "monotonic", lambda: now[0])
    return now


def test_the_lamp_comes_on_where_the_tops_are_cut_off(qapp, clock):                                 # noqa: F811
    meter, said = LevelMeter(), []
    meter.cutChanged.connect(said.append)
    meter.show_level(.5)
    assert abs(meter.now + 6.02) < .01 and not meter.cut
    meter.show_level(.97)
    assert not meter.cut and said == []
    meter.show_level(.984)                                           # what Windows leaves of a shared recording at full scale
    assert meter.cut and said == [True] and "P-VOL" in meter.toolTip()
    clock[0] += M.CUT_S / 2
    meter.show_level(.1)
    assert meter.cut                                                 # long enough to be seen
    clock[0] += M.CUT_S
    meter.show_level(.1)
    assert not meter.cut and said == [True, False] and "P-VOL" not in meter.toolTip()


def test_the_bar_falls_by_itself_and_rests(qapp, clock):                                            # noqa: F811
    meter = LevelMeter()
    meter.show_level(1.4)
    assert meter.now == 0 and meter.highest == 0
    clock[0] += .5
    meter._fall()
    assert meter.now == -M.FALL / 2 and meter.highest == 0 and meter.timer.isActive()
    for _ in range(10):
        clock[0] += 1
        meter._fall()
    assert meter.now == meter.highest == M.FLOOR and not meter.cut and not meter.timer.isActive()
    meter.show_level(1)
    meter.clear()
    assert meter.now == M.FLOOR and not meter.cut


@pytest.fixture
def sound(qapp):                                                                                    # noqa: F811
    """A fixture and not a name in the test: Qt still ends the process when the test is over, and needs the object it belongs to."""
    s = ComputerSound(command=[sys.executable, "-c", SAYS])
    yield s
    s.stop()


def test_a_recording_that_is_turned_down_is_cut_off_lower(sound, qapp):                             # noqa: F811
    heard = []
    sound.level.connect(lambda level: heard.append(level))
    sound.set_recording({"usb_left": 1, "usb_right": 1, "usb_record_db": -6})
    sound.set_recording({"usb_left": 1, "usb_right": 1})             # the side only: the level stays known
    sound.start()
    assert wait_for(lambda: sound.state.get("playing") and len(heard) == 3, qapp)
    assert heard[0] < .1 and heard[1] >= M.CUT and heard[2] < M.CUT                                 # -6 dB is .501
    assert "level" not in sound.state
    sound.set_recording({"usb_record_db": 6})
    assert sound.ceiling == 1


def test_the_process_says_the_level_before_every_volume(monkeypatch):
    cards = Cards(0, 128, 1500)
    monkeypatch.setattr(L, "Pcm", cards)
    monkeypatch.setattr(L, "LEVEL_S", 0)
    lines = []
    L.listen("pedal", "output", [.01], lambda **line: lines.append(line), cards.stop)
    levels = [x["level"] for x in lines if "level" in x]
    assert len(levels) > 100 and all(set(x) == {"level"} for x in lines if "level" in x)
    assert abs(max(levels) - .5) < .001                              # the tone is half of full scale, the volume 1 %
