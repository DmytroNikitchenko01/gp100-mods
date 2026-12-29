"""Report a problem: what is in the .zip, that it holds no home folder, and that the pedal is let go."""
import io
import zipfile
from pathlib import Path
from urllib.parse import unquote

import pytest

pytest.importorskip("PySide6")
from PySide6.QtGui import QDesktopServices                                          # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog                             # noqa: E402

from fake_og import FakeOg                                                          # noqa: E402
from gp100mods.app import errors, report_dialog as R                                # noqa: E402
from gp100mods.app.editor_page import EditorPage                                    # noqa: E402
from gp100mods.pedal import memory_dump                                             # noqa: E402
from test_editor_gui import qapp, wait_for                                          # noqa: E402, F401


@pytest.fixture
def report(qapp, tmp_path, monkeypatch):                                            # noqa: F811
    """make(connected) -> (dialog, fake pedal). Nothing opens a browser: `report.opened` has the addresses."""
    log = tmp_path / "errors.log"
    log.write_text(f'File "{Path.home()}/music/x.py", line 1\nKeyError\n', encoding="utf-8")
    monkeypatch.setattr(errors, "log_file", lambda: log)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "r.zip"), ""))
    opened, made = [], []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(bytes(url.toEncoded()).decode()))

    def make(connected=True):
        def nobody():
            raise OSError("no pedal")
        fake = FakeOg()
        fake._memory_setup()
        editor = EditorPage(connector=fake.connector if connected else nobody)
        made.append(editor)
        dialog = R.ReportDialog(editor)
        dialog.show()
        if connected:
            assert wait_for(lambda: editor.connected_ok, qapp)
        dialog.title.setText("No sound")
        dialog.what.setPlainText(f"I opened {Path.home()}/song.gp and it was silent.")
        return dialog, fake
    make.opened, make.path = opened, tmp_path / "r.zip"
    yield make
    for editor in made:
        editor.shutdown()


def contents(path):
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist()}


def saved(dialog, qapp):                                                            # noqa: F811
    dialog.make.click()
    assert wait_for(lambda: not dialog.github.isHidden(), qapp, 30000), dialog.note.text()


def test_with_a_pedal_its_flash_is_in_the_report(report, qapp):                     # noqa: F811
    dialog, fake = report()
    saved(dialog, qapp)
    files = contents(report.path)
    assert set(files) == {"report.md", "errors.log", "pedal-memory.zip"}
    assert memory_dump.open_dump(io.BytesIO(files["pedal-memory.zip"]))["flash"] == bytes(fake.memory[0x60000000])
    text = files["report.md"].decode()
    assert text.startswith("# No sound\n") and "~/song.gp" in text and "editing protocol" in text and "~/music/x.py" in files["errors.log"].decode()
    assert not any(str(Path.home()).encode() in f for f in files.values())
    dialog.close()
    assert wait_for(lambda: not dialog.editor.connected_ok, qapp)                   # the port is free again


def test_without_a_pedal_there_is_still_a_report(report, qapp):                     # noqa: F811
    dialog, _ = report(connected=False)
    saved(dialog, qapp)
    files = contents(report.path)
    assert set(files) == {"report.md", "errors.log"} and "Pedal: not connected" in files["report.md"].decode()


def test_a_dump_that_fails_is_told_in_the_report(report, qapp, monkeypatch):        # noqa: F811
    dialog, _ = report()

    def broken(*a, **k):
        raise ValueError("cable out")
    monkeypatch.setattr(memory_dump, "dump", broken)
    saved(dialog, qapp)
    files = contents(report.path)
    assert "pedal-memory.zip" not in files and "could not be read" in files["report.md"].decode() and "without the memory dump" in dialog.note.text()


def test_the_github_page_is_filled_in_and_a_long_text_is_copied(report, qapp):      # noqa: F811
    dialog, _ = report(connected=False)
    saved(dialog, qapp)
    dialog.github.click()
    url = unquote(report.opened[-1])
    assert "/issues/new?title=No sound&body=I opened ~/song.gp" in url and str(Path.home()) not in url
    dialog.text = "é long " * 500
    dialog.github.click()
    assert len(report.opened[-1]) <= R.MAX_URL and "Paste the text here" in unquote(report.opened[-1])
    assert QApplication.clipboard().text().startswith(dialog.text)
