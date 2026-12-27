import os, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
import celidusai_paths
FC_PYTHON = celidusai_paths.find_freecad_python()
if not FC_PYTHON:
    raise SystemExit("FreeCAD Python not found; set FREECAD_PYTHON or FREECAD_EXE")
result = subprocess.run(
    [FC_PYTHON, "-c", "import FreeCAD; print('FC OK')"],
    capture_output=True, text=True, timeout=30
)
print("returncode:", result.returncode)
print("stdout:", repr(result.stdout))
print("stderr:", repr(result.stderr[:200] if result.stderr else ""))
