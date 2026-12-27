import sys, os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import FreeCAD as App
import Part
print("FreeCAD OK", flush=True)
from src.validated_cad.executor import execute_and_measure
print("executor OK", flush=True)
print("DONE", flush=True)
