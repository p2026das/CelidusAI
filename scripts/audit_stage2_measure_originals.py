# -*- coding: utf-8 -*-
"""Audit stage 2: measure ORIGINAL FCStd files headless.

Run under FreeCAD python:
  <freecad>/bin/python.exe scripts/audit_stage2_measure_originals.py

For every part with a located original FCStd file this measures the
authoritative original geometry: volume, surface area, bounding box, center
of mass, solid count and detected features (holes / fillets / chamfers)
using the same detection code as the generated-model executor.

Root objects only (objects not consumed by another object) are aggregated so
single-part files measure the part itself and multi-object documents measure
the whole document.

Output (incremental): data/audit/original_fcstd_geometry.jsonl
"""
import json
import os
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

sys.path.insert(0, os.path.join(
    ROOT, "FreeCAD_1.1.1-Windows-x86_64-py311",
    "FreeCAD_1.1.1-Windows-x86_64-py311", "bin"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from src.validated_cad.executor import detect_features, detect_holes  # noqa

MAP_PATH = os.path.join(ROOT, "data", "audit", "part_file_map.json")
OUT_PATH = os.path.join(ROOT, "data", "audit", "original_fcstd_geometry.jsonl")


def root_shapes(doc):
    """Shapes of root objects (not referenced by any other object)."""
    claimed = set()
    for o in doc.Objects:
        try:
            for dep in getattr(o, "OutList", []):
                claimed.add(dep.Name)
        except Exception:  # noqa: BLE001
            pass
    shapes = []
    for o in doc.Objects:
        if o.Name in claimed:
            continue
        sh = getattr(o, "Shape", None)
        if sh is None or sh.isNull():
            continue
        if not sh.Solids:
            continue
        shapes.append(sh)
    return shapes


def aggregate(shapes):
    solids = []
    for sh in shapes:
        try:
            solids.extend(sh.Solids)
        except Exception:  # noqa: BLE001
            pass
    if not solids:
        return None
    comp = Part.makeCompound(solids)
    bb = comp.BoundBox
    vol = sum(s.Volume for s in solids)
    area = sum(s.Area for s in solids)
    tvol = vol if vol > 0 else 1.0
    cx = sum(s.CenterOfMass.x * max(s.Volume, 0.0) for s in solids) / tvol
    cy = sum(s.CenterOfMass.y * max(s.Volume, 0.0) for s in solids) / tvol
    cz = sum(s.CenterOfMass.z * max(s.Volume, 0.0) for s in solids) / tvol
    fused = None
    try:
        if len(solids) == 1:
            fused = solids[0]
    except Exception:  # noqa: BLE001
        fused = None
    feat_shape = fused if (fused is not None and fused.Solids) else comp
    feats = detect_features(feat_shape)
    holes = detect_holes(feat_shape)
    return {
        "volume": vol,
        "surface_area": area,
        "bounding_box": {
            "xmin": bb.XMin, "ymin": bb.YMin, "zmin": bb.ZMin,
            "xmax": bb.XMax, "ymax": bb.YMax, "zmax": bb.ZMax,
            "length_x": bb.XLength, "length_y": bb.YLength,
            "length_z": bb.ZLength},
        "center_of_mass": [cx, cy, cz],
        "solid_count": len(solids),
        "holes": holes,
        "fillet_radii": feats["fillet_radii"],
        "chamfer_sizes": feats["chamfer_sizes"],
        "feature_count": feats.get("max_arc_deg") and None,
    }


def main():
    shard = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    nshards = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    suffix = "" if nshards == 1 else ".shard%d" % shard
    mapping = json.load(open(MAP_PATH, encoding="utf-8"))
    out_path = OUT_PATH.replace(".jsonl", "%s.jsonl" % suffix)
    done = set()
    for f in (OUT_PATH, out_path):
        if os.path.exists(f):
            for line in open(f, encoding="utf-8"):
                if line.strip():
                    try:
                        done.add(json.loads(line)["part"])
                    except Exception:  # noqa: BLE001
                        pass
    fh = open(out_path, "a", encoding="utf-8")
    n = ok = 0
    t0 = time.time()
    items = sorted(k for k in mapping if nshards == 1 or
                   (hash(k) % nshards) == shard)
    for part in items:
        m = mapping[part]
        if part in done or not m.get("file"):
            continue
        n += 1
        rec = {"part": part, "file": m["file"], "origin": m.get("origin")}
        try:
            doc = App.openDocument(m["file"])
            shapes = root_shapes(doc)
            agg = aggregate(shapes) if shapes else None
            if agg is None:
                rec["status"] = "no_solid"
            else:
                rec["status"] = "measured"
                rec["original_geometry"] = agg
                ok += 1
            App.closeDocument(doc.Name)
        except Exception as exc:  # noqa: BLE001
            rec["status"] = "open_failed"
            rec["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
            traceback.print_exc()
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        fh.flush()
        if n % 25 == 0:
            print("[%d] ok=%d %.1fs" % (n, ok, time.time() - t0), flush=True)
    fh.close()
    print("DONE measured=%d of %d" % (ok, n))


if __name__ == "__main__":
    main()
