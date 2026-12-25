"""A riff that the computer plays through the effects, and presets made equally loud with it, against a pretended pedal with sound."""
import sys
import struct
import threading
import time

import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QMenu  # noqa: E402

from conftest import themed_app  # noqa: E402
from fake_og import FakeOg, make_record  # noqa: E402
from gp100mods.app import editor_worker, level_dialog, riff_card, through  # noqa: E402
from gp100mods.app.editor_page import EditorPage  # noqa: E402
from gp100mods.app.sides import BORROWED  # noqa: E402
from gp100mods.app.studio import Studio  # noqa: E402
from gp100mods.app.widgets import app_settings  # noqa: E402
from gp100mods.editor import loudness, model, protocol as P  # noqa: E402
from gp100mods.music import riff  # noqa: E402
from gp100mods.music.audio import RATE  # noqa: E402

SYSTEM = .5                                                  # the volume of the pedal in the computer's sound settings
LOUD = {"QUIET": .3, "MIDDLE": .6, "LOUD": 1.5, "HUSH": .02}      # how loud their effects are


class SoundingPedal(FakeOg):
    """Its effects only make a preset louder or softer. What it plays goes to whoever records."""

    def __init__(self, names):
        muff = next(e for e in model.catalog().effects(1) if e.name == "EHX Big Muff '74")
        super().__init__([make_record(n, [(1, muff.id, True, {0: 50, 1: 50, 2: 50})]) for n in names] + [bytes(model.RECORD_BYTES)] * (198 - len(names)))
        self.protocol, self.load, self.shed, self.heard, self.inputs = 15, (100, 100), set(), [], []
        self.limits, self.recorder = (76, 65), None
        self.in_front = lambda patch, sound: sound             # what the volume knobs before an amplifier do
        for i in range(len(names)):
            self.set_level(i, 50)
        self.record = bytearray(self.stored[0])

    def set_level(self, slot, level):
        r = bytearray(self.stored[slot])
        struct.pack_into("<H", r, 0x274, level)
        self.stored[slot] = bytes(r)

    def level(self, slot):
        return struct.unpack_from("<H", self.stored[slot], 0x274)[0]

    @staticmethod
    def by_knob(record):
        """How much louder its volume knob makes it than at 50."""
        knob = loudness.Knobs(model.parse_record(bytes(record))).knobs[0]
        return knob.at(knob.now) / knob.at(50)

    def name(self, record=None):
        return bytes((record or self.record)[2:14]).split(b"\0")[0].decode()

    def exchange(self, address, cls, raw):
        reply = super().exchange(address, cls, raw)
        if address == P.SET_INPUT:
            self.inputs.append(self.computer_plays)
        if address == P.DIAGNOSTICS:
            off = self.name() in self.shed and self.limits[1] < 200
            reply += bytes([1, int(off), 0, int(off), *self.limits]) + struct.pack("<I", int(off))
        return reply

    def play(self, sound):
        came = np.asarray(sound).clip(-1, 1) * SYSTEM * self.computer_plays
        self.heard.append((self.name(), came))
        level = struct.unpack_from("<H", self.record, 0x274)[0]
        effects = self.in_front(model.parse_record(bytes(self.record)), came) * LOUD.get(self.name(), 1) * level / 100 * self.by_knob(self.record)
        if self.recorder is not None:
            self.recorder.whole(np.stack([came if self.settings[s] == P.DRY else effects for s in ("usb_left", "usb_right")], axis=1))


@pytest.fixture
def world(monkeypatch, tmp_path):
    app = themed_app()
    app_settings().remove(BORROWED)
    pedal = SoundingPedal(["QUIET", "MIDDLE", "LOUD"])

    class Recorder:
        whole = staticmethod(lambda block: None)

        def __init__(self, heard, failed, channel=None):
            pass

        def start(self):
            pedal.recorder = self

        def stop(self):
            pedal.recorder = None

    class Player:
        def __init__(self, failed=None, to=None):
            assert to == "pedal"
            self.gain, self.stopped = 1.0, False

        def start(self):
            pass

        def add(self, sound, starts=None, done=None):
            def go():
                time.sleep(.01)
                if not self.stopped:
                    pedal.play(sound * self.gain)
                    if done:
                        done()
            threading.Thread(target=go, daemon=True).start()

        def stop(self):
            self.stopped = True

    for where, name, value in ((through, "LATE_S", .02), (editor_worker, "SETTLE_S", .01), (editor_worker, "CHANGED_S", .01)):
        monkeypatch.setattr(where, name, value)
    monkeypatch.setattr(through.audio, "pedal_output", lambda: "pedal")
    monkeypatch.setattr(through.audio, "_pactl", lambda *command: "Mute: no\n")
    page = EditorPage(connector=pedal.connector)
    studio = Studio(None, tmp_path, recorder=Recorder, player=Player)
    page.riff.set_studio(studio)
    page.show()
    page.pedal, page.studio = pedal, studio

    def wait(condition, seconds=6):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(.005)
        return False
    page.wait = wait
    assert wait(lambda: page.patch is not None and page.names)
    page.power_timer.stop()
    pedal.limits = (76, 65)                                  # on connecting the page sets what the settings say
    yield page
    page.shutdown()
    page.close()


def guitar(page, sound):
    """The player plays: at first nothing, then the sound, then nothing."""
    dry = np.concatenate((np.zeros(RATE), sound, np.zeros(RATE))).astype(np.float32)
    for a in range(0, len(dry), 4096):
        page.pedal.recorder.whole(np.repeat(dry[a:a + 4096, None], 2, axis=1) * (1, .1))


# ---- the sums
def test_silence_is_cut_off_and_the_ends_are_quiet():
    sound = riff.built_in()
    x = riff.cut(np.concatenate((np.zeros(2 * RATE), sound, np.zeros(3 * RATE))))
    assert abs(len(x) - len(sound)) < .6 * RATE and x[0] == x[-1] == 0
    assert riff.cut(np.zeros(RATE)) is None and riff.cut(np.zeros(10)) is None and .24 < np.abs(sound).max() < .26


def test_loudness_is_that_of_the_standard():
    """BS.1770: a sine of 997 Hz with full scale is -3.01 LUFS on one side; pauses do not count."""
    sine = np.sin(2 * np.pi * 997 * np.arange(4 * RATE) / RATE)
    assert riff.loudness(sine) == pytest.approx(-3.01, abs=.05)
    both = np.stack([sine, sine], axis=1)
    assert riff.loudness(both * .1) == pytest.approx(-23.01, abs=.05)
    assert riff.loudness(np.concatenate((both, np.zeros((8 * RATE, 2))))) == pytest.approx(-3.01, abs=.35)
    low = np.sin(2 * np.pi * 40 * np.arange(4 * RATE) / RATE)
    assert riff.loudness(low) < -7
    assert riff.loudness(np.zeros((RATE, 2))) is None and riff.loudness(np.zeros((5, 2))) is None


def test_new_levels():
    levels, aim = riff.new_levels({0: (-20, 50, .1), 1: (-14, 50, .1), 2: (-26, 50, .1)})
    assert aim == pytest.approx(-20) and [levels[i][0] for i in range(3)] == [50, 25, 100] and all(more == 1 for _, more, _ in levels.values())
    levels, aim = riff.new_levels({0: (-10, 50, .1), 1: (-20, 100, .1)})           # the second cannot be louder: the first comes down
    assert aim == pytest.approx(-20) and levels[0][0] == 16 and levels[1] == (100, 1, 0)
    levels, aim = riff.new_levels({0: (-10, 50, .1), 1: (-50, 100, .1)})           # but not without an end
    assert aim == pytest.approx(-36) and levels[1][2] == pytest.approx(-14)
    levels, _ = riff.new_levels({0: (-10, 50, .1), 1: (-22, 50, .9)}, like=0)       # peaks stay below the end
    assert levels == {0: (50, 1, 0), 1: (53, 1, pytest.approx(-11.5, abs=.1))}
    three = {0: (-10, 50, .1), 1: (-20, 100, .1), 2: (-20, 100, .9)}
    levels, aim = riff.new_levels(three, room={1: 4, 2: 4})                        # the knobs of 1 can, those of 2 would clip: 2 decides
    assert aim == pytest.approx(-20 + 20 * np.log10(riff.TOP / .9)) and levels[1][:2] == (100, pytest.approx(riff.TOP / .9))
    levels, _ = riff.new_levels(three, like=0, room={1: 4, 2: 4})
    assert levels[1] == (100, pytest.approx(10 ** .5), pytest.approx(0)) and levels[2][:2] == (100, pytest.approx(riff.TOP / .9, abs=.01))
    levels, _ = riff.new_levels(three, like=0, room={1: 2})
    assert levels[1][:2] == (100, 2) and levels[1][2] == pytest.approx(-3.98, abs=.01)


# ---- the knobs that change nothing but the volume
def chain(*blocks, link=None, footswitch=None):
    """blocks: (family, name, on, {index: value}) in signal order; the other knobs are at their defaults."""
    effects = [next(e for e in model.catalog().effects(f) if e.name == n) for f, n, _, _ in blocks]
    patch = model.parse_record(make_record("X", [(e.family, e.id, on, {p.slot: values.get(p.index, p.default) for p in e.params})
                                                 for e, (_, _, on, values) in zip(effects, blocks)]))
    if link is not None:
        patch.expression = model.Expression(patch.blocks[link[0]].id, link[1], 0, 99)
    if footswitch is not None:
        patch.blocks[footswitch].footswitch = 1
    return patch


AMP, CAB = (2, "Marshall JCM800", True, {}), (4, "Marshall 1960AV 4x12", True, {0: 50})
EQ, ROOM, TAPE = (5, "Guitar EQ 1", True, {}), (8, "Room", True, {}), (7, "Tube Tape Echo", True, {})
COMP = (0, "Ross Compressor", True, {})


def names(patch):
    return [(k.block.effect.name, k.param.name) for k in loudness.Knobs(patch).knobs]


def test_only_knobs_with_nothing_behind_them_that_hears_the_difference():
    amp, cab, eq = ("Marshall JCM800", "Master"), ("Marshall 1960AV 4x12", "VOL"), ("Guitar EQ 1", "VOL")
    assert names(chain(AMP, CAB, ROOM)) == [cab, amp]                        # not the drive before the amplifier, not its gain
    assert names(chain((1, "Tube Screamer", True, {}), AMP, CAB)) == [cab, amp]
    assert names(chain(AMP, CAB, TAPE, EQ)) == [eq]                           # the tape would saturate more
    assert names(chain(AMP, CAB, (*TAPE[:2], False, {}))) == []               # a footswitch may bring it back
    assert names(chain(AMP, CAB, COMP)) == [("Ross Compressor", "Output")]
    assert names(chain(AMP, (*CAB[:2], False, {0: 50}), ROOM)) == [amp]       # what is off makes nothing louder
    assert names(chain(AMP, CAB, link=(1, 0))) == [amp]                       # the foot is on that knob
    assert names(chain(AMP, CAB, EQ, footswitch=2)) == [cab, amp, eq]
    unknown = chain(AMP, CAB, ROOM)
    unknown.blocks[2].effect = None
    assert names(unknown) == []


def test_as_few_knobs_as_possible_and_in_whole_steps():
    knobs = loudness.Knobs(chain(AMP, CAB, ROOM))
    raised, real = knobs.louder(1.41)
    assert [(k.effect.name, k.before, k.value) for k in raised] == [("Marshall 1960AV 4x12", 50, 71)] and real == pytest.approx(1.42)
    raised, real = knobs.louder(3)
    assert [k.value for k in raised][0] == 99 and len(raised) == 2 and 3 <= real < 3.1
    assert knobs.louder(100)[1] == pytest.approx(knobs.room)
    shut = loudness.Knobs(chain(AMP, (*CAB[:2], True, {0: 0})))
    assert shut.louder(2)[0][0].effect.name == "Marshall JCM800"              # a cabinet that is shut is meant to be


def test_the_table_of_volume_knobs_fits_the_effects():
    cat, table = model.catalog(), loudness._table()
    for family in range(9):
        for e in cat.effects(family):
            if family == loudness.CABINET or family == model.MODULATION_FAMILY and e.index >= model.USER_FX_FIRST:
                continue
            entry = table[f"{family}:{e.index}"]                               # a new effect: {"linear": false} if you did not measure it
            if "knob" in entry:
                assert e.params[entry["knob"]].name in ("VOL", "Volume", "Output", "Master")
                assert len(entry["gain"]) == 21 and entry["gain"] == sorted(entry["gain"])
    assert table["4"]["gain"][-1] == pytest.approx(99 / 50) and not table["0:21"]["linear"]


def output(patch):
    block = patch.blocks[0]
    return next(block.value(p) for p in block.effect.params if p.name == "Output") / 50


def treble(sound, much):
    return sound + much * np.diff(sound, prepend=0)


def heard(sound):
    stereo = np.stack([sound, sound], axis=1)
    return loudness.Heard(riff.loudness(stereo), float(np.abs(sound).max()), riff.character(stereo))


def test_what_a_sound_is_like_does_not_depend_on_its_loudness():
    x = riff.built_in()
    like = lambda y: riff.difference(riff.character(x), riff.character(y))     # noqa: E731
    assert like(x * 3) < .01 and like(treble(x, 3)) > 3 and like(np.tanh(x * 30)) > 3


def test_every_other_volume_knob_is_a_candidate():
    known = lambda *c, **k: [(b.effect.name, p.name) for b, p in loudness.candidates(chain(*c, **k))]      # noqa: E731
    comp, drive = ("Ross Compressor", "Output"), ("Tube Screamer", "VOL")
    pedals = (COMP, (1, "Tube Screamer", True, {}))
    assert known(*pedals, AMP, CAB) == [drive, comp]
    assert known(*pedals, (2, "Mesa Dual Rectifier V", True, {}), CAB) == [("Mesa Dual Rectifier V", "Master"), drive, comp]
    assert known(*pedals, AMP, CAB, footswitch=0) == [drive] and known((*COMP[:2], False, {}), AMP, CAB) == []
    assert known((*COMP[:3], {1: 99}), AMP, CAB) == []                         # nothing left to turn
    assert known(*pedals, AMP, CAB, link=(1, 2)) == [comp]


@pytest.mark.parametrize("effect, wanted, kept, tries", [
    (lambda k, x: x * k, 5, [99], 1),                                          # a clean amplifier: louder, the same sound
    (lambda k, x: x * (1 + (k - 1) * .02), 5, [], 1),                          # a distorted one: no use, and one try says so
    (lambda k, x: treble(x * k, max(0, k - 1.6) * 9), 5, [75], 2),             # clean up to a point
    (lambda k, x: treble(x * k, (k - 1) * 9), 5, [], 2)])                      # another sound at once
def test_a_knob_stays_up_only_if_the_sound_stays_the_same(effect, wanted, kept, tries):
    patch, x, asked = chain(COMP, AMP, CAB), riff.built_in() * .5, []

    def hear(raises):
        asked.append(raises)
        return heard(effect(raises[0].value / 50, x))
    found = loudness.explore(patch, heard(x), wanted, hear)
    assert [f.knobs[0].value for f in found] == pytest.approx(kept, abs=1) and len(asked) == tries


def test_the_pedal_tries_the_knobs_before_the_amplifier(world):
    page, pedal = world, world.pedal
    cab = (4, "Marshall 1960AV 4x12", True, {0: 99})
    loudest = next(p.index for p in chain(AMP).blocks[0].effect.params if p.name == "Master")
    patch = chain(COMP, (*AMP[:3], {loudest: 99}), cab)
    pedal.stored[0] = bytes(make_record("QUIET", [(b.effect.family, b.effect.id, True, {p.slot: b.value(p) for p in b.effect.params}) for b in patch.blocks]))
    pedal.set_level(0, 100)
    pedal.set_level(2, 60)
    pedal.in_front = lambda patch, sound: sound * output(patch) if len(patch.blocks) == 3 else sound
    before = bytes(pedal.stored[0])
    page._equal_loudness([0, 2])
    d = page._levels
    d.like.setCurrentIndex(2)
    d.go_btn.click()
    assert page.wait(lambda: d.state == level_dialog.RESULT, 15), d.text.text()
    assert pedal.stored[0] == before and pedal.position == 0 and not pedal.computer_plays and pedal.settings["usb_left"] == P.EFFECT
    assert "Ross Compressor: Output 50 → " in d.table.item(0, 3).text() and d.go_btn.text() == "Save", d.table.item(0, 3).text()
    knobs = d.new[0].knobs
    d.go_btn.click()
    assert page.wait(lambda: d.state == level_dialog.DONE, 10)
    assert output(model.parse_record(pedal.stored[0])) == knobs[0].value / 50 > 1


# ---- the riff card
def test_a_riff_is_recorded_once_and_plays_through_the_effects(world):
    page, card, pedal = world, world.riff, world.pedal
    assert page.riff_btn.isEnabled() and not card.play_btn.isVisibleTo(card)
    page.riff_btn.click()
    card.record_btn.click()
    assert page.wait(lambda: card.state == riff_card.RECORDING)
    assert pedal.settings["usb_left"] == P.DRY and app_settings().value(BORROWED) == "usb_left"
    sound = riff.built_in()
    guitar(page, sound)
    card.record_btn.click()
    assert page.wait(lambda: card.state == riff_card.PLAYING), card.text.text()
    pedal.heard.clear()
    assert page.wait(lambda: len(pedal.heard) > 3) and pedal.computer_plays
    assert pedal.settings["usb_left"] == P.EFFECT and not app_settings().contains(BORROWED) and page.studio.dry is None
    came = pedal.heard[-1][1]                                # as loud as it was played, although the computer halves it
    assert np.abs(came).max() == pytest.approx(np.abs(sound).max(), rel=.02)
    page.knobs[0]._user_set(77)                              # that is what it is for
    assert page.wait(lambda: model.parse_record(bytes(pedal.record)).blocks[0].values[0] == 77) and card.state == riff_card.PLAYING
    card.again.timeout.emit()
    assert page.wait(lambda: pedal.inputs[-1] and len(pedal.inputs) >= 3)
    card.play_btn.click()
    assert page.wait(lambda: not pedal.computer_plays) and card.state == riff_card.IDLE
    again = riff_card.RiffCard()                             # the next day
    again.set_studio(page.studio)
    assert np.array_equal(again.sound, card.sound)


@pytest.mark.parametrize("leave", ["hide", "set_blocked", "shutdown"])
def test_the_guitar_comes_back_when_the_page_is_left(world, leave):
    page, card = world, world.riff
    card.sound = riff.built_in()
    card._show()
    page.riff_btn.click()
    card.play_btn.click()
    assert page.wait(lambda: card.state == riff_card.PLAYING)
    getattr(page, leave)(*[True] * (leave == "set_blocked"))
    assert page.wait(lambda: not world.pedal.computer_plays) and card.state == riff_card.IDLE and card.player is None
    assert world.pedal.settings["usb_left"] == P.EFFECT


def test_nothing_played_and_a_muted_pedal(world, monkeypatch):
    page, card = world, world.riff
    page.riff_btn.click()
    card.record_btn.click()
    assert page.wait(lambda: card.state == riff_card.RECORDING)
    guitar(page, np.zeros(RATE))
    card.record_btn.click()
    assert card.state == riff_card.IDLE and "Nothing was heard" in card.text.text()
    card.sound = riff.built_in()
    monkeypatch.setitem(globals(), "SYSTEM", 0)
    card.play_btn.show()
    card.play_btn.click()
    assert page.wait(lambda: "muted" in card.text.text()) and card.state == riff_card.IDLE
    assert page.wait(lambda: not world.pedal.computer_plays and world.pedal.settings["usb_left"] == P.EFFECT)


def test_older_firmware_cannot(world):
    page = world
    page.pedal.protocol = 14
    page.hide()
    page.show()
    assert page.wait(lambda: page.protocol == 14 and page.riff_btn.isVisible()) and not page.riff_btn.isEnabled()


# ---- several presets
def click(page, row, keys=Qt.NoModifier):
    lst = page.preset_list
    lst.scrollToItem(lst.item(row))
    QTest.mouseClick(lst.viewport(), Qt.LeftButton, keys, lst.visualItemRect(lst.item(row)).center() - QPoint(20, 0))


def test_ctrl_and_shift_choose_presets_and_a_click_loads_one(world, monkeypatch):
    from gp100mods.app import editor_page
    page, keys = world, []
    monkeypatch.setattr(editor_page.QApplication, "keyboardModifiers", staticmethod(lambda: keys[-1]))

    def press(row, k=Qt.NoModifier):
        keys.append(k)
        click(page, row, k)
        page.wait(lambda: False, .1)
    press(2, Qt.ControlModifier)
    assert page.position == 0 and page._chosen_presets(2) == [0, 2] and page._chosen_presets(1) == [1]
    page._fill_presets()                                     # a poll in between changes nothing
    assert page._chosen_presets(0) == [0, 2]
    menu = QMenu()
    page._fill_preset_menu(menu, page.preset_list.item(2))
    act = next(a for a in menu.actions() if "Equal loudness" in a.text())
    assert act.isEnabled() and "2 presets" in act.text()
    press(5, Qt.ShiftModifier)                               # up to an empty slot
    assert page.position == 0 and set(page._chosen_presets(2)) <= {0, 1, 2}
    press(2)
    assert page.wait(lambda: page.position == 2) and page._chosen_presets(2) == [2]
    press(0, Qt.ShiftModifier)
    assert page.position == 2 and page._chosen_presets(2) == [0, 1, 2]
    press(1)
    assert page.wait(lambda: page.position == 1) and page._chosen_presets(1) == [1]


def measured(page, slots=(0, 1, 2)):
    page._equal_loudness(list(slots))
    d = page._levels
    d.go_btn.click()
    assert page.wait(lambda: d.state == level_dialog.RESULT), d.text.text()
    return d


def test_presets_get_equally_loud(world):
    page, pedal = world, world.pedal
    d = measured(page)
    assert [pedal.level(i) for i in range(3)] == [50, 50, 50] and pedal.position == 0 and not pedal.computer_plays
    assert pedal.limits == (76, 65) and pedal.settings["usb_left"] == P.EFFECT
    full = [np.abs(c).max() for n, c in pedal.heard[-3:]]
    assert full == pytest.approx([.25] * 3, rel=.02)          # every preset got the riff as loud as a guitar
    assert d.go_btn.text() == "Save"
    d.go_btn.click()
    assert page.wait(lambda: d.state == level_dialog.DONE, 10) and "equally loud" in d.text.text()
    loud = [pedal.level(i) * LOUD[n] * pedal.by_knob(pedal.stored[i]) for i, n in enumerate(("QUIET", "MIDDLE", "LOUD"))]
    assert max(loud) / min(loud) < 1.06 and pedal.position == 0
    d.reject()
    assert page._levels is None and page.wait(lambda: page.patch.level == pedal.level(0)) and not page.history.undo and not page.modified


def test_as_loud_as_one_of_them(world):
    d = measured(world)
    d.like.setCurrentIndex(2)                                # slot 1
    assert d.new[1].level == 50 and d.new[0].level == 100 and d.new[2].level == 20 and not any(c.knobs for c in d.new.values())


def test_where_the_level_ends_the_volume_knobs_go_on(world):
    page, pedal = world, world.pedal
    pedal.set_level(1, 90)                                   # MIDDLE: 1.8 times as loud as QUIET can be by its level
    d = measured(page)
    d.like.setCurrentIndex(2)
    assert "EHX Big Muff '74: Volume 50 → " in d.table.item(0, 3).text() and len(d.changes()) == 2
    before = [bytes(r) for r in pedal.stored[:3]]
    d.go_btn.click()
    assert page.wait(lambda: d.state == level_dialog.DONE, 10) and "equally loud" in d.text.text()
    loud = [pedal.level(i) * LOUD[n] * pedal.by_knob(pedal.stored[i]) for i, n in enumerate(("QUIET", "MIDDLE", "LOUD"))]
    assert max(loud) / min(loud) < 1.03 and pedal.stored[1] == before[1]
    was, now = (model.parse_record(r).blocks[0].values for r in (before[0], pedal.stored[0]))
    assert was[:2] == now[:2] and now[2] > was[2] and model.parse_record(pedal.stored[2]).blocks[0].values[2] == 50


def test_a_knob_that_was_turned_meanwhile_is_left_alone(world):
    page, pedal = world, world.pedal
    pedal.set_level(1, 90)
    d = measured(page)
    d.like.setCurrentIndex(2)
    record = bytearray(pedal.stored[0])
    struct.pack_into("<f", record, model.BLOCK_START + 8 + 4 * 2, 30)
    pedal.stored[0] = bytes(record)
    d.go_btn.click()
    assert page.wait(lambda: d.state == level_dialog.DONE, 10) and "another preset" in d.text.text() and pedal.stored[0] == bytes(record)


def test_what_cannot_be_measured_is_told_and_left_alone(world):
    page, pedal = world, world.pedal
    pedal.shed = {"MIDDLE"}
    pedal.set_level(2, 0)
    d = measured(page)
    assert set(d.measured) == {0} and not d.changes() and "Fewer than two" in d.text.text()
    assert "Too big" in d.notes[1] and "Level is 0" in d.notes[2]


def test_stopping_puts_everything_back(world):
    page, pedal = world, world.pedal
    page._equal_loudness([0, 1, 2])
    d = page._levels
    d.go_btn.click()
    assert page.wait(lambda: d.measured)
    d.reject()
    assert page.wait(lambda: d.state == level_dialog.RESULT) and "Stopped" in d.text.text()
    assert not pedal.computer_plays and pedal.position == 0 and pedal.limits == (76, 65) and pedal.settings["usb_left"] == P.EFFECT
    d.reject()
    assert page._levels is None


def test_a_preset_that_changed_meanwhile_is_not_overwritten(world):
    d = measured(world)
    assert [c[0] for c in d.changes()] == [0, 1, 2]
    world.pedal.set_level(2, 33)
    d.go_btn.click()
    assert world.wait(lambda: d.state == level_dialog.DONE, 10) and world.pedal.level(2) == 33 and "another preset" in d.text.text()


# ---- the way into the pedal
@pytest.fixture
def card(tmp_path, monkeypatch):
    """/proc/asound/OpenGP100 of a pedal that PipeWire does not show."""
    folder = tmp_path / "OpenGP100"
    (folder / "pcm0p" / "sub0").mkdir(parents=True)
    status = folder / "pcm0p" / "sub0" / "status"
    status.write_text("closed\n")
    monkeypatch.setattr(through.audio, "WINDOWS", False)
    monkeypatch.setattr(through.audio, "CARD", folder)
    monkeypatch.setattr(through.audio, "pedal_output", lambda: None)
    return status


@pytest.mark.skipif(sys.platform != "linux", reason="ALSA and /proc, which only Linux has")
def test_without_pipewire_the_pedal_is_played_directly(card, monkeypatch):
    audio, opened = through.audio, []
    assert audio.pedal_device() == audio.DIRECT and audio.output_problem() == ("", "")
    card.write_text(f"state: RUNNING\nowner_pid   : {__import__('os').getppid()}\n")
    problem, who = audio.output_problem()
    assert problem == audio.BUSY and who
    monkeypatch.setattr(audio, "CARD", card.parent / "nothing")
    assert audio.pedal_device() is None and audio.output_problem()[0] == audio.GONE

    def pcm(name, *_):
        opened.append(name)
        raise OSError(16, "busy", name)
    monkeypatch.setattr(audio, "Pcm", pcm)
    monkeypatch.setattr(audio, "POSSIBLE", True)
    for to in (audio.DIRECT, "alsa_output.x"):
        p = audio.Player(to=to)
        p.start()
        p.thread.join(2)
    assert opened == [audio.DIRECT, "default"]


def test_a_problem_is_told_when_the_card_opens_and_goes_away_by_itself(world, monkeypatch):
    page, riffs, muted = world, world.riff, [True]

    def pactl(command, *more):
        if command == "set-sink-mute":
            muted[0] = more[-1] != "0"
        return f"Mute: {'yes' if muted[0] else 'no'}\n"
    monkeypatch.setattr(through.audio, "WINDOWS", False)
    monkeypatch.setattr(through.audio, "_pactl", pactl)
    page.riff_btn.click()
    assert riffs.problem.isVisible() and "muted" in riffs.problem.text.text() and not riffs.record_btn.isEnabled()
    riffs.problem.cure.click()
    assert not riffs.problem.isVisible() and riffs.record_btn.isEnabled() and not riffs.problem.timer.isActive()
    muted[0] = True
    riffs.record_btn.click()                                 # it happened since
    assert riffs.state == riff_card.IDLE and riffs.problem.isVisible()
    page._equal_loudness([0, 1])
    d = page._levels
    assert d.problem.isVisible() and not d.go_btn.isEnabled()
    muted[0] = False                                         # cured in the system's settings
    d.problem.timer.timeout.emit()
    riffs.problem.timer.timeout.emit()
    assert d.go_btn.isEnabled() and riffs.record_btn.isEnabled() and riffs.text.isVisible()
    d.reject()
