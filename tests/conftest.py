"""Shared fixtures: a tiny synthetic OpenGP100-style update file (no real firmware needed)."""
import warnings
import os
import struct
import sys
import tempfile
from pathlib import Path

import hashlib

import pytest

# GUI tests must never open real windows on the developer's screen
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GP100_NO_UPDATE_CHECK"] = "1"      # tests never touch the network
os.environ["GP100_LANG"] = "en"                # not the language the developer uses the app in

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gp100mods.pedal import portable      # noqa: E402

# A pedal may be plugged into the developer's computer, with somebody using it: tests never see it. Replaced for the whole run and
# not per test, because a background thread can outlive the test that started it.
portable._system = portable._System(usb=lambda: [], raw_midi=lambda: {})


_turn = None                                   # the open lock file: the system frees it when this process ends, however it ends


def pytest_configure(config):
    """Two full test runs at once overload a computer, so the second one waits for the first. A run of chosen files or tests (-k, -m, --lf)
    never waits, and GP100_NO_TEST_LOCK=1 switches this off. The path is also used by scripts outside this repository."""
    global _turn
    o = config.option
    full = all(Path(a).is_dir() for a in config.args) and not (o.keyword or o.markexpr or o.collectonly or getattr(o, "lf", False))
    if not full or hasattr(config, "workerinput") or os.environ.get("GP100_NO_TEST_LOCK") == "1":
        return
    try:
        import fcntl
    except ImportError:                        # Windows
        return
    _turn = open(f"/tmp/gp100-tests-{os.getuid()}.lock", "a")
    try:
        fcntl.flock(_turn, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        with config.pluginmanager.getplugin("capturemanager").global_and_fixture_disabled():
            print("Waiting for another full test run to end (GP100_NO_TEST_LOCK=1: do not wait)", flush=True)
        fcntl.flock(_turn, fcntl.LOCK_EX)


def make_stock(path: Path):
    """A fake 4-section FRMW file with the stock section sizes (contents are arbitrary)."""
    sizes = [0x1000, 0x4000, 0x28500, 0x78000]
    secs = [bytes([i + 1]) * s for i, s in enumerate(sizes)]
    table, off = b"", 0x20
    for s in secs:
        table += struct.pack("<II", off, len(s)); off += len(s)
    body = table + b"".join(secs)
    head = bytearray(b"FRMW" + bytes(0x2C))
    struct.pack_into("<I", head, 4, len(body)); head[0x10:0x15] = b"GP100"; head[0x0E] = sum(body) & 0xFF
    path.write_bytes(bytes(head) + body)


SLOT_HEADER = struct.pack("<7I4s", 0x080020, 0x34951, 0x0B4971, 0x26B179, 0x55555555, 0xAAAAAAAA, 0xA5A5A5A5, b"V210")


def make_opengp_update(path: Path, *, zero_word=False, entry=9, marker=True, used=None):
    """What OpenGP100's own build produces (target gp100_stock_slot + template): a 4-section update file whose section 0 is the
    slot image (header, ITCM trampoline, code, rhythm banks), 0xFF elsewhere. Contents are fake; only the layout is real.
    `used` = section-0 offset where to put a stray non-0xFF byte (to model a build that uses our reserved areas)."""
    sizes = [0x29FAEC, 0x4000, 0x28500, 0x78000]
    secs = [bytes([i + 1]) * s for i, s in enumerate(sizes)]
    sec0 = bytearray(b"\xff" * sizes[0])
    hdr = bytearray(SLOT_HEADER)
    if zero_word:
        hdr[12:16] = bytes(4)                                    # SDRAM payload length 0: the vendor bootloader refuses it
    sec0[:0x20] = hdr
    struct.pack_into("<2I", sec0, 0x20, 0x20020000, entry)       # ITCM trampoline vectors: stack, Thumb entry
    if marker:
        sec0[0x1000:0x1017] = b"GP100-FACTORY-PRESETS-1"          # capability marker (features.supports_presets)
    sec0[0xB3DDC:0xB3DDC + 0x935E4] = bytes(0x935E4)              # rhythm samples at flash 0x133DDC
    sec0[0x147414:0x147414 + 0x447E] = bytes(0x447E)              # rhythm patterns at flash 0x1C7414
    sec0[-12:] = b"OGPSCHM1" + struct.pack("<I", 1)             # user-data schema tag at the very end of section 0
    if used is not None:
        sec0[used] = 0x12
    secs[0] = bytes(sec0); secs[2] = bytes(40 * 0x1020)
    table, off = b"", 0x20
    for x in secs:
        table += struct.pack("<II", off, len(x)); off += len(x)
    body = table + b"".join(secs)
    head = bytearray(b"FRMW" + bytes(0x2C))
    struct.pack_into("<I", head, 4, len(body)); head[0x10:0x15] = b"GP100"; head[0x0E] = sum(body) & 0xFF
    path.write_bytes(bytes(head) + body)


@pytest.fixture
def update_file(tmp_path):
    """An OpenGP100 update file as this app expects it: OpenGP100's build output + opengp100.finish."""
    from gp100mods.opengp100 import finish
    raw = tmp_path / "raw.bin"; make_opengp_update(raw)
    out = tmp_path / "base.bin"
    out.write_bytes(finish.finish(raw.read_bytes()))
    return out


def profile_for(data: bytes):
    """A valeton.Profile describing a synthetic 'official' file (the real hashes are not needed in tests)."""
    from gp100mods import frmw, valeton
    secs = frmw.parse(data)["sections"]
    h = lambda b: hashlib.sha256(b).hexdigest()          # noqa: E731
    parts = [data[x["file_offset"]:x["file_end"]] for x in secs[1:4]]
    return valeton.Profile("Synthetic Official FW", h(data), len(data), h(data[:0x30]),
                           tuple(len(p) for p in parts), tuple(h(p) for p in parts))


@pytest.fixture
def official(tmp_path):
    """(path of a synthetic official update file, its Profile)"""
    p = tmp_path / "official.bin"
    make_stock(p)
    return p, profile_for(p.read_bytes())


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path):
    """The app keeps its settings (QSettings) in the user's config folder: every test gets its own empty one, so tests never see each
    other's settings (for example the USB mode) and never touch the user's real ones."""
    try:
        from PySide6.QtCore import QSettings
    except ImportError:
        yield
        return
    QSettings.setDefaultFormat(QSettings.IniFormat)          # not NativeFormat: that is the registry on Windows
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "qsettings"))
    yield


@pytest.fixture(autouse=True)
def _no_effects_of_another_pedal():
    """The catalog is made once for all tests and remembers the user effects of the pedal that a test pretended."""
    yield
    from gp100mods.editor import model
    if model.catalog.cache_info().currsize:
        model.catalog().set_user_fx({})


@pytest.fixture(autouse=True)
def _no_real_pedal(tmp_path, monkeypatch):
    """A test may connect a fake pedal (portable.install); the next one starts without a pedal again. Device records and install
    plans go into the test's own folder, not the user's."""
    monkeypatch.setattr(portable, "_system", portable._system)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state-home"))
    yield


class Boxes:
    """The message boxes of a test: nobody is there to click them, so the test names the button. `texts` has what they said."""

    def __init__(self):
        self.texts, self.click = [], None          # click: the text of the button to press, None = the one that changes nothing

    def run(self, box):
        from PySide6.QtWidgets import QMessageBox as B
        self.texts.append(box.text())
        named = next((b for b in box.buttons() if b.text().replace("&", "") == self.click), None)
        (named or next(b for kind in (B.Close, B.Cancel, B.No, B.Ok) if (b := box.button(kind)))).click()
        return box.result()

    def question(self, _parent, _title, text, *_):
        from PySide6.QtWidgets import QMessageBox as B
        self.texts.append(text)
        return B.Yes if self.click == "Yes" else B.No

    def tell(self, _parent, _title, text, *_):
        self.texts.append(text)


@pytest.fixture(autouse=True)
def boxes(monkeypatch):
    seen = Boxes()
    if "PySide6.QtWidgets" in sys.modules:
        from PySide6.QtWidgets import QMessageBox
        monkeypatch.setattr(QMessageBox, "exec", lambda box: seen.run(box))
        monkeypatch.setattr(QMessageBox, "question", staticmethod(seen.question))
        for kind in ("information", "warning", "critical"):
            monkeypatch.setattr(QMessageBox, kind, staticmethod(seen.tell))
    return seen


def settings_of_their_own():
    """Also for a script outside pytest that only borrows `themed_app`: there the fixture above does not run, and the app's settings would be the
    real ones of whoever works on this computer."""
    from PySide6.QtCore import QSettings
    if QSettings.defaultFormat() != QSettings.IniFormat:
        QSettings.setDefaultFormat(QSettings.IniFormat)
        QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, tempfile.mkdtemp(prefix="gp100mods-settings-"))


def themed_app():
    """The application as the user sees it, with its own theme and font. The style and the font of the system have other sizes on every
    system: without the theme the layout tests passed on Linux and failed on Windows."""
    from PySide6.QtWidgets import QApplication
    from gp100mods.app import theme
    from gp100mods.app.workers import collect_garbage_here
    settings_of_their_own()
    app = QApplication.instance() or QApplication([])
    collect_garbage_here(app)
    if not app.styleSheet():
        app.theme_pictures = tempfile.TemporaryDirectory()      # lives as long as the application
        theme.apply(app, Path(app.theme_pictures.name))
    return app


@pytest.fixture(autouse=True)
def _windows_end_with_their_test():
    """Every Editor page owns a USB thread; a test that built a whole window must not leave it running (it aborts the interpreter at exit).
    And a window that is only dropped waits for Python's cycle collector. If that runs in the thread of a conversion, Shiboken deletes
    the widgets one by one in any order, and the interpreter dies in a later test. So they are deleted here, like app.main.run does."""
    yield
    if "PySide6.QtWidgets" not in sys.modules:
        return
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget
    if QApplication.instance() is None:
        return
    if QApplication.mouseButtons() != Qt.NoButton:           # a press without a release: with a button down no tip comes in any later test
        nobody = QWidget()
        QTest.mouseRelease(nobody, Qt.LeftButton)
        nobody.deleteLater()
    from gp100mods.app.editor_page import EditorPage
    for widget in QApplication.allWidgets():
        if isinstance(widget, EditorPage):
            widget.shutdown()
    for window in QApplication.topLevelWidgets():
        window.hide()
        window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


@pytest.fixture(autouse=True)
def _keep_catalog_limits():
    """The Editor changes the shared catalog's limits and its list of the pedal's effects when it talks to the (fake) pedal: the next test gets the original."""
    from gp100mods.editor import model
    cat = model.catalog()
    saved = (cat.cpu_budget, cat.cpu_budget_usb)
    yield
    cat.cpu_budget, cat.cpu_budget_usb = saved
    cat.on_pedal = None


def russian_gap(texts, what="no Russian"):
    """Russian may lag behind English: a missing or left over text is shown as a warning, it does not fail.

    For whoever looks after the Russian (and their coding agent): run the tests with GP100_STRICT_RU=1 and they fail instead,
    with every text listed."""
    if not texts:
        return
    if os.environ.get("GP100_STRICT_RU") == "1":
        pytest.fail(f"{what}: {sorted(map(str, texts))}", pytrace=False)
    warnings.warn(f"{what}: {len(texts)}, for example {sorted(map(str, texts))[:3]}")
