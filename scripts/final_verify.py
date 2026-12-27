import sys, json, os, time
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
sys.stdout.reconfigure(line_buffering=True)

import FreeCAD as App
from src.validated_cad.executor import execute_and_measure
from src.validated_cad.geometry_validator import GeometryValidator
from src.validated_cad.constraints import ConstraintValidator
from src.validated_cad.tolerances import ToleranceConfig
from src.validated_cad.requirements import extract_requirements

IN_PATH = "data/phase10a_generated.jsonl"
OUT_DIR = "data/final_verified"
OUT_PATH = os.path.join(OUT_DIR, "verified.jsonl")
REJECT_PATH = os.path.join(OUT_DIR, "rejected.jsonl")
os.makedirs(OUT_DIR, exist_ok=True)

records = []
for line in open(IN_PATH, encoding="utf-8"):
    line = line.strip()
    if not line:
        continue
    rec = json.loads(line)
    if rec.get("compile_ok") and rec.get("freecad_code"):
        records.append(rec)

print("Executable candidates: %d" % len(records), flush=True)

tol = ToleranceConfig()
stats = Counter()
out_fh = open(OUT_PATH, "w", encoding="utf-8")
rej_fh = open(REJECT_PATH, "w", encoding="utf-8")
t0 = time.time()


def close_all():
    for name in list(App.listDocuments()):
        try:
            App.closeDocument(name)
        except Exception:
            pass


for idx, rec in enumerate(records):
    part = rec.get("part", "unknown_%d" % idx)
    code = rec["freecad_code"]
    close_all()

    reject_reason = None
    measured = None
    geom_dict = None
    cons_dict = None

    try:
        res = execute_and_measure(code)
    except Exception as exc:
        res = None
        reject_reason = "execution_crashed: %s: %s" % (
            type(exc).__name__, str(exc)[:200])

    if res is not None:
        if not res.executed or not res.doc_created or not res.shape_exists:
            reject_reason = "execution_failed: %s: %s" % (
                res.error_type or "unknown", res.message or "no output")
        elif not res.shape_valid or res.solid_count < 1:
            reject_reason = "invalid_shape: solids=%d" % res.solid_count
        else:
            measured = res.measured
            try:
                vrec = json.loads(json.dumps(rec))
                for op in vrec.get("operations") or []:
                    if isinstance(op, dict):
                        for k in ("placement", "parameters"):
                            if not isinstance(op.get(k), (dict, type(None))):
                                op[k] = {}
                requirements, _ = extract_requirements({
                    "instruction": vrec.get("instruction") or "",
                    "parameters": vrec.get("parameters") or {},
                    "operations": vrec.get("operations") or [],
                })
                geom = GeometryValidator(tol, vrec).validate(
                    requirements, measured, vrec.get("expected_geometry"))
                cons = ConstraintValidator(tol, vrec).validate(
                    measured, requirements)
                geom_dict = geom.to_dict()
                cons_dict = cons.to_dict()
                if not geom.all_passed:
                    fails = ["%s: %s" % (c.error_type, c.message)
                             for c in geom.failures]
                    reject_reason = "geometry_failed: " + "; ".join(fails)[:400]
                elif not cons.all_passed:
                    fails = ["%s: %s" % (r.error_type or r.name, r.detail)
                             for r in cons.failures]
                    reject_reason = "constraint_failed: " + "; ".join(fails)[:400]
            except Exception as exc:
                reject_reason = "validation_crashed: %s: %s" % (
                    type(exc).__name__, str(exc)[:200])

    out = {
        "part": part,
        "_split": rec.get("_split"),
        "instruction": rec.get("instruction"),
        "parameters": rec.get("parameters"),
        "operations": rec.get("operations"),
        "sketches": rec.get("sketches"),
        "cad_plan": rec.get("cad_plan"),
        "source": rec.get("source"),
        "difficulty": rec.get("difficulty"),
        "expected_geometry": rec.get("expected_geometry"),
    }

    if reject_reason:
        stats[reject_reason.split(":")[0]] += 1
        out["status"] = reject_reason.split(":")[0]
        out["error"] = reject_reason
        out["executable"] = False
        rej_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
        rej_fh.flush()
    else:
        stats["pass"] += 1
        out["executable"] = True
        out["status"] = "pass"
        out["validation_result"] = "FREECAD_EXECUTED_GEOMETRY_VALIDATED"
        out["freecad_code"] = code
        out["measured_geometry"] = measured
        out["geometry_checks"] = geom_dict
        out["constraint_checks"] = cons_dict
        out_fh.write(json.dumps(out, ensure_ascii=False) + "\n")
        out_fh.flush()

    if (idx + 1) % 50 == 0:
        print("  [%d/%d] pass=%d rejected=%d (%.1fs)" % (
            idx + 1, len(records), stats["pass"],
            (idx + 1) - stats["pass"], time.time() - t0), flush=True)

out_fh.close()
rej_fh.close()

print("", flush=True)
print("=" * 60, flush=True)
print("FINAL VERIFICATION COMPLETE (%.1fs)" % (time.time() - t0), flush=True)
print("=" * 60, flush=True)
for k, v in sorted(stats.items(), key=lambda kv: -kv[1]):
    print("%-22s %d" % (k, v), flush=True)
print("PASS RATE: %d / %d (%.2f%%)" % (
    stats["pass"], len(records),
    100.0 * stats["pass"] / len(records) if records else 0), flush=True)
