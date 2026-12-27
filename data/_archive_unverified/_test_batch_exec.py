
import sys, json, os, io
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import FreeCAD as App
import Part
from src.validated_cad.executor import execute_and_measure

records = []
for line in open(os.path.join(ROOT, "data", "_test_batch_in.jsonl"), encoding="utf-8"):
    if line.strip():
        records.append(json.loads(line))

results = []
old_stdout = sys.stdout
sys.stdout = io.StringIO()
try:
    for rec in records:
        part = rec.get("part")
        for name in list(App.listDocuments()):
            try: App.closeDocument(name)
            except: pass
        try:
            res = execute_and_measure(rec["freecad_code"])
            if res.executed and res.shape_valid and res.solid_count >= 1:
                results.append({"part": part, "status": "pass", "executable": True,
                    "volume": res.measured.get("volume") if res.measured else None})
            else:
                results.append({"part": part, "status": "fail", "executable": False,
                    "error": str(res.error_type)})
        except Exception as e:
            results.append({"part": part, "status": "crash", "executable": False,
                "error": str(e)[:100]})
finally:
    sys.stdout = old_stdout

with open(os.path.join(ROOT, "data", "_test_batch_out.jsonl"), "w", encoding="utf-8") as fh:
    for r in results:
        fh.write(json.dumps(r) + "\n")
