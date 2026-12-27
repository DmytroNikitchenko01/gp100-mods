"""Does every effect still work when the code of all the others is gone? This is what the app's effect choice does to an update file.

  python alone.py FIRMWARE_BUILD EMU_NAME          # the CMake folder of a gp100_stock_slot build, an emubench.py result of the same sources

For each effect: overwrite what sources/tools/effect_map.py says only other effects need, run that effect in the emulator, and
compare its output with the hash of the full run ($GP100_DEPS/emu/EMU_NAME.json). Exit 1 when one differs or crashes."""
import json
import struct
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import DEPS, REPO  # noqa: E402

sys.path.insert(0, str(REPO / "firmware" / "opengp100" / "sources" / "tools"))


def prepare(elf_path):
    from elftools.elf.elffile import ELFFile
    with open(elf_path, "rb") as f:
        elf = ELFFile(f)
        symbols = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols() if s.name}
        parts = [(s["p_paddr"], s.data()) for s in elf.iter_segments() if s["p_type"] == "PT_LOAD" and s["p_filesz"]]
    return symbols, parts


def run_one(job):
    """-> (id, None or what went wrong)"""
    elf_path, number, holes, wanted = job
    from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc, UcError
    from unicorn.arm_const import (UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_CPU_ARM_MAX)
    symbols, parts = prepare(elf_path)
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    uc.ctl_set_cpu_model(UC_CPU_ARM_MAX)
    uc.mem_map(0x80000000, 0x01000000)
    uc.mem_map(0xE0000000, 0x00100000)
    for address, data in parts:
        uc.mem_write(address, data)
    for address, size in holes:
        uc.mem_write(address, b"\xde" * size)
    uc.mem_write(symbols["g_only"], struct.pack("<I", number))
    done = symbols["bench_done"] & ~1
    uc.hook_add(UC_HOOK_CODE, lambda u, *_: u.emu_stop(), begin=done, end=done + 1)
    uc.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20)
    uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
    sp, pc = struct.unpack("<II", bytes(uc.mem_read(symbols["vectors"], 8)))
    uc.reg_write(UC_ARM_REG_SP, sp)
    try:
        uc.emu_start(pc | 1, 0xFFFFFFFF, timeout=60_000_000)
    except UcError as error:
        return number, f"{error} at {uc.reg_read(UC_ARM_REG_PC):#x}"
    if uc.reg_read(UC_ARM_REG_PC) & ~1 != done:
        return number, f"did not end (at {uc.reg_read(UC_ARM_REG_PC):#x})"
    got = struct.unpack("<5I", bytes(uc.mem_read(symbols["g_results"] + 20 * number, 20)))
    return number, None if f"{got[2]:08x}" == wanted else f"output {got[2]:08x}, not {wanted}"


def main():
    import effect_map
    build, name = Path(sys.argv[1]).resolve(), sys.argv[2]
    elf = DEPS / "emu" / "builds" / name / "bench.elf"
    rows = json.loads((DEPS / "emu" / f"{name}.json").read_text())
    users, objects, _ = effect_map.owners(build)
    groups = effect_map.place(users, objects, Path(f"{elf}.map"), lambda address, size: address)
    jobs = []
    for row in rows:
        me = (row["family"], row["algorithm"])
        holes = [r for used_by, ranges in groups.items() if me not in used_by for r in ranges]
        jobs.append((str(elf), row["id"], holes, row["hash"]))
    with ProcessPoolExecutor() as pool:
        bad = [(n, text) for n, text in pool.map(run_one, jobs) if text]
    for number, text in bad:
        print(f"  {rows[number]['family']}:{rows[number]['algorithm']}  {text}")
    gone = sorted(sum(size for _, size in job[2]) for job in jobs)
    print(f"{len(jobs) - len(bad)} of {len(jobs)} effects work alone ({gone[0]} to {gone[-1]} bytes overwritten)")
    sys.exit(bool(bad))


if __name__ == "__main__":
    main()
