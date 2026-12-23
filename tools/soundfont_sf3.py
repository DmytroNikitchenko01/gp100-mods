"""Make data/alphatab/GeneralUser-GS.sf3, the instruments of the tab player, from GeneralUser GS (S. Christian Collins, version 2.0.3).

usage: python tools/soundfont_sf3.py GeneralUser-GS.sf2 src/gp100mods/data/alphatab/GeneralUser-GS.sf3     (needs: pip install soundfile)

SF3 is SF2 with every sample as an Ogg Vorbis file of its own: in the sample headers `start` and `end` are then bytes in the sample chunk,
the loop points count from the start of the sample, and the type has the bit 0x10. One thing is changed: the
attenuations (generator 48) are multiplied by 0.4. Sound fonts are tuned for synthesizers that do this, like the first ones did; alphaTab
takes the number as it is, and distorted guitars came out 14 dB too quiet beside bass and drums."""
import io
import os
import struct
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile

COMPRESSION = .5                     # 0 = best sound, 1 = smallest
ATTENUATION, REAL = 48, .4
HEADER = struct.Struct("<20s5IBbHH")


def chunks(data: bytes):
    at = 0
    while at + 8 <= len(data):
        kind, size = data[at:at + 4], struct.unpack_from("<I", data, at + 4)[0]
        yield kind, data[at + 8:at + 8 + size]
        at += 8 + size + size % 2


def chunk(kind: bytes, data: bytes) -> bytes:
    return kind + struct.pack("<I", len(data)) + data + b"\0" * (len(data) % 2)


def vorbis(pcm: bytes, rate: int) -> bytes:
    out = io.BytesIO()
    soundfile.write(out, np.frombuffer(pcm, "<i2"), rate, format="OGG", subtype="VORBIS", compression_level=COMPRESSION)
    return out.getvalue()


def attenuations(generators: bytes) -> bytes:
    out = bytearray(generators)
    for at in range(0, len(out), 4):
        kind, amount = struct.unpack_from("<Hh", out, at)
        if kind == ATTENUATION:
            struct.pack_into("<h", out, at + 2, round(amount * REAL))
    return bytes(out)


def convert(sf2: bytes) -> bytes:
    lists = {body[:4]: list(chunks(body[4:])) for kind, body in chunks(sf2[12:]) if kind == b"LIST"}
    pcm = dict(lists[b"sdta"])[b"smpl"]
    headers = [HEADER.unpack_from(h, 0) for h in (dict(lists[b"pdta"])[b"shdr"][i:i + HEADER.size]
                                                  for i in range(0, len(dict(lists[b"pdta"])[b"shdr"]), HEADER.size))]
    *used, end = headers
    with ThreadPoolExecutor(max(1, (os.cpu_count() or 2) // 2)) as pool:
        coded = list(pool.map(lambda h: vorbis(pcm[2 * h[1]:2 * h[2]], h[5]), used))
    at, new = 0, b""
    for h, ogg in zip(used, coded):
        new += HEADER.pack(h[0], at, at + len(ogg), h[3] - h[1], h[4] - h[1], *h[5:9], h[9] | 0x10)
        at += len(ogg)
    info = [(k, struct.pack("<HH", 3, 1) if k == b"ifil" else d) for k, d in lists[b"INFO"]]
    data = [(k, new + HEADER.pack(*end) if k == b"shdr" else attenuations(d) if k in (b"pgen", b"igen") else d) for k, d in lists[b"pdta"]]
    body = b"sfbk"
    for name, parts in ((b"INFO", info), (b"sdta", [(b"smpl", b"".join(coded))]), (b"pdta", data)):
        body += chunk(b"LIST", name + b"".join(chunk(k, d) for k, d in parts))
    return chunk(b"RIFF", body)


if __name__ == "__main__":
    out = convert(Path(sys.argv[1]).read_bytes())
    Path(sys.argv[2]).write_bytes(out)
    print(f"{len(out) / 1e6:.1f} MB")
