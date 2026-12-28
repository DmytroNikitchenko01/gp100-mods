"""Tab support for the packaged app: Qt's web engine, downloaded when the player asks for it.

Tabs are drawn and played by a web page (data/alphatab), and the engine for it is larger than the rest of the app, so the packages come
without it. `install` gets Qt's own package PySide6-WebEngine from PyPI, in exactly the version made for the Qt in this app, and unpacks the few
files that are missing: into the user's data folder, where the next version of the app finds them again, and from there next to the app's
other files. Run from source, pip installs it instead (tabs_page.py)."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from gp100mods.i18n import tr
from gp100mods.valeton import user_data_dir

PACKAGE, CHROMIUM = "PySide6-WebEngine", 140           # its version is Qt's with the Chromium inside behind it: 6.12.1.140
FILES_HOST = "https://files.pythonhosted.org/"         # where PyPI keeps its files
ROOM = 450 * 10 ** 6                                   # the download and what is unpacked from it, both there for a moment
DONE, TRYING = "tab-support.txt", "tab-support-trying.txt"        # in the app's folder: the version that is installed; it is being started
NEW = "tab-support-download"
TRIES, PAUSE_S = 4, 2.0                                # a broken connection
_one = threading.Lock()                                # a cancelled download may still be cleaning up when the next one begins
WANTED = re.compile(r"PySide6/("
                    r"QtWebEngine(Core|Widgets)(\.abi3\.so|\.pyd)"
                    r"|Qt/lib/libQt6WebEngine(Core|Widgets)\.so\.6"
                    r"|Qt6WebEngine(Core|Widgets)\.dll"
                    r"|(Qt/libexec/)?QtWebEngineProcess(\.exe)?"
                    r"|(Qt/)?resources/(?!.*(debug|devtools))[\w.]+"
                    r"|(Qt/)?translations/qtwebengine_locales/en-US\.pak)")
ENGINE = re.compile(r"PySide6/(Qt/lib/libQt6WebEngineCore\.so\.6|Qt6WebEngineCore\.dll)")


def _needed_by_the_engine():
    """Never called. PyInstaller reads it and packs these parts of Qt: the engine needs them, and they are not in the download.
    Neither are QtWebChannel and QtPositioning: packaging/build-app.sh adds them."""
    from PySide6 import QtPrintSupport, QtQml, QtQuick, QtQuickWidgets                                    # noqa: F401


def packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def folder() -> Path:
    """Where the packaged app keeps its libraries."""
    return Path(getattr(sys, "_MEIPASS", ""))


def qt_version() -> str:
    import PySide6
    return PySide6.__version__


def version() -> str:
    """Of the engine's package."""
    return f"{qt_version()}.{CHROMIUM}"


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def installed() -> bool:
    """Only for the Qt of this app: a newer app unpacked over an older one still has that one's engine, and Qt does not mix versions."""
    return _read(folder() / DONE) == version()


def crashed() -> bool:
    """The last start ended while the engine was starting. It could take the whole app with it, every time."""
    return (folder() / TRYING).exists()


def starting():
    try:
        (folder() / TRYING).write_text(version(), encoding="utf-8")
    except OSError:                                    # the folder was made read-only since
        pass


def started():
    try:
        (folder() / TRYING).unlink(missing_ok=True)
    except OSError:
        pass


def _context() -> ssl.SSLContext:
    """The system's certificates. The packaged Python looks for them where the system it was built on has them."""
    context = ssl.create_default_context()
    if sys.platform != "win32" and not context.cert_store_stats()["x509_ca"]:
        for file in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/ca-bundle.pem", "/etc/ssl/cert.pem"):
            if Path(file).is_file():
                context.load_verify_locations(file)
                break
    return context


def _open(url: str, start: int = 0):
    headers = {"User-Agent": "gp100-mods", **({"Range": f"bytes={start}-"} if start else {})}
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=15, context=_context())


def choose(files: list, system: str = sys.platform, machine: str = "") -> dict:
    """The file for this computer, from PyPI's list."""
    machine = (machine or platform.machine()).lower()
    arm = machine in ("arm64", "aarch64")
    names = {"win32": "win_arm64" if arm else "win_amd64", "linux": "aarch64" if arm else "x86_64"}
    kind = {"win32": "win_", "linux": "manylinux"}.get(system)
    for f in files:
        name = f["filename"]
        if kind and name.endswith(".whl") and kind in name and names[system] in name and f["url"].startswith(FILES_HOST):
            return f
    raise RuntimeError(tr("There is no tab support for this system."))


def _download(url: str, size: int, sha256: str, path: Path, progress):
    """A connection that breaks is opened again, and goes on where it was: up to TRIES times without anything new."""
    seen, done, left = hashlib.sha256(), 0, TRIES
    with open(path, "wb") as out:
        while done < size:
            before = done
            try:
                with _open(url, done) as source:
                    if done and source.status != 206:      # the server sends all of it again
                        seen, done = hashlib.sha256(), 0
                        out.seek(0)
                        out.truncate()
                    while data := source.read(1 << 18):
                        out.write(data)
                        seen.update(data)
                        done += len(data)
                        progress(tr("Downloading: {done} of {all} MB", done=done // 10 ** 6, all=size // 10 ** 6), .95 * min(1.0, done / size))
                error = None
            except (OSError, http.client.HTTPException) as e:                # URLError, time-outs and SSL errors are OSErrors
                error = e
            left = TRIES if done > before else left - 1
            if done < size:
                if not left:
                    raise error or RuntimeError(tr("The download is not complete. Try again."))
                time.sleep(PAUSE_S)
                progress(tr("Connecting…"), .95 * done / size)               # also ends a cancelled job
    if done != size or seen.hexdigest() != sha256:
        raise RuntimeError(tr("The download is not complete. Try again."))


def _unpack(wheel: Path, to: Path):
    with zipfile.ZipFile(wheel) as z:
        wanted = [i for i in z.infolist() if WANTED.fullmatch(i.filename)]
        if not any(ENGINE.fullmatch(i.filename) for i in wanted):
            raise RuntimeError(tr("The download does not have the expected files. Tell us about it on GitHub."))
        for i in wanted:
            file = Path(z.extract(i, to))
            if "QtWebEngineProcess" in file.name:
                file.chmod(0o755)


def kept() -> Path:
    """The engine for this app's Qt in the user's data folder. It is there only when it is complete. Another version of the app takes it from
    there without a download, as long as its Qt is the same: that is why pyproject.toml names one exact version."""
    return user_data_dir() / "tab-support" / version()


def _new_folder(path: Path) -> Path:
    shutil.rmtree(path, ignore_errors=True)            # left over from something that was interrupted
    path.mkdir(parents=True)
    return path


def _place(target: Path):
    """Put the kept files next to the app's own: as links, which take no space, or as copies if the app is on another disk."""
    source, new = kept(), target / NEW
    try:
        _new_folder(new)
    except OSError as e:
        raise RuntimeError(tr("The app may not write to its own folder ({folder}). Move the app's folder somewhere else, for example to your "
                              "documents, and try again.", folder=target)) from e
    try:
        (target / DONE).unlink(missing_ok=True)
        for file in [f for f in source.rglob("*") if f.is_file()]:
            name = file.relative_to(source)
            (new / name).parent.mkdir(parents=True, exist_ok=True)
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(file, new / name)
            except OSError:
                shutil.copy2(file, new / name)
            os.replace(new / name, target / name)
        (target / TRYING).unlink(missing_ok=True)
        (target / DONE).write_text(version(), encoding="utf-8")    # last: without it the app does not use the files
    finally:
        shutil.rmtree(new, ignore_errors=True)


def _fetch(progress):
    """Download it into the user's data folder."""
    place = kept()
    new = _new_folder(place.parent / NEW)
    try:
        if shutil.disk_usage(new).free < ROOM:
            raise RuntimeError(tr("There is not enough space on the disk: {size} MB are needed.", size=ROOM // 10 ** 6))
        progress(tr("Connecting…"), 0.0)
        try:
            with _open(f"https://pypi.org/pypi/{PACKAGE}/{version()}/json") as r:
                file = choose(json.load(r)["urls"])
            _download(file["url"], file["size"], file["digests"]["sha256"], new / "package.zip", progress)
        except (urllib.error.URLError, TimeoutError, ConnectionError, ssl.SSLError, http.client.HTTPException) as e:
            raise RuntimeError(tr("The download did not work. Check the internet connection and try again. ({error})", error=getattr(e, "reason", e))) from e
        progress(tr("Unpacking…"), .96)
        _unpack(new / "package.zip", new / "files")
        for old in place.parent.iterdir():             # for the Qt of an older app
            if old != new:
                shutil.rmtree(old, ignore_errors=True)
        (new / "files").rename(place)
    finally:
        shutil.rmtree(new, ignore_errors=True)


def restore():
    """At the start: a new version of the app gets the engine that was downloaded with an earlier one."""
    if packaged() and not installed() and kept().is_dir():
        try:
            with _one:
                _place(folder())
        except (OSError, RuntimeError):                # the button tries it again and tells why
            pass


def install(progress=lambda text, part: None, target: Path | None = None):
    """Download and unpack it, unless it is kept from before. RuntimeError tells the user what to do. The app must start again afterwards."""
    with _one:
        target = target or folder()
        try:                                           # before the long download
            _new_folder(target / NEW).rmdir()
        except OSError:
            _place(target)                             # says why not
        if not kept().is_dir():
            _fetch(progress)
        _place(target)
