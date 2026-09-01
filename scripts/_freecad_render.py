# -*- coding: utf-8 -*-
"""Headless FreeCAD renderer for the live preview.

Runs INSIDE the FreeCAD python interpreter. Reads freecad_code from stdin,
executes it, extracts the final shape (`_final` or last solid `obj_N`),
measures geometry and exports an SVG. Prints JSON to stdout.
"""
import base64
import json
import sys

import FreeCAD as App
import Part
import importSVG


def _final_shape(ns):
    if "_final" in ns and hasattr(ns["_final"], "Volume"):
        return ns["_final"]
    solids = [v for v in ns.values()
              if isinstance(v, Part.Shape) and v.ShapeType == "Solid"]
    if solids:
        # prefer the one with the largest volume (the assembled part)
        return max(solids, key=lambda s: s.Volume)
    return None


def main():
    code = sys.stdin.read()
    ns = {"App": App, "Part": Part, "__name__": "__main__"}
    try:
        exec(code, ns)
    except Exception as e:
        print(json.dumps({"error": "exec: %s" % repr(e)}))
        return
    shape = _final_shape(ns)
    if shape is None:
        print(json.dumps({"error": "no final solid found"}))
        return
    bb = shape.BoundBox
    geo = {
        "volume": round(shape.Volume, 6),
        "bounding_box": {
            "length_x": round(bb.XLength, 4),
            "length_y": round(bb.YLength, 4),
            "length_z": round(bb.ZLength, 4),
        },
        "solid_count": len(shape.Solids),
    }
    svg_path = None
    try:
        svg_path = "_preview_fc.svg"
        doc = ns.get("doc") or App.newDocument("preview")
        obj = doc.addObject("Part::Feature", "preview")
        obj.Shape = shape
        doc.recompute()
        importSVG.export([obj], svg_path)
        with open(svg_path, "rb") as fh:
            svg = base64.b64encode(fh.read()).decode("ascii")
    except Exception as e:
        svg = ""
        geo["svg_error"] = repr(e)
    print(json.dumps({"geometry": geo, "svg": svg}))


if __name__ == "__main__":
    main()
