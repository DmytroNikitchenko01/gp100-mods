"""Memory dump over the Editor connection (pedal/memory_dump.py) against the fake pedal (same rules as the firmware's MEMORY_READ)."""
import io
import json
import zipfile

import pytest

from gp100mods.pedal import memory_dump as M
from tests.fake_og import FakeOg


def test_flash_dump_is_byte_exact_and_skips_blank_blocks():
    fake = FakeOg()
    fake._memory_setup()
    fake.memory[0x60000000][0x123456] = 0x42                        # inside a block, not at its start
    fake.memory[0x60000000][0x200000:0x201000] = b"\x00" * 4096     # a block of zeros is blank too
    seen = []
    data = M.dump(fake, M.FLASH_ONLY, "OpenGP100", lambda t, f: seen.append(f))
    files = M.open_dump(io.BytesIO(data))
    assert files["flash"] == bytes(fake.memory[0x60000000])
    info = files["dump.json"]
    assert info["format"] == 1 and info["regions"][0]["address"] == "0x60000000" and info["regions"][0]["size"] == 0x800000
    reads = [c for c in fake.calls if c[0] == M.MEMORY_READ]
    assert len(reads) == 1 + 2048 + 3 * 31                          # a first probe, one per blank block, 32 per block with data
    assert seen[-1] == 1.0 and seen == sorted(seen)


def test_a_region_the_pedal_refuses_is_skipped_and_recorded():
    fake = FakeOg()
    data = M.dump(fake, ("itcm", "flash"), "OpenGP100")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert sorted(z.namelist()) == ["dump.json", "flash.bin"]
        info = json.loads(z.read("dump.json"))
    assert info["regions"][0] == {"name": "itcm", "address": "0x00000000", "skipped": "refused by the pedal"}


def test_every_request_is_seven_bit_clean():
    fake = FakeOg()                                                 # raw_exchange asserts payload bytes <= 0x7F
    M.dump(fake, ("sdram",), "x")
    assert all(b <= 0x7F for c in fake.calls for b in c[2])


def test_old_firmware_without_the_command_gives_a_clear_message():
    class Old:
        def raw_exchange(self, *a, **k):
            raise TimeoutError()
    with pytest.raises(ValueError, match="Update the pedal's firmware"):
        M.dump(Old(), M.FLASH_ONLY)


def test_wrong_address_in_the_reply_is_an_error():
    class Liar(FakeOg):
        def raw_exchange(self, address, cls, payload, reply=True):
            r = super().raw_exchange(address, cls, payload, reply)
            return r[:1] + b"\x00" * 8 + r[9:]
    with pytest.raises(ValueError, match="another address"):
        M.dump(Liar(), M.FLASH_ONLY)


def test_cancel_stops_the_read():
    fake = FakeOg()
    with pytest.raises(M.Cancelled):
        M.dump(fake, M.FLASH_ONLY, cancelled=lambda: len(fake.calls) > 10)


def test_unknown_format_is_refused(tmp_path):
    p = tmp_path / "d.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("dump.json", json.dumps({"format": 99, "regions": []}))
    with pytest.raises(ValueError, match="format"):
        M.open_dump(p)


# ---------------------------------------------------------------- the app: Settings (sidebar, any tab) > Pedal memory
def _wait(qapp, cond, ms=8000):
    import time
    end = time.time() + ms / 1000
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def window(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication
    from tests import fake_og
    qapp = QApplication.instance() or QApplication([])
    fake_og.CURRENT = FakeOg()
    fake_og.CURRENT.protocol = 9
    monkeypatch.setenv("GP100_EDITOR_CONNECTOR", "tests.fake_og:connect_current")
    from gp100mods.app.main import MainWindow
    from gp100mods.app.widgets import app_settings
    app_settings().setValue("editor/usb_mode_asked", True)           # no first-run card in the way
    w = MainWindow(firmwares=[], valeton_dir=tmp_path / "v")
    w.show_page(0)                                                    # OpenGP100 tab: the Editor is hidden and not connected
    w.show()
    yield qapp, w, fake_og.CURRENT
    from PySide6.QtCore import QThreadPool
    QThreadPool.globalInstance().waitForDone(10000)                   # the OpenGP100 tab's preview job, before the window goes
    w.editor_page.shutdown()
    w.close()


def test_sidebar_settings_connects_from_another_tab_and_saves_a_flash_dump(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    qapp, w, fake = window
    fake._memory_setup()
    fake.memory[0x60000000][0x7e7000:0x7e7010] = b"settings record!"
    out = tmp_path / "dump.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    assert not w.editor_page.connected_ok
    w.settings_btn.click()
    dlg = w.editor_page._settings
    assert dlg is not None and dlg.isVisible()
    assert _wait(qapp, lambda: w.editor_page.connected_ok)           # the window asked for the pedal
    assert dlg.settings_ok and dlg.picker.isEnabled() and dlg.memory.save_btn.isEnabled()
    dlg.pages.setCurrentRow(2)
    dlg.memory.save_btn.click()
    assert _wait(qapp, lambda: not dlg.memory.running, 30000)
    assert dlg.memory.note.text() == "Saved dump.zip"
    files = M.open_dump(out)
    assert files["flash"] == bytes(fake.memory[0x60000000])
    assert files["dump.json"]["pedal"] == "OpenGP100 (editing protocol 9)"
    dlg.reject()
    assert _wait(qapp, lambda: not w.editor_page.connected_ok)       # closed on another tab: the port is given back


def test_cancel_and_close_while_dumping(window, tmp_path, monkeypatch):
    import threading
    from PySide6.QtWidgets import QFileDialog
    qapp, w, fake = window
    out = tmp_path / "dump.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    real, reads, go_on = fake.raw_exchange, [], threading.Event()

    def stops_midway(address, cls, payload, reply=True):              # the fake pedal is fast: hold the dump until the click was made
        if address == M.MEMORY_READ:
            reads.append(1)
            if len(reads) == 200:
                go_on.wait(20)
        return real(address, cls, payload, reply)
    fake.raw_exchange = stops_midway
    w.settings_btn.click()
    dlg = w.editor_page._settings
    assert _wait(qapp, lambda: w.editor_page.connected_ok)
    dlg.memory.choices[1][0].setChecked(True)                         # Flash and RAM: long enough to cancel
    dlg.memory.save_btn.click()
    assert _wait(qapp, lambda: dlg.memory.bar.value() > 0)
    dlg.memory.cancel_btn.click()
    go_on.set()
    assert _wait(qapp, lambda: not dlg.memory.running, 30000)
    assert dlg.memory.note.text() == "Cancelled." and not out.exists()
    assert not w.editor_page.dumping
    reads.clear()
    go_on.clear()
    dlg.memory.save_btn.click()                                       # again, and close the window meanwhile
    assert _wait(qapp, lambda: dlg.memory.bar.value() > 0)
    dlg.reject()
    go_on.set()
    assert _wait(qapp, lambda: not w.editor_page.dumping, 30000)
    assert not out.exists()


def test_dump_error_shows_on_the_page_not_in_the_editor(window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    qapp, w, fake = window
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "d.zip"), ""))
    w.settings_btn.click()
    dlg = w.editor_page._settings
    assert _wait(qapp, lambda: w.editor_page.connected_ok)
    real = fake.raw_exchange

    def liar(address, cls, payload, reply=True):
        r = real(address, cls, payload, reply)
        return r[:1] + b"\x00" * 8 + r[9:] if address == M.MEMORY_READ else r
    fake.raw_exchange = liar
    dlg.memory.save_btn.click()
    assert _wait(qapp, lambda: not dlg.memory.running, 30000)
    assert "another address" in dlg.memory.note.text()
    assert "another address" not in w.editor_page.message.text()
    dlg.reject()


def test_settings_on_a_fresh_install_replace_the_first_run_card(window):
    from gp100mods.app.widgets import app_settings
    qapp, w, fake = window
    app_settings().remove("editor/usb_mode_asked")                    # a fresh install
    w.settings_btn.click()
    dlg = w.editor_page._settings
    assert _wait(qapp, lambda: w.editor_page.connected_ok and dlg.settings_ok)
    assert not hasattr(w.editor_page, "_first_run")                    # no card on top of the Settings window
    dlg.picker.buttons["auto"].setChecked(True)
    dlg.accept()
    assert _wait(qapp, lambda: fake.saved_limits is not None and fake.saved_limits[2] is False)
    assert app_settings().value("editor/usb_mode_asked", False, type=bool)
