"""Build an OpenGP100 bench firmware from a git ref (or the working tree), install it on the pedal and measure every
effect on the pedal itself. Results: $GP100_DEPS/hw/bench/NAME.json; compare two of them with compare.py.

  python hwtest.py main --ref main                 # build + flash + bench
  python hwtest.py pr --ref perf-safe-fixes --vs main
  python hwtest.py wip --worktree --only 0:10,0:11 # the uncommitted tree, only Pitch and P-Bend
  python hwtest.py pr --bench-only                 # the pedal already runs that build: just measure again

Run it with the repository's venv (it imports gp100mods). Builds are incremental (one tree and CMake build directory per
NAME). The pedal is only flashed when the file differs from what this script installed last, or when the pedal does not
answer the bench command. Nothing is saved on the pedal: the slot's edits are dropped at the end (RECALL).
Recovery if a build misbehaves: unplug power, hold both footswitches + PARA, plug power in, install a normal build.
"""
import argparse
import hashlib
import json
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import DEPS, REPO, STOCK, check_deps, configure, git, is_own_effect, sh, stage_sources  # noqa: E402

sys.path.insert(0, str(REPO / "src"))
OUT = DEPS / "hw" / "bench"
HERE = Path(__file__).resolve().parent
# Bench commands (test builds only). Every byte of a SysEx address must stay below 0x80: 0xF0 would start a new message.
BENCH_START, BENCH_RESULT = 0x4F470038, 0x4F470039
READ, WRITE = 0x11, 0x12
FIELDS = ("status", "state_bytes", "first", "hash", "processed", "status_bits", "hash_max", "warm_min", "warm_med",
          "warm_max", "cold_med", "cold_max", "glide_min", "glide_med", "glide_max")
CABINET = 4


def build(a, work: Path, log: Path) -> tuple[Path, str]:
    tree, label = stage_sources(None if a.worktree else a.ref, work)
    sh([sys.executable, HERE / "patch_tree.py", tree])
    cm = work / "cmake-build"
    configure(tree, cm, log, work / "valeton-v2.1-template.bin")
    t0 = time.time()
    sh(["cmake", "--build", cm, "--target", "gp100_stock_slot", "--parallel"], log)
    version = (tree / "VERSION").read_text().strip()
    print(f"  built in {time.time() - t0:.0f} s")

    from gp100mods import bundle, drums, features, update_file, valeton
    from gp100mods.opengp100 import finish
    raw = work / "raw.bin"
    raw.write_bytes(finish.finish((cm / f"OpenGP100-v{version}-stock-update.bin").read_bytes()))
    bdir = work / "bundle"
    shutil.rmtree(bdir, ignore_errors=True)
    recipe = REPO / "firmware" / "opengp100" / "valeton_fills.json"
    fw = bundle.add_firmware(raw, label="OpenGP100", version=version, directory=bdir,
                             fills_spec=json.loads(recipe.read_text())["fills"])
    sec0 = fw.load()
    flags = None
    if features.supports(sec0):                      # every option on, as the app's defaults
        flags = features.read(sec0) or 0
        if features.supports_fine_master(sec0):
            flags |= features.FINE_MASTER_VOLUME
        if features.supports_live_preview_switch(sec0):
            flags &= ~features.NO_LIVE_PREVIEW
        if features.supports_left_hold_tap_tempo(sec0):
            flags |= features.LEFT_HOLD_TAP_TEMPO
        if features.supports_global_bpm_default(sec0):
            flags &= ~features.PATCH_BPM_DEFAULT
    # The cmake output has silent placeholder drums and cabinets: compose() restores Valeton's data from the official file.
    data = update_file.compose(sec0, valeton.extract(STOCK.read_bytes()), None, (), flags=flags, fills=fw.fills,
                               presets=(), drums=drums.load_kit())
    out = work / f"OpenGP100-{version}-{a.name}-bench.bin"
    out.write_bytes(data)
    check = update_file.inspect(out)
    if not check.ok:
        sys.exit(f"{out}: self-check failed: {check.message}")
    return out, label


def client():
    from gp100mods import pedal
    from gp100mods.editor import protocol
    u = pedal.updater()
    device = u.discover()[0]
    midi = u.Midi(device)
    return midi, (lambda: protocol.Client(protocol.MidiTransport(u, midi)))


def bench_alive(tries: int = 3) -> bool:
    """The pedal runs OpenGP100 and answers BENCH_RESULT (a few tries: right after boot it can miss one)."""
    from gp100mods import pedal
    for _ in range(tries):
        devices = pedal.updater().discover()
        if devices and devices[0].is_opengp100:
            midi, make = client()
            with midi:
                try:
                    if len(make()._call(BENCH_RESULT, READ)) >= 1:
                        return True
                except Exception:
                    pass
        time.sleep(2)
    return False


def flash(path: Path):
    from gp100mods import pedal
    t0 = time.time()
    pedal.install(path, lambda m: None if m.endswith("packets") else print(f"  [{time.time() - t0:5.1f}s] {m}", flush=True))


def catalog(a):
    """(family, index, name, charge, seed) of every algorithm to measure, from the tested tree's app data when it has it.
    seed = 12345 + the emulator bench's id (emubench/driver.c), so the output hash is comparable with the emulator's."""
    path = REPO / "src" / "gp100mods" / "data" / "opengp100_params.json"
    text = path.read_text()
    if not a.worktree:
        r = subprocess.run(["git", "-C", str(REPO), "show", f"{a.ref}:src/gp100mods/data/opengp100_params.json"],
                           capture_output=True, text=True)
        text = r.stdout or text
    params = json.loads(text)
    rows, emu_id = [], 0
    for extra in (False, True):                       # our own effects run last there: driver.c
        for fam, alg in ((f, x) for f in sorted(params["families"], key=lambda f: f["id"])
                         for x in sorted(f["algorithms"], key=lambda x: x["index"]) if bool(x.get("extra")) == extra):
            counted = fam["id"] != CABINET and alg["available"] and not alg["user_slot"] and not is_own_effect(fam["id"], alg["index"])
            seed = 12345 + emu_id if counted else 12345
            emu_id += counted
            if not alg["available"] or alg["user_slot"] or is_own_effect(fam["id"], alg["index"]) or alg["name"] in ("NAM", ""):
                continue
            if fam["id"] == CABINET and alg["index"] > 0 and f"{CABINET}:{alg['index']}" not in (a.only or "").split(","):
                continue                          # the same convolution for every cabinet; name one (4:2) to measure it
            rows.append({"family": fam["id"], "family_name": fam["name"], "index": alg["index"], "name": alg["name"],
                         "charge": alg["cost"], "seed": seed})
    return rows


def measure(a, rows):
    only = None
    if a.only:
        only = {tuple(int(x) for x in s.split(":")) for s in a.only.split(",")}
    midi, make = client()
    results = []
    with midi:
        c = make()
        position = c.status()["position"]
        c.new_patch()                              # empty live chain: the audio interrupt stays short
        t0 = time.time()
        try:
            for row in rows:
                if only and (row["family"],) not in only and (row["family"], row["index"]) not in only:
                    continue
                c._call(BENCH_START, WRITE, struct.pack("<BHI", row["family"], row["index"] | (0x8000 if a.sdram_cabinet else 0),
                                                          row["seed"]))
                deadline = time.time() + 10
                while True:
                    r = c._call(BENCH_RESULT, READ)
                    if r[0] == 2:
                        break
                    if time.time() > deadline:
                        sys.exit(f"no result for {row['family_name']} {row['name']}")
                    time.sleep(0.01)
                vals = dict(zip(FIELDS, struct.unpack(f"<{len(FIELDS)}I", r[1:1 + 4 * len(FIELDS)])))
                vals["hash"] = f"{vals['hash']:08x}"
                results.append({**row, **vals})
                if a.verbose or vals["status"]:
                    print(f"  {row['family_name'][:10]:10} {row['index']:2} {row['name'][:14]:14} "
                          f"warm {vals['warm_med'] / 1e4:5.1f}  cold {vals['cold_med'] / 1e4:5.1f}  "
                          f"glide max {vals['glide_max'] / 1e4:5.1f}  status {vals['status']}", flush=True)
        finally:
            c.recall(position)                     # drop the empty-patch edit
    print(f"  measured {len(results)} algorithm(s) in {time.time() - t0:.1f} s")
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", help="result name (also the build directory)")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--ref", help="git ref to build (default: the name)")
    src.add_argument("--worktree", action="store_true", help="build the uncommitted working tree")
    ap.add_argument("--bench-only", action="store_true", help="no build, no flash: measure what the pedal runs")
    ap.add_argument("--no-flash", action="store_true", help="build only")
    ap.add_argument("--force-flash", action="store_true")
    ap.add_argument("--only", help="family or family:index list, e.g. 2 or 0:10,0:11")
    ap.add_argument("--sdram-cabinet", action="store_true",
                    help="measure cabinets as the second one of a chain (the first has its state in DTCM)")
    ap.add_argument("--vs", help="compare with this earlier result name when done")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    if not a.worktree and not a.ref:
        a.ref = a.name
    OUT.mkdir(parents=True, exist_ok=True)
    work = OUT / "builds" / a.name
    work.mkdir(parents=True, exist_ok=True)
    meta = {"name": a.name, "date": time.strftime("%Y-%m-%d %H:%M:%S")}
    last = OUT / "installed.json"
    if not a.bench_only:
        check_deps()
        log = work / "build.log"
        log.write_text("")
        print(f"[1/3] build {a.name}")
        image, label = build(a, work, log)
        digest = hashlib.sha256(image.read_bytes()).hexdigest()
        meta.update(source=label, image=str(image), sha256=digest)
        if a.no_flash:
            print(f"  {image}")
            return
        installed = json.loads(last.read_text()) if last.is_file() else {}
        if a.force_flash or installed.get("sha256") != digest or not bench_alive():
            print("[2/3] install (about a minute: do not unplug the pedal, do not stop this script)")
            flash(image)
            last.write_text(json.dumps(meta, indent=1))
            time.sleep(2)
        else:
            print("[2/3] the pedal already runs this build")
    else:
        installed = json.loads(last.read_text()) if last.is_file() else {}
        meta.update({k: installed.get(k) for k in ("source", "image", "sha256")})
        if installed.get("name") != a.name:
            print(f"  note: the last build installed by this script was {installed.get('name')!r}")
    if not bench_alive():
        sys.exit("the pedal does not answer the bench command: install a bench build first (close the GP-100 app)")
    print("[3/3] measure")
    results = measure(a, catalog(a))
    path = OUT / f"{a.name}.json"
    if a.only and path.is_file():                   # keep the other algorithms of an earlier full run
        old = json.loads(path.read_text())
        done = {(r["family"], r["index"]) for r in results}
        results = [r for r in old["results"] if (r["family"], r["index"]) not in done] + results
        results.sort(key=lambda r: (r["family"], r["index"]))
    path.write_text(json.dumps({"meta": meta, "results": results}, indent=1))
    print(f"  {path}")
    if a.vs:
        sh([sys.executable, HERE / "compare.py", OUT / f"{a.vs}.json", path])


if __name__ == "__main__":
    main()
