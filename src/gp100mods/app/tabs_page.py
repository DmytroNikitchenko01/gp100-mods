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
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QMessageBox, QSpinBox,
                               QStackedWidget, QVBoxLayout, QWidget)

from gp100mods.i18n import tr
from gp100mods.music import score, tabs
from gp100mods.music.theory import note_name

from . import tab_view
from .learn_widgets import ResultCard, button, heading, percent, scrolled, verdict_color
from .neck import Neck
from .session import Plan, Session
from .studio import TAB_FILES, read_json, report_entry, write_json
from .widgets import Card, NoWheelComboBox, NoWheelSlider, app_settings, label
from .workers import Job

PACKAGE = "PySide6-Addons"
SIGNS = {score.MISSED: "×", score.WRONG: "×", score.UNSURE: "?"}
BIGGEST_FILE = 30 * 2 ** 20
BIGGEST_SOUND = 200 * 2 ** 20


class Songs:
    """The library: copies of the files and what is known about them, so a song stays when the original is moved."""

    def __init__(self, directory: Path):
        self.directory = directory / "songs"
        self.index = self.directory / "songs.json"
        self.all = {k: v for k, v in read_json(self.index, {}).items() if isinstance(v, dict) and (self.directory / str(v.get("file"))).is_file()}

    def add(self, path: Path) -> str:
        data = path.read_bytes()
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
            except OSError as e:
                QMessageBox.warning(self, tr("Could not add the song"), f"{p.name}\n\n{e}")
        self.library.refresh()
        if len(added) == 1 and tab_view.available():
            self.open(added[0])

    def open(self, id_: str, **options):
        if id_ not in self.songs.all or not tab_view.available():
            return
        if self.player is None:
            self.player = SongPlayer(self)
            self.player.back.connect(self._back)
            self.stack.addWidget(self.player)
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
        self.known, self.fresh, self.until = self._files(), {}, time.monotonic() + self.PATIENCE_S
        self.timer.start()

    def look(self):
        now = self._files()
        fresh = {p: v for p, v in now.items() if self.known.get(p) != v and v[1]}
        done = [p for p, v in fresh.items() if self.fresh.get(p) == v]           # it did not grow since the last look
        self.fresh = fresh
        if done:
            self.stop()
            self.arrived.emit(max(done, key=lambda p: fresh[p]))
        elif time.monotonic() > self.until:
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
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search"))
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
        self.need.body.addWidget(label(tr("Drawing and playing tabs needs a web engine. It is a separate part because of its size: about 170 MB to download.")))
        row = QHBoxLayout()
        self.install_btn = button(tr("Download and install"), self._install, primary=True)
        row.addWidget(self.install_btn)
        self.install_text = label("", role="small")
        row.addWidget(self.install_text, 1)
        self.need.body.addLayout(row)
        if getattr(sys, "frozen", False):                           # a packaged app has no pip
            self.install_btn.hide()
            self.install_text.setText(tr("The packaged app does not include it yet. Run the app from its source code to use tabs (see the README)."))
        self.need.setVisible(not tab_view.available())
        v.addWidget(self.need)
        self.inside = QWidget()
        self.list = QVBoxLayout(self.inside)
        self.list.setContentsMargins(0, 0, 6, 0)
        self.list.setSpacing(8)
        v.addWidget(scrolled(self.inside), 1)
        self.refresh()

    def refresh(self, *_):
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.hide()
                w.deleteLater()
        songs, words = self.page.songs.all, self.search.text().lower().split()
        self.search.setVisible(bool(songs))
        if not songs:
            card = Card()
            card.body.addWidget(label(tr("Drop your tabs here"), role="h2"))
            card.body.addWidget(label(tr("Guitar Pro files (.gp3, .gp4, .gp5, .gpx, .gp) and MusicXML. The app shows the notes and the tab, plays all "
                                         "instruments at any speed, repeats the hard part, and listens to you playing along."), muted=True))
            self.list.addWidget(card)
        best = {}
        for h in self.page.studio.history:
            if h.get("kind") == "tab" and h.get("overall") is not None:
                best[h["id"]] = max(best.get(h["id"], 0), h["overall"])
        for id_, s in sorted(songs.items(), key=lambda x: -x[1].get("opened", x[1].get("added", 0))):
            if all(w in f"{s['title']} {s['artist']}".lower() for w in words):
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
        import PySide6

        def run(_progress):
            import subprocess
            done = subprocess.run([sys.executable, "-m", "pip", "install", f"{PACKAGE}=={PySide6.__version__}"], capture_output=True, text=True)
            if done.returncode:
                raise RuntimeError((done.stderr.strip().splitlines() or ["pip"])[-1])

        self.install_btn.setEnabled(False)
        self.install_text.setText(tr("Downloading. This takes a few minutes…"))
        job = Job(0, run, self)
        job.signals.done.connect(lambda *_: self.install_text.setText(tr("Installed. Close the app and open it again.")))
        job.signals.failed.connect(lambda _i, text: (self.install_btn.setEnabled(True), self.install_text.setText(tr("It did not work: {reason}", reason=text))))
        job.start()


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
        text.addWidget(label("  ·  ".join(x for x in (song.get("artist"), Path(song["file"]).suffix[1:].upper(),
                                                      tr("best {result}", result=percent(best)) if best is not None else "") if x), role="small"))
        row.addLayout(text, 1)
        row.addWidget(button(tr("Remove"), lambda: self.remove.emit(self.id), link=True))
        row.addWidget(button(tr("Open"), lambda: self.open.emit(self.id)))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.open.emit(self.id)


class Mixer(QDialog):
    """Every instrument of the song: on, alone, how loud."""

    def __init__(self, player):
        super().__init__(player)
        self.player = player
        self.setWindowTitle(tr("Instruments of the song"))
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setHorizontalSpacing(14)
        self.rows = []
        for i, t in enumerate(player.about["tracks"]):
            state = player.mix.setdefault(i, [False, False, 1.0])
            mute, solo, volume = QCheckBox(tr("Mute")), QCheckBox(tr("Solo")), NoWheelSlider(Qt.Horizontal)
            mute.setChecked(state[0])
            solo.setChecked(state[1])
            volume.setRange(0, 150)
            volume.setValue(round(state[2] * 100))
            volume.setMinimumWidth(140)
            volume.setAccessibleName(tr("Volume of {track}", track=t["name"]))
            for w, signal in ((mute, mute.toggled), (solo, solo.toggled), (volume, volume.valueChanged)):
                signal.connect(lambda _=None, i=i: self._changed(i))
            for column, w in enumerate((label(t["name"], role="strong"), mute, solo, volume)):
                grid.addWidget(w, i, column)
            self.rows.append((mute, solo, volume))
        grid.setColumnStretch(0, 1)
        v.addWidget(scrolled(inner))
        row = QHBoxLayout()
        self.sound = label("", role="small")
        row.addWidget(self.sound, 1)
        self.own_btn = button(tr("Other sounds…"), self._other_sounds)
        self.own_btn.setToolTip(tr("Play the songs with a sound font of your own (.sf2 or .sf3)"))
        row.addWidget(self.own_btn)
        self.usual_btn = button(tr("The usual ones"), lambda: self._use(""))
        row.addWidget(self.usual_btn)
        row.addWidget(button(tr("Close"), self.accept))
        v.addLayout(row)
        self._show_sound()
        self.resize(600, min(520, 130 + 38 * len(self.rows)))

    def _show_sound(self):
        own = tab_view.sound_file().parent != tab_view.DIR
        self.sound.setText(tr("Sounds: {name}", name=tab_view.sound_file().stem))
        self.usual_btn.setVisible(own)

    def _other_sounds(self):
        file, _ = QFileDialog.getOpenFileName(self, tr("Other sounds…"), "", tr("Sound fonts") + " (*.sf2 *.sf3)")
        if not file:
            return
        with open(file, "rb") as f:
            head = f.read(12)
        if head[:4] != b"RIFF" or head[8:] != b"sfbk" or Path(file).stat().st_size > BIGGEST_SOUND:
            QMessageBox.warning(self, tr("Other sounds…"), tr("This is not a sound font (.sf2 or .sf3) of at most 200 MB."))
            return
        self._use(file)

    def _use(self, file):
        app_settings().setValue(tab_view.SOUND, file)
        self.player.view.use_sound()
        self._show_sound()

    def _changed(self, i):
        mute, solo, volume = self.rows[i]
        self.player.mix[i] = [mute.isChecked(), solo.isChecked(), volume.value() / 100]
        self.player.view.call("mixer", i, *self.player.mix[i])


class SongPlayer(QWidget):
    back = Signal()

    def __init__(self, page: TabsPage):
        super().__init__()
        self.page, self.studio, self.songs = page, page.studio, page.songs
        self.id, self.about, self.mix, self.playing, self.loaded, self.clock, self.first_tick = "", None, {}, False, False, None, 0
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
        top.addWidget(button(tr("Mixer…"), lambda: self.about and Mixer(self).exec()))
        v.addLayout(top)

        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.play_btn = button(tr("Play"), self.toggle)
        self.play_btn.setFixedWidth(84)
        bar.addWidget(self.play_btn)
        self.practise_btn = button(tr("Play along and mark me"), self.practise, primary=True)
        bar.addWidget(self.practise_btn)
        self.speed = NoWheelSlider(Qt.Horizontal)
        self.speed.setRange(25, 150)
        self.speed.setPageStep(5)
        self.speed.setMinimumWidth(70)
        self.speed.setAccessibleName(tr("Speed"))
        self.speed_text = label("100%", wrap=False)
        self.speed_text.setFixedWidth(92)
        self.speed.valueChanged.connect(self._speed)
        bar.addWidget(label(tr("Speed"), muted=True, wrap=False))
        bar.addWidget(self.speed, 1)
        bar.addWidget(self.speed_text)
        v.addLayout(bar)
        bar = QHBoxLayout()
        bar.setSpacing(12)
        self.part = QCheckBox(tr("Only bars"))
        self.part.toggled.connect(self._section)
        bar.addWidget(self.part)
        self.first, self.last = QSpinBox(), QSpinBox()
        for box, name in ((self.first, tr("First bar")), (self.last, tr("Last bar"))):
            box.setRange(1, 1)
            box.setFixedWidth(72)
            box.setAlignment(Qt.AlignCenter)
            box.setAccessibleName(name)
            box.valueChanged.connect(self._bars_edited)
            bar.addWidget(box)
        s = app_settings()
        self.loop, self.count_in, self.metronome = QCheckBox(tr("Repeat")), QCheckBox(tr("Count-in")), QCheckBox(tr("Metronome"))
        self.count_in.setChecked(s.value("tabs/count_in", True, bool))
        self.metronome.setChecked(s.value("tabs/metronome", False, bool))
        for box in (self.loop, self.count_in, self.metronome):
            box.toggled.connect(self._options)
            bar.addWidget(box)
        bar.addStretch(1)
        self.profile = NoWheelComboBox()
        self.profile.setAccessibleName(tr("What is shown"))
        for text, id_ in ((tr("Notes and tab"), "ScoreTab"), (tr("Tab only"), "Tab"), (tr("Notes only"), "Score")):
            self.profile.addItem(text, id_)
        self.profile.setCurrentIndex(max(0, self.profile.findData(s.value("tabs/profile", "ScoreTab", str))))
        self.profile.activated.connect(self._profile)
        bar.addWidget(self.profile)
        v.addLayout(bar)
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
        v.addWidget(self.view, 1)
        self.neck = Neck(self.studio.instrument)
        v.addWidget(self.neck)
        self.session = Session(self.studio, parent=self, delay_key="tabs/delay")
        self.session.judged.connect(self._judged)
        self.session.finished.connect(self._finished)
        self.session.failed.connect(self._failed)
        self.frame = QTimer(self)
        self.frame.setInterval(33)
        self.frame.timeout.connect(self._show_notes)
        self.studio.instrumentChanged.connect(self._instrument_changed)
        self.studio.volumeChanged.connect(lambda: self.view.call("options", {"volume": self.studio.volume()}))

    # ---- opening
    def open(self, id_, section=None, speed=None, track=None):
        self.stop()
        self.id, self.loaded, self.data, self.mix = id_, False, None, {}
        self.wanted = {"section": section, "speed": speed, "track": track}
        self.result.hide()
        self.neck.show_sounding({})
        song = self.songs.all[id_]
        self.title.setText(song["title"])
        self.note.setText(tr("Opening…"))
        for w in (self.play_btn, self.practise_btn):
            w.setEnabled(False)
        import base64
        try:
            self.view.call("load", base64.b64encode(self.songs.path(id_).read_bytes()).decode())
        except OSError as e:
            self.note.setText(str(e))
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
                QTimer.singleShot(150, lambda: tab_view.send_sound_to(self.studio.output()))
        elif kind == "position":
            self._position(data)
        elif kind == "range":
            self._range_chosen(data)
        elif kind == "error":
            self.note.setText(tr("This file cannot be read as a tab.") if not self.loaded else tr("The tab player reports an error: {error}", error=data))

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
            wanted = next((i for i, t in enumerate(about["tracks"]) if len(t["tuning"]) >= 6), 0)
        self.track.setCurrentIndex(min(int(wanted), len(about["tracks"]) - 1))
        self.view.call("profile", self.profile.currentData())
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
        self._read_targets()

    def _read_targets(self):
        self.data = None
        self.view.call("targets", then=self._targets)

    def _targets(self, text):
        self.data = json.loads(text) if text else None
        self._check_tuning()

    def _instrument_changed(self):
        self.neck.set_instrument(self.studio.instrument)
        if self.about and self.loaded:
            self._check_tuning()

    def _check_tuning(self):
        """The song's own tuning against the instrument in the player's hands: notes are judged by pitch."""
        t = self.about["tracks"][max(0, self.track.currentIndex())]
        self.practise_btn.setEnabled(bool(self.data and self.data["targets"]))
        self.neck.setVisible(bool(t["tuning"]) and len(t["tuning"]) == len(self.studio.instrument.strings))
        if t["percussion"]:
            self.note.setText(tr("Drums cannot be marked. Choose another instrument of the song to play along."))
        elif t["tuning"] and tuple(t["tuning"]) != self.studio.instrument.strings:
            self.note.setText(tr("The song is tuned {song}, your instrument {mine}.", song=" ".join(note_name(n) for n in t["tuning"]),
                                 mine=" ".join(note_name(n) for n in self.studio.instrument.strings))
                              + (" " + tr("Capo on fret {fret}.", fret=t["capo"]) if t["capo"] else ""))
        else:
            self.note.setText(tr("Capo on fret {fret}.", fret=t["capo"]) if t["capo"] else "")

    # ---- options
    def _speed(self, value):
        self.speed_text.setText(f"{value}%  {round((self.about or {}).get('tempo', 0) * value / 100)} BPM")
        if self.id and self.loaded:
            self.songs.all[self.id]["speed"] = value
            self.view.call("options", {"speed": value / 100})

    def _options(self, *_):
        s = app_settings()
        s.setValue("tabs/count_in", self.count_in.isChecked())
        s.setValue("tabs/metronome", self.metronome.isChecked())
        self.view.call("options", {"loop": self.loop.isChecked(), "countIn": .8 if self.count_in.isChecked() else 0,
                                   "metronome": .8 if self.metronome.isChecked() else 0, "volume": self.studio.volume()})

    def _profile(self, _):
        app_settings().setValue("tabs/profile", self.profile.currentData())
        self.view.call("profile", self.profile.currentData())

    def _chosen(self) -> tuple[int, int]:
        """The bars that are played, from 0."""
        if not self.part.isChecked():
            return 0, self.bars - 1
        return min(self.first.value(), self.last.value()) - 1, max(self.first.value(), self.last.value()) - 1

    def _section(self, *_):
        if not self.loaded:
            return
        for box in (self.first, self.last):
            box.setEnabled(self.part.isChecked())
        self.view.call("range", *(self._chosen() if self.part.isChecked() else (None, None)))

    def _bars_edited(self, _):
        if self.part.isChecked():
            self._section()

    def _range_chosen(self, data):
        """Bars were chosen with the mouse in the tab."""
        if self.session.running or not self.loaded or data is None:
            return
        for box, value in ((self.first, data["first"] + 1), (self.last, data["last"] + 1)):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        self.part.setChecked(True)

    # ---- playing
    def toggle(self):
        if self.session.running:
            self.session.stop()
        elif self.playing:
            self.view.call("pause")
        else:
            self._make_clock()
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
            self.note.setText(tr("There are no notes in these bars."))
            return
        self.result.hide()
        self._check_tuning()
        self.view.call("stop")
        self.view.call("clearMarks")
        self.view.call("options", {"loop": False})
        self.view.call("range", *self._chosen())
        self.began, self.played = time.time(), self._chosen()
        self.session.start(Plan(self.targets, self.length))
        if not self.session.running:
            return
        self.note.setText(tr("Listening. Play along."))
        self._show_running()
        self.view.call("play")
        self.frame.start()

    def _show_running(self):
        on = self.session.running
        self.practise_btn.setText(tr("Stop") if on else tr("Play along and mark me"))
        for w in (self.play_btn, self.speed, self.track, self.part, self.first, self.last, self.loop, self.count_in):
            w.setEnabled(not on)
        if not on:
            self._section()

    def _position(self, data):
        if data["seek"] or not self.playing or self.clock is None or data["tick"] <= self.first_tick:
            return                                                      # during the count-in the song stands still
        at, now = self.clock.seconds(data["tick"]), time.monotonic()
        self.seen = at, now
        if self.session.running:
            self.session.clock(at, now)

    def _show_notes(self):
        """The notes of this moment on the neck, between two messages of the player by the clock."""
        at, when = getattr(self, "seen", (None, 0))
        if not self.playing or at is None or time.monotonic() - when > .5:
            self.neck.show_sounding({})
            if not self.playing and not self.session.running:
                self.frame.stop()
            return
        at += time.monotonic() - when
        frets = self.studio.instrument.frets
        self.neck.show_sounding({p: 1.0 for t in self.targets if t.time <= at < t.time + t.length for p in t.places if p[1] <= frets})

    def _mark(self, v) -> dict:
        return {"id": v.target.id, "color": verdict_color(v), "sign": SIGNS.get(v.result, {"early": "‹", "late": "›"}.get(v.timing, ""))}

    def _judged(self, _id, verdict):
        self.view.call("addMarks", [self._mark(verdict)])

    def _failed(self, text):
        self.note.setText(tr(text))
        self.view.call("stop")
        self._show_running()

    def _finished(self, report):
        self.view.call("stop")
        self._options()
        self._show_running()
        if report is None:
            if self.note.text() == tr("Listening. Play along."):
                self.note.setText("")
            return
        self.note.setText(tr("Green: right. Yellow: early ‹ or late ›. Red ×: wrong or missed. Grey ?: could not be heard clearly."))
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
        first, last = self._hard_bars()
        for box, value in ((self.first, first + 1), (self.last, last + 1)):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        self.part.setChecked(True)
        self._section()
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
