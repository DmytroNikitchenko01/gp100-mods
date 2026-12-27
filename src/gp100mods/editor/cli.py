"""`python -m gp100mods edit ...` : try the live-edit protocol from the command line.

Reads (hello, status, diag, patch, names) only read. set/on/off/footswitch/replace change the pedal's working copy of the current preset
(not saved). save and recall are the only ones that matter for what is stored."""
from __future__ import annotations

import argparse
import sys

from . import protocol


def _connect():
    from .. import pedal
    state, text = pedal.status()
    if state not in (pedal.OPENGP100, pedal.OPENGP100_NO_RECOVERY):
        raise SystemExit(f"Not editing: {text}\nLive editing needs a pedal running OpenGP100 (0.3.4 or newer).")
    u = pedal.updater()
    device = u.discover()[0]
    return u, u.Midi(device)


def describe(record: bytes) -> str:
    from .. import pedal
    pedal.updater()
    import user_data_v1
    preset = user_data_v1.decode_preset(record, 0)
    if preset is None:
        return "(not a native OpenGP100 patch)"
    lines = [f'{preset["name"]!r}  tempo {preset["tempo_bpm"]}  level {preset["level"]}']
    for pos, block in enumerate(preset["chain"]):
        params = " ".join(f"{k}={v:g}" for k, v in block["parameters"].items() if v)
        lines.append(f'  {pos}: family {block["family_id"]} effect {block["effect_id"]} '
                     f'{"on " if block["enabled"] else "off"} {params}')
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(prog="gp100mods edit", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hello")
    sub.add_parser("status")
    g = sub.add_parser("diag", help="CPU load and health numbers (--reset restarts the peaks)")
    g.add_argument("--reset", action="store_true")
    sub.add_parser("patch", help="print the current patch")
    n = sub.add_parser("names"); n.add_argument("start", type=int, nargs="?", default=0); n.add_argument("count", type=int, nargs="?", default=8)
    s = sub.add_parser("set", help="set a parameter: BLOCK_ID INDEX VALUE")
    s.add_argument("block", type=int); s.add_argument("index", type=int); s.add_argument("value", type=float)
    for name in ("on", "off"):
        o = sub.add_parser(name); o.add_argument("block", type=int)
    k = sub.add_parser("footswitch", help="what switches a block: BLOCK_ID VALUE (0 none, 1 -, 2 +, 3 both, 4 toe switch)")
    k.add_argument("block", type=int); k.add_argument("value", type=int, choices=range(5))
    r = sub.add_parser("replace", help="change a block's effect: POSITION FAMILY ALGORITHM")
    r.add_argument("position", type=int); r.add_argument("family", type=int); r.add_argument("algorithm", type=int)
    i = sub.add_parser("insert", help="add an effect: POSITION FAMILY ALGORITHM")
    i.add_argument("position", type=int); i.add_argument("family", type=int); i.add_argument("algorithm", type=int)
    d = sub.add_parser("remove", help="remove the effect at POSITION"); d.add_argument("position", type=int)
    m = sub.add_parser("move", help="move an effect: FROM TO"); m.add_argument("source", type=int); m.add_argument("target", type=int)
    f = sub.add_parser("fields", help="rename / set level and tempo: NAME LEVEL TEMPO")
    f.add_argument("name"); f.add_argument("level", type=int); f.add_argument("tempo", type=int)
    sub.add_parser("new", help="make the current slot an empty OpenGP100 patch")
    x = sub.add_parser("exp", help="link the expression pedal: BLOCK_ID INDEX HEEL TOE [NUMBER of the link, 1-3], or 'clear' [NUMBER]")
    x.add_argument("args", nargs="+")
    sub.add_parser("save", help="save the current preset in its own slot (WRITES FLASH)")
    c = sub.add_parser("recall", help="load a stored preset (discards unsaved edits)"); c.add_argument("position", type=int)
    q = sub.add_parser("output", help="print the output settings that play; with 'jacks' or 'phones': let that set play")
    q.add_argument("set", nargs="?", choices=("jacks", "phones"))
    sub.add_parser("captures", help="list the NAM capture slots")
    u_ = sub.add_parser("capture-add", help="convert a .nam file and store it: SLOT(1-10) FILE [--name NAME]")
    u_.add_argument("slot", type=int); u_.add_argument("file"); u_.add_argument("--name")
    r_ = sub.add_parser("capture-delete", help="empty a NAM capture slot: SLOT(1-10)"); r_.add_argument("slot", type=int)
    sub.add_parser("cabs", help="list the 20 user cab slots")
    ca = sub.add_parser("cab-add", help="convert an impulse-response .wav and store it: SLOT(1-20) FILE [--name NAME]")
    ca.add_argument("slot", type=int); ca.add_argument("file"); ca.add_argument("--name")
    cr = sub.add_parser("cab-rename", help="rename a user cab: SLOT(1-20) NAME")
    cr.add_argument("slot", type=int); cr.add_argument("name")
    cd = sub.add_parser("cab-delete", help="empty a user cab slot: SLOT(1-20)"); cd.add_argument("slot", type=int)
    a = p.parse_args(argv)
    if a.cmd in ("cab-add", "cab-rename", "cab-delete") and not 1 <= a.slot <= 20:
        print("Cab slots are 1 to 20.", file=sys.stderr)
        return 1

    u, midi = _connect()
    with midi:
        client = protocol.Client(protocol.MidiTransport(u, midi))
        try:
            if a.cmd == "hello": print(client.hello())
            elif a.cmd == "status": print(client.status())
            elif a.cmd == "diag": print(client.diagnostics(a.reset))
            elif a.cmd == "patch": print(describe(client.read_patch()))
            elif a.cmd == "names":
                for i, name in enumerate(client.names(a.start, a.count), a.start): print(f"{i:3d} {name}")
            elif a.cmd == "set": print("applied", client.set_param(a.block, a.index, a.value))
            elif a.cmd == "on": client.set_enabled(a.block, True)
            elif a.cmd == "off": client.set_enabled(a.block, False)
            elif a.cmd == "footswitch": client.set_footswitch(a.block, a.value)
            elif a.cmd == "replace": client.replace_block(a.position, a.family, a.algorithm)
            elif a.cmd == "insert": client.insert_block(a.position, a.family, a.algorithm)
            elif a.cmd == "remove": client.remove_block(a.position)
            elif a.cmd == "move": client.move_block(a.source, a.target)
            elif a.cmd == "fields": client.set_fields(a.name, a.level, a.tempo)
            elif a.cmd == "new": client.new_patch()
            elif a.cmd == "exp":
                if a.args[0] == "clear": client.clear_expression(int(a.args[1]) - 1 if a.args[1:] else None)
                else: client.set_expression(int(a.args[0]), int(a.args[1]), float(a.args[2]), float(a.args[3]), *(int(n) - 1 for n in a.args[4:5]))
            elif a.cmd == "save": client.save()
            elif a.cmd == "recall": client.recall(a.position)
            elif a.cmd == "output":
                if a.set: client.select_output(protocol.PHONES if a.set == "phones" else protocol.JACKS)
                state = client.output()
                print("phones" if state["playing"] == protocol.PHONES else "jacks", [round(v, 3) for v in state["values"]])
            elif a.cmd == "captures":
                for i, info in enumerate(client.captures(), 1):
                    print(f"{i:2d} {info['name'] + ' (' + str(info['length']) + ' bytes)' if info else '(empty)'}")
            elif a.cmd == "capture-add":
                from pathlib import Path
                from ..nam.convert import capture_name_from_file, convert_nam
                try:
                    path = Path(a.file)
                    blob = convert_nam(path.read_bytes(), a.name or capture_name_from_file(path.stem))
                except (OSError, ValueError) as error:
                    print(f"Cannot use {a.file}: {error}", file=sys.stderr)
                    return 1
                print(f"converted: {len(blob)} bytes")
                client.capture_upload(a.slot - 1, blob, lambda sent, total: print(f"\rsent {sent}/{total}", end="", flush=True))
                print("\nstored")
            elif a.cmd == "capture-delete": client.capture_delete(a.slot - 1)
            elif a.cmd == "cabs":
                for i, info in enumerate(client.cabs(), 1):
                    print(f"{i:2d} {info['name'] or '(empty)'}")
            elif a.cmd == "cab-add":
                from pathlib import Path
                from ..cab.convert import cab_name_from_file, convert_wav
                try:
                    path = Path(a.file)
                    record = convert_wav(path.read_bytes(), a.name or cab_name_from_file(path.stem))
                except (OSError, ValueError) as error:
                    print(f"Cannot use {a.file}: {error}", file=sys.stderr)
                    return 1
                client.cab_upload(a.slot - 1, record, lambda sent, total: print(f"\rsent {sent}/{total}", end="", flush=True))
                print("\nstored")
            elif a.cmd == "cab-delete": client.cab_delete(a.slot - 1)
            elif a.cmd == "cab-rename": client.cab_rename(a.slot - 1, a.name)
        except ValueError as error:
            print(f"Not sent: {error}", file=sys.stderr)
            return 1
        except protocol.PedalError as error:
            print(f"The pedal said: {error}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
