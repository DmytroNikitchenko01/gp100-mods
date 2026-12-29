"""NAM captures: converter and the upload protocol against the fake pedal."""
import re
import struct
import zlib
from pathlib import Path

import pytest

from conftest import themed_app
from gp100mods.editor import protocol as P
from gp100mods.nam import convert

from fake_og import FakeOg

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = Path.home() / "gp100/scratch/nam-a2/ncore/example_models/A2.nam"


def sample_blob() -> bytes:
    """A made-up capture file (right shape and checksum, pseudo-random weights): the repository ships no real capture."""
    import random
    rng = random.Random(1)
    body = struct.pack("<I", convert.A2F_WEIGHTS) + bytes(28) + b"Test capture".ljust(24, b"\0")
    body += struct.pack(f"<{convert.A2F_WEIGHTS}f", *(rng.uniform(-0.15, 0.15) for _ in range(convert.A2F_WEIGHTS)))
    length = 12 + len(body)
    return b"A2F1" + struct.pack("<II", length, zlib.crc32(body) & 0xFFFFFFFF) + body


class Direct:
    """The Client talks to the fake pedal directly (no sleeping, the fake stores at once)."""
    def __init__(self, fake):
        self.fake = fake

    def exchange(self, address, cls, raw):
        return self.fake.exchange(address, cls, raw)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(P.time, "sleep", lambda _s: None)


def test_sample_blob_is_a_capture():
    blob = sample_blob()
    info = convert.read_capture_header(blob)
    assert info and info["length"] == len(blob) == 7552


def test_upload_list_delete():
    fake = FakeOg()
    client = P.Client(Direct(fake))
    blob = sample_blob()
    assert client.captures() == [None] * 10
    seen = []
    client.capture_upload(3, blob, lambda sent, total: seen.append((sent, total)))
    assert seen[-1] == (len(blob), len(blob)) and len(seen) == -(-len(blob) // P.CAPTURE_PIECE)
    assert fake.captures[3] == blob
    info = client.capture_info(3)
    assert info["length"] == len(blob) and info["crc"] == struct.unpack_from("<I", blob, 8)[0]
    assert info["name"] == convert.read_capture_header(blob)["name"]
    assert client.capture_info(2) is None
    client.capture_delete(3)
    assert client.capture_info(3) is None


def test_upload_refuses_bad_input():
    client = P.Client(Direct(FakeOg()))
    with pytest.raises(ValueError):
        client.capture_upload(10, sample_blob())
    with pytest.raises(ValueError):
        client.capture_upload(0, b"nope" * 40)


def test_upload_detects_a_pedal_that_did_not_store_it():
    fake = FakeOg()
    fake.captures_frozen = True
    real = fake._capture

    def ignore_commit(address, raw):
        return bytes([0]) if address == P.CAPTURE_COMMIT else real(address, raw)
    fake._capture = ignore_commit
    with pytest.raises(P.PedalError) as error:
        P.Client(Direct(fake)).capture_upload(0, sample_blob())
    assert error.value.status == 9


def test_names_and_messages():
    assert convert.capture_name_from_file("My Amp é crunch very very long name here") == "My Amp _ crunch very ver"
    assert convert.capture_name_from_file("   ") == "Capture"
    for bad, text in ((b"not json", "not a .nam"), (b"{}", "not a NAM"), (b'{"architecture": "LSTM"}', "LSTM"),
                      (b'{"architecture": "WaveNet", "config": {}}', "damaged or incomplete")):
        with pytest.raises(ValueError, match=text):
            convert.convert_nam(bad, "x")


def refused(nam) -> str:
    with pytest.raises(ValueError) as error:
        convert.convert_nam(nam, "x")
    assert type(error.value) is ValueError                     # the app shows only these word for word (editor_worker._cannot_convert)
    return str(error.value)


def old_nam(sizes=((16, 8), (8, 1))) -> dict:
    """The layout of a capture of the older kind (A1): two layer arrays with Tanh."""
    layers = [{"input_size": 1, "condition_size": 1, "head_size": head, "channels": channels, "kernel_size": 3, "dilations": [1, 2, 4, 8],
               "activation": "Tanh", "gated": False, "head_bias": False} for channels, head in sizes]
    return {"version": "0.5.2", "architecture": "WaveNet", "config": {"layers": layers, "head": None, "head_scale": 0.02}, "weights": [0.1] * 50}


def test_a_capture_of_another_kind_says_what_to_look_for():
    look = "The pedal plays only the small A2 kind (A2-Lite). Look for an A2 capture of this amp."
    full = a2_lite_nam(channels=8)
    for nam, what in ((old_nam(), "This is an older NAM capture (A1, for example a standard one)."),
                      (old_nam(((16, 1),)), "This is an older NAM capture (A1"),
                      ({"architecture": "LSTM", "config": {}, "weights": []}, "This is another kind of NAM capture (LSTM)."),
                      (full, "This NAM capture has another size than the pedal can play (8 channels instead of 3)."),
                      ({"architecture": "SlimmableContainer", "config": {"submodels": [{"max_value": 1.0, "model": full}]}},
                       "This A2 capture does not have the small part"),
                      (a2_lite_nam() | {"sample_rate": 96000}, "made for another sample rate (96000 Hz")):
        said = refused(nam)
        assert what in said and said.endswith(" " + look), said
    small = {"architecture": "SlimmableContainer", "config": {"submodels": [{"model": a2_lite_nam()}, {"model": full}]}}
    assert convert.convert_nam(small, "Made up") == convert.convert_nam(a2_lite_nam(), "Made up")       # the usual A2 file: both sizes in one


def test_a_damaged_capture_says_so():
    good = a2_lite_nam()
    for nam in (good | {"weights": good["weights"][:-5]}, good | {"weights": [float("nan"), *good["weights"][1:]]},
                good | {"weights": ["x", *good["weights"][1:]]}, good | {"weights": [1e99, *good["weights"][1:]]},
                {k: v for k, v in good.items() if k != "weights"}, good | {"config": None}, good | {"config": {"layers": []}},
                a2_lite_nam() | {"config": {"layers": [None]}}):
        said = refused(nam)
        assert said.startswith("This .nam file is damaged or incomplete (") and said.endswith("Download it again, or choose another capture."), said


@pytest.mark.skipif(not EXAMPLE.exists(), reason="needs the NeuralAmpModelerCore example model in scratch")
def test_convert_example():
    import numpy as np
    blob = convert.convert_nam(EXAMPLE.read_bytes(), "Example")
    info = convert.read_capture_header(blob)
    assert blob[:4] == b"A2F1" and len(blob) == 68 + 4 * convert.A2F_WEIGHTS <= convert.MAX_FILE_BYTES
    assert info and info["length"] == len(blob) and info["name"] == "Example"
    assert zlib.crc32(blob[12:]) & 0xFFFFFFFF == info["crc"]
    assert struct.unpack_from("<I", blob, 12)[0] == convert.A2F_WEIGHTS
    assert np.isfinite(np.frombuffer(blob, "<f4", convert.A2F_WEIGHTS, 68)).all()


def a2_lite_nam(**layer_changes) -> dict:
    """A made-up .nam file with A2-Lite's layout (the firmware kernel's), small pseudo-random weights."""
    import random
    C, ks, ds = convert.PEDAL_CHANNELS, list(convert.PEDAL_KERNELS), list(convert.PEDAL_DILATIONS)
    layer = {"input_size": 1, "condition_size": 1, "channels": C, "dilations": ds, "kernel_sizes": ks,
             "activation": {"type": "LeakyReLU", "negative_slope": convert.PEDAL_SLOPE}, "gating_mode": "none",
             "head": {"out_channels": 1, "kernel_size": convert.PEDAL_HEAD_KERNEL, "bias": True},
             "layer1x1": {"active": True}, "head1x1": {"active": False}}
    layer.update(layer_changes)
    C, ks, ds, kh = layer["channels"], layer["kernel_sizes"], layer["dilations"], layer["head"]["kernel_size"]
    n = C + sum(C * C * k + C + C + C * C + C for k in ks) + C * kh + 1 + 1
    rng = random.Random(2)
    weights = [rng.uniform(-0.05, 0.05) for _ in range(n - 1)] + [1.0]
    return {"architecture": "WaveNet", "sample_rate": 48000, "weights": weights,
            "config": {"head": None, "head_scale": 1.0, "layers": [layer]}}


def test_convert_checks_the_pedals_layout():
    blob = convert.convert_nam(a2_lite_nam(), "Made up")
    assert len(blob) == 68 + 4 * convert.A2F_WEIGHTS and convert.read_capture_header(blob)["name"] == "Made up"
    swapped = list(convert.PEDAL_DILATIONS)
    swapped[1], swapped[2] = swapped[2], swapped[1]                 # same weight count, different layout
    with pytest.raises(ValueError, match="dilations"):
        convert.convert_nam(a2_lite_nam(dilations=swapped), "x")
    with pytest.raises(ValueError, match="slope"):
        convert.convert_nam(a2_lite_nam(activation={"type": "LeakyReLU", "negative_slope": 0.2}), "x")
    with pytest.raises(ValueError, match="dilations"):
        convert.convert_nam(a2_lite_nam(kernel_sizes=[6] * 23), "x")


def test_upload_of_a_hand_made_file():
    fake = FakeOg()
    client = P.Client(Direct(fake))
    body = struct.pack("<I28x24s", 1871, b"Float".ljust(24, b"\0")) + bytes(4 * 1871)
    blob = struct.pack("<4sII", b"A2F1", 12 + len(body), zlib.crc32(body) & 0xFFFFFFFF) + body
    client.capture_upload(1, blob)
    assert fake.captures[1] == blob and client.capture_info(1)["name"] == "Float"


# ---------------------------------------------------------------- the Editor's captures dialog (offscreen Qt)
def test_captures_dialog_adds_and_removes(monkeypatch, tmp_path):
    from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox
    from test_editor_gui import wait_for
    from gp100mods.app.captures_dialog import CapturesDialog
    from gp100mods.app.editor_page import EditorPage

    qapp = themed_app()
    fake = FakeOg()
    fake.protocol = 6
    page = EditorPage(connector=fake.connector)
    page.show()
    try:
        assert wait_for(lambda: page.patch is not None and page.capture_names is not None, qapp)
        assert page.captures_btn.isEnabled() and page.capture_names == [None] * 10
        monkeypatch.setattr(convert, "convert_nam", lambda data, name: sample_blob())
        nam = tmp_path / "Amp one.nam"
        nam.write_bytes(b"{}")
        monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(lambda *a, **k: ([str(nam)], "")))
        monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("My amp", True)))
        monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.Yes)
        dialog = CapturesDialog(page)
        assert wait_for(lambda: dialog.list.count() == 10 and dialog.status.text() == "", qapp)
        dialog.list.setCurrentRow(4)
        dialog._add()
        assert wait_for(lambda: fake.captures[4] is not None and not dialog.busy, qapp)
        assert dialog.status.text() == "Done." and dialog.bar.isHidden()      # not stuck on "Sending to the pedal..."
        dialog.show()
        qapp.processEvents()
        assert dialog.list.height() >= 330                                    # all ten without scrolling
        assert dialog.list.item(4).text().strip().endswith(convert.read_capture_header(sample_blob())["name"])
        assert page.capture_names[4] == convert.read_capture_header(sample_blob())["name"]
        dialog.list.setCurrentRow(4)
        dialog._remove()
        assert wait_for(lambda: fake.captures[4] is None and not dialog.busy, qapp)
        assert page.capture_names[4] is None
        dialog.accept()
    finally:
        page.shutdown()
        page.close()


def test_old_protocol_keeps_captures_off(qapp_page=None):
    from PySide6.QtWidgets import QApplication
    from test_editor_gui import wait_for
    from gp100mods.app.editor_page import EditorPage

    qapp = themed_app()
    fake = FakeOg()
    page = EditorPage(connector=fake.connector)
    page.show()
    try:
        assert wait_for(lambda: page.patch is not None, qapp)
        assert not page.captures_btn.isEnabled() and page.capture_names is None
    finally:
        page.shutdown()
        page.close()


def test_notice_copy_ships_and_matches():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    fw = root / "firmware/opengp100/sources/audio/effects/nam/NOTICE-NAM.md"
    app = root / "src/gp100mods/data/NOTICE-NAM.md"
    assert app.read_text() == fw.read_text()
    for name in ("tone3000/embedded", "OpenGP5/NAM-Loader"):
        assert name in app.read_text()
