#!/usr/bin/env python3
"""charges.py WORKTREE F:I=C ...  -> sets the CPU charge of each algorithm in the three places:
storage/patch_chain.c (cpu_cost tables), src/gp100mods/presets.py (_COST, when it has that entry) and
src/gp100mods/data/opengp100_params.json (rebuilt with tools/dump_effect_catalog.c from a host build of WORKTREE).
Prints what changed. The JSON must differ only in "cost" values; anything else aborts. F is the family number
(0 pre, 1 dist, 2 amp, 3 NR, 4 cab, 5 EQ, 6 mod, 7 delay, 8 reverb), I the algorithm index. Then run the C host
tests (test_patch_chain) and pytest."""
import json, os, re, subprocess, sys, tempfile
from pathlib import Path

W = Path(sys.argv[1]).resolve()
SRC = W / "firmware/opengp100/sources"
DEPS = Path(os.environ.get("GP100_DEPS", Path.home() / "projects/gp100-deps"))
KIT = Path(__file__).resolve().parents[1]
PY = sys.executable                     # run it with the app venv's python
FAMILIES = ["pre_fx", "distortion", "amplifier", "noise_reduction", "cabinet", "equalizer", "modulation", "delay", "reverb"]
want = {}
for arg in sys.argv[2:]:
    key, c = arg.split("=")
    f, i = key.split(":")
    want[(int(f), int(i))] = int(c)

defines = {m.group(1): int(m.group(2)) for m in
           re.finditer(r"#define\s+(GP100_\w+)\s+(\d+)u?\b", (SRC / "audio/effects/effect_catalog.h").read_text())}

# 1. patch_chain.c
pc = SRC / "storage/patch_chain.c"
text = pc.read_text()
changes = []
for fam, name in enumerate(FAMILIES):
    m = re.search(r"static const uint8_t %s\[\] = \{(.*?)\};" % name, text, re.S)
    body, start = m.group(1), m.start(1)
    index, out, pos = 0, [], 0
    for em in re.finditer(r"(?:\[(\w+)\]\s*=\s*)?(\d+)", body):
        if em.group(1):
            index = defines[em.group(1)]
        key = (fam, index)
        if key in want and int(em.group(2)) != want[key]:
            out.append(body[pos:em.start(2)] + str(want[key]))
            pos = em.end(2)
            changes.append(f"patch_chain {fam}:{index} {em.group(2)} -> {want[key]}")
        index += 1
    out.append(body[pos:])
    new_body = "".join(out)
    text = text[:start] + new_body + text[start + len(body):]
pc.write_text(text)

# 2. presets.py
pp = W / "src/gp100mods/presets.py"
ptext = pp.read_text()
m = re.search(r"_COST = \((.*?)\n\)\n", ptext, re.S)    # None once presets.py reads the charges from the JSON
body = m.group(1) if m else "(),(),(),(),(),(),(),(),()"
tuples = list(re.finditer(r"\(([\d,\s]*)\)", body))
assert len(tuples) == 9, len(tuples)
new_body, pos = [], 0
for fam, tm in enumerate(tuples):
    nums = list(re.finditer(r"\d+", tm.group(1)))
    inner, ipos = [], 0
    for i, nm in enumerate(nums):
        if (fam, i) in want and int(nm.group()) != want[(fam, i)]:
            inner.append(tm.group(1)[ipos:nm.start()] + str(want[(fam, i)]))
            ipos = nm.end()
            changes.append(f"presets {fam}:{i} {nm.group()} -> {want[(fam, i)]}")
    inner.append(tm.group(1)[ipos:])
    new_body.append(body[pos:tm.start(1)] + "".join(inner))
    pos = tm.end(1)
new_body.append(body[pos:])
if m:
    ptext = ptext[:m.start(1)] + "".join(new_body) + ptext[m.end(1):]
    pp.write_text(ptext)

# 3. JSON through a host build and the dump tool
env = dict(os.environ, GP100_REPO=str(W), GP100_DEPS=str(DEPS))
name = "charges-" + W.name
subprocess.run([PY, str(KIT / "tools/render/render.py"), "build", name, "--worktree"], env=env, check=True,
               stdout=subprocess.DEVNULL)
lib = DEPS / "render" / name / "host-build/libgp100_core.a"
tool = Path(tempfile.mkdtemp()) / "dump_effect_catalog"
subprocess.run(["gcc", "-I.", "tools/dump_effect_catalog.c", str(lib), "-lm", "-o", str(tool)], cwd=SRC, check=True)
new_json = subprocess.check_output([str(tool)], cwd=SRC)
jp = W / "src/gp100mods/data/opengp100_params.json"
old, new = json.loads(jp.read_text()), json.loads(new_json)
diffs = []
def walk(a, b, path):
    if isinstance(a, dict):
        assert set(a) == set(b), path
        for k in a:
            walk(a[k], b[k], path + [k])
    elif isinstance(a, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b)):
            walk(x, y, path + [i])
    elif a != b:
        diffs.append((path, a, b))
walk(old, new, [])
fams = old["families"]
for path, a, b in diffs:
    assert path[-1] == "cost" and path[0] == "families", f"unexpected JSON change {path}: {a} -> {b}"
    f, alg = fams[path[1]]["id"], fams[path[1]]["algorithms"][path[3]]["index"]
    assert want.get((f, alg)) == b or f == 4, f"JSON {f}:{alg} {a} -> {b} not requested"
changes.append(f"json: {len(diffs)} cost values")
jp.write_bytes(new_json)
print("\n".join(changes))
