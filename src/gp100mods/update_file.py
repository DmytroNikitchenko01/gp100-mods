"""Edit an OpenGP100 update file (the .bin the official GP-100 app installs): replace the boot animation area in
section 0 and re-seal the FRMW container. Pure Python, no build tools."""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from . import drums as D, features, frmw, presets as P, screen_themes
from .bootanim import format as F
from .i18n import tr

SLOT_BASE = 0x80000
AREA_REL = F.FLASH_OFFSET - SLOT_BASE            # offset of the animation area inside section 0
SEC0_SIZE = 0x29FAEC                             # section 0 of Valeton's V2.1 file; OpenGP100's own update files keep this size
SCHEMA_MAGIC = b"OGPSCHM1"                       # OpenGP100's user-data schema tag: the last 12 bytes of section 0
SCHEMA_BYTES = 12                                # (see sources/tools/pack_stock_update.py); its USB updater requires it


def split_schema(section0: bytes) -> tuple:
    """-> (section 0 without the schema tag, the tag), the tag being b"" if the build has none."""
    if section0[-SCHEMA_BYTES:-4] == SCHEMA_MAGIC:
        return section0[:-SCHEMA_BYTES], section0[-SCHEMA_BYTES:]
    return section0, b""


@dataclass
class Info:
    ok: bool
    message: str
    supports_animation: bool = False
    supports_flags: bool = False
    flags: int = 0
    has_custom_animation: bool = False
    frames: int = 0
    total_ms: int = 0
    area_bytes_used: int = 0
    presets: int = 0
    version: str | None = None          # of the firmware in it, None = the file does not say


def _sections(data: bytes):
    r = frmw.parse(data)
    return r, [(s["file_offset"], s["size"]) for s in r["sections"]]


def inspect(path) -> Info:
    data = Path(path).read_bytes()
    if data[:4] != b"FRMW" or len(data) < 0x100:
        return Info(False, tr("This is not a GP-100 firmware update file (it should start with 'FRMW')."))
    try:
        r, secs = _sections(data)
    except Exception as e:                       # noqa: BLE001
        return Info(False, tr("not a firmware update file ({error})", error=e))
    if not r["ok"]:
        bad = [c["check"] for c in r["checks"] if not c["ok"]]
        return Info(False, tr("firmware checks failed: {checks}", checks=", ".join(bad)))
    off, size = secs[0]
    s0 = data[off:off + size]
    if len(s0) < AREA_REL + F.HEADER_BYTES or s0[AREA_REL:AREA_REL + 4] != F.MAGIC:
        return Info(True, tr("valid update file, but this firmware has no boot-animation area "
                             "(build it with the boot-animation patch)"))
    try:
        anim = F.parse_area(s0[AREA_REL:])
    except ValueError as e:
        return Info(True, tr("boot-animation area is damaged ({error})", error=e), supports_animation=True)
    n = len(anim.frames)
    fl = features.read(s0)
    used = len(F.build_area(anim)) if n else F.HEADER_BYTES
    block = s0[AREA_REL + _round_up(used):]
    try:
        count = len(P.parse_block(block))
    except ValueError:
        count = 0
    return Info(True, "ready", True, fl is not None, fl or 0, n > 0, n, anim.total_ms, len(F.build_area(anim)) if n else 0, count,
                features.firmware_version(s0))


def _round_up(n: int) -> int:
    return (n + 0xFFF) & ~0xFFF


def area_needed(animation_bytes: int, presets: int) -> int:
    """How much of the F.AREA_BYTES a boot animation (its bytes in the file, 0 = the built-in logo) and that many presets take together:
    the presets start at the next 4 KiB behind the animation. More than there is: `compose` refuses them."""
    return _round_up(max(animation_bytes, F.HEADER_BYTES)) + P.HEADER_BYTES + presets * P.RECORD_SIZE


def _seal(data: bytes, sections: list) -> bytes:
    off, table = 0x20, b""
    for sec in sections:
        table += struct.pack("<II", off, len(sec)); off += len(sec)
    body = table + b"".join(sections)
    head = bytearray(data[:frmw.HEADER_SIZE])
    struct.pack_into("<I", head, 4, len(body))
    head[0x0E] = sum(body) & 0xFF
    out = bytes(head) + body
    if not frmw.parse(out)["ok"]:
        raise RuntimeError(tr("internal error: result fails the firmware checks"))
    return out


def compose(section0: bytes, valeton, anim: F.Animation | None = None, patches=(), flags: int | None = None, fills=(), presets=(),
            drums=None, theme: str | None = None) -> bytes:
    """OpenGP100 section 0 (as bundled) + the user's verified Valeton parts + switch patches + boot animation
    (None = built-in logo) -> a complete update file for the GP-100 app.

    `valeton` is a gp100mods.valeton.Parts (container header + official sections 1-3).
    fills: Valeton-derived regions to restore from the user's verified official file (bundle.Fill); each result is checked
    against its SHA-256, so a wrong or damaged official file can never produce a firmware.
    flags: feature flags to store in the firmware (None = leave the block as bundled); needs a firmware that has the block.
    theme: a screen theme (an id of screen_themes.THEMES); None or the default one = the firmware's own colors.
    presets: preset records (presets.Preset.record bytes, None = leave the slot empty), slot P01 first. They are stored after the
    boot animation (see docs/opengp100-port.md) and shown in a slot until something is saved there.
    drums: a drums.Kit (our own drum samples). Its sample bank is written over the firmware's drum-sample region, which is then no
    longer restored from the official file. The rhythm patterns are always Valeton's (restored from `fills`); None = Valeton's
    drum samples too.
    patches: iterable of {"offset", "old", "new"} relative to section 0. Each patch is refused unless the bytes there are
    exactly `old` (or already `new`), so a patch can only ever be applied to the build it was written for."""
    body, schema = split_schema(bytes(section0))                      # the tag goes back at the very end
    sec0 = bytearray(body)
    if len(sec0) < AREA_REL + F.HEADER_BYTES or bytes(sec0[AREA_REL:AREA_REL + 4]) != F.MAGIC:
        raise ValueError(tr("this firmware has no boot-animation area"))
    area = F.build_area(anim) if anim and anim.frames else F.empty_area()
    area += b"\xff" * (-len(area) % 4)
    if drums is not None:
        f = {x.name: x for x in fills}.get("drum samples")
        if f is None or f.length != D.SAMPLE_BANK_SIZE or len(drums.samples) != D.SAMPLE_BANK_SIZE:
            raise ValueError(tr("this firmware version cannot take a custom drum kit"))
        D.verify(drums.samples)
        sec0[f.dest:f.dest + f.length] = drums.samples
        fills = [x for x in fills if x.name != "drum samples"]
    if fills:
        import hashlib
        official = valeton.section0 if getattr(valeton, "file", b"") else b""
        if not official:
            raise ValueError(tr("the official Valeton firmware is needed to build this version"))
        for f in fills:
            region = bytearray(official[f.source:f.source + f.length])
            for off, data in f.patch:
                region[off:off + len(data)] = data
            if len(region) != f.length or hashlib.sha256(region).hexdigest() != f.sha256:
                raise ValueError(tr("the official firmware does not match what {part} needs", part=tr(f.name)))
            sec0[f.dest:f.dest + f.length] = region
    if flags is not None:
        if not features.supports(bytes(sec0)):
            raise ValueError(tr("this firmware version has no feature switches"))
        sec0[features.REL:features.REL + features.BLOCK_BYTES] = features.build_block(flags)
    if theme is not None and theme != screen_themes.DEFAULT:
        if not (features.supports(bytes(sec0)) and features.supports_screen_theme(bytes(sec0))):
            raise ValueError(tr("this firmware version has no screen themes"))
        sec0[features.REL + features.THEME_OFFSET:features.REL + features.BLOCK_BYTES] = screen_themes.block_for(theme)
    for p in patches:
        o, old, new = p["offset"], p["old"], p["new"]
        if o + len(old) > AREA_REL:
            raise ValueError("a patch may not touch the boot-animation area")
        if o < features.REL + features.BLOCK_BYTES and o + len(old) > features.REL:
            raise ValueError("a patch may not touch the feature-flags block")
        here = bytes(sec0[o:o + len(old)])
        if here == new:
            continue
        if here != old:
            raise ValueError(tr("patch at {address} does not match this firmware build; refusing to apply it", address=f"0x{o:x}"))
        sec0[o:o + len(new)] = new
    area += b"\xff" * (_round_up(len(area)) - len(area))              # the preset block starts on a 4 KiB boundary
    area += P.build_block(presets)                                  # always present, so stale presets of an older install never show
    if len(area) > F.AREA_BYTES:
        raise ValueError(tr("the boot animation and the presets do not fit together; use a shorter animation or fewer presets"))
    sec0 = bytes(sec0[:AREA_REL]) + area
    sec0 += b"\xff" * (SEC0_SIZE - len(schema) - len(sec0)) + schema   # erased flash, as in OpenGP100's own update file
    return _seal(valeton.header, [sec0, *valeton.sections])


def section0_of(update_file_bytes: bytes) -> bytes:
    """Developer helper: section 0 of a complete update file."""
    r, secs = _sections(update_file_bytes)
    o, s = secs[0]
    return update_file_bytes[o:o + s]


def write_animation(src, dst, anim: F.Animation | None) -> None:
    """Developer helper: write `dst` = the complete update file `src` with its boot animation replaced."""
    from .valeton import Parts
    if Path(src).resolve() == Path(dst).resolve():
        raise ValueError("choose a different output file; the original is never overwritten")
    info = inspect(src)
    if not info.supports_animation:
        raise ValueError(info.message)
    data = Path(src).read_bytes()
    r, secs = _sections(data)
    parts = Parts(data[:frmw.HEADER_SIZE], tuple(data[o:o + s] for o, s in secs[1:4]))
    Path(dst).write_bytes(compose(section0_of(data), parts, anim))
