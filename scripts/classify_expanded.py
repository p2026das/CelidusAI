# -*- coding: utf-8 -*-
"""Re-classify every record in the frozen expanded dataset (Phase G).

Runs the full data pipeline for each record:
    structural check -> generate() -> real headless FreeCAD execution

and assigns a data-quality class:

  A  directly trainable   - freecad_code exists AND re-executes headlessly in
                            FreeCAD producing a valid solid with measured
                            geometry
  B  trainable after      - IR structurally complete, every op type is within
     transformation         the generator's supported vocabulary, but the
                            record still needs transformation (missing
                            dimensions / sketch geometry) before it can
                            compile - NEVER auto-invented
  C  CAD knowledge only   - build123d concepts, or records whose op types are
                            not generator-supported and cannot be transformed
  D  invalid / unusable   - malformed, empty operations, or structurally broken

Writes reports/expanded_v2_classification.{json,md} (source data is not
modified - the assembled set is produced separately by assemble_expanded_v2).

Run with FreeCAD's python so execution works:
  <freecad>/bin/python.exe scripts/classify_expanded.py
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from generators.freecad_generator import (  # noqa: E402
    generate, UnsupportedOperation)

SPLITS = ("train", "validation", "test")
SRC = os.path.join(ROOT, "data", "expanded")
OUT = os.path.join(ROOT, "reports")

# The generator's current supported operation vocabulary (see
# generators/freecad_generator.py + schemas/cad_schema.json).
SUPPORTED = {
    "create_box", "create_cylinder", "create_sphere", "create_cone",
    "create_torus", "fuse", "fuse_many", "cut", "common", "common_many",
    "sketch", "sketch_rectangle", "sketch_circle", "sketch_line",
    "sketch_arc", "sketch_polyline", "sketch_slot", "add_pad", "add_pocket",
    "add_revolve", "add_loft", "add_sweep", "add_hole", "add_fillet",
    "add_chamfer", "add_linear_pattern", "add_polar_pattern",
    "mirror_object",
}
BOOKKEEPING = {"new_body", "create_part", "link", "set_color", "set_material",
               "edit_existing", "move_by", "rename_object", "reset_doc"}
# op types that keep a record in class C (knowledge) when they dominate
UNSUPPORTED_OPS = {"add_groove", "add_multitransform", "add_draft",
                   "add_thickness", "add_text", "sketch_regular_polygon",
                   "sketch_spline", "sketch_text", "add_prism",
                   "add_cylinder", "add_hole_feature", "add_fillet_feature",
                   "add_chamfer_feature"}


def measure(code):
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
        "center_of_mass": ("unknown" if not hasattr(s, "CenterOfMass")
                           else [c for c in s.CenterOfMass]),
    }
    return geo


def classify(rec):
    """Return (class, reason, measured_geometry_or_None)."""
    ops = rec.get("operations") or []
    if not ops:
        return "D", "empty operations", None
    if not all(isinstance(o, dict) and isinstance(o.get("type"), str)
               and o["type"] for o in ops):
        return "D", "malformed operations", None

    kinds = [o["type"] for o in ops]
    unsupported = [k for k in kinds
                   if k not in SUPPORTED and k not in BOOKKEEPING]
    try:
        code = generate(rec)
    except UnsupportedOperation as exc:
        reason = "compile unsupported: %s" % exc
        if unsupported and all(k in UNSUPPORTED_OPS for k in unsupported):
            return "C", reason, None
        if rec.get("source", {}).get("kind") == "build123d":
            return "C", reason, None
        return "B", reason, None
    except Exception as exc:  # noqa: BLE001
        return "D", "compile error: %s" % exc, None

    if unsupported:
        return "C", "unsupported op types: %s" % sorted(set(unsupported)), None

    try:
        geo = measure(code)
    except Exception as exc:  # noqa: BLE001
        return "C", "execution failed: %s" % str(exc)[:120], None
    if geo is None:
        return "C", "execution produced no valid solid", None

    expected = rec.get("expected_geometry") or {}
    vol_ok = True
    ev = expected.get("volume")
    if isinstance(ev, (int, float)) and abs(geo["volume"] - ev) > 0.01 \
            and abs(geo["volume"] - ev) / max(1e-9, abs(ev)) > 0.01:
        vol_ok = False
    geo["feature_count"] = len(ops)
    geo["hole_count"] = sum(1 for k in kinds
                            if k in ("add_hole", "add_hole_feature"))
    return "A", ("valid solid, measured geometry%s"
                 % (" (volume within 1%% of recorded expected)" if vol_ok
                    else " (recorded expected volume differs >1%%)")), geo


def main():
    all_rows = []
    for split in SPLITS:
        path = os.path.join(SRC, "%s.jsonl" % split)
        recs = [json.loads(l) for l in open(path, encoding="utf-8")
                if l.strip()]
        for rec in recs:
            cls, reason, geo = classify(rec)
            row = {"split": split, "part": rec.get("part"),
                   "source_kind": rec.get("source", {}).get("kind", ""),
                   "class": cls, "reason": reason,
                   "has_code": bool(rec.get("freecad_code")
                                    and rec["freecad_code"] != "unknown"),
                   "op_types": sorted({o["type"] for o in
                                       rec.get("operations") or []}),
                   "feature_count": len(rec.get("operations") or [])}
            if geo is not None:
                row["measured_volume"] = geo["volume"]
                row["measured_bbox"] = [geo["bounding_box"]["length_x"],
                                        geo["bounding_box"]["length_y"],
                                        geo["bounding_box"]["length_z"]]
                row["measured_geometry"] = geo
            all_rows.append(row)

    from collections import Counter, defaultdict
    by_split = defaultdict(Counter)
    for r in all_rows:
        by_split[r["split"]][r["class"]] += 1

    os.makedirs(OUT, exist_ok=True)
    summary = {
        "class_counts_per_split": {k: dict(v) for k, v in by_split.items()},
        "total": len(all_rows),
        "A_can_be_used_as_validation_positive": sum(
            1 for r in all_rows if r["class"] == "A"),
        "B_needs_transformation": sum(
            1 for r in all_rows if r["class"] == "B"),
        "C_knowledge_only": sum(1 for r in all_rows if r["class"] == "C"),
        "D_invalid": sum(1 for r in all_rows if r["class"] == "D"),
    }
    with open(os.path.join(OUT, "expanded_v2_classification.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"summary": summary, "rows": all_rows}, fh, indent=1)

    md = ["# Expanded Dataset Classification (Phase G)\n",
          "\nEvery record ran through structural check -> generate() -> real "
          "headless FreeCAD execution.\n",
          "\n| Split | A | B | C | D |\n|---|---|---|---|---|\n"]
    for split in SPLITS:
        c = by_split[split]
        md.append("| %s | %d | %d | %d | %d |\n" % (
            split, c["A"], c["B"], c["C"], c["D"]))
    md.append("\n| Class | Meaning |\n|---|---|\n")
    md.append("| A | directly trainable: re-executed headlessly in FreeCAD, "
              "valid solid, measured geometry |\n")
    md.append("| B | trainable after transformation: supported op types but "
              "missing dims/sketch geometry (never invented) |\n")
    md.append("| C | CAD knowledge only: build123d or unsupported op types |\n")
    md.append("| D | invalid / unusable |\n")
    md.append("\n## Class B reasons (top)\n\n")
    breasons = Counter(r["reason"].split(":")[0].strip() for r in all_rows
                       if r["class"] == "B")
    for k, v in breasons.most_common(8):
        md.append("- %s: %d\n" % (k, v))
    md.append("\n## Class C reasons (top)\n\n")
    creasons = Counter(r["reason"].split(":")[0].strip() for r in all_rows
                       if r["class"] == "C")
    for k, v in creasons.most_common(8):
        md.append("- %s: %d\n" % (k, v))
    with open(os.path.join(OUT, "expanded_v2_classification.md"), "w",
              encoding="utf-8") as fh:
        fh.writelines(md)

    print(json.dumps({k: dict(v) for k, v in by_split.items()}))
    print("total:", len(all_rows))
    print("wrote reports/expanded_v2_classification.{json,md}")


if __name__ == "__main__":
    main()