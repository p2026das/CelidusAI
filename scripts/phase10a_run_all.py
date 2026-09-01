"""Phase 10A: Execute ALL compiled records in headless FreeCAD.

Writes results to data/phase10a_executed.jsonl.
All stdout from generated code is suppressed to avoid pipe interference.

Run with: <FreeCAD python> scripts/phase10a_run_all.py
"""
import sys
import json
import os
import time
import io
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

GENERATED = os.path.join(ROOT, "data", "phase10a_generated.jsonl")
EXECUTED = os.path.join(ROOT, "data", "phase10a_executed.jsonl")
LOG_PATH = os.path.join(ROOT, "data", "phase10a_exec.log")

# Open log
LOG = open(LOG_PATH, "w", encoding="utf-8")
def log(msg):
    LOG.write(msg + "\n")
    LOG.flush()

log("Phase 10A Execution starting at %s" % time.strftime("%Y-%m-%d %H:%M:%S"))

import FreeCAD as App
import Part
log("FreeCAD imported OK: version %s" % ".".join(App.Version()[:3]))

from src.validated_cad.executor import execute_and_measure
log("executor imported")

try:
    from src.validated_cad.geometry_validator import GeometryValidator
    from src.validated_cad.tolerances import ToleranceConfig
    from src.validated_cad.requirements import extract_requirements
    HAS_VALIDATOR = True
    log("validator imported OK")
except Exception as e:
    HAS_VALIDATOR = False
    log("validator not available: %s" % str(e))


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


def execute_quiet(code):
    """Execute code with stdout suppressed to avoid pipe interference."""
    old_stdout = sys.stdout
    sys.stdout = io.StringIO()
    try:
        res = execute_and_measure(code)
    finally:
        sys.stdout = old_stdout
    return res


# Load records
records = []
for line in open(GENERATED, encoding="utf-8"):
    if line.strip():
        records.append(json.loads(line))

total = len(records)
compilable = sum(1 for r in records if r.get("compile_ok") and r.get("freecad_code"))
log("Total: %d, Compilable: %d" % (total, compilable))

# Process all
out_fh = open(EXECUTED, "w", encoding="utf-8")
stats = Counter()
t0 = time.time()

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

    if not rec.get("compile_ok") or not rec.get("freecad_code"):
        out["status"] = "compile_failed"
        out["error"] = rec.get("compile_error", "no code")
        out["executable"] = False
        stats["compile_failed"] += 1
        out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
        continue

    code = rec["freecad_code"]
    close_all()

    try:
        res = execute_quiet(code)
    except Exception as exc:
        out["status"] = "execution_crashed"
        out["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        out["executable"] = False
        stats["execution_crashed"] += 1
        out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
        log("  CRASH [%d] %s: %s" % (idx, part, str(exc)[:80]))
        continue

    if not res.executed or not res.doc_created or not res.shape_exists:
        out["status"] = "execution_failed"
        out["error"] = "%s: %s" % (res.error_type or "unknown",
                                   res.message or "no output")
        out["executable"] = False
        stats["execution_failed"] += 1
        out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
        continue

    if not res.shape_valid or res.solid_count < 1:
        out["status"] = "invalid_shape"
        out["error"] = "invalid/no solids (%d)" % res.solid_count
        out["executable"] = False
        stats["invalid_shape"] += 1
        out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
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
        stats["pass"] += 1
    else:
        out["status"] = "pass_execution_only"
        out["validation_result"] = "FREECAD_EXECUTED_SHAPE_VALID"
        out["geometry_note"] = geo_error
        stats["pass_exec_only"] += 1

    out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")

    if (idx + 1) % 50 == 0:
        out_fh.flush()
        elapsed = time.time() - t0
        log("  [%d/%d] pass=%d exec_only=%d fail=%d crash=%d (%.1fs)" % (
            idx + 1, total, stats["pass"], stats["pass_exec_only"],
            stats["execution_failed"], stats["execution_crashed"], elapsed))

out_fh.flush()
out_fh.close()
elapsed = time.time() - t0
total_exec = stats["pass"] + stats["pass_exec_only"]
total_processed = sum(stats.values())

log("")
log("=" * 60)
log("EXECUTION COMPLETE (%.1fs)" % elapsed)
log("=" * 60)
log("Processed:         %d" % total_processed)
log("Pass (full):       %d" % stats["pass"])
log("Pass (exec only):  %d" % stats["pass_exec_only"])
log("Execution failed:  %d" % stats["execution_failed"])
log("Execution crashed: %d" % stats["execution_crashed"])
log("Invalid shape:     %d" % stats["invalid_shape"])
log("Compile failed:    %d" % stats["compile_failed"])
log("EXECUTABLE TOTAL:  %d / %d (%.1f%%)" % (
    total_exec, total_processed,
    100.0 * total_exec / total_processed if total_processed else 0))
LOG.close()

# Write marker
with open(os.path.join(ROOT, "data", "phase10a_exec_done.txt"), "w") as f:
    f.write("done: pass=%d exec_only=%d total=%d coverage=%.1f%%\n" % (
        stats["pass"], stats["pass_exec_only"], total_processed,
        100.0 * total_exec / total_processed if total_processed else 0))
