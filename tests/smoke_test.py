# -*- coding: utf-8 -*-
"""
Smoke tests for the non-GUI parts of celidusai_core.

Run from the project root:  python tests/smoke_test.py
(Fake objects stand in for FreeCAD's document/object API, so this works
without FreeCAD installed.)
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import celidusai_core as core  # noqa: E402


# --- extract_code ---------------------------------------------------------

assert core.extract_code('hello\n```python\nx = 1\n```\nworld') == "x = 1", "fenced python"
assert core.extract_code("```py\nprint(1)\n```") == "print(1)", "py fence"
assert core.extract_code("no code here") is None, "no fence -> None"
assert core.extract_code("a\n```python\nfoo()\n```\n```python\nbar()\n```") == "foo()\n\nbar()", "multiple blocks"

# --- resolve_api_key: environment variable --------------------------------

os.environ["OPENAI_API_KEY"] = "sk-test"
assert core.resolve_api_key(["OPENAI_API_KEY"], "openai_api_key", "OpenAI") == "sk-test"

# --- resolve_api_key: ~/.celidusai.json -------------------------------------

old_home = os.environ.get("HOME")
old_userprofile = os.environ.get("USERPROFILE")
with tempfile.TemporaryDirectory() as tmp:
    # Windows expands "~" via USERPROFILE, POSIX via HOME - set both.
    os.environ["HOME"] = tmp
    os.environ["USERPROFILE"] = tmp
    os.environ.pop("ANTHROPIC_API_KEY", None)
    os.environ.pop("CLAUDE_API_KEY", None)
    with open(os.path.join(tmp, ".celidusai.json"), "w") as fh:
        json.dump({"anthropic_api_key": "sk-ant-test"}, fh)
    got = core.resolve_api_key(
        ["ANTHROPIC_API_KEY", "CLAUDE_API_KEY"], "anthropic_api_key", "Anthropic"
    )
    assert got == "sk-ant-test", "config file fallback"
if old_home is None:
    os.environ.pop("HOME", None)
else:
    os.environ["HOME"] = old_home
if old_userprofile is None:
    os.environ.pop("USERPROFILE", None)
else:
    os.environ["USERPROFILE"] = old_userprofile

# --- resolve_api_key: missing key -----------------------------------------

os.environ.pop("MISTRAL_API_KEY", None)
try:
    core.resolve_api_key(["MISTRAL_API_KEY"], "mistral_api_key", "Mistral AI")
    raise AssertionError("expected RuntimeError for missing key")
except RuntimeError as exc:
    assert "No API key found" in str(exc)

# --- describe_document / build_system_message ------------------------------

class FakeVector:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class FakePlacement:
    def __init__(self):
        self.Base = FakeVector(1.0, 2.0, 3.0)


class FakeObjectWithProps:
    Name = "Sphere"
    TypeId = "Part::Sphere"
    Placement = FakePlacement()
    Radius = 10


class FakeObject:
    Name = "Box"
    TypeId = "Part::Box"

    def __getattr__(self, name):
        raise AttributeError(name)


class FakeDoc:
    Objects = [FakeObjectWithProps(), FakeObject()]


desc = core.describe_document(FakeDoc())
assert "Sphere" in desc and "position=(1.000, 2.000, 3.000)" in desc, "rich object"
assert "Radius=10" in desc, "primitive property"
assert "Box" in desc, "bare object tolerated"

assert "No document is open" in core.describe_document(None)
sysmsg = core.build_system_message(FakeDoc())
assert "CURRENT DOCUMENT STATE" in sysmsg and "Sphere" in sysmsg, "system prompt"

# --- exec environment ------------------------------------------------------

env = core.build_exec_env()
assert env["App"] is core.App and env["Part"] is core.Part, "exec env aliases"

# --- CLEAR_PATTERN (local 'clear' command) ---------------------------------

assert core.CLEAR_PATTERN.match("clear everything")
assert core.CLEAR_PATTERN.match("Delete all objects")
assert core.CLEAR_PATTERN.match("wipe the document")
assert not core.CLEAR_PATTERN.match("make a clear plastic part")
assert not core.CLEAR_PATTERN.match("clear the area around the plate")

# --- check_solid_shapes ----------------------------------------------------

class FakeSolid:
    def __init__(self, n_solids=1):
        self._n = n_solids

    def isSolid(self):
        return True

    @property
    def Solids(self):
        return [None] * self._n


class FakeOpenShell:
    def isSolid(self):
        return False


class FakeSolidObj:
    Name = "Sphere"
    Shape = FakeSolid()


class FakeOpenObj:
    Name = "OpenShell"
    Shape = FakeOpenShell()


class FakeMultiObj:
    Name = "MultiSolid"
    Shape = FakeSolid(2)


class FakeNoShapeObj:
    Name = "Group"

    def __getattr__(self, name):
        raise AttributeError(name)


class FakeDocWithObjects:
    Objects = [FakeSolidObj(), FakeOpenObj(), FakeMultiObj(), FakeNoShapeObj()]


assert core.check_solid_shapes(None) == []
assert core.check_solid_shapes(FakeDocWithObjects()) == [
    "OpenShell (not a solid)",
    "MultiSolid (2 disjoint solids)",
], "open shells AND multi-solid shapes are flagged"

# --- OpenRouter request builder --------------------------------------------

req = core.build_openrouter_request("openai/gpt-4o-mini", "sys", [{"role": "user", "content": "hi"}])
assert req["model"] == "openai/gpt-4o-mini", "model passthrough"
assert req["messages"][0] == {"role": "system", "content": "sys"}, "system first"
assert req["messages"][1] == {"role": "user", "content": "hi"}, "history after system"
assert req["max_tokens"] > 0, "token cap set"

comp = core.OpenRouterCompleter(model="test/model")
assert comp.provider == "OpenRouter" and comp.model == "test/model", "completer config"
assert core.OpenRouterCompleter.default_model, "sane default model"

# --- tool schemas / provider tool-calling -----------------------------------

import celidusai_tools as tools  # noqa: E402
import celidusai_server as server  # noqa: E402

schemas = tools.tool_schemas()
names = tools.tool_names()
assert len(schemas) == len(names) and names, "tool registry populated"
by_name = {s["function"]["name"]: s for s in schemas}
for required in ("create_box", "create_cylinder", "create_sphere", "add_pad",
                 "add_hole", "fuse", "cut", "place", "set_color"):
    assert required in by_name, "missing tool %s" % required
    fn = by_name[required]["function"]
    assert fn["parameters"]["required"], "%s must list required params" % required

# common schema shape matches the provider-agnostic format
assert schemas[0]["type"] == "function", "schema type wrapper"

# Sketcher + PartDesign feature tools are registered and well-formed
assert len(names) >= 76, "expected >= 76 tools, got %d" % len(names)
for feature_tool in ("sketch_point", "sketch_line", "sketch_polyline",
                     "sketch_arc", "sketch_ellipse", "sketch_hyperbola",
                     "sketch_parabola", "sketch_bspline", "sketch_slot",
                     "sketch_fillet", "sketch_chamfer", "sketch_construction",
                     "add_sketch_constraint",
                     "add_box", "add_cylinder", "add_sphere", "add_cone",
                     "add_ellipsoid", "add_prism", "add_wedge", "add_torus",
                     "add_helix", "add_groove",
                     "add_sub_box", "add_sub_cylinder", "add_sub_sphere",
                     "add_sub_cone", "add_sub_prism", "add_sub_torus",
                     "add_sub_helix", "add_sub_pipe", "add_sub_loft",
                     "add_hole_feature", "add_fillet_feature",
                     "add_chamfer_feature", "add_draft", "add_thickness",
                     "add_linear_pattern", "add_polar_pattern", "add_mirror",
                     "add_multitransform", "add_pd_boolean", "add_clone"):
    assert feature_tool in by_name, "missing tool %s" % feature_tool
box_schema = by_name["add_box"]["function"]["parameters"]
for req in ("length", "width", "height"):
    assert req in box_schema["required"], "add_box must require %s" % req
linpat = by_name["add_linear_pattern"]["function"]["parameters"]
assert "body" in linpat["required"] and "feature" in linpat["required"], \
    "add_linear_pattern must require body and feature: %r" % linpat["required"]
assert by_name["sketch_bspline"]["function"]["parameters"]["required"] == ["body", "control_points"], \
    "sketch_bspline schema"

# Anthropic schema conversion
ant = core._anthropic_tools(schemas)
assert ant[0]["name"] == by_name[names[0]]["function"]["name"], "anthropic name"
assert "input_schema" in ant[0], "anthropic input_schema"

# tool result message shape for each provider
for comp_cls in (core.OpenAICompleter, core.AnthropicCompleter,
                 core.MistralCompleter, core.OpenRouterCompleter):
    c = comp_cls(model="x/model")
    msg = c.tool_result_message("id1", "result text")
    if comp_cls is core.AnthropicCompleter:
        assert msg["role"] == "user" and msg["content"][0]["type"] == "tool_result", "anthropic tool_result"
    else:
        assert msg["role"] == "tool" and msg["tool_call_id"] == "id1", "openai-style tool message"

# unknown tool -> error string (never raises)
class _FakeDoc:
    Objects = []
assert tools.dispatch(_FakeDoc(), "nope", {}).startswith("error:"), "unknown tool errors"

# mock completer: greeting -> no calls, sphere -> create_sphere
mock = server.MockCompleter()
r = mock.complete_with_tools("sys", [{"role": "user", "content": "hi"}], schemas)
assert r["tool_calls"] == [], "greeting has no tool calls"
r = mock.complete_with_tools("sys", [{"role": "user", "content": "sphere"}], schemas)
assert r["tool_calls"][0]["name"] == "create_sphere", "sphere plan"

# mock retry: first plan is deliberately bad, fix follows the error
import threading as _t


class _S:
    def __init__(self):
        self.state_lock = _t.RLock()
        self.jobs = {}
        self.learned_tools = {}
        self._learn_lock = _t.RLock()

    def all_tool_schemas(self):
        return server.tool_schemas()

    def expand_learned(self, calls):
        return calls

    def learn_from_job(self, job):
        return


r = mock.complete_with_tools("sys", [{"role": "user", "content": "retry demo"}], schemas)
assert r["tool_calls"][0]["arguments"]["length"] == -100, "retry demo arms a bad call"
fix = mock.complete_with_tools("sys", [
    {"role": "user", "content": "retry demo"},
    {"role": "tool", "tool_call_id": "1", "content": "error: length must be >= 0"},
], schemas)
assert fix["tool_calls"][0]["name"] == "new_body", "mock fixes after error"

# every job's first batch starts with reset_doc so plans never collide on
# object names across builds in one session
job0 = server.Job("t1", "sphere", mock)
assert not job0._reset_sent, "reset flag starts off"
orig_wait = server._wait_for_results
server._wait_for_results = lambda job, server, timeout=0: ["ok", "ok"]
try:
    server.run_agent(job0, _S())
finally:
    server._wait_for_results = orig_wait
assert job0._reset_sent, "reset_doc prepended after first batch"
assert job0.history and job0.history[0]["name"] == "reset_doc", "reset_doc is first step"

# mock intent routing: flange beats the generic "hole in a plate" plan
flange = mock.complete_with_tools(
    "sys", [{"role": "user", "content": "Create a flange with 6 bolt holes"}], schemas)
assert flange["tool_calls"][0]["arguments"]["name"] == "FlangeBody", "flange routes first"
assert flange["tool_calls"][-1]["name"] == "add_polar_pattern", "flange ends with polar pattern"
assert flange["tool_calls"][-1]["arguments"]["occurrences"] == "${num_holes}", "flange hole count placeholder"
assert flange["tool_calls"][-1]["arguments"]["angle"] == 360, "flange full circle"
assert flange["params"]["num_holes"] == 6, "flange default hole count"

# mock intent routing: gearbox housing -> full PartDesign housing plan
gearbox = mock.complete_with_tools(
    "sys", [{"role": "user", "content": "Create a gearbox housing"}], schemas)
assert gearbox["tool_calls"][0]["arguments"]["name"] == "Housing", "gearbox routes first"
assert any(c["name"] == "add_fillet_feature" for c in gearbox["tool_calls"]), \
    "gearbox ends with fillet"
assert gearbox["params"]["num_bolts"] == 4, "gearbox default bolt count"

# mock intent routing: engine block -> fused box + cylinders
engine = mock.complete_with_tools(
    "sys", [{"role": "user", "content": "Create an engine block"}], schemas)
assert engine["tool_calls"][0]["name"] == "create_box", "engine block routes first"
assert engine["tool_calls"][-1]["name"] == "fuse_many", "engine block ends with fuse"
assert engine["params"]["stock_length"] == 100, "engine block stock length"

slotted = mock.complete_with_tools(
    "sys", [{"role": "user", "content": "Create a slotted plate"}], schemas)
assert slotted["tool_calls"][0]["arguments"]["name"] == "PlateBody", "slotted routes first"
assert any(c["name"] == "add_pocket" for c in slotted["tool_calls"]), "slotted ends with pocket"
assert any(c["name"] == "sketch_slot" for c in slotted["tool_calls"]), "slotted uses slot tool"

# full agent loop for the greeting path (no tool calls)
job = server.Job("t1", "hello", mock)
server.run_agent(job, _S())
assert job.status == "done" and job.summary, "greeting agent completes"
assert not any(s["kind"] == "call" for s in job.steps), "no tool calls for greeting"

# named params: ${name} placeholders resolve against the plan's params
assert server._resolve_args({"r": "${radius}", "n": 3, "l": [1, "${radius}"]},
                            {"radius": 10}) == {"r": 10, "n": 3, "l": [1, 10]}, \
    "param placeholder resolution"

# box plan carries params and placeholders
box = mock.complete_with_tools("sys", [{"role": "user", "content": "plate"}], schemas)
assert box["params"] == {"length": 100, "width": 50, "height": 15}, "box plan params"
assert box["tool_calls"][1]["arguments"]["length"] == "${length}", "box placeholder"

# rebuild_job: replays history with reset_doc + re-resolved params + edits
fake_server = server.CelidusAIServer(mock, launch_freecad=False)
base = server.Job("base", "plate", mock)
base.history = [
    {"name": "new_body", "arguments": {"name": "PlateBody"}, "result": "created Body PlateBody"},
    {"name": "sketch_rectangle",
     "arguments": {"body": "PlateBody", "length": "${length}", "width": "${width}"},
     "result": "added sketch Sketch"},
    {"name": "add_pad",
     "arguments": {"body": "PlateBody", "sketch": "Sketch", "length": "${height}"},
     "result": "padded Sketch to Pad"},
]
base.params = {"length": 100, "width": 50, "height": 15}
fake_server.jobs["base"] = base
rb, err = fake_server.rebuild_job("base", {"length": 200}, {"1": {"width": 80}})
assert err is None, "rebuild accepted"
assert rb is not None and rb.history == [], "rebuild job empty history (pre-run)"
plan = rb.completer.plan
assert plan[0]["name"] == "reset_doc", "rebuild starts with reset_doc"
assert plan[1]["arguments"] == {"name": "PlateBody"}, "step 0 unchanged"
assert plan[2]["arguments"]["length"] == 200, "param edit re-resolved"
assert plan[2]["arguments"]["width"] == 80, "step edit applied"
assert plan[3]["arguments"]["length"] == 15, "unrelated param untouched"

print("All smoke tests passed.")
