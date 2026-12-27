"""Ask an AI: build a prompt a person pastes into any chatbot, and load the answer back as an effect.

The app never contacts an AI service (no network, no keys). `prompt()` makes the text to copy; `load_pasted()` takes whatever the
chatbot answered (code fences, chatter around the JSON, comments, trailing commas) and returns a `PasteResult`: the effect as a Graph, or
plain errors the person can paste back to the chatbot (`errors_for_ai()`, in English; the window shows them with `shown()`)."""
from __future__ import annotations

import difflib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from .compile import (CONTROL_NAME_MAX, FORMAT_VERSION, MAX_OPTIONS, MIN_OPTIONS, OPTION_MAX, SWITCH_FORMAT, MAX_BLOB, MAX_BLOCKS, MAX_BUFFERS, MAX_CONTROLS, MAX_CURVES, MAX_MAPS, MAX_POINTS, MEMORY_BUDGET, NAME_MAX, SHORT_MAX,
                      RecipeError, Said, _value, block_by_name, cost_units, normalise, plain_text, table, validate)
from .graph import Graph, knob_name, option_name

MAX_PASTE = 1_000_000          # characters; a recipe is a few KB
MAX_DEPTH = 40                 # nesting of the JSON
DSP_UNITS = 76                 # the pedal's limit for a whole chain, in the units of the block costs / 10


def _port_text(ports) -> str:
    return " + ".join(f"{p['kind']}{'' if p.get('required') else '?'}" + (f" '{p['name']}'" if p.get("name") else "") for p in ports if p) or "none"


def _num(v) -> str:
    return f"{v:g}"


def _param_text(p: dict) -> str:
    unit = "note value" if p["name"] == "sync" else p["unit"]
    return (f"{p['name']} {_num(p['min'])}..{_num(p['max'])}={_num(p['default'])}" + (f" ({unit})" if unit else "")
            + (" FIXED" if p.get("fixed") else ""))


def blocks_text() -> str:
    """Every block with ports, parameters (units, range, default, fixed) and cost: built from blocks.json, never typed by hand."""
    lines = []
    for b in table()["blocks"]:
        per = f" + {b['cost_per']['tenths'] / 10:g} per {b['cost_per']['param']}" if b.get("cost_per") else ""
        lines.append(f"- {b['name']} [{_port_text(b['in'])} -> {_port_text(b['out'])}; cost {b['cost'] / 10:g}{per}] {b.get('ai', b['doc'])}")
        lines.append("  " + "; ".join(_param_text(p) for p in b["params"]))
    return "\n".join(lines)


def _example_json(stem: str = "harm_trem") -> str:
    """An example effect on few lines, without what the reader does not need (positions, values that are the default anyway)."""
    from . import recipes_dir
    doc = json.loads((Path(recipes_dir()) / f"{stem}.ogfx").read_text(encoding="utf-8"))
    doc.pop("ui", None)
    for b in doc["blocks"]:
        b.pop("ui", None)
        spec = {p["name"]: p["default"] for p in block_by_name(b["type"])["params"]}
        b["params"] = {k: v for k, v in b.get("params", {}).items() if v != spec[k]}
    return json.dumps(doc, separators=(",", ":"))


MAX_PROMPT = 15_000            # characters: chatbots refuse very long messages (ChatGPT: estimates start around 15,000)

RULES = f"""You design guitar effects for the Valeton GP-100 pedal (OpenGP100 firmware). An effect is a small graph of blocks. Answer with ONE JSON object
(the "recipe"), nothing else: no comments, no trailing commas.

FORMAT
{{"format":1,"name":"...","short":"...","group":"modulation",
"controls":[{{"name":"Rate","unit":"Hz","min":0.5,"max":12,"default":4}}],
"blocks":[{{"type":"<block>","in":[<buffer or null>],"out":[<buffer or null>],"params":{{"<name>":<number>}}}}],
"maps":[{{"control":"Rate","block":0,"param":"rate","curve":"linear","min":0.5,"max":12}}]}}

RULES
- Blocks run in list order. Signals travel through buffers 0..{MAX_BUFFERS - 1}. Buffer 0 holds the guitar at the start; what is in it at the end is the
  output. "in" and "out" list one buffer per port, in port order (null = not connected).
- A buffer is AUDIO (stereo) or CONTROL (0..1); the first block that writes it decides. A block can only read a buffer that an EARLIER block
  wrote, of the kind its port wants. Two outputs of one block need different buffers. No feedback between blocks. A block may read and write the
  same buffer.
- An output called 'wet' is only the processed sound: "mix" it with the dry signal, so do not overwrite buffer 0 before that.
- "controls" are the pedal's knobs, at most {MAX_CONTROLS}: name 1-{CONTROL_NAME_MAX} characters, unit one of {', '.join(repr(u) for u in table()['units'])}.
- "maps" let a knob drive a parameter: "linear" min..max evenly; "exp" for Hz (min and max above 0); "direct" uses the knob's value as it is (no
  min and max). One knob can drive several parameters, a parameter has one knob. FIXED parameters cannot have one (but see switches).
- A control can be a SWITCH with named options instead of a range: {{"name":"Voice","options":["Clean","Crunch","Lead"],"default":0}} ({MIN_OPTIONS}-{MAX_OPTIONS}
  names of at most {OPTION_MAX} characters; "default" is the option's number from 0). Each map of a switch is
  {{"control":"Voice","block":0,"param":"drive","curve":"steps","values":[2,18,34]}}, one value per option. With a switch, "format" is 2. A switch, and only a
  switch, may also set "sync" (different note values).
- Note value (every "sync"): 0 off, 1..12 = 1/1, 1/2, 1/2., 1/4, 1/4., 1/4T, 1/8, 1/8., 1/8T, 1/16, 1/16T, 1/32 of the pedal's tempo; the block's rate or
  time is then ignored.
- Drawn curves: "curve", and "shaper" with curve 3, have "points" beside "params": [[x,y],[x,y,bend],...], left to right, 2..{MAX_POINTS} points, x and y
  0..1, first x 0, last x 1. Two points at the same x jump. bend -1..1 shapes the line to the next point (above 0 slow at first, below 0 fast at
  first). At most {MAX_CURVES} blocks with points.
- Limits: {MAX_BLOCKS} blocks, {MAX_MAPS} maps, {MAX_BLOB} bytes compiled; name 1-{NAME_MAX} characters, short 1-{SHORT_MAX}; all names, also of
  knobs, in plain ASCII letters whatever language the wish below is in (the pedal shows no others). Aim for a total cost of 2 to 10 (the pedal's whole chain has
  {DSP_UNITS}).
- Delay memory: {MEMORY_BUDGET // 1024} KB in all. A delay, diffuse, multitap or stutter takes 8 bytes per frame (44.1 kHz) of the longest time it can reach, rounded up to a
  power of two frames: 1400 ms = 512 KB, 742 ms = 256 KB. A tank takes 88 KB, a pitch 18 KB.

BLOCKS: name [inputs -> outputs, ? = optional; cost] what it does, then its parameters as min..max=default
{blocks_text()}

EXAMPLES
Harm Trem, lows and highs pulse in opposite phase:
{_example_json()}
Ducking Verb, quieter while you play (env into the vca's control):
{_example_json("ducking_verb")}
Note Swell, a drawn volume shape once per note (the curve's "inverse" output into the vca):
{_example_json("note_swell")}

TIPS
- Reverb: one "tank", not many delays; "shimmer" adds an octave up; "freeze" on a knob holds the sound under your playing.
- Rhythms: a synced "curve" ('inverse' output) into a "vca". Ping-pong: "delay" with "spread" 1; "lowcut" keeps repeats clean.
- Beat repeat: a synced "stutter" with "hold" on a knob. Harmony or detune: "pitch" mixed with the dry signal.
"""


def prompt(description: str = "") -> str:
    """The text to paste into a chatbot."""
    description = (description or "").strip()
    return RULES + "\nWHAT THE EFFECT SHOULD DO:\n" + \
        (description if description else "(not said: make something musical and simple that shows what the blocks can do)") + \
        "\n\nAnswer with only the JSON.\n"


# ---------------------------------------------------------------------------------------------------------------- reading an answer

def _candidates(text: str) -> list[str]:
    """JSON-looking pieces of a chatbot answer, best first: fenced blocks, then balanced {...} objects (outermost first)."""
    out = [m.group(1) for m in re.finditer(r"```[A-Za-z0-9_-]*[ \t]*\r?\n(.*?)```", text, re.S)]
    in_string = False
    escape = False
    depth = 0
    start = -1
    for i, ch in enumerate(text):
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
            if depth > MAX_DEPTH * 4:
                depth, start = 0, -1          # absurd nesting: give up on this one
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start >= 0:
                out.append(text[start:i + 1])
                start = -1
    return out


def _strip_relaxed(s: str) -> str:
    """Removes // and /* */ comments and trailing commas outside strings (chatbots like both)."""
    out = []
    i, n = 0, len(s)
    in_string = False
    while i < n:
        ch = s[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(s[i + 1])
                i += 1
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
            out.append(ch)
        elif s.startswith("//", i):
            while i < n and s[i] != "\n":
                i += 1
            continue
        elif s.startswith("/*", i):
            j = s.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        else:
            out.append(ch)
        i += 1
    text = "".join(out)
    return re.sub(r",(\s*[}\]])", r"\1", text)


def _depth_ok(value, depth=0) -> bool:
    if depth > MAX_DEPTH:
        return False
    if isinstance(value, dict):
        return all(_depth_ok(v, depth + 1) for v in value.values())
    if isinstance(value, list):
        return all(_depth_ok(v, depth + 1) for v in value)
    return True


def _parse_one(piece: str):
    """-> (doc, None) or (None, reason)."""
    for attempt in (piece, _strip_relaxed(piece)):
        try:
            value = json.loads(attempt, parse_constant=_reject_constant)
        except RecursionError:
            return None, Said("the JSON is nested far too deeply")
        except ValueError as e:
            reason = str(e)
            continue
        if not _depth_ok(value):
            return None, Said("the JSON is nested far too deeply")
        return value, None
    return None, Said("it is not valid JSON ({reason})", reason=reason)


def _reject_constant(name):
    raise ValueError(f"{name} is not allowed: every number must be a real, finite number")


def _near(name: str, options, all_of_them: str, **values) -> Said:
    """What it could have been, and everything it can be: `all_of_them` is the sentence that lists the {names}."""
    close = difflib.get_close_matches(str(name).lower(), [o.lower() for o in options], n=3, cutoff=0.5)
    close = [o for o in options if o.lower() in close]
    guess = repr(close[0]) if close else ""
    for other in close[1:]:
        guess = Said("{one} or {other}", one=guess, other=repr(other))
    return Said.all(Said("Did you mean {names}?", names=guess) if close else "", Said(all_of_them, names=", ".join(options), **values))


def _clean(doc: dict, notes: list[str], errors: list[str], edit: bool = False) -> dict:
    """Repairs what is safe to repair (case of block names, name length, missing parts) and reports the rest as plain errors."""
    doc = json.loads(json.dumps(doc))                                       # a copy, plain data only
    names = [b["name"] for b in table()["blocks"]]
    doc.setdefault("format", 1)
    if doc["format"] not in (FORMAT_VERSION, SWITCH_FORMAT):
        errors.append(Said('"format" must be 1, or 2 with a switch (it is {value}).', value=repr(doc["format"])))
    if not isinstance(doc.get("blocks"), list) or not doc["blocks"]:
        errors.append(Said('The recipe has no "blocks" list (or it is empty). It needs at least one block.'))
        return doc
    doc["group"] = "modulation"
    name = str(doc.get("name") or "AI effect")
    name = plain_text(name) or "AI effect"                                  # also a Russian one
    if len(name) > NAME_MAX:
        notes.append(Said('The name "{name}" was shortened to {n} characters.', name=name, n=NAME_MAX))
        name = name[:NAME_MAX].rstrip()
    doc["name"] = name
    short = plain_text(doc.get("short") or name[:SHORT_MAX]) or name[:SHORT_MAX]
    doc["short"] = short[:SHORT_MAX]
    renamed: dict[str, str] = {}
    given, taken = set(), []
    for i, c in enumerate(doc.get("controls") or []):
        if not isinstance(c, dict):
            errors.append(Said('controls[{i}] must be an object like {example}.', i=i, example='{"name": "Rate", "min": 0, "max": 99, "default": 50}'))
            continue
        raw = str(c.get("name", ""))
        long = plain_text(raw) if edit else plain_text(raw).replace(" ", "")          # the builder itself allows a space
        cname = knob_name(long, taken) if long or raw else ""               # two long names can become the same one
        taken.append(cname)
        if not raw.isascii():
            notes.append(Said('Knob "{name}" is called "{latin}": the pedal shows only Latin letters.', name=raw, latin=cname))
        elif len(long) > CONTROL_NAME_MAX:
            notes.append(Said('Knob name "{name}" was shortened to {n} characters.', name=long, n=CONTROL_NAME_MAX))
        if c.get("unit") not in (None, *table()["units"]):
            notes.append(Said('Knob "{name}": unit {unit} is not known, so no unit is shown (units: {units}).', name=cname, unit=repr(c.get("unit")),
                              units=", ".join(repr(u) for u in table()["units"])))
            c["unit"] = ""
        if cname != c.get("name") and raw not in given:
            renamed[raw] = cname
        given.add(raw)
        c["name"] = cname
        if isinstance(c.get("options"), list):
            fitted = []
            for o in c["options"]:
                new = option_name(str(o), fitted)
                if new != o:
                    notes.append(Said('Option "{name}" of switch "{knob}" is called "{latin}": the pedal shows up to {n} plain letters.',
                                      name=str(o), knob=cname, latin=new, n=OPTION_MAX))
                fitted.append(new)
            c["options"] = fitted
    for i, b in enumerate(doc["blocks"]):
        if not isinstance(b, dict):
            errors.append(Said('block {i} must be an object with a "type".', i=i))
            continue
        t = b.get("type")
        if t not in names:
            low = {n.lower(): n for n in names}
            if isinstance(t, str) and t.lower() in low:
                b["type"] = low[t.lower()]
            else:
                errors.append(Said.all(Said("block {i} has the unknown type {type}.", i=i, type=repr(t)),
                                       _near(str(t), names, "The block types are: {names}.")))
                continue
        spec = block_by_name(b["type"])
        params = b.get("params") or {}
        if not isinstance(params, dict):
            errors.append(Said('block {i} ("{type}"): "params" must be an object like {example}.', i=i, type=b["type"], example='{"time": 100}'))
            continue
        known = [p["name"] for p in spec["params"]]
        for k in list(params):
            if k not in known:
                errors.append(Said.all(Said('block {i} ("{type}") has no parameter {name}.', i=i, type=b["type"], name=repr(k)),
                                       _near(k, known, 'The parameters of "{type}" are: {names}.', type=b["type"])))
        for k in ("in", "out"):
            if k in b and not isinstance(b[k], list):
                errors.append(Said('block {i} ("{type}"): "{side}" must be a list of buffer numbers, for example [0].', i=i, type=b["type"], side=k))
                b[k] = []
    for m in doc.get("maps") or []:
        if isinstance(m, dict) and isinstance(m.get("control"), str) and m["control"] in renamed:
            m["control"] = renamed[m["control"]]
    knob_names = [c.get("name") for c in doc.get("controls") or [] if isinstance(c, dict)]
    for i, m in enumerate(doc.get("maps") or []):
        if isinstance(m, dict) and isinstance(m.get("control"), str) and m["control"] not in knob_names:
            errors.append(Said.all(Said("map {i}: there is no knob named {name}.", i=i, name=repr(m["control"])),
                                   _near(m["control"], [str(k) for k in knob_names], "The knobs are: {names}.")))
        if isinstance(m, dict) and isinstance(m.get("block"), int) and isinstance(m.get("param"), str) and 0 <= m["block"] < len(doc["blocks"]):
            b = doc["blocks"][m["block"]]
            if isinstance(b, dict) and b.get("type") in names:
                known = [p["name"] for p in block_by_name(b["type"])["params"]]
                if m["param"] not in known:
                    errors.append(Said.all(Said('map {i}: block {n} ("{type}") has no parameter {name}.', i=i, n=m["block"], type=b["type"], name=repr(m["param"])),
                                           _near(m["param"], known, "The parameters are: {names}.")))
    return doc


def _friendly(message: str) -> str:
    """The compiler's message with what a chatbot needs to act on it."""
    m = re.match(r"block (\d+) \((\w+)\): input (\d+) reads buffer (\d+) before anything writes it", message)
    if m:
        i, t, n, buf = m.groups()
        return Said('block {i} ("{type}") reads buffer {buffer} on input {n}, which nothing writes before it. A block can only read buffer 0 (the guitar) '
                    'or a buffer written by an earlier block in the list. Write buffer {buffer} in an earlier block\'s "out", or move the blocks.',
                    i=i, type=t, n=n, buffer=buf)
    return message


def _layout(doc: dict) -> None:
    """Puts nodes left to right by how many blocks sit before them in the signal chain (only when `ui` is missing)."""
    writer = {0: -1}
    depth = []
    for i, b in enumerate(doc["blocks"]):
        d = 0
        for buf in (b.get("in") or [])[:2]:
            if buf is not None and int(buf) in writer:
                d = max(d, writer[int(buf)] + 1)
        depth.append(d)
        for buf in (b.get("out") or [])[:2]:
            if buf is not None:
                writer[int(buf)] = d
    rows: dict[int, int] = {}
    for b, d in zip(doc["blocks"], depth):
        r = rows.get(d, 0)
        rows[d] = r + 1
        b["ui"] = {"x": 60 + 230 * d, "y": 20 + 150 * r}
    right = max(depth) if depth else 0
    doc["ui"] = {"in": [-180, 100], "out": [60 + 230 * (right + 1), 100]}


@dataclass
class PasteResult:
    graph: Graph | None = None
    doc: dict | None = None
    errors: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    arranged: bool = False                          # no positions were written: the loader chose them

    @property
    def ok(self) -> bool:
        return self.graph is not None and not self.errors

    def errors_for_ai(self) -> str:
        """Text for the clipboard: what was wrong, in words a chatbot can act on."""
        return errors_for_ai(self.errors)


def errors_for_ai(errors) -> str:
    lines = ["The effect recipe you gave could not be loaded. Please fix these problems and answer again with only the corrected JSON:", ""]
    lines += [f"{i + 1}. {e}" for i, e in enumerate(errors)] or ["1. No JSON recipe was found in your answer. Answer with only the JSON object."]
    return "\n".join(lines) + "\n"


def _costs_text(rec: dict) -> str:
    parts = []
    for i, b in enumerate(rec["blocks"]):
        per = b["spec"].get("cost_per")
        tenths = b["spec"]["cost"] + (per["tenths"] * int(_value(b, per["param"]) + 0.5) if per else 0)
        parts.append(f'block {i} ("{b["spec"]["name"]}") {tenths / 10:g}')
    return ", ".join(parts)


def recipe_text(doc: dict) -> str:
    """The recipe for a person to read and edit: one knob, block or link on a line, like the built-in files; knobs linked by name."""
    def plain(v):                                             # 12, not 12.0
        if isinstance(v, float) and v.is_integer() and abs(v) < 1e9:
            return int(v)
        if isinstance(v, dict):
            return {k: plain(x) for k, x in v.items()}
        return [plain(x) for x in v] if isinstance(v, list) else v

    doc = plain(doc)
    names = [c["name"] for c in doc.get("controls", [])]
    if len(set(names)) == len(names):                         # two knobs of one name can only be told apart by number
        for m in doc.get("maps", []):
            m["control"] = names[m["control"]]
    one = lambda v: json.dumps(v, ensure_ascii=False)
    parts = []
    for k, v in doc.items():
        if isinstance(v, list) and v:
            parts.append(f"  {one(k)}: [\n" + ",\n".join("    " + one(x) for x in v) + "\n  ]")
        else:
            parts.append(f"  {one(k)}: {one(v)}")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def _changes(written: dict, used: dict, notes: list) -> list:
    """What loading changed or left out of the recipe as it was written and `notes` does not already tell."""
    out = []

    def changed(where, old, new):
        if old != new:
            out.append(Said("{where}: {old} became {new}.", where=where, old=repr(old), new=repr(new)))

    def only(where, d, *known):
        for k in d if isinstance(d, dict) else ():
            if k not in known:
                out.append(Said("{where} is not part of a recipe and was left out.", where=where + str(k)))

    only("", written, "format", "name", "short", "group", "controls", "blocks", "maps", "ui")
    only("ui.", written.get("ui"), "in", "out")
    if len(str(written.get("name") or "")) <= NAME_MAX:       # a longer one has its note
        changed("name", written.get("name"), used["name"])
    for k in ("short", "group"):
        if k in written:
            changed(k, written[k], used[k])
    for i, (a, b) in enumerate(zip(written.get("controls") or [], used.get("controls") or [])):
        only(f"controls[{i}].", a, "name", "default", *(("options",) if a.get("options") is not None else ("unit", "min", "max")))
        raw = str(a.get("name", ""))
        if raw.isascii() and len(raw) <= CONTROL_NAME_MAX:
            changed(f"controls[{i}].name", a.get("name"), b["name"])
    for i, (a, b) in enumerate(zip(written["blocks"], used["blocks"])):
        only(f"blocks[{i}].", a, "type", "in", "out", "params", "ui", "points")
        only(f"blocks[{i}].ui.", a.get("ui"), "x", "y")
        changed(f"blocks[{i}].type", a["type"], b["type"])
        for side in ("in", "out"):
            if any(x is not None for x in (a.get(side) or [])[2:]):
                out.append(Said("{where} is not part of a recipe and was left out.", where=f"blocks[{i}].{side}[2…]"))
    switches = {k for i, c in enumerate(used.get("controls") or []) if c.get("options") for k in (i, c["name"])}
    for i, m in enumerate(written.get("maps") or []):
        only(f"maps[{i}].", m, "control", "block", "param", "curve", *(("values",) if m.get("control") in switches else ("min", "max")))
    if "ui" not in written or any("ui" not in b for b in written["blocks"]):
        out.append(Said("Not every block had a position, so they were arranged again."))
    return out


def load_pasted(text, edit: bool = False) -> PasteResult:
    """Cuts the recipe out of a chatbot's answer and loads it. Never raises; every problem comes back in `errors`.
    `edit`: the person's own recipe, changed by hand. It may cost more DSP than the pedal has (the builder allows that while working),
    and `notes` tells everything loading changed."""
    res = PasteResult()
    if not isinstance(text, str):
        res.errors.append(Said("No text was given."))
        return res
    if len(text) > MAX_PASTE:
        res.errors.append(Said("The text is far too long to be an effect recipe ({n} characters; a recipe is a few KB). Answer with only the JSON object.",
                               n=f"{len(text):,}"))
        return res
    text = "".join(ch for ch in text if ch in "\n\r\t" or ord(ch) >= 0x20).strip()
    if not text:
        res.errors.append(Said("The text is empty. Paste the chatbot's whole answer."))
        return res
    reasons = []
    doc = None
    for piece in _candidates(text) or ([text] if text.lstrip().startswith("{") else []):
        value, why = _parse_one(piece)
        if value is None:
            reasons.append(why)
        elif isinstance(value, dict) and "blocks" in value:
            doc = value
            break
        elif isinstance(value, dict):
            reasons.append(Said('a JSON object was found but it has no "blocks" list'))
    if doc is None:
        res.errors.append(Said.all(Said("No effect recipe was found in the text."), Said("The closest piece: {reason}.", reason=reasons[0]) if reasons else "",
                                   Said('The answer must be a JSON object with "name", "controls", "blocks" and "maps".')))
        return res
    errors, notes = res.errors, res.notes
    written = doc
    try:
        doc = _clean(doc, notes, errors, edit)
    except (TypeError, ValueError, KeyError, AttributeError, IndexError) as e:             # a number where a list belongs
        errors.append(Said("The recipe is not in the expected shape ({error}). Follow the JSON FORMAT exactly.", error=f"{type(e).__name__}: {e}"))
    if errors:
        return res
    try:
        rec = normalise(doc)
        validate(doc)
    except RecipeError as e:
        message = e.args[0]
        if "at most" in message and "blocks" in message:
            message = Said.all(message, Said("(this recipe has {n})", n=len(doc["blocks"])))
        res.errors.append(_friendly(message))
        return res
    except (TypeError, ValueError, KeyError, AttributeError, IndexError) as e:
        res.errors.append(Said("The recipe is not in the expected shape ({error}). Follow the JSON FORMAT exactly.", error=f"{type(e).__name__}: {e}"))
        return res
    try:
        cost = cost_units(rec)
        if cost > DSP_UNITS and not edit:
            res.errors.append(Said("The effect costs {cost} DSP units but the whole pedal chain has only {limit}. Block costs: {costs}. Use fewer or "
                                   "cheaper blocks.", cost=cost, limit=DSP_UNITS, costs=_costs_text(rec)))
            return res
        if "ui" not in doc or any("ui" not in b for b in doc["blocks"]):
            _layout(doc)
            res.arranged = True
        res.graph = Graph.from_recipe(doc)
        res.doc = doc
        if edit:
            notes += _changes(written, doc, notes)
    except (RecipeError, TypeError, ValueError, KeyError, IndexError, AttributeError) as e:
        res.errors.append(Said("The recipe could not be opened: {error}", error=e.args[0] if isinstance(e, RecipeError) else str(e)))
    return res
