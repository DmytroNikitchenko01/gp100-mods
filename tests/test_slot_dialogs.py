"""The windows for NAM captures and cab IRs: what can go wrong while a file is on its way to the pedal."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("numpy")
import numpy as np  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QInputDialog  # noqa: E402

from gp100mods.app.cabs_dialog import CabsDialog  # noqa: E402
from gp100mods.app.captures_dialog import CapturesDialog  # noqa: E402
from gp100mods.nam import convert  # noqa: E402
from test_cab_irs import ir, wav  # noqa: E402
from test_editor_gui import qapp, wait_for  # noqa: E402,F401
from test_editor_sync import Pedal, open_page  # noqa: E402
from test_nam_captures import sample_blob  # noqa: E402


@pytest.fixture
def page(qapp, monkeypatch):                                                                        # noqa: F811
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: (k["text"], True)))
    monkeypatch.setattr(convert, "convert_nam", lambda data, name: sample_blob())
    p = open_page(qapp, Pedal(protocol=6))
    assert wait_for(lambda: p.capture_names is not None, qapp)
    yield p
    p.cat.cab_names = {}
    p.fake.delay = 0
    p.shutdown()
    p.close()


def opened(kind, page, qapp, **options):                                                            # noqa: F811
    dialog = kind(page, **options)
    dialog.show()
    assert wait_for(lambda: dialog.status.text() == "" and dialog.pedal_ok, qapp)
    return dialog


def cab(tmp_path):
    path = tmp_path / "Café 4x12.wav"
    path.write_bytes(wav(np.stack([ir(654, 48000)] * 2, axis=1), rate=48000, channels=2, float32=True))
    return str(path)


def test_the_button_follows_the_selected_slot(page, qapp, tmp_path):                                # noqa: F811
    page.fake.captures[2] = sample_blob()
    d = opened(CapturesDialog, page, qapp)
    d.list.setCurrentRow(1)
    assert not d.del_btn.isEnabled()
    d.list.setCurrentRow(2)
    assert d.del_btn.isEnabled()
    d.accept()
    d = opened(CabsDialog, page, qapp)
    d.list.setCurrentRow(4)
    d._add(cab(tmp_path))
    assert wait_for(lambda: d.status.text() == "Done.", qapp)
    assert d.slots[4]["name"] == "Cafe 4x12" and d.rename_btn.isEnabled()          # not "Caf? 4x12"
    d.list.setCurrentRow(5)
    assert not d.rename_btn.isEnabled()
    d.accept()


@pytest.mark.parametrize("kind", [CapturesDialog, CabsDialog])
def test_a_lost_connection_is_not_reported_as_done(page, qapp, tmp_path, kind):                     # noqa: F811
    d = opened(kind, page, qapp)
    d.list.setCurrentRow(0)
    page.fake.dead = True
    d._add(cab(tmp_path))
    assert wait_for(lambda: not d.busy and not page.connected_ok, qapp)
    wait_for(lambda: False, qapp, 100)
    assert "was disconnected, so this did not finish" in d.status.text() and "check the slot" in d.status.text()
    assert not d.add_btn.isEnabled() and d.close_btn.isEnabled()
    page.fake.dead = False
    assert wait_for(lambda: d.add_btn.isEnabled(), qapp)                           # the Editor found the pedal again
    assert d.status.text() == ""
    d._add(cab(tmp_path))
    assert wait_for(lambda: d.status.text() == "Done.", qapp)
    d.accept()


@pytest.mark.parametrize("error", [AttributeError("'NoneType' object has no attribute 'get'"), KeyError("layers"),
                                   UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")])
def test_a_damaged_file_does_not_block_the_window(page, qapp, tmp_path, monkeypatch, error):         # noqa: F811
    def broken(_data, _name):
        raise error
    monkeypatch.setattr(convert, "convert_nam", broken)
    path = tmp_path / "x.nam"
    path.write_bytes(b"{}")
    d = opened(CapturesDialog, page, qapp)
    d._add(str(path))
    assert wait_for(lambda: not d.busy, qapp)
    assert d.status.text() == "This file could not be converted. It is not an A2 capture, or it is damaged."
    assert d.add_btn.isEnabled()
    d.accept()


def test_the_window_cannot_be_closed_while_it_sends(page, qapp, tmp_path):                          # noqa: F811
    d = opened(CabsDialog, page, qapp)
    page.fake.delay = 0.01
    d._add(cab(tmp_path))
    assert d.busy and not d.close_btn.isEnabled()
    QTest.keyClick(d, Qt.Key_Escape)
    d.close()                                              # the X of the window
    assert d.isVisible()
    page.fake.delay = 0
    assert wait_for(lambda: d.status.text() == "Done.", qapp)
    QTest.keyClick(d, Qt.Key_Escape)
    assert not d.isVisible()


def test_a_file_dropped_on_the_editor_opens_its_window(page, qapp, tmp_path, monkeypatch):           # noqa: F811
    from pathlib import Path
    seen = []

    def run(dialog):
        dialog.show()
        assert wait_for(lambda: dialog.status.text() == "Done.", qapp)
        seen.append((type(dialog), dialog.slots[0]["name"]))
        dialog.accept()
    monkeypatch.setattr(CabsDialog, "exec", run)
    assert page.drop_file(Path(cab(tmp_path))) and seen == [(CabsDialog, "Cafe 4x12")]
    assert not page.drop_file(tmp_path / "a.gif")


@pytest.mark.parametrize("taken,full", [((1,), False), (range(17), True)])
def test_several_files_go_to_the_empty_slots(page, qapp, tmp_path, monkeypatch, taken, full):       # noqa: F811
    from PySide6.QtWidgets import QFileDialog

    from gp100mods.cab import convert as cab_convert
    from gp100mods.app.widgets import app_settings
    record = cab_convert.convert_wav(open(cab(tmp_path), "rb").read(), "Old")
    page.fake._cab_setup()
    for slot in taken:
        page.fake.cab_records[slot] = record
    folder = tmp_path / "irs"
    folder.mkdir()
    data = open(cab(tmp_path), "rb").read()
    for name in ("b.wav", "A.wav", "d.wav", "e.wav"):
        (folder / name).write_bytes(data)
    (folder / "c.wav").write_bytes(b"not a sound")
    folders = []

    def choose(_parent, _title, start, _filter):
        folders.append(start)
        return [str(folder / f"{n}.wav") for n in "bAcde"], ""
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(choose))
    app_settings().remove("folders/CabsDialog")
    d = opened(CabsDialog, page, qapp)
    d._add()
    assert d.busy
    assert wait_for(lambda: not d.busy and "are on the pedal" in d.status.text(), qapp)
    text = d.status.text()
    if full:                                                  # slots 18, 19 and 20: A, b, and the broken one
        assert [d.slots[i] and d.slots[i]["name"] for i in (17, 18, 19)] == ["A", "b", None]
        assert text.startswith("2 of 5 files") and "for 2 of them" in text
    else:
        assert [s and s["name"] for s in d.slots[:6]] == ["A", "Old", "b", None, "d", "e"]
        assert text.startswith("4 of 5 files") and "empty slot" not in text
    assert "c.wav: That is not a WAV file." in text and d.add_btn.isEnabled()
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(lambda _p, _t, start, _f: (folders.append(start), ([], ""))[1]))
    d._add()
    assert folders[0] == "" and folders[1] == str(folder) and not d.busy
    d.accept()


def test_ready_made_cabinets_go_to_the_empty_slots(page, qapp, monkeypatch):                       # noqa: F811
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QDialog

    from gp100mods.app import cabs_dialog, ready_cabs
    from gp100mods.cab import convert as cab_convert
    cabs = ready_cabs.ready_cabs()
    data = {c["name"]: (ready_cabs.FOLDER / c["file"]).read_bytes() for c in cabs}
    page.fake._cab_setup()
    for slot in (0, *range(3, 20)):
        page.fake.cab_records[slot] = cab_convert.convert_wav(data[cabs[0]["name"]], cabs[0]["name"] if slot == 0 else f"Own {slot}")
    d = opened(CabsDialog, page, qapp)

    def choose(self):
        self.show()
        lines = {self.list.item(i).data(Qt.UserRole)["name"]: self.list.item(i) for i in range(self.list.count())
                 if self.list.item(i).data(Qt.UserRole)}
        assert list(lines) == [c["name"] for c in cabs]
        assert not lines[cabs[0]["name"]].flags() & Qt.ItemIsEnabled                  # it is on the pedal already
        assert self.free == 2 and not self.ok.isEnabled()

        def click(name, dx):
            r = self.list.visualItemRect(lines[name])
            self.list.scrollToItem(lines[name])
            r = self.list.visualItemRect(lines[name])
            QTest.mouseClick(self.list.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(r.x() + dx, r.center().y()))
        click(cabs[1]["name"], 200)                                                   # on the text, and on the box
        click(cabs[-1]["name"], 10)
        assert [c["name"] for c in self.chosen()] == [cabs[1]["name"], cabs[-1]["name"]] and self.ok.isEnabled()
        click(cabs[2]["name"], 200)
        assert not self.ok.isEnabled()                                                # three, and two places
        click(cabs[2]["name"], 200)
        return QDialog.Accepted
    monkeypatch.setattr(cabs_dialog.ReadyCabsDialog, "exec", choose)
    d.ready_btn.click()
    assert wait_for(lambda: not d.busy and "are on the pedal" in d.status.text(), qapp)
    assert d.status.text().startswith("2 of 2 files")
    assert [d.slots[i]["name"] for i in (1, 2)] == [cabs[1]["name"], cabs[-1]["name"]]
    assert page.fake.cab_records[1] == cab_convert.convert_wav(data[cabs[1]["name"]], cabs[1]["name"])
    d.accept()


def test_ready_made_cabinets_with_shift_ctrl_and_ctrl_a(qapp):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from gp100mods.app import ready_cabs
    cabs = [c["name"] for c in ready_cabs.ready_cabs()]
    d = ready_cabs.ReadyCabsDialog([{"name": cabs[2]}, *[None] * 9])                  # the third is on the pedal, 9 places are free
    d.show()
    row = {d.list.item(i).data(Qt.UserRole)["name"]: i for i in range(d.list.count()) if d.list.item(i).data(Qt.UserRole)}

    def click(n, keys=Qt.NoModifier, dx=200):
        item = d.list.item(row[cabs[n]])
        d.list.scrollToItem(item)
        r = d.list.visualItemRect(item)
        QTest.mouseClick(d.list.viewport(), Qt.LeftButton, keys, QPoint(r.x() + dx, r.center().y()))
    chosen = lambda: [cabs.index(c["name"]) for c in d.chosen()]
    click(1)
    click(4, Qt.ShiftModifier)
    assert chosen() == [1, 3, 4]                                                      # not the one that is there already
    click(9, Qt.ControlModifier)
    click(3, Qt.ControlModifier, 10)                                                  # on the box, and off again
    assert chosen() == [1, 4, 9]
    click(4)
    click(1, Qt.ShiftModifier)                                                        # Shift takes ticks away too, upwards
    assert chosen() == [9]
    click(8)
    click(12, Qt.ShiftModifier)                                                       # over the heading "For bass"
    assert chosen() == [8, 9, 10, 11, 12] and d.ok.isEnabled()
    QTest.keyClick(d.list, Qt.Key_A, Qt.ControlModifier)
    assert len(chosen()) == 12 and not d.ok.isEnabled() and "3" in d.status.text()
    d.all_btn.click()
    assert chosen() == [] and not d.ok.isEnabled()
    d.all_btn.click()
    assert len(chosen()) == 12
    d.close()


def test_ready_made_cabinets_are_complete():
    from gp100mods.app import ready_cabs
    from gp100mods.cab import convert as cab_convert
    from gp100mods.i18n import LANGUAGES
    cabs = ready_cabs.ready_cabs()
    assert len(cabs) <= 20 and len({c["name"] for c in cabs}) == len(cabs)
    assert {c["file"] for c in cabs} == {p.name for p in ready_cabs.FOLDER.glob("*.wav")}
    for c in cabs:
        record = cab_convert.convert_wav((ready_cabs.FOLDER / c["file"]).read_bytes(), c["name"])
        assert cab_convert.cab_name_from_file(c["name"]) == c["name"]                 # nothing cut off
        assert cab_convert.quieter_by(record) < 1.3, c["name"]
        assert set(c["about"]) == set(LANGUAGES) and all(c["about"].values())


def test_ready_made_cabinets_differ_from_each_other():
    """In thirds of an octave, 63 Hz to 6.3 kHz, without the level: two that sound the same would waste a place."""
    import numpy as np

    from gp100mods.app import ready_cabs
    from gp100mods.cab import convert as cab_convert
    f = np.fft.rfftfreq(1 << 16, 1 / 44100)
    curves = []
    for c in ready_cabs.ready_cabs():
        x, rate = cab_convert.read_wav((ready_cabs.FOLDER / c["file"]).read_bytes())
        assert rate == 44100
        p = np.abs(np.fft.rfft(x, 1 << 16)) ** 2
        t = np.array([10 * np.log10(p[(f > m / 2 ** (1 / 6)) & (f < m * 2 ** (1 / 6))].mean()) for m in 63 * 2 ** (np.arange(21) / 3)])
        curves.append((c["name"], t - t.mean()))
    for i, (a, x) in enumerate(curves):
        for b, y in curves[:i]:
            assert np.sqrt(((x - y) ** 2).mean()) > 1.4, (a, b)


def test_a_name_the_pedal_cannot_show_is_asked_again(page, qapp, tmp_path, monkeypatch):             # noqa: F811
    asked, answers = [], iter(["Мій кабінет", "   ", "x" * 17, "My cab"])

    def get(_parent, _title, question, text=""):
        asked.append(question)
        return next(answers), True
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(get))
    d = opened(CabsDialog, page, qapp)
    d._add(cab(tmp_path))
    assert wait_for(lambda: d.status.text() == "Done.", qapp)
    assert d.slots[0]["name"] == "My cab" and len(asked) == 4
    assert "only Latin letters, digits and signs" in asked[1] and "1 to 16 characters" in asked[2] and "1 to 16" in asked[3]
    d.accept()


def test_the_text_of_both_windows_wraps(page, qapp):                                                # noqa: F811
    from PySide6.QtWidgets import QLabel
    for kind in (CapturesDialog, CabsDialog):
        d = opened(kind, page, qapp)
        assert all(text.wordWrap() for text in d.findChildren(QLabel) if len(text.text()) > 60)
        d.accept()


def test_a_cab_slot_is_emptied(page, qapp, tmp_path, monkeypatch):                                   # noqa: F811
    d = opened(CabsDialog, page, qapp)
    assert d.del_btn.isHidden()                                       # this pedal (protocol 6) cannot do it
    d.accept()
    page.fake.protocol = page.protocol = 19
    d = opened(CabsDialog, page, qapp)
    d.list.setCurrentRow(4)
    d._add(cab(tmp_path))
    assert wait_for(lambda: d.status.text() == "Done." and d.slots[4], qapp) and d.del_btn.isEnabled()
    monkeypatch.setattr(d, "_ask", lambda *a: False)
    d.del_btn.click()
    assert d.slots[4] and not d.busy                                  # Cancel leaves it
    monkeypatch.setattr(d, "_ask", lambda *a: True)
    d.del_btn.click()
    assert wait_for(lambda: d.slots[4] is None and not d.busy, qapp) and not d.del_btn.isEnabled()


@pytest.mark.parametrize("kind", [CapturesDialog, CabsDialog])
def test_several_slots_are_emptied_at_once(page, qapp, tmp_path, monkeypatch, kind):               # noqa: F811
    from gp100mods.cab import convert as cab_convert
    page.fake.protocol = page.protocol = 19
    page.fake._cab_setup()
    if kind is CabsDialog:
        store = page.fake.cab_records
        for i in (1, 2, 4, 7):
            store[i] = cab_convert.convert_wav(open(cab(tmp_path), "rb").read(), f"Cab {i}")
    else:
        store = page.fake.captures
        for i in (1, 2, 4, 7):
            store[i] = sample_blob()
    d = opened(kind, page, qapp)
    left = lambda: [i for i, s in enumerate(d.slots) if s]                                          # noqa: E731
    assert left() == [1, 2, 4, 7]
    asked = []
    monkeypatch.setattr(d, "_ask", lambda title, text: asked.append(text))                          # Cancel

    def click(row, keys=Qt.NoModifier):
        d.list.scrollToItem(d.list.item(row))
        QTest.mouseClick(d.list.viewport(), Qt.LeftButton, keys, d.list.visualItemRect(d.list.item(row)).center())
    click(1)
    click(4, Qt.ShiftModifier)                                        # with the empty slot 3 between them
    assert d.del_btn.isEnabled() and (kind is CapturesDialog or not d.rename_btn.isEnabled())
    d.del_btn.click()
    assert "Remove 3 " in asked[0] and not d.busy and left() == [1, 2, 4, 7]
    monkeypatch.setattr(d, "_ask", lambda title, text: True)
    d.list.setFocus()
    QTest.keyClick(d.list, Qt.Key_Delete)
    assert wait_for(lambda: not d.busy and left() == [7], qapp) and d.status.text() == "Done."
    assert not d.del_btn.isEnabled()                                  # only empty ones are chosen now
    click(7)
    QTest.keyClick(d.list, Qt.Key_A, Qt.ControlModifier)
    d.del_btn.click()
    assert wait_for(lambda: not d.busy and left() == [], qapp)
    d.accept()


def test_when_one_cannot_be_removed_the_others_stay(page, qapp, tmp_path, monkeypatch):             # noqa: F811
    from gp100mods.cab import convert as cab_convert
    from gp100mods.editor.protocol import PedalError
    page.fake.protocol = page.protocol = 19
    page.fake._cab_setup()
    for i in range(3):
        page.fake.cab_records[i] = cab_convert.convert_wav(open(cab(tmp_path), "rb").read(), f"Cab {i}")
    d = opened(CabsDialog, page, qapp)
    client, real = page.worker.client, page.worker.client.cab_delete

    def delete(slot):
        if slot == 1:
            raise PedalError(9)
        real(slot)
    monkeypatch.setattr(client, "cab_delete", delete)
    monkeypatch.setattr(d, "_ask", lambda *a: True)
    d.list.selectAll()
    d.del_btn.click()
    assert wait_for(lambda: not d.busy and "Removed 1 of 3." in d.status.text(), qapp)
    assert [bool(s) for s in d.slots[:3]] == [False, True, True] and len(d.status.text()) > 20 and d.add_btn.isEnabled()
    d.accept()


@pytest.mark.parametrize("language", ["en", "ru"])
def test_nothing_is_cut_off_and_nothing_lies_on_the_list(page, qapp, language):                     # noqa: F811
    for kind in (CapturesDialog, CabsDialog):
        d = opened(kind, page, qapp)
        if language == "ru":                                          # its longest texts
            d.add_btn.setText("Загрузить .wav файл…")
            d.del_btn.setText("Переименовать")
            d.fit()
        d._show("One line\nand another\nand one more")
        qapp.processEvents()
        for b in (d.add_btn, *d.slot_btns, d.close_btn):
            assert b.isHidden() or b.width() >= b.sizeHint().width()
        assert d.list.geometry().bottom() < d.status.geometry().top() and d.status.height() >= d.status.heightForWidth(d.status.width())
        d.accept()
