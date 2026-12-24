#!/usr/bin/env python3
"""Does a build start? Runs its own start-up code in the emulator, from Reset_Handler until the compressed code of the SDRAM and the
ITCM is in place (BOARD_LoadCode, board/packed_code.c), and compares both with the sections of the ELF, byte for byte.

  .venv/bin/python .agent-kit/tools/loadtest.py BUILD_DIR      # the folder with gp100_stock_slot.elf and _payload.bin

Then it damages the stream in several places and checks that the start ends in Valeton's updater (GP100_StockRecoveryJump) or, with a
bootloader we do not know, stops, and that no code of the ITCM or the SDRAM ran before. Peripherals, caches and the MPU are plain
memory here: what they do on the pedal this cannot show. Instructions are counted, not cycles."""
import argparse
import random
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from elftools.elf.elffile import ELFFile  # noqa: E402
from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc, UcError  # noqa: E402
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_M7  # noqa: E402
from gp100mods.dev import emu_startup  # noqa: E402

FLASH = 0x60000000
RAM = ((0, 0x20000), (0x20000000, 0x20000), (0x20200000, 0x40000), (0x80000000, 0x2000000), (0x40000000, 0x1000000), (0xE0000000, 0x100000))


def crc_patch(data: bytearray, wanted: int):
    """Change the last four bytes so that the CRC-32 of `data` is `wanted`."""
    data[-4:] = bytes(4)
    base = zlib.crc32(data)
    rows = []                                   # what each of the 32 bits does to the CRC
    for bit in range(32):
        data[-4:] = struct.pack("<I", 1 << bit)
        rows.append((zlib.crc32(data) ^ base, 1 << bit))
    need, value = wanted ^ base, 0
    for column in range(31, -1, -1):            # Gauss
        pivot = next((r for r in rows if r[0] >> column & 1), None)
        if pivot is None:
            continue
        rows.remove(pivot)
        rows = [(r[0] ^ pivot[0], r[1] ^ pivot[1]) if r[0] >> column & 1 else r for r in rows]
        if need >> column & 1:
            need ^= pivot[0]
            value ^= pivot[1]
    data[-4:] = struct.pack("<I", value)
    assert zlib.crc32(data) == wanted


def start(flash: bytes, syms: dict, code_end=None, count=False):
    """code_end: stop when the code is in place, and at any write to the SDRAM behind this address (the variables are cleared later).
    -> (where it ended, instructions inside BOARD_LoadCode, the emulator)"""
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M7)
    uc.mem_map(FLASH, 0x800000)
    uc.mem_write(FLASH, bytes(flash))
    for base, size in RAM:
        uc.mem_map(base, size)
        uc.mem_write(base, b"\xa5" * size if base < 0x40000000 or base == 0x80000000 else bytes(size))
    ends = {syms[n] & ~1: n for n in ("GP100_StockRecoveryJump", "GP100_InitPeripherals", "HardFault_Handler")}
    if code_end is not None:
        ends[syms["BOARD_InitSdramSections"] & ~1] = "code in place"
    load, stop = syms["BOARD_LoadCode"] & ~1, syms["BOARD_RecoverWithoutCode"] & ~1
    out = {"end": None, "n": 0, "from": None, "load": 0, "back": None, "ok": None}

    def every(u, address, size, _):             # slow: only when the instructions are counted
        out["n"] += 1
        if address == load:
            out["from"], out["back"] = out["n"], u.reg_read(UC_ARM_REG_LR) & ~1
        elif address == out["back"]:
            out["load"], out["back"] = out["n"] - out["from"], None

    def finish(u, address, size, _):
        out["end"] = ends[address]
        u.emu_stop()

    def early(u, address, size, _):
        if not out["ok"]:
            out["end"] = f"ran {address:#x} before the code was there"
            u.emu_stop()

    def beyond(u, access, address, size, value, _):
        out["end"] = f"wrote to {address:#x}"
        u.emu_stop()

    if count:
        uc.hook_add(UC_HOOK_CODE, every)
    for address in ends:
        uc.hook_add(UC_HOOK_CODE, finish, begin=address, end=address)
    # BOARD_LoadCode's result decides what main does next: BOARD_InitSdramSections follows only a true one
    uc.hook_add(UC_HOOK_CODE, lambda u, a, s, _: out.__setitem__("ok", 1), begin=syms["BOARD_InitSdramSections"] & ~1,
                end=syms["BOARD_InitSdramSections"] & ~1)
    uc.hook_add(UC_HOOK_CODE, early, begin=0, end=0x1FFFF)
    uc.hook_add(UC_HOOK_CODE, early, begin=0x80000000, end=0x81FFFFFF)
    if code_end is not None:
        uc.hook_add(UC_HOOK_MEM_WRITE, beyond, begin=code_end, end=0x81FFFFFF)
    # clock switches wait for flags that plain memory does not set; the SDRAM test writes and restores a word at 16 MB and at the end
    uc.hook_add(UC_HOOK_CODE, lambda u, a, s, _: (u.reg_write(UC_ARM_REG_R0, 1), u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR) | 1)),
                begin=syms["BOARD_TestSdram"] & ~1, end=syms["BOARD_TestSdram"] & ~1)
    uc.reg_write(UC_ARM_REG_SP, 0x81F80800)
    try:
        uc.emu_start(syms["Reset_Handler"] | 1, 0, count=0 if count else 400_000_000, timeout=0 if count else 20_000_000)
    except UcError as error:
        out["end"] = out["end"] or f"{error} at {uc.reg_read(UC_ARM_REG_PC):#x}"
    pc = uc.reg_read(UC_ARM_REG_PC)
    if out["end"] is None:
        out["end"] = "stopped in BOARD_RecoverWithoutCode" if stop <= pc < stop + 0x60 else f"still running at {pc:#x}"
    return out["end"], out["load"], uc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("build", type=Path)
    ap.add_argument("--damaged", type=int, default=12, help="how many damaged images to start (default 12)")
    a = ap.parse_args()
    path = a.build / "gp100_stock_slot.elf"
    with open(path, "rb") as f:
        elf = ELFFile(f)
        parts = {n: (elf.get_section_by_name(n)["sh_addr"], elf.get_section_by_name(n).data()) for n in (".sdram_code", ".ram_function")}
    flash, syms = emu_startup.load(str(path))
    for address, size, crc in ((0x3478, 0xAC, 0xCCC799ED), (0x20000, 0x195A2, 0xD3E19B6F)):        # stand in for Valeton's bootloader
        area = bytearray(size)
        crc_patch(area, crc)
        flash[address:address + size] = area
    sdram_at, sdram = parts[".sdram_code"]
    itcm = parts[".ram_function"][1]
    code_end = sdram_at + len(sdram) + len(itcm)                       # nothing may be written behind it

    def equal(uc):
        return {name: bytes(uc.mem_read(address, len(data))) == data for name, (address, data) in parts.items()}

    end, load, uc = start(flash, syms, count=True)
    same = equal(uc)
    print(f"start: {end}; {', '.join(f'{k} {len(parts[k][1])} bytes ' + ('equal' if v else 'DIFFER') for k, v in same.items())}")
    print(f"BOARD_LoadCode: {load:,} instructions")
    bad = end != "GP100_InitPeripherals" or not all(same.values())

    header = syms["__packed_code__"] - FLASH
    size = struct.unpack_from("<I", flash, header + 12)[0]
    rng = random.Random(1)
    cases = [("magic", header), ("size of the SDRAM code", header + 4), ("size of the ITCM code", header + 10), ("CRC", header + 16),
             ("first byte", header + 20), ("last byte", header + 19 + size)]
    cases += [("stream", header + 20 + rng.randrange(size)) for _ in range(max(0, a.damaged - len(cases)))]
    for name, at in cases:
        broken = bytearray(flash)
        broken[at] ^= 1 << rng.randrange(8)
        end, _, uc = start(broken, syms, code_end)
        # The last bytes are the end marker, which the decoder does not need: then the code comes out right all the same.
        harmless = end == "code in place" and all(equal(uc).values())
        print(f"damaged {name} at {at:#x}: {end}{' and equal' if harmless else ''}")
        bad |= end != "GP100_StockRecoveryJump" and not harmless
    erased = bytearray(flash)
    erased[header + 20 + size // 2:header + 20 + size] = b"\xff" * (size - size // 2)
    end, *_ = start(erased, syms, code_end)
    print(f"second half erased: {end}")
    bad |= end != "GP100_StockRecoveryJump"
    erased[0x3478] ^= 1
    end, *_ = start(erased, syms, code_end)
    print(f"and an unknown bootloader: {end}")
    bad |= not end.startswith("stopped in")
    print("FAILED" if bad else "OK")
    sys.exit(bad)


if __name__ == "__main__":
    main()
