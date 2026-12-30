"""The effect builder's editing model (no Qt): blocks as nodes, cables between ports, knobs mapped to block parameters.

The app edits a Graph; `to_recipe()` turns it into the JSON recipe that `compile_recipe` takes (buffers numbered, blocks put in an order that
works). `Graph.from_recipe()` goes the other way, so every `.ogfx` can be opened. The graph keeps the node positions in the recipe's "ui".
Undo/redo is a stack of snapshots (the whole graph is small)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from .compile import (CONTROL, CONTROL_NAME_MAX, AUDIO, CURVES, FORMAT_VERSION, MAX_BLOCKS, MAX_BUFFERS, MAX_CONTROLS, MAX_CURVES, MAX_MAPS, MAX_OPTIONS,
                      MEMORY_BUDGET, MIN_OPTIONS, NO_BUFFER, OPTION_MAX, SWITCH_FORMAT, RecipeError, Said, block_by_name, cost_units, effect_name,
                      memory_bytes, normalise_points, plain_text, reachable, ring_frames, short_name, table, validate)

IN, OUT = "in", "out"            # the effect's audio coming in / going out (buffer 0)
# what the app calls the blocks
TITLE = {"split": "Split", "mix": "Mix", "vca": "Gain (VCA)", "pan": "Pan", "lfo": "LFO", "curve": "Drawn curve", "env": "Envelope", "filter": "Filter",
         "shaper": "Shaper", "delay": "Delay", "allpass": "Allpass", "diffuse": "Diffuser", "osc": "Oscillator", "ring": "Ring mod",
         "sh": "Sample hold", "step": "Step seq", "slew": "Slew", "math": "Math", "comp": "Compressor", "gate": "Gate", "crush": "Crusher",
         "multitap": "Multitap", "tank": "Reverb tank", "pitch": "Pitch shift", "stutter": "Stutter"}


class GraphError(RecipeError):
    """An edit or export that cannot be done; the message says why, in plain words."""


def _fitted(text: str, most: int, fallback: str, taken) -> str:
    base = plain_text(text)[:most].rstrip() or fallback
    name, k = base, 1
    while name in taken:
        k += 1
        name = base[:most - len(str(k))].rstrip() + str(k)
    return name


def knob_name(text: str, taken=()) -> str:
    """A name the pedal can show: plain letters, at most 7, not one of `taken` (Crossover -> Crossov, then Crosso2)."""
    return _fitted(text, CONTROL_NAME_MAX, "Knob", taken)


def option_name(text: str, taken=()) -> str:
    """The same for one option of a switch."""
    return _fitted(text, OPTION_MAX, "Option", taken)


def block_said(type_name: str) -> Said:
    return Said.named(type_name, TITLE.get(type_name, type_name))


def _kind(port) -> int:
    return table()["kinds"][port["kind"]]


class Graph:
    def __init__(self):
        self.name, self.short, self.group = "My FX", "MyFX", "modulation"
        self.controls: list = []                 # {"name","unit","min","max","default"}; a switch also "options" (min 0, max n - 1)
        self.nodes: list = []                    # {"id","type","params":{name:value},"x","y"} and "points" (a drawn curve)
        self.cables: list = []                   # {"src": id|IN, "sp": port, "dst": id|OUT, "dp": port}
        self.maps: list = []                     # {"control": index, "node": id, "param": name, "curve", "min", "max"}; of a switch:
                                                 # curve "steps" and "values", one per option
        self.pos = {IN: [-260.0, 80.0], OUT: [520.0, 80.0]}
        self._next = 0
        self._undo: list = []
        self._redo: list = []

    # ------------------------------------------------------------ lookups
    def node(self, nid) -> dict:
        for n in self.nodes:
            if n["id"] == nid:
                return n
        raise GraphError("no block {n}", n=nid)

    def spec(self, nid) -> dict:
        return block_by_name(self.node(nid)["type"])

    def out_ports(self, nid):
        """[(port index, port dict)] of a node; IN has one audio output, OUT has no outputs."""
        if nid == IN:
            return [(0, {"kind": "audio", "name": "in", "required": False})]
        if nid == OUT:
            return []
        return [(i, p) for i, p in enumerate(self.spec(nid)["out"]) if p is not None]

    def in_ports(self, nid):
        if nid == OUT:
            return [(0, {"kind": "audio", "required": True, "name": "out"})]
        if nid == IN:
            return []
        return [(i, p) for i, p in enumerate(self.spec(nid)["in"]) if p is not None]

    def cable_into(self, dst, dp):
        return next((c for c in self.cables if c["dst"] == dst and c["dp"] == dp), None)

    # ------------------------------------------------------------ undo
    def _snapshot(self):
        return copy.deepcopy((self.name, self.short, self.group, self.controls, self.nodes, self.cables, self.maps, self.pos, self._next))

    def _restore(self, s):
        (self.name, self.short, self.group, self.controls, self.nodes, self.cables, self.maps, self.pos, self._next) = copy.deepcopy(s)

    def checkpoint(self):
        """Call before an edit that should be one undo step."""
        self._undo.append(self._snapshot())
        del self._undo[:-100]
        self._redo.clear()

    def take(self, other: "Graph"):
        """Becomes `other`, as one undo step."""
        self.checkpoint()
        self._restore(other._snapshot())

    def set_name(self, name: str):
        """Names the effect for good: undo and redo keep this name (used when it is saved under it)."""
        if effect_name(name) != self.name:
            self.name = effect_name(name)
            self.short = short_name(self.name)
        for steps in (self._undo, self._redo):
            steps[:] = [(self.name, self.short, *s[2:]) for s in steps]

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._snapshot())
        self._restore(self._undo.pop())
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._snapshot())
        self._restore(self._redo.pop())
        return True

    # ------------------------------------------------------------ editing
    def add_node(self, type_name: str, x: float = 0.0, y: float = 0.0, params=None) -> int:
        spec = block_by_name(type_name)
        if len(self.nodes) >= MAX_BLOCKS:
            raise GraphError("at most {n} blocks", n=MAX_BLOCKS)
        self.checkpoint()
        nid = self._next
        self._next += 1
        values = {p["name"]: p["default"] for p in spec["params"]}
        values.update(params or {})
        self.nodes.append({"id": nid, "type": type_name, "params": values, "x": float(x), "y": float(y)})
        if type_name == "curve":
            self.nodes[-1]["points"] = [[0.0, 1.0], [1.0, 0.0]]
        return nid

    def remove_node(self, nid):
        self.node(nid)
        self.checkpoint()
        self.nodes = [n for n in self.nodes if n["id"] != nid]
        self.cables = [c for c in self.cables if nid not in (c["src"], c["dst"])]
        self.maps = [m for m in self.maps if m["node"] != nid]

    def move_node(self, nid, x, y, checkpoint=False):
        if checkpoint:
            self.checkpoint()
        if nid in (IN, OUT):
            self.pos[nid] = [float(x), float(y)]
        else:
            n = self.node(nid)
            n["x"], n["y"] = float(x), float(y)

    def set_param(self, nid, name, value, checkpoint=True):
        n = self.node(nid)
        p = next((p for p in self.spec(nid)["params"] if p["name"] == name), None)
        if p is None:
            raise GraphError("{block} has no parameter {name}", block=block_said(n["type"]), name=repr(name))
        if checkpoint:
            self.checkpoint()
        n["params"][name] = min(p["max"], max(p["min"], float(value)))

    def set_points(self, nid, points, checkpoint=True):
        """The drawn curve of a block: [[x, y], [x, y, bend], ...], everything 0..1 (bend -1..1). None = a straight line."""
        n = self.node(nid)
        if not self.spec(nid).get("points"):
            raise GraphError("{block} has no curve to draw", block=block_said(n["type"]))
        normalise_points(points, n["type"])                  # refuses what the pedal would refuse
        if checkpoint:
            self.checkpoint()
        n["points"] = copy.deepcopy(points)

    def can_connect(self, src, sp, dst, dp):
        """(True, "") or (False, why). Used to light up the ports a cable can go to."""
        if src == dst:
            return False, Said("a block cannot feed itself")
        if src == OUT or dst == IN:
            return False, Said("cables go from an output to an input")
        outs, ins = dict(self.out_ports(src)), dict(self.in_ports(dst))
        if sp not in outs or dp not in ins:
            return False, Said("no such port")
        if _kind_name(outs[sp]) != _kind_name(ins[dp]):
            return False, (Said("audio output into control input") if _kind_name(outs[sp]) == "audio" else Said("control output into audio input"))
        if self._reaches(dst, src):
            return False, Said("that would make a loop")
        return True, ""

    def _reaches(self, a, b) -> bool:
        seen, todo = set(), [a]
        while todo:
            x = todo.pop()
            if x == b:
                return True
            if x in seen:
                continue
            seen.add(x)
            todo += [c["dst"] for c in self.cables if c["src"] == x]
        return False

    def connect(self, src, sp, dst, dp):
        """Cable from an output to an input. An input takes one cable: a new one replaces the old one."""
        ok, why = self.can_connect(src, sp, dst, dp)
        if not ok:
            raise GraphError(why)
        self.checkpoint()
        self.cables = [c for c in self.cables if not (c["dst"] == dst and c["dp"] == dp)]
        self.cables.append({"src": src, "sp": sp, "dst": dst, "dp": dp})

    def disconnect(self, dst, dp):
        if self.cable_into(dst, dp) is None:
            return
        self.checkpoint()
        self.cables = [c for c in self.cables if not (c["dst"] == dst and c["dp"] == dp)]

    # ---- knobs and maps
    def add_control(self, name="Knob", unit="", lo=0.0, hi=99.0, default=50.0) -> int:
        if len(self.controls) >= MAX_CONTROLS:
            raise GraphError("at most {n} knobs", n=MAX_CONTROLS)
        self.checkpoint()
        name = knob_name(name, [c["name"] for c in self.controls])
        self.controls.append({"name": name, "unit": unit, "min": float(lo), "max": float(hi), "default": float(default)})
        return len(self.controls) - 1

    def update_control(self, index, **fields):
        options = self.controls[index].get("options")
        if options and {"min", "max", "unit", "options"} & set(fields):
            raise GraphError("a switch has options, not a range")
        if "name" in fields:
            fields["name"] = knob_name(fields["name"], [c["name"] for i, c in enumerate(self.controls) if i != index])
        if options and "default" in fields:
            fields["default"] = float(min(len(options) - 1, max(0, int(float(fields["default"]) + 0.5))))
        self.checkpoint()
        self.controls[index].update(fields)

    # ---- switches: a control with named options; each of its links has one value per option
    def add_switch(self, name="Switch", options=("Off", "On"), default=0) -> int:
        if len(self.controls) >= MAX_CONTROLS:
            raise GraphError("at most {n} knobs", n=MAX_CONTROLS)
        if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
            raise GraphError("a switch has {lo} to {hi} options", lo=MIN_OPTIONS, hi=MAX_OPTIONS)
        names = []
        for o in options:
            names.append(option_name(o, names))
        self.checkpoint()
        self.controls.append({"name": knob_name(name, [c["name"] for c in self.controls]), "unit": "", "min": 0.0, "max": float(len(names) - 1),
                              "default": float(min(len(names) - 1, max(0, int(default)))), "options": names})
        return len(self.controls) - 1

    def _switch(self, index) -> dict:
        if not 0 <= index < len(self.controls) or not self.controls[index].get("options"):
            raise GraphError("no such switch")
        return self.controls[index]

    def _param(self, nid, name) -> dict:
        return next(p for p in self.spec(nid)["params"] if p["name"] == name)

    def _fit_value(self, nid, name, value) -> float:
        """A value a link may set: inside the parameter's range, whole for a list (a shape, a note value)."""
        p = self._param(nid, name)
        v = min(p["max"], max(p["min"], float(value)))
        return float(round(v)) if p["unit"][:1].isdigit() else v

    def make_switch(self, index):
        """A knob becomes a switch with "Off" and "On": each link gets the values the knob gave at its two ends."""
        c = self.controls[index]
        if c.get("options"):
            return
        self.checkpoint()
        n = MIN_OPTIONS
        at = (c["default"] - c["min"]) / (c["max"] - c["min"]) if c["max"] > c["min"] else 0.0
        for m in self.maps:
            if m["control"] != index:
                continue
            lo, hi = (c["min"], c["max"]) if m["curve"] == "direct" else (m["min"], m["max"])
            values = [lo * (hi / lo) ** (i / (n - 1)) if m["curve"] == "exp" and lo > 0 and hi > 0 else lo + (hi - lo) * i / (n - 1) for i in range(n)]
            m.update(curve="steps", min=0.0, max=0.0, values=[self._fit_value(m["node"], m["param"], v) for v in values])
        c.update(unit="", min=0.0, max=float(n - 1), default=float(int(at * (n - 1) + 0.5)), options=["Off", "On"])

    def make_knob(self, index):
        """A switch becomes a knob: each link goes from its first option's value to its last. What a knob cannot drive (a note value)
        is let go and keeps the value of the option the switch started on."""
        c = self._switch(index)
        self.checkpoint()
        start, n = int(c["default"]), len(c.pop("options"))
        keep = []
        for m in self.maps:
            if m["control"] == index:
                values = m.pop("values")
                if not reachable(self._param(m["node"], m["param"]), False):
                    self.node(m["node"])["params"][m["param"]] = values[start]
                    continue
                m.update(curve="linear", min=values[0], max=values[-1])
            keep.append(m)
        self.maps = keep
        c.update(unit="", min=0.0, max=99.0, default=float(round(99 * start / (n - 1))))

    def add_option(self, index, name="Option"):
        """A new last option; every link starts it with the value of the one before."""
        c = self._switch(index)
        if len(c["options"]) >= MAX_OPTIONS:
            raise GraphError("a switch has {lo} to {hi} options", lo=MIN_OPTIONS, hi=MAX_OPTIONS)
        self.checkpoint()
        c["options"].append(option_name(name, c["options"]))
        c["max"] = float(len(c["options"]) - 1)
        for m in self.maps:
            if m["control"] == index:
                m["values"].append(m["values"][-1])

    def remove_option(self, index, which):
        c = self._switch(index)
        if len(c["options"]) <= MIN_OPTIONS:
            raise GraphError("a switch has {lo} to {hi} options", lo=MIN_OPTIONS, hi=MAX_OPTIONS)
        if not 0 <= which < len(c["options"]):
            raise GraphError("no such option")
        self.checkpoint()
        del c["options"][which]
        c["max"] = float(len(c["options"]) - 1)
        start = int(c["default"])
        c["default"] = float(min(start - (start > which), len(c["options"]) - 1))
        for m in self.maps:
            if m["control"] == index:
                del m["values"][which]

    def rename_option(self, index, which, name):
        c = self._switch(index)
        if not 0 <= which < len(c["options"]):
            raise GraphError("no such option")
        new = option_name(name, [o for i, o in enumerate(c["options"]) if i != which])
        if new != c["options"][which]:
            self.checkpoint()
            c["options"][which] = new

    def set_option_value(self, nid, param, which, value, checkpoint=True):
        """What option `which` sets on a parameter that is on a switch."""
        m = self.map_of(nid, param)
        if m is None or m["curve"] != "steps" or not 0 <= which < len(m["values"]):
            raise GraphError("no such option")
        if checkpoint:
            self.checkpoint()
        m["values"][which] = self._fit_value(nid, param, value)

    def remove_control(self, index):
        self.checkpoint()
        del self.controls[index]
        self.maps = [m for m in self.maps if m["control"] != index]
        for m in self.maps:
            if m["control"] > index:
                m["control"] -= 1

    def move_control(self, index, to):
        """Puts knob `index` at place `to`: the order the pedal shows them in. Its links go with it."""
        if index == to or not (0 <= index < len(self.controls) and 0 <= to < len(self.controls)):
            return
        self.checkpoint()
        order = list(range(len(self.controls)))
        order.insert(to, order.pop(index))                 # order[new place] = old place
        self.controls = [self.controls[i] for i in order]
        for m in self.maps:
            if 0 <= m["control"] < len(order):
                m["control"] = order.index(m["control"])

    def set_map(self, control, nid, param, curve="linear", lo=0.0, hi=1.0, values=None):
        """Knob `control` drives parameter `param` of node `nid`. One knob can drive several parameters; a parameter has one knob.
        On a switch the link has one value per option instead (`values`, else what the parameter has now); curve, lo and hi are not used."""
        if not 0 <= control < len(self.controls):
            raise GraphError("no such knob")
        spec = self.spec(nid)
        target = next((p for p in spec["params"] if p["name"] == param), None)
        if target is None:
            raise GraphError("{block} has no parameter {name}", block=block_said(spec["name"]), name=repr(param))
        options = self.controls[control].get("options")
        if not reachable(target, bool(options)):
            raise GraphError("{param} is a count or a setting that cannot change while playing: a knob cannot drive it", param=Said(param))
        if sum(m["node"] != nid or m["param"] != param for m in self.maps) + 1 > MAX_MAPS:
            raise GraphError("at most {n} knob links", n=MAX_MAPS)
        self.checkpoint()
        self.maps = [m for m in self.maps if not (m["node"] == nid and m["param"] == param)]
        if options:
            values = [self.node(nid)["params"][param]] * len(options) if values is None else list(values)
            if len(values) != len(options):
                raise GraphError("no such option")
            self.maps.append({"control": control, "node": nid, "param": param, "curve": "steps", "min": 0.0, "max": 0.0,
                              "values": [self._fit_value(nid, param, v) for v in values]})
        else:
            self.maps.append({"control": control, "node": nid, "param": param, "curve": curve, "min": float(lo), "max": float(hi)})

    def clear_map(self, nid, param):
        if any(m["node"] == nid and m["param"] == param for m in self.maps):
            self.checkpoint()
            self.maps = [m for m in self.maps if not (m["node"] == nid and m["param"] == param)]

    def map_of(self, nid, param):
        return next((m for m in self.maps if m["node"] == nid and m["param"] == param), None)

    # ------------------------------------------------------------ problems the person can fix (not raising)
    def problems(self) -> list:
        out = []
        for n in self.nodes:
            for i, p in self.in_ports(n["id"]):
                if p.get("required") and self.cable_into(n["id"], i) is None:
                    out.append(Said("{block} {n}: connect its input", block=block_said(n["type"]), n=n["id"] + 1))
        if self.cable_into(OUT, 0) is None:
            out.append(Said("Out: connect something to the output"))
        if not self.nodes:
            out.append(Said("Add at least one block"))
        if sum(bool(n.get("points")) for n in self.nodes) > MAX_CURVES:
            out.append(Said("At most {n} drawn curves in one effect: remove one", n=MAX_CURVES))
        if self.memory() > MEMORY_BUDGET:
            out.append(Said("The delays need {used} KB of memory, at most {limit} KB: shorten a delay time", used=self.memory() // 1024,
                            limit=MEMORY_BUDGET // 1024))
        return out

    # ------------------------------------------------------------ export
    def _order(self) -> list:
        """Block ids in an order that works: sources before their users; the block that feeds Out last of everything that reads the dry signal."""
        ids = [n["id"] for n in self.nodes]
        deps = {i: set() for i in ids}
        for c in self.cables:
            if c["src"] in deps and c["dst"] in deps:
                deps[c["dst"]].add(c["src"])
        to_out = self.cable_into(OUT, 0)
        sink = to_out["src"] if to_out and to_out["src"] in deps else None
        if sink is not None:
            for c in self.cables:                # the sink overwrites buffer 0: everything that reads the dry signal goes first
                if c["src"] == IN and c["dst"] in deps and c["dst"] != sink:
                    deps[sink].add(c["dst"])
        order, done = [], set()
        while len(order) < len(ids):
            ready = [i for i in ids if i not in done and deps[i] <= done]
            if not ready:
                raise GraphError("the cables cannot be ordered: a block that feeds the output is also needed before it by another block "
                                 "reading the dry signal")
            order.append(ready[0])
            done.add(ready[0])
        return order

    def to_recipe(self) -> dict:
        problems = self.problems()
        if problems:
            raise GraphError(problems[0])
        order = self._order()
        to_out = self.cable_into(OUT, 0)
        sink = (to_out["src"], to_out["sp"])
        users = {}                                           # (node, port) -> block positions reading it
        for c in self.cables:
            users.setdefault((c["src"], c["sp"]), []).append(order.index(c["dst"]) if c["dst"] in order else len(order))
        last_use = {k: max(v) for k, v in users.items()}
        kinds = [0] * MAX_BUFFERS
        kinds[0] = AUDIO
        buf_of = {(IN, 0): 0}
        holder = {0: (IN, 0)}                                # buffer -> signal it carries now
        blocks = []
        for pos, nid in enumerate(order):
            n, spec = self.node(nid), self.spec(nid)
            ins = [NO_BUFFER, NO_BUFFER]
            for i, p in self.in_ports(nid):
                c = self.cable_into(nid, i)
                ins[i] = buf_of[(c["src"], c["sp"])] if c else NO_BUFFER
            for b, sig in list(holder.items()):              # buffers whose last reader is this block may be written by it
                if sig != sink and last_use.get(sig, -1) <= pos:
                    del holder[b]
            outs = [NO_BUFFER, NO_BUFFER]
            for i, p in self.out_ports(nid):
                sig = (nid, i)
                wanted = sig in users or p.get("required")
                if not wanted and sig != sink:
                    continue
                k = _kind(p)
                if sig == sink:
                    b = 0
                else:
                    b = next((j for j in range(1, MAX_BUFFERS) if j not in holder and kinds[j] in (0, k) and j not in outs), None)
                    if b is None:
                        raise GraphError("too many signals at once (at most {n} cables alive at the same time besides the main audio): "
                                         "merge some of them", n=MAX_BUFFERS - 1)
                kinds[b] = k
                outs[i] = b
                buf_of[sig] = b
                if sig in users or sig == sink:
                    holder[b] = sig
            blocks.append({"type": n["type"], "in": [None if x == NO_BUFFER else x for x in ins],
                           "out": [None if x == NO_BUFFER else x for x in outs], "params": dict(n["params"]),
                           "ui": {"x": int(n["x"]), "y": int(n["y"])}})
            if n.get("points"):
                blocks[-1]["points"] = copy.deepcopy(n["points"])
        index = {nid: i for i, nid in enumerate(order)}
        maps = []
        for m in self.maps:
            if m["node"] not in index:
                continue
            d = {"control": m["control"], "block": index[m["node"]], "param": m["param"], "curve": m["curve"]}
            if m["curve"] == "steps":
                d["values"] = list(m["values"])
            elif m["curve"] != "direct":
                d.update(min=m["min"], max=m["max"])
            maps.append(d)
        switched = any(c.get("options") for c in self.controls)
        controls = [{"name": c["name"], "options": list(c["options"]), "default": int(c["default"])} if c.get("options") else dict(c)
                    for c in self.controls]
        for c in controls:
            if not c.get("unit"):
                c.pop("unit", None)
        return {"format": SWITCH_FORMAT if switched else FORMAT_VERSION, "name": self.name, "short": self.short, "group": self.group,
                "controls": controls, "blocks": blocks, "maps": maps, "ui": {"in": list(self.pos[IN]), "out": list(self.pos[OUT])}}

    def check(self) -> bytes:
        """Compile; raises RecipeError / GraphError with a message."""
        from .compile import compile_recipe
        return compile_recipe(self.to_recipe())

    def cost(self) -> int:
        """DSP cost in pedal units (0 for an empty graph)."""
        if not self.nodes:
            return 0
        return cost_units(self._pseudo_recipe())

    def _pseudo_recipe(self) -> dict:
        """The normalised recipe form the cost and memory rules work on, built without needing a complete graph."""
        index = {n["id"]: i for i, n in enumerate(self.nodes)}
        blocks = []
        for n in self.nodes:
            spec = self.spec(n["id"])
            ids = {p["name"]: p["id"] for p in spec["params"]}
            blocks.append({"spec": spec, "params": {ids[k]: v for k, v in n["params"].items() if k in ids},
                           "in": [0 if self.cable_into(n["id"], i) else NO_BUFFER for i in range(2)], "out": [NO_BUFFER] * 2})
        maps = []
        for m in self.maps:
            if m["node"] in index and 0 <= m["control"] < len(self.controls):
                spec = self.spec(m["node"])
                pid = next(p["id"] for p in spec["params"] if p["name"] == m["param"])
                maps.append({"control": m["control"], "block": index[m["node"]], "param": pid, "curve": CURVES[m["curve"]],
                             "min": m["min"], "max": m["max"], **({"values": m["values"]} if "values" in m else {})})
        return {"blocks": blocks, "maps": maps, "controls": [dict(c) for c in self.controls]}

    def memory(self) -> int:
        """Bytes of delay memory the effect needs on the pedal."""
        return memory_bytes(self._pseudo_recipe()) if self.nodes else 0

    def ring_kb(self, nid) -> int:
        """KB of delay ring one block uses (0 = none)."""
        rec = self._pseudo_recipe()
        return ring_frames(rec, next(i for i, n in enumerate(self.nodes) if n["id"] == nid)) * 8 // 1024

    # ------------------------------------------------------------ import
    @classmethod
    def from_recipe(cls, doc: dict) -> "Graph":
        rec = validate(doc)                                  # refuses what the pedal would refuse
        g = cls()
        g.name, g.short, g.group = rec["name"], rec["short"], doc.get("group", "modulation")
        g.controls = []
        for c, known in zip(doc.get("controls", []), rec["controls"]):
            if known.get("options"):
                g.controls.append({"name": c["name"], "unit": "", "min": 0.0, "max": known["max"], "default": known["default"],
                                   "options": list(known["options"])})
                continue
            g.controls.append({"name": c["name"], "unit": c.get("unit", ""), "min": float(c.get("min", 0)),
                               "max": float(c.get("max", 99)), "default": float(c.get("default", c.get("min", 0)))})
        writer = {0: (IN, 0)}
        for i, b in enumerate(doc["blocks"]):
            ui = b.get("ui", {})
            nid = g._next
            g._next += 1
            g.nodes.append({"id": nid, "type": b["type"], "params": {**{p["name"]: p["default"] for p in block_by_name(b["type"])["params"]},
                                                                    **{k: float(v) for k, v in (b.get("params") or {}).items()}},
                            "x": float(ui.get("x", 60 + 230 * (i % 4))), "y": float(ui.get("y", 40 + 140 * (i // 4)))})
            if b.get("points"):
                g.nodes[-1]["points"] = copy.deepcopy(b["points"])
            for port, buf in enumerate(list(b.get("in", []))[:2]):
                if buf is not None:
                    src, sp = writer[int(buf)]
                    g.cables.append({"src": src, "sp": sp, "dst": nid, "dp": port})
            for port, buf in enumerate(list(b.get("out", []))[:2]):
                if buf is not None:
                    writer[int(buf)] = (nid, port)
        src, sp = writer[0]
        g.cables.append({"src": src, "sp": sp, "dst": OUT, "dp": 0})
        ids = [n["id"] for n in g.nodes]
        names = [c["name"] for c in g.controls]
        for m, known in zip(doc.get("maps", []), rec["maps"]):
            ctl = names.index(m["control"]) if isinstance(m["control"], str) else int(m["control"])
            if "values" in known:
                g.maps.append({"control": ctl, "node": ids[int(m["block"])], "param": m["param"], "curve": "steps", "min": 0.0, "max": 0.0,
                               "values": list(known["values"])})
                continue
            g.maps.append({"control": ctl, "node": ids[int(m["block"])], "param": m["param"], "curve": m.get("curve", "linear"),
                           "min": float(m.get("min", 0)), "max": float(m.get("max", 1))})
        ui = doc.get("ui", {})
        for k in (IN, OUT):
            if k in ui:
                g.pos[k] = [float(ui[k][0]), float(ui[k][1])]
        if g.nodes and "ui" not in doc:                      # no positions saved: lay out left to right
            xs = sorted({n["x"] for n in g.nodes})
            g.pos[IN] = [min(xs) - 240.0, 80.0]
            g.pos[OUT] = [max(xs) + 260.0, 80.0]
        return g

    @classmethod
    def load(cls, path) -> "Graph":
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        if "draft" in doc:                                   # an unfinished graph saved as it was
            g = cls()
            g._restore(doc["draft"])
            if not g.name.isascii():
                g.name = effect_name(g.name)
            g.short = short_name(g.short)
            return g
        return cls.from_recipe(doc)

    def save(self, path) -> bool:
        """Writes the recipe (.ogfx). A graph that is not finished yet is saved as a draft the editor can open again; returns True for a
        finished recipe."""
        try:
            Path(path).write_text(json.dumps(self.to_recipe(), indent=1) + "\n", encoding="utf-8")
            return True
        except RecipeError:
            Path(path).write_text(json.dumps({"format": 1, "draft": self._snapshot()}) + "\n", encoding="utf-8")
            return False

    def cost_of_recipe(self) -> int:
        return cost_units(self.to_recipe())


def _kind_name(port) -> str:
    return port["kind"]
