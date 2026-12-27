"""The list of presets on the OpenGP100 page, and the space they share with the boot animation in the update file."""
import pytest
from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest

from gp100mods import presets as P
from gp100mods import update_file as U
from gp100mods.app.pages import MediaCard
from gp100mods.app.preset_list import MOST_ROWS
from gp100mods.bootanim import format as F
from test_gui import default_ready, dialogs, qapp, save_to, warnings, window                # noqa: F401 (fixtures)
from test_presets import make_prst


@pytest.fixture
def og(window, tmp_path):                                                                    # noqa: F811
    assert default_ready(window)
    window.set_valeton(str(window.official_path))
    window.resize(1200, 900)
    window.show()
    assert window.og.add_preset_files([str(make_prst(tmp_path / "bank.prst", 5))]) == ""
    return window.og


def names(og) -> list:
    """The names in the list, checked against the presets behind it."""
    shown = [og.preset_list.item(i).text() for i in range(og.preset_list.count())]
    assert shown == [f"P{i:02d}   {p.name}" for i, p in enumerate(og.presets, 1)]
    return [int(p.name.removeprefix("Test")) for p in og.presets]


def select(og, *rows):
    og.preset_list.clearSelection()
    for row in rows:
        og.preset_list.item(row).setSelected(True)


def drop(og, row, low=False):
    """What Qt sends when the mouse lets the selected rows go over `row`, on its lower or upper half."""
    box = og.preset_list.visualItemRect(og.preset_list.item(row))
    spot = QPointF(box.center().x(), box.bottom() - 2 if low else box.top() + 2)
    nothing = QMimeData()                                                        # the event does not keep it
    event = QDropEvent(spot, Qt.MoveAction, nothing, Qt.LeftButton, Qt.NoModifier, QEvent.Drop)
    og.preset_list.dropEvent(event)
    assert event.isAccepted() and event.dropAction() == Qt.IgnoreAction         # Move: Qt would remove the selected rows afterwards


def test_drop_moves_the_selected_presets(og):
    assert names(og) == [0, 1, 2, 3, 4] and "5 of 99 slots used" in og.presets_info.text()
    select(og, 0)
    drop(og, 2, low=True)
    assert names(og) == [1, 2, 0, 3, 4] and og.preset_list.rows() == [2]         # still selected where it is now
    select(og, 1, 4)
    drop(og, 0)
    assert names(og) == [2, 4, 1, 0, 3] and og.preset_list.rows() == [0, 1]
    drop(og, 1)                                                                  # onto themselves: nothing changes
    assert names(og) == [2, 4, 1, 0, 3]


def test_keys_move_and_remove(og):
    box = og.preset_list
    select(og, 1)
    QTest.keyClick(box, Qt.Key_Up, Qt.AltModifier)
    assert names(og) == [1, 0, 2, 3, 4]
    QTest.keyClick(box, Qt.Key_Up, Qt.AltModifier)                               # at the top already
    assert names(og) == [1, 0, 2, 3, 4]
    for _ in range(9):
        QTest.keyClick(box, Qt.Key_Down, Qt.AltModifier)
    assert names(og) == [0, 2, 3, 4, 1] and box.rows() == [4]
    QTest.keyClick(box, Qt.Key_Delete)
    assert names(og) == [0, 2, 3, 4] and box.rows() == [3] and "4 of 99" in og.presets_info.text()
    select(og, 0, 2)
    og.remove_presets_btn.click()
    assert names(og) == [2, 4]
    QTest.keyClick(box, Qt.Key_Delete)
    QTest.keyClick(box, Qt.Key_Delete)
    assert og.presets == [] and box.isHidden() and og.presets_info.text() == "No presets added."
    assert not og.remove_presets_btn.isEnabled() and not og.clear_presets_btn.isEnabled()


def test_the_list_is_as_high_as_it_has_to_be(og, tmp_path):
    row = og.preset_list.sizeHintForRow(0)
    assert og.preset_list.height() < 6 * row and not og.preset_list.verticalScrollBar().maximum()
    og.add_preset_files([str(make_prst(tmp_path / "more.prst", 30))])
    assert og.preset_list.count() == 35 and og.preset_list.height() < (MOST_ROWS + 1) * row
    og.clear_presets()
    assert og.preset_list.isHidden()


def test_the_file_has_the_order_of_the_list(og, tmp_path, monkeypatch):
    select(og, 4)
    drop(og, 0)
    select(og, 2)
    QTest.keyClick(og.preset_list, Qt.Key_Delete)
    assert names(og) == [4, 0, 2, 3]
    out = tmp_path / "o.bin"
    save_to(monkeypatch, out)
    og.generate_file()
    sec0 = U.section0_of(out.read_bytes())
    block = sec0[U.AREA_REL + U._round_up(og.media.animation_bytes):]
    assert P.parse_block(block) == [p.record for p in og.presets]
    assert [r[2:7] for r in P.parse_block(block)] == [b"Test4", b"Test0", b"Test2", b"Test3"]


# ---- the space
def animation_of(size) -> F.Animation:
    """An animation that takes exactly `size` bytes in the file: frames that are stored as they are, and one that is run-length encoded."""
    pixels = F.WIDTH * F.HEIGHT
    stripes = bytes(i % 2 for i in range(pixels))
    rest = size - F.HEADER_BYTES - 2 * 2 - 8
    count = (rest - 400) // (pixels + 8)
    wanted = rest - count * (pixels + 8)
    last = next(f for m in range(max(0, wanted // 2 - 90), wanted // 2 + 1) for end in (b"\0", b"\1")
                if len(F.rle_encode(f := stripes[:m] + bytes(pixels - m - 1) + end)) == wanted)
    anim = F.Animation([0, 0xFFFF], [(stripes, 20)] * count + [(last, 20)])
    assert len(F.build_area(anim)) == size
    return anim


def parts_of(data):
    from gp100mods import frmw, valeton
    return valeton.Parts(data[:frmw.HEADER_SIZE], tuple(data[s["file_offset"]:s["file_end"]] for s in frmw.parse(data)["sections"][1:4]))


def test_area_needed_is_what_compose_takes(update_file, tmp_path):
    record = P.load_prst(make_prst(tmp_path / "a.prst"))[0].record
    data = update_file.read_bytes()
    sec0, parts = U.section0_of(data), parts_of(data)
    page = 4096
    most = F.AREA_BYTES - (P.HEADER_BYTES + 99 * P.RECORD_SIZE)                  # with all 99 presets the animation ends before this
    edge = most // page * page
    for size, presets, fits in ((0, 0, True), (0, 99, True), (edge, 99, True), (edge + 2, 99, False), (edge + 2, 94, True), (edge + 2, 95, False),
                                (F.AREA_BYTES - page, 5, True), (F.AREA_BYTES - page, 6, False), (F.AREA_BYTES - page + 2, 0, False)):
        anim = animation_of(size) if size else None
        needed = U.area_needed(size, presets)
        assert (needed <= F.AREA_BYTES) == fits, (size, presets)
        if not fits:
            with pytest.raises(ValueError, match="do not fit together"):
                U.compose(sec0, parts, anim, presets=[record] * presets)
            continue
        area = U.section0_of(U.compose(sec0, parts, anim, presets=[record] * presets))[U.AREA_REL:]
        start = needed - presets * P.RECORD_SIZE - P.HEADER_BYTES
        assert P.parse_block(area[start:]) == [record] * presets                 # it begins and ends at the very byte that was counted
        assert not area[needed:F.AREA_BYTES].strip(b"\xff")


def use_animation(og, size):
    """As if the user's own file had been converted to `size` bytes."""
    from types import SimpleNamespace
    media: MediaCard = og.media
    anim = animation_of(size)
    media.media = "a.gif"
    media.result = {"anim": anim, "gif": media.default_result["gif"],
                    "report": SimpleNamespace(frames=len(anim.frames), colors=2, total_ms=anim.total_ms, bytes_used=size, notes=[])}
    media.set_mode("custom")


def test_generate_is_off_while_it_does_not_fit(og):
    panel = og.panel
    assert og.generate.isEnabled() and "animation and 5 presets" in panel.space_text.text() and 0 < panel.space.value() < 1000
    page = 4096
    use_animation(og, F.AREA_BYTES - page)                                       # five presets are what fits beside it
    assert og.generate.isEnabled() and panel.space_text.text().startswith("1024 KB of 1024 KB used")
    og.build_bytes()
    og.presets = og.presets + og.presets[:1]
    og._presets_changed()
    assert not og.generate.isEnabled() and panel.space.value() == 1000 and "1025 KB of 1024" in panel.space_text.text()
    assert og.why.text() == "Too big by 1 KB: remove presets or make the animation shorter."
    with pytest.raises(ValueError):
        og.build_bytes()
    og.remove_presets([0])
    assert og.generate.isEnabled() and og.why.text().startswith("Ready.")
    use_animation(og, F.AREA_BYTES - 100)                                        # too big even for the empty list of presets that always goes in
    assert not og.generate.isEnabled()
    og.clear_presets()
    assert not og.generate.isEnabled() and og.why.text() == "Too big by 1 KB: make the animation shorter."
    og.media.set_mode("original")
    assert og.generate.isEnabled() and panel.space_text.text() == "5 KB of 1024 KB used"
