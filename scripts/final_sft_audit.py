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
examples = []
for line in open("celidusai_ir_training.jsonl", encoding="utf-8"):
    if line.strip():
        examples.append(json.loads(line))

print("Training examples: %d" % len(examples), flush=True)

for idx, ex in enumerate(examples):
    msgs = {m["role"]: m["content"] for m in ex["messages"]}
    label = (msgs.get("user") or "")[:50]
    try:
        ir = json.loads(msgs["assistant"])
    except Exception as exc:
        stats["bad_ir_json"] += 1
        print("FAIL bad IR json: %s (%s)" % (label, str(exc)[:60]), flush=True)
        continue
    for name in list(App.listDocuments()):
        try:
            App.closeDocument(name)
        except Exception:
            pass
    try:
        code = generate(ir)
    except Exception as exc:
        stats["compile_failed"] += 1
        print("FAIL compile: %s (%s)" % (label, str(exc)[:80]), flush=True)
        continue
    try:
        res = execute_and_measure(code)
    except Exception as exc:
        stats["exec_crash"] += 1
        print("FAIL crash: %s (%s)" % (label, str(exc)[:80]), flush=True)
        continue
    if not res.executed or not res.doc_created or not res.shape_exists \
            or not res.shape_valid or res.solid_count < 1:
        stats["exec_failed"] += 1
        print("FAIL exec: %s (%s)" % (label, res.error_type), flush=True)
        continue
    try:
        vrec = json.loads(json.dumps(ir))
        for op in vrec.get("operations") or []:
            if isinstance(op, dict):
                for k in ("placement", "parameters"):
                    if not isinstance(op.get(k), (dict, type(None))):
                        op[k] = {}
        reqs, _ = extract_requirements({
            "instruction": msgs.get("user") or "",
            "parameters": vrec.get("parameters") or {},
            "operations": vrec.get("operations") or [],
        })
        geom = GeometryValidator(tol, vrec).validate(
            reqs, res.measured, vrec.get("expected_geometry"))
        cons = ConstraintValidator(tol, vrec).validate(res.measured, reqs)
    except Exception as exc:
        stats["val_crash"] += 1
        print("FAIL val crash: %s (%s)" % (label, str(exc)[:80]), flush=True)
        continue
    if not geom.all_passed or not cons.all_passed:
        stats["val_failed"] += 1
        fails = [c.error_type for c in geom.failures] + \
                [r.error_type or r.name for r in cons.failures]
        print("FAIL validation: %s (%s)" % (label, fails), flush=True)
        continue
    stats["pass"] += 1
    if (idx + 1) % 100 == 0:
        print("  [%d/%d] pass=%d" % (idx + 1, len(examples), stats["pass"]),
              flush=True)

print("", flush=True)
print("=" * 60, flush=True)
print("SFT END-TO-END AUDIT", flush=True)
print("=" * 60, flush=True)
for k, v in sorted(stats.items(), key=lambda kv: -kv[1]):
    print("%-16s %d" % (k, v), flush=True)
total = len(examples)
print("PASS: %d / %d (%.2f%%)" % (stats["pass"], total,
                                   100.0 * stats["pass"] / total), flush=True)
