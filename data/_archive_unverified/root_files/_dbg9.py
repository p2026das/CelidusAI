import sys, os, json
sys.path.insert(0, os.getcwd())
from generators.freecad_generator import generate
import FreeCAD as App, Part
rec=json.loads(open('data/benchmark_v2/_candidates.jsonl',encoding='utf-8').readline())
code=generate(rec)
for name in list(App.listDocuments()): App.closeDocument(name)
ns={"__name__":"__generated__"}
exec(compile(code,"<gen>","exec"),ns)
doc=App.ActiveDocument
for o in doc.Objects:
    if hasattr(o,"Shape") and o.Shape and not o.Shape.isNull():
        s=o.Shape
        print(o.Label, "| type:", type(s).__name__, "| valid:", s.isValid(), "| has COM:", hasattr(s,'CenterOfMass'))
s=doc.Objects[-1].Shape
try:
    com=s.CenterOfMass
    print("COM:", com)
except Exception as e:
    print("COM err:", e)
