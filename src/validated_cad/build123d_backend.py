# -*- coding: utf-8 -*-
"""build123d execution + measurement backend (mirrors executor.py).

Runs build123d Python headlessly on SYSTEM python (no FreeCAD needed) and
measures the resulting solid. Returns a measured_geometry dict in the same
schema the geometry validator consumes, so build123d records are continuously
re-verifiable.

Only build123d primitives are required; OCP is used for light hole detection.
"""

import math


class Build123dResult:
    def __init__(self):
        self.executed = False
        self.error_type = None
        self.message = ""
        self.shape_valid = False
        self.solid_count = 0
        self.measured = {}
        self.holes = []

    def to_dict(self):
        return {"executed": self.executed, "error_type": self.error_type,
                "message": self.message, "shape_valid": self.shape_valid,
                "solid_count": self.solid_count, "measured": self.measured,
                "holes": self.holes, "ok": self.ok}

    @property
    def ok(self):
        return (self.executed and self.shape_valid and self.solid_count >= 1
                and bool(self.measured))


def _best_part(ns):
    """Pick the solid most likely to be the final object: the Part/BuildPart
    with the largest volume (handles examples that build several parts)."""
    import build123d
    candidates = []
    for v in ns.values():
        part = None
        if isinstance(v, build123d.BuildPart):
            try:
                part = v.part
            except Exception:
                part = None
        elif isinstance(v, build123d.Part):
            part = v
        if part is None:
            continue
        try:
            candidates.append((float(part.volume), part))
        except Exception:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda x: -x[0])
    return candidates[0][1]


def _detect_holes(part):
    """Light full-revolution cylinder detection (interior vs exterior is not
    distinguished; sufficient for feature counts, not for strict validation)."""
    try:
        from OCP.BRepTool import BRep_Tool
        from OCP.Geom import Geom_CylindricalSurface
    except Exception:
        return []
    holes = []
    try:
        faces = part.faces()
    except Exception:
        return []
    for f in faces:
        try:
            surf = BRep_Tool.Surface(f.wrapped)
        except Exception:
            continue
        if not isinstance(surf, Geom_CylindricalSurface):
            continue
        try:
            umin, umax = f.wrapped.ParameterRange[:2]
            span = umax - umin
        except Exception:
            span = 0.0
        if span <= 1.9 * math.pi:
            continue
        try:
            c = surf.Location()
            holes.append({"center": [c.X(), c.Y(), c.Z()],
                          "radius": float(surf.Radius()), "depth": 0.0})
        except Exception:
            continue
    return holes


def execute_and_measure(code, export_path=None):
    """Execute build123d code headlessly and measure. Returns Build123dResult.

    `code` should be self-contained build123d (builder or algebra mode); the
    `from build123d import *` preamble is added automatically.
    """
    import build123d
    res = Build123dResult()
    ns = {}
    try:
        exec("from build123d import *\n" + code, ns)
        res.executed = True
    except Exception as exc:  # noqa: BLE001
        res.error_type = "execution_error"
        res.message = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        return res

    part = _best_part(ns)
    if part is None:
        res.error_type = "no_shape"
        return res

    try:
        valid = bool(part.wrapped.IsValid()) if hasattr(part, "wrapped") else True
    except Exception:
        valid = True
    res.shape_valid = valid
    if not valid:
        res.error_type = "invalid_shape"
        return res

    try:
        res.solid_count = len(part.solids())
    except Exception:
        res.solid_count = 1

    bb = part.bounding_box()
    try:
        vol = float(part.volume)
    except Exception:
        vol = 0.0
    res.measured = {
        "volume": round(vol, 6),
        "bounding_box": {
            "length_x": round(float(bb.size.X), 4),
            "length_y": round(float(bb.size.Y), 4),
            "length_z": round(float(bb.size.Z), 4),
        },
        "solid_count": res.solid_count,
    }
    res.holes = _detect_holes(part)
    res.measured["holes"] = res.holes
    return res
