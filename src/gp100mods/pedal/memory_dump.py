"""Read the pedal's memory over USB into a .zip: the SPI flash and, if asked, the live RAM.

Firmware command MEMORY_READ (0x12002106, app/user_data_transfer.c): read only, any time. The request holds an address
(u32, nibble-encoded); the reply is status, the address, then 128 bytes. At a 4 KB boundary a block that holds one byte
value throughout (erased flash, cleared RAM) answers BLANK + that byte instead, so blank space costs one question per 4 KB.
The pedal reads only the regions its MPU opens (see REGIONS); anything else is refused. Firmware without the command does
not answer.

The .zip holds one raw .bin per region (byte 0 = the region's first address) and dump.json (format 1): when, which pedal,
and per region its address, size and sha256, or why it was skipped. RAM is read while the pedal runs, so it is a moving
snapshot; the flash only changes when the pedal saves something.
"""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone

from gp100mods.i18n import tr

MEMORY_READ = 0x12002106
CHUNK = 128
BLOCK = 4096
OK, BLANK = 1, 5
FORMAT = 1
EXTENSION = ".zip"


@dataclass(frozen=True)
class Region:
    name: str
    address: int
    size: int
    what: str


REGIONS = (
    Region("flash", 0x60000000, 0x00800000, "SPI flash, 8 MB: boot, firmware, sounds, presets, settings"),
    Region("itcm", 0x00000000, 0x00020000, "ITCM, 128 KB: fast code"),
    Region("dtcm", 0x20000000, 0x00020000, "DTCM, 128 KB: fast data, stack"),
    Region("ocram", 0x20200000, 0x00040000, "OCRAM, 256 KB: USB/audio buffers, NAM network"),
    Region("sdram", 0x80000000, 0x02000000, "SDRAM, 32 MB: effect tables, delay/reverb memory, looper"),
)
BY_NAME = {r.name: r for r in REGIONS}
FLASH_ONLY = ("flash",)
EVERYTHING = tuple(r.name for r in REGIONS)


class Refused(Exception):
    """The pedal does not read this address (for example the sim has no TCM)."""


def _encode(data: bytes) -> bytes:
    return bytes(x for b in data for x in (b >> 4, b & 15))


def _decode(data: bytes) -> bytes:
    if len(data) % 2 or any(b > 15 for b in data):
        raise ValueError("Invalid memory reply.")
    return bytes(hi << 4 | lo for hi, lo in zip(data[::2], data[1::2]))


def read_chunk(transport, address: int):
    """(data, None) for 128 bytes, or (None, fill) for a whole blank 4 KB block. `transport` is the Editor's (raw_exchange)."""
    token = _encode(address.to_bytes(4, "little"))
    reply = transport.raw_exchange(MEMORY_READ, 0x12, token)          # TimeoutError: no answer (see dump())
    if reply[:1] == b"\x00":
        raise Refused(f"0x{address:08x}")
    if len(reply) < 9 or reply[1:9] != token:
        raise ValueError("The pedal answered for another address.")
    if reply[0] == BLANK and len(reply) == 11 and address % BLOCK == 0:
        return None, _decode(reply[9:11])[0]
    if reply[0] != OK or len(reply) != 9 + 2 * CHUNK:
        raise ValueError("Invalid memory reply.")
    return _decode(reply[9:]), None


def read_region(transport, region: Region, progress=lambda done, total: None, cancelled=lambda: False) -> bytes:
    out = bytearray(region.size)
    blocks = region.size // BLOCK
    for b in range(blocks):
        if cancelled():
            raise Cancelled()
        base = region.address + b * BLOCK
        data, fill = read_chunk(transport, base)
        if data is None:
            out[b * BLOCK:(b + 1) * BLOCK] = bytes([fill]) * BLOCK
        else:
            out[b * BLOCK:b * BLOCK + CHUNK] = data
            for offset in range(CHUNK, BLOCK, CHUNK):
                data, _ = read_chunk(transport, base + offset)
                out[b * BLOCK + offset:b * BLOCK + offset + CHUNK] = data
        progress(b + 1, blocks)
    return bytes(out)


class Cancelled(Exception):
    pass


def dump(transport, names, pedal: str = "", progress=lambda text, fraction: None, cancelled=lambda: False) -> bytes:
    """The .zip as bytes. progress(text, 0..1) over all regions (weighted by size). Skips (and records) a region the pedal
    refuses at its first address."""
    regions = [BY_NAME[n] for n in names]
    try:
        read_chunk(transport, REGIONS[0].address)                       # every OpenGP100 that has the command reads flash
    except TimeoutError as error:
        raise ValueError(tr("The pedal did not answer the memory read. Update the pedal's firmware (Firmware → Update pedal).")) from error
    total = sum(r.size for r in regions)
    done_before = 0
    files, meta = {}, []
    for region in regions:
        def step(done, blocks, region=region, before=done_before):
            progress(f"Reading {region.name if region.name == 'flash' else region.name.upper()}",
                     (before + region.size * done / blocks) / total)
        try:
            data = read_region(transport, region, step, cancelled)
        except Refused:
            meta.append({"name": region.name, "address": f"0x{region.address:08x}", "skipped": "refused by the pedal"})
        else:
            files[f"{region.name}.bin"] = data
            meta.append({"name": region.name, "file": f"{region.name}.bin", "address": f"0x{region.address:08x}",
                         "size": region.size, "sha256": hashlib.sha256(data).hexdigest()})
        done_before += region.size
    info = {"format": FORMAT, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "pedal": pedal, "regions": meta,
            "note": "RAM regions are read while the pedal runs (a moving snapshot)."}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("dump.json", json.dumps(info, indent=2) + "\n")
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def open_dump(path) -> dict:
    """{region name: bytes} plus "dump.json" (a dict). For tests and tools."""
    with zipfile.ZipFile(path) as z:
        info = json.loads(z.read("dump.json"))
        require_format(info)
        return {"dump.json": info, **{r["name"]: z.read(r["file"]) for r in info["regions"] if "file" in r}}


def require_format(info):
    if info.get("format") != FORMAT:
        raise ValueError(f"Unsupported memory dump format {info.get('format')!r}")
