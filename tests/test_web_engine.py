"""Tab support for the packaged app (web_engine.py): the download, against a server on this computer that stands in for PyPI."""
import hashlib
import http.server
import json
import os
import re
import shutil
import threading
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from test_studio import card, studio, wait  # noqa: E402,F401

from gp100mods import web_engine as W  # noqa: E402

LINUX = ["PySide6/QtWebEngineCore.abi3.so", "PySide6/QtWebEngineWidgets.abi3.so", "PySide6/QtWebChannel.abi3.so",
         "PySide6/Qt/lib/libQt6WebEngineCore.so.6", "PySide6/Qt/lib/libQt6WebEngineWidgets.so.6", "PySide6/Qt/lib/libQt6WebChannel.so.6",
         "PySide6/Qt/lib/libQt6Positioning.so.6", "PySide6/Qt/libexec/QtWebEngineProcess", "PySide6/Qt/resources/icudtl.dat",
         "PySide6/Qt/resources/qtwebengine_resources.pak", "PySide6/Qt/resources/v8_context_snapshot.bin",
         "PySide6/Qt/translations/qtwebengine_locales/en-US.pak"]
WINDOWS = ["PySide6/QtWebEngineCore.pyd", "PySide6/QtWebEngineWidgets.pyd", "PySide6/QtWebChannel.pyd", "PySide6/Qt6WebEngineCore.dll",
           "PySide6/Qt6WebEngineWidgets.dll", "PySide6/Qt6WebChannel.dll", "PySide6/Qt6Positioning.dll", "PySide6/QtWebEngineProcess.exe",
           "PySide6/resources/qtwebengine_resources_100p.pak", "PySide6/resources/v8_context_snapshot.bin",
           "PySide6/translations/qtwebengine_locales/en-US.pak"]
OTHER = ["PySide6/Qt3DCore.abi3.so", "PySide6/Qt6Charts.dll", "PySide6/Qt/lib/libQt6WebEngineQuick.so.6", "PySide6/QtWebEngineQuick.pyd",
         "PySide6/Qt/resources/qtwebengine_devtools_resources.pak", "PySide6/resources/qtwebengine_resources.debug.pak",
         "PySide6/resources/v8_context_snapshot.debug.bin", "PySide6/Qt/translations/qtwebengine_locales/de.pak",
         "../evil.so", "PySide6/../../evil.so", "PySide6/resources/../../../evil.pak", "PySide6/resources/sub/evil.pak",
         "PySide6_Addons-6.11.3.dist-info/RECORD"]


def test_only_the_web_parts_are_wanted():
    assert [f for f in LINUX + WINDOWS if not W.WANTED.fullmatch(f)] == []
    assert [f for f in OTHER if W.WANTED.fullmatch(f)] == []


@pytest.fixture
def pypi(tmp_path, monkeypatch):
    """`answers`: path -> bytes. The app's folder is tmp_path/app."""
    answers, asked = {}, []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.path, dict(self.headers)))
            data = answers.get(self.path)
            start = int(self.headers.get("Range", "bytes=0-")[6:-1]) if answers.get("ranges", True) else 0
            self.send_response(404 if data is None else 206 if start else 200)
            self.end_headers()
            data = data and data[start:]
            if data and "packages" in self.path and answers.get("breaks", 0):
                answers["breaks"] -= 1
                data = data[:len(data) // 2]                        # and the connection is closed
            self.wfile.write(data or b"")

        def log_message(self, *_):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    here = f"http://127.0.0.1:{server.server_port}"
    real = W._open
    monkeypatch.setattr(W, "_open", lambda url, start=0: real(url.replace("https://pypi.org", here).replace("https://files.pythonhosted.org", here), start))
    monkeypatch.setattr(W, "PAUSE_S", .01)
    monkeypatch.setattr(W, "qt_version", lambda: "6.11.3")
    monkeypatch.setattr(W.choose, "__defaults__", ("linux", "x86_64"))      # the same on every system
    app = tmp_path / "app"
    app.mkdir()
    monkeypatch.setattr(W.sys, "_MEIPASS", str(app), raising=False)
    monkeypatch.setattr(W, "user_data_dir", lambda: tmp_path / "data")

    def offer(names, damage=lambda data: data):
        wheel = tmp_path / "w.whl"
        with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as z:
            for name in names:
                z.writestr(name, name.encode() * 50)
        data = wheel.read_bytes()
        name = "pyside6_addons-6.11.3-cp310-abi3-manylinux_2_28_x86_64.whl"
        answers[f"/packages/{name}"] = damage(data)
        answers["/pypi/PySide6-Addons/6.11.3/json"] = json.dumps({"urls": [
            {"filename": name, "url": f"https://files.pythonhosted.org/packages/{name}", "size": len(data),
             "digests": {"sha256": hashlib.sha256(data).hexdigest()}}]}).encode()
    offer.answers = answers
    yield app, offer, asked
    server.shutdown()


def files(app):
    return sorted(p.relative_to(app).as_posix() for p in app.rglob("*") if p.is_file())


def test_download_and_unpack(pypi):
    app, offer, asked = pypi
    (app / "PySide6").mkdir()
    (app / "PySide6" / "QtCore.abi3.so").write_text("ours")
    offer(LINUX + OTHER)
    W.starting()                                                    # a start that crashed: a new download is a new chance
    seen = []
    assert not W.installed() and W.crashed()
    W.install(lambda text, part: seen.append(part))
    assert files(app) == sorted([*LINUX, "PySide6/QtCore.abi3.so", W.DONE]) and W.installed() and not W.crashed()
    assert os.name == "nt" or (app / "PySide6/Qt/libexec/QtWebEngineProcess").stat().st_mode & 0o111
    assert (app / LINUX[3]).read_bytes() == LINUX[3].encode() * 50
    assert seen == sorted(seen) and seen[-1] < 1
    assert all(set(headers) <= {"Accept-Encoding", "Host", "User-Agent", "Connection"} for _, headers in asked)


def test_an_engine_of_another_qt_is_not_used(pypi, monkeypatch):
    app, offer, _ = pypi
    offer(LINUX)
    W.install()
    monkeypatch.setattr(W, "qt_version", lambda: "6.12.0")          # a new version of the app, unpacked over this one
    monkeypatch.setattr(W, "packaged", lambda: True)
    W.restore()
    assert not W.installed()


@pytest.mark.parametrize("other_disk", [False, True])
def test_a_new_version_of_the_app_needs_no_new_download(pypi, tmp_path, monkeypatch, other_disk):
    app, offer, asked = pypi
    offer(LINUX)
    W.install()
    asked.clear()
    shutil.rmtree(app)                                              # the user deletes the old app and unpacks the new one elsewhere
    new = tmp_path / "new app"
    new.mkdir()
    monkeypatch.setattr(W.sys, "_MEIPASS", str(new))
    monkeypatch.setattr(W, "packaged", lambda: True)
    if other_disk:
        def refuse(*_):
            raise OSError("Invalid cross-device link")
        monkeypatch.setattr(W.os, "link", refuse)
    W.restore()
    assert W.installed() and files(new) == sorted([*LINUX, W.DONE]) and not asked
    assert (new / LINUX[3]).read_bytes() == LINUX[3].encode() * 50
    shutil.rmtree(new)                                              # only what the user deletes has to be downloaded again
    new.mkdir()
    shutil.rmtree(W.kept())
    W.restore()
    assert not W.installed() and not asked
    W.install()
    assert W.installed() and len(asked) == 2


def test_the_engine_of_an_older_qt_is_thrown_away(pypi):
    app, offer, _ = pypi
    old = W.kept().parent / "6.10.0" / "PySide6"
    old.mkdir(parents=True)
    offer(LINUX)
    W.install()
    assert [p.name for p in W.kept().parent.iterdir()] == ["6.11.3"]


def test_the_qt_version_is_fixed():
    """A build with any other Qt would make everybody download the engine again."""
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    versions = re.findall(r"PySide6-(?:Essentials|Addons)([^\"]*)\"", text)
    assert len(versions) == 2 and len(set(versions)) == 1 and re.fullmatch(r"==[\d.]+", versions[0])


@pytest.mark.parametrize("damage", [lambda d: d[:-10], lambda d: d[:50] + b"x" + d[51:]])
def test_a_damaged_download_installs_nothing(pypi, damage):
    app, offer, _ = pypi
    offer(LINUX, damage)
    with pytest.raises(RuntimeError, match="not complete"):
        W.install()
    assert files(app) == [] and not W.installed()


@pytest.mark.parametrize("ranges", [True, False])
def test_a_broken_connection_goes_on_where_it_was(pypi, ranges):
    app, offer, asked = pypi
    offer(LINUX)
    offer.answers.update(breaks=3, ranges=ranges)
    W.install()
    assert W.installed() and len(asked) == 5 and (app / LINUX[3]).read_bytes() == LINUX[3].encode() * 50


def test_no_internet_and_unknown_version(pypi, monkeypatch):
    app, offer, _ = pypi
    with pytest.raises(RuntimeError, match="internet connection"):
        W.install()                                                 # 404

    def offline(_url, _start=0):
        raise W.urllib.error.URLError("no route")
    monkeypatch.setattr(W, "_open", offline)
    with pytest.raises(RuntimeError, match="no route"):
        W.install()
    assert list(app.iterdir()) == []


def test_other_failures_say_what_to_do(pypi, monkeypatch):
    app, offer, _ = pypi
    offer(OTHER)
    with pytest.raises(RuntimeError, match="expected files"):
        W.install()
    monkeypatch.setattr(W.shutil, "disk_usage", lambda _p: type("U", (), {"free": 10}))
    with pytest.raises(RuntimeError, match="space"):
        W.install()
    assert files(app) == []
    (app / "file").write_text("")
    with pytest.raises(RuntimeError, match="may not write"):
        W.install(target=app / "file")                              # nothing can be made in there


def test_cancel_leaves_nothing_behind(pypi):
    from gp100mods.app.workers import Cancelled
    app, offer, _ = pypi
    offer(LINUX)

    def cancel(_text, part):
        if part:
            raise Cancelled
    with pytest.raises(Cancelled):
        W.install(cancel)
    assert list(app.iterdir()) == []


def test_the_file_for_each_system():
    names = [f"pyside6_addons-6.11.3-cp310-abi3-{p}.whl" for p in
             ("macosx_13_0_universal2", "manylinux_2_28_x86_64", "manylinux_2_35_aarch64", "win_amd64", "win_arm64")]
    offered = [{"filename": n, "url": W.FILES_HOST + n} for n in names]
    pick = lambda *a: names.index(W.choose(offered, *a)["filename"])                                                              # noqa: E731
    assert [pick("linux", "x86_64"), pick("linux", "aarch64"), pick("win32", "AMD64"), pick("win32", "ARM64")] == [1, 2, 3, 4]
    with pytest.raises(RuntimeError):
        W.choose(offered, "darwin", "arm64")
    with pytest.raises(RuntimeError):
        W.choose([{**f, "url": "https://example.org/" + f["filename"]} for f in offered], "linux", "x86_64")


@pytest.fixture
def page(pypi, studio, monkeypatch):                                                                                             # noqa: F811
    from gp100mods.app import tab_view, tabs_page
    monkeypatch.setattr(W, "packaged", lambda: True)
    monkeypatch.setattr(tab_view, "PROBLEM", "")
    return tabs_page.TabsPage(studio).library


def test_the_button_installs_it(pypi, page):
    app, offer, _ = pypi
    assert not page.need.isHidden() and page.cancel_btn.isHidden() and page.bar.isHidden()
    page.install_btn.click()                                        # nothing offered yet: 404
    assert page.install_btn.isHidden() and not page.cancel_btn.isHidden() and not page.bar.isHidden()
    wait(lambda: page.job is None)
    assert "internet connection" in page.install_text.text() and not page.install_btn.isHidden() and page.bar.isHidden()
    offer(LINUX)
    page.install_btn.click()
    wait(lambda: page.job is None)
    assert page.install_text.text().startswith("Installed.") and page.install_btn.isHidden() and W.installed()


def test_the_button_can_be_cancelled(pypi, page, monkeypatch):
    app, offer, _ = pypi
    offer(LINUX)
    go, real = threading.Event(), W._download
    monkeypatch.setattr(W, "_download", lambda *a: (go.wait(10), real(*a)))
    page.install_btn.click()
    page.cancel_btn.click()
    assert page.install_text.text() == "Cancelled." and not page.install_btn.isHidden()
    page.install_btn.click()                                        # at once again, while the first one is still busy
    page.cancel_btn.click()
    go.set()
    from PySide6.QtCore import QThreadPool
    assert QThreadPool.globalInstance().waitForDone(10000)
    assert files(app) == [] and not W.installed()
    go.clear()
    page.install_btn.click()
    page.cancel_btn.click()
    page.install_btn.click()
    go.set()
    wait(lambda: page.job is None)
    assert page.install_text.text().startswith("Installed.") and W.installed()


def test_an_engine_that_crashed_the_app_stays_off(pypi, page, studio, monkeypatch):                                              # noqa: F811
    from gp100mods.app import tab_view, tabs_page
    app, offer, _ = pypi
    offer(LINUX)
    W.install()
    monkeypatch.setattr(tab_view.importlib.util, "find_spec", lambda _name: True)
    assert tab_view.available()
    W.starting()                                                    # and the app was gone
    tab_view.prepare()
    assert not tab_view.available() and "did not start" in tab_view.PROBLEM
    library = tabs_page.TabsPage(studio).library
    assert "did not start" in library.install_text.text() and library.install_btn.text() == "Try again"
    library.install_btn.click()                                     # without another download
    assert W.installed() and not W.crashed() and library.install_btn.isHidden()


def test_the_page_goes_before_the_program_ends():
    """Without it the program crashes when it is closed (seen in the packaged app)."""
    from types import SimpleNamespace as N
    from gp100mods.app.main import TABS_PAGE, MainWindow
    closed = []
    player = N(view=N(close_page=lambda: closed.append(1)))
    for made in ({}, {TABS_PAGE: N(player=None)}, {TABS_PAGE: N(player=player)}):
        MainWindow.close_tabs(N(made=made))
    assert closed == [1]
