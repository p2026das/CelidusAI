import subprocess, json, os, sys, time
ROOT = r"d:\celidus"
sys.path.insert(0, ROOT)
os.chdir(ROOT)

FREECAD = r"D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\bin\python.exe"

# Load first 5 compilable records
records = []
for line in open("data/phase10a_generated.jsonl", encoding="utf-8"):
    r = json.loads(line)
    if r.get("compile_ok") and r.get("freecad_code"):
        records.append(r)
    if len(records) >= 5:
        break

print(f"Testing {len(records)} records")

# Write input
input_path = os.path.join(ROOT, "data", "_test_batch_in.jsonl")
output_path = os.path.join(ROOT, "data", "_test_batch_out.jsonl")
with open(input_path, "w", encoding="utf-8") as fh:
    for r in records:
        fh.write(json.dumps(r, ensure_ascii=False) + "\n")

# Write execution script
exec_script = """
import sys, json, os, io
sys.path.insert(0, r"d:\\celidus")
os.chdir(r"d:\\celidus")
import FreeCAD as App
import Part
from src.validated_cad.executor import execute_and_measure

records = []
for line in open(r"{input}", encoding="utf-8"):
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
                results.append({{"part": part, "status": "pass", "executable": True,
                    "volume": res.measured.get("volume") if res.measured else None}})
            else:
                results.append({{"part": part, "status": "fail", "executable": False,
                    "error": str(res.error_type)}})
        except Exception as e:
            results.append({{"part": part, "status": "crash", "executable": False,
                "error": str(e)[:100]}})
finally:
    sys.stdout = old_stdout

with open(r"{output}", "w", encoding="utf-8") as fh:
    for r in results:
        fh.write(json.dumps(r) + "\\n")
""".format(input=input_path.replace("\\", "\\\\"), output=output_path.replace("\\", "\\\\"))

script_path = os.path.join(ROOT, "data", "_test_batch_exec.py")
with open(script_path, "w", encoding="utf-8") as fh:
    fh.write(exec_script)

# Run
t0 = time.time()
result = subprocess.run([FREECAD, script_path], capture_output=True, text=True, timeout=60, cwd=ROOT)
elapsed = time.time() - t0
print(f"Subprocess: returncode={result.returncode} time={elapsed:.1f}s")
if result.stderr:
    print(f"stderr: {result.stderr[:200]}")

# Read output
if os.path.exists(output_path):
    results = []
    for line in open(output_path):
        if line.strip():
            results.append(json.loads(line))
    print(f"Results: {len(results)}")
    for r in results:
        print(f"  {r['part']}: {r['status']} vol={r.get('volume')}")
else:
    print("NO OUTPUT FILE!")
