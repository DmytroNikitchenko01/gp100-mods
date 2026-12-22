"""Measure the sound of effect algorithms built by render.py on synthetic signals; optionally keep the WAVs to listen to.

  python dsplab.py NAME 2:14 1:0            # algorithms as FAMILY:INDEX
  python dsplab.py NAME --family 2          # every algorithm of a family (--all: every family but the cabinet)
  python dsplab.py NAME 2:14 --set 0=99     # knobs other than the defaults (index=value, the params JSON's order)
  python dsplab.py NAME --all --vs base     # print what changed against an earlier dsplab run of another build

Tests (--tests, default all), each on the left output (both channels feed the effect, as on the pedal):
  thd    stepped sines 109..8999 Hz at -10 dBFS. gain (dB at 1 kHz), thd (harmonics below Nyquist, dB re the
         fundamental), alias (everything that is not DC, the fundamental or a harmonic: folded harmonics, noise,
         modulation sidebands, dB re fundamental; alias_peak: the largest single such line). Worst over the steps.
  zip    every continuous knob swept min->max in ~100 integer steps over 2 s ("slow"), held, then max->min in
         0.5 s ("fast"), on a 233 Hz tone; rendered again with a new tiny step every block (a continuous knob). zip =
         non-harmonic energy of the difference, dB re the output, 95th percentile while the knob moves: what the
         steps add (zipper, clicks). About -60 inaudible, -40 audible on a clean tone, -25 obvious.
  quiet  a pluck, 8 s of digital silence, then sines at -60 and -80 dBFS: denormal output samples, DC and level in the
         last second of silence (dBFS), gain and noise (dB re fundamental) at low level
  imp    an impulse (0.5) and 12 s of silence: peak, t60 (s to -60 dB below the peak), level of the last second (dBFS),
         growth (dB of the late tail above the early response: > 0 suspicious), non-finite samples
  level  plucked notes and a strummed chord: RMS out minus in (dB), peak out (dBFS)
Results: $GP100_DEPS/render/NAME/dsplab.json (merged per algorithm and knob set). --wav keeps the outputs in
$GP100_DEPS/render/NAME/dsplab/F-A/. Host build (render.py): close to the pedal, not bit-exact. Needs numpy.
"""
import argparse
import json
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DEPS, REPO  # noqa: E402
from pitchlab import pluck  # noqa: E402

SR = 44100
FLT_MIN = 1.17549435e-38
THD_FREQS = (109.3, 441.7, 1003.1, 2511.9, 4987.3, 8999.7)
THD_AMP = 10 ** (-10 / 20)
THD_STEP = 0.8
ZIP_F0, ZIP_AMP = 233.08, 0.25
CABINET = 4


# ---------- WAV ----------
def write_wav(path: Path, x: np.ndarray):
    x = np.asarray(x, dtype="<f4")
    ch = 1 if x.ndim == 1 else x.shape[1]
    data = x.tobytes()
    hdr = b"RIFF" + (36 + len(data)).to_bytes(4, "little") + b"WAVEfmt " + (16).to_bytes(4, "little") + \
        (3).to_bytes(2, "little") + ch.to_bytes(2, "little") + SR.to_bytes(4, "little") + \
        (SR * 4 * ch).to_bytes(4, "little") + (4 * ch).to_bytes(2, "little") + (32).to_bytes(2, "little") + \
        b"data" + len(data).to_bytes(4, "little")
    path.write_bytes(hdr + data)


def read_stereo(path: Path) -> np.ndarray:
    b = path.read_bytes()
    i = 12
    while i < len(b):
        cid, size = b[i:i + 4], int.from_bytes(b[i + 4:i + 8], "little")
        if cid == b"data":
            return np.frombuffer(b[i + 8:i + 8 + size], "<f4").astype(np.float64).reshape(-1, 2)
        i += 8 + size + (size & 1)
    raise ValueError(f"{path}: no data")


# ---------- signals ----------
def tone(f, seconds, amp):
    t = np.arange(int(round(seconds * SR))) / SR
    return amp * np.sin(2 * np.pi * f * t)


def sig_thd():
    return np.concatenate([tone(f, THD_STEP, THD_AMP) for f in THD_FREQS])


def sig_zip(seconds=6.0):
    return tone(ZIP_F0, seconds, ZIP_AMP)


def sig_quiet():
    rng = np.random.default_rng(7)
    p = pluck(220.0, 0.5, rng, 0.3)
    return np.concatenate([np.zeros(int(0.1 * SR)), p, np.zeros(int(8.0 * SR)), tone(1000.0, 2.0, 1e-3),
                           tone(1000.0, 2.0, 1e-4), np.zeros(int(1.0 * SR))])


QUIET_SIL = (7.6, 8.6)      # last second of the silence (s)
QUIET_60 = (9.1, 10.5)
QUIET_80 = (11.1, 12.5)


def sig_imp():
    x = np.zeros(int(12.1 * SR))
    x[int(0.1 * SR)] = 0.5
    return x


def sig_level():
    rng = np.random.default_rng(1)
    plucks = np.zeros(int(6.0 * SR))
    for k, f in enumerate([82.41, 110.0, 146.83, 196.0, 246.94, 329.63, 196.0, 110.0]):
        at = int((0.3 + 0.62 * k + 0.013 * k * k) * SR)
        p = pluck(f, 0.6, rng)
        plucks[at:at + len(p)] += p[: len(plucks) - at]
    chord = np.zeros(int(4.0 * SR))
    for k, f in enumerate([82.41, 123.47, 164.81, 207.65, 246.94, 329.63]):
        at = int((0.2 + 0.012 * k) * SR)
        p = pluck(f, 3.5, rng, 0.25)
        chord[at:at + len(p)] += p[: len(chord) - at]
    return np.concatenate([plucks, chord])


SIGNALS = {"thd": sig_thd, "zip": sig_zip, "quiet": sig_quiet, "imp": sig_imp, "level": sig_level}


def signal_path(kind: str) -> Path:
    d = DEPS / "render" / "signals"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"dsplab_{kind}.wav"
    if not p.is_file():
        write_wav(p, SIGNALS[kind]())
    return p


# ---------- analysis ----------
def bh4(n):
    k = np.arange(n) / n * 2 * np.pi
    return 0.35875 - 0.48829 * np.cos(k) + 0.14128 * np.cos(2 * k) - 0.01168 * np.cos(3 * k)


def line_split(seg: np.ndarray, f0: float, half_bins: int = 6):
    """Power of DC, the fundamental, its harmonics below Nyquist, the rest; and the largest line of the rest."""
    n = len(seg)
    spec = np.abs(np.fft.rfft(seg * bh4(n))) ** 2
    df = SR / n
    k = np.arange(len(spec))
    dc = k * df < 25.0
    fund = np.abs(k - f0 / df) <= half_bins
    harm = np.zeros_like(fund)
    h = 2
    while h * f0 < SR / 2 - half_bins * df:
        harm |= np.abs(k - h * f0 / df) <= half_bins
        h += 1
    rest = ~(dc | fund | harm)
    peak = spec[rest].max() if rest.any() else 0.0
    return spec[fund].sum(), spec[harm].sum(), spec[rest].sum(), peak * 3.0   # a BH4 line spans ~3 bins of power


def db(x, floor=1e-30):
    return float(10 * np.log10(max(x, floor)))


def analyse_thd(y, x):
    out = []
    n = 16384
    for i, f in enumerate(THD_FREQS):
        end = int(round((i + 1) * THD_STEP * SR))
        seg, ref = y[end - n:end, 0], x[end - n:end]
        fo, ho, ro, po = line_split(seg, f)
        fi, _, _, _ = line_split(ref, f)
        out.append(dict(f=f, gain=db(fo) - db(fi), thd=db(ho) - db(fo), alias=db(ro) - db(fo),
                        alias_peak=db(po) - db(fo)))
    at1k = out[2]
    worst = max(out, key=lambda r: r["alias"])
    return dict(gain=round(at1k["gain"], 2), thd=round(at1k["thd"], 1), alias_1k=round(at1k["alias"], 1),
                alias_2k5=round(out[3]["alias"], 1),
                alias=round(worst["alias"], 1), alias_f=worst["f"],
                alias_peak=round(max(r["alias_peak"] for r in out), 1),
                steps=[{k: round(v, 2) for k, v in r.items()} for r in out])


def frames_resid(d, ref, f0=ZIP_F0, n=4096, hop=1024):
    """Per frame: non-harmonic power of d (the stair minus the continuous output), dB re the power of ref."""
    w = bh4(n)
    df = SR / n
    k = np.arange(n // 2 + 1)
    mask = (k * df < 25.0) | (np.abs(((k * df + f0 / 2) % f0) - f0 / 2) <= 4 * df)
    t, r = [], []
    for s in range(0, len(d) - n, hop):
        tot = (np.abs(np.fft.rfft(ref[s:s + n] * w)) ** 2).sum()
        spec = np.abs(np.fft.rfft(d[s:s + n] * w)) ** 2
        t.append((s + n / 2) / SR)
        r.append(db(spec[~mask].sum()) - db(tot) if tot > 1e-12 else -200.0)
    return np.array(t), np.array(r)


def knob_steps(p):
    lo, hi = float(p["min"]), float(p["max"])
    if all(float(v).is_integer() for v in (p["min"], p["max"], p["default"])):
        vals = np.unique(np.round(np.linspace(lo, hi, min(101, int(hi - lo) + 1))))
    else:
        vals = np.unique(np.round(np.linspace(lo, hi, 100), 1))
    return [float(v) for v in vals]


def fmt_val(v):
    return f"{int(v)}" if float(v).is_integer() else f"{v:.6g}"


# ---------- runner ----------
class Lab:
    def __init__(self, name, params, sets, keep_wav):
        self.exe = DEPS / "render" / name / "render"
        if not self.exe.is_file():
            sys.exit(f"{self.exe} missing: run 'render.py build {name} ...' first")
        self.name, self.params, self.sets, self.keep = name, params, sets, keep_wav
        self.wavdir = DEPS / "render" / name / "dsplab"

    def run(self, fam, alg, kind, args, tag):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "out.wav"
            r = subprocess.run([str(self.exe), str(fam), str(alg), str(signal_path(kind)), str(out),
                                *[f"{k}={fmt_val(v)}" for k, v in self.sets.items()], *args],
                               capture_output=True, text=True)
            if r.returncode:
                raise RuntimeError((r.stderr or r.stdout).strip()[-300:])
            y = read_stereo(out)
            if self.keep:
                dst = self.wavdir / f"{fam}-{alg}"
                dst.mkdir(parents=True, exist_ok=True)
                write_wav(dst / f"{tag}.wav", y)
            return y

    def thd(self, fam, alg, meta):
        y = self.run(fam, alg, "thd", [], "thd")
        return analyse_thd(y, SIGNALS["thd"]())

    def zip(self, fam, alg, meta):
        """Each knob: a staircase sweep (integer steps, as the pedal sends them) and the same sweep in tiny steps every
        block (a continuous knob). zip = non-harmonic energy of their difference, dB re the continuous output, 95th
        percentile of 93 ms frames while the knob moves: what the steps add (zipper, clicks)."""
        res = {}
        for p in meta["params"]:
            if "choices" in p or p["index"] in self.sets:          # switches and note values: not knobs
                continue
            steps = knob_steps(p)
            if len(steps) < 3:
                continue
            i, n = p["index"], len(steps)
            up_t = 1.5 + 2.0 * np.arange(n) / n
            down_t = 4.0 + 0.5 * np.arange(n) / n
            stair = [f"{i}={fmt_val(steps[0])}"]
            for t, v in zip(up_t, steps):
                stair += [f"@{t:.5f}", f"{i}={fmt_val(v)}"]
            for t, v in zip(down_t, steps[::-1]):
                stair += [f"@{t:.5f}", f"{i}={fmt_val(v)}"]
            # continuous: through the middle of each stair, a new value every block (64 frames)
            fine = [f"{i}={fmt_val(steps[0])}"]
            for t0, t1, seq in ((1.5, 3.5, steps), (4.0, 4.5, steps[::-1])):
                tc = t0 + (t1 - t0) * (np.arange(n) + 0.5) / n
                for b in np.arange(t0, t1, 64 / SR):
                    v = float(np.interp(b, tc, seq))
                    v = min(max(v, float(p["min"])), float(p["max"]))
                    fine += [f"@{b:.6f}", f"{i}={v:.6f}"]
            y = self.run(fam, alg, "zip", stair, f"zip_p{i}")[:, 0]
            yf = self.run(fam, alg, "zip", fine, f"zipfine_p{i}")[:, 0]
            t, r = frames_resid(y - yf, yf)
            slow, fast = (t > 1.55) & (t < 3.45), (t > 4.05) & (t < 4.45)
            ok = r > -199
            def pct(sel):
                sel = sel & ok
                return round(float(np.percentile(r[sel], 95)), 1) if sel.any() else None
            res[p["name"]] = dict(index=i, slow=pct(slow), fast=pct(fast))
        def worst_of(kv):
            vals = [v for v in (kv[1]["slow"], kv[1]["fast"]) if v is not None]
            return max(vals) if vals else -300
        worst = max(res.items(), key=worst_of, default=None)
        return dict(knobs=res, worst=worst[0] if worst else None, worst_db=worst_of(worst) if worst else None)

    def quiet(self, fam, alg, meta):
        y = self.run(fam, alg, "quiet", [], "quiet")
        x = SIGNALS["quiet"]()
        L = y[:, 0]
        a = np.abs(y)
        den = int(np.count_nonzero((a > 0) & (a < FLT_MIN)))
        s0, s1 = (int(v * SR) for v in QUIET_SIL)
        sil = L[s0:s1]
        res = dict(denormals=den, nonfinite=int(np.count_nonzero(~np.isfinite(y))),
                   sil_rms=round(db(np.mean(sil ** 2)), 1), sil_dc=round(20 * np.log10(abs(np.mean(sil)) + 1e-15), 1),
                   sil_peak=round(20 * np.log10(np.max(np.abs(sil)) + 1e-15), 1))
        for tag, (a0, a1) in (("m60", QUIET_60), ("m80", QUIET_80)):
            i0, i1 = int(a0 * SR), int(a0 * SR) + 32768
            fo, ho, ro, _ = line_split(L[i0:i1], 1000.0)
            fi, _, _, _ = line_split(x[i0:i1], 1000.0)
            res[f"{tag}_gain"] = round(db(fo) - db(fi), 1)
            res[f"{tag}_thd"] = round(db(ho) - db(fo), 1)
            res[f"{tag}_noise"] = round(db(ro) - db(fo), 1)
        return res

    def imp(self, fam, alg, meta):
        y = self.run(fam, alg, "imp", [], "imp")
        p = np.mean(y ** 2, axis=1)
        w = int(0.02 * SR)
        env = np.array([np.mean(p[i:i + w]) for i in range(0, len(p) - w, w)])
        envdb = 10 * np.log10(env + 1e-30)
        k = int(np.argmax(envdb))
        above = np.nonzero(envdb > envdb[k] - 60)[0]
        t60 = (above[-1] - k + 1) * 0.02 if len(above) else 0.0
        early = envdb[: int(1.0 / 0.02)].max()
        late = envdb[int(6.0 / 0.02):].max()
        return dict(peak=round(20 * np.log10(np.max(np.abs(y)) + 1e-15), 1), t60=round(t60, 2),
                    last_s=round(db(np.mean(p[-SR:])), 1), growth=round(float(late - early), 1),
                    nonfinite=int(np.count_nonzero(~np.isfinite(y))),
                    denormals=int(np.count_nonzero((np.abs(y) > 0) & (np.abs(y) < FLT_MIN))))

    def level(self, fam, alg, meta):
        y = self.run(fam, alg, "level", [], "level")
        x = SIGNALS["level"]()
        n1 = int(6.0 * SR)
        res = {}
        for tag, sl in (("plucks", slice(0, n1)), ("chord", slice(n1, None))):
            xi = x[sl]
            res[f"{tag}_gain"] = round(db(np.mean(y[sl, 0] ** 2)) - db(np.mean(xi ** 2)), 1)
            res[f"{tag}_gain_r"] = round(db(np.mean(y[sl, 1] ** 2)) - db(np.mean(xi ** 2)), 1)
        res["peak"] = round(20 * np.log10(np.max(np.abs(y)) + 1e-15), 1)
        return res


def load_params():
    d = json.loads((REPO / "src" / "gp100mods" / "data" / "opengp100_params.json").read_text())
    algs = {}
    for fam in d["families"]:
        for a in fam["algorithms"]:
            if a["available"] and not a["user_slot"] and a["name"]:
                algs[(fam["id"], a["index"])] = dict(name=a["name"], family_name=fam["name"], params=a["params"])
    return algs


def summary_line(key, r):
    def g(t, k, f="{:6.1f}"):
        v = r.get(t, {}).get(k) if isinstance(r.get(t), dict) else None
        return f.format(v) if isinstance(v, (int, float)) else f"{'-':>6}"
    z = r.get("zip", {})
    zw = f"{z.get('worst_db', 0) or 0:5.1f} {str(z.get('worst'))[:8]:8}" if z else f"{'-':>14}"
    err = f"  ERROR {r['error']}" if r.get("error") else ""
    return (f"{key:6} {r.get('name', '')[:13]:13} {g('thd', 'gain')} {g('thd', 'thd')} {g('thd', 'alias_2k5')} {g('thd', 'alias')}"
            f" {g('thd', 'alias_peak')}  {zw} {g('quiet', 'sil_rms')} {g('quiet', 'denormals', '{:6d}')}"
            f" {g('quiet', 'm60_noise')} {g('imp', 't60')} {g('imp', 'growth')} {g('level', 'plucks_gain')}"
            f" {g('level', 'peak')}{err}")


HEADER = (f"{'alg':6} {'name':13} {'gain':>6} {'thd':>6} {'a@2k5':>6} {'a.max':>6} {'a.pk':>6}  {'zip dB knob':14} {'silrms':>6}"
          f" {'denorm':>6} {'n@-60':>6} {'t60':>6} {'growth':>6} {'lvl dB':>6} {'peak':>6}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    ap.add_argument("algs", nargs="*", help="FAMILY:INDEX")
    ap.add_argument("--family", type=int, action="append")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--tests", default="thd,zip,quiet,imp,level")
    ap.add_argument("--set", nargs="*", default=[], help="index=value knob settings for every test")
    ap.add_argument("--wav", action="store_true", help="keep the output WAVs")
    ap.add_argument("--vs", help="compare with dsplab.json of this earlier render build")
    ap.add_argument("--jobs", type=int, default=8)
    a = ap.parse_args()
    params = load_params()
    keys = [tuple(int(v) for v in s.split(":")) for s in a.algs]
    if a.all:
        keys += [k for k in params if k[0] != CABINET]
    for f in a.family or []:
        keys += [k for k in params if k[0] == f]
    keys = sorted(set(keys))
    if not keys and not a.vs:
        sys.exit("no algorithms: give FAMILY:INDEX, --family or --all")
    sets = {int(s.split("=")[0]): float(s.split("=")[1]) for s in a.set}
    tag = "" if not sets else " " + " ".join(f"{k}={fmt_val(v)}" for k, v in sorted(sets.items()))
    lab = Lab(a.name, params, sets, a.wav)
    tests = a.tests.split(",")
    for t in tests:
        signal_path(t)

    def one(key):
        meta = params.get(key)
        if meta is None:
            return key, dict(error="not in the params JSON")
        r = dict(name=meta["name"], family_name=meta["family_name"])
        for t in tests:
            try:
                r[t] = getattr(lab, t)(*key, meta)
            except Exception as e:  # noqa: BLE001
                r["error"] = f"{t}: {e}"
                break
        return key, r

    results = {}
    if keys:
        print(HEADER)
        with ThreadPoolExecutor(a.jobs) as ex:
            for key, r in ex.map(one, keys):
                k = f"{key[0]}:{key[1]}{tag}"
                results[k] = r
                print(summary_line(k, r), flush=True)
    path = DEPS / "render" / a.name / "dsplab.json"
    old = json.loads(path.read_text()) if path.is_file() else {}
    for k, r in results.items():
        old.setdefault(k, {}).update(r)
    path.write_text(json.dumps(old, indent=1))
    print(f"{path}")
    if a.vs:
        other = json.loads((DEPS / "render" / a.vs / "dsplab.json").read_text())
        print(f"\n{a.vs} -> {a.name}: metrics that moved (gain/level > 0.3 dB, thd/alias/zip/noise > 3 dB, t60 > 10 %)")
        for k in sorted(set(old) & set(other), key=lambda s: tuple(int(v) for v in s.split()[0].split(":"))):
            if results and k not in results:
                continue
            diffs = []
            for t in ("thd", "quiet", "imp", "level"):
                A, B = other[k].get(t, {}), old[k].get(t, {})
                for m, va in A.items():
                    vb = B.get(m)
                    if not isinstance(va, (int, float)) or not isinstance(vb, (int, float)) or m.endswith("_f"):
                        continue
                    lim = 0.3 if "gain" in m or m == "peak" else (0.1 * max(abs(va), 0.1) if m == "t60" else 3.0)
                    if m in ("denormals", "nonfinite"):
                        lim = 0
                    if abs(vb - va) > lim:
                        diffs.append(f"{t}.{m} {va:g}->{vb:g}")
            za, zb = other[k].get("zip", {}).get("knobs", {}), old[k].get("zip", {}).get("knobs", {})
            for knob in za:
                if knob in zb:
                    for m in ("slow", "fast"):
                        if za[knob][m] is not None and zb[knob][m] is not None and abs(zb[knob][m] - za[knob][m]) > 3:
                            diffs.append(f"zip.{knob}.{m} {za[knob][m]:g}->{zb[knob][m]:g}")
            if diffs:
                print(f"  {k:6} {old[k].get('name', '')[:13]:13} " + "; ".join(diffs))


if __name__ == "__main__":
    main()
