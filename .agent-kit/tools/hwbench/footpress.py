"""Preset changes with a footswitch, as the input brings them, next to chains that need most of a block: does one come late?

  python footpress.py [SECONDS]        # after an install with hwtest.py; Linux; close the app; stores no preset

presetgap.py and the app change presets by SysEx, which is another path through app/application.c. NAM is put into the stored
preset 2, so that it needs 80 % of a block, then the left footswitch goes to preset 1, then the same by SysEx.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from presetgap import session  # noqa: E402
from tunertest import MODE  # noqa: E402

MINUS, WRITE = 0x10, 0x12

if __name__ == "__main__":
    end = time.time() + float(sys.argv[1] if len(sys.argv) > 1 else 40)
    late, count, stayed, peak = {"foot": 0, "sysex": 0}, 0, 0, 0
    with session() as (c, sound):
        while time.time() < end:
            for how in late:
                c.recall(1)
                c.insert_block(0, 0, 21)
                time.sleep(.06 + count % 7 * .002)
                before = c.diagnostics()
                peak = max(peak, before["cpu_last"])
                if how == "foot":
                    c._call(MODE, WRITE, [MINUS])
                else:
                    c.recall(0)
                time.sleep(.03)
                late[how] += c.diagnostics()["late_tx_blocks"] - before["late_tx_blocks"]
                stayed += c.status()["position"] != 0
            count += 1
    print(f"{count} changes each way, load before {peak} %, late blocks {late}, the preset stayed {stayed} times")
