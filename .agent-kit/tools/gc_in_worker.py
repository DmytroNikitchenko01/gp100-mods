"""pytest plugin: Python's cycle collector runs after every test, in a worker thread, and never anywhere else.

Makes a rare crash certain: a window that a test dropped without deleting it is then taken apart by Shiboken in any order.
PYTHONPATH=$PWD/src:$PWD/.agent-kit/tools python -m pytest -q -p gc_in_worker tests/test_window.py ...   (what-works.md, 3.3)"""
import gc
import sys
import threading

gc.disable()


def pytest_runtest_logfinish(nodeid, location):
    thread = threading.Thread(target=gc.collect)
    thread.start()
    thread.join()
    widgets = sys.modules.get("PySide6.QtWidgets")
    if widgets and widgets.QApplication.instance():
        widgets.QApplication.processEvents()
