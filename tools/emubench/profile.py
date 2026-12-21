"""Instructions per function in the median and the worst blocks of an `emubench.py --blocks` run, and the hottest basic
blocks of one function in the worst block. usage: profile.py ELF [FUNCTION]
ELF: $GP100_DEPS/emu/builds/NAME/blocks-F-A[-glide].elf. Needs the emulator's Python (emubench.py finds it: emu_python)."""
import sys, struct, collections, bisect
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_BLOCK, UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_SP, UC_ARM_REG_R0, UC_CPU_ARM_MAX, UC_ARM_REG_FPEXC, UC_ARM_REG_C1_C0_2
import capstone
elf = ELFFile(open(sys.argv[1], 'rb'))
focus = sys.argv[2] if len(sys.argv) > 2 else None
syms, funcs = {}, []
for s in elf.get_section_by_name('.symtab').iter_symbols():
    if s.name:
        syms[s.name] = s['st_value']
        if s['st_info']['type'] == 'STT_FUNC':
            funcs.append((s['st_value'] & ~1, s.name))
funcs.sort(); starts = [a for a, _ in funcs]
uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB); uc.ctl_set_cpu_model(UC_CPU_ARM_MAX)
uc.mem_map(0x80000000, 0x01000000); uc.mem_map(0xE0000000, 0x00100000)
for seg in elf.iter_segments():
    if seg['p_type'] == 'PT_LOAD' and seg['p_filesz']:
        uc.mem_write(seg['p_paddr'], seg.data())
md = capstone.Cs(capstone.CS_ARCH_ARM, capstone.CS_MODE_THUMB | capstone.CS_MODE_V8)
cache, cur, blocks = {}, [None], collections.defaultdict(collections.Counter)
bb = collections.defaultdict(collections.Counter)
def on_block(u, addr, size, _):
    k = (addr, size)
    if k not in cache:
        n = sum(1 for _ in md.disasm_lite(bytes(u.mem_read(addr, size)), addr))
        cache[k] = (n, funcs[bisect.bisect_right(starts, addr) - 1][1])
    n, name = cache[k]
    if cur[0] is not None:
        blocks[cur[0]][name] += n
        if name == focus:
            bb[cur[0]][(addr, size)] += n
mark, done = syms['bench_mark'] & ~1, syms['bench_done'] & ~1
def on_mark(u, addr, size, _):
    if addr == mark:
        m = u.reg_read(UC_ARM_REG_R0); cur[0] = m // 2 if m % 2 == 0 else None
    else:
        u.emu_stop()
uc.hook_add(UC_HOOK_BLOCK, on_block)
uc.hook_add(UC_HOOK_CODE, on_mark, begin=mark, end=mark + 1); uc.hook_add(UC_HOOK_CODE, on_mark, begin=done, end=done + 1)
uc.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20); uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
sp, pc = struct.unpack('<II', bytes(uc.mem_read(syms['vectors'], 8))); uc.reg_write(UC_ARM_REG_SP, sp)
uc.emu_start(pc | 1, 0xFFFFFFFF, count=0)
tot = {b: sum(c.values()) for b, c in blocks.items() if b >= 20}
order = sorted(tot, key=tot.get)
for label, b in (('median', order[len(order) // 2]), ('worst', order[-1]), ('2nd worst', order[-2])):
    print(f"{label} block {b}: {tot[b]}  " + ', '.join(f"{n} {c}" for n, c in blocks[b].most_common(8)))

w = order[-1]
for (addr, size), n in bb[w].most_common(8):
    ins = list(md.disasm_lite(bytes(uc.mem_read(addr, size)), addr))
    print(f"{addr:#x} +{size}: {n} instr ({n // len(ins)} runs of {len(ins)}): " + '; '.join(f'{m} {o}' for _, _, m, o in ins[:14]))
