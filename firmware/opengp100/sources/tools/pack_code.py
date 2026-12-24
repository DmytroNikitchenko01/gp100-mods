#!/usr/bin/env python3
"""Compress the code that runs from SDRAM and ITCM, and put it behind the rest of the flash image.

  pack_code.py ELF OBJCOPY IMAGE [--limit FLASH_OFFSET --base FLASH_OFFSET]

The linker script gives .sdram_code and .ram_function no place in the flash. It ends the image with .packed_code, a header with the
sizes of the two (board/packed_code.h); this script fills in the rest of the header and appends the stream, which
board/packed_code.c unpacks at every start. It unpacks the result again and compares before it writes anything."""

import argparse
import lzma
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path

HEADER = struct.Struct("<5I")           # gp100_packed_code_header_t
MAGIC = 0x4B50474F                      # GP100_PACKED_CODE_MAGIC
SECTIONS = (".sdram_code", ".ram_function")
# lc, lp and pb are fixed in the decoder. liblzma's other settings only decide how hard it looks for matches.
FILTERS = [{"id": lzma.FILTER_ARMTHUMB},
           {"id": lzma.FILTER_LZMA1, "dict_size": 1 << 20, "lc": 0, "lp": 1, "pb": 1, "mode": lzma.MODE_NORMAL,
            "nice_len": 273, "mf": lzma.MF_BT4, "depth": 1000}]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pack(image: bytes, sdram: bytes, itcm: bytes) -> bytes:
    """`image` ends with the header that the linker wrote -> the image with the stream behind it."""
    start = len(image) - HEADER.size
    require(start >= 0 and HEADER.unpack_from(image, start) == (MAGIC, len(sdram), len(itcm), 0, 0),
            "the image does not end with the header of .packed_code (linker/gp100_flexspi.ld)")
    raw = sdram + itcm
    stream = lzma.compress(raw, lzma.FORMAT_RAW, filters=FILTERS)
    packed = image[:start] + HEADER.pack(MAGIC, len(sdram), len(itcm), len(stream), zlib.crc32(raw)) + stream
    require(unpack(packed, start) == (sdram, itcm), "the packed code does not unpack to the original")
    return packed


def unpack(image: bytes, start: int):
    """-> (.sdram_code, .ram_function) of the header at `start`."""
    magic, sdram_size, itcm_size, size, crc = HEADER.unpack_from(image, start)
    require(magic == MAGIC, "no packed code here")
    stream = image[start + HEADER.size:start + HEADER.size + size]
    raw = lzma.decompress(stream, lzma.FORMAT_RAW, filters=FILTERS)
    require(len(raw) == sdram_size + itcm_size and zlib.crc32(raw) == crc, "the packed code is damaged")
    return raw[:sdram_size], raw[sdram_size:]


def read_sections(elf: Path, objcopy: str):
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "section.bin"

        def copy(*options):
            out.unlink(missing_ok=True)
            subprocess.run([objcopy, "-O", "binary", *options, str(elf), str(out)], check=True)
            return out.read_bytes()

        parts = [copy(f"--only-section={name}") for name in SECTIONS]
        return copy("--gap-fill=0xff", *(f"--remove-section={name}" for name in SECTIONS)), *parts


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("elf", type=Path)
    parser.add_argument("objcopy")
    parser.add_argument("image", type=Path)
    parser.add_argument("--base", type=lambda x: int(x, 0), required=True, help="flash offset of the image's first byte")
    parser.add_argument("--limit", type=lambda x: int(x, 0), required=True, help="flash offset the image must stay below")
    args = parser.parse_args()
    try:
        image, sdram, itcm = read_sections(args.elf, args.objcopy)
        packed = pack(image, sdram, itcm)
        free = args.limit - args.base - len(packed)
        require(free >= 0, f"the application image overlaps the factory audio by {-free} bytes")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"pack_code: {error}\n")
    temporary = args.image.with_name(args.image.name + ".tmp")
    temporary.write_bytes(packed)
    temporary.replace(args.image)
    raw = len(sdram) + len(itcm)
    print(f"Packed {raw} bytes of code into {len(packed) - len(image)}; {free} bytes of flash left for code")


if __name__ == "__main__":
    main()
