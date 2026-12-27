# -*- coding: utf-8 -*-
"""Merge expanded_proven (FreeCAD, 59) + build123d_clean (build123d, 38) into a
single 100%-verified training corpus: data/verified_combined/.

Both libraries are kept; each record carries cad_library + its code field
(build123d_code for build123d, freecad_code for FreeCAD). Splits are merged
per-split so train/val/test line up.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROVEN = os.path.join(ROOT, "data", "expanded_proven")
B123D = os.path.join(ROOT, "data", "build123d_clean")
OUT = os.path.join(ROOT, "data", "verified_combined")
SPLITS = ("train", "validation", "test")


def load(path):
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def main():
    os.makedirs(OUT, exist_ok=True)
    totals = {}
    for split in SPLITS:
        recs = []
        for r in load(os.path.join(PROVEN, "%s.jsonl" % split)):
            r.setdefault("cad_library", "freecad")
            r.setdefault("build123d_code", "")
            recs.append(r)
        for r in load(os.path.join(B123D, "%s.jsonl" % split)):
            r.setdefault("cad_library", "build123d")
            r.setdefault("freecad_code", "")
            recs.append(r)
        outp = os.path.join(OUT, "%s.jsonl" % split)
        with open(outp, "w", encoding="utf-8") as fh:
            for r in recs:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        by_lib = {}
        for r in recs:
            by_lib[r.get("cad_library")] = by_lib.get(r.get("cad_library"), 0) + 1
        totals[split] = (len(recs), by_lib)
        print("  %-10s %d  %s" % (split, len(recs), by_lib))
    tot = sum(t[0] for t in totals.values())
    print("\n=== verified_combined (100%% ground-truth-verified) ===")
    print("Total: %d records (FreeCAD proven + build123d verified)" % tot)
    print("Wrote: %s" % OUT)


if __name__ == "__main__":
    main()
