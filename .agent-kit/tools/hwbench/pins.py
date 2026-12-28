"""Does a pin of the processor follow a jack? Asks you to plug and unplug a few times, then says which pins followed every time.

usage: python pins.py                 the check: 1-2 minutes, needs a bench build on the pedal (hwtest.py NAME --worktree --only 0:0)
       python pins.py --pull-up       the same, and at every step also with a weak pull-up on the pads nobody uses (see PULLED)
       python pins.py --seconds 60    only print every pin that changes, as it changes
       python pins.py --dry-run       the check with a made-up pedal, nothing to plug: what it looks like
       python pins.py --self-test     prove the judging on made-up pedals; no pedal needed
       python pins.py --replay FILE   judge a saved run again (every run is saved: GP100_DEPS/hw/bench/pins.json)

Leave knobs, buttons and the expression pedal alone while it runs: they are pins too. Close the GP-100 app first.
Without --pull-up it only reads: no pin's direction, function or pull changes. Exit code: 0 a pin follows, 1 none does, 2 it could not tell.
"""
import argparse
import contextlib
import io
import json
import random
import struct
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hwtest import OUT, READ, WRITE, client  # noqa: E402

PINS = 0x4F47003C       # read: level of GPIO1, 2, 3, 5, then the direction of each (1 = output)
PADS = 0x4F47003F       # newer bench builds. read [0]: the two ADC values; read [1..4]: how 32 pads are set; write [1] / [0]: pull-ups
PORTS = (1, 2, 3, 5)
RESTLESS = 40           # --seconds: changes after which a pin is not printed any more
ROUNDS = 3
SETTLE, SAMPLE, PAUSE = .3, .8, .02
ADC_NAMES = ("ADC1_IN9 (AD_B1_04, source unknown)", "ADC1_IN6 (expression pedal)")
ADC_MARGIN = 40         # of 4096

# What is known about the pins (board/pin_mux.c, peripherals.c, input/control_input.c, audio/codec/codec_startup.c).
ROLE = {(1, 0): "PARA knob", (1, 1): "converter clock", (1, 2): "converter data", (1, 3): "backlight", (1, 9): "Quick 3 knob",
        (1, 10): "footswitch +", (1, 11): "Quick 3 knob", (1, 14): "converter reset in Valeton's firmware", (1, 15): "DRUM button",
        (1, 16): "EXIT button", (1, 17): "expression pedal", (1, 18): "PARA button", (1, 19): "EDIT button",
        (1, 20): "ADC, source unknown", (1, 21): "Valeton's tuner", (1, 22): "footswitch -", (1, 23): "GLOBAL button",
        (1, 24): "Quick 2 knob", (1, 26): "PARA knob", (1, 27): "Quick 2 knob", (3, 15): "display", (3, 16): "SAVE button",
        (3, 17): "display", (3, 26): "Quick 1 knob", (3, 27): "Quick 1 knob", **{(1, b): "audio bus" for b in (25, 28, 29, 30, 31)}}
BUTTONS = {1: (10, 15, 16, 18, 19, 22, 23), 3: (16,)}       # 1 while nobody presses
OUTPUTS = {1: (1, 2, 3), 3: (15, 17)}                       # the firmware drives these: proof that the answer is real
PULLED = "AD_B0_12, B1_12, B1_13, B1_14, B1_15, SD_B1_00 to SD_B1_03"
# Not a GPIO now, so their level cannot be read: SDRAM (GPIO4, GPIO3_IO18-25), flash (GPIO3_IO05-11), the unused LCD bus (GPIO2_IO00-27),
# boot mode and JTAG (GPIO1_IO04-08), MIDI in (GPIO1_IO13), display bus (GPIO3_IO12-14).

# key, then for the first step, for every plugging and for every unplugging: English, Russian
JACKS = (("phones", ("Nothing in Phones: take the headphones out", "В гнезде Phones пусто: вытащите наушники"),
          ("Plug the HEADPHONES into Phones, all the way", "Вставьте НАУШНИКИ в гнездо Phones до упора"),
          ("Pull the headphones out", "Вытащите наушники")),
         ("output", ("Nothing in the main output (L/MONO): take the cable out", "В основном выходе (L/MONO) пусто: вытащите кабель"),
          ("Plug a CABLE into the main output (L/MONO), all the way", "Вставьте КАБЕЛЬ в основной выход (L/MONO) до упора"),
          ("Pull the cable out", "Вытащите кабель")))


def name(port: int, bit: int) -> str:
    return f"GPIO{port}_IO{bit:02d}" + (f" [{ROLE[port, bit]}]" if (port, bit) in ROLE else "")


class Pedal:
    """The real one. `pads`: the bench build knows PADS."""

    def __init__(self, c):
        self.c = c
        try:
            self.pads = len(c._call(PADS, READ, [0])) >= 4
        except Exception:                                    # an older bench build does not know it
            self.pads = False

    def pins(self) -> tuple:
        return struct.unpack("<8I", bytes(self.c._call(PINS, READ))[:32])

    def adc(self):
        return struct.unpack("<2H", bytes(self.c._call(PADS, READ, [0]))[:4]) if self.pads else None

    def pull_up(self, on: bool):
        self.c._call(PADS, WRITE, [int(on)])

    def config(self) -> list:
        """[function, forced input, pull bits] of the 124 pads and the three of GPIO5; [] with an older bench build."""
        raw = b"".join(bytes(self.c._call(PADS, READ, [page])) for page in range(1, 5)) if self.pads else b""
        return [[raw[i] & 7, raw[i] >> 3 & 1, raw[i + 1]] for i in range(0, min(len(raw), 2 * 127), 2)]


class MadeUp:
    """A pedal of numbers. follows: {(port, bit): level while plugged}; sticky: the contact pulls low, then nothing lifts the pin again;
    lifted: the contact shows with the pull-up only; loose: a pin that flickers while plugged;
    miss: at this step the plug was not in; press: a button is held at this step."""
    pads = True

    def __init__(self, follows=(), sticky=None, lifted=None, loose=None, miss=None, press=None, adc=0, jack="phones", seed=1):
        self.follows, self.sticky, self.lifted = dict(follows), sticky, lifted
        self.loose, self.miss, self.press, self.adc_step, self.jack = loose, miss, press, adc, jack
        self.rng, self.step, self.plugged, self.up, self.stuck = random.Random(seed), -1, False, False, False

    def turn(self, jack: str, plugged: bool):
        self.step += 1
        self.plugged = plugged and jack == self.jack and self.step != self.miss
        self.stuck = self.stuck or self.plugged

    def pins(self) -> tuple:
        level = {p: 0 for p in PORTS}
        for port, bits in BUTTONS.items():
            level[port] |= sum(1 << b for b in bits)
        if self.step == self.press:
            level[1] &= ~(1 << 16)
        for bit in (25, 28, 29, 30, 31):                     # the audio bus never rests
            level[1] |= self.rng.getrandbits(1) << bit
        for (port, bit), high in self.follows.items():
            level[port] |= int(self.plugged == bool(high)) << bit
        if self.loose and self.plugged:
            level[self.loose[0]] |= self.rng.getrandbits(1) << self.loose[1]
        if self.sticky and not self.stuck:
            level[self.sticky[0]] |= 1 << self.sticky[1]
        if self.lifted and self.up and not self.plugged:
            level[self.lifted[0]] |= 1 << self.lifted[1]
        out = {p: sum(1 << b for b in OUTPUTS.get(p, ())) for p in PORTS}
        return tuple(level[p] for p in PORTS) + tuple(out[p] for p in PORTS)

    def adc(self):
        return 2000 + self.adc_step * self.plugged + self.rng.randrange(-15, 16), 900 + self.rng.randrange(-15, 16)

    def pull_up(self, on: bool):
        self.up = on

    def config(self) -> list:
        return []


def sample(pedal, seconds: float, count: int | None = None) -> dict:
    """What rests high, what rests low, and the ADC values' middle, over a moment. count: so many readings, without waiting."""
    high, some, adc, end, n = [0xFFFFFFFF] * 4, [0] * 4, [], time.monotonic() + seconds, 0
    while n < count if count else time.monotonic() < end or not n:
        levels = pedal.pins()[:4]
        high, some = [h & v for h, v in zip(high, levels)], [s | v for s, v in zip(some, levels)]
        values = pedal.adc()
        if values:
            adc.append(values)
        n += 1
        if not count:
            time.sleep(PAUSE)
    return {"high": high, "low": [~s & 0xFFFFFFFF for s in some], "readings": n,
            "adc": [sorted(v)[len(v) // 2] for v in zip(*adc)] if adc else None}


def judge(steps: list, key: str = "plain") -> dict:
    """steps: [{"plugged": bool, key: sample()}, ...]. Sorts every pin that did not stay the same all the time:
    follows (another level at every plugged step, back at every unplugged one), almost (all steps but one), stuck (moved with the first
    plug and never came back), moved (without a pattern), restless (changed within a step)."""
    want, out = [s["plugged"] for s in steps], {k: [] for k in ("follows", "almost", "stuck", "moved", "restless", "adc")}
    for i, port in enumerate(PORTS):
        for bit in range(32):
            seen = [1 if s[key]["high"][i] >> bit & 1 else 0 if s[key]["low"][i] >> bit & 1 else None for s in steps]
            on, off = ({v for v, w in zip(seen, want) if w == state} for state in (True, False))
            if None in seen:                                 # a loose end may flicker, but only while the plug is in (or out)
                kind = "follows" if len(on) == len(off) == 1 and on != off else "restless"
                out[kind].append([port, bit, "".join("~" if v is None else str(v) for v in seen)])
                continue
            if len(set(seen)) == 1:
                continue
            wrong = min(sum(v != (w == bool(polarity)) for v, w in zip(seen, want)) for polarity in (0, 1))
            first = want.index(True) if True in want else 0
            kind = ("follows" if wrong == 0 else "stuck" if len(set(seen[:first])) == 1 and set(seen[first:]) == {1 - seen[0]}
                    else "almost" if wrong == 1 and len(steps) > 4 else "moved")
            out[kind].append([port, bit, "".join(map(str, seen))])
    if all(s[key]["adc"] for s in steps):
        for channel, label in enumerate(ADC_NAMES):
            on, off = ([s[key]["adc"][channel] for s in steps if s["plugged"] == w] for w in (True, False))
            gap = max(min(on) - max(off), min(off) - max(on))
            if gap > max(ADC_MARGIN, max(on) - min(on), max(off) - min(off)):
                out["adc"].append([label, off, on])
    return out


def check_answer(pins: tuple):
    """The pins with a known level have it: else a verdict "none" would mean nothing."""
    level, out = dict(zip(PORTS, pins)), dict(zip(PORTS, pins[4:]))
    if any(not out[p] >> b & 1 for p, bits in OUTPUTS.items() for b in bits):
        raise RuntimeError("the pedal's answer is not what its pins must look like (outputs missing): install the bench build again")
    held = [ROLE[p, b] for p, bits in BUTTONS.items() for b in bits if not level[p] >> b & 1]
    if held:
        raise RuntimeError(f"these read as pressed, let go and start again / отпустите и начните снова: {', '.join(held)}")


def run_jack(pedal, jack, ask, pull_up: bool, count=None) -> list:
    """The unplugged state, then ROUNDS times in and out. ask(jack, plugged, English, Russian) returns False to skip the jack."""
    key, empty, plug, pull = jack
    steps = []
    for i in range(2 * ROUNDS + 1):
        plugged = bool(i % 2)
        english, russian = plug if plugged else pull if i else empty
        if ask(key, plugged, f"{i + 1}/{2 * ROUNDS + 1}  {english}, then press Enter", f"     {russian} и нажмите Enter") is False:
            return []
        if not count:
            time.sleep(SETTLE)
        step = {"jack": key, "plugged": plugged, "plain": sample(pedal, SAMPLE, count)}
        if pull_up:
            pedal.pull_up(True)
            try:
                if not count:
                    time.sleep(.05)
                step["pulled"] = sample(pedal, SAMPLE / 2, count)
            finally:
                pedal.pull_up(False)
        steps.append(step)
    return steps


def verdict(steps: list) -> str:
    """Prints what the steps of one jack show. "follows", "almost" or "none"."""
    results = {key: judge(steps, key) for key in ("plain", "pulled") if all(key in s for s in steps)}
    pattern = "".join("x" if s["plugged"] else "." for s in steps)
    best = "none"
    for key, r in results.items():
        how = " (with the pull-up)" if key == "pulled" else ""
        for port, bit, seen in r["follows"]:
            best = "follows"
            print(f"  FOLLOWS every plug{how}: {name(port, bit)}   plug {pattern}   level {seen}")
        for label, off, on in r["adc"]:
            best = "follows"
            print(f"  FOLLOWS every plug{how}: {label}   unplugged {off}   plugged {on}")
        for port, bit, seen in r["almost"]:
            best = "almost" if best == "none" else best
            print(f"  all steps but one{how}: {name(port, bit)}   plug {pattern}   level {seen}")
        for port, bit, seen in r["stuck"]:
            print(f"  moved with the first plug and never back{how}: {name(port, bit)}   level {seen}"
                + ("   (a contact without a pull-up looks like this: run again with --pull-up)" if key == "plain" else ""))
        for port, bit, seen in r["moved"]:
            print(f"  moved, but not with the plug{how}: {name(port, bit)}   plug {pattern}   level {seen}")
        if key == "plain" and r["restless"]:
            print("  never at rest: " + ", ".join(name(p, b) for p, b, _ in r["restless"]))
    return best


def conclude(found: dict, pulled: bool, pads: bool) -> int:
    """The last lines, for people."""
    hits = [jack for jack, v in found.items() if v == "follows"]
    print()
    if hits:
        print(f"RESULT: YES. The pins above followed every plug ({', '.join(hits)}): the pedal can switch by itself (T19).")
        print("ИТОГ: ДА. Эти выводы процессора менялись при каждом подключении: педаль может переключаться сама.")
        return 0
    if "almost" in found.values():
        print("RESULT: NOT CLEAR. A pin followed all steps but one, twice. Run it again, push the plug in all the way.")
        print("ИТОГ: НЕЯСНО. Запустите ещё раз и вставляйте штекер до упора.")
        return 2
    if not found:
        print("RESULT: nothing was checked. / ИТОГ: ничего не проверено.")
        return 2
    print(f"RESULT: NO. No pin that can be read followed the plug ({', '.join(found)}).")
    print("ИТОГ: НЕТ. Ни один вывод процессора, который можно прочитать, не меняется вместе со штекером.")
    if not pulled:
        print("  Open question: a bare contact on an unused pad shows only with a pull-up. "
              + ("Run again with --pull-up." if pads else "This bench build has none (address 4F47003F)."))
    return 1


def guided(pedal, ask, pull_up: bool, count=None) -> tuple[dict, list]:
    """Phones first; the main output only when no pin followed the phones."""
    check_answer(pedal.pins())
    found, steps = {}, []
    for jack in JACKS:
        for attempt in range(2):
            run = run_jack(pedal, jack, ask, pull_up, count)
            if not run:
                break
            steps += [{**s, "attempt": attempt} for s in run]
            print()
            found[jack[0]] = verdict(run)
            if found[jack[0]] != "almost":
                break
            print("  One step does not fit: once more, please. / Один шаг не сошёлся: ещё раз, пожалуйста.")
        if found.get(jack[0]) == "follows":
            break
    return found, steps


def ask_person(jack: str, plugged: bool, english: str, russian: str):
    skip = "   (s + Enter: skip / s + Enter: пропустить)" if jack == "output" and english.startswith("1/") else ""
    print(f"\n{english}{skip}\n{russian}")
    answer = input("> ").strip().lower()
    print("  reading, hold still ... / читаю, не трогайте ...", flush=True)
    return not (skip and answer in ("s", "ы"))


def replay(path: Path) -> int:
    saved = json.loads(path.read_text(encoding="utf-8"))
    found = {}
    for jack in dict.fromkeys(s["jack"] for s in saved["steps"]):
        steps = [s for s in saved["steps"] if s["jack"] == jack]
        last = max(s["attempt"] for s in steps)
        print(f"\n{jack}:")
        found[jack] = verdict([s for s in steps if s["attempt"] == last])
    return conclude(found, saved["pull_up"], saved["pads"])


def watch(pedal, seconds: float):
    last, changes, start = pedal.pins(), Counter(), time.monotonic()
    print("levels:", " ".join(f"GPIO{p}={v:08x}" for p, v in zip(PORTS, last)),
          " outputs:", " ".join(f"GPIO{p}={v:08x}" for p, v in zip(PORTS, last[4:])), flush=True)
    while time.monotonic() - start < seconds:
        now = pedal.pins()
        for i, port in enumerate(PORTS):
            for bit in range(32):
                if (now[i] ^ last[i]) >> bit & 1:
                    changes[port, bit] += 1
                    if changes[port, bit] <= RESTLESS:
                        print(f"{time.monotonic() - start:6.2f} s  {name(port, bit)} -> {now[i] >> bit & 1}", flush=True)
        last = now
        time.sleep(PAUSE)
    for (port, bit), n in sorted(changes.items()):
        print(f"{name(port, bit)}: {n} changes")


def self_test() -> int:
    """Every kind of pedal the judging must tell apart."""
    pin, other = (2, 29), (3, 1)
    cases = (                                   # what, the pedal, pull-up, verdict per jack, pins that must be named as followers
        ("no pin follows", MadeUp(), False, {"phones": "none", "output": "none"}, set()),
        ("no pin follows, with pull-ups", MadeUp(), True, {"phones": "none", "output": "none"}, set()),
        ("high while plugged", MadeUp({pin: 1}), False, {"phones": "follows"}, {pin}),
        ("low while plugged", MadeUp({pin: 0}), False, {"phones": "follows"}, {pin}),
        ("two pins, one each way", MadeUp({pin: 1, other: 0}), False, {"phones": "follows"}, {pin, other}),
        ("the main output only", MadeUp({pin: 1}, jack="output"), False, {"phones": "none", "output": "follows"}, {pin}),
        ("a pin left loose by the plug flickers", MadeUp(loose=pin), False, {"phones": "follows"}, {pin}),
        ("a plug not pushed in once: asked again", MadeUp({pin: 1}, miss=3), False, {"phones": "follows"}, {pin}),
        ("a button held at one step", MadeUp(press=3), False, {"phones": "none", "output": "none"}, set()),
        ("a button held while a pin follows", MadeUp({pin: 1}, press=2), False, {"phones": "follows"}, {pin}),
        ("a contact without a pull-up sticks", MadeUp(sticky=pin), False, {"phones": "none", "output": "none"}, set()),
        ("a contact that only a pull-up shows", MadeUp(lifted=pin), True, {"phones": "follows"}, {pin}),
        ("the same without --pull-up", MadeUp(lifted=pin), False, {"phones": "none", "output": "none"}, set()),
        ("an analogue value follows", MadeUp(adc=300), False, {"phones": "follows"}, set()),
        ("an analogue value moves within its noise", MadeUp(adc=20), False, {"phones": "none", "output": "none"}, set()),
    )
    bad = 0
    for what, pedal, pull_up, expected, pins in cases:
        with contextlib.redirect_stdout(io.StringIO()):
            found, steps = guided(pedal, lambda jack, plugged, *_: pedal.turn(jack, plugged), pull_up, count=24)
        last = [s for s in steps if s["jack"] == steps[-1]["jack"] and s["attempt"] == steps[-1]["attempt"]]
        named = {(p, b) for key in ("plain", "pulled") if key in last[0] for p, b, _ in judge(last, key)["follows"]}
        stuck = pedal.sticky and [list(pedal.sticky)] != [x[:2] for x in judge([s for s in steps if s["jack"] == "phones"])["stuck"]]
        ok = found == expected and named == pins and not stuck and not pedal.up
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'}  {what}" + ("" if ok else f": {found}, {named}"))
    for what, answer in (("an answer of zeros is refused", (0,) * 8), ("a pressed button at the start is refused",
                         tuple(v & ~(1 << 16) for v in MadeUp().pins()[:4]) + MadeUp().pins()[4:])):
        try:
            check_answer(answer)
            ok = False
        except RuntimeError:
            ok = True
        bad += not ok
        print(f"{'ok  ' if ok else 'FAIL'}  {what}")
    print("self-test passed" if not bad else f"self-test: {bad} FAILED")
    return 2 if bad else 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seconds", type=float, help="no questions: print every change for so long")
    ap.add_argument("--pull-up", action="store_true", help=f"also look with a weak pull-up on {PULLED}")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--replay", type=Path, metavar="FILE")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if a.replay:
        return replay(a.replay)
    if a.dry_run:
        pedal = MadeUp({(2, 29): 1})

        def ask_nobody(jack, plugged, english, russian):
            print(f"\n{english}\n{russian}")
            pedal.turn(jack, plugged)
        print("A made-up pedal: this says nothing about the real one. / Выдуманная педаль: о настоящей это ничего не говорит.")
        found, _ = guided(pedal, ask_nobody, a.pull_up, count=20)
        return conclude(found, a.pull_up, pedal.pads)
    if a.seconds is None and not sys.stdin.isatty():
        sys.exit("the check asks questions: run it in a terminal (or --seconds N to only watch)")
    try:
        midi, make = client()
    except Exception as e:
        print(f"no pedal: {e}\nplug it in by USB and close the GP-100 app / подключите педаль по USB и закройте приложение")
        return 2
    with midi:
        c = make()
        try:
            c._call(PINS, READ)
        except Exception as e:
            print(f"the pedal does not know the bench command ({e}): install a bench build first, hwtest.py NAME --worktree --only 0:0")
            return 2
        pedal = Pedal(c)
        if a.seconds is not None:
            watch(pedal, a.seconds)
            return 0
        if a.pull_up and not pedal.pads:
            print("this bench build has no pull-ups (address 4F47003F): run without --pull-up, or install a newer one")
            return 2
        print("Turn the volume down. Do not touch knobs, buttons or the pedal until the end; only the plug."
              "\nУбавьте громкость. До конца не трогайте ручки, кнопки и педаль, только штекер.")
        config = pedal.config()
        try:
            found, steps = guided(pedal, ask_person, a.pull_up)
        except Exception as e:                               # a wrong answer, or USB went away
            print(f"stopped / остановлено: {e}")
            return 2
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "pins.json"
    path.write_text(json.dumps({"date": time.strftime("%Y-%m-%d %H:%M:%S"), "pull_up": a.pull_up, "pads": pedal.pads, "config": config,
                                "steps": steps}), encoding="utf-8")
    code = conclude(found, a.pull_up, pedal.pads)
    print(f"  saved: {path}")
    return code


if __name__ == "__main__":
    sys.exit(main())
