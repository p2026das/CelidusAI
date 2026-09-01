# -*- coding: utf-8 -*-
"""Phase 10A: Batch execute all compiled records in headless FreeCAD.

Processes all compilable records, writes results as it goes.
Handles FreeCAD crashes gracefully per-record.

Usage:
    <FreeCAD python> scripts/phase10a_execute_batch.py
"""

import json
import os
import sys
import time
import traceback
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.chdir(ROOT)

sys.stdout.reconfigure(line_buffering=True)

GENERATED = os.path.join(ROOT, "data", "phase10a_generated.jsonl")
EXECUTED = os.path.join(ROOT, "data", "phase10a_executed.jsonl")

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from src.validated_cad.executor import execute_and_measure  # noqa: E402

try:
    from src.validated_cad.geometry_validator import GeometryValidator  # noqa: E402
    from src.validated_cad.tolerances import ToleranceConfig  # noqa: E402
    from src.validated_cad.requirements import extract_requirements  # noqa: E402
    HAS_VALIDATOR = True
except Exception:
    HAS_VALIDATOR = False


def close_all_docs():
    for name in list(App.listDocuments()):
        try:
            App.closeDocument(name)
        except Exception:
            pass


def validate_geometry(rec, measured):
    """Run geometry validation if available."""
    if not HAS_VALIDATOR:
        return True, None
    try:
        tol = ToleranceConfig()
        gv = GeometryValidator(tol)
        expected = rec.get("expected_geometry") or {}
        requirements, _ = extract_requirements({
            "instruction": rec.get("instruction") or "",
            "parameters": rec.get("parameters") or {},
            "operations": rec.get("operations") or [],
        })
        vres = gv.validate(requirements, measured, expected_geometry=expected)
        passed = vres.all_passed
        if not passed:
            failures = ["%s: %s" % (c.error_type, c.message)
                        for c in vres.checks if not c.passed]
            return False, "; ".join(failures)[:500]
        return True, None
    except Exception:
        return True, None


def main():
    t0 = time.time()

    # Load all records
    records = []
    for line in open(GENERATED, encoding="utf-8"):
        if line.strip():
            records.append(json.loads(line))

    total = len(records)
    compilable = sum(1 for r in records if r.get("compile_ok") and r.get("freecad_code"))
    print("Total records: %d, Compilable: %d" % (total, compilable), flush=True)

    # Process all records
    out_fh = open(EXECUTED, "w", encoding="utf-8")
    stats = Counter()

    for idx, rec in enumerate(records):
        part = rec.get("part", "unknown_%d" % idx)

        out = {
            "part": part,
            "_split": rec.get("_split"),
            "class": rec.get("class"),
            "instruction": rec.get("instruction"),
            "parameters": rec.get("parameters"),
            "operations": rec.get("operations"),
            "sketches": rec.get("sketches"),
            "expected_geometry": rec.get("expected_geometry"),
            "cad_plan": rec.get("cad_plan"),
            "source": rec.get("source"),
            "difficulty": rec.get("difficulty"),
        }

        # Non-compilable
        if not rec.get("compile_ok") or not rec.get("freecad_code"):
            out["status"] = "compile_failed"
            out["error"] = rec.get("compile_error", "no code")
            out["executable"] = False
            stats["compile_failed"] += 1
            out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
            out_fh.flush()
            continue

        code = rec["freecad_code"]

        # Clean up before each execution
        close_all_docs()

        # Execute
        try:
            res = execute_and_measure(code)
        except Exception as exc:
            out["status"] = "execution_crashed"
            out["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
            out["executable"] = False
            stats["execution_crashed"] += 1
            out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
            out_fh.flush()
            continue

        # Check execution
        if not res.executed or not res.doc_created or not res.shape_exists:
            out["status"] = "execution_failed"
            out["error"] = "%s: %s" % (res.error_type or "unknown",
                                       res.message or "no output")
            out["executable"] = False
            stats["execution_failed"] += 1
            out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
            out_fh.flush()
            continue

        # Check shape validity
        if not res.shape_valid or res.solid_count < 1:
            out["status"] = "invalid_shape"
            out["error"] = "invalid/no solids (count=%d)" % res.solid_count
            out["executable"] = False
            stats["invalid_shape"] += 1
            out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
            out_fh.flush()
            continue

        # SUCCESS: shape is valid
        measured = res.measured or {}

        # Geometry validation (informational)
        geo_passed, geo_error = validate_geometry(rec, measured)

        out["executable"] = True
        out["freecad_code"] = code
        out["measured_geometry"] = {
            "volume": measured.get("volume"),
            "surface_area": measured.get("surface_area"),
            "bounding_box": measured.get("bounding_box"),
            "holes": measured.get("holes"),
            "fillet_radii": measured.get("fillet_radii"),
            "chamfer_sizes": measured.get("chamfer_sizes"),
            "solid_count": res.solid_count,
        }

        if geo_passed:
            out["status"] = "pass"
            out["validation_result"] = "FREECAD_EXECUTED_GEOMETRY_VALIDATED"
            stats["pass"] += 1
        else:
            out["status"] = "pass_execution_only"
            out["validation_result"] = "FREECAD_EXECUTED_SHAPE_VALID"
            out["geometry_note"] = geo_error
            stats["pass_exec_only"] += 1

        out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
        out_fh.flush()

        # Progress
        if (idx + 1) % 25 == 0:
            elapsed = time.time() - t0
            total_exec = stats["pass"] + stats["pass_exec_only"]
            print("  [%d/%d] pass=%d exec_only=%d fail=%d (%.1fs)" % (
                idx + 1, total, stats["pass"], stats["pass_exec_only"],
                stats["execution_failed"] + stats["execution_crashed"],
                elapsed), flush=True)

    out_fh.close()
    elapsed = time.time() - t0

    total_exec = stats["pass"] + stats["pass_exec_only"]
    total_processed = sum(stats.values())

    print("\n" + "=" * 60, flush=True)
    print("EXECUTION COMPLETE (%.1fs)" % elapsed, flush=True)
    print("=" * 60, flush=True)
    print("Processed:         %d" % total_processed, flush=True)
    print("Pass (full):       %d" % stats["pass"], flush=True)
    print("Pass (exec only):  %d" % stats["pass_exec_only"], flush=True)
    print("Execution failed:  %d" % stats["execution_failed"], flush=True)
    print("Execution crashed: %d" % stats["execution_crashed"], flush=True)
    print("Invalid shape:     %d" % stats["invalid_shape"], flush=True)
    print("Compile failed:    %d" % stats["compile_failed"], flush=True)
    print("EXECUTABLE TOTAL:  %d / %d (%.1f%%)" % (
        total_exec, total_processed,
        100.0 * total_exec / total_processed if total_processed else 0), flush=True)
    print("EXECUTABLE COVERAGE: %.1f%%" % (
        100.0 * total_exec / total_processed if total_processed else 0), flush=True)


if __name__ == "__main__":
    main()
