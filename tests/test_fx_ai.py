"""Ask an AI: the prompt carries everything, and answers of any shape load or fail with errors a chatbot can act on."""
import copy
import json

import pytest

from gp100mods import fxbuilder as fx
from gp100mods.fxbuilder import ai


def phaser():
    doc = fx.load_ogfx(fx.recipes_dir() / "phaser.ogfx")
    doc.pop("ui", None)
    for b in doc["blocks"]:
        b.pop("ui", None)
    return doc


def test_prompt_mentions_every_block_param_and_limit():
    text = ai.prompt()
    for b in fx.table()["blocks"]:
        row = text.split(f"\n- {b['name']} [")[1].split("\n- ")[0]
        for p in b["params"]:
            assert f"{p['name']} {p['min']:g}..{p['max']:g}={p['default']:g}" in row, (b["name"], p["name"])
    for n in (24, 16, 32, 4096, 512, 12, 7):
        assert str(n) in text
    assert "FIXED" in text and "Answer with only the JSON" in text and "Harm Trem" in text
    assert "(not said" in text
    assert "a warm slow phaser" in ai.prompt("a warm slow phaser")


def test_prompt_fits_in_one_chatbot_message():
    assert len(ai.prompt("x" * 400)) <= ai.MAX_PROMPT


def test_the_examples_in_the_prompt_are_real_recipes():
    lines = [ln for ln in ai.prompt().splitlines() if ln.startswith('{"format":1') and "<block>" not in ln and ln.endswith("}")]
    assert len(lines) == 3 and all(ai.load_pasted(ln).ok for ln in lines)


@pytest.mark.parametrize("wrap", [
    lambda j: j,
    lambda j: "```json\n" + j + "\n```",
    lambda j: "Sure! Here is your effect:\n\n```\n" + j + "\n```\n\nLet me know if you want changes {like this}.",
    lambda j: "Here you go {with braces} first.\n" + j + "\nand a trailing } brace",
])
def test_good_answers_load_and_are_laid_out(wrap):
    r = ai.load_pasted(wrap(json.dumps(phaser(), indent=1)))
    assert r.ok, r.errors
    assert [n["type"] for n in r.graph.nodes] == ["lfo", "allpass", "mix"]
    xs = [n["x"] for n in r.graph.nodes]
    assert xs == sorted(xs) and r.graph.pos["in"][0] < min(xs) < max(xs) < r.graph.pos["out"][0]
    assert r.graph.check()


def test_comments_and_trailing_commas_are_accepted():
    text = json.dumps(phaser(), indent=1).replace('"format": 1,', '"format": 1, // the format\n/* block comment */')
    text = text.replace('"depth": 1\n', '"depth": 1,\n').replace("}\n  ]", "},\n  ]")
    assert ai.load_pasted(text).ok


def test_knob_by_name_and_wrong_case_block_name_and_long_names():
    d = phaser()
    d["blocks"][0]["type"] = "LFO"
    d["name"] = "A very long effect name"
    d["controls"][0]["name"] = "LongKnobName"
    d["maps"][0]["control"] = "LongKnobName"
    r = ai.load_pasted(json.dumps(d))
    assert r.ok, r.errors
    assert len(r.graph.name) <= 12 and any("shortened" in n for n in r.notes)


def test_two_json_blocks_the_first_with_blocks_wins():
    other = {"hello": "world"}
    r = ai.load_pasted("```json\n" + json.dumps(other) + "\n```\nand\n```json\n" + json.dumps(phaser()) + "\n```")
    assert r.ok


def errors_of(mutate):
    d = copy.deepcopy(phaser())
    mutate(d)
    r = ai.load_pasted(json.dumps(d))
    assert not r.ok and r.errors
    return " ".join(r.errors), r


def test_errors_are_plain_and_name_the_fix():
    text, _ = errors_of(lambda d: d["blocks"][1].update({"type": "alpass"}))
    assert "unknown type 'alpass'" in text and "allpass" in text            # a suggestion and the list
    text, _ = errors_of(lambda d: d["blocks"][1]["params"].update({"frequncy": 5}))
    assert "no parameter 'frequncy'" in text and "freq" in text
    text, _ = errors_of(lambda d: d["maps"][0].update({"control": "Nope"}))
    assert "no knob named 'Nope'" in text and "Rate" in text
    text, _ = errors_of(lambda d: d["blocks"][2].update({"in": [0, 9]}))
    assert 'block 2 ("mix")' in text and "buffer 9" in text and "earlier block" in text
    text, _ = errors_of(lambda d: d["maps"].append({"control": "Rate", "block": 1, "param": "stages", "curve": "linear", "min": 2, "max": 8}))
    assert "stages" in text and "cannot drive" in text
    text, _ = errors_of(lambda d: d.update({"blocks": []}))
    assert "no \"blocks\"" in text
    text, r = errors_of(lambda d: d["blocks"].extend([{"type": "delay", "in": [0], "out": [0], "params": {"time": 1400}}] * 2))
    assert "of memory" in text and "delay" in text
    assert "Please fix" in r.errors_for_ai() and "1." in r.errors_for_ai()


def test_over_budget_lists_each_block_cost():
    d = copy.deepcopy(phaser())
    d["blocks"] = [{"type": "allpass", "in": [0], "out": [0], "params": {"stages": 12}}] * 24
    d["maps"] = []
    d["controls"] = []
    r = ai.load_pasted(json.dumps(d))
    assert not r.ok
    assert any("Block costs" in e and 'block 0 ("allpass")' in e for e in r.errors), r.errors


@pytest.mark.parametrize("junk", [
    "", "   \n", "hello there", "{", "}", "[]", "[1,2,3]", "null", "{}", '{"blocks": 5}', '{"blocks": []}', '{"blocks": [1, 2]}',
    '{"blocks": [{"type": "lfo", "params": 5}]}', '{"blocks": [{"type": "lfo", "in": 7}]}', '{"blocks": [{"type": null}]}',
    '{"blocks": [{"type": "delay", "params": {"time": NaN}}]}', '{"blocks": [{"type": "delay", "params": {"time": 1e999}}]}',
    '{"blocks": [{"type": "delay", "params": {"time": "fast"}}]}', "\x00\x01\x02\x03" * 100, bytes(range(256)).decode("latin-1"),
    "{" * 5000, '{"a":' * 3000 + "1" + "}" * 3000, "[" * 100000, "😀" * 1000, '{"name": "' + "x" * 10000 + '", "blocks": [{"type": "vca"}]}',
    '{"blocks": [{"type": "vca", "in": [0], "out": [0]}], "maps": [5]}', '{"blocks": [{"type": "vca", "in": [0], "out": [0]}], "controls": [3]}',
    '{"blocks": [{"type": "vca", "in": [0], "out": [0]}], "maps": [{"control": 0, "block": 99, "param": "gain"}]}',
    '{"blocks": [{"type": "vca", "in": [99999999999999999999], "out": [0]}]}', '{"blocks": [{"type": "vca", "in": [0.5], "out": [0]}]}',
    '{"format": 7, "blocks": [{"type": "vca"}]}', '{"blocks": [{"type": "vca", "in": [-1], "out": [0]}]}',
])
def test_junk_never_raises_and_always_says_what_is_wrong(junk):
    r = ai.load_pasted(junk)
    if r.ok:                                # a few odd but loadable ones (long names are shortened) are fine
        assert r.graph.check()
    else:
        assert r.errors and all(isinstance(e, str) and e for e in r.errors)
        assert ai.errors_for_ai(r.errors).startswith("The effect recipe")


def test_huge_input_is_refused_quickly():
    r = ai.load_pasted("x" * 10_000_000)
    assert not r.ok and "far too long" in r.errors[0]
    assert not ai.load_pasted(None).ok and not ai.load_pasted(b"{}").ok


def test_a_loop_or_self_reading_block_is_refused():
    d = phaser()
    d["blocks"][1]["in"] = [5, None]               # reads a buffer nothing has written
    d["blocks"][1]["out"] = [5]
    text, _ = errors_of(lambda x: x["blocks"][1].update({"in": [5, 1], "out": [5]}))
    assert "buffer 5" in text


def test_prompt_teaches_the_tank_and_ducking():
    from gp100mods.fxbuilder import ai
    text = ai.prompt("a ducking reverb")
    assert "tank" in text and "Ducking Verb" in text and "spread" in text and "lowcut" in text
    assert '"points"' in text and "bend" in text and "Note Swell" in text and "freeze" in text and "stutter" in text


def test_a_switch_from_a_chatbot_loads_and_odd_names_are_told():
    doc = {"format": 2, "name": "Sw", "controls": [{"name": "Voice", "options": ["Clean", "Very long name", "Clean"], "default": 1}],
           "blocks": [{"type": "shaper", "in": [0], "out": [0]}],
           "maps": [{"control": "Voice", "block": 0, "param": "drive", "curve": "steps", "values": [2, 18, 34]}]}
    res = ai.load_pasted(json.dumps(doc))
    assert res.ok, res.errors
    assert res.graph.controls[0]["options"] == ["Clean", "Very lo", "Clean2"] and len(res.notes) == 2
    assert '"curve":"steps"' in ai.prompt()
