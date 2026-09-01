# -*- coding: utf-8 -*-
"""Audit stage 4: re-execute every expanded_v3 freecad_code headlessly and
measure the produced geometry fresh - independent of any earlier pipeline
state or expected_geometry alignment.

Run under FreeCAD python:
  <freecad>/bin/python.exe scripts/audit_stage4_execute_generated.py

Output (incremental): data/audit/generated_measured.jsonl
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import FreeCAD as App  # noqa: E402  (verify interpreter)
from src.validated_cad.executor import execute_and_measure  # noqa: E402

V3_DIR = os.path.join(ROOT, "data", "expanded_v3")
OUT_PATH = os.path.join(ROOT, "data", "audit", "generated_measured.jsonl")


def main():
    recs = []
    for split in ("train", "validation", "test"):
        p = os.path.join(V3_DIR, "%s.jsonl" % split)
        for line in open(p, encoding="utf-8"):
            if line.strip():
                r = json.loads(line)
                r["_split"] = split
                recs.append(r)

    done = set()
    if os.path.exists(OUT_PATH):
        for line in open(OUT_PATH, encoding="utf-8"):
            if line.strip():
                try:
                    done.add(json.loads(line)["part"])
                except Exception:  # noqa: BLE001
                    pass

    fh = open(OUT_PATH, "a", encoding="utf-8")
    t0 = time.time()
    stats = {}
    n = 0
    for r in recs:
        part = r["part"]
        if part in done:
            continue
        n += 1
        out = {"part": part, "split": r["_split"]}
        try:
            res = execute_and_measure(r.get("freecad_code") or "")
            out["executed"] = res.executed
            out["error_type"] = res.error_type
            out["message"] = res.message[:300]
            out["shape_valid"] = res.shape_valid
            out["solid_count"] = res.solid_count
            if res.ok:
                mg = dict(res.measured)
                mg["solid_count"] = res.solid_count
                out["measured_geometry"] = mg
                st = "valid_solid"
            else:
                st = res.error_type or "failed"
        except Exception as exc:  # noqa: BLE001
            st = "crash"
            out["executed"] = False
            out["error_type"] = "crash"
            out["message"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        out["status"] = st
        stats[st] = stats.get(st, 0) + 1
        fh.write(json.dumps(out, ensure_ascii=False) + "\n")
        fh.flush()
        if n % 100 == 0:
            print("[%d] %.1fs %s" % (n, time.time() - t0, stats), flush=True)
    fh.close()
    print("DONE", stats)


if __name__ == "__main__":
    main()
