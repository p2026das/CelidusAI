import os
import tempfile

from celidusai_server import CelidusAIServer
from memory import Memory


class _MockCompleter(object):
    provider = "Mock"
    def complete_with_tools(self, system, messages, tools):
        return {"text": "plan", "tool_calls": [
            {"name": "create_box", "arguments": {"length": 10, "width": 10,
                                                  "height": 10}}]}
    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}


def _server():
    s = CelidusAIServer(_MockCompleter(), launch_freecad=False)
    s.memory_path = os.path.join(tempfile.mkdtemp(), "mem.db")
    s.memory = Memory(s.memory_path)
    return s


def _job_with_critique():
    s = _server()
    job = s.new_job("a box")
    s.driver_results(job.id, ["created Box"],
                     {"volume_mm3": 100.0, "surface_area_mm2": 200.0,
                      "bbox": [10, 10, 10], "min_wall_thickness_mm": 8.0,
                      "holes": [{"diameter": 9.3, "position": [0, 0, 0],
                                 "through": True}],
                      "min_radius_mm": 3.0, "draft_issues": 0,
                      "material_cost": 0.0})
    job.history = [
        {"name": "new_body", "arguments": {"name": "B"}, "result": "ok"},
        {"name": "sketch_rectangle", "arguments": {"body": "B", "length": 40,
                                                   "width": 30}, "result": "ok"},
        {"name": "add_pad", "arguments": {"body": "B", "sketch": "Sketch",
                                          "length": 10}, "result": "ok"},
        {"name": "sketch_circle", "arguments": {"body": "B", "radius": 4.65,
                                                "cx": 0, "cy": 0},
         "result": "ok"},
        {"name": "add_pocket", "arguments": {"body": "B", "sketch": "Sketch001",
                                             "length": 10, "through": True},
         "result": "ok"},
    ]
    s.critique_job(job.id)
    return s, job


def test_metrics_stored_and_critique_computed():
    s = _server()
    job = s.new_job("a box")
    s.driver_results(job.id, ["created Box"],
                     {"volume_mm3": 1000.0, "surface_area_mm2": 600.0,
                      "bbox": [10, 10, 10], "min_wall_thickness_mm": 8.0,
                      "holes": [], "min_radius_mm": 3.0, "draft_issues": 0,
                      "material_cost": 0.0})
    assert job.metrics["volume_mm3"] == 1000.0
    crit = s.critique_job(job.id)
    assert crit is not None
    assert any(i["issue_type"] == "COST" for i in crit)


def test_snapshot_exposes_critique():
    s = _server()
    job = s.new_job("a box")
    s.driver_results(job.id, ["created Box"],
                     {"volume_mm3": 100.0, "surface_area_mm2": 200.0,
                      "bbox": [10, 10, 10], "min_wall_thickness_mm": 1.0,
                      "holes": [], "min_radius_mm": 0.2, "draft_issues": 0,
                      "material_cost": 0.0})
    snap = job.snapshot()
    assert "critique" in snap
    assert any(i["issue_type"] == "THIN_WALL" for i in snap["critique"])


def test_decide_records_and_rebuilds_on_fix():
    s, job = _job_with_critique()
    ns = [i for i in job.critique if i["issue_type"] == "NON_STANDARD_HOLE"]
    assert ns, "expected a NON_STANDARD_HOLE issue"
    new_id = s.decide_issue(job.id, "NON_STANDARD_HOLE", "fix")
    assert new_id is not None
    assert s.memory.fix_rate("NON_STANDARD_HOLE") == 1.0
    assert s.memory.get_preference("default_hole_radius") == 5.0  # 10/2
    newjob = s.jobs[new_id]
    circle = [h for h in newjob.history if h["name"] == "sketch_circle"]
    assert circle and circle[0]["arguments"]["radius"] == 5.0
    # rebuild starts with reset_doc
    assert newjob.history[0]["name"] == "reset_doc"


def test_decide_ignore_records_only():
    s, job = _job_with_critique()
    assert s.decide_issue(job.id, "NON_STANDARD_HOLE", "ignore") == True
    assert s.memory.fix_rate("NON_STANDARD_HOLE") == 0.0


def test_pattern_known_issues_wired():
    s, job = _job_with_critique()
    sig = job.history and "x"
    from dfm import signature_from_history
    sig = signature_from_history(job.history)
    s.memory.upsert_pattern(sig, "plate-with-hole", "recipe", "thin wall, costly")
    s.critique_job(job.id)
    assert any(i["issue_type"] == "PATTERN_KNOWN_ISSUE" for i in job.critique)
    # learning: the signature is now recorded with times_seen >= 2
    pat = s.memory.match_pattern(sig)
    assert pat is not None and pat["times_seen"] >= 2


def test_modify_job_skips_reset_and_embeds_doc_context():
    s = _server()
    base = s.new_job("a box")
    base.status = "done"
    base.history = [
        {"name": "create_box",
         "arguments": {"length": 100, "width": 50, "height": 15},
         "result": "created Box (100 x 50 x 15 mm)"},
        {"name": "create_cylinder",
         "arguments": {"radius": 10, "height": 40},
         "result": "created Cylinder (R=10, H=40 mm)"},
    ]
    job, err = s.modify_job("make it bigger", base.id)
    assert err is None
    assert job.reset_doc is False
    assert job.base_id == base.id
    content = job.messages[0]["content"]
    assert "MODIFY THE EXISTING MODEL" in content
    assert "OBJECTS IN DOCUMENT" in content
    assert "Box|box|100.0,50.0,15.0" in content
    assert "Cylinder|cylinder|10.0,40.0" in content


def test_modify_job_rejects_missing_or_unfinished_base():
    s = _server()
    job, err = s.modify_job("make it bigger", "job-999")
    assert job is None and err
    base = s.new_job("a box")
    base.status = "building"
    job, err = s.modify_job("make it bigger", base.id)
    assert job is None and "wait" in err


def test_mock_modify_plan_targets_existing_objects():
    from celidusai_server import MockCompleter
    mc = MockCompleter()
    ctx = ("make it bigger\n\nMODIFY THE EXISTING MODEL - do NOT reset the "
           "document or recreate it.\nThe model was built from: \"a box\"\n"
           "OBJECTS IN DOCUMENT (name|type|dimensions):\n"
           "  Box|box|100.0,50.0,15.0\n  Cylinder|cylinder|10.0,40.0")
    reply = mc.complete_with_tools("sys",
                                   [{"role": "user", "content": ctx}], [])
    names = [c["name"] for c in reply["tool_calls"]]
    assert names == ["edit_existing"] * 5
    targets = {c["arguments"]["target"] for c in reply["tool_calls"]}
    assert targets == {"Box", "Cylinder"}
    vals = {c["arguments"]["value"] for c in reply["tool_calls"]}
    assert 120.0 in vals and 48.0 in vals


def test_document_context_uses_resolved_args_and_pad_names():
    from celidusai_server import CelidusAIServer, _extract_created_name
    assert _extract_created_name("padded sketch Sketch to Pad (solid)",
                                 "add_pad") == "Pad"
    assert _extract_created_name(
        "added sketch Sketch001 (circle R=18.0)", "sketch_circle") == "Sketch001"
    assert _extract_created_name("created Body Housing", "new_body") == "Housing"
    s = CelidusAIServer.__new__(CelidusAIServer)
    class _Base(object):
        id = "job-0"
        base_id = None
        prompt = "gearbox housing"
        params = {"height": 40, "boss_height": 12}
        history = [
            {"name": "new_body", "arguments": {"name": "Housing"},
             "resolved": {"name": "Housing"},
             "result": "created Body Housing"},
            {"name": "sketch_rectangle",
             "arguments": {"body": "Housing", "length": "${length}",
                            "width": "${width}"},
             "resolved": {"body": "Housing", "length": 120, "width": 80},
             "result": "added sketch Sketch (120 x 80 mm rectangle, XY plane)"},
            {"name": "add_pad",
             "arguments": {"body": "Housing", "sketch": "Sketch",
                            "length": "${height}"},
             "resolved": {"body": "Housing", "sketch": "Sketch",
                           "length": 40},
             "result": "padded sketch Sketch to Pad (solid)"},
            {"name": "add_pad",
             "arguments": {"body": "Housing", "sketch": "Sketch003",
                            "length": "${boss_height}"},
             "resolved": {"body": "Housing", "sketch": "Sketch003",
                           "length": 12},
             "result": "padded sketch Sketch003 to Pad001 (solid)"},
        ]
    ctx = s._document_context(_Base())
    assert "Sketch|pad|40.0" not in ctx       # pad must not take sketch's name
    assert "Pad|pad|40.0" in ctx
    assert "Pad001|pad|12.0" in ctx
    assert "Sketch|sketch" in ctx


def test_modify_chain_keeps_root_objects_in_context():
    s = _server()
    root = s.new_job("a box")
    root.status = "done"
    root.history = [
        {"name": "create_box",
         "arguments": {"length": 100, "width": 50, "height": 15},
         "result": "created Box (100 x 50 x 15 mm)"},
    ]
    m1, err = s.modify_job("make it bigger", root.id)
    assert err is None
    m1.status = "done"
    m1.history = [  # modify jobs only record their edit steps
        {"name": "edit_existing",
         "arguments": {"target": "Box", "property": "length", "value": 120},
         "result": "Box.Length = 120.0 (parametric edit)"},
    ]
    m2, err = s.modify_job("change the color to red", m1.id)
    assert err is None
    content = m2.messages[0]["content"]
    assert "Box|box|100.0,50.0,15.0" in content  # root objects survive the chain
    assert content.count("Box|") == 1            # and appear only once


def test_table_plan_positions_are_corner_base_anchored():
    from celidusai_server import MockCompleter
    mc = MockCompleter()
    r = mc.complete_with_tools("sys",
                               [{"role": "user",
                                 "content": "Create a round table"}], [])
    assert [c["name"] for c in r["tool_calls"]] == ["create_cylinder"] * 5
    top = r["tool_calls"][0]["arguments"]
    assert top["radius"] == 600 and top["height"] == 40
    assert top["position"] == [0, 0, 700]        # top sits on the legs
    for a in r["tool_calls"][1:]:                # legs stand on the floor
        assert a["arguments"]["radius"] == 30 and a["arguments"]["height"] == 700
        assert a["arguments"]["position"][2] == 0
    r2 = mc.complete_with_tools("sys",
                                [{"role": "user", "content": "Create a table"}], [])
    top2 = r2["tool_calls"][0]["arguments"]
    assert top2["position"] == [-600, -300, 700]  # box corner, not center
    for a in r2["tool_calls"][1:]:
        assert a["arguments"]["position"][2] == 0


def test_hole_plan_centers_box_and_hole():
    from celidusai_server import MockCompleter
    mc = MockCompleter()
    r = mc.complete_with_tools("sys",
                               [{"role": "user", "content": "drill a hole in a plate"}], [])
    box = r["tool_calls"][0]["arguments"]
    assert box["name"] == "Block"
    assert box["length"] == 100 and box["width"] == 50 and box["height"] == 10
    hole = r["tool_calls"][1]["arguments"]
    assert hole["target"] == "Block"
    assert hole["radius"] == 5
    assert hole["through"] is True


def test_dumbbell_cylinder_is_horizontal():
    from celidusai_server import MockCompleter
    mc = MockCompleter()
    r = mc.complete_with_tools(
        "sys", [{"role": "user",
                 "content": "two spheres connected by a cylinder"}], [])
    cyl = [c for c in r["tool_calls"] if c["name"] == "create_cylinder"][0]
    assert cyl["arguments"]["rotation_axis"] == [0, 1, 0]
    assert cyl["arguments"]["rotation_angle"] == 90
    assert cyl["arguments"]["position"] == [-100, 0, 10]


def test_extract_dimensions_parses_common_formats():
    from celidusai_server import CelidusAIServer
    e = CelidusAIServer.extract_dimensions
    assert e("a 100x50x15 mm plate") == {"length": 100.0, "width": 50.0,
                                          "height": 15.0}
    d = e("diameter 40 mm shaft, 120 mm long")
    assert d["radius"] == 20.0 and d["length"] == 120.0
    assert e("radius 10 cylinder") == {"radius": 10.0}
    # named dims win over bare numbers (no bogus length from '80 mm tall')
    assert e("an 80 mm tall box") == {"height": 80.0}


def test_synthesize_plan_matches_learned_design_and_applies_dims(tmp_path):
    from celidusai_server import CelidusAIServer
    s = CelidusAIServer.__new__(CelidusAIServer)
    s.memory = Memory(os.path.join(str(tmp_path), "mem.db"))
    # a stored full build that the synthesizer can replay
    s.memory.record_build_seq(
        ["create_box", "create_box", "fuse", "add_hole"],
        prompt="Make a mounting bracket",
        recipe=[
            {"name": "create_box",
             "arguments": {"length": 70, "width": 10, "height": 8},
             "resolved": {"length": 70, "width": 10, "height": 8}},
            {"name": "create_box",
             "arguments": {"length": 10, "width": 70, "height": 8},
             "resolved": {"length": 10, "width": 70, "height": 8}},
            {"name": "fuse", "arguments": {"base": "Box", "tool": "Box001",
                                             "name": "Bracket"},
             "resolved": {"base": "Box", "tool": "Box001",
                           "name": "Bracket"}},
            {"name": "add_hole", "arguments": {"target": "Bracket",
                                                 "radius": 4, "through": True},
             "resolved": {"target": "Bracket", "radius": 4,
                           "through": True}},
        ])
    s.learned_tools = {}
    plan = s.synthesize_plan("build a mounting bracket 100 mm long")
    assert plan is not None
    names = [c["name"] for c in plan["tool_calls"]]
    assert names == ["create_box", "create_box", "fuse", "add_hole"]
    # '100 mm long' overrides the box length
    assert plan["tool_calls"][0]["arguments"]["length"] == 100.0
    # unmatched prompt -> None (falls through to the canned greeting)
    assert s.synthesize_plan("a hyperdrive flux capacitor") is None


def test_synthesize_plan_skips_bare_library_sequences():
    """Library recipes store tool names only (no args) - they cannot be
    replayed as tool calls, so they must never be picked as candidates."""
    from celidusai_server import CelidusAIServer
    s = CelidusAIServer.__new__(CelidusAIServer)
    s.memory = Memory(os.path.join(tempfile.mkdtemp(), "mem.db"))
    s.memory.record_build_seq(["sketch", "sketch", "fuse_many"],
                              prompt="FreeCAD library: X/Kitchen/Sink.FCStd",
                              recipe=[{"name": "sketch", "arguments": {}},
                                      {"name": "sketch", "arguments": {}},
                                      {"name": "fuse_many", "arguments": {}}])
    s.learned_tools = {}
    assert s.synthesize_plan("build a kitchen sink") is None


def test_crank_shaft_plan_builds_from_primitives():
    """The crank shaft is a four-throw inline crankshaft matching the
    library CrankShaft.FCStd proportions: \u00d863 journal with stub ends
    (542 mm total), four throws at 138 mm spacing, each with two
    148 x 160 x 19 webs and a \u00d824 pin offset 106.5 mm (throws 1+3 pins
    down, 2+4 up) - one fused solid."""
    from celidusai_server import MockCompleter
    mc = MockCompleter()
    r = mc.complete_with_tools(
        "sys", [{"role": "user", "content": "Create Crank Shaft"}], [])
    calls = r["tool_calls"]
    names = [c["name"] for c in calls]
    assert names[0] == "create_cylinder"
    assert names[-1] == "fuse_many"
    cyl = [c for c in calls if c["name"] == "create_cylinder"]
    box = [c for c in calls if c["name"] == "create_box"]
    # 1 continuous journal + 4 pins, and 8 web blocks
    assert len(cyl) == 5
    assert len(box) == 8
    # the main journal lies along X (rotated 90\u00b0 about Y), starts at the
    # front stub and spans 542 mm (front -271 .. rear +271)
    journals = [c for c in cyl
                if c["arguments"].get("rotation_axis") == [0, 1, 0]
                and c["arguments"]["name"] == "Journal"]
    assert len(journals) == 1
    assert journals[0]["arguments"]["position"] == [-271.0, 0, 0]
    assert journals[0]["arguments"]["height"] == 542.0
    assert journals[0]["arguments"]["radius"] == 31.5  # \u00d863
    # pins run along X through both webs, offset 106.5 mm from the
    # centreline: throws 1+3 down (z=-106.5), 2+4 up (z=+106.5)
    pins = [c for c in cyl
            if c["arguments"]["name"].startswith("Pin")]
    assert len(pins) == 4
    assert all(c["arguments"]["rotation_axis"] == [0, 1, 0] for c in pins)
    assert [c["arguments"]["position"][2] for c in pins] == \
        [-106.5, 106.5, -106.5, 106.5]
    # webs are 148 wide x 160 tall x 19 thick, centred 35 mm off the axis
    # so the web extends opposite each pin as the counterweight
    for b in box:
        a = b["arguments"]
        assert (a["length"], a["width"], a["height"]) == (19.0, 148.0, 160.0)
    fused = calls[-1]["arguments"]
    assert fused["name"] == "Crankshaft"
    assert len(fused["objects"]) == len(calls) - 1
    named = {c["arguments"]["name"] for c in calls[:-1]}
    assert set(fused["objects"]) == named
    fused = calls[-1]["arguments"]
    assert fused["name"] == "Crankshaft"
    assert len(fused["objects"]) == len(calls) - 1
    # every part is named and referenced by the fuse
    named = {c["arguments"]["name"] for c in calls[:-1]}
    assert set(fused["objects"]) == named


def test_modify_mode_builds_explicit_new_part():
    from celidusai_server import MockCompleter
    mc = MockCompleter()
    ctx = ("Create Crank Shaft\n\nMODIFY THE EXISTING MODEL - do NOT reset "
           "the document or recreate it.\nThe model was built from: \"a "
           "box\"\nOBJECTS IN DOCUMENT (name|type|dimensions):\n"
           "  Box|box|100.0,50.0,15.0\n  Cylinder|cylinder|10.0,40.0")
    r = mc.complete_with_tools("sys", [{"role": "user", "content": ctx}], [])
    names = [c["name"] for c in r["tool_calls"]]
    # brand-new part request -> reset the doc, then build the crank shaft
    assert names[0] == "reset_doc"
    assert names[-1] == "fuse_many"
    assert "create_cylinder" in names and "create_box" in names
    # ordinary edits still route to the modify planner, never reset
    ctx2 = ("make it bigger\n\nMODIFY THE EXISTING MODEL - do NOT reset "
            "the document or recreate it.\nOBJECTS IN DOCUMENT "
            "(name|type|dimensions):\n  Box|box|100.0,50.0,15.0")
    r2 = mc.complete_with_tools("sys", [{"role": "user", "content": ctx2}], [])
    assert [c["name"] for c in r2["tool_calls"]][0] == "edit_existing"
    assert "reset_doc" not in [c["name"] for c in r2["tool_calls"]]


def test_bolt_plan_routes_and_builds_hex_head_bolt():
    """A plain 'bolt' prompt must produce a real hex-head bolt plan (not the
    greeting), while 'bolt holes' prompts stay flanges/hole plates."""
    from celidusai_server import MockCompleter, _resolve_args
    mc = MockCompleter()
    for prompt in ("bolt", "design a bolt", "M8 hex bolt", "create a screw"):
        r = mc.complete_with_tools(
            "sys", [{"role": "user", "content": prompt}], [])
        names = [c["name"] for c in r["tool_calls"]]
        assert names == ["new_body", "add_prism", "add_cylinder",
                         "add_chamfer_feature"], prompt
        prism = r["tool_calls"][1]["arguments"]
        assert prism["polygon"] == 6  # hex head
        cyl = _resolve_args(r["tool_calls"][2]["arguments"], r["params"])
        assert cyl["radius"] == 5.0 and cyl["height"] == 44.0  # M10 x 44
    # 'bolt holes' prompts must NOT become bolts
    flange = mc.complete_with_tools(
        "sys", [{"role": "user",
                 "content": "flange with 6 bolt holes in a polar pattern"}], [])
    assert flange["tool_calls"][0]["name"] == "new_body"
    assert "add_prism" not in [c["name"] for c in flange["tool_calls"]]


def test_mock_plans_apply_user_dimensions():
    """Dimensions in the prompt must reach canned mock plans: the L-bracket
    gets arm_length/arm_width/thickness from '120 mm long, 10 mm thick,
    40 mm wide', and a hole diameter halves into hole_radius."""
    from celidusai_server import MockCompleter, _resolve_args
    mc = MockCompleter()
    r = mc.complete_with_tools(
        "sys", [{"role": "user",
                 "content": "Create an L-shaped aluminum bracket 120 mm "
                             "long, 10 mm thick, with a 40 mm wide cross "
                             "arm"}], [])
    assert r["params"]["arm_length"] == 120.0
    assert r["params"]["arm_width"] == 40.0
    assert r["params"]["thickness"] == 10.0
    box = _resolve_args(r["tool_calls"][0]["arguments"], r["params"])
    assert box == {"length": 120.0, "width": 40.0, "height": 10.0,
                   "position": [0, 0, 0]}
    # hole diameter -> hole_radius
    r2 = mc.complete_with_tools(
        "sys", [{"role": "user",
                 "content": "flange with bolt holes 8 mm diameter"}], [])
    assert r2["params"]["hole_radius"] == 4.0
    # no dims -> canned defaults untouched
    r3 = mc.complete_with_tools(
        "sys", [{"role": "user", "content": "make a box"}], [])
    assert r3["params"]["length"] == 100


def _done_job(s, name, steps):
    job = s.new_job(name)
    job.status = "done"
    job.history = steps
    return job


def test_undo_redo_replay_chain_states():
    s = _server()
    b = _done_job(s, "a box", [
        {"name": "create_box",
         "arguments": {"length": 100, "width": 50, "height": 15},
         "result": "created Box"}])
    s.job_chain = [b.id]
    s.chain_pos = 1
    # undo: replay to the empty state
    jid, err = s.undo()
    assert err is None
    job = s.jobs[jid]
    assert job.restore is True and job.reset_doc is False
    assert [h["name"] for h in job.history] == ["reset_doc"]
    assert job.base_id is None
    # redo: replay the box again
    jid2, err = s.redo()
    assert err is None
    job2 = s.jobs[jid2]
    assert [h["name"] for h in job2.history] == ["reset_doc", "create_box"]
    assert job2.history[1]["arguments"]["length"] == 100
    assert job2.base_id == b.id
    # nothing further to redo
    jid3, err = s.redo()
    assert jid3 is None and err


def test_undo_steps_back_through_modify_chain():
    s = _server()
    b = _done_job(s, "a box", [
        {"name": "create_box",
         "arguments": {"length": 100, "width": 50, "height": 15},
         "result": "created Box"}])
    m, _ = s.modify_job("make it bigger", b.id)
    m.status = "done"
    m.history = [{"name": "edit_existing",
                  "arguments": {"target": "Box", "property": "length",
                                "value": 120},
                  "result": "Box.Length = 120.0 (parametric edit)"}]
    s.job_chain = [b.id, m.id]
    s.chain_pos = 2
    jid, err = s.undo()
    assert err is None
    job = s.jobs[jid]
    assert [h["name"] for h in job.history] == ["reset_doc", "create_box"]
    assert job.base_id == b.id
    # undo again -> empty document
    jid2, err = s.undo()
    assert err is None
    assert [h["name"] for h in s.jobs[jid2].history] == ["reset_doc"]
    # nothing further to undo
    jid3, err = s.undo()
    assert jid3 is None and err


def test_new_build_after_undo_truncates_redo():
    s = _server()
    b = _done_job(s, "a box", [
        {"name": "create_box",
         "arguments": {"length": 100, "width": 50, "height": 15},
         "result": "created Box"}])
    s.job_chain = [b.id]
    s.chain_pos = 1
    s.undo()  # chain_pos -> 0
    # a new job completes: it truncates the redo tail (emulate run_agent hook)
    c = _done_job(s, "a sphere", [
        {"name": "create_sphere", "arguments": {"radius": 10},
         "result": "created Sphere"}])
    with s.state_lock:
        s.job_chain = s.job_chain[:s.chain_pos] + [c.id]
        s.chain_pos = len(s.job_chain)
    assert s.job_chain == [c.id] and s.chain_pos == 1
    jid, err = s.redo()
    assert jid is None and err


def test_mock_modify_plan_color_and_hole():
    from celidusai_server import MockCompleter
    mc = MockCompleter()
    ctx = ("change the color to blue\n\nMODIFY THE EXISTING MODEL\n"
           "OBJECTS IN DOCUMENT (name|type|dimensions):\n"
           "  Box|box|100.0,50.0,15.0")
    reply = mc.complete_with_tools("sys",
                                   [{"role": "user", "content": ctx}], [])
    assert reply["tool_calls"] == [{"name": "set_color", "arguments": {
        "target": "Box", "color": [0.2, 0.4, 1.0]}}]
    ctx2 = ("drill a 12 mm hole through it\n\nMODIFY THE EXISTING MODEL\n"
            "OBJECTS IN DOCUMENT (name|type|dimensions):\n"
            "  Box|box|100.0,50.0,15.0")
    reply2 = mc.complete_with_tools("sys",
                                    [{"role": "user", "content": ctx2}], [])
    assert reply2["tool_calls"][0]["name"] == "add_hole"
    assert reply2["tool_calls"][0]["arguments"]["radius"] == 6.0