"""The learning pages, with a sound card that is not there: what the "guitar" plays is computed and arrives in real time."""
import importlib.util
import json
import threading
import time

import numpy as np
import pytest

pytest.importorskip("PySide6")
from conftest import themed_app                                                    # noqa: E402
from fake_og import FakeOg                                                         # noqa: E402
from gp100mods.editor import protocol as P                                           # noqa: E402
from gp100mods.app import theme                                                    # noqa: E402
from gp100mods.app.widgets import app_settings                                     # noqa: E402
from gp100mods.music import audio, synth                                           # noqa: E402
from gp100mods.music.fretboard import TUNINGS, Instrument                          # noqa: E402
from gp100mods.music.pitch import Heard                                            # noqa: E402


class Card:
    """A pedal's sound card for the tests: `guitar(plan sound start)` decides what is recorded."""
    broken = ""

    def __init__(self):
        self.events, self.started = [], threading.Event()
        card = self

        class Recorder:
            def __init__(self, heard, failed, channel=None, device=None):
                self.heard, self.failed, self.stopped = heard, failed, threading.Event()

            def start(self):
                threading.Thread(target=self.run, daemon=True).start()

            def stop(self):
                self.stopped.set()

            def run(self):
                if card.broken:
                    self.failed(card.broken)
                    return
                at = time.perf_counter()
                noise = np.random.default_rng(1)
                while not self.stopped.wait(.01):
                    n = int((time.perf_counter() - at) * audio.RATE)
                    block = noise.normal(0, 1e-4, n).astype(np.float32)
                    for t, x in list(card.events):
                        a = round((at - t) * audio.RATE)
                        part = x[max(0, a):max(0, a + n)]
                        if a < 0:
                            block[-a:-a + len(part)] += part[:max(0, n + a)]
                        else:
                            block[:len(part)] += part
                    at += n / audio.RATE
                    self.heard(block, at)

        class Player:
            def __init__(self, failed=None, to=None):
                self.gain = 1

            def start(self):
                pass

            def add(self, sound, starts=None, done=None):
                if starts:
                    card.zero = time.perf_counter() + .05
                    starts(card.zero)
                    card.started.set()

            def finish(self):
                pass

            stop = finish
        self.Recorder, self.Player = Recorder, Player


@pytest.fixture
def card():
    return Card()


@pytest.fixture
def studio(tmp_path, card):
    themed_app()
    from gp100mods.app.studio import Studio
    s = Studio(None, tmp_path / "studio", card.Recorder, card.Player)
    yield s
    s.close()


def wait(until, seconds=10):
    from PySide6.QtWidgets import QApplication
    end = time.perf_counter() + seconds
    while not until():
        assert time.perf_counter() < end, "it did not happen"
        QApplication.processEvents()
        time.sleep(.002)


def test_instruments_and_history_are_kept(studio, tmp_path, card):
    from gp100mods.app.studio import Studio
    seven = Instrument("Seven", TUNINGS[7]["Drop A"], 24, True)
    studio.set_instruments([studio.instrument, seven], 1)
    studio.remember({"kind": "exercise", "id": "spider", "title": "x", "overall": .5, "seconds": 60})
    with (studio.directory / "history.jsonl").open("a") as f:
        f.write("{broken\n")
    again = Studio(None, tmp_path / "studio", card.Recorder, card.Player)
    assert again.instrument == seven and len(again.history) == 1 and again.history[0]["id"] == "spider"


def test_an_exercise_is_marked_from_what_the_guitar_plays(studio, card):
    from gp100mods.app.practice_page import PracticePage
    page = PracticePage(studio)
    page.open("chords_em_am", "E")
    player, marked, reports = page.player, [], []
    player.bpm.setValue(240)
    player.count_in.setChecked(False)
    player.session.judged.connect(lambda i, v: marked.append(v.result))
    player.session.finished.connect(reports.append)
    player.start()
    assert player.session.running and studio.listening
    start = card.zero + player.plan.lead
    for t in player.plan.targets:
        card.events += [(start + t.time + .03 + .01 * i, synth.pluck(p, 1.0) * .2) for i, p in enumerate(t.pitches)]
    wait(lambda: reports)
    r = reports[0]
    assert r.count("hit") == len(player.plan.targets) and abs(r.delay - .03) < .03 and not studio.listening
    assert player.result.isVisibleTo(player) and player.start_btn.text() == "Start"
    page.library.refresh()


def test_no_sound_card_is_explained_and_nothing_keeps_running(studio, card):
    from gp100mods.app.practice_page import PracticePage
    card.broken = "The computer does not see the pedal's sound card."
    page = PracticePage(studio)
    page.open("pent1")
    page.player.start()
    wait(lambda: not page.player.session.running)
    assert page.player.note.text() == card.broken and not studio.listening and page.player.start_btn.text() == "Start" and studio.history == []


def test_the_note_quiz(studio, card):
    from gp100mods.app.practice_page import QUESTIONS, PracticePage
    page = PracticePage(studio)
    page.open("find_low")
    page.player.toggle()
    quiz = page.player.quiz
    for n in range(QUESTIONS):
        string, note = quiz.questions[quiz.at]
        midi = next(studio.instrument.strings[string] + f for f in range(12) if (studio.instrument.strings[string] + f) % 12 == note)
        if n == 0:
            quiz.since -= 1
            for _ in range(8):
                studio.heard.emit(Heard(0, -20, midi + 1.0, .95))
        for _ in range(8):
            studio.heard.emit(Heard(0, -20, float(midi), .95))
        assert not quiz.waiting
        quiz.timer.stop()
        quiz.next()
    assert page.player.quiz is None and page.player.ask.text() == f"{QUESTIONS - 1} / {QUESTIONS}"
    assert studio.history[-1]["overall"] == round((QUESTIONS - 1) / QUESTIONS, 4) and not studio.listening


def test_the_fretboard_keeps_ambiguous_places_ambiguous(studio, card):
    from gp100mods.app.fretboard_page import FretboardPage
    page = FretboardPage(studio)
    page.show()
    page._toggle_listening()
    studio.heard.emit(Heard(0, -20, 64.1, .95))
    assert set(page.neck.sounding) == {(1, 19), (2, 14), (3, 9), (4, 5), (5, 0)} and max(page.neck.sounding.values()) < .9
    studio.heard.emit(Heard(0, -20, 40.0, .95))
    assert page.neck.sounding == {(0, 0): 1.0}
    for place in ((1, 3), (2, 2), (3, 0), (4, 1), (5, 0)):
        page._clicked(*place)
    assert "<b>C</b>" in page.picked.text()
    page.hide()
    assert not studio.listening


def test_every_page_follows_instrument_language_of_colours_and_theme(studio, card):
    from PySide6.QtWidgets import QApplication
    from gp100mods.app.fretboard_page import FretboardPage
    from gp100mods.app.practice_page import PracticePage
    from gp100mods.app.progress_page import ProgressPage
    from gp100mods.app.theory_page import TheoryPage
    pages = [FretboardPage(studio), TheoryPage(studio), PracticePage(studio), ProgressPage(studio)]
    pages[2].open("chords_145")
    pages[1].kind.set_value("chord")
    pages[1]._fill("dom7")
    studio.remember({"kind": "exercise", "id": "pent1", "title": "Minor pentatonic, box 1", "overall": .7, "seconds": 90, "mistakes": {"late": 2}})
    try:
        for name in theme.THEMES:
            theme.set_theme(QApplication.instance(), name)
            for strings in (6, 7, 8, 4):
                studio.set_instruments([Instrument("x", next(iter(TUNINGS[strings].values())))], 0)
                for p in pages:
                    assert not p.grab().isNull()
    finally:
        theme.set_theme(QApplication.instance(), theme.DEFAULT_THEME)


def test_a_new_theme_starts_from_an_empty_sheet(studio, monkeypatch):
    """With the old one in place every widget is dressed three times: a second instead of a third of one."""
    from PySide6.QtWidgets import QApplication
    app, seen, dress = QApplication.instance(), [], theme._dress
    monkeypatch.setattr(theme, "_dress", lambda a: (seen.append(a.styleSheet()), dress(a)))
    theme.set_theme(app, theme.DEFAULT_THEME)
    assert seen == [""] and theme.C["accent"] in app.styleSheet()


def test_instrument_dialog_takes_any_tuning(studio):
    from gp100mods.app.learn_widgets import InstrumentDialog
    d = InstrumentDialog(studio)
    d.strings.setValue(8)
    assert len(d.boxes) == 8
    d.boxes[0].setText("E1")
    d._edited()
    assert d.tuning.currentData() == "Drop E" and d.ok.isEnabled()
    d.boxes[0].setText("H9")
    d._edited()
    assert not d.ok.isEnabled() and d.problem.text()
    d.boxes[0].setText("D1")
    d._edited()
    d._save()
    assert studio.instrument.strings[0] == 26 and len(studio.instrument.strings) == 8


def test_streak():
    from datetime import date, datetime, timedelta
    from gp100mods.app.progress_page import streak
    today = date(2026, 12, 22)
    on = lambda *back: [{"when": datetime.combine(today - timedelta(days=b), datetime.min.time()).timestamp() + 40000} for b in back]       # noqa: E731
    assert streak(on(0, 1, 2, 4), today) == 3 and streak(on(1, 2), today) == 2 and streak(on(2), today) == 0


# ---- the pedal's settings
@pytest.fixture
def pedal_page(studio):
    from gp100mods.app.editor_page import EditorPage
    from gp100mods.app.pedal_page import PedalPage
    from gp100mods.app.widgets import app_settings
    app_settings().setValue("editor/usb_mode_asked", True)
    open_ = []

    def make(protocol, limits=(76, 65, True)):
        fake = FakeOg()
        fake.protocol, fake.saved_limits = protocol, limits
        editor = EditorPage(connector=fake.connector)
        page = PedalPage(studio, editor)
        open_.append((page, editor))
        page.show()
        wait(lambda: page.connected and not page.asked)
        return page, fake
    yield make
    for page, editor in open_:
        page.hide()
        editor.cat.cpu_budget, editor.cat.cpu_budget_usb = editor.default_limits
        editor.shutdown()


def test_recording_is_switched_to_dry_from_the_app(pedal_page):
    page, fake = pedal_page(13)
    assert all(card.isEnabled() for card in page.menu) and page.old.isHidden() and page.recording["effects"].isChecked()
    page.recording["dry"].click()
    wait(lambda: page.values.get("usb_left") == 0 and page.values.get("usb_right") == 0)
    page.recording["practice"].click()
    wait(lambda: page.values.get("usb_left") == 0 and page.values.get("usb_right") == 1)
    page.rows["input_db"].slider.setValue(-7)
    page.rows["limiter"].toggle.click()
    page.hide()                                                    # what was changed last still reaches the pedal
    wait(lambda: not page.editor.connected_ok)                     # and then the port is free
    assert fake.settings["input_db"] == -7 and fake.settings["limiter"] == 1


def test_momentary_footswitches_are_chosen_from_the_app(pedal_page):
    page, fake = pedal_page(22)
    assert page.momentary.isEnabled() and "Update pedal" not in page.momentary.toolTip()
    page.momentary.click()
    wait(lambda: fake.settings["stomp"] == 2 and page.values["stomp"] == 2)
    page.rows["stomp"].choice.buttons[1].click()
    wait(lambda: fake.settings["stomp"] == 1)


def test_a_pedal_set_to_momentary_shows_it(pedal_page):
    page, fake = pedal_page(16)
    fake.settings["stomp"] = 2                                     # chosen on the pedal
    page.editor.change_settings({})
    wait(lambda: page.momentary.isChecked())


def test_firmware_without_momentary_greys_the_button_and_says_so(pedal_page):
    page, fake = pedal_page(15)
    assert not page.momentary.isEnabled() and "Update pedal" in page.momentary.toolTip()
    page.rows["stomp"].choice.buttons[1].click()                   # the other two still work
    wait(lambda: fake.settings["stomp"] == 1)


def test_cards_fold_and_stay_as_they_were_left(pedal_page):
    from gp100mods.app.widgets import Card

    def cards(page):
        return {c.title.text(): c for c in page.findChildren(Card) if hasattr(c, "fold")}
    first = cards(pedal_page(15)[0])
    assert {name for name, c in first.items() if c.part.isHidden()} == {"PEDAL MEMORY", "FACTORY RESET"} and len(first) == 9
    first["PEDAL MEMORY"].fold.click()
    first["PLAYING"].fold.click()
    again = cards(pedal_page(15)[0])
    assert {name for name, c in again.items() if c.part.isHidden()} == {"PLAYING", "FACTORY RESET"}


def test_older_firmware_is_shown_but_not_changed(pedal_page):
    """Only the Global menu: its USB audio choice and the memory copy came with earlier firmware than that."""
    page, fake = pedal_page(12)
    assert not any(card.isEnabled() for card in page.menu) and not page.old.isHidden() and "limiter" not in page.values
    assert page.usb.picker.isEnabled() and page.usb_old.isHidden() and page.memory.save_btn.isEnabled()


def test_the_drums_and_looper_are_set_from_the_app(pedal_page):
    page, fake = pedal_page(22)
    assert page.drums.isEnabled() and page.drums_old.isHidden()
    box = page.rows["click_other"].choice
    assert page.rows["click_first"].choice.currentText() == "12  ·  Ride bell" and box.currentText() == "7  ·  Closed hi-hat"
    box.activated.emit(11)                                         # as a click on the twelfth entry
    page.rows["click_volume"].slider.setValue(180)
    page.rows["loop_sync"].choice.buttons[3].click()
    wait(lambda: fake.settings["click_other"] == 12 and fake.settings["click_volume"] == 180 and fake.settings["loop_sync"] == 3)


def test_firmware_that_counts_the_settings_in_another_order(pedal_page):
    """Protocols 20 and 21: the Looper's settings came first and the count-in had no sounds to choose."""
    page, fake = pedal_page(21)
    wait(lambda: "loop_sync" in page.values)
    assert page.drums.isEnabled() and not page.rows["count_in"].isHidden() and not page.momentary.isEnabled()
    assert all(page.rows[name].isHidden() for name in ("click_first", "click_other", "click_volume"))
    page.rows["loop_sync"].choice.buttons[3].click()
    page.rows["after_rec"].choice.buttons[1].click()
    wait(lambda: fake.settings["loop_sync"] == 3 and fake.settings["after_rec"] == 1)
    numbers = {raw[0] for address, _, raw in fake.calls if address == P.SET_SETTING}
    assert numbers == {20, 21}                                     # as gp100_og_edit_setting_t of 0.20.0 and 0.21.0


def test_firmware_without_the_drum_settings_says_so(pedal_page):
    page, fake = pedal_page(14)
    assert not page.drums.isEnabled() and not page.drums_old.isHidden() and not page.rows["click_first"].isHidden()
    assert all(card.isEnabled() for card in page.menu) and "count_in" not in page.values


def test_firmware_without_usb_audio_settings(pedal_page):
    page, fake = pedal_page(5, None)
    assert not page.usb.picker.isEnabled() and not page.usb.advanced.isEnabled() and not page.usb_old.isHidden()
    assert page.memory.save_btn.isEnabled()                        # the memory copy works with any connected pedal


def test_usb_audio_and_limits_are_changed_at_once(pedal_page):
    page, fake = pedal_page(13, (61, 30, False))
    assert page.usb.mode() == "auto" and page.usb.limits() == (61, 30) and page.usb.advanced.isHidden()
    page.usb.picker.buttons["fullpower"].click()
    wait(lambda: fake.saved_limits == (61, 30, True))
    page.usb.more.click()
    assert not page.usb.advanced.isHidden()
    page.usb.normal.reset.click()
    page.usb.usb.slider.setValue(40)
    wait(lambda: fake.saved_limits == (76, 30, True))
    page.usb.usb.slider.setValue(50)
    page.hide()                                                    # before the slider has rested
    wait(lambda: not page.editor.connected_ok)
    assert fake.saved_limits == (76, 38, True)


def test_opening_the_page_changes_nothing_on_the_pedal(pedal_page):
    from gp100mods.editor.protocol import SET_DSP_LIMIT, SET_SETTING
    page, fake = pedal_page(13, (61, 30, False))
    page.hide()
    wait(lambda: not page.editor.connected_ok)
    assert not [a for a, _, _ in fake.calls if a in (SET_DSP_LIMIT, SET_SETTING)]


def test_a_minimized_window_keeps_the_page_connected(pedal_page):
    from PySide6.QtGui import QHideEvent
    from PySide6.QtWidgets import QApplication
    from gp100mods.app.pedal_page import PEDAL_SETTINGS

    class FromTheSystem(QHideEvent):
        def spontaneous(self):
            return True
    page, fake = pedal_page(13)
    page.hideEvent(FromTheSystem())
    QApplication.processEvents()
    assert page.editor.connected_ok and PEDAL_SETTINGS in page.editor._wanted_by


def test_the_page_follows_a_lost_and_found_pedal(pedal_page):
    page, fake = pedal_page(13)
    page.editor._disconnect.emit()
    wait(lambda: not page.connected)
    assert not page.usb.picker.isEnabled() and not any(c.isEnabled() for c in page.menu) and not page.memory.save_btn.isEnabled()
    fake.settings["input_db"] = -5                                  # changed on the pedal meanwhile
    wait(lambda: page.connected and page.values.get("input_db") == -5)
    assert page.rows["input_db"].slider.value() == -5 and page.usb.picker.isEnabled()


# ---- tabs
def test_the_song_library_keeps_copies(studio, tmp_path):
    from gp100mods.app.tabs_page import Songs
    f = tmp_path / "Мой риф!.atex"
    f.write_text('\\title "x" . 3.3')
    songs = Songs(studio.directory)
    id_ = songs.add(f)
    f.unlink()
    assert songs.add(songs.path(id_)) == id_ and Songs(studio.directory).all[id_]["title"] == "Мой риф!"
    songs.remove(id_)
    assert Songs(studio.directory).all == {} and not list((studio.directory / "songs").glob("*.atex"))


def test_without_the_web_engine_the_page_offers_it(studio, tmp_path, monkeypatch):
    from gp100mods.app import tab_view, tabs_page
    monkeypatch.setattr(tab_view, "available", lambda: False)
    page = tabs_page.TabsPage(studio)
    f = tmp_path / "a.gp5"
    f.write_bytes(b"x")
    page.add_files([f])
    assert not page.library.need.isHidden() and page.player is None and len(page.songs.all) == 1


def test_the_bundled_player_is_complete():
    from gp100mods.app import tab_view
    for name in (*tab_view.FILES, tab_view.BAND, tab_view.SOFT, tab_view.MUSICIANS, "LICENSE-band.txt", "GeneralUser-GS.sf3", "LICENSE-alphaTab.txt", "LICENSE-Bravura.txt", "LICENSE-GeneralUser-GS.txt"):
        assert (tab_view.DIR / name).stat().st_size > 100
    page = (tab_view.DIR / "index.html").read_text()
    assert "http" not in page.replace("http-equiv", "") and "default-src 'self'" in page


SONG = r'''\title "Riff" \tempo 100
.
\track "Lead" \staff {score tabs} \tuning E4 B3 G3 D3 A2 E2
:8 0.6 3.6 5.6{h} 7.6 5.5 7.5 5.4 7.4 | :4 (0.6 2.5 2.4 1.3 0.2 0.1) r 7.3{b (0 4)} 5.2 | \ro :8 5.2 8.2 5.1 8.1 8.1 5.1 8.2 5.2 | \rc 2 :2 5.4 x.4
'''


@pytest.mark.skipif(importlib.util.find_spec("PySide6.QtWebEngineWidgets") is None, reason="needs PySide6-WebEngine")
def test_a_tab_is_read_in_the_real_player(tmp_path):
    """In a process of its own: the web engine must be prepared before the application exists."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    (tmp_path / "s.atex").write_text(SONG)
    code = '''
import json, os, sys, time
from conftest import themed_app
from gp100mods.app import tab_view
tab_view.prepare()
app = themed_app()
import base64
view, got = tab_view.TabView(), {}
view.event.connect(lambda k, d: got.setdefault(k, d) if k != "ready" or d["bars"] else None)
view.show()
view.call("load", base64.b64encode(open(sys.argv[1], "rb").read()).decode())
end = time.time() + 40
def wait(key):
    while key not in got and time.time() < end:
        app.processEvents(); time.sleep(.01)
wait("loaded"); wait("ready")
view.call("targets", then=lambda t: got.setdefault("targets", json.loads(t)))
wait("targets")
print("RESULT" + json.dumps(got)); sys.stdout.flush()
os._exit(0)
'''
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in (str(Path(__file__).parent), str(Path(__file__).parents[1] / "src")))}
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path / "s.atex")], capture_output=True, text=True, timeout=60, env=env)
    line = next((x for x in out.stdout.splitlines() if x.startswith("RESULT")), None)
    assert line, out.stderr[-2000:]
    got = json.loads(line[6:])
    assert got["loaded"]["tracks"][0]["tuning"] == [40, 45, 50, 55, 59, 64] and got["ready"]["bars"] == 6          # the repeat is played twice
    t = got["targets"]["targets"]
    assert len(t) == 31 and t[3]["slur"] and t[9]["bend"] == 2 and t[8]["pitches"] == [40, 47, 52, 56, 59, 64] and t[-1]["dead"]


@pytest.mark.skipif(importlib.util.find_spec("PySide6.QtWebEngineWidgets") is None, reason="needs PySide6-Addons")
def test_the_output_is_open_only_while_a_tab_plays(tmp_path):
    """The pedal takes an open output for USB audio, silent or not, and switches effects off."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    (tmp_path / "s.atex").write_text(SONG)
    code = """
import base64, json, os, sys, time
from conftest import themed_app
from gp100mods.app import tab_view
tab_view.prepare()
app = themed_app()
view, seen, ticks, got = tab_view.TabView(), [], [], {}
def heard(k, d):
    seen.append(k)
    if k == "position" and not d["seek"]: ticks.append(d["tick"])
view.event.connect(heard)
view.show()
def until(true, seconds=15):
    end = time.time() + seconds
    while not true() and time.time() < end:
        app.processEvents(); time.sleep(.01)
    return bool(true())
def ask(js):
    box = []
    view.page.runJavaScript(js, 0, box.append)
    until(lambda: box)
    return box[0] if box else None
state = lambda: ask("api.player.output.context.state")
def becomes(what): return until(lambda: state() == what, 6)
def moves():
    n = len(ticks)
    return until(lambda: len(ticks) > n + 5, 8)
view.call("load", base64.b64encode(open(sys.argv[1], "rb").read()).decode())
until(lambda: view.sounds and "ready" in seen)
got["start"] = becomes("suspended")
ask("window.opened = 0; window.AudioContext = class extends AudioContext { constructor() { super(); window.opened++; } }; 1")
ask("document.body.click(); 1")
until(lambda: False, .2)
got["click"] = becomes("suspended")
for name in ("pause", "stop"):
    view.call("play")
    got["plays before " + name] = moves() and state() == "running"
    view.call("output", "")
    until(lambda: False, .8)
    got["goes on before " + name] = moves() and state() == "running"
    view.call(name)
    got[name] = becomes("suspended")
view.call("play"); moves(); view.call("pause"); until(lambda: False, .45); view.call("play")       # again just before it closes
until(lambda: False, 1)
got["quickly again"] = moves() and state() == "running"
view.call("options", {"speed": 3})
got["end"] = until(lambda: "finished" in seen, 15) and becomes("suspended")
got["no more outputs"] = ask("window.opened") == 0
print("RESULT" + json.dumps(got)); sys.stdout.flush()
os._exit(0)
"""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in (str(Path(__file__).parent), str(Path(__file__).parents[1] / "src")))}
    out = subprocess.run([sys.executable, "-c", code, str(tmp_path / "s.atex")], capture_output=True, text=True, timeout=120, env=env)
    line = next((x for x in out.stdout.splitlines() if x.startswith("RESULT")), None)
    assert line, out.stderr[-2000:]
    got = json.loads(line[6:])
    assert not [k for k, ok in got.items() if not ok]


# ---- the guitar goes on sounding on the computer while the app listens
def test_listening_and_hearing_the_pedal_on_the_computer_go_together(tmp_path, card):
    import types
    from PySide6.QtCore import QObject, Signal
    from gp100mods.app.studio import Studio
    themed_app()
    log = []

    class Computer(QObject):
        starting, changed = Signal(), Signal()
        on, tap, POSSIBLE = True, "/the/tap", True

        def switch(self, on):
            if on:
                self.starting.emit()
            self.on = on
            self.changed.emit()

    def kind(name):
        class Recorder:
            def __init__(self, heard, failed, path=None, channel=None):
                self.path = path

            def start(self):
                log.append((name, self.path))

            def stop(self):
                log.append((name, "stop"))
        return Recorder

    class Window(QObject):
        editor_page = types.SimpleNamespace(computer=Computer())
    window = Window()
    computer = window.editor_page.computer
    s = Studio(window, tmp_path, kind("card"), card.Player, kind("shared"))
    s.listen("me")
    assert computer.on and log == [("shared", "/the/tap")]            # it was not switched off
    computer.changed.emit()                                          # its numbers change twice a second
    assert len(log) == 1
    computer.switch(False)
    assert log[1:] == [("shared", "stop"), ("card", None)] and s.listening
    del log[:]
    computer.switch(True)
    assert log[0] == ("card", "stop") and log[-1] == ("shared", "/the/tap")          # the card was free before the other one started
    s.release("me")
    del log[:]
    computer.switch(False)
    assert not log and not s.listening


def test_a_note_that_arrives_after_the_quiz_hurts_nobody(studio):
    """`heard` comes from the recording thread: some are still on their way when the quiz ends."""
    import gc
    from gp100mods.app.neck import Mark
    from gp100mods.app.practice_page import PracticePage
    themed_app()
    page, errors = PracticePage(studio), []
    page.open("find_low")
    import sys
    hook, sys.excepthook = sys.excepthook, lambda *e: errors.append(e)
    try:
        for _ in range(20):
            page.player.toggle()
            t = threading.Thread(target=lambda: [studio.heard.emit(Heard(0, -20, 45.0, .95)) for _ in range(50)])
            t.start()
            t.join()
            page.player.toggle()
            gc.collect()
            keep = [Mark("A", "#fff") for _ in range(300)]            # takes the memory the quiz had
            wait_some = time.perf_counter() + .02
            wait(lambda: time.perf_counter() > wait_some)
            del keep
    finally:
        sys.excepthook = hook
    assert not errors


def test_a_gap_in_the_recording_moves_nothing():
    take, one = audio.Take(), np.ones(4410, np.float32)
    take.add(one, 10.1)
    take.add(one, 10.6)                                              # 0.4 s are missing
    x = take.since(10.0)
    assert len(x) == round(.6 * audio.RATE) // 2 and x[2000] == 1 and x[5000] == 0 and x[-100] == 1 and x[-2300] == 0


def test_a_piece_of_a_long_recording_is_what_was_played_there():
    """The marking asks for a few seconds after every note: only those are put together, not the whole song."""
    rng, take, end, played = np.random.default_rng(1), audio.Take(), 10.0, []
    for _ in range(300):
        played.append(rng.normal(0, .1, int(rng.integers(0, 700))).astype(np.float32))
        end += len(played[-1]) / audio.RATE
        take.add(played[-1], end)
    whole, rate = np.concatenate(played), audio.RATE // 2
    whole = (whole[:len(whole) // 2 * 2:2] + whole[1::2]) / 2
    for a, b in [(0, None), (-.5, None), (-.5, -.1), (.7, .2), (99, None), *np.sort(rng.uniform(0, end - 10, (60, 2)))]:
        got = take.since(take.start + a, None if b is None else take.start + b)
        first, last = max(0, round(a * rate)), len(whole) if b is None else max(0, round(b * rate))
        silence = max(0, round(-a * rate))
        assert got.dtype == np.float32 and not got[:silence].any() and np.array_equal(got[silence:], whole[first:last])
    assert len(take._parts) == 300


# ---- Songsterr
def test_songsterr_links_and_names():
    from gp100mods.app.tabs_page import songsterr_address
    link = "https://www.songsterr.com/a/wsa/korn-blind-tab-s2743"
    assert songsterr_address(link) == link and songsterr_address("songsterr.com/a/wsa/x-s1") == "https://songsterr.com/a/wsa/x-s1"
    assert songsterr_address("Korn Blind") == "https://www.songsterr.com/?pattern=Korn+Blind"
    for bad in ("", "https://example.com/songsterr.com", "https://songsterr.com.example.org/x", "https://songsterr.com@example.org/"):
        assert songsterr_address(bad) is None


def test_a_downloaded_tab_opens_by_itself(studio, tmp_path, monkeypatch):
    from gp100mods.app import tab_view, tabs_page
    monkeypatch.setattr(tab_view, "available", lambda: False)
    opened = []
    monkeypatch.setattr(tabs_page.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    page = tabs_page.TabsPage(studio)
    fetch, folder = page.library.fetch, tmp_path / "downloads"
    folder.mkdir()
    (folder / "old.gp5").write_bytes(b"old")
    fetch.downloads.directory = folder
    fetch.link.setText("https://example.com")
    fetch.go()
    assert not opened and not fetch.downloads.timer.isActive()
    fetch.link.setText("Korn Blind")
    fetch.go()
    assert opened and fetch.downloads.timer.isActive()
    (folder / "letter.pdf").write_bytes(b"x")
    new = folder / "Blind.gp"
    new.write_bytes(b"half")
    fetch.downloads.look()
    new.write_bytes(b"the whole file")
    fetch.downloads.look()
    assert not page.songs.all                                        # it still grew
    fetch.downloads.look()
    assert [s["title"] for s in page.songs.all.values()] == ["Blind"] and not fetch.downloads.timer.isActive() and new.exists()


# ---- volumes and the delay
def test_the_volumes_in_the_panel_work_at_once(tmp_path, card, monkeypatch):
    import sys
    from PySide6.QtCore import QObject
    from gp100mods.app import listening
    from gp100mods.app.computer_sound import ComputerSound
    from gp100mods.app.session import Plan, Session
    from gp100mods.app.studio import Studio
    from gp100mods.app.volume import PEDAL_MS, SoundPanel
    from gp100mods.app.widgets import label
    import types
    themed_app()

    class Window(QObject):
        editor_page = types.SimpleNamespace(computer=ComputerSound(command=[sys.executable, "-c", """
import sys, json
print(json.dumps({"playing": True, "delay_ms": 20.4}), flush=True)
sys.stdin.read()"""]))
    window = Window()
    computer = window.editor_page.computer
    computer.POSSIBLE = True
    s = Studio(window, tmp_path, card.Recorder, card.Player)
    monkeypatch.setattr(listening.audio, "outputs", lambda: [("phones", "Headphones")])
    monkeypatch.setattr(listening.audio, "default_output", lambda: "phones")
    panel = SoundPanel(s)
    panel.show()
    assert panel.music.value() == 40 and panel.guitar.value() == 40           # careful with ears at the start
    session = Session(s, marking=False)
    session.start(Plan([], 5, 0, np.zeros(44100, np.float32)))
    s.play(np.zeros(100, np.float32))
    panel.music.setValue(50)
    assert session.player.gain == s._player.gain == .25
    session.stop()
    panel.guitar.setValue(30)
    assert computer.volume == 30
    computer.set_volume(60)
    assert panel.guitar.value() == 60
    panel.where.buttons[listening.HERE].click()
    wait(lambda: computer.delay() is not None)
    assert f"{20 + PEDAL_MS} ms" in panel.delay.text() and panel.guitar_on.isChecked() and panel.button.text() == "Listening: Headphones"
    panel.guitar_on.click()
    assert "ms" not in panel.delay.text() and not computer.on and panel.button.text() == "Guitar off"
    panel.where.buttons[listening.PEDAL].click()
    panel.hide()
    s.close()


# ---- the map of a song and its instruments
def test_the_map_of_a_song_finds_bars_and_sections():
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from gp100mods.app.song_parts import SongMap
    themed_app()
    m, got = SongMap(), []
    m.resize(400 + m.TIME, 34)
    m.set_song([0, 2, 4, 6], 8.0, [(1, "Verse"), (3, "Chorus")])
    m.seek.connect(lambda n: got.append(n))
    m.chosen.connect(lambda a, b: got.append((a, b)))
    m.show()
    assert m.sections[0] == (0, "") and m.section_bars(2) == (1, 2) and m.section_bars(3) == (3, 3)
    QTest.mouseClick(m, Qt.LeftButton, pos=QPoint(250, 10))
    QTest.mousePress(m, Qt.LeftButton, pos=QPoint(320, 10))
    QTest.mouseMove(m, QPoint(120, 10))
    QTest.mouseRelease(m, Qt.LeftButton, pos=QPoint(120, 10))
    m.set_place(4.5)
    assert got == [2, (1, 3)] and m.bar() == 2
    QTest.mouseClick(m, Qt.LeftButton, pos=QPoint(450, 10))                  # on the time: nothing
    assert len(got) == 2
    m.hide()


def test_the_panel_of_instruments_keeps_the_mix():
    from gp100mods.app.song_parts import TrackPanel, kind_of
    themed_app()
    tracks = [{"name": "Someone | Vocals", "program": 4, "percussion": False}, {"name": "", "program": 30, "percussion": False},
              {"name": "Kit", "program": 0, "percussion": True}]
    panel, mix, changed = TrackPanel(), {2: [True, False, .5]}, []
    panel.changed.connect(changed.append)
    panel.set_tracks(tracks, mix)
    assert panel.rows[2][1].isChecked() and panel.rows[2][3].value() == 50 and mix[1] == [False, False, 1.0] and not changed
    panel.set_mute(1, True)
    panel.rows[0][3].setValue(120)
    assert mix[1][0] and mix[0][2] == 1.2 and changed == [1, 0]
    assert len({kind_of(t) for t in tracks}) == 3


@pytest.mark.skipif(__import__("shutil").which("node") is None, reason="needs node")
def test_the_band_plays_distorted_guitars_through_an_amplifier(tmp_path):
    """The real synthesizer without a browser: sound in every part, volume that is only volume, no broken samples."""
    import subprocess
    from pathlib import Path
    (tmp_path / "s.atex").write_text(SONG.replace('\\track "Lead" ', '\\track "Lead" {instrument 30} '))
    out = subprocess.run(["node", str(Path(__file__).parent / "band_check.js"), str(tmp_path / "s.atex")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-1500:]
    r = json.loads(out.stdout.splitlines()[-1])
    assert r["patched"] and r["parts"] >= 2 and r["program"] == 30 and r["broken"] == 0 and .02 < r["loud"] < .4 and r["peak"] <= .81
    assert abs(r["quiet"] / r["loud"] - .25) < .02                    # a quarter of the volume: the same sound, a quarter as strong
    assert abs(r["loud"] / r["plain"] - 1) > .05 and abs(r["other"] / r["loud"] - 1) < .1        # it works, and at every rate


def test_an_exercise_opens_after_a_quiz_whatever_its_tempo(studio, monkeypatch):
    """The tempo of the new exercise is set before its notes are there: the quiz's questions are no notes."""
    import sys
    from gp100mods.app.practice_page import PracticePage
    from gp100mods.music.exercises import EXERCISES
    themed_app()
    page, errors = PracticePage(studio), []
    monkeypatch.setattr(sys, "excepthook", lambda *e: errors.append(e[1]))                          # an error in a Qt slot goes there
    quiz = next(e for e in EXERCISES if e.quiz)
    for exercise in (e for e in EXERCISES if not e.quiz):
        page.player.open(quiz)
        page.player.bpm.setValue(41)
        page.player.open(exercise)
        assert not errors and page.player.steps


def test_the_fretboard_opens_the_exercise_of_the_shape_it_shows(studio):
    from types import SimpleNamespace
    from gp100mods.app.fretboard_page import CAGED, PER_STRING, FretboardPage
    from gp100mods.app.main import PRACTICE_PAGE
    from gp100mods.app.widgets import app_settings
    from gp100mods.music.exercises import BY_ID
    app_settings().setValue("scales/system", CAGED)
    page, pages, asked = FretboardPage(studio), [], []
    studio.window = SimpleNamespace(show_page=pages.append)
    studio.practise.connect(lambda *what: asked.append(what))
    for scale in ("major", "ionian", "dorian", "minor_pentatonic", "blues"):
        for system in (CAGED, PER_STRING):
            page.show_scale(scale, "A")
            page.system.set_value(system)
            page._changed()
            for key, shape in page.found.items():
                page.shapes.buttons[key].click()
                page.practise.click()
                exercise, root = BY_ID[asked[-1][0]], asked[-1][1]
                assert root == "A" and pages[-1] == PRACTICE_PAGE
                assert {p for step in exercise.build(studio.instrument, root) for p in step.places} == set(shape.places)
    page.show_scale("major", "A")
    page.shapes.buttons[""].click()                                          # the whole neck: the lowest shape
    assert not page.practise.isHidden() and page.exercise.position == min(page.found.values(), key=lambda s: s.frets).name
    for nothing in ("whole_tone", "maj", "5"):                               # no exercise: a scale without one, a chord, an interval
        page.show_scale(nothing, "A")
        assert page.practise.isHidden()
    app_settings().setValue("scales/system", CAGED)


def test_a_scale_is_practised_in_either_position_system(studio):
    from gp100mods.app.fretboard_page import CAGED, PER_STRING, FretboardPage
    from gp100mods.app.theory_page import TheoryPage
    from gp100mods.app.widgets import app_settings
    app_settings().setValue("scales/system", CAGED)
    page = TheoryPage(studio)
    page.kind.set_value("scale")
    page.root.set_root("D")
    page._fill("dorian")
    assert list(page.positions.buttons) == list("EDCAG") and page.exercise.id == "dorian_caged_E"
    page.system.buttons[PER_STRING].click()
    assert list(page.positions.buttons) == list("1234567") and page.exercise.id == "dorian_nps_1"
    page.positions.buttons["3"].click()
    assert page.exercise.id == "dorian_nps_3"
    page._fill("major")
    page.positions.buttons["1"].click()
    assert page.exercise.id == "major"                                       # the tile's exercise, not a second one
    neck = FretboardPage(studio)                                              # the choice is shared
    assert neck.system.value() == PER_STRING
    neck.show_scale("dorian", "D")
    assert len(neck.shapes.buttons) == 8                                      # whole neck and seven positions
    neck.system.buttons[CAGED].click()
    assert len(neck.shapes.buttons) == 6
    page._fill("minor_pentatonic")                                            # boxes only: nothing to choose
    assert page.system.isHidden() and page.exercise.id == "pent1"
    app_settings().setValue("scales/system", CAGED)
