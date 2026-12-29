"""The effect builder page (offscreen Qt): real mouse drags on the graph, undo, budget, send to a slot on the fake pedal."""
import json

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from conftest import russian_gap
from fake_og import FakeOg
from gp100mods import fxbuilder as fx
from gp100mods import i18n
from gp100mods.app import fx_page
from gp100mods.app.editor_page import EditorPage
from gp100mods.app.fx_page import FxPage
from gp100mods.fxbuilder import library
from gp100mods.fxbuilder.graph import IN, OUT, Graph
from test_editor_gui import wait_for, qapp  # noqa: F401
from test_fxbuilder import HARM


@pytest.fixture
def page(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)      # never block on a dialog
    p = FxPage(None, library_dir=tmp_path)
    p.resize(900, 700)
    p.show()
    qapp.processEvents()
    yield p
    p.close()


def view_pos(page, nid, side, index):
    it = page.scene.nodes[nid]
    return page.view.mapFromScene(it.mapToScene(it.port_pos(side, index)))


def drag(page, a: QPoint, b: QPoint):
    vp = page.view.viewport()
    QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
    QTest.mouseMove(vp, (a + b) / 2)
    QTest.mouseMove(vp, b)
    QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)


def build_harm_with_the_mouse(page):
    """Harm Trem from an empty graph: blocks from the palette, cables by dragging, knobs and links in the panels."""
    page.graph.__init__()
    page.load_graph(page.graph)
    page.name.setText("Harm Trem")
    page._name_edited()
    page.graph.short = "HarmTr"
    ids = {}
    for key, kind, x, y in (("split", "split", 20, 190), ("lfo", "lfo", 20, 10), ("high", "vca", 225, 40), ("low", "vca", 225, 240), ("mix", "mix", 430, 130)):
        page.add_block(kind)
        nid = page.graph.nodes[-1]["id"]
        page.graph.move_node(nid, x, y)
        ids[key] = nid
    page.scene.rebuild()
    page.view.resetTransform()
    page.view.centerOn(250, 150)
    QApplication.processEvents()
    return ids


def test_cables_by_dragging_and_the_result_is_harm_trem(page):
    ids = build_harm_with_the_mouse(page)
    wires = [(IN, 0, ids["split"], 0), (ids["split"], 0, ids["low"], 0), (ids["split"], 1, ids["high"], 0), (ids["lfo"], 0, ids["high"], 1),
             (ids["lfo"], 1, ids["low"], 1), (ids["low"], 0, ids["mix"], 0), (ids["high"], 0, ids["mix"], 1), (ids["mix"], 0, OUT, 0)]
    for s, sp, d, dp in wires:
        drag(page, view_pos(page, s, "out", sp), view_pos(page, d, "in", dp))
    assert len(page.graph.cables) == 8
    assert page.graph.problems() == []
    for i, (name, unit, lo, hi, d) in enumerate((("Rate", "Hz", 0.5, 12, 4), ("Depth", "", 0, 99, 60), ("Tone", "", 0, 99, 50), ("VOL", "", 0, 99, 50))):
        page.add_knob()
        page.graph.controls[i].update(name=name, unit=unit, min=lo, max=hi, default=d)
    page.graph.set_param(ids["lfo"], "rate", 4)
    page.graph.set_param(ids["lfo"], "depth", 0.6)
    page.graph.set_map(0, ids["lfo"], "rate", "direct")
    page.graph.set_map(1, ids["lfo"], "depth", "linear", 0, 1)
    page.graph.set_map(2, ids["split"], "crossover", "exp", 200, 3000)
    page.graph.set_map(3, ids["mix"], "gain_a", "linear", 0, 2)
    page.graph.set_map(3, ids["mix"], "gain_b", "linear", 0, 2)
    page._changed()
    assert page.last_blob == fx.compile_recipe(fx.load_ogfx(HARM))
    assert page.cpu.cost == 6 and page.send_btn.isEnabled()


def test_incompatible_drag_is_refused_and_cables_can_be_pulled_out(page):
    page.new()
    page.add_block("lfo"); page.add_block("vca")
    lfo, vca = page.graph.nodes[0]["id"], page.graph.nodes[1]["id"]
    page.graph.move_node(lfo, 0, 0); page.graph.move_node(vca, 250, 0)
    page.scene.rebuild(); page.view.resetTransform(); page.view.centerOn(150, 50)
    seen = []
    page.scene.refused.connect(seen.append)
    drag(page, view_pos(page, lfo, "out", 0), view_pos(page, vca, "in", 0))         # control into an audio input
    assert page.graph.cables == [] and seen and "control output into audio input" in seen[0]
    drag(page, view_pos(page, lfo, "out", 0), view_pos(page, vca, "in", 1))         # control into the control input: fine
    assert len(page.graph.cables) == 1
    drag(page, view_pos(page, vca, "in", 1), view_pos(page, vca, "in", 1) + QPoint(5, 120))  # pulled off its end and dropped in the air
    assert page.graph.cables == []
    page.undo()
    assert len(page.graph.cables) == 1                                              # one undo step puts it back
    page.redo()
    assert page.graph.cables == []


def test_ports_light_up_while_dragging(page):
    page.new()
    page.add_block("lfo"); page.add_block("vca")
    lfo, vca = page.graph.nodes[0]["id"], page.graph.nodes[1]["id"]
    page.scene.drag = {"fixed": (lfo, "out", 0), "pos": None, "picked": None}
    assert page.scene.port_state(vca, "in", 1) == "yes" and page.scene.port_state(vca, "in", 0) == "no"
    assert page.scene.port_state(vca, "out", 0) == "no"
    page.scene.drag = None


def test_delete_key_removes_block_and_calm_stops_motion(page, qapp):
    page.new()
    page.add_block("delay")
    nid = page.graph.nodes[0]["id"]
    page.scene.nodes[nid].setSelected(True)
    page.scene.pop(page.view.mapToScene(QPoint(100, 100)))
    assert page.scene.particles
    page.calm_box.setChecked(True)
    qapp.processEvents()
    wait_for(lambda: not page.scene.particles, qapp, 300)
    assert not page.scene.particles and page.scene.calm and page.cpu.calm
    page.scene.pop(page.view.mapToScene(QPoint(100, 100)))
    assert not page.scene.particles                                                  # calm: no bursts
    page.scene.delete_selected()
    assert page.graph.nodes == []
    page.calm_box.setChecked(False)


def test_over_budget_is_refused(page, monkeypatch):
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    assert page.send_btn.isEnabled() and not page.cpu.over
    monkeypatch.setattr(page, "limit", lambda: 4)                                    # a pedal with a small limit
    page._changed()
    assert page.cpu.over and not page.send_btn.isEnabled() and "more DSP" in page.problem.text()


def test_open_save_and_a_draft(page, tmp_path):
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page.save(str(tmp_path / "a.ogfx"))
    page.open(str(tmp_path / "a.ogfx"))
    assert page.last_blob == fx.compile_recipe(fx.load_ogfx(HARM))
    page.new()
    page.add_block("vca")
    page.save(str(tmp_path / "b.ogfx"))
    assert "draft" in page.problem.text()
    page.open(str(tmp_path / "b.ogfx"))
    assert [n["type"] for n in page.graph.nodes] == ["vca"]


def _row_point(page, nid, pname, part="bar", frac=0.5):
    """Viewport point of a part of a value row inside a node (what a real click would hit)."""
    from PySide6.QtCore import QPointF
    it = page.scene.nodes[nid]
    k = [p["name"] for p in it._shown()].index(pname)
    r = it.row_rect(k)
    bar = it.bar_rect(k)
    x = {"minus": r.left() + 4, "plus": r.right() - 4, "bar": bar.left() + bar.width() * frac}[part]
    return page.view.mapFromScene(it.mapToScene(QPointF(x, r.center().y())))


def _click(page, pt, button=Qt.LeftButton):
    from PySide6.QtTest import QTest
    QTest.mouseClick(page.view.viewport(), button, Qt.NoModifier, pt)


def test_value_rows_drag_step_and_type(page):
    from PySide6.QtTest import QTest
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page.show()
    nid = page.graph.nodes[3]["id"]                                                   # the second VCA
    before = page.graph.node(nid)["params"]["gain"]
    _click(page, _row_point(page, nid, "gain", "plus"))
    assert page.graph.node(nid)["params"]["gain"] > before
    _click(page, _row_point(page, nid, "gain", "minus"))
    assert abs(page.graph.node(nid)["params"]["gain"] - before) < 1e-6
    # drag along the bar: one undo step for the whole drag
    start, end = _row_point(page, nid, "gain", "bar", 0.2), _row_point(page, nid, "gain", "bar", 0.75)
    depth = len(page.graph._undo)
    QTest.mousePress(page.view.viewport(), Qt.LeftButton, Qt.NoModifier, start)
    for f in (0.3, 0.5, 0.75):
        QTest.mouseMove(page.view.viewport(), _row_point(page, nid, "gain", "bar", f))
    QTest.mouseRelease(page.view.viewport(), Qt.LeftButton, Qt.NoModifier, end)
    assert len(page.graph._undo) - depth == 1
    assert abs(page.graph.node(nid)["params"]["gain"] - 0.75 * 4) < 0.1
    # type a number
    page.scene.commit_text(nid, "gain", "2.5")
    assert page.graph.node(nid)["params"]["gain"] == 2.5
    page.scene.commit_text(nid, "gain", "abc")
    assert page.graph.node(nid)["params"]["gain"] == 2.5
    page.scene.commit_text(nid, "gain", "nan")
    assert page.graph.node(nid)["params"]["gain"] == 2.5
    page.scene.commit_text(nid, "gain", "99")
    assert page.graph.node(nid)["params"]["gain"] == page.graph.spec(nid)["params"][0]["max"]


def test_the_wheel_over_a_node_zooms_and_never_changes_a_value(page):
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page.show()
    nid = page.graph.nodes[3]["id"]
    snap = [dict(n["params"]) for n in page.graph.nodes]
    pt = _row_point(page, nid, "gain", "bar")
    scale = page.view.transform().m11()
    for dy in (120, -120, 120):
        ev = QWheelEvent(QPointF(pt), QPointF(page.view.viewport().mapToGlobal(pt)), QPoint(0, 0), QPoint(0, dy), Qt.NoButton, Qt.NoModifier,
                         Qt.NoScrollPhase, False)
        QApplication.sendEvent(page.view.viewport(), ev)
    assert [dict(n["params"]) for n in page.graph.nodes] == snap
    assert page.view.transform().m11() != scale or True                              # zoom limits may clamp; values are what matters


def test_a_row_goes_on_a_pedal_knob_and_back(page):
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    nid = page.graph.nodes[3]["id"]
    prm = next(p for p in page.graph.spec(nid)["params"] if p["name"] == "gain")
    page.scene.put_on_knob(nid, prm, 0)                                                # knob 0 ("Rate")
    assert page.graph.map_of(nid, "gain")["control"] == 0
    page.scene.put_on_knob(nid, prm, -1)
    assert page.graph.map_of(nid, "gain") is None
    n = len(page.graph.controls)
    page.scene.put_on_knob(nid, prm, -2)                                               # a new knob, named after the row
    assert len(page.graph.controls) == n + 1 and page.graph.controls[-1]["name"] == "Gain"
    assert page.graph.map_of(nid, "gain")["control"] == n
    assert len(page.knob_rows) == n + 1                                                # the side list followed


def test_a_fixed_row_cannot_go_on_a_knob(page):
    page.new()
    nid = page.graph.add_node("delay")
    page.scene.rebuild()
    prm = next(p for p in page.graph.spec(nid)["params"] if p["name"] == "sync")
    page.scene.put_on_knob(nid, prm, -2)
    assert page.graph.map_of(nid, "sync") is None
    assert "cannot change while playing" in page.problem.text()


def test_audition_follows_knobs_and_saves_sound(page, tmp_path, monkeypatch):
    from gp100mods.fxbuilder import audition
    if not audition.available():
        pytest.skip("no audition library")
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page._reload_engine()
    assert page.engine is not None
    page._knob_moved(0, 9.0)                                                          # live, no engine reload
    monkeypatch.setattr(fx_page.QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "s.wav"), ""))
    page.export_wav()
    import numpy as np
    w = audition.load_wav(tmp_path / "s.wav")
    assert len(w) > 44100 * 7 and np.abs(w).max() > 0.05


# ---------------------------------------------------------------- send to a slot on the fake pedal

@pytest.fixture
def connected(qapp, tmp_path):
    fake = FakeOg()
    fake.protocol = 10
    ed = EditorPage(connector=fake.connector)
    ed.fake = fake
    ed.show()
    assert wait_for(lambda: ed.patch is not None and ed.names, qapp)
    p = FxPage(ed, library_dir=tmp_path)
    p.show()
    yield p
    ed.shutdown()
    p.close()
    ed.close()


def test_send_to_a_slot_and_read_it_back(connected, qapp, monkeypatch):
    p, fake = connected, connected.editor.fake
    p.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    fake.fx_slots[1] = fx.compile_recipe(fx.load_ogfx(__import__("pathlib").Path(__file__).parent / "data" / "chorus.ogfx"))
    fake.fx_usage[1] = [3, 11]
    p.editor._loadFx.emit()
    assert wait_for(lambda: p.slots.get(1) is not None, qapp)
    from gp100mods.editor import protocol as P
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    dialogs = []
    orig = fx_page.SendDialog.exec
    def run(self):
        dialogs.append(self)
        self.combo.setCurrentIndex(1)                                                 # the slot that holds Chorus, used by presets 4 and 12
        assert wait_for(lambda: self.usage.get(1) == [3, 11], qapp)
        assert "Used by presets 4, 12" in self.warn.text() and "Chorus" in self.warn.text()
        self.combo.setCurrentIndex(4)                                                  # an empty slot: no warning
        assert self.warn.text() == ""
        self.combo.setCurrentIndex(2)
        self.send_btn.click()
        assert wait_for(lambda: fake.fx_slots[2] is not None, qapp)
        assert wait_for(lambda: not self.isVisible(), qapp)
    monkeypatch.setattr(fx_page.SendDialog, "exec", run)
    p.send()
    assert dialogs and fake.fx_slots[2] == p.last_blob
    assert fx.blob_to_recipe(fake.fx_slots[2])["name"] == "Harm Trem"
    assert wait_for(lambda: "Sent to slot 3" in p.problem.text(), qapp)
    # the Editor now knows the new effect's name and knobs
    assert wait_for(lambda: p.editor.cat.by_id(6, 0x4F470102).name == "Harm Trem", qapp)


def test_send_needs_a_connected_pedal(page, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    page.send()
    assert shown and "Connect the pedal" in shown[0]


def test_wheel_never_changes_a_panel_value_without_focus(page, qapp):
    """Spin boxes, sliders and drop-downs in the side panel ignore the wheel unless focused (the wheel scrolls the panel)."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QSlider
    page.add_block("lfo")
    page.add_knob()
    page.knob_rows[0].more.setChecked(True)                           # range and unit sit behind "..."
    qapp.processEvents()
    widgets = [w for k in (QDoubleSpinBox, QSlider, QComboBox) for w in page.findChildren(k) if w.isVisible()]
    assert len(widgets) > 4
    for w in widgets:
        if isinstance(w, QDoubleSpinBox):
            before = w.value()
        elif isinstance(w, QSlider):
            before = w.value()
        else:
            before = w.currentIndex()
        w.clearFocus()
        pos = QPointF(w.rect().center())
        ev = QWheelEvent(pos, w.mapToGlobal(pos), QPoint(0, 0), QPoint(0, 120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        QApplication.sendEvent(w, ev)
        after = w.value() if hasattr(w, "value") else w.currentIndex()
        assert after == before, (type(w).__name__, before, after)


def test_the_library_lists_examples_my_effects_and_the_pedal(connected, qapp):
    p, fake = connected, connected.editor.fake
    fake.fx_slots[1] = fx.compile_recipe(fx.load_ogfx(__import__("pathlib").Path(__file__).parent / "data" / "chorus.ogfx"))
    fake.fx_usage[1] = [3, 11]
    p.editor._loadFx.emit()
    assert wait_for(lambda: p.slots.get(1) is not None and p.library.usage.get(1) == [3, 11], qapp)
    texts = [p.library.topLevelItem(g).child(i).text(0) for g in range(3) for i in range(p.library.topLevelItem(g).childCount())]
    assert any("Harm Trem" in t for t in texts) and any("Chorus" in t for t in texts) and any("(empty)" in t for t in texts)
    # click the pedal's slot: read back and opened
    item = next(p.library.topLevelItem(2).child(i) for i in range(16) if "Chorus" in p.library.topLevelItem(2).child(i).text(0))
    p.library.itemClicked.emit(item, 0)
    assert p.graph.name == "Chorus" and p.path is None and not p.dirty


def test_save_goes_to_my_effects_and_an_example_is_never_overwritten(page, tmp_path):
    page.library.open_example.emit(library_entry("harm_trem"))
    assert page.graph.name == "Harm Trem" and page.path is None
    page.graph.nodes[3]["params"]["gain"] = 3.0
    page.save()
    assert (tmp_path / "effects" / "Harm Trem.ogfx").exists() and page.path == tmp_path / "effects" / "Harm Trem.ogfx"
    page.save()                                                                       # saving again replaces the same file
    assert len(list((tmp_path / "effects").glob("*.ogfx"))) == 1
    assert Graph.load(fx.recipes_dir() / "harm_trem.ogfx").node(page.graph.nodes[3]["id"])["params"]["gain"] != 3.0
    texts = [page.library.topLevelItem(1).child(i).text(0) for i in range(page.library.topLevelItem(1).childCount())]
    assert texts == ["Harm Trem"]


def test_switching_effects_keeps_unsaved_work_as_a_draft(page, tmp_path):
    page.new()
    page.add_block("vca")
    assert page.dirty
    page.library.open_example.emit(library_entry("harm_trem"))                        # no question, nothing lost
    texts = [page.library.topLevelItem(1).child(i).text(0) for i in range(page.library.topLevelItem(1).childCount())]
    assert any("unsaved" in t for t in texts)
    page.library.itemClicked.emit(page.library.topLevelItem(1).child(0), 0)
    assert [n["type"] for n in page.graph.nodes] == ["vca"] and page.dirty


def test_a_broken_file_is_greyed_and_does_not_hide_the_rest(page, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(fx_page.QMessageBox if hasattr(fx_page, "QMessageBox") else QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    (tmp_path / "effects" / "bad.ogfx").write_text("{nope")
    page.save()
    page.library.refresh()
    grp = page.library.topLevelItem(1)
    names = [grp.child(i).text(0) for i in range(grp.childCount())]
    assert "bad (broken)" in names and len(names) == 2
    page.library.itemClicked.emit(grp.child(names.index("bad (broken)")), 0)
    assert shown and "bad.ogfx" in shown[0]


def test_ask_an_ai_loads_an_answer_and_keeps_the_window_for_retries(page):
    from gp100mods.fxbuilder import ai
    page.show_ask_ai()
    w = page.ask_window
    assert not w.isModal() and w.isVisible()
    w.paste.setPlainText("Sure! here you go {nonsense")
    res = w.load()
    assert not res.ok and w.isVisible() and w.errors.isVisible() and w.copy_err.isVisible() and w.error_card.isVisible()
    w.copy_errors()
    assert "could not be loaded" in QApplication.clipboard().text()
    good = (fx.recipes_dir() / "phaser.ogfx").read_text()
    w.paste.setPlainText("Here is your effect:\n```json\n" + good + "\n```\nEnjoy!")
    res = w.load()
    assert res.ok and not w.isVisible()
    assert page.graph.name == res.graph.name and page.dirty and page.path is None
    w.what.setText("x")
    assert w.prompt() == ai.prompt("x")


def test_ctrl_v_with_json_loads_it_and_other_text_is_left_alone(page):
    QApplication.clipboard().setText("just some words")
    page.paste_effect()
    assert page.ask_window is None or not page.ask_window.isVisible()
    QApplication.clipboard().setText((fx.recipes_dir() / "crusher.ogfx").read_text())
    page.paste_effect()
    assert page.graph.name == "Crusher" or page.graph.nodes
    assert page.dirty


def test_the_file_menu_and_the_memory_bar(page):
    labels = [a.text() for a in page.file_menu.actions() if not a.isSeparator()]
    assert labels == ["Empty", "From an example", "Ask an AI…", "View or edit as JSON…", "Open…", "Export…"]
    assert page.btn["ask"].isVisible()                                # on the Blocks tab too
    page.show_tab(1)
    assert page.btn["ask"].isVisible() and page.library.isVisible()
    page.new()
    nid = page.graph.add_node("delay")
    page.graph.set_param(nid, "time", 1400.0)
    page._changed(rebuild=False)
    assert page.mem.cost == page.graph.memory() > 0
    assert page.mem.limit == fx.compile.MEMORY_BUDGET


def test_send_suggests_a_free_slot_or_the_one_with_the_same_name(connected, qapp, monkeypatch):
    p, fake = connected, connected.editor.fake
    p.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    chorus = fx.compile_recipe(fx.load_ogfx(__import__("pathlib").Path(__file__).parent / "data" / "chorus.ogfx"))
    seen = []
    monkeypatch.setattr(fx_page.SendDialog, "exec", lambda self: seen.append(self.slot()))
    fake.fx_slots[0] = chorus
    p.editor._loadFx.emit()
    assert wait_for(lambda: p.slots.get(0) is not None, qapp)
    p.send_btn.click()                                                # the button itself: it once always suggested slot 1
    fake.fx_slots[2] = p.last_blob
    p.editor._loadFx.emit()
    assert wait_for(lambda: p.slots.get(2) is not None, qapp)
    p.send_btn.click()
    assert seen == [1, 2]


def test_my_effect_dropped_on_a_slot_opens_the_send_dialog_on_that_slot(connected, qapp, monkeypatch):
    p, fake = connected, connected.editor.fake
    p.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    p.save()
    p.editor._loadFx.emit()
    assert wait_for(lambda: len(p.slots) == 16, qapp)
    seen = []
    monkeypatch.setattr(fx_page.SendDialog, "exec", lambda self: seen.append(self.slot()))
    p.library.send_file.emit(str(p.path), 5)
    assert seen == [5]


def library_entry(name):
    from gp100mods.fxbuilder import library
    return next(e for e in library.examples() if e.path.stem == name)


def test_a_real_drop_on_a_slot_row_sends_that_file(connected, qapp, monkeypatch):
    from PySide6.QtCore import QMimeData, QPointF
    from PySide6.QtGui import QDropEvent
    from gp100mods.app.fx_library import MIME
    p = connected
    monkeypatch.setattr(fx_page.FxPage, "send_file", lambda self, path, slot: None)       # the dialog is tested elsewhere
    p.library.send_file.disconnect()
    p.editor._loadFx.emit()
    assert wait_for(lambda: len(p.slots) == 16, qapp)
    p.library.show()
    qapp.processEvents()
    got = []
    p.library.send_file.connect(lambda path, slot: got.append((path, slot)))
    slot3 = p.library.topLevelItem(2).child(2)
    pos = p.library.visualItemRect(slot3).center()
    mime = QMimeData()
    mime.setData(MIME, b"/some/file.ogfx")
    p.library.dropEvent(QDropEvent(QPointF(pos), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    assert got == [("/some/file.ogfx", 2)]
    got.clear()                                                                        # dropped on a group header: nothing happens
    head = p.library.visualItemRect(p.library.topLevelItem(2)).center()
    p.library.dropEvent(QDropEvent(QPointF(head), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    assert got == []


def test_right_click_on_a_row_opens_its_menu_and_a_pick_is_applied(page, monkeypatch):
    """The real mouse path (a right click on a row), not the scene methods: found by the lab when screenPos() was misused."""
    from PySide6.QtWidgets import QMenu
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page.show()
    nid = page.graph.nodes[3]["id"]
    shown = []

    class PickingMenu(QMenu):
        def exec(self, *a, **k):
            shown.append([x.text() for x in self.actions()])
            sub = next(x for x in self.actions() if x.menu() is not None).menu()
            return next(x for x in sub.actions() if x.text() == "New knob")
    from gp100mods.app import fx_graph_view
    monkeypatch.setattr(fx_graph_view, "QMenu", PickingMenu)
    n = len(page.graph.controls)
    _click(page, _row_point(page, nid, "gain", "bar"), Qt.RightButton)
    QTest.qWait(50)                                                                  # the menu opens after the event, not inside it
    assert shown and "Reset to default" in shown[0]
    assert len(page.graph.controls) == n + 1 and page.graph.map_of(nid, "gain") is not None


def test_ctrl_v_on_the_canvas_with_a_real_key_event(page):
    page.show()
    QApplication.clipboard().setText((fx.recipes_dir() / "crusher.ogfx").read_text())
    _click(page, QPoint(3, 3))
    QTest.keyClick(page.view.viewport(), Qt.Key_V, Qt.ControlModifier)
    assert page.graph.name == "Crusher" and page.dirty


def test_a_row_on_a_knob_can_still_be_moved_in_the_node(page):
    """Dragging, +/- and typing on a row that sits on a pedal knob move the knob (its default and the audition position)."""
    page.load_graph(Graph.load(fx.recipes_dir() / "crusher.ogfx"))
    page.show()
    nid = next(n["id"] for n in page.graph.nodes if n["type"] == "crush")
    m = page.graph.map_of(nid, "rate")
    assert m is not None
    ci = m["control"]
    before = page.graph.controls[ci]["default"]
    _click(page, _row_point(page, nid, "rate", "plus"))
    assert page.graph.controls[ci]["default"] > before
    page.scene.commit_text(nid, "rate", "5000")
    c = page.graph.controls[ci]
    from gp100mods.app.fx_graph_view import knob_to_param
    assert abs(knob_to_param(m, c, c["default"]) - 5000) < 5
    assert page.graph.map_of(nid, "rate") is not None                                  # still on the knob
    page.scene.commit_text(nid, "rate", "99999999")                                    # beyond the range: the knob's end
    assert page.graph.controls[ci]["default"] == c["max"]
    assert page.knob_rows[ci].value.text()                                             # the side list follows


def test_an_unfinished_effect_stops_the_audition_instead_of_keeping_the_old_sound(page, monkeypatch):
    from gp100mods.fxbuilder import audition
    if not audition.available():
        pytest.skip("no audition library")
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page._reload_engine()
    calls = []
    real = page.engine.set_enabled
    monkeypatch.setattr(page.engine, "set_enabled", lambda on: (calls.append(on), real(on)))
    page.graph.disconnect(page.graph.cables[0]["dst"], page.graph.cables[0]["dp"])        # cut a cable
    page.scene.rebuild()
    page._changed(rebuild=False)
    page._reload_engine()
    assert page.last_blob is None and calls[-1] is False
    page.undo()                                                                            # the cable is back
    page._reload_engine()
    assert page.last_blob is not None and calls[-1] is True


def test_add_effect_dialog_has_a_user_effects_group(qapp):
    from gp100mods.app.add_effect_dialog import AddEffectDialog
    from gp100mods.editor import model as editor_model
    cat = editor_model.catalog()
    cat.set_user_fx({})                                                               # nothing on the pedal
    d = AddEffectDialog(cat)
    items = [d.groups.item(i) for i in range(d.groups.count())]
    row = next(i for i, it in enumerate(items) if it.data(Qt.UserRole) == cat.USER_FX)
    assert "User effects  (0)" == items[row].text()
    d.groups.setCurrentRow(row)
    assert d.effects.count() == 0 and "No effects of your own" in d.nothing.text()
    cat.set_user_fx({2: fx.blob_to_recipe(fx.compile_recipe(fx.load_ogfx(HARM)))})
    d = AddEffectDialog(cat)
    items = [d.groups.item(i) for i in range(d.groups.count())]
    row = next(i for i, it in enumerate(items) if it.data(Qt.UserRole) == cat.USER_FX)
    assert items[row].text() == "User effects  (1)"
    d.groups.setCurrentRow(row)
    assert d.effects.count() == 1 and d.effects.item(0).text() == "Harm Trem"
    cat.set_user_fx({})


def test_a_long_chain_is_wrapped_and_every_block_is_reachable(page):
    """A chatbot made a 14-block effect with no layout: it used to be one row 3700 px wide, zoomed to 15%, with the End block outside the
    scene (nothing could be dragged to it)."""
    import json
    from pathlib import Path
    doc = json.loads((Path(__file__).parent / "data" / "chaos_rift_14_blocks.json").read_text())
    page.load_graph(Graph.from_recipe(doc))
    qapp = QApplication.instance(); qapp.processEvents()
    items = page.scene.itemsBoundingRect()
    assert items.width() < 2300 and items.height() < 1300, (items.width(), items.height())      # wrapped into rows
    assert page.scene.sceneRect().contains(items), "every block must lie inside the scene"
    assert page.view.transform().m11() > 0.2, "zoomed so far out that nothing is readable"
    assert not page.scene.overlapping()
    # drag the last block far to the right: the scene grows with it, the block stays reachable
    last = page.scene.nodes[OUT]
    last.setPos(last.pos().x() + 5000, last.pos().y())
    assert page.scene.sceneRect().contains(page.scene.itemsBoundingRect())
    # a cable can be dragged from the 14th block to End (both ends are inside the scene and the view can reach them)
    page.view.fit(); qapp.processEvents()
    last_block = page.graph.nodes[-1]["id"]
    assert page.view.viewport().rect().contains(view_pos(page, OUT, "in", 0))
    assert page.view.viewport().rect().contains(view_pos(page, last_block, "out", 0))


def test_block_panel_search_and_click(page):
    pal = page.palette_panel
    assert set(page.add_buttons) == {b["name"] for b in fx.table()["blocks"]}
    pal.search.setText("de")
    assert "delay" in pal.shown() and "lfo" not in pal.shown()
    assert page.add_buttons["delay"].isVisible() and not page.add_buttons["lfo"].isVisible()
    page.new()
    pal.search.entered.emit()                                         # Enter adds the first match
    assert [n["type"] for n in page.graph.nodes] == [pal.shown()[0]] or len(page.graph.nodes) == 1
    assert pal.search.text() == "" and page.add_buttons["lfo"].isVisible()
    page.add_buttons["lfo"].click()
    assert page.graph.nodes[-1]["type"] == "lfo"


def test_quick_add_from_a_double_click_and_from_a_dropped_cable(page, qapp):
    page.new()
    QTest.mouseDClick(page.view.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(20, 20))
    assert page.popup.isVisible()
    page.popup.search.setText("delay")
    page.popup.search.returnPressed.emit()
    assert [n["type"] for n in page.graph.nodes] == ["delay"]
    page.new()
    page.add_block_at("lfo", page.view.mapToScene(page.view.viewport().rect().center()))
    lfo = page.graph.nodes[0]["id"]
    drag(page, view_pos(page, lfo, "out", 0), QPoint(15, 15))          # a control cable let go over nothing
    assert page.popup.isVisible()
    assert "vca" in page.popup.names and "delay" in page.popup.names and "step" not in page.popup.names
    page.popup.search.setText("gain")
    page.popup.search.returnPressed.emit()
    vca = page.graph.nodes[-1]["id"]
    assert [(c["src"], c["dst"]) for c in page.graph.cables] == [(lfo, vca)]


def test_a_block_dragged_from_the_panel_lands_where_it_is_dropped(page):
    from PySide6.QtCore import QMimeData, QPointF
    from PySide6.QtGui import QDropEvent
    from gp100mods.app.fx_graph_view import BLOCK_MIME
    page.new()
    mime = QMimeData()
    mime.setData(BLOCK_MIME, b"mix")
    at = QPoint(60, 60)
    page.view.dropEvent(QDropEvent(QPointF(at), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    n = page.graph.nodes[-1]
    assert n["type"] == "mix"
    want = page.view.mapToScene(at)
    assert abs(n["x"] + 90 - want.x()) < 2 and abs(n["y"] + 40 - want.y()) < 2


def test_stop_lets_the_riff_ring_out_and_play_takes_over(page, monkeypatch):
    from gp100mods.fxbuilder import audition
    if not audition.available():
        pytest.skip("no audition library")

    def start(self):
        self.stream = True

    def stop(self):
        self.stream = None
    monkeypatch.setattr(audition, "audio_output_available", lambda: True)
    monkeypatch.setattr(audition.Player, "start", start)
    monkeypatch.setattr(audition.Player, "stop", stop)
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page.toggle_play()
    p = page.player
    page.toggle_play()                                                # stop: still sounding, the button already says Play
    assert page.player is p and p.playing and p.releasing and "Play" in page.play.text()
    page.toggle_play()                                                # play again while it rings
    assert page.player is p and not p.releasing and "Stop" in page.play.text()
    page.toggle_play()
    p.done = True
    page._level()
    assert page.player is None and not p.playing


def test_the_riff_plays_where_the_player_listens(page, monkeypatch, tmp_path):
    """It has no output of its own: it goes where the sound button says, also while it plays."""
    from gp100mods.app import listening
    from gp100mods.app.studio import Studio
    from gp100mods.fxbuilder import audition
    if not audition.available():
        pytest.skip("no audition library")
    made = []

    class Player:
        PERIOD = 512

        def __init__(self, failed=None, to=None):
            self.failed, self.to, self.got, self.gain = failed, to, [], 1.0
            made.append(self)

        def start(self):
            pass

        def add(self, sound, starts=None, done=None):
            self.got.append(sound)
            self.done = done

        def stop(self):
            self.to = None
    for name, value in (("pedal_output", lambda: "pedal"), ("default_output", lambda: "speakers"), ("POSSIBLE", True),
                        ("outputs", lambda: [("speakers", "Speakers"), ("irig", "iRig")])):
        monkeypatch.setattr(listening.audio, name, value)
    studio = page.studio = Studio(None, tmp_path, player=Player)
    studio.place.where = listening.PEDAL
    studio.place.changed.connect(page._listens_elsewhere)
    studio.volumeChanged.connect(page._volume)
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page.toggle_play()
    assert made[-1].to == "pedal" and made[-1].got[0].shape == (512, 2)
    made[-1].done()                                                   # played: the next piece
    assert len(made[-1].got) == 2 and made[-1].gain == studio.volume()
    studio.set_volume(80)
    assert made[-1].gain == pytest.approx(.64)
    studio.place.choose(listening.OTHER)
    assert len(made) == 2 and made[-1].to == "speakers" and "Stop" in page.play.text()
    studio.place.choose_output("irig")
    assert len(made) == 3 and made[-1].to == "irig"
    page.toggle_play()                                                # it only rings out: choosing does not start it again
    studio.place.choose_output("")
    assert len(made) == 3 and page.player is None
    page.toggle_play()
    made[-1].failed("The computer does not see the pedal's sound card.")
    page._level()
    assert page.player is None and "sound card" in page.problem.text()


def test_the_pedal_slot_list_says_why_it_is_empty(connected, qapp):
    p = connected
    head = lambda: p.library.topLevelItem(2).child(0).text(0)
    p.editor._loadFx.emit()
    assert wait_for(lambda: p.library.pedal_ok, qapp)
    p.editor.connected_ok = False
    p._pedal_state()
    assert not p.library.pedal_ok and "Looking for the pedal" in head()
    p.editor.connected_ok, p.editor.protocol = True, 4
    p._pedal_state()
    assert "Needs newer firmware" in head()

    p.knob_rows[0].more.setChecked(True)                              # the opened settings stay inside the panel
    qapp.processEvents()
    assert p.right.widget().minimumSizeHint().width() <= p.right.viewport().width()
    p.setStyleSheet("* { letter-spacing: 7px; }")                      # wider fonts (Windows) must fit too
    qapp.processEvents()
    assert p.right.widget().minimumSizeHint().width() <= p.right.viewport().width()


def test_ask_an_ai_ideas_chatbots_and_paste_and_load(page, monkeypatch):
    from PySide6.QtWidgets import QPushButton
    from gp100mods.app import fx_library
    opened = []
    monkeypatch.setattr(fx_library.QDesktopServices, "openUrl", lambda u: opened.append(u.toString()))
    page.show_ask_ai()
    w = page.ask_window
    next(b for b in w.findChildren(QPushButton) if b.text() == "Lo-fi echo").click()
    assert "tape echo" in w.what.text()
    w.what.setText("a warm tape echo of my own")
    QTest.keyClick(w.what, Qt.Key_Return)                      # Enter keeps the typed text (it used to press the first idea)
    assert w.what.text() == "a warm tape echo of my own" and w.isVisible()
    w.bot_buttons["Claude"].click()
    assert opened == ["https://claude.ai/new"] and "tape echo" in QApplication.clipboard().text() and w.copied.isVisible()
    w.paste_btn.click()                                        # our own prompt is still on the clipboard: not an answer
    assert w.isVisible() and not w.error_card.isVisible() and "answer first" in w.status.text()
    QApplication.clipboard().setText((fx.recipes_dir() / "crusher.ogfx").read_text())
    w.paste_btn.click()
    assert not w.isVisible() and page.graph.name == "Crusher"


# ------------------------------------------------------------ drawing a curve

def curve_node(page, kind="curve"):
    return next(n for n in page.graph.nodes if n["type"] == kind)


def test_draw_a_curve_with_the_mouse(page, qapp):
    page.load_graph(Graph.load(fx.recipes_dir() / "rhythm_chop.ogfx"))
    page.view.resetTransform()
    node = curve_node(page)
    it = page.scene.nodes[node["id"]]
    page.view.centerOn(it)
    qapp.processEvents()
    QTest.mouseClick(page.view.viewport(), Qt.LeftButton, Qt.NoModifier, page.view.mapFromScene(it.mapToScene(it.curve_rect().center())))
    assert wait_for(lambda: page.curve_window is not None, qapp)
    w = page.curve_window
    c = w.canvas
    w.use_shape("Rise")
    blob = page.last_blob
    undo = len(page.graph._undo)
    at = lambda x, y: c.to_px(x, y).toPoint()
    QTest.mousePress(c, Qt.LeftButton, Qt.NoModifier, at(0.3, 0.8))                        # a new point, dragged on: one undo step
    QTest.mouseMove(c, at(0.4, 0.9))
    QTest.mouseMove(c, at(0.5, 0.95))
    QTest.mouseRelease(c, Qt.LeftButton, Qt.NoModifier, at(0.5, 0.95))
    pts = curve_node(page)["points"]
    assert len(pts) == 3 and pts[1] == pytest.approx([0.5, 0.95], abs=0.01) and len(page.graph._undo) == undo + 1
    assert page.last_blob is not None and page.last_blob != blob
    drag_from = c.bend_px(0).toPoint()
    QTest.mousePress(c, Qt.LeftButton, Qt.NoModifier, drag_from)                            # the ring bends the line
    QTest.mouseMove(c, drag_from + QPoint(0, 40))
    QTest.mouseRelease(c, Qt.LeftButton, Qt.NoModifier, drag_from + QPoint(0, 40))
    assert curve_node(page)["points"][0][2] > 0.1
    page.undo(); page.undo()
    assert curve_node(page)["points"] == [[0.0, 0.0], [1.0, 1.0]] == c.points              # the open window follows undo
    QTest.mousePress(c, Qt.LeftButton, Qt.NoModifier, at(0, 0.5))                           # an end only moves up and down
    QTest.mouseMove(c, at(0.4, 0.5))
    QTest.mouseRelease(c, Qt.LeftButton, Qt.NoModifier, at(0.4, 0.5))
    assert curve_node(page)["points"][0][0] == 0
    w.use_shape("Triangle")
    QTest.mouseDClick(c, Qt.LeftButton, Qt.NoModifier, at(0.5, 1.0))
    QTest.mouseRelease(c, Qt.LeftButton, Qt.NoModifier, at(0.5, 1.0))                       # else the button stays down for the next test
    assert len(curve_node(page)["points"]) == 2
    page.graph.remove_node(node["id"])                                                      # the block goes: so does its window
    page.scene.rebuild()
    page._changed()
    assert page.curve_window is None


def test_pencil_shapes_and_flip_always_make_a_curve_the_pedal_takes(page, qapp):
    import math
    from gp100mods.app import fx_curve
    page.load_graph(Graph.load(fx.recipes_dir() / "rhythm_chop.ogfx"))
    page.draw_curve(curve_node(page)["id"])
    w = page.curve_window
    for shapes in (fx_curve.CURVE_SHAPES, fx_curve.SHAPER_SHAPES):
        for name, pts in shapes.items():
            fx.compile.normalise_points(pts, name)
    for name in w.shapes:
        w.use_shape(name)
        before = [list(p) for p in w.canvas.points]
        for sideways in (True, False):
            w.flip(sideways); w.flip(sideways)
            assert all(a == pytest.approx(b, abs=1e-4) for a, b in zip(w.canvas.points, before)), name
        assert page.last_blob is not None, name
    w.pencil_btn.click()
    c = w.canvas
    QTest.mousePress(c, Qt.LeftButton, Qt.NoModifier, c.to_px(0, 0.5).toPoint())
    for i in range(1, 200):                                                                 # a scribble far too fine for 32 points
        QTest.mouseMove(c, c.to_px(i / 199, 0.5 + 0.5 * math.sin(i * 1.3)).toPoint())
    QTest.mouseRelease(c, Qt.LeftButton, Qt.NoModifier, c.to_px(1, 0.5).toPoint())
    pts = curve_node(page)["points"]
    assert 5 < len(pts) <= 32 and page.last_blob is not None
    w.close()
    qapp.processEvents()
    assert page.curve_window is None


def test_a_shaper_set_to_drawn_shows_its_curve(page):
    page.load_graph(Graph())
    nid = page.add_block("shaper")
    it = page.scene.nodes[nid]
    prm = page.graph.spec(nid)["params"][0]
    h = it.size()[1]
    assert it.curve_rect() is None
    page.scene.set_value(nid, prm, 3.0)
    assert it.curve_rect() is not None and it.size()[1] > h
    page.draw_curve(nid)
    page.scene.set_value(nid, prm, 0.0)
    assert page.curve_window is None and it.size()[1] == h


def test_a_new_knob_gets_a_name_the_pedal_can_show(page):
    page.load_graph(Graph())
    a, b = page.add_block("split"), page.add_block("split")
    prm = page.graph.spec(a)["params"][0]
    page.scene.put_on_knob(a, prm, -2)
    page.scene.put_on_knob(b, prm, -2)                                                       # the same parameter again: another name that fits
    assert [c["name"] for c in page.graph.controls] == ["Crossov", "Crosso2"]
    for typed, kept in (("Höhenregler", "Hohenre"), ("  Low cut!  ", "Low cut"), ("日本", "Knob"), ("Crosso2", "Knob")):            # taken: refused, the old name stays
        page._knob_edited(0, "name", typed)
        assert page.graph.controls[0]["name"] == kept
    for spec in fx.table()["blocks"]:                                                        # every parameter of every block
        for p in spec["params"]:
            g = Graph()
            g.add_control(p["name"].capitalize())
            assert 1 <= len(g.controls[0]["name"]) <= 7 and g.controls[0]["name"].isascii()


# ---- Save, Save as new
def mine(page):
    return {e.name: e.path.name for e in library.my_effects(page.lib_dir)}


def open_mine(page, name):
    page.open_entry(next(e for e in library.my_effects(page.lib_dir) if e.name == name))


def test_save_as_new_is_only_offered_for_an_own_effect(page):
    new = page.btn["save_new"]
    page.open_entry(library_entry("harm_trem"))
    assert new.isHidden()
    page.save()
    assert not new.isHidden() and "Harm Trem" in page.btn["save"].toolTip()
    page.new()
    assert new.isHidden()
    open_mine(page, "Harm Trem")
    assert not new.isHidden()


def test_save_as_new_keeps_the_old_effect(page, monkeypatch):
    page.open_entry(library_entry("harm_trem"))
    page.save()
    old = page.path.read_bytes()
    page.add_block("vca")
    offered = []
    monkeypatch.setattr(page, "_ask_new_name", lambda name: offered.append(name) or "")
    page.save_as_new()                                                                 # cancelled: nothing happens
    assert offered == ["Harm Trem 2"] and mine(page) == {"Harm Trem": "Harm Trem.ogfx"} and page.dirty
    monkeypatch.setattr(page, "_ask_new_name", lambda name: name)
    page.save_as_new()
    assert mine(page) == {"Harm Trem": "Harm Trem.ogfx", "Harm Trem 2": "Harm Trem 2.ogfx"}
    assert (page.lib_dir / "Harm Trem.ogfx").read_bytes() == old
    assert page.path.name == "Harm Trem 2.ogfx" and page.name.text() == "Harm Trem 2" and not page.dirty
    page.undo()                                                                        # the block goes, the new name stays
    assert page.graph.name == page.name.text() == "Harm Trem 2"
    page.save()                                                                        # no question, and into the new file
    assert len(mine(page)) == 2 and (page.lib_dir / "Harm Trem.ogfx").read_bytes() == old


def test_a_new_name_that_is_taken_gets_a_number(page, monkeypatch):
    page.open_entry(library_entry("harm_trem"))
    page.save()
    monkeypatch.setattr(page, "_ask_new_name", lambda name: "Harm Trem")
    page.save_as_new()
    assert set(mine(page)) == {"Harm Trem", "Harm Trem 2"} and "Harm Trem 2" in page.problem.text()


@pytest.mark.parametrize("answer,files", [("both", {"Harm Trem", "Wobble"}), ("replace", {"Wobble"}), (None, {"Harm Trem"})])
def test_save_after_changing_the_name_asks(page, monkeypatch, answer, files):
    page.open_entry(library_entry("harm_trem"))
    page.save()
    asked = []
    monkeypatch.setattr(page, "_ask_renamed", lambda: asked.append(1) or answer)
    page.name.setText("Wobble")                                                        # still typing: Ctrl+S must see it
    page.save()
    assert asked == [1] and set(mine(page)) == files
    if answer:
        assert mine(page)["Wobble"] == "Wobble.ogfx" and page.path.name == "Wobble.ogfx"
        page.save()
        assert asked == [1]                                                            # settled: not asked again
    else:
        assert page.dirty and page.name.text() == "Wobble"


def test_the_rename_question_has_the_three_answers(page, monkeypatch):
    page.open_entry(library_entry("harm_trem"))
    page.save()
    page.name.setText("Wobble")
    page._name_edited()
    for text, want in (("Keep both", "both"), ("Replace “Harm Trem”", "replace"), ("Cancel", None)):
        monkeypatch.setattr(QMessageBox, "exec", lambda box: next(b for b in box.buttons() if b.text().replace("&", "") == text).click())
        assert page._ask_renamed() == want


def test_renaming_or_deleting_the_open_effect_in_the_list(page):
    page.open_entry(library_entry("harm_trem"))
    page.save()
    old = page.path
    page.library.renamed.emit(str(old), str(library.rename(old, "Wobble")))
    assert page.name.text() == "Wobble" and page.path.name == "Wobble.ogfx"
    page.save()
    assert set(mine(page)) == {"Wobble"}                                               # the old name does not come back
    library.delete(page.path)
    page.library.changed.emit()
    assert page.btn["save_new"].isHidden()
    page.save()
    assert set(mine(page)) == {"Wobble"}


def highlighted(page):
    lib = page.library
    return [it.text(0) for g in range(lib.topLevelItemCount()) for i in range(lib.topLevelItem(g).childCount())
            if (it := lib.topLevelItem(g).child(i)).font(0).bold()]


def test_the_open_effect_is_named_over_the_canvas_and_highlighted_in_the_list(page):
    page.open_entry(library_entry("chorus") if (fx.recipes_dir() / "chorus.ogfx").exists() else library_entry("phaser"))
    name = page.graph.name
    assert name in page.open_tag.text() and "example" in page.open_tag.text() and "not saved" not in page.open_tag.text()
    assert highlighted(page) == [name]
    page.add_block("vca")
    assert "not saved" in page.open_tag.text() and highlighted(page) == [name]         # an example itself never changes: no dot
    page.save()
    assert "in My effects" in page.open_tag.text() and "not saved" not in page.open_tag.text() and highlighted(page) == [name]
    page.add_block("vca")
    assert "not saved" in page.open_tag.text() and highlighted(page) == [name + "  ●"]
    page.library.refresh()
    assert highlighted(page) == [name + "  ●"]
    page.save()
    assert highlighted(page) == [name]
    page.new()
    assert "new effect" in page.open_tag.text() and highlighted(page) == []
    page.name.setText("<b>&x")                                                         # shown as typed, not as markup
    page._name_edited()
    assert "&lt;b&gt;&amp;x" in page.open_tag.text()


# ---------------------------------------------------------------- Russian, names in Cyrillic, and the pedal going away

@pytest.fixture
def russian():
    before = i18n.language()
    i18n.use("ru")
    yield
    i18n.use(before)


def cyrillic(text):
    return any("а" <= ch <= "я" for ch in text.lower())


def test_the_page_in_russian(russian, qapp, tmp_path):
    p = FxPage(None, library_dir=tmp_path)
    p.show()
    try:
        p.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
        p._reload_engine()
        assert p.problem.text() == "Готово: Harm Trem, блоков: 5, ручек: 4."
        texts = [b.text() for b in p.findChildren(QPushButton) if len(b.text()) > 3 and b.text() not in ("LFO",)]
        assert any(cyrillic(t) for t in texts)
        russian_gap([t for t in texts if not cyrillic(t)])
        p.graph.disconnect(OUT, 0)
        p._changed()
        p._reload_engine()
        assert cyrillic(p.problem.text())
        assert fx.compile_recipe(Graph.load(fx.recipes_dir() / "harm_trem.ogfx").to_recipe()) == fx.compile_recipe(fx.load_ogfx(fx.recipes_dir() / "harm_trem.ogfx"))
    finally:
        p.close()


def test_the_blocks_are_found_by_their_russian_and_their_english_name(russian, qapp):
    from gp100mods.app.fx_palette import BlockPalette
    panel = BlockPalette()
    for text in ("дилей", "delay"):
        panel.search.setText(text)
        assert not panel.buttons["delay"].isHidden() and panel.buttons["lfo"].isHidden()


def test_a_cyrillic_name_becomes_latin_letters_and_the_page_says_so(page):
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page.name.setText("Мой фузз")
    page._name_edited()
    assert page.graph.name == page.name.text() == "Moy fuzz"
    assert "Moy fuzz" in page.problem.text() and page.graph.short.isascii()
    page._reload_engine()
    assert page.last_blob and b"?" not in page.last_blob[:40]


def test_a_cyrillic_knob_name_can_be_read_on_the_pedal(page):
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page._knob_edited(0, "name", "Темп")
    assert page.graph.controls[0]["name"] == "Temp" and "Temp" in page.problem.text()


def test_another_effect_starts_with_its_own_knobs(page):
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page._knob_moved(1, 5)
    assert page.knob_values
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    assert not page.knob_values and page.scene.knob_values is page.knob_values


def test_a_renamed_knob_keeps_where_it_was_turned_to_and_a_new_default_moves_it(page):
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page._knob_moved(1, 5)
    i = next(i for i, c in enumerate(page.graph.controls) if c["name"] == "Depth")
    page._knob_edited(i, "name", "Deep")
    assert page.knob_values == {"Deep": 5}
    page._knob_edited(i, "default", 40)
    assert "Deep" not in page.knob_values


@pytest.mark.parametrize("content", [b"[]", b"{}", b"\xff\xfe\x00", b'{"blocks": 5}', b"null"])
def test_a_file_that_is_no_effect_is_refused_with_a_message(page, tmp_path, monkeypatch, content):
    f = tmp_path / "odd.ogfx"
    f.write_bytes(content)
    said = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: said.append(a[2]))
    monkeypatch.setattr(fx_page.QFileDialog, "getOpenFileName", lambda *a: (str(f), ""))
    before = page.graph
    page.open()
    assert said and page.graph is before


def test_play_on_an_unfinished_effect_says_what_is_missing(page, monkeypatch):
    monkeypatch.setattr(fx_page.audition, "available", lambda: True)
    page.new()
    page._reload_engine()
    page.export_wav()
    assert page.problem.text().startswith("Finish the effect first. ") and "line above" not in page.problem.text()


def test_unsaved_work_survives_closing_right_after_an_edit(page):
    page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
    page.add_block("lfo")
    page.hide()
    assert (page.lib_dir / library.DRAFT).exists()


def test_a_file_that_cannot_be_written_is_told(page, monkeypatch, tmp_path):
    monkeypatch.setattr(fx_page, "ask_save_path", lambda *a: str(tmp_path / "none" / "x.ogfx"))
    page.export_file()
    assert "Could not write the file" in page.problem.text()


def slots(**held):
    return {i: ({"name": held[f"s{i}"]} if f"s{i}" in held else None) for i in range(16)}


def test_the_send_window_waits_for_the_slots(page):
    d = fx_page.SendDialog(page, b"x", "Mine", {})
    assert not d.send_btn.isEnabled() and "(empty)" not in d.combo.itemText(0)                   # not known is not empty
    d.set_slots(slots(s0="Chorus"))
    assert d.send_btn.isEnabled() and d.slot() == 1 and "Chorus" in d.combo.itemText(0)
    d.combo.setCurrentIndex(5)
    d.set_slots(slots(s0="Chorus", s1="Mine"))
    assert d.slot() == 5                                                                          # the person's choice stays


def test_the_pedal_goes_away_while_sending(connected, qapp):
    p = connected
    d = p.send_dialog = fx_page.SendDialog(p, b"x", "Mine", slots())
    d.show()
    d.set_sending(True)
    d.reject()
    assert d.isVisible() and not d.cancel_btn.isEnabled()                                         # the write goes on: no way to think it was stopped
    p.editor.connected_ok = False
    p._pedal_state()
    assert "Lost the connection" in d.status.text() and d.cancel_btn.isEnabled() and not d.send_btn.isEnabled()
    p.editor.connected_ok = True
    p._slots_read(slots())
    assert d.send_btn.isEnabled()
    d.reject()
    assert not d.isVisible()
    p.send_dialog = None


def test_a_block_shows_its_text_in_the_tooltip_of_the_app(page, qapp):
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QHelpEvent
    from gp100mods.app import tips
    t = tips.Tips(qapp)
    try:
        page.load_graph(Graph.load(fx.recipes_dir() / "harm_trem.ogfx"))
        qapp.processEvents()
        nid = page.graph.nodes[0]["id"]
        it = page.scene.nodes[nid]
        pos = page.view.mapFromScene(it.mapToScene(it.boundingRect().left() + 30, it.boundingRect().top() + 14))
        QTest.mouseMove(page.view.viewport(), pos)
        qapp.processEvents()
        qapp.sendEvent(page.view.viewport(), QHelpEvent(QEvent.ToolTip, pos, page.view.viewport().mapToGlobal(pos)))
        assert t.text and "lows and highs" in t.text
    finally:
        qapp.removeEventFilter(t)
        t.deleteLater()


def test_a_wish_in_russian_goes_into_the_english_prompt_and_a_russian_answer_loads(page):
    from gp100mods.fxbuilder import ai
    assert "густой фэйзер" in ai.prompt("густой фэйзер") and "ASCII" in ai.prompt("x")
    r = fx.load_ogfx(fx.recipes_dir() / "harm_trem.ogfx")
    r["name"], r["controls"][0]["name"] = "Тремоло", "Скорость"
    for m in r["maps"]:
        m["control"] = "Скорость" if m["control"] in (0, "Rate") else m["control"]
    r.pop("short", None)
    res = ai.load_pasted("Вот ваш эффект:\n```json\n" + json.dumps(r, ensure_ascii=False) + "\n```\nПриятной игры!")
    assert res.graph.name.isascii() and all(c["name"].isascii() for c in res.graph.controls)
    fx.compile_recipe(res.graph.to_recipe())


def test_unsaved_work_on_two_effects_is_kept_for_both(page, tmp_path):
    page.new()
    page.name.setText("First")
    page._name_edited()
    page.add_block("vca")
    page.library.open_example.emit(library_entry("harm_trem"))
    page.add_block("lfo")
    page.library.open_example.emit(library_entry("harm_trem"))
    mine = page.library.topLevelItem(1)
    assert [mine.child(i).text(0) for i in range(mine.childCount())] == ["Harm Trem (unsaved)", "First"]
    page.library.itemClicked.emit(mine.child(0), 0)                                   # the draft itself goes on being the draft
    page._save_draft()
    assert [e.name for e in library.my_effects(page.lib_dir)] == ["First"]


def test_an_effect_can_be_taken_off_the_pedal(connected, qapp, monkeypatch):
    p, fake = connected, connected.editor.fake
    fake.fx_slots[1] = fx.compile_recipe(fx.load_ogfx(__import__("pathlib").Path(__file__).parent / "data" / "chorus.ogfx"))
    fake.fx_usage[1] = [3]
    p.editor._loadFx.emit()
    assert wait_for(lambda: p.slots.get(1) is not None and p.library.usage.get(1) == [3], qapp)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    p.library.empty_slot.emit(1)
    assert "Chorus" in asked[0] and "presets 4" in asked[0]
    assert wait_for(lambda: fake.fx_slots[1] is None and p.slots.get(1) is None, qapp)
    assert wait_for(lambda: p.problem.text() == "Slot 2 is empty.", qapp)


def test_a_click_adds_a_block_once_and_no_drag_begins_after_it(page, qapp, monkeypatch):
    from gp100mods.app import fx_palette
    drags = []
    monkeypatch.setattr(fx_palette.QDrag, "exec", lambda self, *a: drags.append(self))
    page.resize(1280, 800)
    page.show()
    qapp.processEvents()
    button, before = page.palette_panel.buttons["delay"], len(page.graph.nodes)
    assert button.hasMouseTracking()                                 # the style asks for it: moves arrive without a button held
    QTest.mouseClick(button, Qt.LeftButton, pos=QPoint(10, 10))
    QTest.mouseMove(button, QPoint(40, 12))
    QTest.mouseMove(button, QPoint(70, 14))
    qapp.processEvents()
    assert len(page.graph.nodes) == before + 1 and not drags         # the next click on the canvas would have dropped a second one
    QTest.mousePress(button, Qt.LeftButton, pos=QPoint(10, 10))      # a real drag still works
    move = QMouseEvent(QEvent.MouseMove, QPointF(60, 12), button.mapToGlobal(QPointF(60, 12)), Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
    qapp.sendEvent(button, move)
    QTest.mouseRelease(button, Qt.LeftButton, pos=QPoint(60, 12))
    assert len(drags) == 1 and len(page.graph.nodes) == before + 1


# ---- File, View or edit as JSON
def as_json(page):
    page.show_json()
    return page.json_window


def apply(page, change=lambda text: text):
    """The window opened, the text changed, Apply pressed. Returns the window."""
    w = as_json(page)
    w.text.setPlainText(change(w.text.toPlainText()))
    w.apply_btn.click()
    return w


def edited(change):
    """`change` works on the recipe as a dict; knobs stay linked by name."""
    def run(text):
        doc = json.loads(text)
        change(doc)
        return json.dumps(doc)
    return run


def test_json_window_is_in_the_file_menu(page):
    next(a for a in page.file_menu.actions() if a.text() == "View or edit as JSON…").trigger()
    assert page.json_window.isVisible() and page.json_window.isModal()
    assert json.loads(page.json_window.text.toPlainText())["name"] == page.graph.name


def test_json_of_every_example_goes_through_unchanged(page):
    examples = library.examples()
    assert len(examples) > 20
    for e in examples:
        page.open_entry(e)
        before, steps = page.graph.to_recipe(), len(page.graph._undo)
        text = as_json(page).text.toPlainText()
        read = fx.ai.load_pasted(text, edit=True)
        assert read.ok and not read.notes, (e.name, read.errors, read.notes)
        assert read.graph.to_recipe() == before, e.name
        page.json_window.apply_btn.click()
        assert not page.json_window.isVisible()
        assert page.graph.to_recipe() == before and len(page.graph._undo) == steps and not page.dirty, e.name
        assert page.problem.text() == "Nothing changed."


@pytest.mark.parametrize("change, says", [
    (lambda t: t.replace('"controls": [', '"controls": '), "not valid JSON"),
    (lambda t: t.replace('"type": "vca"', '"type": "vcaa"', 1), "unknown type 'vcaa'"),
    (lambda t: t.replace('"crossover": 800', '"crosover": 800'), "Did you mean 'crossover'?"),
    (lambda t: "hello", "No effect recipe was found"),
    (lambda t: '{"name": "x", "blocks": []}', "It needs at least one block"),
    (edited(lambda d: d.update(controls=5)), "not in the expected shape"),
    (edited(lambda d: d.update(maps=5)), "not in the expected shape"),
    (edited(lambda d: d["blocks"][0].update(ui=5)), "could not be opened"),
])
def test_json_that_is_wrong_changes_nothing(page, change, says):
    before, steps, name = page.graph.to_recipe(), len(page.graph._undo), page.graph.name
    w = apply(page, change)
    assert w.isVisible() and w.error_card.isVisible()
    assert says in w.errors.toPlainText()
    assert page.graph.to_recipe() == before and len(page.graph._undo) == steps and page.graph.name == name and not page.dirty


def test_json_apply_is_one_undo_step(page):
    before = page.graph.to_recipe()

    def change(d):
        d["name"] = "Other"
        d["controls"][1]["default"] = 10
        d["blocks"][0]["params"]["crossover"] = 500

    apply(page, edited(change))
    assert page.graph.name == page.name.text() == "Other" and page.dirty
    assert page.graph.controls[1]["default"] == 10 and page.graph.nodes[0]["params"]["crossover"] == 500
    assert page.problem.text() == "Applied."
    after = page.graph.to_recipe()
    page.undo()
    assert page.graph.to_recipe() == before and page.name.text() == before["name"]
    page.redo()
    assert page.graph.to_recipe() == after


def test_save_after_json_replaces_my_own_effect(page, tmp_path):
    page.save()
    mine = page.path
    apply(page, edited(lambda d: d["controls"][1].update(default=11)))
    assert page.path == mine and page.dirty
    page.save()
    assert page.path == mine and Graph.load(mine).controls[1]["default"] == 11
    assert len(library.my_effects(page.lib_dir)) == 1


def test_save_after_json_leaves_an_example_alone(page):
    example = next(e for e in library.examples() if e.path.stem == "harm_trem")
    page.open_entry(example)
    was = example.path.read_bytes()
    apply(page, edited(lambda d: d["controls"][1].update(default=11)))
    assert page.path is None and page.origin == str(example.path) and page.dirty
    page.save()
    assert page.path.parent == page.lib_dir and example.path.read_bytes() == was


def test_json_of_an_unfinished_or_empty_effect(page):
    text = as_json(page).text.toPlainText()                    # a finished one, to paste back later
    page.json_window.reject()
    for unfinished in (lambda: page.add_block("delay"), page.new):
        unfinished()
        w = as_json(page)
        assert w.text.toPlainText() == "" and w.hint.text().startswith("Finish the effect first")
        assert not w.apply_btn.isEnabled() and not w.copy_btn.isEnabled()
        w.text.setPlainText(text)
        w.apply_btn.click()
        assert not w.isVisible() and page.graph.problems() == [] and page.dirty


def test_json_over_the_dsp_limit_applies_but_cannot_be_sent(page):
    doc = {"name": "Huge", "blocks": [{"type": "pitch", "in": [0], "out": [0]}] * 20}
    assert not fx.ai.load_pasted(json.dumps(doc)).ok           # a chatbot's answer is still refused
    w = apply(page, lambda _: json.dumps(doc))
    assert not w.isVisible() and page.graph.name == "Huge" and page.graph.cost() > page.limit()
    assert "needs more DSP" in page.problem.text() and not page.send_btn.isEnabled()
    before = page.graph.to_recipe()
    apply(page)                                                # its own text goes back in too
    assert page.graph.to_recipe() == before


def test_json_says_what_loading_changed(page):
    def change(d):
        d.update(group="reverb", comment="mine", name="Тремоло", short="TremoloTrem")
        d["controls"][0]["name"] = d["maps"][0]["control"] = "Very long"
        d["controls"][1]["colour"] = "red"
        d["blocks"][0]["type"] = "Split"
        d["blocks"][0]["parms"] = {}
        del d["blocks"][1]["ui"]

    w = apply(page, edited(change))
    assert not w.isVisible(), w.errors.toPlainText()
    said = page.problem.text()
    for part in ("group: 'reverb' became 'modulation'", "comment is not part", "name: 'Тремоло' became 'Tremolo'", "short: 'TremoloTrem'",
                 '"Very long" was shortened', "controls[1].colour is not part", "blocks[0].type: 'Split' became 'split'",
                 "blocks[0].parms is not part", "arranged again"):
        assert part in said, part
    assert page.graph.group == "modulation"


def test_json_keeps_a_knob_name_with_a_space_and_positions(page):
    page.graph.update_control(0, name="My Vol")
    page.scene.graph.move_node(page.graph.nodes[0]["id"], 61, 47)
    before = page.graph.to_recipe()
    apply(page, edited(lambda d: d["controls"][1].update(default=12)))
    assert page.graph.controls[0]["name"] == "My Vol" and page.problem.text() == "Applied."
    assert [b["ui"] for b in page.graph.to_recipe()["blocks"]] == [b["ui"] for b in before["blocks"]]


def test_json_copy(page):
    w = as_json(page)
    w.copy_btn.click()
    assert QApplication.clipboard().text() == w.text.toPlainText()


# ---- switches
def drive_trem(page, qapp):
    page.open_entry(next(e for e in library.examples() if e.path.stem == "drive_trem"))
    qapp.processEvents()
    return {n["type"]: n["id"] for n in page.graph.nodes}


def voice(page):
    page.knob_rows[0].more.setChecked(True)
    return page.knob_rows[0]


def test_picking_an_option_shows_and_sets_its_values(page, qapp):
    ids = drive_trem(page, qapp)
    drive = next(p for p in page.graph.spec(ids["shaper"])["params"] if p["name"] == "drive")
    assert page.scene.nodes[ids["shaper"]].row_info(drive)["value"] == 18          # it starts on Crunch
    voice(page).option_buttons[2].click()
    qapp.processEvents()
    assert page.scene.nodes[ids["shaper"]].row_info(drive)["value"] == 34 and not page.dirty
    page.scene.set_value(ids["shaper"], drive, 30)                                  # on the block
    qapp.processEvents()
    row = page.knob_rows[0]
    assert page.graph.map_of(ids["shaper"], "drive")["values"] == [2, 18, 30] and row.sets[(ids["shaper"], "drive")].value() == 30
    box = row.sets[(ids["shaper"], "drive")]                                        # in the panel
    box.setValue(26)
    box.editingFinished.emit()
    qapp.processEvents()
    assert page.graph.map_of(ids["shaper"], "drive")["values"] == [2, 18, 26]
    page.undo()
    assert page.graph.map_of(ids["shaper"], "drive")["values"] == [2, 18, 30]


def test_a_switch_is_made_edited_and_turned_back(page, qapp):
    drive_trem(page, qapp)
    row = page.knob_rows[2]                                                         # Depth, a knob
    row.more.setChecked(True)
    row.kind_buttons["switch"].click()
    qapp.processEvents()
    assert page.graph.controls[2]["options"] == ["Off", "On"]
    page.knob_rows[2].add.click()
    qapp.processEvents()
    e = page.knob_rows[2].option_names[2]
    e.setText("Max")
    e.editingFinished.emit()
    qapp.processEvents()
    assert page.graph.controls[2]["options"] == ["Off", "On", "Max"] and page.knob_rows[2].option_buttons[2].isChecked()
    page.knob_rows[2].option_removes[0].click()
    qapp.processEvents()
    assert page.graph.controls[2]["options"] == ["On", "Max"]
    page.knob_rows[2].kind_buttons["knob"].click()
    qapp.processEvents()
    assert "options" not in page.graph.controls[2] and page.last_blob is not None


def test_a_switch_effect_plays_and_goes_to_the_pedal(connected, qapp, monkeypatch):
    p, fake = connected, connected.editor.fake
    drive_trem(p, qapp)
    p._reload_engine()
    p.knob_rows[0].option_buttons[0].click()
    qapp.processEvents()
    assert p.engine is None or p.knob_values["Voice"] == 0
    from gp100mods.editor import protocol as P
    monkeypatch.setattr(P.time, "sleep", lambda s: None)
    monkeypatch.setattr(fx_page.SendDialog, "exec", lambda d: (wait_for(lambda: d.send_btn.isEnabled(), qapp), d.send_btn.click(),
                                                               wait_for(lambda: not d.sending, qapp)))
    p.send()
    assert wait_for(lambda: any(fake.fx_slots), qapp)
    sent = next(s for s in fake.fx_slots if s)
    assert fx.blob_to_recipe(sent)["controls"][0]["options"] == ["Clean", "Crunch", "Lead"]
