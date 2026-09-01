import sys, os
sys.path.insert(0, r'd:\celidus')
os.chdir(r'd:\celidus')
import FreeCAD as App
import Part
print("FreeCAD OK", flush=True)
from src.validated_cad.executor import execute_and_measure
print("executor OK", flush=True)
print("DONE", flush=True)
