import sys, json, os
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
sys.stdout.reconfigure(line_buffering=True)

import FreeCAD as App
from generators.freecad_generator import generate
from src.validated_cad.executor import execute_and_measure
from src.validated_cad.geometry_validator import GeometryValidator
from src.validated_cad.constraints import ConstraintValidator
from src.validated_cad.tolerances import ToleranceConfig
from src.validated_cad.requirements import extract_requirements

tol = ToleranceConfig()
stats = Counter()

for split in ("train", "validation", "test"):
    path = "data/final_verified/%s.jsonl" % split
    kept = []
    for line in open(path, encoding="utf-8"):
        if not line.strip():
            continue
        rec = json.loads(line)
        try:
            code = generate(rec)
        except Exception as exc:
            stats["compile_failed"] += 1
            print("DROP (compile) %s: %s" % (rec["part"], str(exc)[:100]),
                  flush=True)
            continue
        if code == rec.get("freecad_code"):
            kept.append(rec)
            continue

        for name in list(App.listDocuments()):
            try:
                App.closeDocument(name)
            except Exception:
                pass
        try:
            res = execute_and_measure(code)
        except Exception as exc:
            stats["exec_crash"] += 1
            print("DROP (crash) %s: %s" % (rec["part"], str(exc)[:100]),
                  flush=True)
            continue
        if not res.executed or not res.doc_created or not res.shape_exists \
                or not res.shape_valid or res.solid_count < 1:
            stats["exec_failed"] += 1
            print("DROP (exec) %s: %s" % (rec["part"], res.error_type),
                  flush=True)
            continue
        try:
            vrec = json.loads(json.dumps(rec))
            for op in vrec.get("operations") or []:
                if isinstance(op, dict):
                    for k in ("placement", "parameters"):
                        if not isinstance(op.get(k), (dict, type(None))):
                            op[k] = {}
            reqs, _ = extract_requirements({
                "instruction": vrec.get("instruction") or "",
                "parameters": vrec.get("parameters") or {},
                "operations": vrec.get("operations") or [],
            })
            geom = GeometryValidator(tol, vrec).validate(
                reqs, res.measured, vrec.get("expected_geometry"))
            cons = ConstraintValidator(tol, vrec).validate(res.measured, reqs)
        except Exception as exc:
            stats["val_crash"] += 1
            print("DROP (val) %s: %s" % (rec["part"], str(exc)[:100]),
                  flush=True)
            continue
        if not geom.all_passed or not cons.all_passed:
            stats["val_failed"] += 1
            fails = [c.error_type for c in geom.failures] + \
                    [r.error_type or r.name for r in cons.failures]
            print("DROP (validation) %s: %s" % (rec["part"], fails),
                  flush=True)
            continue
        rec["freecad_code"] = code
        rec["measured_geometry"] = res.measured
        rec["geometry_checks"] = geom.to_dict()
        rec["constraint_checks"] = cons.to_dict()
        kept.append(rec)
        stats["revalidated_pass"] += 1
        print("REVALIDATED %s" % rec["part"], flush=True)

    with open(path, "w", encoding="utf-8") as f:
        for rec in kept:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("%s: %d kept" % (path, len(kept)), flush=True)

print(dict(stats), flush=True)
