#!/usr/bin/env python3
"""Find out which code each effect needs that nothing else does, so the app can leave effects out of an update file.

  effect_map.py BUILD_DIR --out effects.json          # BUILD_DIR: the CMake directory of a finished gp100_stock_slot build

The effects run from the SDRAM and the ITCM. Both are one compressed stream in the flash (tools/pack_code.py). The app unpacks it,
overwrites the parts of the effects the player did not choose, clears their bits in gp100_effect_installed and packs it again
(src/gp100mods/effect_choice.py): nothing moves, and what was overwritten compresses to nothing.

What belongs to an effect is found by the linker's own rule for unused code: a section stays when something that stays refers to it.
effect_processor.c is compiled again for every single effect (the GP100_PROFILE_ masks remove all others), which gives the functions it calls
for that effect; those of audio/effects/extra hang on their descriptors. From there the relocations of the object files lead to
the rest. A section that the firmware also reaches without any effect is in no list, nor is a section that this script cannot
explain.

Output: {"header": where the packed code's header is in the update file's section 0, "installed": where gp100_effect_installed is in
the unpacked stream, "effects": {"family:index": bytes only it needs}, "groups": [{"effects": [...], "ranges": [[offset, size], ...]}]}.
A group can go when none of its effects is wanted. Needs pyelftools."""

import argparse
import collections
import concurrent.futures
import io
import json
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from elftools.elf.elffile import ELFFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from build_effect_profile import FAMILIES, catalog_entries  # noqa: E402

CORE = "libgp100_core.a"
PROCESSOR, EXTRA_LISTS = "effect_processor.c.obj", "extra_effects.c.obj"
SLOT_BASE = 0x60080000                     # section 0 of an update file is this part of the flash
MERGE = 0x10                               # SHF_MERGE: the linker shares such strings between files


def require(condition, message):
    if not condition:
        raise ValueError(message)


def archive_members(path: Path):
    """(name, bytes) of every object in a GNU ar archive."""
    data, at, names = path.read_bytes(), 8, b""
    require(data[:8] == b"!<arch>\n", f"{path}: not an archive")
    while at + 60 <= len(data):
        name, size = data[at:at + 16].decode().rstrip(), int(data[at + 48:at + 58])
        body = data[at + 60:at + 60 + size]
        at += 60 + size + (size & 1)
        if name == "//":
            names = body
        elif name not in ("/", "/SYM64/"):
            if name.startswith("/"):
                start = int(name[1:])
                name = names[start:names.index(b"/\n", start)].decode()
            yield name.rstrip("/"), body


class Object:
    def __init__(self, name, data):
        self.name = name
        elf = ELFFile(io.BytesIO(data))
        self.sections = {i: s for i, s in enumerate(elf.iter_sections())}
        self.symbols = list(elf.get_section_by_name(".symtab").iter_symbols())
        self.names = {i: s.name for i, s in self.sections.items()}
        self.merge = {i for i, s in self.sections.items() if s["sh_flags"] & MERGE}
        self.loaded = {i for i, s in self.sections.items() if s["sh_flags"] & 2 and s["sh_size"]}
        self.references = collections.defaultdict(set)      # section number -> {(section number or None, symbol name)}
        for section in self.sections.values():
            if section["sh_type"] in ("SHT_REL", "SHT_RELA") and section["sh_info"] in self.loaded:
                for relocation in section.iter_relocations():
                    symbol = self.symbols[relocation["r_info_sym"]]
                    where = symbol["st_shndx"]
                    self.references[section["sh_info"]].add((where if isinstance(where, int) else None, symbol.name))
        self.defined = {s.name: s["st_shndx"] for s in self.symbols
                        if s.name and s["st_info"]["bind"] != "STB_LOCAL" and isinstance(s["st_shndx"], int)}


def map_sections(path: Path):
    """{(object, section name): [(address, size), ...]} of the core library, from the linker's map."""
    text = path.read_text(encoding="utf-8", errors="replace")
    text = text[text.index("Linker script and memory map"):]
    found = collections.defaultdict(list)
    for name, address, size, obj in re.findall(
            r"^ (\.[\w.$-]+)\s+0x([0-9a-f]+)\s+0x([0-9a-f]+) \S*" + re.escape(CORE) + r"\(([^)]+)\)", text, re.M):
        if int(size, 16):
            found[obj, name].append((int(address, 16), int(size, 16)))
    return found


def catalog(source: str):
    """-> {(family, index)} of the built-in effects a player can choose, {(family, index)} of the slots for own data."""
    chosen, slots = set(), set()
    for number, family in enumerate(FAMILIES):
        for index, (_, label, _) in enumerate(catalog_entries(source, family)):
            own = label is None or label[0].startswith("User ")
            (slots if own else chosen).add((number, index))
    return chosen, slots


def extra_lists(header: str):
    """{(family number, place in its list): name} from audio/effects/extra/extra_effects.h."""
    out = {}
    for number, family in enumerate(FAMILIES):
        found = re.search(rf"#define GP100_EXTRA_{family.upper()}_LIST\(X\)((?:.*\\\n)*.*)", header)
        for place, name in enumerate(re.findall(r"X\((\w+)\)", found[1]) if found else ()):
            out[number, place] = name
    return out


def compile_command(build: Path, source: Path):
    for entry in json.loads((build / "compile_commands.json").read_text()):
        if Path(entry["file"]).resolve() == source.resolve():
            words = entry.get("arguments") or shlex.split(entry["command"].replace("\\", "/"))
            at = words.index("-o")
            return [w for i, w in enumerate(words) if i not in (at, at + 1)], entry["directory"]
    raise ValueError(f"{source} is not in compile_commands.json")


def calls(command, folder, chosen):
    """The symbols effect_processor.c needs from elsewhere when it is built for `chosen` alone."""
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        masks = [sum(1 << i for f, i in chosen if f == number) for number in range(len(FAMILIES))]
        (d / "gp100_effect_profile.h").write_text(
            "#pragma once\n#include <stdint.h>\n#define GP100_PROFILE_FULL 1\n"
            + "".join(f"#define GP100_PROFILE_{f.upper()} UINT64_C(0x{m:x})\n" for f, m in zip(FAMILIES, masks)))
        out = d / "processor.o"
        subprocess.run([command[0], f"-I{d.as_posix()}", *command[1:], "-Wno-unused", "-Wno-type-limits", "-o", out.as_posix()],
                       cwd=folder, check=True, capture_output=True)
        obj = Object("processor", out.read_bytes())
        # An unused function stays in the object file: only what the exported ones reach counts.
        todo = [i for i in obj.defined.values()]
        seen, needed = set(), set()
        while todo:
            section = todo.pop()
            if section in seen:
                continue
            seen.add(section)
            for where, name in obj.references[section]:
                if where is None:
                    needed.add(name)
                else:
                    todo.append(where)
        return needed


def owners(build: Path):
    """-> ({(object, section number): effects that need it}, for what no other code needs, the objects by name, the effects)"""
    objects = {}
    for name, data in archive_members(build / CORE):
        require(name not in objects, f"two files called {name} in {CORE}")
        objects[name] = Object(name, data)
    where = {}
    for obj in objects.values():
        for name, section in obj.defined.items():
            where.setdefault(name, (obj.name, section))
    commands = json.loads((build / "compile_commands.json").read_text())
    source = next(Path(e["file"]) for e in commands if e["file"].replace("\\", "/").endswith("audio/effects/effect_processor.c"))
    effects_folder = source.parent
    chosen, slots = catalog((effects_folder / "effect_catalog.c").read_text(encoding="utf-8"))
    command, folder = compile_command(build, source)
    with concurrent.futures.ThreadPoolExecutor() as pool:
        base_calls = pool.submit(calls, command, folder, slots)
        full_calls = pool.submit(calls, command, folder, slots | chosen)
        single = {e: pool.submit(calls, command, folder, slots | {e}) for e in sorted(chosen)}
        base_calls, full_calls = base_calls.result(), full_calls.result()
        roots = {e: {where[n] for n in f.result() - base_calls if n in where} for e, f in single.items()}
        reached = set().union(base_calls, *(f.result() for f in single.values()))
    require(full_calls <= reached, f"calls that belong to no effect: {sorted(full_calls - reached)}")
    base_count = {number: 0 for number in range(len(FAMILIES))}
    for number, _ in chosen | slots:
        base_count[number] += 1
    names = {}
    for (number, place), name in extra_lists((effects_folder / "extra" / "extra_effects.h").read_text(encoding="utf-8")).items():
        effect = (number, base_count[number] + place)
        roots[effect] = {where[f"gp100_extra_{name}"]}
        names[effect] = name

    def follow(start, stop=()):
        seen, todo = set(), list(start)
        while todo:
            at = todo.pop()
            if at in seen or at in stop:
                continue
            seen.add(at)
            obj = objects[at[0]]
            for section, name in obj.references[at[1]]:
                if section is not None:
                    todo.append((obj.name, section))
                elif name in where:
                    todo.append(where[name])
        return seen

    # What stays without any effect: all that the rest of the firmware calls in the library.
    start = {where[n] for n in base_calls if n in where}
    for path in build.rglob("*.obj"):
        if path.name in objects and f"{CORE.removeprefix('lib').removesuffix('.a')}.dir" in path.as_posix():
            continue
        obj = Object(path.name, path.read_bytes())
        start |= {where[name] for refs in obj.references.values() for section, name in refs if section is None and name in where}
    blocked = {(o, i) for o in (PROCESSOR, EXTRA_LISTS) for i in objects[o].loaded}
    base = follow(start - blocked, blocked)
    for o, i in blocked:                       # what these two files need besides the effects' own functions
        for section, name in objects[o].references[i]:
            if section is None and name in where and not any(where[name] in r for r in roots.values()):
                base |= follow({where[name]}, blocked)
    users = collections.defaultdict(set)
    for effect, start in roots.items():
        for at in follow(start - base, blocked | base):
            users[at].add(effect)
    return users, objects, sorted(roots)


def place(users, objects, map_path: Path, offset):
    """{effects: [[offset, size], ...]} for the sections `owners` found; offset(address, size) gives None for what cannot go."""
    placed, groups = map_sections(map_path), collections.defaultdict(list)
    for (name, section), effects in users.items():
        obj = objects[name]
        if section in obj.merge or section not in obj.loaded:
            continue
        if sum(obj.names[i] == obj.names[section] for i in obj.loaded) != 1:
            continue                           # two sections of one name: the map cannot tell them apart
        for address, size in placed.get((name, obj.names[section]), ()):
            at = offset(address, size)
            if at is not None:
                groups[tuple(sorted(effects))].append([at, size])
    return groups


def build_map(build: Path):
    users, objects, effects = owners(build)
    elf_path, map_path = build / "gp100_stock_slot.elf", build / "gp100_stock_slot.map"
    elf = ELFFile(elf_path.open("rb"))
    symbols = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
    sdram, itcm = elf.get_section_by_name(".sdram_code"), elf.get_section_by_name(".ram_function")
    regions = ((sdram["sh_addr"], sdram["sh_size"], 0), (itcm["sh_addr"], itcm["sh_size"], sdram["sh_size"]))

    def offset(address, size):
        for start, length, first in regions:
            if start <= address and address + size <= start + length:
                return first + address - start
        return None

    groups = place(users, objects, map_path, offset)
    installed = offset(symbols["gp100_effect_installed"], 8 * len(FAMILIES))
    require(installed is not None, "gp100_effect_installed is not in the packed code")
    key = "{0[0]}:{0[1]}".format
    alone = {key(e): sum(size for _, size in groups.get((e,), ())) for e in effects}
    return {"format": 1, "header": elf.get_section_by_name(".packed_code")["sh_addr"] - SLOT_BASE,
            "raw_size": sdram["sh_size"] + itcm["sh_size"], "installed": installed, "effects": alone,
            "groups": [{"effects": [key(e) for e in used_by], "ranges": sorted(ranges)}
                       for used_by, ranges in sorted(groups.items())]}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("build", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = build_map(args.build.resolve())
    except (OSError, ValueError, StopIteration, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", None)
        parser.exit(1, f"effect_map: {error}\n{detail.decode(errors='replace') if detail else ''}")
    args.out.write_text(json.dumps(result, separators=(",", ":")) + "\n")
    total = sum(size for g in result["groups"] for _, size in g["ranges"])
    print(f"{len(result['effects'])} effects, {total} of {result['raw_size']} bytes belong to effects only")


if __name__ == "__main__":
    main()
