"""The Update pedal page and the installs behind it, with the fake pedal of test_pedal.py that also answers live editing."""
import json
import threading
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox  # noqa: E402

from conftest import themed_app  # noqa: E402
from fake_og import FakeOg  # noqa: E402
from gp100mods import pedal  # noqa: E402
from gp100mods.app.main import MainWindow  # noqa: E402
from gp100mods.app.update_page import UpdatePage  # noqa: E402
from gp100mods.app.widgets import app_settings  # noqa: E402
from gp100mods.pedal import portable  # noqa: E402
from test_pedal import FakePedal, connect, package, u  # noqa: E402,F401  (package and u are fixtures)


class LivePedal(FakePedal):
    """test_pedal's pedal, which also answers the Editor and refuses the updater while a preset has unsaved changes."""

    def __init__(self, u, mode="opengp100"):
        super().__init__(u, mode)
        self.og = FakeOg()

    def opengp100(self, address, data):
        if self.og.modified and address in (self.u.ENTER_RECOVERY, self.u.USER_BACKUP_BEGIN):
            self.vendor(address, b"\x02")
        else:
            super().opengp100(address, data)

    def handle(self, message):
        address = int.from_bytes(message[9:13], "big")
        if self.mode == "opengp100" and message.startswith(self.u.VENDOR_PREFIX) and address >> 16 == 0x4F47:
            self.vendor(address, self.u.encode(self.og.exchange(address, message[8], self.u.decode(message[13:-1]))))
        elif self.mode == "opengp100" and message.startswith(self.u.VENDOR_PREFIX) and address >> 12 == 0x12001:
            self.vendor(address, self.og.raw_exchange(address, message[8], message[13:-1]))
        else:
            super().handle(message)


@pytest.fixture(scope="module")
def qapp():
    return themed_app()


def wait_for(cond, qapp, ms=15000):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.004)
    return False


@pytest.fixture
def fake(u, monkeypatch):                                                                # noqa: F811
    monkeypatch.setattr(pedal, "_updater", u)
    pedal._versions.clear()
    pedal._firmware.clear()
    return connect(u, LivePedal(u))


@pytest.fixture
def page(qapp, fake, tmp_path):
    p = UpdatePage(app_settings(), lambda: object(), lambda: tmp_path / "official.bin")
    p.resize(840, 640)
    p.show()
    assert wait_for(lambda: p.state == pedal.OPENGP100, qapp)
    yield p
    wait_for(lambda: not p.busy, qapp)
    p.close()


def install(page, qapp, path):
    page.set_package(path)
    page.install()
    assert wait_for(lambda: not page.busy, qapp, 30000)


# ---------------------------------------------------------------- nobody else uses the pedal in the meantime
def test_an_operation_has_the_port_for_itself_from_start_to_end(fake, monkeypatch):
    """The updater opens the port several times. The Editor must not get in between: the updater would stop half way."""
    monkeypatch.setattr(portable, "PORT_WAIT_S", 0.1)
    device, got = fake.u.discover()[0], []

    def other():
        try:
            with fake.u.Midi(device):
                got.append("the port")
        except OSError as e:
            got.append(str(e))

    def ask():
        t = threading.Thread(target=other)
        t.start()
        t.join()
    with portable.hold_port():
        with fake.u.Midi(device):
            pass
        ask()                                              # between two sessions of the same operation
        with fake.u.Midi(device):
            pass
    ask()
    assert "Another part of this app" in got[0] and got[1] == "the port"


def test_the_editor_leaves_the_pedal_alone_during_an_update(qapp, fake, package, tmp_path, official, boxes):     # noqa: F811
    w = MainWindow(firmwares=[], valeton_dir=tmp_path / "v", profile=official[1])
    w.show()
    w.show_page(2)
    try:
        page, editor = w.update_page, w.editor_page
        assert wait_for(lambda: page.state == pedal.OPENGP100, qapp)
        page.set_package(package)
        boxes.click = "Yes"
        page.erase.setChecked(False)
        monkey_backup = tmp_path / "b.ogpbackup"
        page._backup_path = lambda: str(monkey_backup)
        looked, reboot = threading.Event(), fake.reboot

        def reboots(mode):                                 # the pretended pedal is through in no time: it waits until the window was looked at
            reboot(mode)
            if mode == "recovery":
                looked.wait(20)
        fake.reboot = reboots
        page.install()
        assert page.busy and not w.nav_buttons[3].isEnabled() and "finished" in w.nav_buttons[3].toolTip()
        w.show_page(3)                                     # by any other way
        seen, modes = set(), set()                         # all the time, however long this computer takes for it

        def ended():
            if page.busy:
                modes.add(fake.mode)
                seen.add((editor.connected_ok, "recovery" in editor.message.text(), "being updated" in editor.offline_title.text(),
                          editor.open_update_btn.isVisible()))
                if fake.mode == "recovery":
                    looked.set()
            return not page.busy
        assert wait_for(ended, qapp, 30000)
        assert seen == {(False, False, True, False)} and "recovery" in modes
        assert page.step.text().startswith("The new firmware is installed") and monkey_backup.is_file()
        assert w.nav_buttons[3].isEnabled() and wait_for(lambda: editor.connected_ok, qapp)     # and now it connects by itself
    finally:
        wait_for(lambda: not w.update_page.busy, qapp, 30000)
        w.editor_page.shutdown()
        w.close()


# ---------------------------------------------------------------- an install that broke off
@pytest.fixture
def interrupted(fake, package):                                                          # noqa: F811
    """The pedal is in recovery: the install of `package` broke off. -> (path of another firmware file, the plan on disk)"""
    fake.reboot("recovery")
    state = pedal.state_dir()
    state.mkdir(parents=True)
    plan = fake.u.install_plan_path(state, fake.identity)
    plan.write_text(json.dumps({"package": "of another file", "backup": None}))
    fake.u.save_record(state, fake.record)
    return package, plan


def test_another_file_can_be_installed_after_an_interrupted_install(fake, interrupted):
    path, plan = interrupted
    with pytest.raises(pedal.InterruptedInstall):          # never without asking
        pedal.install(path, lambda _: None)
    assert not fake.flashed and plan.is_file()
    log = []
    pedal.install(path, log.append, replace=True)
    assert fake.mode == "opengp100" and not plan.exists() and any("this file is installed" in line for line in log)


def test_a_waiting_backup_is_never_dropped(fake, interrupted):
    path, plan = interrupted
    plan.write_text(json.dumps({"package": "of another file", "backup": "GP100-before-update.ogpbackup"}))
    with pytest.raises(ValueError, match="GP100-before-update.ogpbackup") as error:
        pedal.install(path, lambda _: None, replace=True)
    assert "same file" in str(error.value) and not fake.flashed and plan.is_file()


def test_the_page_asks_before_it_drops_the_interrupted_install(qapp, fake, page, interrupted, boxes, monkeypatch):
    answers = iter((QMessageBox.No, QMessageBox.Yes))
    boxes.click = "Yes"
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: boxes.texts.append(a[2]) or next(answers)))
    assert wait_for(lambda: page.state == pedal.RECOVERY, qapp)
    install(page, qapp, interrupted[0])
    assert "interrupted" in boxes.texts[-1] and not fake.flashed and page.step.text() == "Not started."
    assert wait_for(lambda: page.install_btn.isEnabled(), qapp)
    install(page, qapp, interrupted[0])
    assert wait_for(lambda: not page.busy and fake.mode == "opengp100", qapp, 30000)
    assert page.step.text() == "The new firmware is installed and running."


# ---------------------------------------------------------------- questions and messages
def test_an_install_offers_a_backup_first(qapp, fake, page, package, boxes, tmp_path, monkeypatch):          # noqa: F811
    seen = []

    def answer(box):
        seen.append(box.checkBox())
        assert box.checkBox().isChecked()                  # ticked: the safe way is the one without thinking
        return QMessageBox.Yes
    monkeypatch.setattr(QMessageBox, "exec", answer)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(tmp_path / "mine"), "")))
    install(page, qapp, package)
    assert seen and "Back up" in seen[0].text()
    assert (tmp_path / "mine.ogpbackup").is_file()         # the ending was added: the Restore window lists only such files
    assert "mine.ogpbackup" in page.step.text() and fake.mode == "opengp100"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", "")))
    fake.sent.clear()
    page.install()                                         # no place chosen for the backup: nothing is started
    assert not page.busy


def test_valeton_owners_are_told_to_export_their_presets(qapp, fake, page, package, boxes):                  # noqa: F811
    fake.reboot("stock")
    assert wait_for(lambda: page.state == pedal.STOCK, qapp)
    assert "Valeton V2.1" in page.status_note.text()
    page.set_package(package)
    page.install()                                         # the box is answered with No
    assert "Export your presets with the official GP-100 app first" in boxes.texts[-1] and not page.busy


def test_unsaved_preset_changes_say_where_to_save_them(qapp, fake, page, package, boxes, tmp_path, monkeypatch):     # noqa: F811
    fake.og.modified = True
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(tmp_path / "x.ogpbackup"), "")))
    page.backup()
    assert wait_for(lambda: not page.busy, qapp)
    assert "Open the Effects page and click Save or Discard" in boxes.texts[-1]
    boxes.click = "Yes"
    page._backup_path = lambda: str(tmp_path / "y.ogpbackup")
    install(page, qapp, package)
    assert "Open the Effects page and click Save or Discard" in boxes.texts[-1] and not fake.flashed


def test_a_file_name_without_an_ending_asks_before_it_replaces_a_file(qapp, page, boxes, tmp_path, monkeypatch):
    """The system's own question was about "mine", not about "mine.ogpbackup"."""
    (tmp_path / "mine.ogpbackup").write_bytes(b"older")
    names = iter((str(tmp_path / "mine"), ""))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (next(names), "")))
    page.backup()
    assert "mine.ogpbackup" in boxes.texts[-1] and not page.busy
    assert (tmp_path / "mine.ogpbackup").read_bytes() == b"older"


def test_the_progress_is_in_view_and_names_the_step(qapp, fake, page, package, boxes):                       # noqa: F811
    page.resize(840, 420)
    stages = []
    show = page._show_stage
    page._show_stage = lambda percent=None: (show(percent), stages.append(page.stage.text()))
    boxes.click = "Yes"
    page._backup_path = lambda: str(package.with_suffix(".ogpbackup"))
    page.set_package(package)
    page.install()
    assert "about a minute" in page.step.text() and "Do not unplug the pedal or its power" in page.step.text()
    assert wait_for(lambda: not page.progress_card.visibleRegion().isEmpty(), qapp, 2000)
    wait_for(lambda: False, qapp, 100)
    assert page.progress_card.visibleRegion().boundingRect().height() > 200
    assert wait_for(lambda: not page.busy, qapp, 30000)
    assert "Step 1 of 5: preparing" in stages and any(s.startswith("Step 3 of 5: sending the firmware, ") for s in stages)
    assert any(s.startswith("Step 5 of 5: starting the new firmware") for s in stages)


def test_errors_are_told_without_numbers():
    from gp100mods.app.update_page import explain
    lost = explain("[Errno 19] Pedal disconnected")
    assert "Errno" not in lost and "Check the USB cable" in lost
    assert explain("[Errno 13] Permission denied: '/dev/snd/midiC1D0'") == "Permission denied: '/dev/snd/midiC1D0'"


def test_no_pedal_and_an_old_pedal_are_explained_once(qapp, fake, page):
    portable._system.usb = lambda: []
    assert wait_for(lambda: page.state == pedal.NONE, qapp)
    assert page.status.text() == "No pedal found" and page.step_recovery.isHidden()
    page.state = pedal.OPENGP100_OLD
    page._update_buttons()
    assert page.step_recovery.isVisible()                  # a step of its own, and the later steps count on
    assert [s.number.number for s in (page.step_connect, page.step_recovery, page.step_file, page.step_install)] == [1, 2, 3, 4]


def test_a_slow_pedal_is_not_old_for_ever(fake, monkeypatch):
    """It missed the first questions while it was starting: the app must notice when it answers."""
    fake.old = True
    assert pedal.status()[0] == pedal.OTHER and pedal.status()[0] == pedal.OPENGP100_OLD
    fake.old = False
    assert pedal.status()[0] == pedal.OPENGP100_OLD        # not asked again at once: the question takes half a second
    monkeypatch.setattr(pedal, "OLD_RECHECK_S", 0)
    assert pedal.status()[0] == pedal.OPENGP100
    fake.old = True
    assert pedal.status()[0] == pedal.OPENGP100            # and what it can do does not change while it is connected


def test_the_versions_of_the_pedal_and_of_the_file(page, fake, qapp, tmp_path, monkeypatch):          # noqa: F811
    from gp100mods import update_file
    assert page.pedal_version is None and page.version_note.isHidden()                       # this pedal is too old to tell
    fake.og.protocol = 15
    fake.og.version = "0.19.5"
    pedal._firmware.clear()
    page.poll()
    assert wait_for(lambda: page.version_note.text() == "Pedal: 0.19.5", qapp)
    monkeypatch.setattr(update_file, "inspect", lambda path: update_file.Info(True, "ready", version="0.20.0"))
    page.set_package(tmp_path / "new.bin")
    assert page.version_note.text() == "Pedal: 0.19.5, this file: 0.20.0" and not page.version_note.isHidden()
    pedal._firmware.clear()


def test_the_version_in_a_firmware():
    from gp100mods import features
    assert features.firmware_version(b"xx GP100-VERSION-0.20.0\0yy") == "0.20.0"
    assert features.firmware_version(b"GP100-VERSION-") is None and features.firmware_version(b"") is None
