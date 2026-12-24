"""The firmware's code is compressed after linking (sources/tools/pack_code.py) and unpacked by the pedal at every start
(sources/board/packed_code.c). Here the pedal's decoder, compiled for this computer, unpacks what the build tool packs."""
import ctypes
import random
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

SOURCES = Path(__file__).resolve().parents[1] / "firmware" / "opengp100" / "sources"
sys.path.insert(0, str(SOURCES / "tools"))
import pack_code  # noqa: E402

GUARD = 64
CC = shutil.which("cc") or shutil.which("gcc")


@pytest.fixture(scope="module")
def unpack(tmp_path_factory):
    if CC is None or sys.platform == "win32":
        pytest.skip("needs a C compiler")
    library = tmp_path_factory.mktemp("packed") / "packed_code.so"
    subprocess.run([CC, "-std=c11", "-O2", "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-o", library,
                    SOURCES / "board" / "packed_code.c"], check=True)
    function = ctypes.CDLL(str(library)).gp100_packed_code_unpack
    function.restype, function.argtypes = ctypes.c_bool, [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]

    def run(packed: bytes, capacity: int):
        """-> the output, or None. Fails when the decoder writes outside of it."""
        work = ctypes.create_string_buffer(8192)
        source = ctypes.create_string_buffer(packed + b"\xff" * 32, len(packed) + 32)
        out = ctypes.create_string_buffer(b"\xa5" * (capacity + 2 * GUARD), capacity + 2 * GUARD)
        ok = function(source, ctypes.addressof(out) + GUARD, capacity, work)
        assert out.raw[:GUARD] == out.raw[-GUARD:] == b"\xa5" * GUARD
        return out.raw[GUARD:-GUARD] if ok else None
    return run


def linked(sdram: bytes, itcm: bytes) -> bytes:
    return pack_code.HEADER.pack(pack_code.MAGIC, len(sdram), len(itcm), 0, 0)


def code_like(rng: random.Random, size: int) -> bytes:
    """Repeats at all distances, literals, runs, and Thumb BL pairs for the branch filter."""
    out = bytearray(rng.randbytes(64))
    while len(out) < size:
        kind = rng.randrange(5)
        if kind == 0:
            out += rng.randbytes(rng.randrange(1, 40))
        elif kind == 1:
            out += bytes([rng.randrange(256)]) * rng.randrange(1, 600)
        elif kind == 2:
            out += struct.pack("<HH", 0xF000 | rng.randrange(0x800), 0xF800 | rng.randrange(0x800))
        else:
            start = rng.randrange(len(out))
            out += out[start:start + rng.randrange(2, 400)]
    return bytes(out[:size & ~3])


@pytest.mark.parametrize("sdram_size,itcm_size", [(4, 0), (32, 32), (5000, 1200), (300_000, 40_000)])
def test_the_pedal_unpacks_what_the_build_packs(unpack, sdram_size, itcm_size):
    rng = random.Random(sdram_size)
    sdram, itcm = code_like(rng, sdram_size), code_like(rng, itcm_size) if itcm_size else b""
    packed = pack_code.pack(b"image" + linked(sdram, itcm), sdram, itcm)
    assert packed.startswith(b"image")
    assert unpack(packed[5:], len(sdram) + len(itcm)) == sdram + itcm
    assert unpack(packed[5:], len(sdram) + len(itcm) - 1) is None              # no room


def test_damage_is_refused_and_stays_inside_the_output(unpack):
    rng = random.Random(7)
    sdram, itcm = code_like(rng, 20_000), code_like(rng, 4_000)
    raw, packed = sdram + itcm, pack_code.pack(linked(sdram, itcm), sdram, itcm)
    refused = 0
    for _ in range(3000):
        broken = bytearray(packed)
        for _ in range(rng.randrange(1, 4)):
            broken[rng.randrange(len(broken))] ^= 1 << rng.randrange(8)
        if rng.random() < 0.2:
            at = rng.randrange(20, len(broken))
            broken[at:] = b"\xff" * (len(broken) - at)                         # the rest was never written
        got = unpack(bytes(broken), len(raw))
        assert got is None or got == raw                                      # the end marker is not needed: then it is still right
        refused += got is None
    assert refused > 2900


def test_the_build_tool_refuses_an_image_without_the_header():
    with pytest.raises(ValueError, match="header"):
        pack_code.pack(b"\0" * 64, b"1234", b"")
    with pytest.raises(ValueError, match="header"):
        pack_code.pack(linked(b"12345678", b""), b"1234", b"")


def test_every_marker_the_app_looks_for_stays_readable():
    """features.py finds them in the update file: they belong to the section .markers, which is not compressed."""
    import re
    features = (Path(__file__).resolve().parents[1] / "src/gp100mods/features.py").read_text()
    script = (SOURCES / "linker/gp100_flexspi.ld").read_text()
    assert "KEEP(*(.rodata.gp100_*_marker))" in script
    assert script.index(".markers :") < script.index(".ram_function :") < script.index(".sdram_code :")
    code = "".join(p.read_text(encoding="utf-8", errors="replace") for p in SOURCES.rglob("*.c") if "tests" not in p.relative_to(SOURCES).parts)
    names = re.findall(r'b"(GP100-[A-Z0-9-]+)" in section0', features)
    assert len(names) >= 7
    for name in names:
        assert re.search(rf'const char gp100_\w+_marker\[\] = "{name}"', code), name
