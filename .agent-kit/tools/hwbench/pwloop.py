"""The way computer -> pedal -> computer through PipeWire, as a desktop audio program gets it (bench build).

usage: python pwloop.py [--quantum 64,128] [--node 'LUA PROPERTIES'] [--with-effects]
Starts a PipeWire and a WirePlumber of its own that see only the pedal, so the user's sound goes on; needs WirePlumber 0.4. One
recorder gets both what is played (the sink's monitor) and what comes back, so the difference is the whole delay, buffers included.
--node: properties for the pedal's nodes, e.g. '["clock.name"] = "opengp100", ["api.alsa.period-num"] = 8'. "clean" counts bursts
that came back unresampled.
"""
import argparse
import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hwtest import client  # noqa: E402
from usbloop import LOOP  # noqa: E402
from gp100mods.editor.protocol import READ, WRITE  # noqa: E402

RATE, BURST, SECONDS = 44100, 64, 16


def configure(root: Path, node: str) -> dict:
    """Copies of the system's configuration: no other card, no x11, dbus or bluetooth, 44.1 kHz."""
    run, state, pipewire, wp = (root / n for n in ("run", "state", "pipewire", "wp"))
    for d in (run, state, pipewire):
        d.mkdir(mode=0o700)
    for name in ("client.conf", "client-rt.conf"):
        shutil.copy(f"/usr/share/pipewire/{name}", pipewire)
    text = Path("/usr/share/pipewire/pipewire.conf").read_text()
    for key in ("module.x11.bell", "module.jackdbus-detect", "module.access"):
        text = text.replace(f"{key} = true", f"{key} = false")
    (pipewire / "pipewire.conf").write_text(text.replace("context.properties = {", "context.properties = {\n    default.clock.rate = 44100\n"
                                            "    default.clock.allowed-rates = [ 44100 ]\n    default.clock.min-quantum = 16", 1))
    shutil.copytree("/usr/share/wireplumber", wp)
    conf = wp / "wireplumber.conf"
    conf.write_text("\n".join(x for x in conf.read_text().split("\n") if "bluetooth.lua" not in x))
    enable = wp / "main.lua.d" / "90-enable-all.lua"
    enable.write_text(enable.read_text().replace("v4l2_monitor.enable()", "").replace("libcamera_monitor.enable()", ""))
    rule = lambda key, name, props: f'table.insert(alsa_monitor.rules, {{ matches = {{ {{ {{ "{key}", "matches", "{name}" }} }} }}, apply_properties = {{ {props} }} }})\n'
    lines = [rule("device.name", "alsa_card.pci-*", '["device.disabled"] = true'), rule("device.name", "alsa_card.usb-*", '["device.disabled"] = true'),
              rule("device.name", "alsa_card.usb-OpenGP100*", '["device.disabled"] = false')]
    lines += [rule("node.name", "alsa_*OpenGP100*", node)] if node else []
    (wp / "main.lua.d" / "52-pedal.lua").write_text("".join(lines))
    return dict(os.environ, PIPEWIRE_RUNTIME_DIR=str(run), XDG_STATE_HOME=str(state), PIPEWIRE_CONFIG_DIR=str(pipewire),
                WIREPLUMBER_CONFIG_DIR=str(wp), WIREPLUMBER_DATA_DIR=str(wp))


def wav_write(path: Path, x):
    data, channels = x.astype("<f4").tobytes(), x.shape[1]
    path.write_bytes(b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 3, channels, RATE, RATE * 4 * channels,
                     4 * channels, 32) + b"data" + struct.pack("<I", len(data)) + data)


def wav_read(path: Path, channels: int):
    b, at = path.read_bytes(), 12
    while b[at:at + 4] != b"data":
        at += 8 + struct.unpack("<I", b[at + 4:at + 8])[0]
    x = np.frombuffer(b[at + 8:at + 8 + (len(b) - at - 8) // (4 * channels) * 4 * channels], "<f4")
    return x.reshape(-1, channels)


def delays(sent, back):
    """[(delay in frames, came back unresampled)] of every burst."""
    found, starts = [], np.flatnonzero(np.abs(sent) > 1e-4)
    while len(starts):
        s = starts[0]
        starts = starts[starts > s + 5000]
        burst, window = sent[s:s + BURST], back[s:s + BURST + 2000]
        if len(window) < BURST + 2000:
            break
        c = np.correlate(window, burst, "valid")
        k = int(np.argmax(np.abs(c)))
        gain = c[k] / (burst @ burst)
        found.append((k, np.abs(window[k:k + BURST] - gain * burst).max() < 1e-3 * np.abs(burst).max() * abs(gain)))
    return found


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quantum", default="64,128")
    ap.add_argument("--node", default="")
    ap.add_argument("--with-effects", action="store_true")
    a = ap.parse_args()
    midi, make = client()
    with tempfile.TemporaryDirectory() as tmp, midi:
        c, root = make(), Path(tmp)
        env = configure(root, a.node)
        started = [subprocess.Popen(["pipewire"], env=env, stderr=subprocess.DEVNULL)]
        time.sleep(1)
        started.append(subprocess.Popen(["wireplumber"], env=env, stderr=subprocess.DEVNULL))
        time.sleep(5)
        c._call(LOOP, WRITE, [1 if a.with_effects else 2])
        try:
            objects = json.loads(subprocess.run(["pw-dump"], env=env, capture_output=True, text=True).stdout or "[]")
            names = [((o.get("info") or {}).get("props") or {}).get("node.name") or "" for o in objects]
            sink, source = (next((n for n in names if n.startswith(kind) and "OpenGP100" in n), None) for kind in ("alsa_output", "alsa_input"))
            if not sink or not source:
                sys.exit(f"PipeWire does not show the pedal: {[n for n in names if n]}")
            x = np.zeros((RATE * SECONDS, 2), np.float32)
            for at in range(RATE // 2, len(x) - RATE // 2, RATE // 4):
                x[at:at + BURST] = (np.random.default_rng(at).random((BURST, 1)) - .5) * .5
            wav_write(root / "x.wav", x)
            for q in a.quantum.split(","):
                here = dict(env, PIPEWIRE_LATENCY=f"{q}/{RATE}")
                stream = ["--format", "f32", "--rate", str(RATE), "--latency", q]
                record = subprocess.Popen(["pw-cat", "-r", "--target", "0", *stream, "--channels", "4", root / "r.wav"], env=here)
                play = subprocess.Popen(["pw-cat", "-p", "--target", sink, *stream, "--channels", "2", root / "x.wav"], env=here)
                time.sleep(1)
                ports = [p.strip() for p in subprocess.run(["pw-link", "-oi"], env=env, capture_output=True, text=True).stdout.split("\n")]
                for out, into in zip([f"{sink}:monitor_FL", f"{sink}:monitor_FR"] + [p for p in ports if p.startswith(source + ":capture")],
                                     [p for p in ports if p.startswith("pw-cat:input")]):
                    subprocess.run(["pw-link", out, into], env=env, check=True)
                play.wait()
                record.send_signal(signal.SIGINT)
                record.wait()
                r = wav_read(root / "r.wav", 4)
                found = delays(r[:, 0], r[:, 2])
                d = [k for k, _ in found]
                print(f"quantum {q}: {len(d)} bursts, {min(d)}-{max(d)} frames = {min(d) / 44.1:.1f}-{max(d) / 44.1:.1f} ms, "
                      f"clean {sum(ok for _, ok in found)}, every second: {d[::4]}" if d else f"quantum {q}: nothing came back", flush=True)
        finally:
            for p in reversed(started):
                p.terminate()
                p.wait()
            c._call(LOOP, WRITE, [0])


if __name__ == "__main__":
    main()
