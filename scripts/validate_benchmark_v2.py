# -*- coding: utf-8 -*-
"""Measure, validate and leak-filter benchmark_v2 candidates (Phase C).

Run with FreeCAD's python (real headless execution):
  <freecad>/bin/python.exe scripts/validate_benchmark_v2.py

For every candidate in data/benchmark_v2/_candidates.jsonl:
  1. generate deterministic FreeCAD code with generators/freecad_generator.py
  2. execute headlessly in FreeCAD and measure the produced solid
  3. fill expected_geometry with the MEASURED values (volume, bbox,
     surface_area, center_of_mass)
  4. drop candidates that fail to build a valid solid
Then filter against the expanded training split (instruction / parameters /
op_sequence / part-name overlap = drop), require >= 50 surviving per test
type, and write data/benchmark_v2/test.jsonl plus
reports/benchmark_v2_report.{json,md}.
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from generators.freecad_generator import generate, UnsupportedOperation  # noqa: E402
import leakage_checker as lc  # noqa: E402

CAND = os.path.join(ROOT, "data", "benchmark_v2", "_candidates.jsonl")
OUT = os.path.join(ROOT, "data", "benchmark_v2", "test.jsonl")
REPORT = os.path.join(ROOT, "reports", "benchmark_v2_report")
TRAIN = os.path.join(ROOT, "data", "expanded", "train.jsonl")
MIN_PER_TYPE = 50


def measure(code):
    """Execute generated code headlessly and return measured geometry."""
    import FreeCAD as App
    import Part
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    ns = {"__name__": "__generated__"}
    exec(compile(code, "<generated>", "exec"), ns)
    doc = App.ActiveDocument
    solids = [o for o in doc.Objects
              if hasattr(o, "Shape") and o.Shape and not o.Shape.isNull()]
    if not solids:
        return None
    s = solids[-1].Shape
    if not s.isValid() or not (s.Solids or []):
        return None
    bb = s.BoundBox
    geo = {
        "bounding_box": {
            "xmin": bb.XMin, "ymin": bb.YMin, "zmin": bb.ZMin,
            "xmax": bb.XMax, "ymax": bb.YMax, "zmax": bb.ZMax,
            "length_x": bb.XLength, "length_y": bb.YLength,
            "length_z": bb.ZLength},
        "volume": s.Volume,
        "surface_area": s.Area,
    }
    # Boolean-cut results can be Part.Compound, which has no CenterOfMass
    # attribute in this FreeCAD build; COM stays "unknown" then (never
    # guessed from the bounding box).
    if hasattr(s, "CenterOfMass"):
        com = s.CenterOfMass
        geo["center_of_mass"] = [com.x, com.y, com.z]
    else:
        geo["center_of_mass"] = "unknown"
    return geo


def main():
    cands = [json.loads(l) for l in open(CAND, encoding="utf-8")
             if l.strip()]
    measured, failed = [], []
    for rec in cands:
        try:
            code = generate(rec)
        except UnsupportedOperation as exc:
            failed.append((rec["part"], "unsupported: %s" % exc))
            continue
        try:
            geo = measure(code)
        except Exception as exc:  # noqa: BLE001
            failed.append((rec["part"], "exec error: %s" % str(exc)[:120]))
            continue
        if geo is None:
            failed.append((rec["part"], "no valid solid"))
            continue
        rec["expected_geometry"] = {
            "bounding_box": geo["bounding_box"],
            "volume": geo["volume"],
            "surface_area": geo["surface_area"],
            "center_of_mass": geo["center_of_mass"],
            "feature_count": len(rec.get("operations") or []),
            "hole_count": sum(1 for o in rec.get("operations") or []
                              if o["type"] in ("add_hole", "add_hole_feature")),
        }
        measured.append(rec)

    # ---- leak filter vs expanded train --------------------------------
    train = lc.load_split(TRAIN)
    train_instr = {lc.norm_text(r.get("instruction", "")) for r in train
                   if lc.norm_text(r.get("instruction", ""))}
    train_seq = {json.dumps(lc._op_seq(r), sort_keys=True) for r in train}
    train_parts = {lc.norm_text(r.get("part", "")) for r in train}

    kept, dropped = [], []
    for rec in measured:
        reasons = []
        ins = lc.norm_text(rec.get("instruction", ""))
        if ins and ins in train_instr:
            reasons.append("instruction matches expanded train")
        seq = json.dumps(lc._op_seq(rec), sort_keys=True)
        if seq in train_seq:
            reasons.append("op+param sequence matches expanded train")
        if lc.norm_text(rec.get("part", "")) in train_parts:
            reasons.append("part name matches expanded train")
        if reasons:
            dropped.append((rec["part"], "; ".join(reasons)))
        else:
            kept.append(rec)

    # ---- per-type counts ----------------------------------------------
    from collections import Counter
    kept_type = Counter(r["meta"]["test_type"] for r in kept)
    shortfalls = {t: MIN_PER_TYPE - kept_type[t]
                  for t in ("param", "composition", "operation")
                  if kept_type[t] < MIN_PER_TYPE}

    os.makedirs(os.path.join(ROOT, "data", "benchmark_v2"), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        for r in kept:
            fh.write(json.dumps(r) + "\n")

    # ---- report --------------------------------------------------------
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    rep = {
        "candidates": len(cands),
        "measured_ok": len(measured),
        "execution_failures": failed,
        "leak_dropped": dropped,
        "kept": len(kept),
        "kept_by_type": dict(kept_type),
        "minimum_per_type": MIN_PER_TYPE,
        "shortfalls": shortfalls,
    }
    with open(REPORT + ".json", "w", encoding="utf-8") as fh:
        json.dump(rep, fh, indent=1)
    md = ["# Benchmark_v2 Report (Phase C)\n",
          "\n- Candidates generated: %d\n" % len(cands),
          "- Executed headless FreeCAD, valid solid + measured geometry: %d\n"
          % len(measured),
          "- Dropped as leaks vs expanded train: %d\n" % len(dropped),
          "- **Kept: %d**\n" % len(kept),
          "- Per type: param=%d, composition=%d, operation=%d "
          "(minimum %d each)\n" % (
              kept_type["param"], kept_type["composition"],
              kept_type["operation"], MIN_PER_TYPE),
          "- Shortfalls: %s\n\n" % (shortfalls or "none"),
          "## Execution failures\n\n"]
    if failed:
        for p, why in failed:
            md.append("- `%s`: %s\n" % (p, why))
    else:
        md.append("None.\n")
    md.append("\n## Leak-dropped\n\n")
    if dropped:
        for p, why in dropped:
            md.append("- `%s`: %s\n" % (p, why))
    else:
        md.append("None.\n")
    md.append("\n## Example (first of each type)\n\n")
    for t in ("param", "composition", "operation"):
        ex = next((r for r in kept if r["meta"]["test_type"] == t), None)
        if ex:
            g = ex["expected_geometry"]
            md.append("### %s\n\n- part: `%s`\n- instruction: %s\n"
                      "- ops: %s\n- volume: %.2f mm^3, bbox %.1f x %.1f x "
                      "%.1f mm\n\n" % (
                          t, ex["part"], ex["instruction"],
                          [o["type"] for o in ex["operations"]],
                          g["volume"], g["bounding_box"]["length_x"],
                          g["bounding_box"]["length_y"],
                          g["bounding_box"]["length_z"]))
    with open(REPORT + ".md", "w", encoding="utf-8") as fh:
        fh.writelines(md)

    print("kept:", len(kept), dict(kept_type), "| shortfalls:", shortfalls)
    print("wrote data/benchmark_v2/test.jsonl and reports/benchmark_v2_report.*")
    return rep


if __name__ == "__main__":
    main()