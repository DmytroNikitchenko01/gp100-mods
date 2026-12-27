"""Converts a Neural Amp Modeler A2-Lite capture (.nam) to the pedal's capture file (.a2f, see a2f_blob.h in the firmware):
the weights as float32 for tone3000's kernel, with the pedal's input and output level matching folded in.

The checks, the float model and the calibration signal are adapted from OpenGP5/NAM-Loader's tools (a2_export.py, a2q_export.py, calib_synth.py), MIT licence:
Copyright (c) 2026 the NAM Loader contributors. The licence text is in the firmware folder
(firmware/opengp100/sources/audio/effects/nam/NOTICE-NAM.md; a copy ships as data/NOTICE-NAM.md).

Changes: one module, no soundfile (the ranges are measured with the made-up calibration signal, "synth"), a function
instead of a command line, and plain ValueError messages a user can read.
"""
from __future__ import annotations

import json
import math
import struct
import zlib

import numpy as np

from ..i18n import tr

PEDAL_INPUT_DBU = 7.1
OUTPUT_LEVEL = -20.0
OUTPUT_PEAK_MAX = -3.0
PLAY_SCALE = 0.17782794100389229
KW = ((1.53512485958697, -2.69169618940638, 1.19839281085285, -1.69065929318241, 0.73248077421585),
      (1.0, -2.0, 1.0, -1.99004745483398, 0.99007225036621))
CAPTURE_NAME_BYTES = 24
A2F_WEIGHTS = 1871
MAX_FILE_BYTES = 8192   # one flash slot on the pedal
MAGIC = b"A2F1"


# ---- what a user reads when a file does not work ----
def _look_for_a2() -> str:
    return tr("The pedal plays only the small A2 kind (A2-Lite). Look for an A2 capture of this amp.")


def wrong_kind(what: str) -> ValueError:
    """A capture that is fine, but not for this pedal."""
    return ValueError(what + " " + _look_for_a2())


def damaged(why: str) -> ValueError:
    return ValueError(tr("This .nam file is damaged or incomplete ({why}). Download it again, or choose another capture.", why=why))


# ---- NAM file checks (a2_export.py) ----
def f32(v):
    try:
        y = struct.unpack('<f', struct.pack('<f', float(v)))[0]
    except (ValueError, OverflowError):                 # no number, or too big a one
        y = math.nan
    if not math.isfinite(y):
        raise damaged(tr('non-finite weight'))
    return y


def pick_wavenet(d, width):
    if d.get('architecture') == 'SlimmableContainer':
        subs = [s['model'] for s in d['config']['submodels']]
        ws = {s['config']['layers'][0]['channels']: s for s in subs}
        if width not in ws:
            raise wrong_kind(tr("This A2 capture does not have the small part that the pedal plays."))
        return ws[width]
    return d


def other_layout(why: str) -> ValueError:
    return wrong_kind(tr("This NAM capture is built differently ({why}).", why=why))


def check_a2(m):
    cfg = m['config']
    if len(cfg['layers']) > 1 or 'head_size' in cfg['layers'][0]:    # A1, whatever its size: standard, lite, feather, nano
        raise wrong_kind(tr("This is an older NAM capture (A1, for example a standard one)."))
    if cfg.get('head') is not None:
        raise other_layout(tr('top-level head unsupported'))
    L = cfg['layers'][0]
    C = L['channels']
    nl = len(L['dilations'])
    ks = L.get('kernel_sizes') or ([L['kernel_size']] * nl if isinstance(L.get('kernel_size'), int) else L['kernel_size'])
    acts = L['activation'] if isinstance(L['activation'], list) else [L['activation']] * nl
    gm = L.get('gating_mode', ['none'] * nl)
    gm = gm if isinstance(gm, list) else [gm] * nl
    ok = (L['input_size'] == 1 and L['condition_size'] == 1 and L.get('bottleneck', C) == C
          and L['head']['out_channels'] == 1 and L['head'].get('bias', True)
          and L['layer1x1']['active'] and L['layer1x1'].get('groups', 1) == 1
          and not L['head1x1']['active'] and L.get('groups_input', 1) == 1
          and L.get('groups_input_mixin', 1) == 1 and len(ks) == nl
          and all(g == 'none' for g in gm)
          and all(a.get('type') == 'LeakyReLU' for a in acts)
          and not any(v.get('active') for k, v in L.items() if k.endswith('_film') and isinstance(v, dict)))
    if not ok:
        raise other_layout(tr("another kind of layers"))
    slopes = {a.get('negative_slope', 0.01) for a in acts}
    if len(slopes) != 1:
        raise other_layout(tr('mixed LeakyReLU slopes unsupported'))
    KH = L['head']['kernel_size']
    n = C + sum(C * C * k + C + C + C * C + C for k in ks) + C * KH + 1 + 1
    w = [f32(v) for v in m['weights']]
    if len(w) != n:
        raise damaged(tr("expected {needed} weights, got {count}", needed=n, count=len(w)))
    if abs(w[-1] - cfg.get('head_scale', w[-1])) > 1e-5:
        raise damaged(tr('head_scale in weights disagrees with config'))
    if (m.get('sample_rate') or 48000) != 48000:
        raise wrong_kind(tr("This capture was made for another sample rate ({rate} Hz instead of 48000).", rate=m["sample_rate"]))
    return dict(C=C, NL=nl, K=ks, D=L['dilations'], KH=KH, slope=slopes.pop(), w=w)



# ---- what the pedal's kernel plays (firmware t3k/nam_a2lite.c) ----
# Its layer layout is compiled in, not read from the capture file: only the weights travel. So a capture whose weight
# count happens to match but whose layers differ would load and play wrongly; it is refused here instead.
PEDAL_CHANNELS = 3
PEDAL_KERNELS = (6,) * 14 + (15, 15) + (6,) * 7
PEDAL_DILATIONS = (1, 3, 7, 17, 41, 101, 239) * 2 + (1, 13) + (1, 3, 7, 17, 41, 101, 239)
PEDAL_HEAD_KERNEL = 16
PEDAL_SLOPE = 0.01


def check_pedal_layout(a):
    """check_a2's description of a capture -> the same, or ValueError when the pedal's kernel cannot play it."""
    if a['C'] != PEDAL_CHANNELS:
        raise wrong_kind(tr("This NAM capture has another size than the pedal can play ({count} channels instead of {channels}).",
                            channels=PEDAL_CHANNELS, count=a["C"]))
    if tuple(a['K']) != PEDAL_KERNELS or tuple(a['D']) != PEDAL_DILATIONS or a['KH'] != PEDAL_HEAD_KERNEL:
        raise other_layout(tr("other kernel sizes or dilations"))
    if abs(a['slope'] - PEDAL_SLOPE) > 1e-9:
        raise other_layout(tr("LeakyReLU slope {slope} instead of {needed}", needed=PEDAL_SLOPE, slope=a["slope"]))
    return a


# ---- float model and ranges (a2q_export.py) ----
def unpack(a):
    C, w = a['C'], np.asarray(a['w'], np.float64)
    p = 0
    def take(n, shape):
        nonlocal p
        v = w[p:p + n].reshape(shape); p += n; return v
    m = dict(C=C, rech=take(C, (C,)), layers=[])
    for K, D in zip(a['K'], a['D']):
        m['layers'].append(dict(K=K, D=D, W=take(C * C * K, (C, C, K)), b=take(C, (C,)), mix=take(C, (C,)),
                                l1w=take(C * C, (C, C)), l1b=take(C, (C,))))
    m['hw'] = take(C * a['KH'], (C, a['KH'])); m['hb'] = take(1, (1,))[0]; m['hs'] = take(1, (1,))[0]
    assert p == len(w)
    m['slope'], m['KH'] = a['slope'], a['KH']
    return m


def forward_float(m, u):
    """float64 layer-major forward == a2_lite.c with prime (NAM pad_start). Returns y, ranges."""
    rf = m['KH'] + sum((L['K'] - 1) * L['D'] for L in m['layers'])
    up = np.concatenate([np.zeros(rf - 1), u.astype(np.float64)])
    def delay(v, s):
        return v if s == 0 else np.concatenate([np.zeros((v.shape[0], s)), v[:, :-s]], 1)
    x = m['rech'][:, None] * up[None]
    head = np.zeros_like(x)
    R = dict(x=[], z=[], a=[])
    for L in m['layers']:
        R['x'].append(np.abs(x).max())
        z = L['b'][:, None] + L['mix'][:, None] * up[None]
        for k in range(L['K']):
            z += L['W'][:, :, k] @ delay(x, (L['K'] - 1 - k) * L['D'])
        a = np.where(z > 0, z, m['slope'] * z)
        R['z'].append(np.abs(z).max()); R['a'].append(np.abs(a).max())
        head += a
        x = x + L['l1w'] @ a + L['l1b'][:, None]
    R['x'].append(np.abs(x).max())
    R['head'] = np.abs(head).max()
    y = m['hb'] + sum(m['hw'][:, k] @ delay(head, m['KH'] - 1 - k) for k in range(m['KH']))
    return (m['hs'] * y)[rf - 1:], R


# ---- calibration signal (calib_synth.py) ----
SR = 48000


def lcg(state):
    state[0] = (1664525 * state[0] + 1013904223) & 0xFFFFFFFF
    return state[0] / 4294967296.0 - 0.5            # -0.5 .. 0.5


def pluck(out, start, period, length, amp, st):
    """one Karplus-Strong string: a noise burst through a delay line with a two-point average"""
    buf = [lcg(st) for _ in range(period)]
    i = 0
    for n in range(length):
        if start + n >= len(out): break
        a = buf[i]; b = buf[(i + 1) % period]
        out[start + n] += amp * a
        buf[i] = 0.4985 * (a + b)
        i = (i + 1) % period


def calib_signal():
    st = [12345]
    n_pl, n_sw, n_no = 6 * SR, 3 * SR, 2 * SR
    pl = [0.0] * n_pl
    chords = [(218, 163, 109), (146, 98, 73), (436, 327, 245), (97, 65, 49), (290, 218, 184), (122, 91, 61),
              (183, 137, 92), (82, 61, 41), (326, 244, 163), (109, 82, 55), (245, 184, 123), (73, 55, 41)]
    for k, ch in enumerate(chords):                  # a chord every half second, the strings 15 ms apart
        for j, p in enumerate(ch):
            pluck(pl, k * SR // 2 + j * 720, p, SR, 1.0, st)
    peak = max(abs(v) for v in pl)
    sig = [v / peak * 0.99 for v in pl]
    x, y = 1.0, 0.0                                  # sweep: "magic circle" oscillator, e from ~20 Hz to ~8 kHz
    e = 0.0026                                       # (its amplitude grows to 1/sqrt(1 - e^2/4): 1.155 at the end)
    g = float.fromhex("0x1.0002b58041b9bp+0")        # (1 / 0.0026) ** (1 / n_sw), written out: no pow() to differ
    for _ in range(n_sw):
        x += e * y; y -= e * x
        sig.append(0.85 * x)
        e *= g
    for n in range(n_no):                            # noise, near full scale then 20 dB down
        v = lcg(st) + lcg(st) + lcg(st) + lcg(st)    # -2 .. 2, roughly Gaussian
        sig.append(v * (0.45 if n < SR else 0.045))
    return sig



# ---- level matching and the capture file ----
def calibration_gain(nam, pedal_dbu=PEDAL_INPUT_DBU):
    """The input gain that makes the pedal drive a capture as hard as it was recorded: its metadata says what level
    its full scale was (input_level_dbu); the pedal's is pedal_dbu. 1.0 for a capture without that (uncalibrated)."""
    dbu = (nam.get('metadata') or {}).get('input_level_dbu')
    return 10 ** ((pedal_dbu - float(dbu)) / 20) if isinstance(dbu, (int, float)) else 1.0


def output_level(m):
    """The capture's loudness (K-weighted, dB) and peak (dBFS) for the first 3 s of the calibration signal (plucked
    chords) at PLAY_SCALE, the first 50 ms left out. Written out sample by sample: gp5nam.js outputLevel() does the
    very same sums. Returns the gain (dB, to 0.01) that puts it at OUTPUT_LEVEL with its peak at most OUTPUT_PEAK_MAX."""
    y, _ = forward_float(m, np.array(calib_signal()[:3 * 48000]) * PLAY_SCALE)
    y = [float(v) for v in y[2400:]]
    kw = y
    for b0, b1, b2, a1, a2 in KW:
        x1 = x2 = y1 = y2 = 0.0; o = []
        for x in kw:
            v = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2, x1, y2, y1 = x1, x, y1, v; o.append(v)
        kw = o
    ms = 0.0
    for v in kw: ms += v * v
    loud = 10 * math.log10(ms / len(kw) + 1e-30)
    pk = 0.0
    for v in y: pk = max(pk, abs(v))
    peak = 20 * math.log10(pk + 1e-30)
    g = max(-40.0, min(40.0, OUTPUT_LEVEL - loud, OUTPUT_PEAK_MAX - peak))
    return math.floor(g * 100 + 0.5) / 100, loud, peak


def make_blob(m, name):
    """a2f_blob.h: the weights as float32 in the order of a .nam file (rech, per layer W b mix l1w l1b, head weights,
    head bias, head scale), the level matching already folded in; CRC-32 (zlib) over bytes 12.. ."""
    parts = [np.asarray(m["rech"])]
    for L in m["layers"]:
        parts += [L["W"].ravel(), L["b"], L["mix"], L["l1w"].ravel(), L["l1b"]]
    parts += [np.asarray(m["hw"]).ravel(), np.array([m["hb"], m["hs"]])]
    w = np.concatenate([np.asarray(p, np.float64).ravel() for p in parts]).astype("<f4")
    if len(w) != A2F_WEIGHTS or not np.isfinite(w).all():
        raise damaged(tr("the weights do not fit A2-Lite"))
    nm = name.encode("utf-8", "replace")[:24].ljust(24, b"\0")
    body = struct.pack("<I28x24s", len(w), nm) + w.tobytes()
    return struct.pack("<4sII", MAGIC, 12 + len(body), zlib.crc32(body) & 0xFFFFFFFF) + body


def convert_nam(data: bytes | str | dict, name: str) -> bytes:
    """A .nam file's content (bytes, text or already parsed JSON) -> the capture file for the pedal (.a2f bytes).
    Raises ValueError that says in plain words why the pedal cannot play the file and what to do."""
    try:
        nam = data if isinstance(data, dict) else json.loads(data)
    except (ValueError, UnicodeDecodeError) as error:
        raise ValueError(tr("This is not a .nam file, or only a part of one. Download it again, or choose another file.")) from error
    if not isinstance(nam, dict) or "architecture" not in nam:
        raise ValueError(tr("This is not a NAM capture. Choose a .nam file with an A2 capture."))
    arch = nam.get("architecture")
    if arch not in ("WaveNet", "SlimmableContainer"):
        raise wrong_kind(tr("This is another kind of NAM capture ({kind}).", kind=arch))
    try:
        m = unpack(check_pedal_layout(check_a2(pick_wavenet(nam, 3))))
    except (KeyError, TypeError, IndexError, AttributeError, AssertionError, OverflowError) as error:
        raise damaged(tr("a part of the capture is missing")) from error
    g = calibration_gain(nam)
    m["rech"] = m["rech"] * g
    for layer in m["layers"]:
        layer["mix"] = layer["mix"] * g
    gdb, _loud, _peak = output_level(m)
    m["hs"] = m["hs"] * 10 ** (gdb / 20)
    blob = make_blob(m, name)
    if len(blob) > MAX_FILE_BYTES:
        raise ValueError(tr("The converted capture is {size} bytes, a slot holds {room}", size=len(blob), room=MAX_FILE_BYTES))
    return blob


def capture_name_from_file(path_stem: str) -> str:
    """A name that fits the pedal's screen: plain ASCII, at most 24 characters."""
    text = "".join(c if 0x20 <= ord(c) <= 0x7E else "_" for c in path_stem).strip()
    return (text or "Capture")[:CAPTURE_NAME_BYTES]


def read_capture_header(blob: bytes) -> dict | None:
    """Name, length and crc of a capture file, or None when it is not one (a2f_blob.h)."""
    if len(blob) < 68 or blob[:4] != MAGIC:
        return None
    length, crc = struct.unpack_from("<II", blob, 4)
    if length > len(blob) or zlib.crc32(blob[12:length]) & 0xFFFFFFFF != crc:
        return None
    return {"name": blob[44:68].split(b"\0")[0].decode("utf-8", "replace"), "length": length, "crc": crc}
