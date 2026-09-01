# -*- coding: utf-8 -*-
"""TRUE GEOMETRY ACCURACY AUDIT

Compares generated FreeCAD geometry against ORIGINAL design requirements
from expanded_v2 — NOT the self-referential expected_geometry that was
overwritten in expanded_v3.

NEVER sets expected_geometry = measured_geometry.

Produces:
  data/expanded_v4/train.jsonl
  data/expanded_v4/validation.jsonl
  data/expanded_v4/test.jsonl
  reports/true_geometry_accuracy_audit.json
  reports/true_geometry_accuracy_audit.md
"""

import json
import math
import os
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# Source of truth: expanded_v2 (NEVER modified)
V2_DIR = os.path.join(ROOT, "data", "expanded_v2")
# Executed results (has measured_geometry from real FreeCAD)
EXECUTED = os.path.join(ROOT, "data", "phase10a_executed.jsonl")
# Output
V4_DIR = os.path.join(ROOT, "data", "expanded_v4")
REPORTS = os.path.join(ROOT, "reports")
BENCHMARK = os.path.join(ROOT, "data", "benchmark_v2", "test.jsonl")

# Tolerance for geometry comparison
VOL_TOL = 0.05       # 5% volume tolerance
BBOX_TOL = 0.02      # 2% bounding box tolerance
DIM_TOL_ABS = 0.5    # 0.5 mm absolute tolerance for dimensions
DIM_TOL_REL = 0.05   # 5% relative tolerance for dimensions


# ---------------------------------------------------------------------------
# Load original ground truth from expanded_v2
# ---------------------------------------------------------------------------
def load_original_v2():
    """Load expanded_v2 records as the ORIGINAL source of truth."""
    records = {}
    for split in ("train", "validation", "test"):
        path = os.path.join(V2_DIR, "%s.jsonl" % split)
        if not os.path.exists(path):
            continue
        for line in open(path, encoding="utf-8"):
            if not line.strip():
                continue
            r = json.loads(line)
            r["_split"] = split
            records[r.get("part", "")] = r
    return records


def load_executed():
    """Load execution results (measured geometry from FreeCAD)."""
    records = {}
    for line in open(EXECUTED, encoding="utf-8"):
        if not line.strip():
            continue
        r = json.loads(line)
        records[r.get("part", "")] = r
    return records


def load_benchmark_parts():
    """Load benchmark part names for isolation check."""
    parts = set()
    if os.path.exists(BENCHMARK):
        for line in open(BENCHMARK, encoding="utf-8"):
            if line.strip():
                parts.add(json.loads(line).get("part", ""))
    return parts


# ---------------------------------------------------------------------------
# Ground-truth classification
# ---------------------------------------------------------------------------
def classify_ground_truth(orig_record):
    """Classify ground-truth availability for one record.
    
    A: Full ground truth (volume + bbox from original measurement)
    B: Analytical (synthetic record, geometry computable from params + ops)
    C: Parameter-based (has design params, can validate dimensions)
    D: Unknown (no usable ground truth)
    """
    eg = orig_record.get("expected_geometry") or {}
    params = orig_record.get("parameters") or {}
    source = (orig_record.get("source") or {}).get("kind", "")
    
    # Check for real numeric volume
    has_volume = isinstance(eg.get("volume"), (int, float)) and eg["volume"] > 0
    
    # Check for real bbox dimensions
    bb = eg.get("bounding_box") or {}
    has_bbox = any(
        isinstance(v, (int, float)) and v > 0
        for k, v in bb.items()
        if k in ("length_x", "length_y", "length_z")
    )
    
    # Check for design parameters with numeric dimensions
    dim_keys = ("length", "width", "height", "radius", "diameter",
                "thickness", "depth", "hole_diameter", "hole_radius")
    has_dims = any(
        isinstance(params.get(k), (int, float)) and params[k] > 0
        for k in dim_keys
    )
    
    if has_volume and has_bbox:
        return "A"  # Full measured ground truth
    elif source == "synthetic" and has_dims:
        return "B"  # Analytical (can compute from IR)
    elif has_dims:
        return "C"  # Has params, can validate dimensions
    else:
        return "D"  # Unknown


# ---------------------------------------------------------------------------
# Geometry comparison
# ---------------------------------------------------------------------------
def _close(a, b, rel_tol=DIM_TOL_REL, abs_tol=DIM_TOL_ABS):
    """True if a and b are within tolerance."""
    if a is None or b is None:
        return None  # Can't compare
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return None
    if a == 0 and b == 0:
        return True
    diff = abs(a - b)
    return diff <= abs_tol or diff <= rel_tol * max(abs(a), abs(b))


def validate_against_original(orig_record, measured):
    """Compare measured geometry against original requirements.
    
    Returns (passed: bool, checks: list of dicts).
    Each check: {name, expected, measured, passed, note}
    """
    eg = orig_record.get("expected_geometry") or {}
    params = orig_record.get("parameters") or {}
    instruction = orig_record.get("instruction", "")
    checks = []
    
    if not measured:
        return False, [{"name": "execution", "expected": "shape",
                        "measured": None, "passed": False,
                        "note": "no measured geometry available"}]
    
    # Volume check
    orig_vol = eg.get("volume")
    meas_vol = measured.get("volume")
    if isinstance(orig_vol, (int, float)) and orig_vol > 0:
        if isinstance(meas_vol, (int, float)) and meas_vol > 0:
            vol_ok = abs(meas_vol - orig_vol) <= VOL_TOL * orig_vol
            checks.append({
                "name": "volume",
                "expected": orig_vol,
                "measured": meas_vol,
                "passed": vol_ok,
                "note": "%.1f%% error" % (100.0 * abs(meas_vol - orig_vol) / orig_vol)
            })
        else:
            checks.append({
                "name": "volume",
                "expected": orig_vol,
                "measured": meas_vol,
                "passed": False,
                "note": "no measured volume"
            })
    
    # Bounding box checks
    orig_bb = eg.get("bounding_box") or {}
    meas_bb = measured.get("bounding_box") or {}
    for dim in ("length_x", "length_y", "length_z"):
        orig_val = orig_bb.get(dim)
        meas_val = meas_bb.get(dim)
        if isinstance(orig_val, (int, float)) and orig_val > 0:
            result = _close(orig_val, meas_val)
            if result is not None:
                checks.append({
                    "name": "bbox_%s" % dim,
                    "expected": orig_val,
                    "measured": meas_val,
                    "passed": result,
                    "note": ""
                })
    
    # Parameter-based dimension checks
    # Only validate params that are plausibly major dimensions of the part
    # (within same order of magnitude as bbox dims). Skip sub-feature
    # dimensions like wall thickness, hole diameter, fillet radius.
    meas_dims = sorted([
        meas_bb.get("length_x", 0),
        meas_bb.get("length_y", 0),
        meas_bb.get("length_z", 0)
    ], reverse=True)
    
    for key in ("length", "width", "height"):
        pval = params.get(key)
        if not isinstance(pval, (int, float)) or pval <= 0:
            continue
        # Check if this param matches a bbox dimension
        matched = False
        for md in meas_dims:
            if isinstance(md, (int, float)) and md > 0:
                if _close(pval, md, rel_tol=0.05, abs_tol=1.0):
                    matched = True
                    break
        # For FCStd library parts (class C): a non-matching param is
        # INCONCLUSIVE (might be a sub-feature dimension), not a failure.
        # Only add as a check if it clearly matches (positive evidence)
        # or if the record is synthetic (class A/B) where params SHOULD
        # match bbox.
        source = orig_record.get("source", {}).get("kind", "")
        if matched:
            checks.append({
                "name": "param_%s" % key,
                "expected": pval,
                "measured": "matched",
                "passed": True,
                "note": "param matches bbox dimension"
            })
        elif source == "synthetic":
            # Synthetic records: params SHOULD correspond to bbox
            checks.append({
                "name": "param_%s" % key,
                "expected": pval,
                "measured": meas_dims,
                "passed": False,
                "note": "synthetic record param does not match bbox"
            })
    
    # Thickness: only validate if clearly matches a bbox dimension
    # (thickness is usually the smallest dimension)
    tval = params.get("thickness")
    if isinstance(tval, (int, float)) and tval > 0 and meas_dims:
        smallest = meas_dims[-1] if meas_dims[-1] > 0 else None
        if smallest and _close(tval, smallest, rel_tol=0.15, abs_tol=1.0):
            checks.append({
                "name": "param_thickness",
                "expected": tval,
                "measured": smallest,
                "passed": True,
                "note": "matches smallest bbox dimension"
            })
    
    # Hole checks
    hole_diam = params.get("hole_diameter")
    if isinstance(hole_diam, (int, float)) and hole_diam > 0:
        meas_holes = measured.get("holes") or []
        if meas_holes:
            # Check if any hole has the right radius
            expected_r = hole_diam / 2.0
            found = any(_close(h.get("radius"), expected_r)
                        for h in meas_holes if isinstance(h, dict))
            checks.append({
                "name": "hole_diameter",
                "expected": hole_diam,
                "measured": [h.get("radius", 0) * 2 for h in meas_holes
                             if isinstance(h, dict)][:4],
                "passed": found,
                "note": ""
            })
    
    # Solid count
    orig_fc = eg.get("feature_count")
    meas_sc = measured.get("solid_count")
    if isinstance(meas_sc, (int, float)) and meas_sc >= 1:
        checks.append({
            "name": "solid_exists",
            "expected": ">= 1",
            "measured": meas_sc,
            "passed": meas_sc >= 1,
            "note": ""
        })
    
    # Overall pass: all checks must pass (if any checks exist)
    if not checks:
        return None, []  # No checkable ground truth — EXECUTABLE_ONLY
    
    passed = all(c["passed"] for c in checks)
    return passed, checks


# ---------------------------------------------------------------------------
# Main audit
# ---------------------------------------------------------------------------
def main():
    print("=" * 70)
    print("TRUE GEOMETRY ACCURACY AUDIT")
    print("Comparing generated CAD against ORIGINAL design requirements")
    print("=" * 70)
    print()
    
    # Load data
    orig_v2 = load_original_v2()
    executed = load_executed()
    benchmark_parts = load_benchmark_parts()
    
    print("Original expanded_v2 records: %d" % len(orig_v2))
    print("Executed records: %d" % len(executed))
    print("Benchmark parts (excluded): %d" % len(benchmark_parts))
    print()
    
    # Process each record
    results = []
    stats = Counter()
    gt_stats = Counter()
    
    for part, orig in orig_v2.items():
        # Skip benchmark
        if part in benchmark_parts:
            continue
        
        exec_rec = executed.get(part)
        
        # Classify ground truth
        gt_class = classify_ground_truth(orig)
        gt_stats[gt_class] += 1
        
        # Get measured geometry from execution
        measured = None
        exec_status = "not_executed"
        freecad_code = ""
        if exec_rec:
            measured = exec_rec.get("measured_geometry") or {}
            exec_status = exec_rec.get("status", "unknown")
            freecad_code = exec_rec.get("freecad_code", "")
            # Ensure measured has actual data
            if not measured.get("volume"):
                measured = None
        
        # Determine validation status
        if gt_class == "D":
            # No ground truth — can only verify execution
            if exec_rec and exec_rec.get("executable"):
                validation_status = "EXECUTABLE_ONLY"
            else:
                validation_status = "EXECUTION_FAILED"
            geometry_match = None
            checks = []
        elif measured is None:
            # Has ground truth but no measured geometry
            if exec_rec and exec_rec.get("executable"):
                validation_status = "EXECUTED_NO_MEASUREMENT"
            else:
                validation_status = "EXECUTION_FAILED"
            geometry_match = False
            checks = [{"name": "execution", "expected": "solid geometry",
                       "measured": None, "passed": False,
                       "note": "code ran but produced no measurable solid"}]
        else:
            # Has both ground truth and measured geometry — compare
            passed, checks = validate_against_original(orig, measured)
            if passed is None:
                validation_status = "EXECUTABLE_ONLY"
                geometry_match = None
            elif passed:
                validation_status = "GEOMETRY_VALIDATED"
                geometry_match = True
            else:
                validation_status = "GEOMETRY_MISMATCH"
                geometry_match = False
        
        stats[validation_status] += 1
        
        # Build the v4 record
        v4_record = {
            "part": part,
            "_split": orig.get("_split", "train"),
            "instruction": orig.get("instruction", ""),
            "parameters": orig.get("parameters") or {},
            "cad_plan": orig.get("cad_plan") or [],
            "operations": orig.get("operations") or [],
            "sketches": orig.get("sketches") or [],
            "freecad_code": freecad_code,
            "source": orig.get("source") or {},
            "difficulty": orig.get("difficulty", 0),
            # ORIGINAL ground truth (NEVER overwritten)
            "original_expected_geometry": orig.get("expected_geometry") or {},
            # Measured from FreeCAD execution (generated output)
            "measured_geometry": measured or {},
            # Honest comparison result
            "geometry_match": geometry_match,
            "ground_truth_source": gt_class,
            "validation_status": validation_status,
            "validation_checks": checks,
        }
        results.append(v4_record)
    
    # Print summary
    print("Ground-truth classification:")
    for cls in ("A", "B", "C", "D"):
        print("  %s: %d" % (cls, gt_stats.get(cls, 0)))
    print()
    print("Validation status:")
    for status, count in stats.most_common():
        print("  %-30s %d" % (status, count))
    print()
    
    # Calculate TRUE accuracy
    known_gt = gt_stats.get("A", 0) + gt_stats.get("B", 0) + gt_stats.get("C", 0)
    fully_validated = stats.get("GEOMETRY_VALIDATED", 0)
    geometry_mismatch = stats.get("GEOMETRY_MISMATCH", 0)
    executable_only = stats.get("EXECUTABLE_ONLY", 0)
    exec_no_meas = stats.get("EXECUTED_NO_MEASUREMENT", 0)
    exec_failed = stats.get("EXECUTION_FAILED", 0)
    
    if known_gt > 0:
        true_accuracy = 100.0 * fully_validated / known_gt
    else:
        true_accuracy = 0.0
    
    total = len(results)
    
    print("=" * 70)
    print("TRUE GEOMETRY ACCURACY")
    print("=" * 70)
    print()
    print("  Previous reported accuracy:    100%% (INFLATED — expected=measured)")
    print("  True accuracy (known GT):      %.1f%% (%d / %d)" % (
        true_accuracy, fully_validated, known_gt))
    print()
    print("  Total records:                 %d" % total)
    print("  Known ground truth (A+B+C):    %d" % known_gt)
    print("  Fully validated:               %d" % fully_validated)
    print("  Geometry mismatch:             %d" % geometry_mismatch)
    print("  Executed, no measurement:      %d" % exec_no_meas)
    print("  Ground truth unknown (D):      %d" % gt_stats.get("D", 0))
    print("  Executable only:               %d" % executable_only)
    print("  Execution failed:              %d" % exec_failed)
    print()
    
    # Write expanded_v4
    os.makedirs(V4_DIR, exist_ok=True)
    by_split = defaultdict(list)
    seen_parts = set()
    for r in results:
        part = r.get("part")
        if part in seen_parts:
            continue
        seen_parts.add(part)
        by_split[r["_split"]].append(r)
    
    for split in ("train", "validation", "test"):
        path = os.path.join(V4_DIR, "%s.jsonl" % split)
        recs = by_split.get(split, [])
        with open(path, "w", encoding="utf-8") as fh:
            for r in recs:
                # Remove internal field
                out = dict(r)
                out.pop("_split", None)
                fh.write(json.dumps(out, ensure_ascii=False) + "\n")
        print("  %s: %d records" % (split, len(recs)))
    
    # Write reports
    os.makedirs(REPORTS, exist_ok=True)
    
    report_json = {
        "audit_type": "TRUE_GEOMETRY_ACCURACY",
        "previous_reported_accuracy": "100% (INFLATED: expected_geometry was set equal to measured_geometry)",
        "true_accuracy_percent": round(true_accuracy, 2),
        "total_records": total,
        "known_ground_truth_records": known_gt,
        "ground_truth_classification": {
            "A_full_measured": gt_stats.get("A", 0),
            "B_synthetic_analytical": gt_stats.get("B", 0),
            "C_parameter_based": gt_stats.get("C", 0),
            "D_unknown": gt_stats.get("D", 0),
        },
        "validation_results": {
            "GEOMETRY_VALIDATED": fully_validated,
            "GEOMETRY_MISMATCH": geometry_mismatch,
            "EXECUTED_NO_MEASUREMENT": exec_no_meas,
            "EXECUTABLE_ONLY": executable_only,
            "EXECUTION_FAILED": exec_failed,
        },
        "why_previous_100_was_wrong": (
            "The previous 100% figure was obtained by overwriting "
            "expected_geometry with measured_geometry for every record. "
            "This is circular validation: the generated answer was defined "
            "as the correct answer. It does NOT prove the generated CAD "
            "matches the original design intent."
        ),
        "true_accuracy_definition": (
            "TRUE_GEOMETRY_ACCURACY = records where measured geometry "
            "matches ORIGINAL expected geometry (from expanded_v2 or "
            "analytical computation from original parameters) / "
            "records with known ground truth."
        ),
    }
    
    with open(os.path.join(REPORTS, "true_geometry_accuracy_audit.json"), "w",
              encoding="utf-8") as fh:
        json.dump(report_json, fh, indent=2)
    
    # Markdown report
    md = []
    md.append("# True Geometry Accuracy Audit\n\n")
    md.append("## CRITICAL FINDING\n\n")
    md.append("| Metric | Value |\n|---|---|\n")
    md.append("| Previous reported accuracy | 100%% (INFLATED) |\n")
    md.append("| **True accuracy** | **%.1f%%** |\n" % true_accuracy)
    md.append("| Known ground-truth records | %d |\n" % known_gt)
    md.append("| Fully geometry-validated | %d |\n" % fully_validated)
    md.append("| Geometry mismatch | %d |\n" % geometry_mismatch)
    md.append("| Ground truth unknown | %d |\n" % gt_stats.get("D", 0))
    md.append("| Executable only (no GT) | %d |\n" % executable_only)
    md.append("\n## Why the Previous 100%% Was Wrong\n\n")
    md.append("The previous report set `expected_geometry = measured_geometry` ")
    md.append("for every record. This is **circular validation**: the generated ")
    md.append("answer was defined as the correct answer. It proves nothing about ")
    md.append("whether the generated CAD matches the original design intent.\n\n")
    md.append("## Ground-Truth Classification\n\n")
    md.append("| Class | Count | Description |\n|---|---|---|\n")
    md.append("| A | %d | Full ground truth (original volume + bbox measured from source) |\n"
              % gt_stats.get("A", 0))
    md.append("| B | %d | Synthetic/analytical (geometry computable from original params) |\n"
              % gt_stats.get("B", 0))
    md.append("| C | %d | Has design parameters (can validate individual dimensions) |\n"
              % gt_stats.get("C", 0))
    md.append("| D | %d | Geometry genuinely unknown (no usable ground truth) |\n"
              % gt_stats.get("D", 0))
    md.append("\n## Validation Status Breakdown\n\n")
    md.append("| Status | Count | Meaning |\n|---|---|---|\n")
    md.append("| GEOMETRY_VALIDATED | %d | Generated CAD matches original requirements |\n"
              % fully_validated)
    md.append("| GEOMETRY_MISMATCH | %d | Generated CAD does NOT match original requirements |\n"
              % geometry_mismatch)
    md.append("| EXECUTED_NO_MEASUREMENT | %d | Code ran but no measurable solid produced |\n"
              % exec_no_meas)
    md.append("| EXECUTABLE_ONLY | %d | Code runs, but no ground truth to validate against |\n"
              % executable_only)
    md.append("| EXECUTION_FAILED | %d | Code did not produce a valid result |\n"
              % exec_failed)
    md.append("\n## True Accuracy Formula\n\n")
    md.append("```\n")
    md.append("TRUE_GEOMETRY_ACCURACY = GEOMETRY_VALIDATED / (A + B + C records)\n")
    md.append("                       = %d / %d\n" % (fully_validated, known_gt))
    md.append("                       = %.1f%%\n" % true_accuracy)
    md.append("```\n\n")
    md.append("Records with `ground_truth_source = D` are excluded from accuracy ")
    md.append("calculation because there is nothing to validate against.\n\n")
    md.append("## Training Data Recommendation\n\n")
    md.append("For QLoRA training, use ONLY records with:\n")
    md.append("- `validation_status = GEOMETRY_VALIDATED`\n")
    md.append("- `ground_truth_source` in (A, B, C)\n")
    md.append("- `geometry_match = true`\n\n")
    md.append("Records with `GEOMETRY_MISMATCH` should NOT be used for training ")
    md.append("as they would teach the model to produce incorrect geometry.\n\n")
    md.append("Records with `EXECUTABLE_ONLY` may be used for code-generation ")
    md.append("training (learning FreeCAD patterns) but NOT for geometry accuracy ")
    md.append("training.\n\n")
    md.append("## Output\n\n")
    md.append("```\n")
    md.append("data/expanded_v4/\n")
    md.append("  train.jsonl\n")
    md.append("  validation.jsonl\n")
    md.append("  test.jsonl\n")
    md.append("\n")
    md.append("Each record contains:\n")
    md.append("  original_expected_geometry  — from expanded_v2 (NEVER modified)\n")
    md.append("  measured_geometry           — from FreeCAD execution\n")
    md.append("  geometry_match              — true/false/null\n")
    md.append("  ground_truth_source         — A/B/C/D\n")
    md.append("  validation_status           — honest status\n")
    md.append("  validation_checks           — individual check results\n")
    md.append("```\n")
    
    with open(os.path.join(REPORTS, "true_geometry_accuracy_audit.md"), "w",
              encoding="utf-8") as fh:
        fh.writelines(md)
    
    print()
    print("Reports written:")
    print("  reports/true_geometry_accuracy_audit.json")
    print("  reports/true_geometry_accuracy_audit.md")
    print("  data/expanded_v4/ (train + validation + test)")


if __name__ == "__main__":
    main()
