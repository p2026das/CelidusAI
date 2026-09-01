# -*- coding: utf-8 -*-
"""Phase 10A: execute + validate merged records under FreeCAD.

Runs the deterministic compiler output for every compiled merged record
through the real validated_cad pipeline (compile -> execute -> geometry
validation -> constraint validation, with repairs). A record is executable
only when the pipeline PASSes.

Usage:
    <FreeCAD python> scripts/phase10a_validate.py [--limit N]
"""

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DEFAULT_MERGED = os.path.join(ROOT, "data", "phase10a_merged.jsonl")
OUT = os.path.join(ROOT, "data", "phase10a_validated.jsonl")

import FreeCAD  # noqa: E402

from src.validated_cad.compiler import compile_ir  # noqa: E402
from src.validated_cad.executor import execute_and_measure  # noqa: E402
from src.validated_cad.geometry_validator import GeometryValidator  # noqa: E402
from src.validated_cad.tolerances import ToleranceConfig  # noqa: E402
from src.validated_cad.requirements import extract_requirements  # noqa: E402


def main():
    limit = None
    if len(sys.argv) > 1 and sys.argv[1] == "--limit":
        limit = int(sys.argv[2])
    tol = ToleranceConfig()
    gv = GeometryValidator(tol)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    out_fh = open(OUT, "w", encoding="utf-8")
    rows = []
    stats = {"pass": 0, "compile_fail": 0, "exec_fail": 0,
             "geometry_fail": 0, "total": 0}
    t0 = time.time()

    def emit(out):
        out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
        out_fh.flush()
    for idx, line in enumerate(open(DEFAULT_MERGED, encoding="utf-8")):
        if limit is not None and idx >= limit:
            break
        rec = json.loads(line)
        stats["total"] += 1
        out = {"part": rec.get("part"), "_split": rec.get("_split"),
               "merged": rec}
        if not rec.get("compile_ok") or not rec.get("code"):
            out["status"] = "compile_failed"
            out["error"] = rec.get("compile_error")
            stats["compile_fail"] += 1
            emit(out)
            continue
        # requirements from the instruction + ground-truth params/ops
        requirements, _ = extract_requirements({
            "instruction": rec.get("instruction") or rec.get("nl_source") or "",
            "parameters": rec.get("parameters") or {},
            "operations": rec.get("operations") or [],
        })
        res = execute_and_measure(rec["code"])
        if not res.executed or not res.shape_valid or not res.doc_created:
            out["status"] = "execution_failed"
            out["error"] = "%s: %s" % (res.error_type, res.message)
            stats["exec_fail"] += 1
            emit(out)
            continue
        expected = rec.get("expected_geometry")
        measured = res.measured or {}
        vres = gv.validate(requirements, measured, expected_geometry=expected)
        passed = vres.all_passed
        out["status"] = "pass" if passed else "geometry_failed"
        out["error"] = None if passed else "; ".join(
            "%s: %s" % (c.error_type, c.message) for c in vres.checks
            if not c.passed)[:300]
        out["measured"] = {k: v for k, v in measured.items()
                           if k in ("volume", "surface_area",
                                    "bounding_box")}
        stats["pass" if passed else "geometry_fail"] += 1
        emit(out)
        if (idx + 1) % 25 == 0:
            print("  ...%d total pass=%d execfail=%d geomfail=%d (%.1fs)"
                  % (idx + 1, stats["pass"], stats["exec_fail"],
                     stats["geometry_fail"], time.time() - t0), flush=True)
    out_fh.close()
    print("VALIDATED: pass=%d compile_fail=%d exec_fail=%d geom_fail=%d"
          % (stats["pass"], stats["compile_fail"], stats["exec_fail"],
             stats["geometry_fail"]), flush=True)
    print("of %d merged; %.1fs" % (stats["total"], time.time() - t0),
          flush=True)


if __name__ == "__main__":
    main()