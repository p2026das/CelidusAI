# -*- coding: utf-8 -*-
"""Shape measurements for the Design Reviewer. Runs inside FreeCAD only.

The driver calls ``measure_model`` after each batch and posts the resulting
metrics with its results, so the server's rule engine sees real geometry."""

import math
import os

try:
    import FreeCAD as App  # noqa: F401
    import Part

    _IN_FREECAD = True
except ImportError:
    Part = None
    _IN_FREECAD = False

_DENSITY_KG_M3 = float(os.environ.get("CELIDUSAI_DENSITY_KG_M3", "2700"))
_PRICE_PER_KG = float(os.environ.get("CELIDUSAI_PRICE_PER_KG", "3"))

# makeOffsetShape(-t) is OCC's thick-solid offset, which on heavily filleted /
# chamfered solids (hundreds of edges) can hang or hard-crash FreeCAD. The wall
# sweep is a DFM estimate, not a precision measurement, so we bail out above an
# edge-count budget rather than risk killing the driver.
_WALL_MAX_EDGES = int(os.environ.get("CELIDUSAI_WALL_MAX_EDGES", "120"))


def _measure_wall(solid, lo=0.2, hi=25.0, samples=80):
    """Largest offset distance before the solid thins to nothing == thinnest
    wall. Uses makeOffsetShape(-t); returns None if unavailable or if the solid
    is too complex for a safe offset sweep."""
    if solid is None:
        return None
    try:
        if len(solid.Edges) > _WALL_MAX_EDGES:
            return None
    except Exception:  # noqa: BLE001
        return None
    best = None
    for i in range(samples):
        t = lo + (hi - lo) * (i / float(samples - 1))
        try:
            off = solid.makeOffsetShape(-t, 1e-4, True)
            if off is None or not off.isValid():
                continue
            if len(off.Solids) == 1:
                best = t
        except Exception:  # noqa: BLE001
            continue
    return round(best, 2) if best is not None else None


def _measure_holes(solid):
    holes = []
    seen = set()
    for f in solid.Faces:
        surf = f.Surface
        if not hasattr(surf, "Radius") or "Cylinder" not in str(type(surf)):
            continue
        dia = round(2.0 * float(surf.Radius), 2)
        c = surf.Center
        pos = (round(c.x, 1), round(c.y, 1), round(c.z, 1))
        if pos in seen:
            continue
        seen.add(pos)
        rims = [e for e in f.Edges if e.Curve and "Circle" in str(type(e.Curve))]
        holes.append({"diameter": dia,
                      "position": list(pos),
                      "through": len(rims) >= 2})
    return holes


def _measure_draft(solid, pull=(0.0, 0.0, 1.0)):
    """Count planar faces whose normal is neither axial nor parallel to the
    pull axis - i.e. faces at a 0.5-89.5 deg angle to Z."""
    count = 0
    px, py, pz = pull
    pull_len = math.sqrt(px * px + py * py + pz * pz) or 1.0
    for f in solid.Faces:
        if f.Surface and "Plane" not in str(type(f.Surface)):
            continue
        n = f.normalAt(0.5, 0.5)
        dot = abs((n.x * px + n.y * py + n.z * pz) / pull_len)
        if 0.02 < dot < 0.99:
            count += 1
    return count


def measure_model(doc, target=None):
    if not _IN_FREECAD:
        return {"target": None}
    shapes = []
    if target is not None:
        try:
            shapes = [doc.getObject(target).Shape]
        except Exception:  # noqa: BLE001
            shapes = []
    if not shapes:
        for o in reversed(doc.Objects):
            if o.TypeId.startswith("PartDesign::Body"):
                try:
                    shapes.append(o.Shape)
                except Exception:  # noqa: BLE001
                    continue
            elif o.TypeId.startswith("Part::"):
                try:
                    if o.Shape and o.Shape.Solids:
                        shapes.append(o.Shape)
                except Exception:  # noqa: BLE001
                    continue
        shapes = [s for s in shapes if s is not None]
    solid = None
    target_name = None
    for o in reversed(doc.Objects):
        try:
            if o.Shape and o.Shape.Solids:
                solid = o.Shape
                target_name = o.Name
                break
        except Exception:  # noqa: BLE001
            continue
    solid = solid or (shapes[0] if shapes else None)

    vol = surface = None
    bbox = None
    if solid is not None:
        try:
            vol = round(solid.Volume, 2)
        except Exception:  # noqa: BLE001
            vol = None
        try:
            surface = round(solid.Area, 2)
        except Exception:  # noqa: BLE001
            surface = None
        try:
            bb = solid.BoundBox
            bbox = [round(bb.XLength, 2), round(bb.YLength, 2),
                    round(bb.ZLength, 2)]
        except Exception:  # noqa: BLE001
            bbox = None

    cost = None
    if vol is not None:
        cost = round((vol / 1e9) * _DENSITY_KG_M3 * _PRICE_PER_KG, 2)

    return {
        "target": target_name,
        "volume_mm3": vol,
        "surface_area_mm2": surface,
        "bbox": bbox,
        "min_wall_thickness_mm": _measure_wall(solid) if solid is not None else None,
        "holes": _measure_holes(solid) if solid is not None else [],
        "min_radius_mm": _min_radius(solid) if solid is not None else None,
        "draft_issues": _measure_draft(solid) if solid is not None else 0,
        "material_cost": cost,
    }


def _min_radius(solid):
    best = None
    for e in solid.Edges:
        try:
            if e.Curve and "Circle" in str(type(e.Curve)):
                r = e.Curve.Radius
                best = r if best is None else min(best, r)
        except Exception:  # noqa: BLE001
            continue
    return round(best, 2) if best is not None else None