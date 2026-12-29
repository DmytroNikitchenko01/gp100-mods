"""Tabs: the player's songs, reading and hearing them, and playing along while the app listens and marks."""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

from PySide6.QtCore import QObject, QStandardPaths, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QActionGroup, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QApplication, QFileDialog, QFrame, QHBoxLayout, QLineEdit, QMenu, QMessageBox, QProgressBar, QPushButton,
                               QSpinBox, QStackedWidget, QVBoxLayout, QWidget)

from gp100mods import finding, web_engine
from gp100mods.i18n import tr
from gp100mods.music import midi_tab, score, tabs
from gp100mods.music.theory import note_name

from . import tab_view
from .learn_widgets import ResultCard, button, heading, percent, scrolled, verdict_color
from .neck import Neck
from .search_field import SearchField
from .session import Plan, Session
from .side_panels import SidePanels
from .song_parts import SongMap, TrackPanel
from .studio import TAB_FILES, read_json, report_entry, write_json
from .widgets import Card, NoWheelComboBox, NoWheelSlider, app_settings, label
from .workers import Job

SIGNS = {score.MISSED: "×", score.WRONG: "×", score.UNSURE: "?"}
MIDI = (".mid", ".midi")
BIGGEST_FILE = 30 * 2 ** 20
BIGGEST_SOUND = 200 * 2 ** 20
NECK_FROM = 640                                            # below this height of the page the tab needs the room


def _reason(e: Exception) -> str:
    """Why a file was not taken, for the player."""
    return {midi_tab.DAMAGED: tr("This MIDI file is damaged."), midi_tab.UNREADABLE: tr("This kind of MIDI file cannot be read."),
            midi_tab.EMPTY: tr("There are no notes in this MIDI file.")}.get(str(e), str(e))


class Songs:
    """The library: copies of the files and what is known about them, so a song stays when the original is moved."""

    def __init__(self, directory: Path):
        self.directory = directory / "songs"
        self.index = self.directory / "songs.json"
        self.all = {k: v for k, v in read_json(self.index, {}).items() if isinstance(v, dict) and (self.directory / str(v.get("file"))).is_file()}
        self.converted = {}

    def add(self, path: Path) -> str:
        data = path.read_bytes()
        if path.suffix.lower() in MIDI:
            midi_tab.read(data)                                          # a damaged one is not taken: ValueError
        id_ = hashlib.sha256(data).hexdigest()[:16]
        if id_ not in self.all:
            name = re.sub(r"[^\w.-]+", "_", path.stem)[:60] + "-" + id_[:6] + path.suffix.lower()
            self.directory.mkdir(parents=True, exist_ok=True)
            (self.directory / name).write_bytes(data)
            self.all[id_] = {"file": name, "title": path.stem, "artist": "", "added": time.time()}
            self.save()
        return id_

    def path(self, id_: str) -> Path:
        return self.directory / self.all[id_]["file"]

    def for_player(self, id_: str) -> bytes:
        """What the tab player gets: the file itself, or a MIDI file written as a tab. ValueError if that cannot be done."""
        path = self.path(id_)
        if path.suffix not in MIDI:
            return path.read_bytes()
        if id_ not in self.converted:
            self.converted[id_] = midi_tab.to_alphatex(path.read_bytes()).encode()
        return self.converted[id_]

    def remove(self, id_: str):
        self.path(id_).unlink(missing_ok=True)
        del self.all[id_]
        self.save()

    def update(self, id_: str, **values):
        self.all[id_].update(values)
        self.save()

    def save(self):
        write_json(self.index, self.all)


class TabsPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio, self.songs, self.player = studio, Songs(studio.directory), None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)
        self.library = SongLibrary(self)
        self.stack.addWidget(self.library)

    def add_files(self, paths):
        """Take songs into the library; a single one is opened."""
        added = []
        for p in paths:
            p = Path(p)
            try:
                if p.suffix.lower() not in TAB_FILES or p.stat().st_size > BIGGEST_FILE:
                    raise OSError(tr("This is not a tab this app can read."))
                added.append(self.songs.add(p))
            except (OSError, ValueError) as e:
                QMessageBox.warning(self, tr("Could not add the song"), f"{p.name}\n\n{_reason(e)}")
        self.library.refresh()
        if len(added) == 1 and tab_view.available():
            self.open(added[0])

    def prepare(self):
        """The player with its web engine and instruments. That takes a moment, so the app does it when it starts."""
        if self.player is None and tab_view.available():
            self.player = SongPlayer(self)
            self.player.back.connect(self._back)
            self.stack.addWidget(self.player)

    def open(self, id_: str, **options):
        if id_ not in self.songs.all or not tab_view.available():
            return
        self.prepare()
        self.stack.setCurrentWidget(self.player)
        self.player.open(id_, **options)

    def open_again(self, entry: dict):
        """From the Progress page: the same part of the same song."""
        self.open(entry["id"], section=entry.get("section"), speed=entry.get("speed"), track=entry.get("track"))

    def _back(self):
        self.library.refresh()
        self.stack.setCurrentWidget(self.library)


def songsterr_address(text: str) -> str | None:
    """The page to open for a pasted link or for the name of a song; None = a link to somewhere else."""
    text = text.strip()
    if re.match(r"(https?://|www\.|songsterr\.com)", text, re.I):
        url = QUrl.fromUserInput(text)
        if url.host().lower() not in ("songsterr.com", "www.songsterr.com") or url.userInfo():
            return None
        url.setScheme("https")
        return url.toString()
    return "https://www.songsterr.com/?" + urlencode({"pattern": text}) if text else None


class Downloads(QObject):
    """Waits for a tab that the player downloads in the browser. Looks at names and times in the one folder, and only while it waits."""
    arrived = Signal(object)
    ended = Signal()
    LOOK_MS, PATIENCE_S = 1000, 15 * 60

    def __init__(self, parent=None, directory: Path | None = None):
        super().__init__(parent)
        self.directory = directory or Path(QStandardPaths.writableLocation(QStandardPaths.DownloadLocation))
        self.timer = QTimer(self)
        self.timer.setInterval(self.LOOK_MS)
        self.timer.timeout.connect(self.look)

    def _files(self) -> dict:
        found = {}
        try:
            for p in self.directory.iterdir():
                if p.suffix.lower() in TAB_FILES and p.is_file():
                    s = p.stat()
                    found[p] = (s.st_mtime_ns, s.st_size)
        except OSError:
            pass
        return found

    def wait(self):
        self.known, self.fresh, self.until = self._files(), {}, time.perf_counter() + self.PATIENCE_S
        self.timer.start()

    def look(self):
        now = self._files()
        fresh = {p: v for p, v in now.items() if self.known.get(p) != v and v[1]}
        done = [p for p, v in fresh.items() if self.fresh.get(p) == v]           # it did not grow since the last look
        self.fresh = fresh
        if done:
            self.stop()
            self.arrived.emit(max(done, key=lambda p: fresh[p]))
        elif time.perf_counter() > self.until:
            self.stop()

    def stop(self):
        self.timer.stop()
        self.ended.emit()


class SongsterrCard(Card):
    """Songsterr lets nobody else's program read its tabs, but its subscribers may download them: the browser, where the player is signed in,
    does that, and the app takes the file from there."""

    def __init__(self, page: TabsPage):
        super().__init__("Songsterr")
        self.page = page
        row = QHBoxLayout()
        self.link = QLineEdit()
        self.link.setPlaceholderText(tr("A link from Songsterr, or the name of a song"))
        self.link.returnPressed.connect(self.go)
        row.addWidget(self.link, 1)
        self.open_btn = button(tr("Open in the browser"), self.go, primary=True)
        row.addWidget(self.open_btn)
        self.body.addLayout(row)
        self.text = label("", role="small")
        self.body.addWidget(self.text)
        self.downloads = Downloads(self)
        self.downloads.arrived.connect(self._arrived)
        self.downloads.ended.connect(self._explain)
        self._explain()

    def _explain(self):
        self.text.setText(tr("Sign in there and download the tab as Guitar Pro (that needs Songsterr Plus). The app sees the file in your downloads and "
                             "opens it here by itself."))

    def go(self):
        address = songsterr_address(self.link.text())
        if address is None:
            self.text.setText(tr("This is not a link to Songsterr.") if self.link.text().strip() else tr("Paste a link or type a name first."))
            return
        self.downloads.wait()
        if not QDesktopServices.openUrl(QUrl(address)):
            self.downloads.stop()
            self.text.setText(tr("The browser did not open."))
            return
        self.text.setText(tr("Waiting for the Guitar Pro file in {folder}…", folder=self.downloads.directory))

    def _arrived(self, path):
        self.hide()
        self.link.clear()
        self.page.add_files([path])


class SongLibrary(QWidget):
    def __init__(self, page: TabsPage):
        super().__init__()
        self.page = page
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)
        self.search = SearchField(tr("Find in my songs"), owner=self)
        self.search.setFixedWidth(200)
        self.search.textChanged.connect(self.refresh)
        self.add = button(tr("Add tabs…"), self._choose, primary=True)
        self.songsterr = button("Songsterr…", self._songsterr)
        v.addLayout(heading(tr("Tabs"), self.search, self.songsterr, self.add))
        self.fetch = SongsterrCard(self.page)
        self.fetch.hide()
        v.addWidget(self.fetch)
        self.need = Card(tr("One more part is needed"))
        self.need.set_warn(True)
        self.need.body.addWidget(label(tr("Drawing and playing tabs needs a web engine. It is a separate part because of its size: about 130 MB to download.")))
        row = QHBoxLayout()
        there = web_engine.packaged() and web_engine.installed()           # downloaded, but it did not start
        self.install_btn = button(tr("Try again") if there else tr("Download tab support"), self._retry if there else self._install, primary=True)
        row.addWidget(self.install_btn)
        self.cancel_btn = button(tr("Cancel"), self._cancel)
        self.cancel_btn.hide()
        row.addWidget(self.cancel_btn)
        self.install_text = label(tab_view.PROBLEM, role="small")
        row.addWidget(self.install_text, 1)
        self.need.body.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(8)
        self.bar.hide()
        self.need.body.addWidget(self.bar)
        self.job = None
        QApplication.instance().aboutToQuit.connect(self._cancel)          # the app must not wait for the download
        self.need.setVisible(not tab_view.available())
        v.addWidget(self.need)
        self.inside = QWidget()
        self.list = QVBoxLayout(self.inside)
        self.list.setContentsMargins(0, 0, 0, 0)
        self.list.setSpacing(8)
        v.addWidget(scrolled(self.inside), 1)
        self.refresh()

    def refresh(self, *_):
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        songs, query = self.page.songs.all, self.search.text().strip()
        self.search.setVisible(bool(songs))
        if not songs:
            card = Card()
            card.body.addWidget(label(tr("Drop your tabs here"), role="h2"))
            card.body.addWidget(label(tr("Guitar Pro files (.gp3, .gp4, .gp5, .gpx, .gp), MusicXML and MIDI. The app shows the notes and the tab, plays all "
                                         "instruments at any speed, repeats the hard part, and listens to you playing along."), muted=True))
            self.list.addWidget(card)
        best = {}
        for h in self.page.studio.history:
            if h.get("kind") == "tab" and h.get("overall") is not None:
                best[h["id"]] = max(best.get(h["id"], 0), h["overall"])
        for id_, s in sorted(songs.items(), key=lambda x: -x[1].get("opened", x[1].get("added", 0))):
            if not query or finding.matches(query, s["title"], s["artist"]):
                row = SongRow(id_, s, best.get(id_))
                row.open.connect(self.page.open)
                row.remove.connect(self._remove)
                self.list.addWidget(row)
        self.list.addStretch(1)

    def _songsterr(self):
        self.fetch.setVisible(not self.fetch.isVisible())
        if self.fetch.isVisible():
            self.fetch.link.setFocus()

    def _choose(self):
        s = app_settings()
        files, _ = QFileDialog.getOpenFileNames(self, tr("Add tabs"), s.value("tabs/dir", "", str), tr("Tabs") + " (" + " ".join("*" + e for e in TAB_FILES) + ")")
        if files:
            s.setValue("tabs/dir", str(Path(files[0]).parent))
            self.page.add_files(files)

    def _remove(self, id_):
        name = self.page.songs.all[id_]["title"]
        if QMessageBox.question(self, tr("Remove the song"), tr("Remove {name} from the app? Your original file stays where it is.", name=name)) == QMessageBox.Yes:
            self.page.songs.remove(id_)
            self.refresh()

    def _install(self):
        def with_pip(_progress):
            import subprocess
            done = subprocess.run([sys.executable, "-m", "pip", "install", f"{web_engine.PACKAGE}=={web_engine.version()}"],
                                  capture_output=True, text=True)
            if done.returncode:
                raise RuntimeError((done.stderr.strip().splitlines() or ["pip"])[-1])

        packaged = web_engine.packaged()
        self.install_btn.hide()
        self.cancel_btn.setVisible(packaged)
        self.bar.setRange(0, 1000 if packaged else 0)                      # pip does not tell how far it is
        self.bar.setValue(0)
        self.bar.show()
        self.install_text.setText(tr("Downloading. This takes a few minutes…"))
        self.job = Job(0, web_engine.install if packaged else with_pip, self)
        self.job.signals.progress.connect(lambda _i, text, part: (self.install_text.setText(text), self.bar.setValue(int(part * 1000))))
        self.job.signals.done.connect(lambda *_: self._ended(tr("Installed. Close the app and open it again."), again=False))
        self.job.signals.failed.connect(lambda _i, text: self._ended(tr("It did not work: {reason}", reason=text)))
        self.job.start()

    def _retry(self):
        web_engine.started()
        self._ended(tr("Close the app and open it again."), again=False)

    def _cancel(self):
        if self.job is not None:
            self.job.cancel()
            self._ended(tr("Cancelled."))

    def _ended(self, text, again=True):
        self.job = None
        self.bar.hide()
        self.cancel_btn.hide()
        self.install_btn.setVisible(again)
        self.install_text.setText(text)


class SongRow(QFrame):
    open = Signal(str)
    remove = Signal(str)

    def __init__(self, id_, song, best):
        super().__init__()
        self.id = id_
        self.setObjectName("card")
        self.setCursor(Qt.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 10, 12, 10)
        row.setSpacing(14)
        text = QVBoxLayout()
        text.setSpacing(1)
        text.addWidget(label(song["title"], role="strong"))
        tempo, bars = song.get("tempo"), song.get("bars")
        text.addWidget(label("  ·  ".join(x for x in (song.get("artist"), song.get("tuning") or Path(song["file"]).suffix[1:].upper(),
                                                      f"{round(tempo)} BPM" if tempo else "", tr("bars: {n}", n=bars) if bars else "",
                                                      tr("best {result}", result=percent(best)) if best is not None else "") if x), role="small"))
        row.addLayout(text, 1)
        row.addWidget(button(tr("Remove"), lambda: self.remove.emit(self.id), link=True))
        row.addWidget(button(tr("Open"), lambda: self.open.emit(self.id)))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.open.emit(self.id)


def _chip(text, tip, keys="", on=False) -> QPushButton:
    b = QPushButton(text)
    b.setProperty("chip", True)
    b.setCheckable(True)
    b.setChecked(on)
    b.setToolTip(tip + (f"  ({keys})" if keys else ""))
    b.setFocusPolicy(Qt.TabFocus)                          # after a click the space bar still starts and stops the song
    return b


class SongPlayer(QWidget):
    back = Signal()

    def __init__(self, page: TabsPage):
        super().__init__()
        self.page, self.studio, self.songs = page, page.studio, page.songs
        self.id, self.about, self.mix, self.playing, self.loaded, self.clock, self.first_tick = "", None, {}, False, False, None, 0
        self.data, self.targets, self.bars = None, [], 0
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(button("‹ " + tr("All songs"), self._leave, link=True))
        self.title = label("", role="h2", wrap=False)
        top.addWidget(self.title, 1)
        self.track = NoWheelComboBox()
        self.track.setAccessibleName(tr("Instrument of the song"))
        self.track.setMaximumWidth(230)
        self.track.setSizeAdjustPolicy(NoWheelComboBox.AdjustToContents)
        self.track.activated.connect(self._track)
        top.addWidget(self.track)
        s = app_settings()
        self.tracks_btn = _chip(tr("Instruments"), tr("The instruments of the song: show, mute, volume"), "I", s.value("tabs/panel", True, bool))
        self.tracks_btn.toggled.connect(self._show_panel)
        top.addWidget(self.tracks_btn)
        self.look_btn = button(tr("View"))
        self.look_btn.setMenu(self._look_menu())
        top.addWidget(self.look_btn)
        v.addLayout(top)

        self.map = SongMap()
        self.map.seek.connect(self._seek)
        self.map.chosen.connect(lambda first, last: self._choose_bars(first, last, repeat=True))
        v.addWidget(self.map)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.start_btn = button("⏮", lambda: self._seek(self._chosen()[0]), tip=tr("To the beginning") + "  (Home)")
        self.start_btn.setAccessibleName(tr("To the beginning"))
        self.start_btn.setFixedWidth(44)
        bar.addWidget(self.start_btn)
        self.play_btn = button(tr("Play"), self.toggle, tip=tr("Space bar"))
        self.play_btn.setFixedWidth(92)
        bar.addWidget(self.play_btn)
        self.practise_btn = button(tr("Play along and mark me"), self.practise, primary=True)
        bar.addWidget(self.practise_btn)
        self.speed = NoWheelSlider(Qt.Horizontal)
        self.speed.setRange(25, 150)
        self.speed.setPageStep(5)
        self.speed.setMinimumWidth(70)
        self.speed.setAccessibleName(tr("Speed"))
        self.speed.setToolTip(tr("Speed") + "  (↑ ↓)")
        self.speed_text = label("100%", wrap=False)
        self.speed_text.setMinimumWidth(92)              # wider fonts (Windows) need more for "100%  100 BPM"
        self.speed.valueChanged.connect(self._speed)
        bar.addWidget(label(tr("Speed"), muted=True, wrap=False))
        bar.addWidget(self.speed, 1)
        bar.addWidget(self.speed_text)
        v.addLayout(bar)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.loop = _chip(tr("Repeat"), tr("Play the chosen bars, or the song, again and again"), "R")
        self.trainer = _chip(tr("Speed up"), tr("Every repeat is 5% faster, up to the full speed"), "U")
        self.count_in = _chip(tr("Count-in"), tr("One bar of clicks before the start"), "C", s.value("tabs/count_in", True, bool))
        self.metronome = _chip(tr("Metronome"), tr("Clicks along with the song"), "M", s.value("tabs/metronome", False, bool))
        self.mine = _chip(tr("My part"), tr("Hear the shown instrument. Switch it off to play it yourself with the band"), "P", True)
        self.part = _chip(tr("Only bars"), tr("Play only these bars. You can also drag over the song's map or over the tab"), "B")
        for box in (self.loop, self.count_in, self.metronome):
            box.toggled.connect(self._options)
        self.trainer.toggled.connect(lambda on: on and self.loop.setChecked(True))
        self.mine.clicked.connect(lambda on: self.panel.set_mute(self.track.currentIndex(), not on))
        self.part.toggled.connect(self._section)
        for box in (self.loop, self.trainer, self.count_in, self.metronome, self.mine, self.part):
            bar.addWidget(box)
        self.first, self.last = QSpinBox(), QSpinBox()
        for box, name in ((self.first, tr("First bar")), (self.last, tr("Last bar"))):
            box.setRange(1, 1)
            box.setFixedWidth(66)
            box.setAlignment(Qt.AlignCenter)
            box.setAccessibleName(name)
            box.setToolTip(name)
            box.valueChanged.connect(self._bars_edited)
            box.hide()
            bar.addWidget(box)
        bar.addStretch(1)
        v.addLayout(bar)
        for b in (self.start_btn, self.play_btn, self.practise_btn, self.look_btn, self.speed, self.track):
            b.setFocusPolicy(Qt.TabFocus)
        self.note = label("", muted=True)
        v.addWidget(self.note)
        self.result = ResultCard()
        self.hard = button(tr("Practise the hardest place"), self._hard)
        self.again = button(tr("Again"), self.practise)
        self.slower = button(tr("Slower"), lambda: (self.speed.setValue(self.speed.value() - 10), self.practise()))
        self.faster = button(tr("Faster"), lambda: (self.speed.setValue(self.speed.value() + 5), self.practise()))
        for b in (self.hard, self.again, self.slower, self.faster, button(tr("Close"), self._close_result)):
            self.result.buttons.addWidget(b)
        self.result.buttons.addStretch(1)
        self.result.hide()
        v.addWidget(self.result)
        self.view = tab_view.TabView()
        self.view.event.connect(self._event)
        self.sides = middle = SidePanels(10)
        middle.add_main(self.view, 260)
        self.panel = TrackPanel()
        self.panel.setVisible(self.tracks_btn.isChecked())
        self.panel.show_track.connect(self._choose_track)
        self.panel.changed.connect(self._mixed)
        self.panel.sounds.connect(self._sounds)
        middle.add_panel(self.panel, "tabs/panel_width", 226, 226)
        v.addWidget(middle, 1)
        self._show_sounds()
        self.neck = Neck(self.studio.instrument)
        v.addWidget(self.neck)
        self.session = Session(self.studio, parent=self, delay_key="tabs/delay", by_ear=True)
        self.session.judged.connect(self._judged)
        self.session.finished.connect(self._finished)
        self.session.failed.connect(self._failed)
        self.frame = QTimer(self)
        self.frame.setInterval(33)
        self.frame.timeout.connect(self._show_notes)
        self.studio.instrumentChanged.connect(self._instrument_changed)
        self.studio.volumeChanged.connect(lambda: self.view.call("options", {"volume": self.studio.volume()}))
        self.to = self.studio.output()
        if self.studio.computer is not None:
            self.studio.computer.changed.connect(self._output_changed)
        step = lambda n: lambda: self._seek(max(0, min(self.bars - 1, self.map.bar() + n)))
        for keys, call in (("Space", self.toggle), ("Home", self.start_btn.click), ("Left", step(-1)), ("Right", step(1)),
                           ("Up", lambda: self._faster(5)), ("Down", lambda: self._faster(-5)), ("+", lambda: self._zoom(1)), ("=", lambda: self._zoom(1)),
                           ("-", lambda: self._zoom(-1)), ("I", self.tracks_btn.click), ("R", self.loop.click), ("U", self.trainer.click),
                           ("C", self.count_in.click), ("M", self.metronome.click), ("P", self.mine.click), ("B", self.part.click)):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda call=call, keys=keys: self._key(keys, call))

    def _key(self, keys, call):
        """A focused slider or button (reached with Tab) keeps its own keys."""
        w = QApplication.focusWidget()
        if isinstance(w, QAbstractSlider) and keys in ("Left", "Right", "Up", "Down", "Home"):
            w.triggerAction(QAbstractSlider.SliderToMinimum if keys == "Home" else
                            QAbstractSlider.SliderSingleStepAdd if keys in ("Right", "Up") else QAbstractSlider.SliderSingleStepSub)
        elif isinstance(w, QAbstractButton) and keys == "Space":
            w.click()
        elif self.loaded:
            call()

    # ---- how it looks
    def _look_menu(self) -> QMenu:
        s, menu = app_settings(), QMenu(self)
        self.look = {"profile": s.value("tabs/profile", "ScoreTab", str), "scale": max(.6, min(1.8, s.value("tabs/scale", .95, float))),
                     "line": s.value("tabs/line", False, bool)}
        for key, choices in (("profile", ((tr("Notes and tab"), "ScoreTab"), (tr("Tab only"), "Tab"), (tr("Notes only"), "Score"))),
                             ("line", ((tr("Page"), False), (tr("One long line"), True)))):
            group = QActionGroup(menu)
            for text, value in choices:
                a = menu.addAction(text)
                a.setCheckable(True)
                a.setChecked(self.look[key] == value)
                a.triggered.connect(lambda _=None, key=key, value=value: self._set_look(key, value))
                group.addAction(a)
            menu.addSeparator()
        menu.addAction(tr("Larger") + "\t+", lambda: self._zoom(1))
        menu.addAction(tr("Smaller") + "\t−", lambda: self._zoom(-1))
        menu.addSeparator()
        self.neck_on = menu.addAction(tr("Fretboard"))
        self.neck_on.setCheckable(True)
        self.neck_on.setChecked(s.value("tabs/neck", True, bool))
        self.neck_on.toggled.connect(lambda on: (app_settings().setValue("tabs/neck", on), self._show_neck()))
        return menu

    def _set_look(self, key, value):
        self.look[key] = value
        app_settings().setValue("tabs/" + key, value)
        self.view.call("look", self.look)

    def _zoom(self, step):
        self._set_look("scale", round(max(.6, min(1.8, self.look["scale"] + step * .1)), 2))

    def _show_panel(self, on):
        app_settings().setValue("tabs/panel", on)
        self.panel.setVisible(on)

    def _show_neck(self):
        """Only for an instrument like the player's own, and when the tab keeps enough room."""
        t = self.about["tracks"][max(0, self.track.currentIndex())] if self.about else None
        self.neck.setVisible(bool(t and t["tuning"]) and len(t["tuning"]) == len(self.studio.instrument.strings) and self.neck_on.isChecked()
                             and self.result.isHidden() and self.height() >= NECK_FROM)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if (e.size().height() >= NECK_FROM) != (e.oldSize().height() >= NECK_FROM):
            self._show_neck()

    def _say(self, text):
        self.note.setText(text)
        self.note.setVisible(bool(text))

    # ---- the instruments
    def _choose_track(self, i):
        self.panel.set_shown(self.track.currentIndex())
        if i != self.track.currentIndex() and not self.session.running:
            self.track.setCurrentIndex(i)
            self._track(i)

    def _mixed(self, i):
        self.view.call("mixer", i, *self.mix[i])
        self.songs.all[self.id]["mix"] = {str(k): m for k, m in self.mix.items() if m != [False, False, 1.0]}
        self._show_mine()

    def _show_mine(self):
        self.mine.setChecked(not self.mix.get(self.track.currentIndex(), [False])[0])

    def _show_sounds(self):
        file = tab_view.sound_file()
        self.panel.sound.setText(tr("Other sounds…") if file.parent == tab_view.DIR else tr("Back to the usual sounds"))
        self.panel.sound.setToolTip(tr("Play the songs with a sound font of your own (.sf2 or .sf3)") + "\n" + tr("Sounds: {name}", name=file.stem))

    def _sounds(self):
        file = ""
        if tab_view.sound_file().parent == tab_view.DIR:
            file, _ = QFileDialog.getOpenFileName(self, tr("Other sounds…"), "", tr("Sound fonts") + " (*.sf2 *.sf3)")
            if not file:
                return
            with open(file, "rb") as f:
                head = f.read(12)
            if head[:4] != b"RIFF" or head[8:] != b"sfbk" or Path(file).stat().st_size > BIGGEST_SOUND:
                QMessageBox.warning(self, tr("Other sounds…"), tr("This is not a sound font (.sf2 or .sf3) of at most 200 MB."))
                return
        app_settings().setValue(tab_view.SOUND, file)
        self.view.use_sound()
        self._show_sounds()

    def _output_changed(self):
        """The guitar moved to this computer or back to the pedal: a song that plays goes with it."""
        to = self.studio.output()
        if to != self.to:
            self.to = to
            if self.playing:
                self.view.send_sound_to(to)

    # ---- the place in the song
    def _seek(self, bar):
        if self.loaded and not self.session.running:
            first, last = self._chosen()
            if not first <= bar <= last:
                self.part.setChecked(False)
            self.view.call("seek", bar)
            if self.map.starts:
                self.map.set_place(self.map.starts[bar])

    def _choose_bars(self, first, last, repeat=False):
        if not self.loaded or self.session.running:
            return
        for box, value in ((self.first, first + 1), (self.last, last + 1)):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        if repeat:
            self.loop.setChecked(True)
        if self.part.isChecked():
            self._section()
        else:
            self.part.setChecked(True)

    def _faster(self, by):
        if self.speed.isEnabled():
            self.speed.setValue(self.speed.value() + by)

    # ---- opening
    def open(self, id_, section=None, speed=None, track=None):
        self.stop()
        self.id, self.loaded, self.data = id_, False, None
        self.map.set_song([], 0, [])
        self.mix = {int(k): list(m) for k, m in (self.songs.all[id_].get("mix") or {}).items()}
        self.wanted = {"section": section, "speed": speed, "track": track}
        self.result.hide()
        self.neck.show_sounding({})
        song = self.songs.all[id_]
        self.title.setText(song["title"])
        self._say(tr("Opening…"))
        for w in (self.play_btn, self.practise_btn):
            w.setEnabled(False)
        import base64
        try:
            self.view.call("load", base64.b64encode(self.songs.for_player(id_)).decode())
        except (OSError, ValueError) as e:
            self._say(_reason(e))
        self.songs.update(id_, opened=time.time())

    def _event(self, kind, data):
        if kind == "loaded":
            self._show_song(data)
        elif kind == "ready" and data["bars"] and self.about:
            self._ready(data["bars"])
        elif kind == "state":
            self.playing = data["playing"]
            self.play_btn.setText(tr("Pause") if self.playing else tr("Play"))
            if self.playing:
                QTimer.singleShot(150, self, lambda: self.view.send_sound_to(self.studio.output()))
        elif kind == "finished":                                        # with Repeat on it comes after every round, and the song goes on
            if self.trainer.isChecked() and self.loop.isChecked() and not self.session.running and self.speed.value() < 100:
                self.speed.setValue(min(100, self.speed.value() + 5))
        elif kind == "position":
            self._position(data)
        elif kind == "range":
            self._range_chosen(data)
        elif kind == "error":
            self._say(tr("This file cannot be read as a tab.") if not self.loaded else tr("The tab player reports an error: {error}", error=data))

    def _show_song(self, about):
        self.about = about
        title = about["title"] or self.songs.all[self.id]["title"]
        self.songs.update(self.id, title=title, artist=about["artist"])
        self.title.setText(title + (f"  ·  {about['artist']}" if about["artist"] else ""))
        self.track.clear()
        for t in about["tracks"]:
            self.track.addItem(t["name"] or tr("Track"))
        wanted = self.wanted["track"] if self.wanted["track"] is not None else self.songs.all[self.id].get("track")
        if wanted is None:                                              # the first guitar, not the drums or the voice
            wanted = next((i for test in (lambda t: 24 <= t["program"] <= 31, lambda t: True) for i, t in enumerate(about["tracks"])
                           if len(t["tuning"]) >= 6 and test(t)), 0)
        self.track.setCurrentIndex(min(int(wanted), len(about["tracks"]) - 1))
        self.mix = {i: m for i, m in self.mix.items() if i < len(about["tracks"])}
        self.panel.set_tracks(about["tracks"], self.mix)
        self.panel.set_shown(self.track.currentIndex())
        self._show_mine()
        self.songs.all[self.id].update(tempo=about["tempo"], bars=about["bars"], tracks=len(about["tracks"]),
                                       tuning=" ".join(note_name(n) for n in about["tracks"][self.track.currentIndex()]["tuning"]))
        self.view.call("look", self.look)
        self.view.call("showTrack", self.track.currentIndex())

    def _ready(self, bars):
        """The song can be played now. This comes again after some changes of the player."""
        if self.loaded:
            return
        self.loaded, self.bars = True, bars
        section, speed = self.wanted["section"], self.wanted["speed"] or self.songs.all[self.id].get("speed", 100)
        for box in (self.first, self.last, self.part):
            box.blockSignals(True)
        self.first.setRange(1, bars)
        self.last.setRange(1, bars)
        self.first.setValue(section[0] + 1 if section else 1)
        self.last.setValue(section[1] + 1 if section else bars)
        self.part.setChecked(bool(section))
        for box in (self.first, self.last, self.part):
            box.blockSignals(False)
        for i, m in self.mix.items():
            if m != [False, False, 1.0]:
                self.view.call("mixer", i, *m)
        for w in (self.play_btn, self.practise_btn):
            w.setEnabled(True)
        self.speed.setValue(int(speed))
        self._speed(self.speed.value())
        self._options()
        self._section()
        self._read_targets()

    def _track(self, i):
        self.stop()
        self.songs.update(self.id, track=i)
        self.view.call("clearMarks")
        self.view.call("showTrack", i)
        self.panel.set_shown(i)
        self._show_mine()
        self._read_targets()

    def _read_targets(self):
        self.data = None
        self.view.call("targets", then=self._targets)

    def _targets(self, text):
        self.data = json.loads(text) if text else None
        self._check_tuning()
        if self.data:
            clock, bars = tabs.Clock(self.data["tempo"]), self.data["bars"]
            starts, at = [clock.seconds(b[0]) for b in bars], self.map.at
            self.whole = clock
            self.map.set_song(starts, clock.seconds(bars[-1][1]), [tuple(x) for x in self.data["sections"]])
            self.map.set_place(at)
            self.map.set_range(self._chosen() if self.part.isChecked() else None)
            if self.playing:
                self._make_clock()

    def _instrument_changed(self):
        self.neck.set_instrument(self.studio.instrument)
        if self.about and self.loaded:
            self._check_tuning()

    def _check_tuning(self):
        """The song's own tuning against the instrument in the player's hands: notes are judged by pitch."""
        t = self.about["tracks"][max(0, self.track.currentIndex())]
        self.practise_btn.setEnabled(bool(self.data and self.data["targets"]))
        self._show_neck()
        if t["percussion"]:
            self._say(tr("Drums cannot be marked. Choose another instrument of the song to play along."))
        elif t["tuning"] and tuple(t["tuning"]) != self.studio.instrument.strings:
            self._say(tr("The song is tuned {song}, your instrument {mine}.", song=" ".join(note_name(n) for n in t["tuning"]),
                                 mine=" ".join(note_name(n) for n in self.studio.instrument.strings))
                              + (" " + tr("Capo on fret {fret}.", fret=t["capo"]) if t["capo"] else ""))
        else:
            self._say(tr("Capo on fret {fret}.", fret=t["capo"]) if t["capo"] else "")

    # ---- options
    def _speed(self, value):
        self.speed_text.setText(f"{value}%  {round((self.about or {}).get('tempo', 0) * value / 100)} BPM")
        if self.id and self.loaded:
            self.songs.all[self.id]["speed"] = value
            self.view.call("options", {"speed": value / 100})
            if self.playing and not self.session.running:
                self._make_clock()
        self.map.set_speed(value / 100)

    def _options(self, *_):
        s = app_settings()
        s.setValue("tabs/count_in", self.count_in.isChecked())
        s.setValue("tabs/metronome", self.metronome.isChecked())
        self.view.call("options", {"loop": self.loop.isChecked(), "countIn": .8 if self.count_in.isChecked() else 0,
                                   "metronome": .8 if self.metronome.isChecked() else 0, "volume": self.studio.volume()})

    def _chosen(self) -> tuple[int, int]:
        """The bars that are played, from 0."""
        if not self.part.isChecked():
            return 0, self.bars - 1
        return min(self.first.value(), self.last.value()) - 1, max(self.first.value(), self.last.value()) - 1

    def _section(self, *_):
        if not self.loaded:
            return
        for box in (self.first, self.last):
            box.setVisible(self.part.isChecked())
        self.map.set_range(self._chosen() if self.part.isChecked() else None)
        self.view.call("range", *(self._chosen() if self.part.isChecked() else (None, None)))

    def _bars_edited(self, _):
        if self.part.isChecked():
            self._section()

    def _range_chosen(self, data):
        """Bars were chosen with the mouse in the tab."""
        if self.session.running or not self.loaded or data is None:
            return
        if (data["first"], data["last"]) != self._chosen() or not self.part.isChecked():
            self._choose_bars(data["first"], data["last"])

    # ---- playing
    def toggle(self):
        if self.session.running:
            self.session.stop()
        elif self.playing:
            self.view.call("pause")
        else:
            self._make_clock()
            self.studio.performs.emit()
            self.view.call("play")
            self.frame.start()

    def _make_clock(self):
        first, last = self._chosen()
        if self.data:
            self.targets, self.length, self.clock = tabs.section(self.data, first, last, self.speed.value() / 100)
            self.first_tick = self.data["bars"][first][0]
        else:
            self.targets, self.clock = [], None

    def practise(self):
        if self.session.running:
            self.session.stop()
            return
        if not self.data:
            return
        self._make_clock()
        if not self.targets:
            self._say(tr("There are no notes in these bars."))
            return
        self.result.hide()
        self._check_tuning()
        self.view.call("stop")
        self.view.call("clearMarks")
        self.view.call("options", {"loop": False})
        self.view.call("range", *self._chosen())
        self.began, self.played = time.time(), self._chosen()
        self._say(tr("Asking the pedal for the dry guitar…") if self.studio.ear is not None else "")
        self.session.start(Plan(self.targets, self.length), self._practise)
        self._show_running()

    def _practise(self):
        self._say(tr("Listening. Play along."))
        self._show_running()
        self.view.call("play")
        self.frame.start()

    def _show_running(self):
        on = self.session.running
        self.practise_btn.setText(tr("Stop") if on else tr("Play along and mark me"))
        for w in (self.play_btn, self.start_btn, self.speed, self.track, self.part, self.first, self.last, self.loop, self.count_in, self.trainer, self.map):
            w.setEnabled(not on)
        if not on:
            self._section()

    def _position(self, data):
        if self.data and self.map.starts:
            self.map.set_place(self.whole.seconds(data["tick"]))
        if data["seek"] or not self.playing or self.clock is None or data["tick"] <= self.first_tick:
            return                                                      # during the count-in the song stands still
        at, now = self.clock.seconds(data["tick"]), time.perf_counter()
        self.seen = at, now
        if self.session.running:
            self.session.clock(at, now)

    def _show_notes(self):
        """The notes of this moment on the neck, between two messages of the player by the clock."""
        at, when = getattr(self, "seen", (None, 0))
        if not self.playing or at is None or time.perf_counter() - when > .5:
            self.neck.show_sounding({})
            if not self.playing and not self.session.running:
                self.frame.stop()
            return
        at += time.perf_counter() - when
        frets = self.studio.instrument.frets
        self.neck.show_sounding({p: 1.0 for t in self.targets if t.time <= at < t.time + t.length for p in t.places if p[1] <= frets})

    def _mark(self, v) -> dict:
        return {"id": v.target.id, "color": verdict_color(v), "sign": SIGNS.get(v.result, {"early": "‹", "late": "›"}.get(v.timing, ""))}

    def _judged(self, _id, verdict):
        self.view.call("addMarks", [self._mark(verdict)])

    def _failed(self, text):
        self._say(tr(text))
        self.view.call("stop")
        self._show_running()

    def _finished(self, report):
        self.view.call("stop")
        self._options()
        self._show_running()
        if report is None:
            if self.note.text() in (tr("Listening. Play along."), tr("Asking the pedal for the dry guitar…")):
                self._say("")
            return
        self._say(tr("Green: right. Yellow: early ‹ or late ›. Red ×: wrong or missed. Grey ?: could not be heard clearly."))
        self.view.call("addMarks", [self._mark(v) for v in report.verdicts])
        self.result.show_report(report)
        self.report = report
        self.hard.setVisible(self._hard_bars() is not None)
        self.result.show()
        self.neck.hide()                                    # the room is for the result and the marked tab
        worst = self._hard_bars()
        if worst:
            self.view.call("showBar", worst[0])
        if len(report.verdicts) >= 4:
            tempo = self.about["tempo"] * self.speed.value() / 100
            self.studio.remember(report_entry("tab", self.id, self.songs.all[self.id]["title"], report, time.time() - self.began, tempo, speed=self.speed.value(),
                                              track=self.track.currentIndex(), section=list(self.played) if self.part.isChecked() else None))
            self.songs.save()

    def _hard_bars(self):
        """The hardest stretch as bars that are played, inside what was played just now; None if that is all of it."""
        worst = self.report.worst_bars()
        if not worst:
            return None
        order = self.data["bars"]
        inside = [n for n in range(self.played[0], self.played[1] + 1) if worst[0] <= order[n][2] <= worst[1]]
        if not inside or len(inside) >= self.played[1] - self.played[0] + 1:
            return None
        first = last = inside[0]
        while last + 1 in inside:
            last += 1
        return first, last

    def _hard(self):
        self._choose_bars(*self._hard_bars())
        self.practise()

    def _close_result(self):
        self.result.hide()
        self._check_tuning()
        self.view.call("clearMarks")

    def stop(self):
        if self.session.running:
            self.session.stop()
        if self.playing:
            self.view.call("stop")

    def _leave(self):
        self.stop()
        self.songs.save()
        self.back.emit()

    def hideEvent(self, e):
        self.stop()
        super().hideEvent(e)
