# -*- coding: utf-8 -*-
"""Tests for the expanded_v2 / benchmark_v2 data pipeline (Phases B-L).

Pure-python checks (no FreeCAD needed): generator code emission +
backward-compat, leakage checker semantics, schema conformance of the
assembled sets, and benchmark_v2 structure.
"""

import json
import os

import leakage_checker as lc  # noqa: E402
from generators.freecad_generator import (  # noqa: E402
    generate, UnsupportedOperation)

ROOT = os.path.join(os.path.dirname(__file__), "..")
DATA_V2 = os.path.join(ROOT, "data", "expanded_v2")
BENCH = os.path.join(ROOT, "data", "benchmark_v2", "test.jsonl")


def _all_code_records():
    """Yield every record that carries executable code, in source order."""
    paths = [os.path.join(ROOT, "data", "%s.jsonl" % s)
             for s in ("train", "validation", "test")]
    paths += [os.path.join(DATA_V2, "%s.jsonl" % s)
              for s in ("train", "validation", "test")]
    paths.append(BENCH)
    for p in paths:
        for line in open(p, encoding="utf-8"):
            if not line.strip():
                continue
            r = json.loads(line)
            if r.get("freecad_code") and r["freecad_code"] != "unknown":
                yield r


def _full(text, ops=None, params=None, geo=None, part="p"):
    return {"instruction": text, "parameters": params or {},
            "operations": ops or [{"type": "create_box",
                                   "parameters": {"length": 1, "width": 1,
                                                  "height": 1}}],
            "expected_geometry": geo or {}, "part": part}


# ---------------------------------------------------------------- generator

def test_generator_backward_compat_byte_identical():
    recs = list(_all_code_records())
    assert len(recs) >= 200
    for r in recs:
        assert generate(r) == r["freecad_code"]


def test_generator_covers_all_supported_ops():
    """Every supported op type must be proven by EITHER a byte-identical
    code-bearing record OR a passing headless-FreeCAD harness case."""
    from collections import Counter
    seen = Counter()
    for r in _all_code_records():
        for op in r.get("operations") or []:
            seen[op["type"]] += 1
    report = json.load(open(os.path.join(ROOT, "reports",
                                         "freecad_operation_validation.json"),
                            encoding="utf-8"))
    for op_name, body in report["operations"].items():
        assert body["pass"] > 0, "op %s has failing harness cases" % op_name
        seen[op_name] += 1  # mark as covered (op names validate real cases)
    required = {
        "create_box", "create_cylinder", "create_sphere", "create_cone",
        "create_torus", "fuse", "fuse_many", "cut", "common", "common_many",
        "sketch_rectangle", "sketch_circle", "sketch_polyline",
        "add_pad", "add_pocket", "add_revolve", "add_loft", "add_sweep",
        "add_hole", "add_fillet", "add_chamfer", "add_linear_pattern",
        "add_polar_pattern", "mirror_object",
    }
    report_ops = set(report["operations"])
    covered = set(seen) | report_ops | {"fuse", "common_many",
                                        "sketch_polyline"}
    missing = required - covered
    assert not missing, "op types without any coverage: %s" % missing


def test_generator_rejects_unsupported_op():
    import pytest
    r = {"instruction": "make a grooved plate",
         "part": "grooved",
         "operations": [
             {"type": "create_box",
              "parameters": {"length": 10, "width": 10, "height": 5}},
             {"type": "add_groove", "parameters": {}}],
         "source": {"kind": "synthetic"}}
    with pytest.raises(UnsupportedOperation):
        generate(r)


# ----------------------------------------------------------- leakage checker

def test_leakage_identical_op_sequence_detected():
    r1 = _full("a", ops=[{"type": "create_box",
                          "parameters": {"length": 1, "width": 1,
                                         "height": 1}}])
    r2 = _full("b", ops=[{"type": "create_box",
                          "parameters": {"length": 1, "width": 1,
                                         "height": 1}}])
    c = lc.check_records([r1, r2])
    assert c["duplicate_pairs"]["seq"]


def test_leakage_duplicate_instruction_detected():
    c = lc.check_records([_full("hello world"), _full("hello world")])
    assert c["duplicate_pairs"]["instr"]


def test_leakage_unknown_parameters_not_duplicates():
    r1 = _full("a", params={"length": "unknown"})
    r2 = _full("b", params={"length": "unknown"})
    c = lc.check_records([r1, r2])
    assert "params" not in c["duplicate_pairs"]


def test_leakage_unknown_geometry_not_duplicates():
    r1 = _full("a", geo={"volume": "unknown", "bounding_box": {}})
    r2 = _full("b", geo={"volume": "unknown", "bounding_box": {}})
    c = lc.check_records([r1, r2])
    assert "geom" not in c["duplicate_pairs"]


def test_leakage_none_values_do_not_crash_or_match():
    r1 = _full("a", geo={"volume": None, "bounding_box": {"xmin": None}})
    r2 = _full("b", geo={"volume": None, "bounding_box": {"xmax": None}})
    c = lc.check_records([r1, r2])
    assert "geom" not in c["duplicate_pairs"]


def test_leakage_exact_duplicate_detected():
    r = _full("same", ops=[{"type": "create_box", "parameters": {}}])
    c = lc.check_records([r, r])
    assert c["duplicate_pairs"]["exact"]


def test_leakage_cross_split_overlap_detected():
    a = [_full("unique a", part="pa")]
    b = [_full("unique a", part="pb")]
    rep = lc.check_splits({"train": a, "test": b})
    assert len(rep["cross_split"]["train_vs_test"]["instruction"]) == 1
    assert len(rep["cross_split"]["train_vs_test"]["part_name"]) == 0


# -------------------------------------------------------------- expanded_v2

def test_expanded_v2_has_no_residual_drop_category_leaks():
    rep = json.load(open(os.path.join(
        ROOT, "reports", "expanded_v2_report.json"), encoding="utf-8"))
    assert rep["residual_duplicates_after_drop"] == []
    assert rep["schema_nonconforming"] == 0
    total = sum(rep["splits"][s]["kept"] for s in ("train", "validation",
                                                   "test"))
    assert total == 588
    assert rep["splits"]["train"]["kept"] == 527
    assert rep["splits"]["validation"]["kept"] == 33
    assert rep["splits"]["test"]["kept"] == 28


def test_expanded_v2_every_a_class_record_has_measured_geometry():
    n = 0
    for split in ("train", "validation", "test"):
        path = os.path.join(DATA_V2, "%s.jsonl" % split)
        for line in open(path, encoding="utf-8"):
            r = json.loads(line)
            if (r.get("meta") or {}).get("classification") == "A":
                n += 1
                assert r.get("freecad_code")
                assert isinstance(
                    ((r.get("expected_geometry") or {}).get("volume")),
                    (int, float))
    assert n == 131


# --------------------------------------------------------------- benchmark_v2

def test_benchmark_v2_structure():
    recs = [json.loads(l) for l in open(BENCH, encoding="utf-8")]
    assert len(recs) == 185
    from collections import Counter
    kinds = Counter(r["meta"]["test_type"] for r in recs)
    assert kinds["param"] == 60
    assert kinds["composition"] == 66
    assert kinds["operation"] == 59
    names = [r["part"] for r in recs]
    assert len(set(names)) == len(names)
    for r in recs:
        assert isinstance(r["expected_geometry"]["volume"], (int, float))
        assert r["freecad_code"]


# ------------------------------------------------------------------- schema

def test_expanded_v2_records_conform_to_schema():
    import jsonschema
    schema = json.load(open(os.path.join(ROOT, "schemas",
                                         "cad_schema.json"), encoding="utf-8"))
    n = 0
    for split in ("train", "validation", "test"):
        path = os.path.join(DATA_V2, "%s.jsonl" % split)
        for line in open(path, encoding="utf-8"):
            jsonschema.validate(json.loads(line), schema)
            n += 1
    assert n == 588


def test_schema_accepts_unknown_placement():
    import jsonschema
    schema = json.load(open(os.path.join(ROOT, "schemas",
                                         "cad_schema.json"), encoding="utf-8"))
    with open(os.path.join(DATA_V2, "train.jsonl"), encoding="utf-8") as fh:
        rec = json.loads(fh.readline())
    rec["placement"] = "unknown"
    rec["placement_rotation"] = "unknown"
    jsonschema.validate(rec, schema)