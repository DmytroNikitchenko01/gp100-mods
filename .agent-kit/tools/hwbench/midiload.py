"""Does the pedal go on answering MIDI while a computer opens and closes its sound streams? (Windows; `usbloop.py --cycles` on Linux.)

  python midiload.py play 20        # playback only; also rec, both, none
  python midiload.py both 180

Asks for the status every 5 ms while streams of 0.6 s come and go, and stops at the first question without an answer. The sound is
silence and nothing is saved. When the pedal has stopped answering, Windows' MIDI service hangs too: unplug the USB cable for a moment.
"""
import faulthandler
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from gp100mods import wasapi  # noqa: E402
from gp100mods.app.editor_worker import real_connector  # noqa: E402


def main():
    kind, seconds = sys.argv[1], float(sys.argv[2])
    faulthandler.dump_traceback_later(seconds + 75, exit=True)         # closing a dead port never returns
    stop, count, now = threading.Event(), {"streams": 0, "questions": 0, "slow": 0}, ["no stream"]

    def streams():
        silence, heard = np.zeros((256, 2), np.float32), np.zeros((256, 2), np.float32)
        while not stop.is_set():
            what = ("rec", "play")[count["streams"] % 2] if kind == "both" else kind
            now[0] = f"{what} #{count['streams'] + 1}"
            pcm = wasapi.Pcm("pedal", 1 if what == "rec" else 0, (), 441, 4096)
            if what == "play":
                pcm.begin(2000)
            for _ in range(100):
                pcm.read(heard) if what == "rec" else pcm.write(silence)
            pcm.close()
            count["streams"] += 1
            time.sleep(0.3)

    client, close = real_connector()
    if kind != "none":
        threading.Thread(target=streams, daemon=True).start()
    lost, end = None, time.perf_counter() + seconds
    while time.perf_counter() < end and lost is None:
        asked = time.perf_counter()
        try:
            client.status()
            count["questions"] += 1
        except (OSError, TimeoutError) as e:
            lost = f"{e!r} during {now[0]}"
        count["slow"] += time.perf_counter() - asked > 0.05
        time.sleep(0.005)
    stop.set()
    time.sleep(1.5)
    print(count, "LOST: " + lost if lost else "every question answered", flush=True)
    close()
    raise SystemExit(bool(lost))


if __name__ == "__main__":
    main()
