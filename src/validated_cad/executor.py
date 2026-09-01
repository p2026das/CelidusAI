# -*- coding: utf-8 -*-
"""Real FreeCAD execution + measurement (architecture section 3).

Runs compiled (deterministic, compiler-emitted) FreeCAD Python headlessly and
measures the resulting solid: execution success, document creation, shape
existence, shape validity, solid count, volume, surface area, bounding box and
center of mass. Also detects through-holes / bore features from the shape
topology (full-revolution cylindrical faces) with their centers, radii and
depths - this is what hole-diameter / hole-count / placement checks are
measured against.

FreeCAD imports are lazy so the rest of the package runs on system python;
only this module requires FreeCAD's python interpreter.
"""

import math


def _freecad():
    import FreeCAD as App
    import Part
    return App, Part


class ExecutionResult:
    def __init__(self):
        self.executed = False
        self.error_type = None
        self.message = ""
        self.doc_created = False
        self.shape_exists = False
        self.shape_valid = False
        self.solid_count = 0
        self.measured = {}
        self.holes = []          # list of {"center":[x,y,z],"radius":r,"depth":d}
        self.doc = None
        self.exported_path = None

    def to_dict(self):
        return {"executed": self.executed, "error_type": self.error_type,
                "message": self.message, "doc_created": self.doc_created,
                "shape_exists": self.shape_exists,
                "shape_valid": self.shape_valid,
                "solid_count": self.solid_count, "measured": self.measured,
                "holes": self.holes, "exported_path": self.exported_path}

    @property
    def ok(self):
        return (self.executed and self.doc_created and self.shape_exists
                and self.shape_valid and self.solid_count >= 1
                and bool(self.measured))


def _full_rev(face, surf):
    """True when a cylindrical face spans a full revolution (a bore/hole
    wall), false for fillet-like partial arcs."""
    try:
        umin, umax = face.ParameterRange[:2]
        span = umax - umin
        if span > 1.9 * math.pi:
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def _cylinder_kind(shape, face, surf, r):
    """True when the full-rev cylindrical face is a bore (material does NOT
    lie just inside it toward the axis) vs an exterior boundary."""
    umin, umax, vmin, vmax = face.ParameterRange
    u0 = (umin + umax) / 2.0
    v_mid = (vmin + vmax) / 2.0
    p = face.valueAt(u0, v_mid)
    axis_pt = surf.Center + surf.Axis * v_mid
    dir_to_face = (p - axis_pt).normalize()
    probe = axis_pt + dir_to_face * max(r - 0.05, 0.0)
    return not shape.isInside(probe, 1e-7, False)


def detect_features(shape):
    """Full feature scan of a final solid. Returns:
      holes           interior full-rev cylinders (bores)
      cylinders       every full-rev cylinder w/ is_hole flag (incl. exteriors)
      fillet_radii    partial-rev cylindrical faces (arc spans) radii
      chamfer_sizes   planar 45-degree faces -> min edge / sqrt(2)
      circular_edges  radii of circular edges (cone rims, bores)
      max_arc_deg     widest cylindrical arc span (revolve sweep angle)
    """
    from Part import Cylinder, Circle, Plane
    holes = {}
    cylinders = {}
    fillets = set()
    chamfers = []
    cedges = set()
    max_arc = 0.0
    for face in shape.Faces:
        surf = face.Surface
        if isinstance(surf, Cylinder):
            r = surf.Radius
            c = surf.Center
            try:
                umin, umax, vmin, vmax = face.ParameterRange
                span = umax - umin
                depth = abs(vmax - vmin)
            except Exception:  # noqa: BLE001
                span, depth = 0.0, 0.0
            arc_deg = span * 180.0 / math.pi
            if arc_deg > max_arc:
                max_arc = arc_deg
            try:
                is_hole = _cylinder_kind(shape, face, surf, r)
            except Exception:  # noqa: BLE001
                is_hole = True
            key = (round(c.x, 3), round(c.y, 3), round(c.z, 3),
                   round(r, 4))
            if is_hole and span > 0.5 * math.pi:
                cylinders[key] = {"center": [c.x, c.y, c.z], "radius": r,
                                  "depth": depth, "is_hole": is_hole}
                holes[key] = {"center": [c.x, c.y, c.z], "radius": r,
                              "depth": depth}
            elif span > 1.9 * math.pi:
                cylinders[key] = {"center": [c.x, c.y, c.z], "radius": r,
                                  "depth": depth, "is_hole": is_hole}
            elif span > 0.08 * math.pi:
                fillets.add(round(r, 4))
            continue
        if isinstance(surf, Plane):
            n = surf.Axis
            # a chamfer face has a normal with exactly two large equal
            # components (~45 deg) and one near-zero (lies on the original
            # edge plane)
            comps = sorted((abs(n.x), abs(n.y), abs(n.z)), reverse=True)
            if not (abs(comps[0] - math.sqrt(0.5)) < 0.05
                    and abs(comps[1] - math.sqrt(0.5)) < 0.05
                    and comps[2] < 0.1):
                continue
            try:
                lens = [e.Length for e in face.Edges]
            except Exception:  # noqa: BLE001
                lens = []
            if lens:
                chamfers.append(min(lens) / math.sqrt(2.0))
    for edge in shape.Edges:
        try:
            if isinstance(edge.Curve, Circle):
                cedges.add(round(edge.Curve.Radius, 4))
        except Exception:  # noqa: BLE001
            continue
    return {
        "holes": _cluster_bores(list(holes.values())),
        "cylinders": list(cylinders.values()),
        "fillet_radii": sorted(fillets),
        "chamfer_sizes": sorted(chamfers),
        "circular_edges": sorted(cedges),
        "max_arc_deg": max_arc,
    }


def detect_holes(shape, radius=None, radius_tol=0.05):
    """Detect bore features: cylindrical faces that are interior voids
    (material does NOT lie just inside them toward their axis). Both
    full-revolution bores and partial bores (e.g. a through-hole clipped by
    an exterior wall) are detected when the arc spans more than 90 degrees.
    Returns deduplicated [{"center":[x,y,z], "radius":r, "depth":d}].
    Optionally filters to a radius within radius_tol when expected known."""
    from Part import Cylinder
    out = {}
    for face in shape.Faces:
        surf = face.Surface
        if not isinstance(surf, Cylinder):
            continue
        r = surf.Radius
        try:
            umin, umax = face.ParameterRange[:2]
            span = umax - umin
        except Exception:  # noqa: BLE001
            continue
        if not _full_rev(face, surf) and span <= 0.5 * math.pi:
            continue
        if radius is not None and abs(r - radius) > radius_tol:
            continue
        c = surf.Center
        try:
            depth = abs(face.ParameterRange[3] - face.ParameterRange[2])
        except Exception:  # noqa: BLE001
            depth = 0.0
        try:
            if not _cylinder_kind(shape, face, surf, r):
                continue
        except Exception:  # noqa: BLE001
            continue
        key = (round(c.x, 3), round(c.y, 3), round(c.z, 3), round(r, 4))
        if key not in out:
            fb = face.BoundBox
            out[key] = {"center": [c.x, c.y, c.z], "radius": r, "depth": depth,
                        "bbox": [fb.XMin, fb.YMin, fb.ZMin,
                                 fb.XMax, fb.YMax, fb.ZMax]}
    return _cluster_bores(list(out.values()))


def _cluster_bores(holes, pos_tol=0.05, rad_tol=0.05):
    """Collapse bore faces that belong to the SAME physical bore into one
    entry so a through-hole modelled from both sides (or a bore with several
    cylindrical segments) is counted exactly once. Two bores are merged when
    their axis line (projected to the XY plane) coincides within ``pos_tol``
    and their radius agrees within ``rad_tol``. Diameter is left strict - the
    radius tolerance for *accepting* a bore is unchanged."""
    merged = []
    for h in holes:
        cx, cy = h["center"][0], h["center"][1]
        r = h["radius"]
        placed = False
        for m in merged:
            if (abs(m["center"][0] - cx) <= pos_tol
                    and abs(m["center"][1] - cy) <= pos_tol
                    and abs(m["radius"] - r) <= rad_tol):
                # keep the deeper / more complete bore
                m["depth"] = max(m.get("depth", 0.0), h.get("depth", 0.0))
                m["_faces"] = m.get("_faces", 1) + 1
                placed = True
                break
        if not placed:
            nh = dict(h)
            nh["_faces"] = 1
            merged.append(nh)
    for m in merged:
        m.pop("_faces", None)
    return merged


def _count_top_islands(shape):
    """Number of planar faces sitting on the top plane of the solid
    (distinct protrusions / pad features visible from above)."""
    from Part import Plane
    tops = []
    zmax = None
    for face in shape.Faces:
        if not isinstance(face.Surface, Plane):
            continue
        try:
            v = face.Surface.Position
            n = face.Surface.Axis
        except Exception:  # noqa: BLE001
            continue
        if n.z < 0.99:
            continue
        zmax = v.z if zmax is None else max(zmax, v.z)
        tops.append(face)
    if zmax is None:
        return 0
    cnt = 0
    for face in tops:
        try:
            v = face.Surface.Position
            if abs(v.z - zmax) <= 1e-4:
                cnt += 1
        except Exception:  # noqa: BLE001
            continue
    return cnt


def execute_and_measure(code, export_path=None):
    """Execute compiler output headlessly and measure. Returns
    ExecutionResult. Only compiler-emitted code is ever passed here."""
    App, Part = _freecad()
    res = ExecutionResult()
    for name in list(App.listDocuments()):
        App.closeDocument(name)
    ns = {"__name__": "__generated__"}
    try:
        exec(compile(code, "<generated>", "exec"), ns)
        res.executed = True
    except Exception as exc:  # noqa: BLE001
        res.error_type = "execution_error"
        res.message = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        return res

    doc = App.ActiveDocument
    res.doc = doc
    res.doc_created = doc is not None
    if doc is None:
        res.error_type = "no_document"
        return res

    solids = [o for o in doc.Objects
              if hasattr(o, "Shape") and o.Shape and not o.Shape.isNull()]
    res.shape_exists = bool(solids)
    if not solids:
        res.error_type = "no_shape"
        return res
    s = solids[-1].Shape
    res.shape_valid = bool(s.isValid())
    res.solid_count = len(s.Solids) if hasattr(s, "Solids") else 0
    if not res.shape_valid or res.solid_count < 1:
        res.error_type = "invalid_shape"
        return res

    bb = s.BoundBox
    res.measured = {
        "volume": s.Volume,
        "surface_area": s.Area,
        "bounding_box": {
            "xmin": bb.XMin, "ymin": bb.YMin, "zmin": bb.ZMin,
            "xmax": bb.XMax, "ymax": bb.YMax, "zmax": bb.ZMax,
            "length_x": bb.XLength, "length_y": bb.YLength,
            "length_z": bb.ZLength},
    }
    if hasattr(s, "CenterOfMass"):
        com = s.CenterOfMass
        res.measured["center_of_mass"] = [com.x, com.y, com.z]
    else:
        res.measured["center_of_mass"] = "unknown"

    res.holes = detect_holes(s)
    feats = detect_features(s)
    res.measured["holes"] = res.holes
    res.measured["cylinders"] = feats["cylinders"]
    res.measured["fillet_radii"] = feats["fillet_radii"]
    res.measured["chamfer_sizes"] = feats["chamfer_sizes"]
    res.measured["circular_edges"] = feats["circular_edges"]
    res.measured["max_arc_deg"] = feats["max_arc_deg"]
    res.measured["feature_count"] = _count_top_islands(s)

    # export is NOT performed here: the pipeline saves the document only for
    # attempts that PASS every validation stage (never for a failed model
    # output). `export_path` is kept in the signature for compatibility.
    return res