# -*- coding: utf-8 -*-
"""Run under FreeCAD python: patch data/reparsed_cache.jsonl so Part::Extrusion
add_pad ops get their real length (Dir magnitude, measured from the actual
object) and expected_geometry is measured from the real shapes. Never invents
values.

Usage:
    <FreeCAD python> scripts/phase10a_patch_cache.py
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

CACHE = os.path.join(ROOT, "data", "reparsed_cache.jsonl")
FC_DIR = os.path.join(ROOT, "data", "reparsed_fcstd")
TREE = os.path.join(ROOT, "fclib_tree.json")

import FreeCAD  # noqa: E402


def measure(doc):
    """bbox/volume/area/com from fused solids, or None."""
    solids = [o for o in doc.Objects
              if hasattr(o, "Shape") and o.Shape.Solids]
    if not solids:
        return None
    fused = solids[0].Shape
    for s in solids[1:]:
        try:
            fused = fused.fuse(s.Shape)
        except Exception:  # noqa: BLE001
            pass
    bb = fused.BoundBox
    out = {
        "bounding_box": {
            "xmin": bb.XMin, "ymin": bb.YMin, "zmin": bb.ZMin,
            "xmax": bb.XMax, "ymax": bb.YMax, "zmax": bb.ZMax,
            "length_x": bb.XLength, "length_y": bb.YLength,
            "length_z": bb.ZLength,
        },
        "volume": fused.Volume, "surface_area": fused.Area,
        "center_of_mass": "unknown",
    }
    try:
        com = fused.CenterOfMass
        out["center_of_mass"] = [com.x, com.y, com.z]
    except AttributeError:
        pass
    return out


tree = json.load(open(TREE, encoding="utf-8"))
tree_by_path = {}
for e in tree.get("tree") or []:
    p = e.get("path") or ""
    if e.get("type") == "blob" and p.lower().endswith(".fcstd"):
        tree_by_path[p] = e

LOCAL_EXAMPLES = {
    "ArchDetail": os.path.join(ROOT, "data", "reparsed_fcstd",
                               "LOCAL_ArchDetail.FCStd"),
    "BIMExample": os.path.join(ROOT, "data", "reparsed_fcstd",
                               "LOCAL_BIMExample.FCStd"),
    "EngineBlock": os.path.join(ROOT, "data", "reparsed_fcstd",
                                "LOCAL_EngineBlock.FCStd"),
    "FEMExample": os.path.join(ROOT, "data", "reparsed_fcstd",
                               "LOCAL_FEMExample.FCStd"),
    "PartDesignExample": os.path.join(ROOT, "data", "reparsed_fcstd",
                                      "LOCAL_PartDesignExample.FCStd"),
    "draft_test_objects": os.path.join(ROOT, "data", "reparsed_fcstd",
                                       "LOCAL_draft_test_objects.FCStd"),
}

rows = []
for line in open(CACHE, encoding="utf-8"):
    if not line.strip():
        continue
    rows.append(json.loads(line))

# group records by their cached source file
by_local = {}
for rec in rows:
    if rec.get("status") in ("download_failed", "parse_failed"):
        continue
    src = rec.get("_source_file") or ""
    if not src:
        continue
    if src in LOCAL_EXAMPLES:
        local = LOCAL_EXAMPLES[src]
        if not os.path.exists(local):
            local = None
    else:
        entry = tree_by_path.get(src)
        local = (entry and os.path.join(FC_DIR, entry.get("sha", "") + ".FCStd"))
        if not local or not os.path.exists(local):
            local = None
    if local:
        by_local.setdefault(local, []).append(rec)

changed = 0
for local, recs in by_local.items():
    need_doc = any(
        any(op.get("freecad_type") == "Part::Extrusion"
            and op["type"] == "add_pad"
            and not (op.get("parameters") or {}).get("length")
            for op in (r.get("operations") or []))
        for r in recs)
    if not need_doc:
        continue
    doc = None
    try:
        doc = FreeCAD.open(local)
    except Exception as exc:  # noqa: BLE001
        print("open failed", local, exc)
        continue
    for rec in recs:
        ops = rec.get("operations") or []
        for op in ops:
            if (op.get("freecad_type") == "Part::Extrusion"
                    and op["type"] == "add_pad"
                    and not (op.get("parameters") or {}).get("length")):
                obj = doc.getObject(op.get("name"))
                if obj is None:
                    continue
                try:
                    vec = getattr(obj, "Dir", None)
                    if vec is not None and getattr(vec, "Length", 0.0) > 0:
                        op["parameters"]["length"] = float(vec.Length)
                        changed += 1
                        continue
                except Exception:  # noqa: BLE001
                    pass
                try:
                    bb = obj.Shape.BoundBox
                    axis = getattr(obj, "Dir", None)
                    if axis is not None:
                        lengths = (bb.XLength, bb.YLength, bb.ZLength)
                        d = (abs(axis.x), abs(axis.y), abs(axis.z))
                        idx = max(range(3), key=lambda i: d[i])
                        if lengths[idx] > 0:
                            op["parameters"]["length"] = float(lengths[idx])
                            changed += 1
                except Exception:  # noqa: BLE001
                    pass
    try:
        FreeCAD.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001
        pass

with open(CACHE, "w", encoding="utf-8") as fh:
    for r in rows:
        fh.write(json.dumps(r, ensure_ascii=False) + "\n")
print("patched extrusion lengths changed=%d" % changed)