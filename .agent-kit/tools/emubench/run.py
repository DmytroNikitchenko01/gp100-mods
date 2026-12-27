"""Run a bench ELF in Unicorn (Cortex-M7). Prints per-algorithm output hash, status, instruction count per run
(12 blocks of 64 frames) and libm call counts. usage: run.py ELF [--json OUT]"""
import sys, json, struct, collections
from elftools.elf.elffile import ELFFile
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_BLOCK, UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_SP, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_CPU_ARM_MAX, UC_ARM_REG_FPEXC, UC_ARM_REG_C1_C0_2

elf_path = sys.argv[1]
out_json = sys.argv[sys.argv.index('--json') + 1] if '--json' in sys.argv else None
f = open(elf_path, 'rb'); elf = ELFFile(f)
syms = {}
for s in elf.get_section_by_name('.symtab').iter_symbols():
    if s['st_info']['type'] in ('STT_FUNC', 'STT_OBJECT', 'STT_NOTYPE') and s.name:
        syms[s.name] = s['st_value']
# Unicorn's Cortex-M7 model lacks double precision; the ARMv8 'max' core runs the same Thumb-2 + VFPv5 code.
uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
uc.ctl_set_cpu_model(UC_CPU_ARM_MAX)
uc.mem_map(0x80000000, 0x01000000)
uc.mem_map(0xE0000000, 0x00100000)
for seg in elf.iter_segments():
    if seg['p_type'] == 'PT_LOAD' and seg['p_filesz']:
        uc.mem_write(seg['p_paddr'], seg.data())


def instructions(code):
    """How many Thumb instructions: one that starts with 0b11101, 0b11110 or 0b11111 has four bytes, every other two."""
    at = count = 0
    while at < len(code):
        at += 4 if code[at + 1] >> 3 >= 0b11101 else 2
        count += 1
    return count


icount_cache = {}
state = {'instr': 0, 'mark': None}
marks = {}
libm_names = ['powf', 'sinf', 'cosf', 'tanf', 'expf', 'logf', 'log10f', 'asinf', 'atanf', 'tanhf', 'sqrtf', 'exp2f',
              'pow', 'sin', 'cos', 'tan', 'exp', 'log', 'log10', 'sqrt', 'memmove', 'memcpy', 'memset', '__aeabi_ddiv', '__aeabi_dmul']
libm_addr = {syms[n] & ~1: n for n in libm_names if n in syms}
calls = collections.defaultdict(collections.Counter)

def on_block(u, addr, size, _):
    key = (addr, size)
    n = icount_cache.get(key)
    if n is None:
        code = bytes(u.mem_read(addr, size))
        n = instructions(code)
        icount_cache[key] = n
    state['instr'] += n
    name = libm_addr.get(addr)
    if name and state['mark'] is not None:
        calls[state['mark']][name] += 1

mark_addr = syms['bench_mark'] & ~1
done_addr = syms['bench_done'] & ~1
def on_mark(u, addr, size, _):
    if addr == mark_addr:
        mid = u.reg_read(UC_ARM_REG_R0)
        marks[mid] = state['instr']
        state['mark'] = mid // 2 if mid % 2 == 0 else None
    elif addr == done_addr:
        u.emu_stop()
uc.hook_add(UC_HOOK_BLOCK, on_block)
uc.hook_add(UC_HOOK_CODE, on_mark, begin=mark_addr, end=mark_addr + 1)
uc.hook_add(UC_HOOK_CODE, on_mark, begin=done_addr, end=done_addr + 1)
uc.reg_write(UC_ARM_REG_C1_C0_2, 0xF << 20)
uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
vt = syms['vectors']
sp, pc = struct.unpack('<II', bytes(uc.mem_read(vt, 8)))
uc.reg_write(UC_ARM_REG_SP, sp)
uc.emu_start(pc | 1, 0xFFFFFFFF, count=0)
count = struct.unpack('<I', bytes(uc.mem_read(syms['g_result_count'], 4)))[0]
raw = bytes(uc.mem_read(syms['g_results'], 20 * count))
rows = []
for i in range(count):
    fam, alg, h, st, proc = struct.unpack_from('<5I', raw, 20 * i)
    instr = marks.get(2 * i + 1, 0) - marks.get(2 * i, 0) if (2 * i) in marks else None
    rows.append(dict(id=i, family=fam, algorithm=alg, hash=f'{h:08x}', status=st, processed=proc,
                     instr=instr, calls=dict(calls.get(i, {}))))
if out_json:
    json.dump(rows, open(out_json, 'w'), indent=1)
for r in rows:
    c = ' '.join(f'{k}:{v}' for k, v in sorted(r['calls'].items()))
    print(f"{r['family']}/{r['algorithm']:<3} {r['hash']} st={r['status']:#x} proc={r['processed']:>2} instr={r['instr']} {c}")
