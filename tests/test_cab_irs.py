"""User cab IRs: converter, upload layout (checked against the firmware's C function) and the fake pedal."""
import os
import re
import struct
import time
import wave
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from conftest import themed_app
from fake_og import FakeOg
from gp100mods.cab import convert
from gp100mods.editor import protocol as P


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(P.time, "sleep", lambda _s: None)


def wav(samples, rate=44100, channels=1, bits=16, float32=False):
    """A WAV file from float samples (frames x channels)."""
    x = np.asarray(samples, dtype=np.float64).reshape(-1, channels)
    if float32:
        pcm, code = x.astype("<f4").tobytes(), 3
    elif bits == 16:
        pcm, code = np.round(x * 32767).astype("<i2").tobytes(), 1
    elif bits == 24:
        v = np.round(x * 8388607).astype("<i4").reshape(-1).view(np.uint8).reshape(-1, 4)[:, :3]
        pcm, code = v.tobytes(), 1
    else:
        pcm, code = np.round(x * 2147483647).astype("<i4").tobytes(), 1
    width = 32 if float32 else bits
    fmt = struct.pack("<HHIIHH", code, channels, rate, rate * channels * width // 8, channels * width // 8, width)
    body = b"WAVEfmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(pcm)) + pcm
    return b"RIFF" + struct.pack("<I", len(body)) + body


def ir(n=600, rate=44100):
    t = np.arange(n) / rate
    return np.exp(-t * 900) * np.sin(2 * np.pi * 2500 * t) * 0.4


def taps(record):
    return np.frombuffer(record[32:], dtype="<i4") / 2.0 ** 23


# ---- converter
@pytest.mark.parametrize("kwargs", [dict(bits=16), dict(bits=24), dict(bits=32), dict(float32=True)])
def test_bit_depths_give_same_shape(kwargs):
    rec = convert.convert_wav(wav(ir(), **kwargs), "x")
    assert len(rec) == convert.RECORD_BYTES == 0x1020
    ref = taps(convert.convert_wav(wav(ir(), float32=True), "x"))
    assert np.abs(taps(rec) - ref).max() < 1e-3


def test_level_peak_and_layout():
    rec = convert.convert_wav(wav(ir() * 0.05, float32=True), "My Cab")
    assert rec[:16] == b"My Cab".ljust(16, b"\0") and rec[16:32] == bytes(16)
    t = taps(rec)
    assert np.abs(t).max() <= convert.PEAK + 1e-6 and abs(convert.loudness(rec) - convert.LOUDNESS) < 0.01
    assert abs(t[-1]) < 1e-3                                  # faded out


def thump(n=900, hz=150):
    t = np.arange(n) / 44100
    return np.exp(-t * 300) * np.sin(2 * np.pi * hz * t)


def test_a_cab_gets_the_loudness_of_the_factory_cabs():
    for level in (1.0, 0.01, -0.3):                           # whatever the file's own level; upside down stays upside down
        rec = convert.convert_wav(wav(thump() * level, float32=True), "x")
        t = taps(rec)
        assert abs(convert.loudness(rec) - convert.LOUDNESS) < 0.01 and convert.quieter_by(rec) < 0.01
        assert np.abs(t).max() < convert.PEAK and np.sign(t[np.argmax(np.abs(t))]) == np.sign(level)


def test_a_cab_that_cannot_be_that_loud_stays_at_the_peak():
    for x in (np.r_[1.0], np.r_[1, .6, .2, -.3, -.2], np.exp(-np.arange(900) / 15) * np.sin(np.arange(900) * .85)):
        rec = convert.convert_wav(wav(x, float32=True), "x")
        assert abs(np.abs(taps(rec)).max() - convert.PEAK) < 1e-6 and convert.quieter_by(rec) > 1
        assert abs(convert.quieter_by(rec) - (convert.LOUDNESS - convert.loudness(rec))) < 1e-9


@pytest.mark.skipif(not os.environ.get("GP100_V21_FILE"), reason="needs the official V2.1 file (GP100_V21_FILE)")
def test_factory_cabs_exported_and_imported_again():
    from gp100mods import frmw
    data = Path(os.environ["GP100_V21_FILE"]).read_bytes()
    section = frmw.parse(data)["sections"][2]
    records = data[section["file_offset"]:section["file_end"]]
    records = [records[i:i + convert.RECORD_BYTES] for i in range(0, len(records), convert.RECORD_BYTES)]
    source = Path(__file__).resolve().parents[1] / "firmware/opengp100/sources/audio/effects/cab/cabinet.c"
    trims = re.search(r"factory_trims\[.*?\] = \{(.*?)\};", source.read_text(encoding="utf-8"), re.S)[1]
    trims = [int(t) / 10 for t in re.findall(r"-?\d+", trims)]
    assert len(records) == len(trims) == 40
    trimmed = [convert.loudness(r) + t for r, t in zip(records, trims)]
    assert abs(np.median(trimmed) - convert.LOUDNESS) < 0.05 and max(abs(x - convert.LOUDNESS) for x in trimmed) < 0.5
    loud_enough = 0
    for record, own in zip(records, trimmed):
        again = convert.convert_wav(wav(taps(record), float32=True), "x")
        if convert.quieter_by(again) < 0.01:
            loud_enough += 1
            assert abs(convert.loudness(again) - own) < 1
        else:                                                 # the others would need a peak above full scale: the pedal's trims lift them
            assert abs(np.abs(taps(again)).max() - convert.PEAK) < 1e-6 and convert.quieter_by(again) < 4
    assert loud_enough == 19


def test_loud_clipping_input_fits_q23():
    rec = convert.convert_wav(wav(np.ones(2000) * 3.0, float32=True), "x")
    assert np.abs(taps(rec)).max() < 1.0


def test_opposite_channels_cancel_to_silence():
    left = ir()
    with pytest.raises(ValueError, match="silent"):
        convert.convert_wav(wav(np.stack([left, -left], axis=1), channels=2, float32=True), "x")


def test_stereo_pair_with_one_silent_channel():
    left = ir()
    both = np.stack([left, np.zeros_like(left)], axis=1)
    a = taps(convert.convert_wav(wav(both, channels=2, float32=True), "x"))
    b = taps(convert.convert_wav(wav(left, float32=True), "x"))
    assert np.abs(a - b).max() < 1e-6


def test_resample_48k_keeps_the_sound():
    a = taps(convert.convert_wav(wav(ir(600, 44100), rate=44100, float32=True), "x"))
    b = taps(convert.convert_wav(wav(ir(654, 48000), rate=48000, float32=True), "x"))
    # same IR sampled at another rate: magnitude responses agree
    fa, fb = np.abs(np.fft.rfft(a)), np.abs(np.fft.rfft(b))
    assert np.abs(fa - fb).max() / fa.max() < 0.05


def test_short_file_is_padded_and_long_file_cut():
    short = taps(convert.convert_wav(wav(ir(100), float32=True), "x"))
    assert len(short) == 1024 and np.abs(short[200:]).max() == 0
    long = convert.convert_wav(wav(ir(30000), float32=True), "x")
    assert len(long) == convert.RECORD_BYTES


def test_leading_silence_is_dropped():
    x = np.concatenate([np.zeros(300), ir(400)])
    a = taps(convert.convert_wav(wav(x, float32=True), "x"))
    assert np.argmax(np.abs(a)) < 20


def test_bad_files_get_plain_messages():
    for data, text in ((b"not a wav", "not a WAV"), (wav(np.zeros(100), float32=True), "silent"),
                       (wav([], float32=True), "no audio")):
        with pytest.raises(ValueError, match=text):
            convert.convert_wav(data, "x")
    bad = bytearray(wav(ir(), bits=16))
    bad[20:22] = struct.pack("<H", 2)                      # ADPCM
    with pytest.raises(ValueError, match="16, 24 and 32"):
        convert.convert_wav(bytes(bad), "x")


def test_name_rules():
    assert convert.cab_name_from_file("  Fender Twin Reverb 1965  ") == "Fender Twin Reve"
    assert convert.cab_name_from_file("Mesa Ünicode") == "Mesa ?nicode"
    assert convert.cab_name_from_file("   ") == "Cab IR"
    meta = convert.metadata("é")
    assert len(meta) == 32 and all(b < 128 for b in meta)


# ---- protocol
KNOWN = bytes((i * 7 + 3) & 0xFF for i in range(0x1020))
# written by the firmware's gp100_sysex_cabinet_build_upload_payload for KNOWN, slot 5 (see scratch/user-irs/golden.c)
GOLDEN = {0: "0500000003000a01010108010f0206020d0304030b0402040905000507050e080b",
          1: "0500010605060c0703070a08010808080f0906090d0a040a0b0b020b090c000d0d",
          294: "050226080f0906090d0a040a0b0b020b090c000c070c0e0d050d0c0f0f0f0f0200"}


def test_upload_chunks_match_the_firmware():
    fake = FakeOg()
    sent = []
    orig = fake.raw_exchange
    fake.raw_exchange = lambda a, c, p, reply=True: (sent.append(bytes(p)) if c == P.WRITE else None, orig(a, c, p, reply))[1]
    client = P.Client(fake)
    client.cab_upload(5, KNOWN)
    assert len(sent) == 295
    for chunk, hexed in GOLDEN.items():
        assert sent[chunk].hex() == hexed


def test_upload_list_rename():
    fake = FakeOg()
    client = P.Client(fake)
    assert all(i["name"] is None for i in client.cabs())
    record = convert.convert_wav(wav(ir(), float32=True), "Test IR")
    seen = []
    client.cab_upload(2, record, lambda s, t: seen.append((s, t)))
    assert seen[-1] == (295, 295) and fake.cab_records[2] == record
    assert client.cab_info(2)["name"] == "Test IR" and client.cab_info(1)["name"] is None
    client.cab_rename(2, "Renamed")
    info = client.cab_info(2)
    assert info["name"] == "Renamed" and fake.cab_records[2][32:] == record[32:]      # the sound is untouched
    with pytest.raises(ValueError):
        client.cab_rename(2, "x" * 17)
    with pytest.raises(ValueError):
        client.cab_upload(20, record)
    fake.protocol = 15
    client.cab_delete(2)
    assert client.cab_info(2)["name"] is None and fake.cab_records[2] == b"\xff" * P.CAB_RECORD
    with pytest.raises(ValueError):
        client.cab_delete(20)


def test_bad_checksum_and_order_are_rejected():
    fake = FakeOg()
    good = bytes([0, 0, 0]) + bytes([1] * 28)
    total = 28
    assert fake.raw_exchange(P.CAB_DATA, P.WRITE, good + bytes([total >> 4, total & 15])) == bytes([0, 0, 0, 1])
    assert fake.raw_exchange(P.CAB_DATA, P.WRITE, good + bytes([0, 0]))[-1] == 0                       # bad sum
    skip = bytes([0, 0, 5]) + bytes([1] * 28) + bytes([total >> 4, total & 15])
    assert fake.raw_exchange(P.CAB_DATA, P.WRITE, skip)[-1] == 0                                       # out of order


def test_upload_fails_plainly_when_rejected(monkeypatch):
    fake = FakeOg()
    fake._cab_setup()
    orig = fake.raw_exchange
    fake.raw_exchange = lambda a, c, p, reply=True: bytes(p[:3]) + b"\x00" if (c == P.WRITE and a == P.CAB_DATA and p[2] == 3) else orig(a, c, p, reply)
    with pytest.raises(P.PedalError, match="did not accept"):
        P.Client(fake).cab_upload(0, convert.convert_wav(wav(ir(), float32=True), "x"))


# ---- dialog
@pytest.fixture(scope="module")
def qapp():
    return themed_app()


def wait_for(cond, qapp, ms=4000):
    end = time.time() + ms / 1000
    while time.time() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_dialog_upload_and_names_in_editor(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QInputDialog
    from gp100mods.app.cabs_dialog import CabsDialog
    from gp100mods.app.editor_page import EditorPage
    fake = FakeOg()
    page = EditorPage(connector=fake.connector)
    page.show()
    try:
        assert wait_for(lambda: page.patch is not None and page.cabs_btn.isEnabled(), qapp)
        path = tmp_path / "Big Cab.wav"
        path.write_bytes(wav(np.stack([ir(654, 48000)] * 2, axis=1), rate=48000, channels=2, float32=True))
        monkeypatch.setattr(QFileDialog, "getOpenFileNames", staticmethod(lambda *a, **k: ([str(path)], "")))
        monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: (k["text"], True)))
        dlg = CabsDialog(page)
        assert wait_for(lambda: dlg.status.text() == "", qapp) and dlg.list.count() == 20
        dlg.list.setCurrentRow(3)
        dlg._add()
        assert wait_for(lambda: dlg.slots[3] is not None, qapp)
        assert dlg.slots[3]["name"] == "Big Cab" and dlg.list.item(3).text().endswith("Big Cab")
        assert fake.cab_records[3][:7] == b"Big Cab"
        assert wait_for(lambda: page.cat.label(page.cat._by_index[(4, 43)]) == "Big Cab", qapp)
        assert page.cat.label(page.cat._by_index[(4, 40)]) == "User 01"
        dlg.reject()
    finally:
        page.cat.cab_names = {}
        page.shutdown()
        page.close()
