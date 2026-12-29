"""The sound button and its panel: one choice of where the player listens, the output of this computer, and only the volumes that do something."""
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QObject, Qt, Signal  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from conftest import themed_app  # noqa: E402
from gp100mods import i18n  # noqa: E402
from gp100mods.app import listening, volume  # noqa: E402
from gp100mods.app.listening import HERE, OTHER, PEDAL, Listening  # noqa: E402
from gp100mods.app.sound_buffers import AUTO, FAST  # noqa: E402
from gp100mods.app.widgets import app_settings  # noqa: E402

PHONES, IRIG = ("phones", "Headphones (Realtek Audio)"), ("irig", "Speakers (iRig HD X)")


class Computer(QObject):
    """A ComputerSound without a process."""
    changed, volumeChanged, level = Signal(), Signal(), Signal(float)
    POSSIBLE = True

    def __init__(self):
        super().__init__()
        self.on, self.error, self.output, self.volume, self.state, self.log, self.fails = False, "", "", 40, {}, [], ""
        self.buffers = type("Choice", (), {"mode": AUTO, "others": 50})()

    def start(self):
        self.on, self.error = not self.fails, self.fails
        self.log.append(("start", self.output))
        self.changed.emit()

    def stop(self):
        if self.on:
            self.on = False
            self.log.append("stop")
            self.changed.emit()

    def restart(self):
        if self.on:
            self.stop()
            self.start()

    def delay(self):
        return 9 if self.on else None

    def set_volume(self, v):
        self.volume = v

    def set_others(self, v):
        self.buffers.others = v


class Studio(QObject):
    volumeChanged = Signal()

    def __init__(self, computer):
        super().__init__()
        self.computer, self.place, self.music = computer, Listening(computer), 40

    def percent(self):
        return self.music

    def set_volume(self, v):
        self.music = v


@pytest.fixture
def system(monkeypatch):
    app = themed_app()
    app_settings().remove("sound")
    app_settings().remove("practice/output")
    s = type("System", (), {"outputs": [PHONES, IRIG], "default": "phones"})()
    monkeypatch.setattr(listening.audio, "outputs", lambda: list(s.outputs))
    monkeypatch.setattr(listening.audio, "default_output", lambda: s.default)
    monkeypatch.setattr(listening.audio, "pedal_output", lambda: "pedal")
    s.app = app
    yield s
    app_settings().remove("sound")
    app_settings().remove("practice/output")


# ---- where everything goes
def test_the_three_places(system):
    c = Computer()
    p = Listening(c)
    assert p.where == PEDAL and p.output() == "pedal" and p.name() == "Pedal"
    p.choose(HERE)                                                    # the guitar starts with it
    assert c.on and c.log == [("start", "")] and p.output() == "phones" and p.name() == PHONES[1]
    p.choose_output("irig")                                           # and moves
    assert c.log[1:] == ["stop", ("start", "irig")] and p.output() == "irig"
    p.choose(OTHER)                                                   # it comes from the pedal's jacks: never twice
    assert not c.on and p.output() == "phones"                        # each place remembers its own output
    p.choose_output("irig")
    assert p.output() == "irig" and not c.on
    again = Listening(Computer())                                     # the next start of the app
    assert again.where == OTHER and again.output() == "irig"
    p.choose(HERE)
    c = Computer()
    assert Listening(c).where == HERE and not c.on                    # not before the pedal is there: test_the_guitar_starts_as_it_was_left


def test_the_guitar_starts_as_it_was_left(system, monkeypatch):
    here = [False]
    monkeypatch.setattr(listening.audio, "pedal_is_here", lambda: here[0])

    def next_start():
        c = Computer()
        return Listening(c), c
    p, c = next_start()
    assert p.resume() and not c.on                                    # never chosen
    p.choose(HERE)
    p.choose_output("irig")
    p, c = next_start()
    assert not p.resume() and not c.on and not c.log                  # the pedal is not there yet: no error, ask again
    here[0] = True
    assert p.resume() and c.log == [("start", "irig")]
    p.turn_off()
    p, c = next_start()
    assert p.resume() and not c.on                                    # it was switched off
    p.turn_on()
    p.choose(PEDAL)
    p, c = next_start()
    assert p.resume() and not c.on                                    # listens on the pedal


@pytest.mark.parametrize("old, where", [("", PEDAL), ("pedal", PEDAL), ("system", OTHER)])
def test_the_choice_of_0_6_0_is_taken_over(system, old, where):
    if old:
        app_settings().setValue("practice/output", old)
    assert Listening(Computer()).where == where


def test_nonsense_in_the_settings(system):
    app_settings().setValue("sound/where", "the moon")
    assert Listening(Computer()).where == PEDAL
    app_settings().setValue("sound/where", HERE)
    c = Computer()
    c.POSSIBLE = False                                                # settings of another system
    assert Listening(c).where == PEDAL and Listening(None).choices() == (PEDAL, OTHER)


def test_an_output_that_is_unplugged_and_comes_back(system):
    p, moved = Listening(Computer()), []
    p.choose(OTHER)
    p.choose_output("irig")
    p.changed.connect(lambda: moved.append(p.way()))
    system.outputs = [PHONES]
    assert p.output() == "phones" and p.missing() == IRIG[1]          # not silent
    system.app.processEvents()
    assert len(moved) == 1
    system.outputs = [PHONES, IRIG]
    assert p.output() == "irig" and not p.missing()
    system.app.processEvents()
    assert len(moved) == 2 and moved[0] != moved[1]
    p.output()
    system.app.processEvents()
    assert len(moved) == 2


def test_the_fast_way_brings_the_apps_sounds_along(system):
    """The headphones are its alone: the app must play to the default output, which it hears."""
    c = Computer()
    c.buffers.mode = FAST
    p, moved = Listening(c), []
    p.changed.connect(lambda: moved.append(p.way()))
    p.choose(HERE)
    p.choose_output("irig")
    system.default = "pedal"                                          # it passes for the default now
    assert p.output() == "pedal" and p.name() == IRIG[1]
    del moved[:]
    c.state = {"fast": "all"}
    c.changed.emit()
    assert not moved
    system.default, c.state = "phones", {"fast": "no"}                # refused: the usual way
    c.changed.emit()
    c.changed.emit()
    assert len(moved) == 1 and p.output() == "irig"


def test_the_outputs_of_a_linux_without_pactl(monkeypatch):
    import json
    from types import SimpleNamespace
    from gp100mods.music import audio
    node = lambda n, name, kind="Audio/Sink", **more: {"id": n, "info": {"props": {"node.name": name, "media.class": kind, **more}}}      # noqa: E731
    things = [node(41, "alsa_output.iRig", **{"node.description": "iRig"}), node(42, "alsa_output.usb-OpenGP100"), node(43, "mic", "Audio/Source"),
              {"id": 1, "info": None}, {"id": 2, "metadata": [{"key": "default.audio.sink", "value": {"name": "alsa_output.iRig"}}]}]
    said = {"now": json.dumps(things)}
    monkeypatch.setattr(audio, "WINDOWS", False)
    monkeypatch.setattr(audio.shutil, "which", lambda name: None)
    monkeypatch.setattr(audio.subprocess, "run", lambda command, **_: SimpleNamespace(stdout=said["now"] if command == ["pw-dump"] else ""))
    assert audio.outputs() == [("alsa_output.iRig", "iRig")] and audio.default_output() == "alsa_output.iRig"
    assert audio.pedal_output() == "alsa_output.usb-OpenGP100"
    monkeypatch.setattr(audio.listen, "WINDOWS", False)
    assert not audio.listen.plays_on_the_pedal()
    things[-1]["metadata"][0]["value"]["name"] = "alsa_output.usb-OpenGP100"
    said["now"] = json.dumps(things)
    assert audio.listen.plays_on_the_pedal()                          # the guitar would come back to the pedal
    for said["now"] in ("", "not json", "[]", "{}"):
        assert audio.outputs() == [] and audio.default_output() is None and audio.pedal_output() is None


def test_the_outputs_of_a_linux_that_speaks_ukrainian(monkeypatch):
    """The JSON of pactl says "(null)" for such a name, its text has it."""
    from gp100mods.music import audio
    text = ("Sink #54\n\tState: RUNNING\n\tName: alsa_output.usb-Arctis\n\tDescription: Arctis Nova 5 Аналогове стерео\n\tProperties:\n"
            "\t\tdevice.description = \"x\"\n\nSink #55\n\tName: alsa_output.usb-OpenGP100\n\tDescription: OpenGP100\n\n"
            "Sink #56\n\tName: nameless\n\tDescription: (null)\n")
    monkeypatch.setattr(audio, "WINDOWS", False)
    monkeypatch.setattr(audio.shutil, "which", lambda name: "/usr/bin/pactl")
    monkeypatch.setattr(audio, "_pactl", lambda *command: text if command == ("list", "sinks") else "")
    assert audio.outputs() == [("alsa_output.usb-Arctis", "Arctis Nova 5 Аналогове стерео"), ("nameless", "nameless")]


# ---- the panel
@pytest.fixture
def panel(system):
    p = volume.SoundPanel(Studio(Computer()))
    p.computer.log.clear()
    p.button.show()
    yield p
    p.hide()
    p.button.close()


def names(p):
    return [level.name.text() for level in p.levels if not level.isHidden()]


def test_only_volumes_that_do_something(panel):
    panel.button.click()
    assert panel.isVisible() and names(panel) == ["Guitar", "Music", "Other programs", "Pedal"][1::2] and panel.output_row.isHidden()
    panel.where.buttons[HERE].click()
    assert names(panel) == ["Guitar", "Music", "Pedal"] and not panel.output_row.isHidden() and panel.guitar_on.isChecked()
    assert "13 ms" in panel.delay.text() and not panel.more.isHidden()
    panel.computer.buffers.mode = FAST
    panel.computer.changed.emit()
    assert "Other programs" in names(panel)
    panel.others.setValue(80)
    assert panel.computer.buffers.others == 80
    panel.where.buttons[OTHER].click()
    assert names(panel) == ["Music", "Pedal"] and not panel.computer.on and panel.more.isHidden()
    panel.button.click()
    assert not panel.isVisible()


def test_the_list_of_outputs(panel, system):
    panel.listening.choose(OTHER)
    panel.show()
    box = panel.output
    texts = lambda: [box.itemText(i) for i in range(box.count())]     # noqa: E731
    assert texts() == [f"System default: {PHONES[1]}", PHONES[1], IRIG[1]] and box.currentIndex() == 0
    box.setCurrentIndex(2)
    box.activated.emit(2)
    assert panel.listening.output() == "irig" and "iRig" in panel.button.toolTip()
    system.outputs = [PHONES]
    panel._look()
    assert texts()[-1] == f"{IRIG[1]} (not plugged in)" and box.currentIndex() == 2 and "not plugged in" in panel.problem.text()
    assert not panel.problem.isHidden() and not panel.button.isChecked() and "not plugged in" in panel.button.toolTip()
    system.outputs = [PHONES, IRIG]
    panel._look()
    assert panel.problem.isHidden() and panel.button.isChecked() and box.currentIndex() == 2


def test_a_guitar_that_does_not_start_is_said_on_the_button(panel):
    panel.computer.fails = "Another program is recording from the pedal."
    panel.listening.choose(HERE)
    assert panel.button.full == "Sound did not start" and "Another program" in panel.button.toolTip() and not panel.button.isChecked()
    panel.button.click()
    assert panel.problem.text() == panel.computer.fails and not panel.guitar.isEnabled()
    panel.computer.fails = ""
    panel.guitar_on.click()
    assert panel.computer.on and panel.problem.isHidden() and panel.guitar.isEnabled() and panel.button.full.startswith("Listening: Headphones")
    panel.guitar_on.click()
    assert not panel.computer.on and panel.button.full == "Guitar off" and panel.listening.where == HERE


def test_the_pedals_volume(panel):
    sent = []
    panel.masterMoved.connect(sent.append)
    assert not panel.master.isEnabled()
    panel.show_master(60)
    assert panel.master.isEnabled() and panel.master.value() == 60 and panel.master_level.number.text() == "60" and not sent
    panel.master.setValue(70)
    QTest.qWait(volume.MASTER_SEND_MS + 60)
    assert sent == [70]
    panel.show_phones(True)
    assert panel.master_level.what.text() == "its headphones"


def test_cut_tops_show_in_the_bar_with_the_panel_closed(panel):
    light, computer = panel.light, panel.computer
    assert light.isHidden()                                        # nothing comes over USB: no empty meter
    panel.listening.choose(HERE)
    assert not light.isHidden() and not panel.isVisible() and light.word.text() == "Guitar"
    computer.level.emit(1.0)
    assert light.word.text() == "CLIP" and light.meter.cut
    light.show()
    QTest.mouseClick(light, Qt.LeftButton)
    computer.stop()
    assert light.isHidden() and light.word.text() == "Guitar"
    light.close()


def test_the_guitars_level_and_the_lamp_for_cut_tops(panel):
    computer = panel.computer
    panel.listening.choose(HERE)
    panel.show()
    computer.level.emit(.3)
    assert panel.guitar_level.name.text() == "Guitar" and panel.meter.now > -48 and panel.meter.isVisible()
    computer.level.emit(1.0)                                       # the pedal's tops are cut off
    assert panel.guitar_level.name.text() == "CLIP" and panel.meter.cut
    computer.stop()                                                # off: the meter is empty again
    assert panel.guitar_level.name.text() == "Guitar" and not panel.meter.cut


def test_escape_closes_it(panel):
    panel.show()
    QTest.keyClick(panel, Qt.Key_Escape)
    assert not panel.isVisible()


@pytest.mark.parametrize("language", ["en", "ru"])
def test_every_text_has_room(monkeypatch, system, language):
    texts = i18n.load("ru") if language == "ru" else {}
    tr = lambda text, **values: texts.get(text, text).format(**values)          # noqa: E731
    monkeypatch.setattr(volume, "tr", tr)
    monkeypatch.setattr(volume, "SAYS", {k: tr(v) for k, v in volume.SAYS.items()})
    c = Computer()
    c.buffers.mode = FAST
    beat = type("Beat", (), {"volume": volume.NoWheelSlider(Qt.Vertical)})()
    p = volume.SoundPanel(Studio(c), beat)
    p.setFixedWidth(p.W)
    p.listening.choose(HERE)
    p.show()
    system.app.processEvents()
    assert p.layout().minimumSize().width() <= p.W
    for level in p.levels:
        for text in (level.name, level.what):
            assert text.sizeHint().width() <= level.width(), text.text()
    for b in p.where.buttons.values():
        assert b.sizeHint().width() <= b.width(), b.text()
    p.hide()
