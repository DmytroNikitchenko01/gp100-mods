"""Run the app and swap its code while it runs: a tool for trying changes, not part of the app.

    python tools/hot_app.py         then, when a change is ready:   date > .reload      (in the top folder of the repository)
The window closes, all of the app's code is loaded anew and the window opens again on the same page. Python, Qt and the web engine stay loaded,
which is most of a normal start. Unsaved edits are asked about as usual, and it waits while the pedal is being updated. When the new code
fails, it waits for the next change and starts the whole program again.

    --stamp FILE    watch this file in place of .reload
    --from REPO     copy the changed files of src/ from this other checkout first. The caller then starts the program again itself:
                    exit code 77 = needed (the new code failed)"""
import argparse
import ast
import importlib
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

RESTART = 77
SKIP_DIRS, SKIP_ENDS = {"__pycache__", "gp100_mods.egg-info"}, (".dll", ".so", ".bin", ".pyc")
ap = argparse.ArgumentParser()
REPO = Path(__file__).resolve().parents[1]
ap.add_argument("--stamp", type=Path, default=REPO / ".reload")
ap.add_argument("--from", dest="source", type=Path)
ap.add_argument("--child", action="store_true", help=argparse.SUPPRESS)          # the app itself, started by watch_over()
args = ap.parse_args()
sys.path.insert(0, str(REPO / "src"))              # this checkout, also when another one is installed
loaded = time.time()                               # files changed after this are new


def say(text):
    print(f"[hot] {text}", flush=True)


def stamp():
    try:
        return args.stamp.stat().st_mtime_ns
    except OSError:
        return 0


def changed_files(top: Path, to: Path):
    for entry in os.scandir(top):
        if entry.is_dir():
            if entry.name not in SKIP_DIRS:
                yield from changed_files(Path(entry.path), to / entry.name)
        elif not entry.name.endswith(SKIP_ENDS):
            new, target = entry.stat(), to / entry.name
            old = target.stat() if target.exists() else None
            if old is None or old.st_size != new.st_size or abs(old.st_mtime - new.st_mtime) > .001:
                yield Path(entry.path), target


def edited_files():
    for file in (REPO / "src").rglob("*"):
        if file.is_file() and not SKIP_DIRS & set(file.parts) and not file.name.endswith(SKIP_ENDS) and file.stat().st_mtime > loaded:
            yield file, file


def fetch() -> bool:
    """Look at what changed, and copy it with --from. False = it has a syntax error: nothing was copied and the running app stays."""
    global loaded
    now = time.time()
    files = list(changed_files(args.source / "src", REPO / "src") if args.source else edited_files())
    for file, _ in files:
        if file.suffix == ".py":
            try:
                ast.parse(file.read_bytes(), str(file))
            except SyntaxError:
                traceback.print_exc(limit=0)
                say("syntax error: the app stays as it is")
                return False
    loaded = now
    for file, target in files if args.source else ():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, target)
    say("changed: " + (", ".join(t.name for _, t in files) or "nothing"))
    return True


def forget():
    """The next import reads the app's code again. Libraries stay."""
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        if name != "__main__" and (name.split(".")[0] == "gp100mods" or file and Path(file).is_relative_to(REPO) and "site-packages" not in file):
            del sys.modules[name]
    importlib.invalidate_caches()


class Hot:
    def __init__(self):
        from PySide6.QtWidgets import QApplication
        self.QApplication, self.app, self.seen = QApplication, None, stamp()
        self.again, self.wanted, self.busy, self.began = False, False, False, 0.0

    def __call__(self, argv):                      # in place of QApplication(...) in main.run()
        if self.app is None:
            from PySide6.QtCore import QTimer
            self.app = self.QApplication(argv)
            self.timer = QTimer()
            self.timer.timeout.connect(self.look)
        self.timer.start(150)
        return self.app

    def __getattr__(self, name):                   # QApplication.something in main.py
        return getattr(self.QApplication, name)

    def look(self):
        if self.busy:
            return
        now = stamp()
        if now != self.seen:
            self.seen, self.began = now, time.monotonic()
            self.wanted = fetch()
        if not self.wanted:
            return
        window = next((w for w in self.app.topLevelWidgets() if type(w).__name__ == "MainWindow"), None)
        if window is None or not window.isVisible() or window.update_page.busy:
            return                                 # still starting, or writing to the pedal: later
        self.busy = True                           # closing may ask something, and this timer goes on meanwhile
        try:
            if (dialog := self.app.activeModalWidget()) is not None:
                dialog.close()
                return
            self.wanted, self.again = False, True
            if not window.close():
                say("the app stays open; the new code comes when you close it")
        finally:
            self.busy = False

    def clean(self):
        """What the old code left on the application, which normally ends with it."""
        self.timer.stop()
        for child in self.app.children():
            if type(child).__module__.startswith("gp100mods") or type(child).__name__ == "QTranslator":
                child.deleteLater()
        self.app.processEvents()


class NoPicture:
    def show(self): pass
    def say(self, _text): pass
    def finish(self, _window): pass


def wait_and_restart(hot):
    say("the new code failed; waiting for the next change")
    while stamp() == hot.seen:
        time.sleep(.3)
    return RESTART


def watch_over():
    """Start the app, and start it again after new code that failed. Ends when the app is closed."""
    say(f"when a change is ready: date > {args.stamp}   (close the app to end)")
    while True:
        code = subprocess.call([sys.executable, str(Path(__file__).resolve()), "--child", *sys.argv[1:]])
        if code == 0:
            return 0
        if code != RESTART:
            say(f"the app ended with an error ({code}); waiting for the next change")
            seen = stamp()
            while stamp() == seen:
                time.sleep(.3)


def main():
    hot, first = Hot(), True
    while True:
        hot.again = False
        try:
            app_main = importlib.import_module("gp100mods.app.main")
            app_main.QApplication = hot
            app_main.scale.start_again = lambda a: os._exit(subprocess.call(a))      # the window script waits for this process
            if not first:
                app_main.scale.before = lambda: False
                app_main.StartPicture = NoPicture
                TABS = app_main.TABS_PAGE

                def prepare(self, say=None):       # the other pages are built when they are opened
                    if TABS in self.made and app_main.tab_view.available():
                        self.made[TABS].prepare()
                app_main.MainWindow.prepare = prepare
                show = app_main.MainWindow.show

                def shown(self):
                    show(self)
                    say(f"new code is running ({time.monotonic() - hot.began:.1f} s)")
                app_main.MainWindow.show = shown
            code = app_main.run([sys.argv[0]])
        except Exception:
            traceback.print_exc()
            return wait_and_restart(hot)
        if not hot.again:
            return code
        hot.clean()
        del app_main
        forget()
        first = False


if __name__ == "__main__":
    try:
        code = main() if args.child or args.source else watch_over()
    except KeyboardInterrupt:
        code = 0
    sys.stdout.flush()
    os._exit(code)                                 # after several rounds Python's own teardown of Qt is not worth trusting
