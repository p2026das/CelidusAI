# -*- coding: utf-8 -*-
"""Pure-python tests for the validated-CAD architecture (no FreeCAD needed):
tolerances, requirements extraction, IR validation, deterministic repair and
the repair loop (with an injected fake executor that measures compiled code
without running FreeCAD). FreeCAD-dependent paths are covered by the smoke
harness under the FreeCAD interpreter."""

import copy
import json
import math
import os
import re

from validated_cad.tolerances import ToleranceConfig, within  # noqa: E402
from validated_cad.requirements import (  # noqa: E402
    extract_from_parameters, extract_from_text, extract_requirements,
    derive_analytical_volume)
from validated_cad.ir_validator import validate_ir  # noqa: E402
from validated_cad.repair import (  # noqa: E402
    build_failure_report, repair_ir)
from validated_cad.pipeline import ValidatedCadPipeline  # noqa: E402
from validated_cad.executor import ExecutionResult  # noqa: E402
from validated_cad.benchmark import aggregate  # noqa: E402


def _box_with_hole(length=10.0, width=20.0, height=5.0, hole_r=1.0):
    """A simple benchmark-style IR: a rectangular pad with one through hole."""
    hx, hy = length / 2.0, width / 2.0
    vol = length * width * height - math.pi * hole_r ** 2 * height
    return {
        "part": "t_box",
        "source": {"kind": "synthetic", "category": "test"},
        "parameters": {
            "length": length, "width": width, "height": height,
            "hole_diameter": 2 * hole_r, "hole_count": 1},
        "expected_geometry": {
            "bounding_box": {"xmin": -hx, "ymin": -hy, "zmin": 0.0,
                             "xmax": hx, "ymax": hy, "zmax": height,
                             "length_x": length, "length_y": width,
                             "length_z": height},
            "volume": vol},
        "operations": [
            {"type": "sketch_rectangle", "name": "Sketch",
             "parameters": {"length": length, "width": width}},
            {"type": "add_pad", "name": "Pad",
             "parameters": {"length": height, "sketch": "Sketch"}},
            {"type": "sketch_circle", "name": "HoleSketch",
             "parameters": {"radius": hole_r, "cx": 0.0, "cy": 0.0}},
            {"type": "add_hole", "name": "Hole",
             "parameters": {"radius": hole_r, "depth": height,
                            "sketch": "HoleSketch"}}],
    }


# --------------------------------------------------------------------------
# fake executor: measures the solid from the compiled (deterministic) code
# --------------------------------------------------------------------------

_POLY = re.compile(r"Part\.makePolygon\(\[(.*?)\], True\)")
_VEC = re.compile(r"App\.Vector\((-?[\d.]+), (-?[\d.]+), (-?[\d.]+)\)")
_EXTRUDE = re.compile(r"\.extrude\(App\.Vector\(0, 0, (-?[\d.]+)\)\)")
_CYL = re.compile(
    r"Part\.makeCylinder\((-?[\d.]+), (-?[\d.]+), "
    r"App\.Vector\((-?[\d.]+), (-?[\d.]+), (-?[\d.]+)\)")


def _fake_executor(code, export_path=None):
    """Reconstruct the measured geometry from the compiler output. Only used
    by the pure-python repair-loop tests; real validation runs FreeCAD."""
    res = ExecutionResult()
    res.executed = res.doc_created = res.shape_exists = res.shape_valid = True
    res.solid_count = 1

    xs = ys = None
    for m in _POLY.finditer(code):
        pts = [(float(a), float(b)) for a, b, _ in _VEC.findall(m.group(1))]
        if not pts:
            continue
        px = [p[0] for p in pts]
        py = [p[1] for p in pts]
        xs = (min(px), max(px)) if xs is None else \
            (min(xs[0], min(px)), max(xs[1], max(px)))
        ys = (min(py), max(py)) if ys is None else \
            (min(ys[0], min(py)), max(ys[1], max(py)))
    zs = [float(h) for h in _EXTRUDE.findall(code)]
    zmax = max(zs) if zs else 0.0

    holes = []
    for r, h, cx, cy, cz in _CYL.findall(code):
        r, h, cx, cy, cz = (float(r), float(h), float(cx), float(cy),
                            float(cz))
        holes.append({
            "center": [cx, cy, cz], "radius": r, "depth": h,
            "bbox": [cx - r, cy - r, cz, cx + r, cy + r, cz + h]})

    lx = (xs[1] - xs[0]) if xs else 0.0
    ly = (ys[1] - ys[0]) if ys else 0.0
    vol = lx * ly * zmax - sum(math.pi * h["radius"] ** 2 * h["depth"]
                              for h in holes)
    res.measured = {
        "volume": vol,
        "surface_area": 2 * (lx * ly + lx * zmax + ly * zmax),
        "bounding_box": {
            "xmin": xs[0] if xs else 0.0, "ymin": ys[0] if ys else 0.0,
            "zmin": 0.0, "xmax": xs[1] if xs else 0.0,
            "ymax": ys[1] if ys else 0.0, "zmax": zmax,
            "length_x": lx, "length_y": ly, "length_z": zmax},
        "holes": holes,
        "cylinders": [{"center": h["center"], "radius": h["radius"],
                       "depth": h["depth"], "is_hole": True} for h in holes],
        "fillet_radii": [], "chamfer_sizes": [], "circular_edges": [],
        "max_arc_deg": 360.0 if holes else 0.0,
        "feature_count": 1 if lx else 0,
    }
    return res


# ---------------------------------------------------------------- tolerances

def test_within_dimension_absolute():
    tol = ToleranceConfig()
    assert within(100.0, 100.0, "dimension", tol)[0]
    assert within(100.0005, 100.0, "dimension", tol)[0]
    assert not within(100.01, 100.0, "dimension", tol)[0]


def test_within_volume_relative():
    tol = ToleranceConfig()
    assert within(1000.0, 1000.0, "volume", tol)[0]
    assert within(1000.5, 1000.0, "volume", tol)[0]
    assert not within(1002.0, 1000.0, "volume", tol)[0]
    assert within(0.0005, 0.001, "volume", tol)[0]  # absolute floor


def test_within_count_exact():
    tol = ToleranceConfig()
    assert within(4, 4.0, "count", tol)[0]
    assert not within(3, 4.0, "count", tol)[0]


def test_unknown_kind_raises():
    try:
        within(1, 1, "bogus", ToleranceConfig())
    except ValueError:
        return
    raise AssertionError("expected ValueError")


# -------------------------------------------------------------- requirements

def test_parameters_extract_dimensions():
    reqs = extract_from_parameters({"length": 10.0, "width": 20.0,
                                    "height": 5.0})
    kinds = {(r.name, r.axis) for r in reqs}
    assert ("length", "x") in kinds
    assert ("width", "y") in kinds
    assert ("height", "z") in kinds


def test_text_extraction_skips_rotation_degrees():
    reqs = extract_from_text("a plate rotated 90 degrees, length 120 mm, "
                             "width 80 mm")
    by_name = {r.name: r for r in reqs}
    assert "thickness" not in by_name
    assert "angle" not in by_name
    assert "length" in by_name and abs(by_name["length"].expected - 120) < 1e-9
    assert "width" in by_name and abs(by_name["width"].expected - 80) < 1e-9


def test_text_extraction_count_words():
    reqs = extract_from_text("one hole with radius 5 mm")
    assert any(r.kind == "count" and r.expected == 1 for r in reqs)
    assert any(r.name == "radius" and r.expected == 5 for r in reqs)


def test_derive_analytical_volume_plate_with_holes():
    rec = _box_with_hole()
    reqs, _ = extract_requirements(rec)
    analyt = derive_analytical_volume(reqs, rec)
    assert analyt is not None
    vol, label = analyt
    assert label == "plate_with_holes"
    assert abs(vol - (10 * 20 * 5 - math.pi * 1.0 ** 2 * 5)) < 1e-6


def test_derive_analytical_volume_returns_none_for_composition():
    rec = {
        "part": "t",
        "parameters": {"length": 10.0, "width": 20.0, "height": 5.0},
        "operations": [
            {"type": "create_box", "parameters": {"length": 10.0,
                                                  "width": 20.0,
                                                  "height": 5.0}},
            {"type": "create_box", "parameters": {"length": 3.0, "width": 3.0,
                                                  "height": 5.0}},
            {"type": "fuse_many"}],
    }
    reqs, _ = extract_requirements(rec)
    assert derive_analytical_volume(reqs, rec) is None


def test_derive_analytical_volume_returns_none_for_revolve():
    rec = {
        "part": "t",
        "parameters": {"outer_radius": 22.0, "height": 27.0},
        "operations": [
            {"type": "sketch", "name": "Profile", "parameters": {}},
            {"type": "add_revolve", "name": "Revolve",
             "parameters": {"angle": 180, "sketch": "Profile"}}],
    }
    reqs, _ = extract_requirements(rec)
    assert derive_analytical_volume(reqs, rec) is None


def test_derive_analytical_volume_none_when_holes_clip_outer_wall():
    rec = {
        "part": "t",
        "parameters": {"disk_radius": 63.0, "thickness": 5.0,
                       "hole_radius": 10.0, "occurrences": 4,
                       "bolt_circle_radius": 55.0},
        "operations": [
            {"type": "create_cylinder", "parameters": {"radius": 63.0,
                                                       "height": 5.0}},
            {"type": "create_cylinder", "parameters": {"radius": 10.0,
                                                       "height": 5.0}},
            {"type": "add_polar_pattern", "parameters": {
                "occurrences": 4, "angle": 360, "axis": [0, 0, 1],
                "center": [0, 0, 0]}},
            {"type": "cut", "booleans": ["Hole"]}],
    }
    reqs, _ = extract_requirements(rec)
    assert derive_analytical_volume(reqs, rec) is None


# -------------------------------------------------------------- ir validator

def test_ir_validator_accepts_box():
    rec = _box_with_hole()
    assert validate_ir(rec).valid


def test_ir_validator_reports_missing_parameter():
    rec = _box_with_hole()
    del rec["operations"][0]["parameters"]["width"]
    res = validate_ir(rec)
    assert not res.valid
    assert any(i.get("error_type") == "missing_parameter" and
               i.get("op_index") == 0 and i.get("parameter") == "width"
               for i in res.issues)


def test_ir_validator_rejects_unsupported_operation():
    rec = _box_with_hole()
    rec["operations"].insert(0, {"type": "add_groove", "name": "G",
                                 "parameters": {"angle": 360}})
    res = validate_ir(rec)
    assert not res.valid
    assert any(i.get("error_type") == "unsupported_operation"
               for i in res.issues)


def test_ir_validator_accepts_array_parameters():
    rec = {
        "part": "t",
        "source": {"kind": "synthetic"},
        "parameters": {"length": 10.0},
        "expected_geometry": {"bounding_box": {}},
        "operations": [
            {"type": "sketch", "name": "P1", "parameters": {}},
            {"type": "sketch", "name": "P2", "parameters": {}},
            {"type": "add_loft", "name": "Loft", "parameters": {
                "sections": ["P1", "P2"]}}],
    }
    assert validate_ir(rec).valid


# ------------------------------------------------------------------- repair

def _reqs_for(rec):
    return extract_requirements(rec)[0]


def test_repair_ir_adds_missing_parameter():
    rec = _box_with_hole()
    reqs = _reqs_for(rec)
    faulted = copy.deepcopy(rec)
    del faulted["operations"][0]["parameters"]["width"]
    report = build_failure_report(validate_ir(faulted), None, None, reqs)
    assert any(f["error_type"] == "missing_parameter" for f in report.failures)
    patched = repair_ir(faulted, report, reqs)
    assert patched.repaired
    assert patched.record["operations"][0]["parameters"]["width"] == 20.0
    assert validate_ir(patched.record).valid


def test_repair_ir_patches_dimension_mismatch():
    rec = _box_with_hole()
    reqs = _reqs_for(rec)
    faulted = copy.deepcopy(rec)
    faulted["operations"][0]["parameters"]["length"] = 9.0
    from validated_cad.geometry_validator import GeometryValidator, \
        CheckResult, GeometryValidationResult
    gv = GeometryValidator(ToleranceConfig(), faulted)
    fail = CheckResult(
        [r for r in reqs if r.name == "length"][0], False, 9.0, "x",
        "dimension_mismatch")
    report = build_failure_report(None, GeometryValidationResult([fail]),
                                  None, reqs)
    patched = repair_ir(faulted, report, reqs)
    assert patched.repaired
    assert patched.record["operations"][0]["parameters"]["length"] == 10.0


def test_repair_ir_unrepairable_unsupported_op():
    rec = _box_with_hole()
    reqs = _reqs_for(rec)
    faulted = copy.deepcopy(rec)
    faulted["operations"].insert(0, {"type": "add_groove", "name": "G",
                                     "parameters": {"angle": 360}})
    report = build_failure_report(validate_ir(faulted), None, None, reqs)
    patched = repair_ir(faulted, report, reqs)
    assert not patched.repaired


# ------------------------------------------------------------- repair loop

def _run(record, executor=_fake_executor, **gt):
    pipe = ValidatedCadPipeline(tolerances=ToleranceConfig(),
                                executor=executor, max_repair_attempts=3)
    return pipe.run(record.get("instruction") or "t_box", record,
                    ground_truth_parameters=gt.get("params"),
                    ground_truth_ops=gt.get("ops"), export=False)


def test_loop_passes_first_attempt():
    rec = _box_with_hole()
    res = _run(copy.deepcopy(rec), params=rec["parameters"],
               ops=rec["operations"])
    assert res.final_status == "PASS"
    assert res.first_pass
    assert res.repair_attempts == 0


def test_loop_repairs_dimension_fault():
    rec = _box_with_hole()
    faulted = copy.deepcopy(rec)
    faulted["operations"][0]["parameters"]["length"] = 9.0
    res = _run(faulted, params=rec["parameters"], ops=rec["operations"])
    assert res.final_status == "PASS"
    assert not res.first_pass
    assert res.repair_attempts == 1


def test_loop_repairs_missing_parameter():
    rec = _box_with_hole()
    faulted = copy.deepcopy(rec)
    del faulted["operations"][0]["parameters"]["width"]
    res = _run(faulted, params=rec["parameters"], ops=rec["operations"])
    assert res.final_status == "PASS"
    assert not res.first_pass
    assert res.repair_attempts == 1


def test_loop_fails_honestly_on_unsupported_op():
    rec = _box_with_hole()
    faulted = copy.deepcopy(rec)
    faulted["operations"].insert(0, {"type": "add_groove", "name": "G",
                                     "parameters": {"angle": 360}})
    res = _run(faulted, params=rec["parameters"], ops=rec["operations"])
    assert res.final_status == "VALIDATION_FAILED"
    assert res.error_type == "unrepairable"


def test_loop_never_fakes_pass_on_bad_geometry():
    """When repair cannot fix the geometry, the result stays FAILED - a PASS
    is only ever returned when every check actually passes."""
    rec = _box_with_hole()
    # executor that reports the width as always wrong regardless of repair
    class Bad:
        def __call__(self, code, export_path=None):
            r = _fake_executor(code, export_path)
            r.measured["bounding_box"]["length_y"] = 19.0
            r.measured["bounding_box"]["ymax"] = 9.5
            r.measured["bounding_box"]["ymin"] = -9.5
            return r
    res = _run(copy.deepcopy(rec), executor=Bad(), params=rec["parameters"],
               ops=rec["operations"])
    assert res.final_status == "VALIDATION_FAILED"


# ----------------------------------------------------------------- benchmark

def test_aggregate_never_claims_hundred_percent_unless_true():
    rows = [
        {"config": "deterministic_gold", "first_pass": True,
         "final_status": "PASS", "repair_attempts": 0, "ir_valid": True,
         "compiled": True, "executed": True, "geometry_first_pass": True,
         "unverified": 1, "error_types": []},
        {"config": "deterministic_gold", "first_pass": False,
         "final_status": "VALIDATION_FAILED", "repair_attempts": 1,
         "ir_valid": True, "compiled": True, "executed": True,
         "geometry_first_pass": False, "unverified": 0,
         "error_types": ["volume_mismatch"]},
    ]
    s = aggregate(rows)["deterministic_gold"]
    assert s["model_accuracy_first_attempt"]["rate"] == 0.5
    assert s["final_validated_success_rate"]["rate"] == 0.5


def test_aggregate_full_pass_is_honest_hundred():
    rows = [
        {"config": "gold", "first_pass": True, "final_status": "PASS",
         "repair_attempts": 0, "ir_valid": True, "compiled": True,
         "executed": True, "geometry_first_pass": True, "unverified": 0,
         "error_types": []},
        {"config": "gold", "first_pass": True, "final_status": "PASS",
         "repair_attempts": 0, "ir_valid": True, "compiled": True,
         "executed": True, "geometry_first_pass": True, "unverified": 0,
         "error_types": []},
    ]
    s = aggregate(rows)["gold"]
    assert s["model_accuracy_first_attempt"]["rate"] == 1.0
    assert s["final_validated_success_rate"]["rate"] == 1.0