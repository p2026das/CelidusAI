# -*- coding: utf-8 -*-
"""Run under FreeCAD python: process merged records one at a time in a fresh
subprocess-free way but with a hard per-record timeout via faulthandler.
Prints progress per record to find hangs."""

import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import faulthandler
import FreeCAD as App
import Part

faulthandler.dump_traceback_later(90, exit=True)

MERGED = os.path.join(ROOT, "data", "phase10a_merged.jsonl")

rows = [json.loads(l) for l in open(MERGED, encoding="utf-8")]
limit = int(sys.argv[1]) if len(sys.argv) > 1 else 10
start = int(sys.argv[2]) if len(sys.argv) > 2 else 0
for idx in range(start, min(start + limit, len(rows))):
    rec = rows[idx]
    if not rec.get("compile_ok") or not rec.get("code"):
        continue
    print("REC %d %s ..." % (idx, rec.get("part")), flush=True)
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    ns = {"__name__": "__generated__", "App": App, "Part": Part,
          "math": __import__("math")}
    t0 = time.time()
    try:
        exec(compile(rec["code"], "<g>", "exec"), ns)
        print("  ok in %.1fs" % (time.time() - t0), flush=True)
    except Exception as e:
        print("  fail %.1fs %s: %s" % (time.time() - t0, type(e).__name__, str(e)[:80]), flush=True)
print("DONE", flush=True)