"""The part that draws and plays tabs: alphaTab (data/alphatab) in a web view. The web engine is an optional part of the app (PySide6-WebEngine,
about 130 MB; the packaged app: web_engine.py); while `available()` is False nothing here may be created.

The page is served from this program under its own address scheme, so it can read the few files listed here and nothing else: not the
disk, not the network."""
from __future__ import annotations

import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QFile, QIODevice, QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QVBoxLayout, QWidget

from gp100mods import web_engine
from gp100mods.i18n import tr
from gp100mods.music import audio

from .theme import C, changed
from .widgets import app_settings

DIR = Path(__file__).resolve().parent.parent / "data" / "alphatab"
SCHEME = b"gp100"
SOUND = "tabs/sound_file"
PEDAL_LABEL = "(84ef:0021)"                              # Chromium adds the USB numbers to the name of an output
PLAYER, BAND = "alphaTab.min.js", "band.js"               # band.js: a metal band in place of the sound font's guitars, bass and drums
SOFT = "soft.js"                                          # no clicks at pause, stop and jumps
MUSICIANS = "band.sf3"                                    # what it plays (tools/band_font.py)
FILES = {"index.html": "text/html", "page.css": "text/css", "page.js": "text/javascript", "alphaTab.min.js": "text/javascript",
         "Bravura.woff2": "font/woff2"}


PROBLEM = ""                                              # why the engine cannot be used although it is there, for the user


def available() -> bool:
    if PROBLEM or web_engine.packaged() and not web_engine.installed():
        return False
    return importlib.util.find_spec("PySide6.QtWebEngineWidgets") is not None and importlib.util.find_spec("PySide6.QtWebChannel") is not None


def prepare():
    """Before the application exists: the engine must know the address scheme from the start."""
    global PROBLEM
    web_engine.restore()
    if not available():
        return
    if web_engine.packaged() and web_engine.crashed():
        PROBLEM = tr("Tab support did not start last time, so it is off.")
        return
    try:
        from PySide6.QtWebEngineCore import QWebEngineUrlScheme
    except ImportError as e:                                      # installed, but a system library is missing
        PROBLEM = tr("Tab support cannot start on this system: {error}", error=e)
        return
    if QWebEngineUrlScheme.schemeByName(SCHEME).name():
        return
    scheme = QWebEngineUrlScheme(SCHEME)
    scheme.setSyntax(QWebEngineUrlScheme.Syntax.Host)
    scheme.setFlags(QWebEngineUrlScheme.Flag.SecureScheme | QWebEngineUrlScheme.Flag.CorsEnabled)
    QWebEngineUrlScheme.registerScheme(scheme)


def sound_file() -> Path:
    """The instruments: the player's own sound font, or the one that comes with the app."""
    own = app_settings().value(SOUND, "", str)
    return Path(own) if own and Path(own).is_file() else DIR / "GeneralUser-GS.sf3"


def _coded(path: Path) -> str:
    try:
        return base64.b64encode(path.read_bytes()).decode()
    except OSError:
        return base64.b64encode((DIR / "GeneralUser-GS.sf3").read_bytes()).decode()


class _Bridge(QObject):
    arrived = Signal(str, object)

    @Slot(str, str)
    def event(self, kind, data):
        self.arrived.emit(kind, json.loads(data))


class TabView(QWidget):
    event = Signal(str, object)               # what the page tells: see page.js

    def __init__(self):
        if web_engine.packaged():
            web_engine.starting()                                 # until the page has come up
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings, QWebEngineUrlSchemeHandler
        from PySide6.QtWebEngineWidgets import QWebEngineView

        class Handler(QWebEngineUrlSchemeHandler):
            def requestStarted(self, job):
                name = job.requestUrl().path().lstrip("/")
                if name == "qwebchannel.js":
                    source = QFile(":/qtwebchannel/qwebchannel.js")
                    source.open(QIODevice.ReadOnly)
                    data, kind = bytes(source.readAll().data()), "text/javascript"
                elif name in FILES:
                    data, kind = (DIR / name).read_bytes(), FILES[name]
                    if name == PLAYER:                            # one file: the synthesizer's worker and the audio worklet load it again
                        data = (DIR / SOFT).read_bytes() + b"\n" + data + b"\n" + (DIR / BAND).read_bytes()
                else:
                    job.fail(job.Error.UrlNotFound)
                    return
                buffer = QBuffer(job)
                buffer.setData(data)
                buffer.open(QIODevice.ReadOnly)
                job.reply(kind.encode(), buffer)

        class Page(QWebEnginePage):
            def acceptNavigationRequest(self, url, _kind, _main):
                return url.scheme().encode() == SCHEME or url.scheme() == "blob"

            def javaScriptConsoleMessage(self, level, text, line, source):
                if os.environ.get("GP100_TAB_LOG"):
                    print("tab page:", text, f"{source}:{line}", flush=True)

        super().__init__()
        self._sees = False
        self.ready, self.sounds, self._calls = False, False, []           # sounds: the instruments are loaded
        self.profile = QWebEngineProfile(self)                    # keeps nothing on the disk
        self.handler = Handler(self)
        self.profile.installUrlSchemeHandler(SCHEME, self.handler)
        self.view, self.page = QWebEngineView(self), None
        self.page = Page(self.profile, self.view)
        self.page.setBackgroundColor(QColor(C["card"]))
        self.page.settings().setAttribute(QWebEngineSettings.PlaybackRequiresUserGesture, False)
        self.view.setPage(self.page)
        self.view.setContextMenuPolicy(Qt.NoContextMenu)
        self.view.setAcceptDrops(False)                           # files dropped here are for the window
        self.bridge = _Bridge(self)
        self.bridge.arrived.connect(self._arrived)
        self.channel = QWebChannel(self)
        self.channel.registerObject("bridge", self.bridge)
        self.page.setWebChannel(self.channel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)
        changed.signal.connect(self._recolor)
        self.view.load(QUrl("gp100://app/index.html"))

    def _colors(self) -> dict:
        return {"text": C["text"], "muted": C["muted"], "line": C["off"], "accent": C["accent"], "bg": C["card"]}

    def _arrived(self, kind, data):
        if kind == "page":
            if web_engine.packaged():
                web_engine.started()                              # the engine runs: the next start may use it, too
            font = _coded(sound_file())
            self.page.runJavaScript(f"tab.start({json.dumps(self._colors())}, '{font}', '{_coded(DIR / MUSICIANS)}')")
            self.ready = True
            calls, self._calls = self._calls, []
            for c in calls:
                self.page.runJavaScript(c)
        elif kind == "sound":
            self._fonts = getattr(self, "_fonts", 0) + 1
            self.sounds = self._fonts >= 2                            # the instruments, and the band
        self.event.emit(kind, data)

    def use_sound(self):
        """After `SOUND` was changed."""
        self.call("font", _coded(sound_file()), _coded(DIR / MUSICIANS))

    def _recolor(self):
        self.page.setBackgroundColor(QColor(C["card"]))
        self.call("colors", self._colors())

    def call(self, name: str, *args, then=None):
        """tab.name(args) in the page; `then(result)` gets what it returned."""
        code = f"tab.{name}({', '.join(json.dumps(a) for a in args)})"
        if then:
            self.page.runJavaScript(code, 0, then)
        elif self.ready:
            self.page.runJavaScript(code)
        else:
            self._calls.append(code)

    def send_sound_to(self, output: str | None):
        """Play on this output of the system from now on (None = leave it)."""
        if sys.platform != "win32":
            return send_sound_to(output)
        if not output:
            return
        self._see_outputs()
        self.call("output", PEDAL_LABEL if output == audio.pedal_output() else dict(audio.outputs()).get(output, ""))

    def _see_outputs(self):
        """The page is told the names of the outputs only if it may record. It never does: it has no code for it, and nothing is opened here."""
        if self._sees or not hasattr(self.profile, "queryPermission"):                                       # Qt 6.8
            return
        from PySide6.QtWebEngineCore import QWebEnginePermission
        self.profile.queryPermission(QUrl("gp100://app"), QWebEnginePermission.PermissionType.MediaAudioCapture).grant()
        self._sees = True

    def close_page(self):
        """The page must go before its profile."""
        self.view.setPage(None)
        self.page.deleteLater()


def send_sound_to(output: str | None):
    """Linux: move what the web engine plays to this output of the system. Only sounds of this program are touched."""
    if not output:
        return
    try:
        if not shutil.which("pactl"):
            ours = _family()
            for p in audio.pipewire()[0]:
                if p.get("media.class") == "Stream/Output/Audio" and str(p.get("application.process.id")) in ours and p["node.name"] != "gp100-practice":
                    subprocess.run(["pw-metadata", str(p["id"]), "target.object", output], capture_output=True, timeout=3)
            return
        listing = subprocess.run(["pactl", "-f", "json", "list", "sink-inputs"], capture_output=True, text=True, timeout=3).stdout
        ours = _family()
        for stream in json.loads(listing or "[]"):
            p = stream.get("properties", {})
            if p.get("application.process.id") in ours and p.get("node.name") != "gp100-practice":
                subprocess.run(["pactl", "move-sink-input", str(stream["index"]), output], capture_output=True, timeout=3)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass


def _family() -> set:
    """The numbers of this process and of the ones it started."""
    parents = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            parents[stat.parent.name] = stat.read_text().rsplit(")", 1)[1].split()[1]
        except OSError:
            pass
    found, more = {str(os.getpid())}, True
    while more:
        more = {p for p, parent in parents.items() if parent in found} - found
        found |= more
    return found
