# -*- coding: utf-8 -*-
import json
import FreeCAD as App
import Part

rows = [json.loads(l) for l in open('data/phase10a_merged.jsonl', encoding='utf-8')]
rec = next(r for r in rows if r['part'] == '80x80x8cm shower box' and r.get('compile_ok'))
code = rec['code']
ns = {"__name__": "__generated__", "App": App, "Part": Part}
import math
ns["math"] = math
# execute line by line to find the failing line
for ln in code.splitlines():
    if ln.startswith(('import', 'App.ActiveDocument.recompute', 'print(')):
        continue
    if not ln.strip():
        continue
    try:
        exec(compile(ln, '<line>', 'exec'), ns)
    except Exception as e:
        print('FAIL on:', ln[:90])
        print('  ->', type(e).__name__, e)
        break
else:
    print('all lines ok')