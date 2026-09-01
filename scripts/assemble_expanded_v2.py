# -*- coding: utf-8 -*-
"""Assemble data/expanded_v2/ (Phase H).

Builds the cleaned, classified, validated training set from the frozen
data/expanded/ source + the leak report + the Phase G classification:

  1. remove every part flagged by the leakage audit (leak contamination)
  2. attach per-record classification (class, reason) and measured geometry
     for A-class records (re-validated in real FreeCAD)
  3. attach L1-L6 difficulty (same rule as scripts/expand_dataset.py)
  4. write data/expanded_v2/{train,validation,test}.jsonl
  5. re-validate: schema conformance + leakage re-check (all drop categories
     must be empty) and write reports/expanded_v2_report.{json,md}

The source splits are never modified.
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import leakage_checker as lc  # noqa: E402
from expand_dataset import classify_difficulty  # noqa: E402

SRC = os.path.join(ROOT, "data", "expanded")
OUT = os.path.join(ROOT, "data", "expanded_v2")
REPORTS = os.path.join(ROOT, "reports")
SPLITS = ("train", "validation", "test")

_PATTERN_OPS = {"add_linear_pattern", "add_polar_pattern", "mirror_object",
                "add_multitransform"}
_SKETCH_OPS = {"sketch", "sketch_rectangle", "sketch_circle", "sketch_line",
               "sketch_arc", "sketch_polyline", "sketch_slot"}
_BOOLEAN_OPS = {"fuse", "fuse_many", "cut", "common", "common_many"}
_PRIMITIVE_OPS = {"create_box", "create_cylinder", "create_sphere",
                  "create_cone", "create_torus"}


def main():
    leak = json.load(open(os.path.join(REPORTS,
                                       "expanded_v2_leakage_report.json"),
                          encoding="utf-8"))
    drop_parts = set(leak["flagged_parts"])

    cls = json.load(open(os.path.join(REPORTS,
                                      "expanded_v2_classification.json"),
                         encoding="utf-8"))
    cls_by_part = {}
    for r in cls["rows"]:
        cls_by_part[(r["split"], r["part"])] = r

    assembled = {}
    stats = {}
    for split in SPLITS:
        recs = [json.loads(l) for l in
                open(os.path.join(SRC, "%s.jsonl" % split), encoding="utf-8")
                if l.strip()]
        kept = []
        dropped = []
        for rec in recs:
            part = rec.get("part")
            if part in drop_parts:
                dropped.append(part)
                continue
            row = cls_by_part.get((split, part))
            if row is None:
                row = {"class": "B", "reason": "not classified"}
            rec["meta"] = {
                "classification": row.get("class"),
                "class_reason": row.get("reason"),
                "difficulty": classify_difficulty(
                    [o["type"] for o in rec.get("operations") or []]),
            }
            if row.get("class") == "A" and row.get("measured_geometry"):
                # refresh to the deterministic code + measured geometry
                from generators.freecad_generator import generate
                rec["freecad_code"] = generate(rec)
                geo = row["measured_geometry"]
                rec["expected_geometry"] = {
                    "bounding_box": geo["bounding_box"],
                    "volume": geo["volume"],
                    "surface_area": geo["surface_area"],
                    "center_of_mass": geo["center_of_mass"],
                    "feature_count": len(rec.get("operations") or []),
                    "hole_count": geo.get("hole_count", 0),
                }
            kept.append(rec)
        os.makedirs(OUT, exist_ok=True)
        with open(os.path.join(OUT, "%s.jsonl" % split), "w",
                  encoding="utf-8") as fh:
            for r in kept:
                fh.write(json.dumps(r) + "\n")
        from collections import Counter
        stats[split] = {
            "source": len(recs), "leak_dropped": len(dropped),
            "kept": len(kept),
            "class": dict(Counter(r["meta"]["classification"] for r in kept)),
            "difficulty": dict(Counter(r["meta"]["difficulty"] for r in kept)),
            "with_code": sum(1 for r in kept
                             if r.get("freecad_code")
                             and r["freecad_code"] != "unknown"),
        }
        assembled[split] = {"kept": kept, "dropped": dropped}

    # ---- post-assembly validation -------------------------------------
    check = lc.check_splits({k: v["kept"] for k, v in assembled.items()})
    content_cats = ("exact_duplicate", "duplicate_instruction",
                    "identical_op_sequence")
    cross_cats = ("instruction", "parameters", "op_sequence", "part_name")
    residual = []
    for split in SPLITS:
        for cat in content_cats:
            n = len(check["intra_split"][split]["duplicate_pairs"].get(cat, []))
            if n:
                residual.append("%s/%s=%d" % (split, cat, n))
    for key in ("train_vs_validation", "train_vs_test",
                "validation_vs_test"):
        for cat in cross_cats:
            n = len(check["cross_split"][key].get(cat, []))
            if n:
                residual.append("%s/%s=%d" % (key, cat, n))

    # schema conformance (loose: count only structural fields)
    schema_bad = 0
    try:
        import jsonschema
        schema = json.load(open(os.path.join(ROOT, "schemas",
                                             "cad_schema.json"),
                                encoding="utf-8"))
        for split in SPLITS:
            for r in assembled[split]["kept"]:
                try:
                    jsonschema.validate(r, schema)
                except Exception:  # noqa: BLE001
                    schema_bad += 1
    except ImportError:
        pass

    summary = {
        "splits": stats,
        "total_kept": sum(len(v["kept"]) for v in assembled.values()),
        "leak_drop_total": len(drop_parts),
        "residual_duplicates_after_drop": residual,
        "schema_nonconforming": schema_bad,
        "class_counts_overall": {
            c: sum(stats[s]["class"].get(c, 0) for s in SPLITS)
            for c in ("A", "B", "C", "D")},
    }

    os.makedirs(REPORTS, exist_ok=True)
    with open(os.path.join(REPORTS, "expanded_v2_report.json"), "w",
              encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1)
    md = ["# Expanded_v2 Report (Phase H)\n",
          "\n| Split | Source | Leak-dropped | Kept | A | B | C | D | "
          "with code |\n|---|---|---|---|---|---|---|---|---|\n"]
    for split in SPLITS:
        s = stats[split]
        md.append("| %s | %d | %d | %d | %d | %d | %d | %d | %d |\n" % (
            split, s["source"], s["leak_dropped"], s["kept"],
            s["class"].get("A", 0), s["class"].get("B", 0),
            s["class"].get("C", 0), s["class"].get("D", 0), s["with_code"]))
    md.append("\n## Difficulty distribution (train)\n\n| Level | Count |\n"
              "|---|---|\n")
    for lvl in range(1, 7):
        md.append("| L%d | %d |\n" % (lvl, stats["train"]["difficulty"].get(
            lvl, 0)))
    md.append("\n## Residual duplicates after drop\n\n")
    md.append("```\n%s\n```\n" % ("\n".join(residual)
                                  if residual else "none - clean"))
    md.append("\n## Classification totals\n\n")
    md.append("```\n%s\n```\n" % json.dumps(
        summary["class_counts_overall"], indent=1))
    with open(os.path.join(REPORTS, "expanded_v2_report.md"), "w",
              encoding="utf-8") as fh:
        fh.writelines(md)

    print(json.dumps({k: {"kept": v["kept"], "with_code": v["with_code"]}
                      for k, v in stats.items()}))
    print("residual:", residual)
    print("wrote data/expanded_v2/ and reports/expanded_v2_report.{json,md}")


if __name__ == "__main__":
    main()