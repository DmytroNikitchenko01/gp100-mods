"""Save in the Editor while somebody steps on the pedal's footswitches: the changes go into the preset they were made in, never into
another one, and "saved" is only said when they are stored. The switch is pressed before every single command, one run for each."""
import pytest

pytest.importorskip("PySide6")

from gp100mods.app.editor_worker import EditorWorker  # noqa: E402
from gp100mods.editor import model, protocol as P  # noqa: E402
from gp100mods.editor.history import key  # noqa: E402
from test_editor_gui import qapp, wait_for  # noqa: E402,F401
from test_editor_sync import Pedal, chain_of, make_record, page  # noqa: E402,F401

CAT = model.catalog()
AMP, FUZZ, ROOM = (2, CAT.effects(2)[0].name), (1, "EHX Big Muff '74"), (8, CAT.effects(8)[0].name)


class Stomped(Pedal):
    """`presses`: {number of the command, counted from `count_from()`: preset chosen on the pedal just before it}."""
    presses, count = {}, None

    def count_from(self, presses):
        self.presses, self.count = presses, 0

    def exchange(self, address, cls, raw):
        if self.count is not None:
            if self.count in self.presses:
                self.footswitch(self.presses[self.count])
            self.count += 1
        return super().exchange(address, cls, raw)


def start(first=None, protocol=15):
    presets = [first or make_record("ONE", chain_of(CAT, FUZZ, AMP)), make_record("TWO", chain_of(CAT, AMP)),
               make_record("THREE", chain_of(CAT, ROOM))] + [bytes(model.RECORD_BYTES)] * 195
    pedal = Stomped(presets, protocol)
    w = EditorWorker(pedal.connector)
    w.said, w.stored = [], []
    w.failed.connect(w.said.append)
    w.saved.connect(lambda slot, name: w.stored.append((slot, name)))
    w.connect_pedal()
    return pedal, w


def knob(w):
    w.set_params(0, [(0, 0, 11.0)])


def switch(w):
    w.set_enabled(0, 1, False)


def insert(w):
    w.insert_block(0, 2, ROOM[0], CAT.effects(8)[0].index)


def remove(w):
    w.remove_blocks(0, [0])


def rename(w):
    w.set_fields(0, "MINE", 33, 99)


def several(w):
    for change in (knob, insert, switch, rename, knob):
        change(w)


def content(record):
    return key(model.parse_record(bytes(record)))


def run(change, presses, from_save=False, **how):
    """-> pedal, worker, what every slot held before; the presses count from the first command of the change, or of Save."""
    pedal, w = start(**how)
    before = list(pedal.stored)
    pedal.count_from({} if from_save else presses)
    change(w)
    pedal.change_took = pedal.count
    if from_save:
        pedal.count_from(presses)
    w.save(0)
    return pedal, w, before


@pytest.mark.parametrize("change", [knob, switch, insert, remove, rename, several])
@pytest.mark.parametrize("protocol", [14, 15, 16])
def test_one_press_anywhere(qapp, change, protocol):                                                # noqa: F811
    pedal, w, _ = run(change, {}, protocol=protocol)
    wanted, commands = content(pedal.stored[0]), pedal.count
    assert w.stored and not w.said
    failed = []
    for n in range(commands):
        pedal, w, before = run(change, {n: 1}, protocol=protocol)
        if any("not saved" in text for text in w.said):    # the change itself went to the preset that had just been chosen
            assert n < pedal.change_took and not w.stored and pedal.stored == before, n
            failed.append(n)
            continue
        assert content(pedal.stored[0]) == wanted, n
        assert w.stored == [(0, w.client.names(0, 1)[0])], (n, w.said)
        assert pedal.stored[1:] == before[1:], n
        assert pedal.position == 1 and not pedal.modified and bytes(pedal.record) == before[1], n
    assert len(failed) <= {several: 5, remove: 2}.get(change, 1), failed


@pytest.mark.parametrize("gap", [2, 3, 7, 12, 14, 16, 20, 30])
def test_two_presses_anywhere(qapp, gap):                                                           # noqa: F811
    """There and back, or on to a third preset while the changes are being made again. Not between two
    commands: nobody steps there and back within a few milliseconds."""
    pedal, _, _ = run(several, {}, True)
    wanted, commands = content(pedal.stored[0]), pedal.count
    for second in (0, 2):
        for n in range(commands):
            pedal, w, before = run(several, {n: 1, n + gap: second}, True)
            where = second, n, w.said
            assert pedal.stored[1:] == before[1:], where
            assert bool(w.stored) != any("not saved" in text for text in w.said), where
            if w.stored:
                assert content(pedal.stored[0]) == wanted, where
            if pedal.position:
                assert bytes(pedal.record) == before[pedal.position], where


def test_an_empty_slot(qapp):                                                                       # noqa: F811
    pedal, w = start(make_record("Empty", []))
    insert_at_start = lambda: w.insert_block(0, 0, AMP[0], CAT.effects(2)[0].index)                 # noqa: E731
    insert_at_start()
    pedal.footswitch(1)
    w.save(0)
    assert [b.effect.name for b in model.parse_record(pedal.stored[0]).blocks] == [AMP[1]] and w.stored


def test_what_was_changed_on_the_other_preset_is_not_thrown_away(qapp):                             # noqa: F811
    pedal, w = start()
    before = list(pedal.stored)
    knob(w)
    pedal.footswitch(1)
    pedal.turn(0, 0, 44)
    playing = bytes(pedal.record)
    w.save(0)
    assert not w.stored and "not saved" in w.said[-1]
    assert pedal.stored == before and pedal.position == 1 and bytes(pedal.record) == playing


def test_a_pedal_that_does_not_store_is_not_called_saved(qapp, monkeypatch):                        # noqa: F811
    monkeypatch.setattr("gp100mods.app.editor_worker.time.sleep", lambda s: None)
    pedal, w = start()
    knob(w)
    real = pedal.exchange
    monkeypatch.setattr(pedal, "exchange", lambda a, c, raw: bytes([0]) if a == P.SAVE else real(a, c, raw))
    w.save(0)
    assert not w.stored and "not saved" in w.said[-1] and pedal.modified


def test_an_old_change_that_was_given_up_does_not_come_back(qapp):                                  # noqa: F811
    pedal, w = start()
    switch(w)
    pedal.footswitch(1)
    w.poll_state()                                         # the window follows: that change is gone
    pedal.footswitch(0)
    w.poll_state()
    knob(w)
    pedal.footswitch(1)
    w.save(0)
    first = model.parse_record(pedal.stored[0])
    assert w.stored and first.blocks[1].enabled and first.blocks[0].values[0] == 11


def test_a_preset_that_was_moved_meanwhile(qapp):                                                   # noqa: F811
    pedal, w = start()
    knob(w)
    w.move_presets([(0, 2)], [0])
    assert pedal.position == 2
    pedal.footswitch(0)
    w.save(2)
    moved = model.parse_record(pedal.stored[2])
    assert w.stored == [(2, "ONE")] and moved.blocks[0].values[0] == 11 and pedal.position == 0


def test_the_window_follows_and_says_saved(page, qapp):                                             # noqa: F811
    page.chain.tiles[0].switch.click()
    assert wait_for(lambda: page.fake.modified, qapp)
    page.save_btn.click()
    page.fake.footswitch(1)
    assert wait_for(lambda: page.position == 1 and "Saved" in page.message.text(), qapp)
    assert not model.parse_record(page.fake.stored[0]).blocks[0].enabled and page.names[:2] == ["ONE", "TWO"]
    assert not page.unsaved() and page.patch.name == "TWO"


def test_the_window_follows_there_and_back(page, qapp):                                             # noqa: F811
    page.chain.tiles[0].switch.click()
    page.save_btn.click()
    page.fake.footswitch(1)
    assert wait_for(lambda: page.position == 1, qapp)
    page.fake.footswitch(0)
    assert wait_for(lambda: page.position == 0, qapp, 1300)      # one look a second; it was up to 2.5 s


def test_a_save_that_waits_for_the_changes_to_play_again_says_that_it_failed(page, qapp):           # noqa: F811
    page.knobs[0]._user_set(20)
    assert wait_for(lambda: page.fake.modified and not page.sent, qapp)
    page.compare_btn.click()
    assert wait_for(lambda: page.comparing, qapp)
    before, done = list(page.fake.stored), []
    page.fake.footswitch(1)
    page.save_and(lambda: done.append(1))
    assert wait_for(lambda: page.position == 1, qapp)
    wait_for(lambda: False, qapp, 300)
    assert page.message.text() and "Saved" not in page.message.text() and not done and page.after_save is None
    assert page.fake.stored == before
