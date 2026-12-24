#!/usr/bin/env python3
"""What a firmware build puts into each memory, and how much room is left: the record in docs/memory.md.

  python memreport.py 0.12.0                    # print it for $GP100_DEPS/release-0.12.0 (opengp100-build --workdir)
  python memreport.py 0.12.0 --write            # and put it into docs/memory.md: a row of the history, the lists of the newest
  python memreport.py wip --build DIR --vs 0.12.0   # any build with gp100_stock_slot.elf and .map in DIR; what changed

Reads the .elf with the toolchain's objdump and nm, the .map for the file a symbol comes from, and, since the code of the SDRAM and the
ITCM is compressed in the flash (tools/pack_code.py), its size there from gp100_stock_slot_payload.bin. Every number is the build's,
none is measured on the pedal. The limits come from linker/gp100_flexspi.ld; a change there needs a change in REGIONS."""
import argparse
import bisect
import re
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DEPS, REPO, TOOLCHAIN  # noqa: E402

DOC = REPO / "docs/memory.md"
CODE_START, CODE_END = 0x60080000, 0x60133DDC          # the slot of the main firmware up to Valeton's drum samples
PAYLOAD_START = CODE_START + 0x20                      # gp100_stock_slot_payload.bin: the slot without its header
# name, start, end, what it is for
REGIONS = (
    ("ITCM", 0x00000000, 0x00020000, "code that runs in every audio block"),
    ("DTCM", 0x20000000, 0x20020000, "data of the audio engine, stack"),
    ("OCRAM cached", 0x20210000, 0x20240000, "NAM's network"),
    ("OCRAM for DMA", 0x20200000, 0x20210000, "audio and USB buffers, no cache"),
    ("SDRAM", 0x80000000, 0x82000000, "everything else"),
)
COLUMNS = ("Flash for code",) + tuple(r[0] for r in REGIONS)
MEANING = {
    "s_looperStorage": "the looper's recording", "s_monoOverdubBackup": "the looper's undo while overdubbing",
    "effect state": "pool for the effects of the current preset", "s_image": "a backup or restore of the user data on its way",
    "s_effectProcessors": "one processor for each of the 32 places of a chain", "s_core": "NAM: ring buffers and the 48 kHz converter",
    "s_transferPixels": "a picture on its way to the panel", "s_renderPixels": "the picture being drawn",
    "s_packedPixels": "the picture the panel shows", "s_sysexSession": "live edit", "s_firstCabinet": "the first cabinet of a chain",
    "s_weights": "NAM: the weights of the loaded capture", "stack": "", "heap": "", "s_bootAnimScratch": "the boot animation",
    "s_tunerPitch": "the tuner", "s_midiStream": "USB MIDI", "s_stage": "NAM: a capture on its way into the flash",
    "code of the effects and the core": "unpacked from the flash at the start; all effects, played or not",
    "s_flashWorkspace": "a flash sector being rewritten",
}


def run(*cmd) -> str:
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=True, check=True).stdout


def objects(map_file: Path):
    """-> sorted [(address, object file)] of the input sections in the link map."""
    text = map_file.read_text(errors="replace").split("Linker script and memory map", 1)[1]
    found = []
    for m in re.finditer(r"^ \.?[\w.$*]*\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)\s+(\S+)$", text, re.M):
        if int(m[2], 16) and not m[0].lstrip().startswith((".debug", ".comment", ".ARM.attr")):
            name = re.search(r"\((\S+?)\.obj\)$", m[3]) or re.search(r"([^/]+?)\.obj$", m[3])
            found.append((int(m[1], 16), name[1] if name else Path(m[3]).name))
    return sorted(found)


def measure(build: Path) -> dict:
    elf, map_file = build / "gp100_stock_slot.elf", build / "gp100_stock_slot.map"
    sections = {}
    for m in re.finditer(r"^\s*\d+ (\S+)\s+([0-9a-f]{8})\s+([0-9a-f]{8})\s+([0-9a-f]{8})", run(TOOLCHAIN + "objdump", "-h", elf), re.M):
        if not m[1].startswith((".debug", ".comment", ".ARM.attr")) and int(m[2], 16):
            sections[m[1]] = tuple(int(x, 16) for x in m.groups()[1:])                  # size, address, load address
    noload = (".ncache", ".ocram_cached", ".bss", ".sdram_bss", ".sdram_noinit", ".heap", ".stack")
    packed = 0
    if ".packed_code" in sections:                      # its header is the last thing the linker places; the stream follows it
        size, address, _ = sections[".packed_code"]
        payload = (build / "gp100_stock_slot_payload.bin").read_bytes()
        packed = size + struct.unpack_from("<I", payload, address - PAYLOAD_START + 12)[0]
        if address - PAYLOAD_START + packed != len(payload):
            sys.exit(f"{build}: gp100_stock_slot_payload.bin does not belong to the .elf")
        code_end = address + packed
    else:                                               # up to 0.17.0: copies of both, not compressed
        code_end = max(load + size for name, (size, _, load) in sections.items() if name not in noload)
    free = {"Flash for code": CODE_END - code_end}
    total = {"Flash for code": CODE_END - CODE_START}
    parts = {name: [] for name in COLUMNS}
    for name, start, end, _ in REGIONS:
        used = [a + s for s, a, _ in sections.values() if start <= a < end]
        free[name], total[name] = end - max(used, default=start), end - start
    where = objects(map_file)
    addresses = [a for a, _ in where]
    symbols = {}
    for line in run(TOOLCHAIN + "nm", "-S", elf).splitlines():
        f = line.split()
        if len(f) == 4:
            symbols[f[3], int(f[0], 16)] = (int(f[1], 16), f[2].lower())
        elif len(f) == 3 and f[2] in ("__effect_state_start__", "__effect_state_end__"):
            symbols[f[2], 0] = (int(f[0], 16), "")
    state = [symbols.pop((n, 0), (0, ""))[0] for n in ("__effect_state_start__", "__effect_state_end__")]
    parts["SDRAM"].append((state[1] - state[0], "effect state", ""))
    by_object = {}
    for (name, address), (size, kind) in symbols.items():
        region = next((r[0] for r in REGIONS if r[1] <= address < r[2]), None)
        if region is None:
            continue
        i = bisect.bisect_right(addresses, address) - 1
        source = where[i][1] if i >= 0 else ""
        if region == "ITCM":
            library = re.search(r"\((?:lib_a-)?(\w+)\.o\)$", source)
            source = library[1] + " (C library)" if library else "memcpy, memset" if "ramfunc" in source else source
            by_object[source] = by_object.get(source, 0) + size
        elif kind != "t" and (region != "SDRAM" or address >= sections[".sdram_bss"][1]):
            parts[region].append((size, re.sub(r"\.\d+$", "", name), source))
    parts["ITCM"] = [(size, source, "") for source, size in by_object.items()]
    for key, name in ((".stack", "stack"), (".heap", "heap")):
        parts["DTCM"].append((sections[key][0], name, ""))
    parts["SDRAM"].append((sections[".sdram_code"][0], "code of the effects and the core", ""))
    ram = {key: sections[key][0] for key in (".sdram_code", ".ram_function")}
    if packed:
        parts["Flash for code"].append((packed, f"code for the SDRAM ({kb(ram['.sdram_code'])} KB) and the ITCM ({kb(ram['.ram_function'])} KB), "
                                                "compressed", ""))
    else:
        parts["Flash for code"] += [(ram[".sdram_code"], "code that is copied to the SDRAM", ""),
                                    (ram[".ram_function"], "code that is copied to the ITCM", "")]
    parts["Flash for code"].append((sections[".text"][0], "code that runs from the flash", ""))
    return {"free": free, "total": total, "parts": {k: sorted(v, reverse=True) for k, v in parts.items()}}


def kb(n: int) -> str:
    return f"{n / 1024:,.0f}" if abs(n) >= 100 * 1024 else f"{n / 1024:.1f}"


def row(version: str, m: dict) -> str:
    return "| " + " | ".join([version] + [kb(m["free"][c]) for c in COLUMNS]) + " |"


def newest(version: str, m: dict) -> str:
    use = {"Flash for code": "the firmware itself, up to Valeton's drum samples", **{r[0]: r[3] for r in REGIONS}}
    out = [f"## What fills them ({version})", ""]
    for c in COLUMNS:
        used = m["total"][c] - m["free"][c]
        out += [f"**{c}**: {use[c]}. {kb(used)} of {kb(m['total'][c])} KB used, **{kb(m['free'][c])} KB free**.", "",
                "| KB | What | File |", "| ---: | --- | --- |"]
        shown = [p for p in m["parts"][c] if p[0] >= 1000][:9]
        for size, name, source in shown:
            code = name if " " in name or name in ("stack", "heap") else f"`{name}`"
            out.append(f"| {kb(size)} | {code}{': ' + MEANING[name] if MEANING.get(name) else ''} | {f'`{source}`' if source else ''} |")
        rest = used - sum(p[0] for p in shown)
        out += [f"| {kb(rest)} | everything smaller | |", ""] if rest >= 512 else [""]
    return "\n".join(out)


def write(version: str, m: dict):
    text = DOC.read_text(encoding="utf-8")
    start, end = "<!-- history -->\n", "<!-- /history -->"
    head, table = text.split(start)[0], text.split(start)[1].split(end)[0].strip().splitlines()
    rows = {line.split("|")[1].strip(): line for line in table[2:]}
    rows[version] = row(version, m)
    order = sorted(rows, key=lambda v: [int(x) for x in re.findall(r"\d+", v)], reverse=True)
    text = head + start + "\n".join(table[:2] + [rows[v] for v in order]) + "\n" + end + text.split(end)[1]
    if order[0] == version:
        start, end = "<!-- newest -->\n", "<!-- /newest -->"
        text = text.split(start)[0] + start + newest(version, m) + end + text.split(end)[1]
    DOC.write_text(text, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("version")
    ap.add_argument("--build", type=Path, help="folder with gp100_stock_slot.elf and .map")
    ap.add_argument("--vs", help="show the change against this release")
    ap.add_argument("--write", action="store_true", help="put it into docs/memory.md")
    a = ap.parse_args()
    build = lambda v: DEPS / f"release-{v}" / "cmake-build"
    m = measure(a.build or build(a.version))
    print("| Free, KB | " + " | ".join(COLUMNS) + " |\n" + row(a.version, m))
    if a.vs:
        old = measure(build(a.vs))
        print(row(a.vs, old) + "\n| change | " + " | ".join(kb(m["free"][c] - old["free"][c]) for c in COLUMNS) + " |")
    print("\n" + newest(a.version, m))
    if a.write:
        write(a.version, m)
        print("written:", DOC)


if __name__ == "__main__":
    main()
