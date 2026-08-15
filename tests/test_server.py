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