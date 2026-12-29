"""tools/hot_app.py: new code gets into the running app, and code that is broken does not end it. In a copy, as a program of its own."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
REPO = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the settings folder of its own (XDG_CONFIG_HOME) is Linux only")
def test_new_code_is_swapped_in_and_broken_code_is_survived(tmp_path):
    copy, log = tmp_path / "copy", tmp_path / "log.txt"
    shutil.copytree(REPO / "src", copy / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    shutil.copytree(REPO / "tools", copy / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    main = copy / "src/gp100mods/app/main.py"
    good, turn = main.read_text(encoding="utf-8"), 0
    env = {**os.environ, "GP100_EDITOR_CONNECTOR": "no_such_module:none", "PYTHONUNBUFFERED": "1",
           **{f"XDG_{name}_HOME": str(tmp_path / name) for name in ("CONFIG", "DATA", "STATE", "CACHE")}}

    def wait(text, seconds=60):
        end = time.time() + seconds
        while text not in log.read_text():
            assert app.poll() is None and time.time() < end, f"no {text!r} in:\n{log.read_text()}"
            time.sleep(.1)

    def change(code):
        nonlocal turn
        turn += 1
        main.write_text(code, encoding="utf-8")
        (copy / ".reload").write_text(str(turn))

    with log.open("w") as out:
        app = subprocess.Popen([sys.executable, str(copy / "tools/hot_app.py")], stdout=out, stderr=out, env=env, start_new_session=True)
    try:
        started = "\nimport builtins\nfrom PySide6.QtCore import QTimer as _T\n_show = MainWindow.show\n" \
                  "MainWindow.show = lambda self: (_show(self), _T.singleShot(0, lambda: builtins.print('WINDOW {}', flush=True)))\n"
        wait("when a change is ready")
        time.sleep(4)                                              # the first window; a change that comes earlier waits for it anyway
        change(good + started.format("one"))
        wait("WINDOW one")
        change("def broken(:\n")
        wait("syntax error: the app stays as it is")
        change(good + "\nraise RuntimeError('fails when imported')\n")
        wait("the new code failed; waiting for the next change")
        change(good + started.format("two"))
        wait("WINDOW two")
        change(good + started.format("three") + "_T.singleShot(1500, lambda: QApplication.instance().quit())\n")
        wait("WINDOW three")
    finally:
        if app.poll() is None:
            os.killpg(app.pid, 15)
        app.wait(20)
