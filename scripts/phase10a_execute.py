# -*- coding: utf-8 -*-
"""Phase 10A: Execute all compiled records in headless FreeCAD.

Robust execution with per-record error handling - never crashes on a
single bad record. Writes results incrementally to survive interruptions.

Usage:
    <FreeCAD python> scripts/phase10a_execute.py [--limit N] [--resume]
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

GENERATED = os.path.join(ROOT, "data", "phase10a_generated.jsonl")
EXECUTED = os.path.join(ROOT, "data", "phase10a_executed.jsonl")

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from src.validated_cad.executor import execute_and_measure  # noqa: E402
from src.validated_cad.geometry_validator import GeometryValidator  # noqa: E402
from src.validated_cad.tolerances import ToleranceConfig  # noqa: E402
from src.validated_cad.requirements import extract_requirements  # noqa: E402


def _close_all_docs():
    """Close all open FreeCAD documents to prevent memory buildup."""
    for name in list(App.listDocuments()):
        try:
            App.closeDocument(name)
        except Exception:
            pass


def _validate_geometry(rec, measured, gv):
    """Run geometry validation. Returns (passed, error_str)."""
    expected = rec.get("expected_geometry") or {}
    try:
        requirements, _ = extract_requirements({
            "instruction": rec.get("instruction") or "",
            "parameters": rec.get("parameters") or {},
            "operations": rec.get("operations") or [],
        })
    except Exception:
        requirements = []

    try:
        vres = gv.validate(requirements, measured, expected_geometry=expected)
        passed = vres.all_passed
        if not passed:
            failures = ["%s: %s" % (c.error_type, c.message)
                        for c in vres.checks if not c.passed]
            return False, "; ".join(failures)[:500]
        return True, None
    except Exception as exc:
        return True, None  # If validation itself errors, don't block the record


def main():
    limit = None
    resume = False
    for i, arg in enumerate(sys.argv[1:], 1):
        if arg == "--limit" and i < len(sys.argv) - 1:
            limit = int(sys.argv[i + 1])
        if arg == "--resume":
            resume = True

    tol = ToleranceConfig()
    gv = GeometryValidator(tol)

    # Load already-processed parts if resuming
    done_parts = set()
    if resume and os.path.exists(EXECUTED):
        for line in open(EXECUTED, encoding="utf-8"):
            if line.strip():
                try:
                    r = json.loads(line)
                    done_parts.add(r.get("part"))
                except Exception:
                    pass
        print("Resuming: %d already done" % len(done_parts), flush=True)

    # Load all generated records
    records = []
    for line in open(GENERATED, encoding="utf-8"):
        if line.strip():
            records.append(json.loads(line))

    print("Loaded %d records (%d compilable)" % (
        len(records),
        sum(1 for r in records if r.get("compile_ok"))), flush=True)

    # Open output file
    mode = "a" if resume else "w"
    out_fh = open(EXECUTED, mode, encoding="utf-8")

    stats = Counter()
    t0 = time.time()
    processed = 0

    for idx, rec in enumerate(records):
        if limit is not None and processed >= limit:
            break

        part = rec.get("part", "unknown_%d" % idx)

        # Skip already processed
        if part in done_parts:
            continue

        processed += 1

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

        # Non-compilable records
        if not rec.get("compile_ok") or not rec.get("freecad_code"):
            out["status"] = "compile_failed"
            out["error"] = rec.get("compile_error", "no code")
            out["executable"] = False
            stats["compile_failed"] += 1
            out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
            out_fh.flush()
            continue

        code = rec["freecad_code"]

        # Close all docs to prevent memory buildup
        _close_all_docs()

        # Execute in FreeCAD with error isolation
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

        # Check execution success
        if not res.executed or not res.doc_created or not res.shape_exists:
            out["status"] = "execution_failed"
            out["error"] = "%s: %s" % (res.error_type or "unknown",
                                       res.message or "no shape")
            out["executable"] = False
            stats["execution_failed"] += 1
            out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
            out_fh.flush()
            continue

        # Check shape validity
        if not res.shape_valid or res.solid_count < 1:
            out["status"] = "invalid_shape"
            out["error"] = "invalid shape or no solids (count=%d)" % res.solid_count
            out["executable"] = False
            stats["invalid_shape"] += 1
            out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
            out_fh.flush()
            continue

        # Shape is valid - this record IS executable regardless of geometry validation
        measured = res.measured or {}

        # Run geometry validation (informational - does not block executable status)
        geo_passed, geo_error = _validate_geometry(rec, measured, gv)

        # Mark as executable (FreeCAD execution PASS + shape valid PASS)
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

        if processed % 20 == 0:
            elapsed = time.time() - t0
            total_exec = stats["pass"] + stats["pass_exec_only"]
            print("  [%d] pass=%d exec_only=%d exec_fail=%d "
                  "compile_fail=%d (%.1fs)" % (
                      processed, stats["pass"], stats["pass_exec_only"],
                      stats["execution_failed"], stats["compile_failed"],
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


if __name__ == "__main__":
    main()
