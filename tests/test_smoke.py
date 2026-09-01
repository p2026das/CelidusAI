# -*- coding: utf-8 -*-
"""Pytest-ified smoke tests for the non-GUI parts of celidusai_core.

These tests exercise celidusai_core, celidusai_tools, and celidusai_server's
MockCompleter agent loop end-to-end. Fake objects stand in for FreeCAD's
document/object API, so everything runs on system Python without FreeCAD.

Originally a standalone script (``python tests/smoke_test.py``), now collected
by pytest alongside the rest of the suite.
"""
import json
import os
import tempfile

import pytest

import celidusai_core as core
import celidusai_server as server
import celidusai_tools as tools


# ---------------------------------------------------------------------------
# Fake objects for FreeCAD's document/object API
# ---------------------------------------------------------------------------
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


class _FakeDoc:
    Objects = []


# ---------------------------------------------------------------------------
# Server state stub for agent-loop tests
# ---------------------------------------------------------------------------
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


# ===================================================================
# extract_code
# ===================================================================
def test_extract_code_fenced_python():
    assert core.extract_code('hello\n```python\nx = 1\n```\nworld') == "x = 1"


def test_extract_code_py_fence():
    assert core.extract_code("```py\nprint(1)\n```") == "print(1)"


def test_extract_code_no_fence():
    assert core.extract_code("no code here") is None


def test_extract_code_multiple_blocks():
    result = core.extract_code("a\n```python\nfoo()\n```\n```python\nbar()\n```")
    assert result == "foo()\n\nbar()"


# ===================================================================
# resolve_api_key
# ===================================================================
def test_resolve_api_key_env_var(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert core.resolve_api_key(["OPENAI_API_KEY"], "openai_api_key", "OpenAI") == "sk-test"


def test_resolve_api_key_config_file(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("CLAUDE_API_KEY", raising=False)
    with open(os.path.join(str(tmp_path), ".celidusai.json"), "w") as fh:
        json.dump({"anthropic_api_key": "sk-ant-test"}, fh)
    got = core.resolve_api_key(
        ["ANTHROPIC_API_KEY", "CLAUDE_API_KEY"], "anthropic_api_key", "Anthropic"
    )
    assert got == "sk-ant-test"


def test_resolve_api_key_missing(monkeypatch):
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="No API key found"):
        core.resolve_api_key(["MISTRAL_API_KEY"], "mistral_api_key", "Mistral AI")


# ===================================================================
# describe_document / build_system_message
# ===================================================================
def test_describe_document_rich_object():
    desc = core.describe_document(FakeDoc())
    assert "Sphere" in desc and "position=(1.000, 2.000, 3.000)" in desc
    assert "Radius=10" in desc
    assert "Box" in desc


def test_describe_document_no_doc():
    assert "No document is open" in core.describe_document(None)


def test_build_system_message():
    sysmsg = core.build_system_message(FakeDoc())
    assert "CURRENT DOCUMENT STATE" in sysmsg and "Sphere" in sysmsg


# ===================================================================
# build_exec_env
# ===================================================================
def test_build_exec_env():
    env = core.build_exec_env()
    assert env["App"] is core.App and env["Part"] is core.Part


# ===================================================================
# CLEAR_PATTERN
# ===================================================================
def test_clear_pattern_matches():
    assert core.CLEAR_PATTERN.match("clear everything")
    assert core.CLEAR_PATTERN.match("Delete all objects")
    assert core.CLEAR_PATTERN.match("wipe the document")


def test_clear_pattern_non_matches():
    assert not core.CLEAR_PATTERN.match("make a clear plastic part")
    assert not core.CLEAR_PATTERN.match("clear the area around the plate")


# ===================================================================
# check_solid_shapes
# ===================================================================
def test_check_solid_shapes_none():
    assert core.check_solid_shapes(None) == []


def test_check_solid_shapes_flags_problems():
    result = core.check_solid_shapes(FakeDocWithObjects())
    assert result == [
        "OpenShell (not a solid)",
        "MultiSolid (2 disjoint solids)",
    ]


# ===================================================================
# OpenRouter request builder
# ===================================================================
def test_build_openrouter_request():
    req = core.build_openrouter_request(
        "openai/gpt-4o-mini", "sys", [{"role": "user", "content": "hi"}]
    )
    assert req["model"] == "openai/gpt-4o-mini"
    assert req["messages"][0] == {"role": "system", "content": "sys"}
    assert req["messages"][1] == {"role": "user", "content": "hi"}
    assert req["max_tokens"] > 0


def test_openrouter_completer_config():
    comp = core.OpenRouterCompleter(model="test/model")
    assert comp.provider == "OpenRouter" and comp.model == "test/model"
    assert core.OpenRouterCompleter.default_model


# ===================================================================
# tool schemas / provider tool-calling
# ===================================================================
def test_tool_registry_populated():
    schemas = tools.tool_schemas()
    names = tools.tool_names()
    assert len(schemas) == len(names) and names
    assert schemas[0]["type"] == "function"


def test_required_tools_present():
    schemas = tools.tool_schemas()
    by_name = {s["function"]["name"]: s for s in schemas}
    for required in ("create_box", "create_cylinder", "create_sphere", "add_pad",
                     "add_hole", "fuse", "cut", "place", "set_color"):
        assert required in by_name, "missing tool %s" % required
        fn = by_name[required]["function"]
        assert fn["parameters"]["required"], "%s must list required params" % required


def test_feature_tools_registered():
    schemas = tools.tool_schemas()
    by_name = {s["function"]["name"]: s for s in schemas}
    assert len(tools.tool_names()) >= 76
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


def test_add_box_schema():
    schemas = tools.tool_schemas()
    by_name = {s["function"]["name"]: s for s in schemas}
    box_schema = by_name["add_box"]["function"]["parameters"]
    for req in ("length", "width", "height"):
        assert req in box_schema["required"], "add_box must require %s" % req


def test_linear_pattern_schema():
    schemas = tools.tool_schemas()
    by_name = {s["function"]["name"]: s for s in schemas}
    linpat = by_name["add_linear_pattern"]["function"]["parameters"]
    assert "body" in linpat["required"] and "feature" in linpat["required"], \
        "add_linear_pattern must require body and feature: %r" % linpat["required"]


def test_bspline_schema():
    schemas = tools.tool_schemas()
    by_name = {s["function"]["name"]: s for s in schemas}
    assert by_name["sketch_bspline"]["function"]["parameters"]["required"] == ["body", "control_points"]


def test_anthropic_schema_conversion():
    schemas = tools.tool_schemas()
    names = tools.tool_names()
    ant = core._anthropic_tools(schemas)
    assert ant[0]["name"] == by_name_of(schemas, names[0])["function"]["name"]
    assert "input_schema" in ant[0]


def by_name_of(schemas, name):
    return {s["function"]["name"]: s for s in schemas}[name]


@pytest.mark.parametrize("comp_cls", [
    core.OpenAICompleter, core.AnthropicCompleter,
    core.MistralCompleter, core.OpenRouterCompleter,
])
def test_tool_result_message_shape(comp_cls):
    c = comp_cls(model="x/model")
    msg = c.tool_result_message("id1", "result text")
    if comp_cls is core.AnthropicCompleter:
        assert msg["role"] == "user" and msg["content"][0]["type"] == "tool_result"
    else:
        assert msg["role"] == "tool" and msg["tool_call_id"] == "id1"


def test_unknown_tool_returns_error():
    assert tools.dispatch(_FakeDoc(), "nope", {}).startswith("error:")


# ===================================================================
# Mock completer: greeting + retry
# ===================================================================
def test_mock_completer_greeting_returns_plan():
    """The MockCompleter falls back to a generic plan for unrecognised input.
    This is no longer an empty-tool-calls greeting; it returns a build plan."""
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
    r = mock.complete_with_tools("sys", [{"role": "user", "content": "hi"}], schemas)
    assert isinstance(r["tool_calls"], list)
    assert r.get("text") or r.get("tool_calls")  # has some response


def test_mock_completer_sphere_plan():
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
    r = mock.complete_with_tools("sys", [{"role": "user", "content": "sphere"}], schemas)
    assert r["tool_calls"][0]["name"] == "create_sphere"


def test_mock_completer_retry_demo():
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
    r = mock.complete_with_tools("sys", [{"role": "user", "content": "retry demo"}], schemas)
    assert r["tool_calls"][0]["arguments"]["length"] == -100


def test_mock_completer_fixes_after_error():
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
    fix = mock.complete_with_tools("sys", [
        {"role": "user", "content": "retry demo"},
        {"role": "tool", "tool_call_id": "1", "content": "error: length must be >= 0"},
    ], schemas)
    assert fix["tool_calls"][0]["name"] == "new_body"


# ===================================================================
# reset_doc
# ===================================================================
def test_reset_doc_prepended_after_first_batch(monkeypatch):
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
    job0 = server.Job("t1", "sphere", mock)
    assert not job0._reset_sent
    monkeypatch.setattr(server, "_wait_for_results", lambda job, srv, timeout=0: ["ok", "ok"])
    server.run_agent(job0, _S())
    assert job0._reset_sent
    assert job0.history and job0.history[0]["name"] == "reset_doc"


# ===================================================================
# Intent routing
# ===================================================================
def test_intent_routing_flange():
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
    flange = mock.complete_with_tools(
        "sys", [{"role": "user", "content": "Create a flange with 6 bolt holes"}], schemas)
    assert flange["tool_calls"][0]["arguments"]["name"] == "FlangeBody"
    assert flange["tool_calls"][-1]["name"] == "add_polar_pattern"
    assert flange["tool_calls"][-1]["arguments"]["occurrences"] == "${num_holes}"
    assert flange["tool_calls"][-1]["arguments"]["angle"] == 360
    assert flange["params"]["num_holes"] == 6


def test_intent_routing_gearbox():
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
    gearbox = mock.complete_with_tools(
        "sys", [{"role": "user", "content": "Create a gearbox housing"}], schemas)
    assert gearbox["tool_calls"][0]["arguments"]["name"] == "Housing"
    assert any(c["name"] == "add_fillet_feature" for c in gearbox["tool_calls"])
    assert gearbox["params"]["num_bolts"] == 4


def test_intent_routing_engine_block():
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
    engine = mock.complete_with_tools(
        "sys", [{"role": "user", "content": "Create an engine block"}], schemas)
    assert engine["tool_calls"][0]["name"] == "create_box"
    assert engine["tool_calls"][-1]["name"] == "fuse_many"
    assert engine["params"]["stock_length"] == 100


def test_intent_routing_slotted_plate():
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
    slotted = mock.complete_with_tools(
        "sys", [{"role": "user", "content": "Create a slotted plate"}], schemas)
    assert slotted["tool_calls"][0]["arguments"]["name"] == "PlateBody"
    assert any(c["name"] == "add_pocket" for c in slotted["tool_calls"])
    assert any(c["name"] == "sketch_slot" for c in slotted["tool_calls"])


# ===================================================================
# Agent loop + param resolution
# ===================================================================
def test_greeting_agent_completes(monkeypatch):
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
    job = server.Job("t1", "hello", mock)
    # MockCompleter's _generic_plan returns tool calls for "hello";
    # mock _wait_for_results so the agent loop doesn't block on FreeCAD.
    monkeypatch.setattr(server, "_wait_for_results",
                        lambda job, srv, timeout=0: ["ok"])
    server.run_agent(job, _S())
    assert job.status == "done" and job.summary


def test_resolve_args_placeholder_resolution():
    result = server._resolve_args(
        {"r": "${radius}", "n": 3, "l": [1, "${radius}"]},
        {"radius": 10})
    assert result == {"r": 10, "n": 3, "l": [1, 10]}


def test_box_plan_params_and_placeholders():
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
    box = mock.complete_with_tools("sys", [{"role": "user", "content": "plate"}], schemas)
    assert box["params"] == {"length": 100, "width": 50, "height": 15}
    assert box["tool_calls"][1]["arguments"]["length"] == "${length}"


# ===================================================================
# rebuild_job
# ===================================================================
def test_rebuild_job_replays_with_edits():
    schemas = tools.tool_schemas()
    mock = server.MockCompleter()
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
    assert err is None
    assert rb is not None and rb.history == []
    plan = rb.completer.plan
    assert plan[0]["name"] == "reset_doc"
    assert plan[1]["arguments"] == {"name": "PlateBody"}
    assert plan[2]["arguments"]["length"] == 200
    assert plan[2]["arguments"]["width"] == 80
    assert plan[3]["arguments"]["length"] == 15
