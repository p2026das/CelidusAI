import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import celidusai_learn  # noqa: E402
import celidusai_server  # noqa: E402
from memory import Memory  # noqa: E402


def _mem():
    d = tempfile.mkdtemp()
    return Memory(os.path.join(d, "mem.db")), d


def _flange_steps():
    return [
        {"name": "new_body", "arguments": {"name": "FlangeBody"}, "resolved": {"name": "FlangeBody"}},
        {"name": "sketch_rectangle", "arguments": {"body": "FlangeBody", "length": "${length}", "width": "${width}"},
         "resolved": {"body": "FlangeBody", "length": 60, "width": 60}},
        {"name": "add_pad", "arguments": {"body": "FlangeBody", "sketch": "Sketch", "length": "${height}"},
         "resolved": {"body": "FlangeBody", "sketch": "Sketch", "length": 10}},
        {"name": "sketch_circle", "arguments": {"body": "FlangeBody", "radius": "${bore_radius}", "cx": 0, "cy": 0},
         "resolved": {"body": "FlangeBody", "radius": 18, "cx": 0, "cy": 0}},
        {"name": "add_pocket", "arguments": {"body": "FlangeBody", "sketch": "Sketch001", "length": 10, "through": True},
         "resolved": {"body": "FlangeBody", "sketch": "Sketch001", "length": 10, "through": True}},
        {"name": "sketch_circle", "arguments": {"body": "FlangeBody", "radius": "${bolt_radius}", "cx": 20, "cy": 0},
         "resolved": {"body": "FlangeBody", "radius": 4, "cx": 20, "cy": 0}},
        {"name": "add_pocket", "arguments": {"body": "FlangeBody", "sketch": "Sketch002", "length": 10, "through": True},
         "resolved": {"body": "FlangeBody", "sketch": "Sketch002", "length": 10, "through": True}},
        {"name": "add_polar_pattern", "arguments": {"body": "FlangeBody", "feature": "Pocket001", "angle": 360, "occurrences": 4, "axis": "Z"},
         "resolved": {"body": "FlangeBody", "feature": "Pocket001", "angle": 360, "occurrences": 4, "axis": "Z"}},
    ]


def _seq_of(steps):
    return [s["name"] for s in steps]


def test_find_recurring_windows_detects_shared_idiom():
    seq = _seq_of(_flange_steps())
    windows = celidusai_learn.find_recurring_windows([(1, seq), (2, seq)])
    longest = max(windows, key=lambda c: len(c[0]))
    assert set(longest[1]) == {1, 2}
    assert tuple(seq) in [w for w, _ in windows]


def test_find_recurring_windows_needs_support():
    seq = _seq_of(_flange_steps())
    assert celidusai_learn.find_recurring_windows([(1, seq)]) == []
    assert celidusai_learn.find_recurring_windows(
        [(1, seq), (2, seq)], min_support=3) == []


def test_synthesize_composite_parameterizes_dimensions():
    steps = _flange_steps()
    window = tuple(_seq_of(steps))
    defn = celidusai_learn.synthesize_composite(
        "build_flange", window, steps, keywords=["flange", "bolt", "holes"])
    assert defn["name"] == "build_flange"
    assert len(defn["recipe"]) == len(steps)
    assert defn["params"]["length"] == 60
    assert defn["params"]["height"] == 10
    # numeric dimensions became $params
    assert defn["recipe"][1]["arguments"]["length"] == "$length"
    # object-name strings stayed literal
    assert defn["recipe"][1]["arguments"]["body"] == "FlangeBody"
    schema = defn["schema"]["function"]
    assert schema["name"] == "build_flange"
    assert schema["parameters"]["properties"]["length"]["type"] == ["number", "integer"]
    assert schema["parameters"]["required"] == []


def test_expand_composite_substitutes_params():
    steps = _flange_steps()
    defn = celidusai_learn.synthesize_composite(
        "build_flange", tuple(_seq_of(steps)), steps)
    expanded = celidusai_learn.expand_composite(defn, {"length": 90, "height": 20})
    assert expanded[0]["name"] == "new_body"
    assert expanded[1]["arguments"]["length"] == 90
    assert expanded[2]["arguments"]["length"] == 20
    # omitted params fall back to defaults
    assert expanded[3]["arguments"]["radius"] == 18


def test_slugify():
    assert celidusai_learn.slugify(
        ("new_body", "sketch_rectangle", "add_pad")) == "build_body_rectangle_pad"
    assert celidusai_learn.slugify(("add_fillet_feature",)) == "build_fillet_feature"


def test_keywords_from_text():
    kw = celidusai_learn.keywords_from_text(
        "Building a flange plate with four bolt holes around it.")
    assert "flange" in kw and "bolt" in kw


def test_memory_persists_learned_tools():
    m, _ = _mem()
    steps = _flange_steps()
    defn = celidusai_learn.synthesize_composite(
        "build_flange", tuple(_seq_of(steps)), steps)
    m.upsert_learned_tool(defn)
    loaded = m.list_learned_tools()
    assert len(loaded) == 1
    assert loaded[0]["name"] == "build_flange"
    assert loaded[0]["params"]["width"] == 60
    m.close()


def test_tool_name_dedup_refreshes_same_signature():
    steps = _flange_steps()
    w = tuple(_seq_of(steps))
    m, _ = _mem()
    m.record_build_seq(list(w), prompt="flange", recipe=steps)
    m.record_build_seq(list(w), prompt="flange", recipe=steps)
    stored = [(r["id"], r["seq"]) for r in m.all_build_seqs()]
    windows = celidusai_learn.find_recurring_windows(stored)
    assert windows, "expected a recurring window"
    server = _ServerLike(m)
    window, ids = windows[0]
    src_id = max(ids)
    name = server._tool_name_for(window, server._steps_for_seq(src_id))
    defn = celidusai_learn.synthesize_composite(
        name, window, server._steps_for_seq(src_id))
    server.learned_tools[name] = defn
    server.memory.upsert_learned_tool(defn)
    # A second, near-identical build with a differently-named param should
    # refresh the SAME tool, not mint "_2".
    alt = _flange_steps()
    alt[3]["arguments"]["cy"] = 0
    alt[3]["resolved"]["cy"] = 0
    name2 = server._tool_name_for(window, alt)
    assert name2 == name
    m.close()


def test_tool_name_duplicates_distinct_signature():
    m, _ = _mem()
    server = _ServerLike(m)
    w = ("new_body", "sketch_rectangle", "add_pad")
    steps = [{"name": "new_body", "arguments": {"name": "B"}},
             {"name": "sketch_rectangle", "arguments": {"length": 10}},
             {"name": "add_pad", "arguments": {"length": 5}}]
    base = server._tool_name_for(w, steps)
    server.learned_tools[base] = {"name": base, "recipe": steps}
    # A different recipe with the same window slug must get "_2".
    other = [{"name": "new_body", "arguments": {"name": "B"}},
             {"name": "sketch_rectangle", "arguments": {"length": 20}},
             {"name": "add_pad", "arguments": {"length": 9, "midplane": True}}]
    name2 = server._tool_name_for(w, other)
    assert name2 == base + "_2"
    m.close()


class _ServerLike(object):
    def __init__(self, memory):
        self.learned_tools = {}
        self.memory = memory

    def _steps_for_seq(self, src_id):
        return self.memory.all_build_seqs()[src_id - 1]["recipe"] or []

    def _prompt_for_seq(self, src_id):
        return self.memory.all_build_seqs()[src_id - 1].get("prompt") or ""

    _tool_name_for = celidusai_server.CelidusAIServer._tool_name_for