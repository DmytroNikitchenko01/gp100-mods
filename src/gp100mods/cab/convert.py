"""Turn an impulse-response .wav into the pedal's 4,128-byte user cab record (numpy only).

Record: 16-byte name, 16 reserved bytes (zero), 1,024 taps as signed Q23 little-endian int32 (44.1 kHz).
"""
from __future__ import annotations

import struct

import numpy as np

from ..i18n import tr

RATE = 44100
TAPS = 1024
NAME_BYTES = 16
RECORD_BYTES = 32 + 4 * TAPS
FADE = 64                    # taps faded out at the end
PEAK = 0.988                 # the factory cabs are normalised to this peak (read from the 40 factory records)
Q23 = 1 << 23
MAX_SECONDS = 30             # refuse silly files early


def read_wav(data: bytes):
    """-> (mono float64 samples, sample rate). 16/24/32-bit integer or 32-bit float WAV, any channel count."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError(tr("That is not a WAV file."))
    fmt = pcm = None
    pos = 12
    while pos + 8 <= len(data):
        tag, size = data[pos:pos + 4], struct.unpack_from("<I", data, pos + 4)[0]
        body = data[pos + 8:pos + 8 + size]
        if tag == b"fmt ":
            fmt = body
        elif tag == b"data":
            pcm = body
            break
        pos += 8 + size + (size & 1)
    if fmt is None or pcm is None or len(fmt) < 16:
        raise ValueError(tr("That WAV file is damaged (no format or no audio)."))
    code, channels, rate, _, _, bits = struct.unpack_from("<HHIIHH", fmt)
    if code == 0xFFFE and len(fmt) >= 26:               # WAVE_FORMAT_EXTENSIBLE: the real code is the GUID's first two bytes
        code = struct.unpack_from("<H", fmt, 24)[0]
    if channels < 1 or rate < 8000 or rate > 384000:
        raise ValueError(tr("That WAV file has an unusual format that cannot be used."))
    if code == 1 and bits in (16, 24, 32):
        frame = bits // 8
        n = len(pcm) // (frame * channels)
        raw = np.frombuffer(pcm[:n * frame * channels], dtype=np.uint8).reshape(n * channels, frame)
        if bits == 24:
            padded = np.zeros((n * channels, 4), dtype=np.uint8)
            padded[:, 1:] = raw
            x = padded.view("<i4")[:, 0] / 2.0 ** 31
        else:
            x = raw.reshape(-1).view("<i2" if bits == 16 else "<i4").astype(np.float64) / 2.0 ** (bits - 1)
    elif code == 3 and bits == 32:
        n = len(pcm) // (4 * channels)
        x = np.frombuffer(pcm[:n * 4 * channels], dtype="<f4").astype(np.float64)
    else:
        raise ValueError(tr("Only 16, 24 and 32-bit WAV files (integer or float) can be used."))
    x = x.reshape(n, channels).mean(axis=1)
    if n == 0:
        raise ValueError(tr("That WAV file has no audio."))
    if n > MAX_SECONDS * rate:
        raise ValueError(tr("That WAV file is too long for an impulse response."))
    return np.nan_to_num(x), rate


def resample(x: np.ndarray, rate: int) -> np.ndarray:
    """Band-limited (FFT) resampling to 44.1 kHz. The signal is zero-padded first so nothing wraps around."""
    if rate == RATE:
        return x
    n = len(x)
    padded = np.concatenate([x, np.zeros(n)])
    out_n = int(round(len(padded) * RATE / rate))
    spectrum = np.fft.rfft(padded)
    out = np.zeros(out_n // 2 + 1, dtype=complex)
    keep = min(len(out), len(spectrum))
    out[:keep] = spectrum[:keep]
    y = np.fft.irfft(out, out_n) * (out_n / len(padded))
    return y[:int(round(n * RATE / rate))]


def cab_name_from_file(text: str) -> str:
    """Plain ASCII letters, digits and punctuation, at most 16 characters (the pedal stores 7-bit text)."""
    cleaned = "".join(c if 32 <= ord(c) < 127 else "?" for c in text.strip())
    return cleaned[:NAME_BYTES].strip() or "Cab IR"


def metadata(name: str) -> bytes:
    """The 32 bytes the pedal keeps in front of the taps."""
    raw = name.encode("ascii", "replace")[:NAME_BYTES]
    return raw.ljust(32, b"\0")


def convert_wav(data: bytes, name: str) -> bytes:
    x, rate = read_wav(data)
    x = resample(x, rate)
    peak = float(np.abs(x).max())
    if peak < 1e-6:
        raise ValueError(tr("That WAV file is silent."))
    start = int(np.argmax(np.abs(x) >= 0.01 * peak))       # drop silence before the first real sample
    x = x[max(start - 4, 0):][:TAPS]
    x = np.concatenate([x, np.zeros(TAPS - len(x))])
    x[-FADE:] *= 0.5 * (1 + np.cos(np.pi * np.arange(1, FADE + 1) / FADE))
    x *= PEAK / max(float(np.abs(x).max()), 1e-12)
    taps = np.clip(np.round(x * Q23), -Q23, Q23 - 1).astype("<i4")
    return metadata(cab_name_from_file(name)) + taps.tobytes()


def impulse_checksum(record: bytes) -> int:
    """8-bit sum of both nibbles of every byte after the first 32 (what the pedal reports)."""
    return sum((b >> 4) + (b & 15) for b in record[32:]) & 0xFF
