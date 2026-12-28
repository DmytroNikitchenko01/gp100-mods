"""Look for clicks: turn every knob, switch and tempo of one block while it plays, and find steps in the waveform.

  python clicklab.py build NAME --ref REF | --worktree     # -> $GP100_DEPS/render/NAME/events.so (host build)
  python clicklab.py scan NAME [6 7 8 fx | 7:3 fx:tape_echo] [--jobs 3] [--json OUT.json] [--min DB] [--only knob,walk,...]
  python clicklab.py vs A.json B.json                      # two scans side by side
  python clicklab.py same NAME OLD [6 7 8 fx]              # nothing turned: is the output of the two builds the same, bit by bit
  python clicklab.py long NAME [6 7 8 fx]                  # a minute untouched, and a chord dying in 40 s of silence

Events: `knob` one knob jumps between its ends and its middle, `walk` it turns from end to end one click every 4 blocks, `switch`
the footswitch at 7 speeds, `tempo` the tempo with Sync on. Signals: 100 + 233 Hz, 25 Hz for the times of delays, and (switch) a plucked chord that ends in silence.

What counts: all that a step adds above 5 kHz, where the two sines and a tape's pitch bend have nothing. `add` is the largest peak
there in dB against the output's own peak, `hf` the same against what the block makes there with the knob held still at any of the
visited values, `d2` the largest second difference against the still runs' (the method of c3fff98). A click is hf > 6 and add > -60.
Not clicks though listed: a crusher's Bits, and a delay's Time over a second or more, read at 40 times the speed.
"""
import argparse
import ctypes
import json
import sys
import zlib
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import DEPS, REPO, sh, stage_sources  # noqa: E402

HERE = Path(__file__).resolve().parent
FS, B = 44100, 64
KNOB, SWITCH, TEMPO = 0, 1, 2
LIB = None


class Event(ctypes.Structure):
    _fields_ = [("block", ctypes.c_int32), ("kind", ctypes.c_int32), ("index", ctypes.c_int32), ("value", ctypes.c_float)]


def build(name, ref):
    work = DEPS / "render" / name
    work.mkdir(parents=True, exist_ok=True)
    log = work / "events.log"
    log.write_text("")
    tree, label = stage_sources(ref, work)
    cm = work / "pic-build"
    if not (cm / "CMakeCache.txt").is_file():
        sh(["cmake", "-S", tree, "-B", cm, "-DBUILD_TESTING=OFF", "-DCMAKE_BUILD_TYPE=Release", "-DGP100_EFFECT_PROFILE=",
            "-DCMAKE_POSITION_INDEPENDENT_CODE=ON"], log)
    sh(["cmake", "--build", cm, "--target", "gp100_core", "--parallel", "3"], log)
    sh(["cc", "-shared", "-fPIC", "-O2", "-std=gnu11", f"-I{tree}", f"-I{cm / 'generated'}", HERE / "events.c", cm / "libgp100_core.a",
        "-lm", "-o", work / "events.so"], log)
    print(label, work / "events.so")


def load(name):
    global LIB
    LIB = ctypes.CDLL(str(DEPS / "render" / name / "events.so"))
    LIB.lab_name.restype = LIB.lab_parameter.restype = ctypes.c_char_p


def recipe(name):
    sys.path.insert(0, str(REPO / "src"))
    from gp100mods import fxbuilder as fx
    blob = fx.compile_recipe(fx.load_ogfx(fx.recipes_dir() / f"{name}.ogfx"))
    if not LIB.lab_recipe(blob, ctypes.c_size_t(len(blob))):
        raise SystemExit(f"{name}: refused")


def knobs(f, a, values=None):
    r = (ctypes.c_float * 3)()
    out = []
    for i in range(LIB.lab_parameters(f, a)):
        v = (ctypes.c_float * 16)(*values) if values is not None else None
        n = LIB.lab_parameter(f, a, i, v, r)
        out.append((n.decode() if n else "?", *(float(x) for x in r)))
    return out


def run(f, a, x, values=(), events=(), bpm=120, on=True):
    """x: mono or stereo float input. events: (block, kind, index, value), in order. Returns the stereo output."""
    x = np.asarray(x, np.float32)
    n = len(x) // B
    buf = np.ascontiguousarray((np.repeat(x[:, None], 2, 1) if x.ndim == 1 else x)[:n * B]).copy()
    v = (ctypes.c_float * 16)(*([float("nan")] * 16))
    for i, value in (values.items() if isinstance(values, dict) else enumerate(values)):
        v[i] = value
    ev = (Event * max(1, len(events)))(*[Event(*e) for e in events])
    r = LIB.lab_run(f, a, v, bpm, int(on), ev, len(events), buf.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), n)
    if r:
        raise RuntimeError(f"{f}:{a} {values}: error {r}")
    return buf


@lru_cache
def sines(blocks):
    t = np.arange(blocks * B) / FS
    return (0.15 * np.sin(2 * np.pi * 100 * t) + 0.15 * np.sin(2 * np.pi * 233 * t)).astype(np.float32)


@lru_cache
def pluck(blocks, sounding=1.5):
    """A chord of decaying strings, faded into digital silence after `sounding` seconds."""
    t = np.arange(blocks * B) / FS
    x = np.zeros_like(t)
    for f0 in (82.4, 123.5, 164.8, 207.7):
        for h in range(1, 7):
            x += np.sin(2 * np.pi * f0 * h * t + h) * np.exp(-t * (1.5 + 0.8 * h)) / h
    x *= 0.12 * np.clip(t / 0.004, 0, 1) * np.clip((sounding - t) / 0.05, 0, 1)
    return x.astype(np.float32)


@lru_cache
def slow(blocks):
    """For delay times: a tape sped up 40 times keeps this below what counts, a step does not."""
    return (0.25 * np.sin(2 * np.pi * 25 * np.arange(blocks * B) / FS)).astype(np.float32)


TAPS = 127
_n = np.arange(TAPS) - TAPS // 2
_h = -np.sinc(_n * 2 * 5000 / FS) * 2 * 5000 / FS
_h[TAPS // 2] += 1
_h *= np.blackman(TAPS)


def high(y):
    """What is above 5 kHz, delayed by nothing."""
    n = len(y) + TAPS
    size = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(y, size, axis=0) * np.fft.rfft(_h, size)[:, None], size, axis=0)[TAPS // 2:TAPS // 2 + len(y)]


def measures(y, start):
    """Peaks after sample `start`: level, above 5 kHz, second difference (and where the last two are)."""
    y = y.astype(np.float64)
    h = np.abs(high(y)[start:]).max(1)[:-TAPS]
    d = np.abs(np.diff(y, 2, axis=0)[start:]).max(1)
    return dict(peak=np.abs(y[start:]).max(), hf=h.max(), at=int(h.argmax()) + start, d2=d.max())


def db(x):
    return 20 * np.log10(max(x, 1e-12))


def score(y, stills, start):
    m = measures(y, start)
    s = [measures(q, start) for q in stills]
    peak = max(m["peak"], *(q["peak"] for q in s), 1e-3)
    ref = max(*(q["hf"] for q in s), 1e-5 * peak)
    ref2 = max(*(q["d2"] for q in s), 1e-7)
    return dict(add=round(db(m["hf"] / peak), 1), hf=round(db(m["hf"] / ref), 1), d2=round(db(m["d2"] / ref2), 1), at=round(m["at"] / FS, 4),
                gain=round(db(m["peak"] / max(q["peak"] for q in s)), 1))


def bases(ks, values_only=False):
    """Knob sets to test from: the defaults, and a loud wet one."""
    wet = {}
    for i, (n, lo, hi, d) in enumerate(ks):
        if n in ("Mix", "MIX", "Mix A", "Mix B", "E.Level", "Level") and lo <= 0 and hi >= 90:
            wet[i] = 70.0
        if n.startswith(("FdBk", "Feedbk", "Decay")) and lo <= 0 and hi >= 90:
            wet[i] = 75.0
    return [("", {})] + ([("wet", wet)] if wet else [])


SWITCHES = (3, 7, 20, 61, 200, 500, 900)     # blocks between two presses
START = 700                                    # blocks before the first event: 1 s


def cases(f, a, only):
    ks = knobs(f, a)
    for tag, base in bases(ks):
        full = {i: base.get(i, k[3]) for i, k in enumerate(ks)}
        for i, (n, lo, hi, d) in enumerate(ks):
            whole = n in ("Sync", "Trail") or hi - lo <= 8 and all(float(v).is_integer() for v in (lo, hi))
            stops = list(np.arange(lo, hi + 0.5)) if whole and hi - lo <= 8 else [lo, hi, (lo + hi) / 2 if hi - lo < 20 else round((lo + hi) / 2)]
            is_time = f in (7, 8) and n.startswith(("Time", "Pre")) or f == 6 and n in ("Time", "Delay", "Echo")
            sound = "slow" if is_time else "sines"
            if is_time and hi > 1000:
                stops += [250.0, 1000.0, 500.0]
            if "knob" in only and len(stops) > 1:
                seq = stops + stops[::-1] + stops[::2] + stops[1::2]
                seq = [v for k, v in enumerate(seq) if k == 0 or v != seq[k - 1]]
                ev = [(START + 691 * k + (k * 7) % 5, KNOB, i, float(v)) for k, v in enumerate(seq[1:])]
                yield dict(kind="knob", base=tag, knob=n, index=i, start={**full, i: float(seq[0])}, events=ev, stills=[{**full, i: float(v)} for v in stops],
                           blocks=START + 691 * len(seq), signal=sound)
            if "walk" in only and not whole:
                step = 1.0 if hi - lo > 20 else 0.1 if hi - lo > 2 else 0.01
                up = np.arange(lo, hi + step / 2, step)
                if len(up) > 200:
                    up = np.linspace(lo, hi, 200).round()
                path = list(up) + list(up[::-1])
                ev = [(START + 4 * k, KNOB, i, float(min(max(v, lo), hi))) for k, v in enumerate(path)]
                yield dict(kind="walk", base=tag, knob=n, index=i, start={**full, i: float(lo)}, events=ev,
                           stills=[{**full, i: float(v)} for v in up[::max(1, len(up) // 6)]], blocks=START + 4 * len(path) + 700, signal=sound)
        sync = [i for i, k in enumerate(ks) if k[0].startswith("Sync")]
        if "tempo" in only and sync:
            on = {**{i: v for i, v in full.items()}, **{i: 1.0 for i in sync}}
            on = {i: v for i, v in on.items() if not (f != 6 or True) or i in sync or not ks[i][0].startswith(("Time", "Rate", "Speed"))}
            tempi = [120, 90, 180, 60, 240, 121, 120]
            ev = [(START + 691 * k + k % 5, TEMPO, 0, float(v)) for k, v in enumerate(tempi[1:])]
            yield dict(kind="tempo", base=tag, knob="", index=-1, start=on, events=ev, stills=[on], tempi=tempi[:5],
                       blocks=START + 691 * len(tempi), signal="slow" if f == 7 else "sines")
        if "switch" in only:
            trail = [i for i, k in enumerate(ks) if k[0] == "Trail"]
            for t in ((0.0, 1.0) if trail else (None,)):
                values = {**full, **({trail[0]: t} if trail else {})}
                for every in SWITCHES:
                    for signal in ("sines", "pluck"):
                        n = 24 if every < 100 else 6
                        first = START if signal == "sines" else 300
                        ev = [(first + every * k, SWITCH, 0, float(k % 2)) for k in range(n)]
                        yield dict(kind="switch", base=tag, knob=f"{'' if t is None else 'Trail ' + 'off on'.split()[int(t)] + ' '}every {every}", index=-1,
                                   start=values, events=ev, stills=[values], dry=True, blocks=first + every * n + 700, signal=signal)


def work(job):
    name, what, only = job
    load(name)
    f, a = what
    if f == "fx":
        recipe(a)
        fam, alg, label = 6, 13, f"fx {a}"
    else:
        fam, alg = f, a
        label = f"{f}:{a} {(LIB.lab_name(f, a) or b"?").decode()}"
    out = []
    for c in cases(fam, alg, only):
        x = {"sines": sines, "pluck": pluck, "slow": slow}[c["signal"]](c["blocks"])
        y = run(fam, alg, x, c["start"], c["events"])
        stills = [run(fam, alg, x, s, bpm=t) for s in c["stills"] for t in c.get("tempi", [120])]
        if c.get("dry"):
            stills.append(np.repeat(x[:, None], 2, 1))
        start = c["events"][0][0] * B - 64
        out.append(dict(effect=label, kind=c["kind"], base=c["base"], knob=c["knob"], signal=c["signal"], finite=bool(np.isfinite(y).all()),
                        **score(y, stills, start)))
    return out


def pick(what):
    f, a = what
    if f == "fx":
        recipe(a)
        return 6, 13, f"fx {a}"
    return f, a, f"{f}:{a} {(LIB.lab_name(f, a) or b"?").decode()}"


def settings(ks, count=5):
    """Knob sets to hold: defaults, wet, the ends, the middle and some at random."""
    whole = [all(float(v).is_integer() for v in k[1:3]) for k in ks]
    def at(part):
        return {i: float(round(k[1] + p * (k[2] - k[1])) if w else k[1] + p * (k[2] - k[1])) for i, (k, w, p) in enumerate(zip(ks, whole, part))}
    rng = np.random.default_rng(1)
    full = {i: k[3] for i, k in enumerate(ks)}
    return [{**full, **b} for _, b in bases(ks)] + [at([p] * len(ks)) for p in (0, 0.5, 1)] + [at(rng.random(len(ks))) for _ in range(count)]


def same_work(job):
    name, old, what = job
    load(name)
    fam, alg, label = pick(what)
    x = 0.7 * sines(4200) + pluck(4200, 5)              # 6 s: every ring goes round
    bad = 0
    sets = settings(knobs(fam, alg))
    refused = 0
    for values in sets:
        out = []
        for lib in (old, name):
            load(lib)
            pick(what)
            try:
                out.append(run(fam, alg, x, values, bpm=97))
            except RuntimeError:                         # a value its rule does not allow
                out.append(None)
        if out[0] is None or out[1] is None:
            refused += 1
            bad += (out[0] is None) != (out[1] is None)
        else:
            bad += out[0].tobytes() != out[1].tobytes()
    return label, len(sets) - refused, bad


def long_work(job):
    name, what = job
    load(name)
    fam, alg, label = pick(what)
    rows = []
    for tag, values in [(t, {**{i: k[3] for i, k in enumerate(knobs(fam, alg))}, **b}) for t, b in bases(knobs(fam, alg))]:
        if tag:                                          # and the feedback at its end
            values = {**values, **{i: k[2] for i, k in enumerate(knobs(fam, alg)) if k[0].startswith(("FdBk", "Feedbk", "Decay", "Color"))}}
        for signal, x in (("sines", sines(41344) * np.clip(np.arange(41344 * B) / FS, 0, 1, dtype=np.float32)), ("pluck", pluck(28672, 2))):
            y = run(fam, alg, x, values)
            peak = np.abs(y).max()
            h = np.abs(high(y.astype(np.float64))).max(1)[:len(y) // 1024 * 1024 - 4096].reshape(-1, 1024).max(1)[8:]
            near = np.stack([np.roll(h, k) for k in (-4, -3, -2, 2, 3, 4)]).max(0)
            over = np.where(h > 1e-3 * peak, h / np.maximum(near, 1e-9), 0)[4:-4]
            k = int(over.argmax())
            end = np.abs(y[-FS:]).max()
            d = np.abs(np.diff(y[4 * FS:], axis=0)).max() if signal == "pluck" else 0
            rows.append(f"{label:26} {tag:4} {signal} peak {peak:5.2f} finite {np.isfinite(y).all()} sudden {db(over[k]) if over[k] else 0:5.1f} dB "
                        f"({db(h[k + 4] / peak):6.1f}) at {(k + 12) * 1024 / FS:5.1f} s, last second {db(end):6.1f} dB, late step {db(d):6.1f}")
    return rows


def targets(args):
    out = []
    for t in args or ["6", "7", "8", "fx"]:
        if t.startswith("fx:"):
            out.append(("fx", t[3:]))
        elif t == "fx":
            out += [("fx", p.stem) for p in sorted((REPO / "src/gp100mods/data/recipes").glob("*.ogfx"))]
        elif ":" in t:
            out.append(tuple(int(v) for v in t.split(":")))
        else:
            out += [(int(t), a) for a in range(LIB.lab_algorithms(int(t))) if not (int(t) == 6 and 13 <= a <= 28)]
    return out


def key(r):
    return (r["effect"], r["kind"], r["base"], r["knob"], r["signal"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["build", "scan", "vs", "same", "long"])
    ap.add_argument("name")
    ap.add_argument("what", nargs="*")
    ap.add_argument("--ref")
    ap.add_argument("--worktree", action="store_true")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--json")
    ap.add_argument("--min", type=float, default=6)
    ap.add_argument("--only", default="knob,walk,tempo,switch")
    a = ap.parse_args()
    if a.command == "build":
        return build(a.name, None if a.worktree else a.ref)
    if a.command == "vs":
        old, new = ({key(r): r for r in json.loads(Path(p).read_text())} for p in (a.name, a.what[0]))
        for k in sorted(old.keys() & new.keys(), key=lambda k: new[k]["add"] - old[k]["add"]):
            o, n = old[k], new[k]
            if abs(n["add"] - o["add"]) > 1 and max(n["hf"], o["hf"]) > a.min:
                print(f"{' '.join(k):70} add {o['add']:6} -> {n['add']:6}   hf {o['hf']:5} -> {n['hf']:5}   d2 {o['d2']:5} -> {n['d2']:5}")
        return
    load(a.name)
    if a.command == "same":
        with ProcessPoolExecutor(a.jobs) as pool:
            rows = list(pool.map(same_work, [(a.name, a.what[0], t) for t in targets(a.what[1:])]))
        for label, count, bad in rows:
            if bad or not count:
                print(f"{label:26} {bad} of {count} settings differ")
        return print(f"{len(rows)} effects, {sum(r[1] for r in rows)} settings, {sum(r[2] for r in rows)} differ")
    if a.command == "long":
        with ProcessPoolExecutor(a.jobs) as pool:
            for r in pool.map(long_work, [(a.name, t) for t in targets(a.what)]):
                print(*r, sep="\n")
        return
    rows = []
    with ProcessPoolExecutor(a.jobs) as pool:
        for r in pool.map(work, [(a.name, t, a.only.split(",")) for t in targets(a.what)]):
            rows += r
    if a.json:
        Path(a.json).write_text(json.dumps(rows))
    bad = sorted((r for r in rows if r["hf"] > a.min and r["add"] > -60 or not r["finite"]), key=lambda r: -r["add"])
    print(f"{len(rows)} cases, {len(bad)} with a click")
    for r in bad:
        print(f"{r['effect']:24} {r['kind']:6} {r['base']:3} {r['knob']:18} {r['signal']:5} add {r['add']:6} hf {r['hf']:5} d2 {r['d2']:5} at {r['at']:8} gain {r['gain']}"
              + ("" if r["finite"] else "  NOT FINITE"))


if __name__ == "__main__":
    main()
