"""Valeton .prst -> OpenGP100 presets, and the GPPR block inside the update file."""
import json
import struct
import zlib

import pytest

from gp100mods import presets as P
from gp100mods.editor import model
from gp100mods.presets import PresetError

# (module, effect name, effectCode, on, x). Codes are OpenGP100's catalog ids (the same ones the Valeton editor uses).
CHAIN = (("PRE", "C-Wah", 1, 0, 1), ("DST", "Green OD", 50331648, 1, 2), ("AMP", "", 0, 1, 3), ("NR", "", 0, 0, 4),
         ("CAB", "", 0, 1, 5), ("EQ", "", 0, 0, 6), ("MOD", "", 0, 0, 0), ("DLY", "", 0, 0, 7), ("RVB", "Room", 201326592, 1, 8))


def _codes():
    cat = P.catalog()
    return [cat["families"][i][0]["id"] for i in range(9)]


def make_prst(path, count=1, name="Test", ctrl=True, exp=True):
    codes = _codes()
    out = ['<?xml version="1.0"?>\n<GP-100>\n']
    for n in range(count):
        out.append(f'<presets ppBank="0" ppName="{name}{n}" ppVolume="40" ppID="{n}" ppBPM="100" ppType="4" ppAuthor="me" ppNotes="">\n')
        for i, (mod, _eff, _code, on, x) in enumerate(CHAIN):
            params = " ".join(f'params_{k}="{k * 5}"' for k in range(15))
            out.append(f'<Effect effectModuleName="{mod}" effectName="e" effectState="{on}" effectCode="{codes[i]}" x="{x}" y="0" {params}/>\n')
        if ctrl:
            out.append('<ppCtrl c11="1" c12="65535" c13="65535" c21="7" c22="65535" c23="65535"/>\n')
        if exp:
            out.append('<ppEXP1 expTarget="1" expVolume="0" expVolumeMin="0" expVolumeMax="99">'
                       f'<ppEXP1_0 expMId="0" expCode="{codes[0]}" expIndex="0" expMin="0" expMax="99"/>'
                       '<ppEXP1_1 expMId="65535" expCode="0" expIndex="0" expMin="0" expMax="99"/>'
                       '<ppEXP1_2 expMId="65535" expCode="0" expIndex="0" expMin="0" expMax="99"/></ppEXP1>\n')
        out.append("</presets>\n")
    out.append("</GP-100>\n")
    path.write_text("".join(out))
    return path


def bank_with_a_bad_preset(path):
    """Five presets; the third one has a second reverb instead of its delay."""
    before, after = make_prst(path, 5).read_text().split('ppID="2"')
    path.write_text(before + 'ppID="2"' + after.replace('effectModuleName="DLY"', 'effectModuleName="RVB"', 1))
    return path


def test_one_bad_preset_does_not_reject_the_whole_bank(tmp_path):
    path = bank_with_a_bad_preset(tmp_path / "bank.prst")
    presets, problems = P.read_prst(path)
    assert [p.record[2:7] for p in presets] == [b"Test0", b"Test1", b"Test3", b"Test4"]
    assert len(problems) == 1 and problems[0].startswith("Test2: ") and problems[0].count("Test2") == 1
    with pytest.raises(P.PresetError, match="Test2"):       # the command line still takes all or nothing
        P.load_prst(path)


@pytest.mark.parametrize("encoding", ["gb2312", "GBK", "gb18030", "big5"])
def test_encodings_the_xml_parser_does_not_know(tmp_path, encoding):
    path = make_prst(tmp_path / "a.prst")
    text = path.read_text().replace('version="1.0"', f'version="1.0" encoding="{encoding}"').replace('ppAuthor="me"', 'ppAuthor="中"')
    path.write_bytes(text.encode(encoding))
    assert P.load_prst(path)[0].record[2:7] == b"Test0"
    path.write_bytes(text.replace(encoding, "no-such-code", 1).encode(encoding))
    with pytest.raises(P.PresetError, match="not a readable preset file"):
        P.load_prst(path)


def test_conversion_makes_a_native_valid_record(tmp_path):
    (p,) = P.load_prst(make_prst(tmp_path / "a.prst"))
    r = p.record
    assert len(r) == P.RECORD_SIZE and r[0x308:0x30A] == b"OG"                      # OpenGP100's own format marker
    assert struct.unpack_from("<I", r, P.CRC_OFFSET)[0] == zlib.crc32(r[:P.CRC_OFFSET])
    assert r[2:7] == b"Test0"
    count = r[P.CHAIN_HEADER + 1]
    assert 1 <= count <= P.MAX_BLOCKS
    assert struct.unpack_from("<H", r, 0x272)[0] == 100 and struct.unpack_from("<H", r, 0x274)[0] == 40
    assert r[P.EXP_START] == 0xA1                                                   # expression pedal linked to the wah
    assert r[0x2C2:0x2C4] == b"me"


def test_switched_off_blocks_without_a_footswitch_are_left_out(tmp_path):
    (p,) = P.load_prst(make_prst(tmp_path / "a.prst", ctrl=False, exp=False))
    families = {b.family for b in model.read_chain(p.record)}
    assert families == {1, 2, 4, 8}                                                 # DST, AMP, CAB, RVB are on; the rest off
    (q,) = P.load_prst(make_prst(tmp_path / "b.prst"))
    fams = {b.family for b in model.read_chain(q.record)}
    assert 7 in fams and 0 in fams                                                  # delay (FS2) and wah (expression) stay


def test_order_follows_x_and_slots_follow_id(tmp_path):
    ps = P.load_prst(make_prst(tmp_path / "a.prst", count=3))
    assert [p.name for p in ps] == ["Test0", "Test1", "Test2"]


def test_block_roundtrip_and_limits(tmp_path):
    ps = P.load_prst(make_prst(tmp_path / "a.prst", count=2))
    block = P.build_block([ps[0].record, None, ps[1].record])
    got = P.parse_block(block)
    assert got == [ps[0].record, None, ps[1].record]
    with pytest.raises(PresetError):
        P.build_block([ps[0].record] * 100)
    damaged = bytearray(block); damaged[P.HEADER_BYTES + 10] ^= 1
    assert P.parse_block(bytes(damaged))[0] is None                                  # a damaged record is skipped, as in the firmware


def test_bad_files_are_refused(tmp_path):
    (tmp_path / "x.prst").write_text("<GP-100></GP-100>")
    with pytest.raises(PresetError):
        P.load_prst(tmp_path / "x.prst")
    (tmp_path / "y.prst").write_text("garbage")
    with pytest.raises(PresetError):
        P.load_prst(tmp_path / "y.prst")


def test_presets_go_into_the_update_file(update_file, tmp_path):
    from gp100mods import update_file as U
    ps = P.load_prst(make_prst(tmp_path / "a.prst", count=2))
    s0 = U.section0_of(update_file.read_bytes())
    from gp100mods import frmw, valeton
    data = update_file.read_bytes()
    r = frmw.parse(data)
    parts = valeton.Parts(data[:frmw.HEADER_SIZE], tuple(data[x["file_offset"]:x["file_offset"] + x["size"]] for x in r["sections"][1:4]))
    out = U.compose(s0, parts, None, presets=[p.record for p in ps])
    path = tmp_path / "o.bin"; path.write_bytes(out)
    info = U.inspect(path)
    assert info.ok and info.presets == 2
    sec = U.section0_of(out)
    block = sec[U.AREA_REL + 0x1000:]                                               # right after the (4 KiB padded) empty animation
    assert block[:4] == b"GPPR" and P.parse_block(block) == [p.record for p in ps]


def test_cpu_charges_are_the_firmwares():
    """The converter drops blocks by the pedal's own charges and limit (the firmware's dumped table), not a copy of them."""
    budget, costs, next_cabinet = P._cpu_table()
    assert budget == 76
    for fam, alg in ((0, 21), (0, 22), (1, 19), (7, 12), (2, 12)):  # NAM, C-Wah2, Muff, Psyche: past the stock tables
        assert P._cost(fam, alg) == costs[(fam, alg)]
    assert P._cost(2, 60) == 35                                    # an amp profile past the table
    assert P._cost(4, 37) == costs[(4, 0)]                         # every cabinet costs the same ...
    two = [{"fam": 4, "alg": 3}, {"fam": 0, "alg": 0}, {"fam": 4, "alg": 9}]
    assert P._chain_cost(two) == costs[(4, 0)] + costs[(0, 0)] + next_cabinet      # ... but only the first is cheap
    assert P._cost(6, 99) == 255                                   # an unknown effect never fits
    heavy = [{"fam": 1, "alg": 0}, {"fam": 2, "alg": 12}, {"fam": 4, "alg": 0}]
    used = sum(costs[(b["fam"], b["alg"])] for b in heavy)
    gates = [{"fam": 3, "alg": 0}] * ((budget - used) // costs[(3, 0)] + 1)     # one gate more than the room left
    assert used <= budget and P._fits(heavy) and not P._fits(heavy + gates)


def test_the_expression_pedal_keeps_all_three_targets(tmp_path):
    path = make_prst(tmp_path / "a.prst")
    text = path.read_text()
    none = 'expMId="65535" expCode="0" expIndex="0" expMin="0" expMax="99"'
    amp = _codes()[2]
    path.write_text(text.replace(none, f'expMId="2" expCode="{amp}" expIndex="0" expMin="99" expMax="0"', 1)
                    .replace(none, f'expMId="2" expCode="{amp}" expIndex="1" expMin="10" expMax="50"', 1))
    (p,) = P.load_prst(path)
    patch = model.parse_record(p.record)
    amp_id = next(b.id for b in patch.blocks if b.family == 2)
    assert [(x.block_id, x.parameter) for x in patch.links[1:]] == [(amp_id, 0), (amp_id, 1)]
    assert (patch.links[1].heel, patch.links[1].toe) == (99.0, 0.0) and not p.warnings
    assert patch.expression is patch.links[0] and patch.links[0].block_id != amp_id
    path.write_text(text.replace(none, 'expMId="0" expCode="0" expIndex="0" expMin="5" expMax="6"', 1))      # the same knob again
    assert len(model.parse_record(P.load_prst(path)[0].record).links) == 1
