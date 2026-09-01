# -*- coding: utf-8 -*-
"""Upgrade code-generatable library parts in data/expanded/ with real
FreeCAD code + measured geometry.

Library parts whose IR uses only generator-supported ops (primitives +
fuse/cut) can be turned into executable FreeCAD Python. We then measure the
result headlessly and store the MEASURED geometry (never analytic guesses)
as expected_geometry, so these examples carry real FreeCAD validation.

Run with FreeCAD's python so measurement works:
  <freecad>/bin/python.exe scripts/upgrade_codeable.py
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from generators.freecad_generator import generate  # noqa: E402

SUPPORTED = {"create_box", "create_cylinder", "create_sphere", "create_cone",
             "create_torus", "fuse", "fuse_many", "cut", "common",
             "common_many"}
EXPANDED = os.path.join(ROOT, "data", "expanded")


def is_codeable(r):
    ops = [o["type"] for o in r.get("operations") or []]
    return bool(ops) and all(o in SUPPORTED for o in ops)


def measure_code(code, doc_name="verify"):
    """Run generated code headlessly and measure the final solid."""
    import FreeCAD as App
    import Part
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    exec(compile(code, "<generated>", "exec"))
    doc = App.ActiveDocument
    solids = [o for o in doc.Objects
              if hasattr(o, "Shape") and o.Shape.Solids]
    if not solids:
        return None
    result = solids[-1].Shape
    bb = result.BoundBox
    geo = {
        "bounding_box": {
            "xmin": bb.XMin, "ymin": bb.YMin, "zmin": bb.ZMin,
            "xmax": bb.XMax, "ymax": bb.YMax, "zmax": bb.ZMax,
            "length_x": bb.XLength, "length_y": bb.YLength,
            "length_z": bb.ZLength,
        },
        "volume": result.Volume,
        "surface_area": result.Area,
        "center_of_mass": "unknown",
        "feature_count": len([o for o in doc.Objects
                              if hasattr(o, "Shape") and o.Shape.Solids]),
        "hole_count": "unknown",
    }
    App.closeDocument(doc.Name)
    return geo


def process(split_path):
    recs = [json.loads(l) for l in open(split_path, encoding="utf-8")]
    upgraded = 0
    for r in recs:
        if r["source"]["kind"] != "freecad_fcstd" or not is_codeable(r):
            continue
        if r.get("freecad_code") not in (None, "unknown"):
            continue
        try:
            code = generate(r)
            geo = measure_code(code)
        except Exception as exc:  # noqa: BLE001
            print("skip %s: %s" % (r["part"], exc))
            continue
        if geo is None:
            continue
        r["freecad_code"] = code
        r["expected_geometry"] = geo
        r["has_parameters"] = bool(r.get("parameters"))
        upgraded += 1
    with open(split_path, "w", encoding="utf-8") as fh:
        for r in recs:
            fh.write(json.dumps(r) + "\n")
    return upgraded


def main():
    total = 0
    for split in ("train", "validation"):
        path = os.path.join(EXPANDED, "%s.jsonl" % split)
        n = process(path)
        print("%s: upgraded %d library parts with real FreeCAD validation"
              % (split, n))
        total += n
    print("total upgraded:", total)


if __name__ == "__main__":
    main()
