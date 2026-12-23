"""Make data/alphatab/band.sf3: the guitars, the bass and the drums that data/alphatab/band.js plays when a song has distorted guitars.

usage: python tools/band_font.py SAMPLES src/gp100mods/data/alphatab/band.sf3        (needs: pip install numpy scipy soundfile)

SAMPLES holds three folders with files named like in their sources, "/" in a path written as "__":
  g/  sfzinstruments/karoryfer.black-and-green-guitars (CC0): Samples/<black|green>/<ord|stac>, loud strokes
  b/  sfzinstruments/karoryfer.black-and-blue-basses (CC0): Samples/darkblack/<reg|stac>, loud strokes
  m/  sfzinstruments/DrumGizmo.MuldjordKit (CC BY 4.0, Lars Muldjord): Samples, one file per microphone

The strings stay clean, for the amplifiers are in band.js. The drums are mixed here from their microphones. What a sound font has no word for is
said with the velocity: SLOTS strokes of the same note, 21 steps each; for strings 0-2 are open strokes and 3-5 muted ones."""
import re
import struct
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile
from scipy.signal import lfilter

sys.path.insert(0, str(Path(__file__).parent))
from soundfont_sf3 import HEADER, chunk, vorbis  # noqa: E402

RATE, SLOTS, STEP = 44100, 6, 21
NAMES = dict(c=0, db=1, d=2, eb=3, e=4, f=5, gb=6, g=7, ab=8, a=9, bb=10, b=11)
GUITAR, BASS, DRUMS = (1, 30), (1, 34), (128, 119)               # bank, program
# drum: [strokes (the loudest ones)], seconds, General MIDI keys, level
KIT = {"KdrumL": (5, .55, (35, 36), 1.0), "Snare": (6, .8, (38, 40, 39), 1.0), "SnareRest": (3, .4, (37,), .6), "HihatClosed": (5, .35, (42, 44), .42),
       "HihatOpen": (4, 1.1, (46,), .5), "CrashL": (2, 3.6, (49, 55), .62), "CrashR": (2, 3.6, (57,), .62), "China": (2, 2.8, (52,), .6),
       "RideL": (3, 2.6, (51, 59), .42), "RideLBell": (2, 2.6, (53, 56), .5), "Tom1": (2, 1.1, (48, 50), .85), "Tom2": (2, 1.1, (45, 47), .85),
       "Tom3": (2, 1.3, (43,), .9), "Tom4": (2, 1.4, (41,), .9)}
CLOSE = {"KdrumL": ("KdrumL", 0), "Snare": ("Snare_top", 0), "SnareRest": ("Snare_top", 0), "HihatClosed": ("Hihat", -.35), "HihatOpen": ("Hihat", -.35),
         "RideL": ("RideL", .3), "RideLBell": ("RideL", .3), "Tom1": ("Tom1", -.4), "Tom2": ("Tom2", -.1), "Tom3": ("Tom3", .25), "Tom4": ("Tom4", .5)}


def eq(x, kind, f, q=.707, db=0.0):
    w, A = 2 * np.pi * f / RATE, 10 ** (db / 40)
    c, al = np.cos(w), np.sin(w) / (2 * q)
    if kind == "high":
        b, a = [(1 + c) / 2, -1 - c, (1 + c) / 2], [1 + al, -2 * c, 1 - al]
    elif kind == "low":
        b, a = [(1 - c) / 2, 1 - c, (1 - c) / 2], [1 + al, -2 * c, 1 - al]
    elif kind == "shelf":                                               # high shelf
        s = 2 * np.sqrt(A) * al
        b = [A * (A + 1 + (A - 1) * c + s), -2 * A * (A - 1 + (A + 1) * c), A * (A + 1 + (A - 1) * c - s)]
        a = [A + 1 - (A - 1) * c + s, 2 * (A - 1 - (A + 1) * c), A + 1 - (A - 1) * c - s]
    else:
        b, a = [1 + al * A, -2 * c, 1 - al * A], [1 + al / A, -2 * c, 1 - al / A]
    return lfilter(np.array(b) / a[0], np.array(a) / a[0], x)


def read(path):
    x, rate = soundfile.read(path, always_2d=True)
    assert rate == RATE, path
    return x.mean(1)


def onset(x) -> int:
    e = np.abs(x)
    return max(0, int(np.argmax(e > .12 * e.max())) - 60)


def cut(x, seconds, fade=.3):
    x = x[:int(seconds * RATE)].copy()
    n = max(1, int(len(x) * fade))
    x[-n:] *= np.cos(np.linspace(0, np.pi / 2, n)) ** 2
    x[:24] *= np.linspace(0, 1, 24)
    return x


def pitch_of(name: str) -> int:
    m = re.search(r"_([a-g]b?)(\d)_", name)
    return 12 * int(m[2]) + NAMES[m[1]]


def squash(x, ms=8, power=.5):
    """A fast compressor: the level to the power of `power`."""
    k = np.exp(-1 / (ms * RATE / 1000))
    level = np.sqrt(lfilter([1 - k], [1, -k], x * x) + 1e-7)
    return x * level ** (power - 1)


# ---- strings
def strings(folder: Path, source: str, open_: str, muted: str, seconds: float, pan: float, name: str) -> list:
    found, zones = defaultdict(dict), []
    for f in folder.glob(f"{source}__*.wav"):
        kind = f.name.split("__")[1]
        if kind in (open_, muted):
            found[pitch_of(f.name)][kind, int(re.search(r"rr(\d)", f.name)[1])] = f
    keys = sorted(k for k, v in found.items() if (open_, 1) in v)
    for i, key in enumerate(keys):
        low, high = 0 if i == 0 else (keys[i - 1] + key) // 2 + 1, 127 if i == len(keys) - 1 else (key + keys[i + 1]) // 2
        for slot in range(SLOTS):
            kind = open_ if slot < 3 or (muted, 1) not in found[key] else muted
            f = found[key].get((kind, slot % 3 + 1))
            if f is None:
                continue
            x = read(f)
            x = x[onset(x):]
            x = eq(cut(x, seconds if kind == open_ else .55), "high", 30)
            x *= .11 / np.sqrt((x[int(.03 * RATE):int(.3 * RATE)] ** 2).mean())            # every note is as strong as the next
            peak = np.abs(x).max()
            x = np.tanh(x / .9) * .9 if peak > .9 else x
            zones.append(dict(name=f"{name}{key}{'om'[slot > 2]}{slot % 3}", x=x, low=low, high=high, slot=slot, root=key, pan=pan, release=.06))
    return zones


# ---- drums: a small mixing desk
def drum(folder: Path, name: str) -> list:
    count, seconds, _keys, level = KIT[name]
    close = CLOSE.get(name)
    files = defaultdict(dict)
    for f in folder.glob(f"{name}__*.flac"):
        n, _, mic = f.stem.split("__")[1].split("-")
        files[int(n)][mic] = f
    loud = sorted(files, key=lambda n: -np.abs(read(files[n][close[0] if close else "OHL"])).max())[:count]
    out = []
    for n in loud:
        mics = {m: read(f) for m, f in files[n].items()}
        start = onset(mics[close[0]] if close else mics["OHL"])
        size = int(seconds * RATE)
        mic = {m: np.pad(x[start:start + size], (0, max(0, size - len(x[start:start + size])))) for m, x in mics.items()}
        over, room = np.stack([mic["OHL"], mic["OHR"]]), np.stack([mic["AmbL"], mic["AmbR"]])
        late = int(.009 * RATE)                                          # the overheads hang a meter or two away: in time with the close microphone
        if close:
            shift = max(range(0, late), key=lambda k: abs(np.dot(mic[close[0]][:3000], over.sum(0)[k:k + 3000])))
            over = np.roll(over, -shift, 1)
            if np.dot(mic[close[0]][:3000], over.sum(0)[:3000]) < 0:
                over = -over
        room = np.stack([squash(eq(r, "high", 90), 15, .45) for r in room]) * .3
        body = np.zeros(size)
        if name == "KdrumL":
            k = mic["KdrumL"]
            k = eq(eq(eq(eq(k, "high", 32), "peak", 62, 1.1, 6), "peak", 330, .8, -11), "peak", 4200, .9, 13)
            body = np.tanh(k / np.abs(k).max() * 2.0)
            over, room, mix = np.stack([eq(o, "high", 300) for o in over]), room, (1.0, .5, .10)
        elif name in ("Snare", "SnareRest"):
            s = mic["Snare_top"] / np.abs(mic["Snare_top"]).max() - .55 * mic["Snare_bottom"] / np.abs(mic["Snare_bottom"]).max()
            s = eq(eq(eq(eq(s, "high", 95), "peak", 190, 1.2, 0), "peak", 520, 1.0, -6), "shelf", 4500, .7, 6)
            body = np.tanh(s / np.abs(s).max() * 2.2)
            over, mix = np.stack([eq(o, "high", 250) for o in over]), (.85, .7, .30)
        elif name.startswith("Tom"):
            t = mic[close[0]]
            t = eq(eq(eq(eq(t, "high", 55), "peak", 105, 1.0, 5), "peak", 420, .8, -9), "peak", 4500, .8, 8)
            body = np.tanh(t / np.abs(t).max() * 1.8) * np.exp(-np.arange(size) / RATE * 2.2)
            over, mix = np.stack([eq(o, "high", 200) for o in over]), (.85, .5, .2)
        else:
            if close:
                body = eq(mic[close[0]], "high", 420)
                body = body / np.abs(body).max()
            over, mix = np.stack([eq(eq(o, "high", 350), "shelf", 7000, .7, 4) for o in over]), (.35 if close else 0, .8, .12)
        over = over / np.abs(over).max()
        room = room / np.abs(room).max()
        p = close[1] if close else 0
        both = np.stack([body * np.cos((p + 1) * np.pi / 4), body * np.sin((p + 1) * np.pi / 4)]) * 1.414 * mix[0] + over * mix[1] + room * mix[2]
        both *= level * .8 / np.abs(both).max()
        out.append([cut(c, seconds, .5) for c in both])
    return out


def kit(folder: Path) -> list:
    zones = []
    with ThreadPoolExecutor(4) as pool:
        for name, hits in zip(KIT, pool.map(lambda n: drum(folder, n), KIT)):
            for slot in range(SLOTS):
                hit = slot % len(hits)
                for side, pan in ((0, -.5), (1, .5)):
                    for key in KIT[name][2]:
                        zones.append(dict(name=f"{name[:12]}{hit}{'LR'[side]}", x=hits[hit][side], low=key, high=key, slot=slot, root=key, pan=pan, release=1.5,
                                          group=1 if name.startswith("Hihat") else 0))
    return zones


# ---- the file
def font(presets: list) -> bytes:
    """presets: (name, bank, program, zones)"""
    samples, number = [], {}
    for _n, _b, _p, zones in presets:
        for z in zones:
            if z["name"] not in number:
                number[z["name"]] = len(samples)
                samples.append(z)
    with ThreadPoolExecutor(6) as pool:
        coded = list(pool.map(lambda z: vorbis(np.round(np.clip(z["x"], -1, 1) * 32767).astype("<i2").tobytes(), RATE), samples))
    coded[-1] += b"\0" * (sum(map(len, coded)) % 2)                      # alphaTab does not skip the byte that fills up an odd chunk
    headers, at = b"", 0
    for z, c in zip(samples, coded):
        headers += HEADER.pack(z["name"].encode()[:19], at, at + len(c), 0, 0, RATE, 0 if z["low"] == z["high"] else z["root"], 0, 0, 1 | 0x10)
        at += len(c)
    headers += HEADER.pack(b"EOS", 0, 0, 0, 0, 0, 0, 0, 0, 0)
    amount = lambda kind, v: struct.pack("<Hh", kind, v)
    phdr = pbag = pgen = inst = ibag = igen = b""
    for i, (name, bank, program, zones) in enumerate(presets):
        phdr += struct.pack("<20sHHHIII", name.encode(), program, bank, len(pbag) // 4, 0, 0, 0)
        pbag += struct.pack("<HH", len(pgen) // 4, 0)
        pgen += amount(41, i)
        inst += struct.pack("<20sH", name.encode(), len(ibag) // 4)
        for z in zones:
            ibag += struct.pack("<HH", len(igen) // 4, 0)
            igen += struct.pack("<HBB", 43, z["low"], z["high"]) + struct.pack("<HBB", 44, z["slot"] * STEP + 1, (z["slot"] + 1) * STEP)
            igen += amount(17, round(z["pan"] * 1000)) + amount(38, round(1200 * np.log2(z["release"]))) + amount(58, z["root"])
            if z.get("group"):
                igen += amount(57, z["group"])
            igen += amount(53, number[z["name"]])
    phdr += struct.pack("<20sHHHIII", b"EOP", 0, 0, len(pbag) // 4, 0, 0, 0)
    pbag, inst, ibag = pbag + struct.pack("<HH", len(pgen) // 4, 0), inst + struct.pack("<20sH", b"EOI", len(ibag) // 4), ibag + struct.pack("<HH", len(igen) // 4, 0)
    text = lambda s: s.encode() + b"\0" * (2 - len(s) % 2)
    info = [(b"ifil", struct.pack("<HH", 3, 1)), (b"isng", text("EMU8000")), (b"INAM", text("OpenGP100 band")),
            (b"ICMT", text("Guitars and bass: Karoryfer (CC0). Drums: MuldjordKit by Lars Muldjord (CC BY 4.0), mixed."))]
    none = b"\0" * 10
    pdta = [(b"phdr", phdr), (b"pbag", pbag), (b"pmod", none), (b"pgen", pgen + b"\0" * 4), (b"inst", inst), (b"ibag", ibag), (b"imod", none),
            (b"igen", igen + b"\0" * 4), (b"shdr", headers)]
    body = b"sfbk"
    for name, parts in ((b"INFO", info), (b"sdta", [(b"smpl", b"".join(coded))]), (b"pdta", pdta)):
        body += chunk(b"LIST", name + b"".join(chunk(k, d) for k, d in parts))
    return chunk(b"RIFF", body)


if __name__ == "__main__":
    source, target = Path(sys.argv[1]), Path(sys.argv[2])
    guitars = strings(source / "g", "black", "ord", "stac", 4.5, -.5, "B") + strings(source / "g", "green", "ord", "stac", 4.5, .5, "G")
    bass = strings(source / "b", "darkblack", "reg", "stac", 4.0, 0, "D")
    data = font([("Guitars", *GUITAR, guitars), ("Bass", *BASS, bass), ("Drums", *DRUMS, kit(source / "m"))])
    target.write_bytes(data)
    print(f"{len(data) / 1e6:.1f} MB; {len(guitars)} guitar, {len(bass)} bass zones")
