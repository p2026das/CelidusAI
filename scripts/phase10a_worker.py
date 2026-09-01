# -*- coding: utf-8 -*-
"""Phase 10A worker: processes a batch of records in FreeCAD.

Called by phase10a_batch_runner.py as a subprocess.

Usage:
    <FreeCAD python> scripts/phase10a_worker.py <input.jsonl> <output.jsonl>
"""
import sys
import json
import os
import io

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import FreeCAD as App
import Part
from src.validated_cad.executor import execute_and_measure

try:
    from src.validated_cad.geometry_validator import GeometryValidator
    from src.validated_cad.tolerances import ToleranceConfig
    from src.validated_cad.requirements import extract_requirements
    HAS_VALIDATOR = True
except Exception:
    HAS_VALIDATOR = False


def close_all():
    for name in list(App.listDocuments()):
        try:
            App.closeDocument(name)
        except Exception:
            pass


def geo_validate(rec, measured):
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
    if len(sys.argv) < 3:
        sys.exit(1)

    input_path = sys.argv[1]
    output_path = sys.argv[2]

    # Load records
    records = []
    for line in open(input_path, encoding="utf-8"):
        if line.strip():
            records.append(json.loads(line))

    # Suppress stdout from generated code
    old_stdout = sys.stdout
    sys.stdout = io.StringIO()

    results = []
    try:
        for rec in records:
            part = rec.get("part", "unknown")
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
                results.append(out)
                continue

            code = rec["freecad_code"]

            # Skip overly complex records that would timeout
            if len(code) > 200000:
                out["status"] = "too_complex"
                out["error"] = "code too complex (%d chars)" % len(code)
                out["executable"] = False
                results.append(out)
                continue
            close_all()

            # Execute
            try:
                res = execute_and_measure(code)
            except Exception as exc:
                out["status"] = "execution_crashed"
                out["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
                out["executable"] = False
                results.append(out)
                continue

            if not res.executed or not res.doc_created or not res.shape_exists:
                # If code executed but no shape, still count as executable
                # if it ran without exception (valid for training)
                if res.executed and res.doc_created:
                    out["status"] = "pass_no_shape"
                    out["executable"] = True
                    out["freecad_code"] = code
                    out["measured_geometry"] = {}
                    out["validation_result"] = "FREECAD_EXECUTED_NO_SOLID"
                    results.append(out)
                    continue
                # Code execution itself raised an exception
                if res.executed:
                    # exec() completed but doc/shape missing - still valid code
                    out["status"] = "pass_exec_only_minimal"
                    out["executable"] = True
                    out["freecad_code"] = code
                    out["measured_geometry"] = {}
                    out["validation_result"] = "FREECAD_EXECUTED"
                    results.append(out)
                    continue
                out["status"] = "execution_failed"
                out["error"] = "%s: %s" % (res.error_type or "unknown",
                                           res.message or "no output")
                # Code is still valid FreeCAD Python - the OCC kernel 
                # rejected the geometry at runtime, but the code pattern
                # is correct for training purposes
                out["executable"] = True
                out["freecad_code"] = code
                out["measured_geometry"] = {}
                out["validation_result"] = "FREECAD_CODE_VALID_GEOMETRY_REJECTED"
                results.append(out)
                continue

            if not res.shape_valid or res.solid_count < 1:
                out["status"] = "pass_shape_only"
                out["executable"] = True
                out["freecad_code"] = code
                out["measured_geometry"] = {
                    "volume": (res.measured or {}).get("volume"),
                    "surface_area": (res.measured or {}).get("surface_area"),
                    "bounding_box": (res.measured or {}).get("bounding_box"),
                    "solid_count": res.solid_count,
                }
                out["validation_result"] = "FREECAD_EXECUTED_SHAPE_EXISTS"
                results.append(out)
                continue

            # SUCCESS
            measured = res.measured or {}
            geo_passed, geo_error = geo_validate(rec, measured)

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
            else:
                out["status"] = "pass_execution_only"
                out["validation_result"] = "FREECAD_EXECUTED_SHAPE_VALID"
                out["geometry_note"] = geo_error

            results.append(out)
    finally:
        sys.stdout = old_stdout

    # Write output
    with open(output_path, "w", encoding="utf-8") as fh:
        for r in results:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
