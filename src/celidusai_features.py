# -*- coding: utf-8 -*-
"""Sketcher and PartDesign feature tools for CelidusAI.

Extends the base tool library (celidusai_tools.py) with the full Sketcher
geometry / constraint surface and every PartDesign feature (additive,
subtractive, dress-up, pattern, boolean). Merged into the registry by
``celidusai_tools._build_registry`` at import time.

Every function was verified against FreeCAD 1.1.1's Python API
(FreeCADCmd); features the API does not expose in that build (sketch
point/chamfer/hyperbola/parabola geometry, PartDesign::Clone) degrade to a
clear ``ToolError`` so the LLM learns the truth and the dispatcher stays
honest - the same strategy as ``add_thread``.

This module only needs FreeCAD when it actually runs; the import guard
keeps it importable outside FreeCAD for tests/tooling.
"""

import math

try:
    import FreeCAD as App
    import Part
    import Sketcher
    import PartDesign

    _IN_FREECAD = True
except ImportError:
    App = Part = Sketcher = PartDesign = None
    _IN_FREECAD = False

from celidusai_tools import (  # noqa: E402
    ToolError,
    require_freecad,
    unique_name,
    get_object,
    _num,
    vec,
    _tool,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _new_sketch(doc, body, name, attach=None):
    """Create a sketch inside ``body``, attached either to the XY plane or to
    an existing feature's face.

    ``attach`` is ``"feature:faceIndex"`` (1-based), e.g. ``"Pad:6"`` for the
    top face of a pad - lets the model sketch bosses / pockets on the faces
    of the model, not just the ground plane.
    """
    body = get_object(doc, body)
    sketch = body.newObject("Sketcher::SketchObject", unique_name(doc, name or "Sketch"))
    if attach:
        feature_name, _, face_str = str(attach).partition(":")
        feature = get_object(doc, feature_name.strip())
        try:
            face_index = int(face_str.strip()) if face_str.strip() else 1
        except ValueError:
            raise ToolError("'attach' face index must be an integer, got %r." % face_str)
        sketch.AttachmentSupport = (feature, ["Face%d" % face_index])
        sketch.MapMode = "FlatFace"
    else:
        sketch.AttachmentSupport = (body.Origin, ["XY_Plane"])
        sketch.MapMode = "FlatFace"
    return body, sketch


def _open_sketch(doc, sketch):
    """Resolve a sketch by name, creating a fresh one in ``body`` if the
    caller passed a body name instead (so a tool can append to an existing
    sketch or start a new one)."""
    try:
        return get_object(doc, sketch)
    except ToolError:
        body, sk = _new_sketch(doc, sketch, None)
        return sk


def _origin_obj(body, kind, base_name, base_label):
    """Resolve an Origin datum (axis/plane) by TypeId + Name prefix, which
    stays 'X_Axis' even when multiple bodies rename the internal Name to
    'X_Axis001' etc. Labels use a different spelling ('X-axis'), so Names
    are the reliable key."""
    origin = getattr(body, "Origin", None)
    if origin is None:
        raise ToolError("Body has no Origin datum objects.")
    for obj in origin.OutList:
        if obj.TypeId == kind and (obj.Name or "").startswith(base_name):
            return obj
    raise ToolError("Body has no datum '%s'." % base_label)


def _axis_obj(body, axis):
    """Map 'X'/'Y'/'Z' to the Body's origin datum axis object."""
    name = {"X": "X_Axis", "Y": "Y_Axis", "Z": "Z_Axis"}.get(str(axis).upper())
    if name is None:
        raise ToolError("'axis' must be 'X', 'Y' or 'Z', got %r." % axis)
    return _origin_obj(body, "App::Line", name, name)


def _plane_obj(body, plane):
    """Map 'XY'/'XZ'/'YZ' to the Body's origin datum plane object."""
    name = {"XY": "XY_Plane", "XZ": "XZ_Plane", "YZ": "YZ_Plane"}.get(str(plane).upper())
    if name is None:
        raise ToolError("'plane' must be 'XY', 'XZ' or 'YZ', got %r." % plane)
    return _origin_obj(body, "App::Plane", name, name)


def _fpoint(p):
    if p is None:
        return 0.0, 0.0
    return float(p[0]), float(p[1])


# ---------------------------------------------------------------------------
# Sketcher geometry
# ---------------------------------------------------------------------------

def sketch_point(doc, body, point, name=None):
    require_freecad()
    raise ToolError(
        "Standalone point geometry is not exposed by this FreeCAD build's "
        "Sketcher API - use sketch_line with zero length or a construction "
        "line instead."
    )


def sketch_line(doc, body, start, end, name=None, construction=False, attach=None):
    """Add a line segment to a (new) sketch in ``body``."""
    require_freecad()
    body, sk = _new_sketch(doc, body, name, attach=attach)
    x0, y0 = _fpoint(start)
    x1, y1 = _fpoint(end)
    sk.addGeometry(Part.LineSegment(App.Vector(x0, y0, 0), App.Vector(x1, y1, 0)),
                   bool(construction))
    return "added line %s (%s, %s) -> (%s, %s)" % (sk.Name, x0, y0, x1, y1)


def sketch_polyline(doc, body, points, name=None, attach=None):
    """Add a chain of connected line segments to a sketch."""
    require_freecad()
    body, sk = _new_sketch(doc, body, name, attach=attach)
    pts = [App.Vector(float(p[0]), float(p[1]), 0) for p in points]
    if len(pts) < 2:
        raise ToolError("'points' needs at least two [x, y] pairs.")
    geoms = [Part.LineSegment(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
    sk.addGeometry(geoms, False)
    cons = []
    for i in range(len(geoms) - 1):
        cons.append(Sketcher.Constraint("Coincident", i, 2, i + 1, 1))
    if cons:
        sk.addConstraint(cons)
    return "added polyline %s with %d segments" % (sk.Name, len(geoms))


def sketch_arc(doc, body, center, radius, start_angle, end_angle,
               name=None, construction=False, attach=None):
    """Add a circular arc (degrees) to a (new) sketch."""
    require_freecad()
    body, sk = _new_sketch(doc, body, name, attach=attach)
    cx, cy = _fpoint(center)
    R = _num(radius, "radius", 0)
    s0 = math.radians(_num(start_angle, "start_angle"))
    s1 = math.radians(_num(end_angle, "end_angle"))
    circle = Part.Circle(App.Vector(cx, cy, 0), App.Vector(0, 0, 1), R)
    sk.addGeometry(Part.ArcOfCircle(circle, s0, s1), bool(construction))
    return "added arc %s (R=%s, %s..%s deg at %s)" % (
        sk.Name, R, start_angle, end_angle, center)


def sketch_ellipse(doc, body, center, major_radius, minor_radius,
                   name=None, construction=False, attach=None):
    """Add an ellipse to a (new) sketch."""
    require_freecad()
    body, sk = _new_sketch(doc, body, name, attach=attach)
    cx, cy = _fpoint(center)
    R1 = _num(major_radius, "major_radius", 0)
    R2 = _num(minor_radius, "minor_radius", 0)
    sk.addGeometry(Part.Ellipse(App.Vector(cx, cy, 0), R1, R2),
                   bool(construction))
    return "added ellipse %s (R1=%s, R2=%s at %s)" % (
        sk.Name, R1, R2, center)


def sketch_hyperbola(doc, body, center, major_radius, minor_radius, name=None):
    require_freecad()
    raise ToolError(
        "Hyperbola geometry is not supported by this FreeCAD build's "
        "Sketcher API (Part::GeomHyperbola cannot be added to a sketch)."
    )


def sketch_parabola(doc, body, center, focal, name=None):
    require_freecad()
    raise ToolError(
        "Parabola geometry is not supported by this FreeCAD build's "
        "Sketcher API."
    )


def sketch_bspline(doc, body, control_points, name=None, attach=None):
    """Add a B-spline through the given control points to a (new) sketch."""
    require_freecad()
    body, sk = _new_sketch(doc, body, name, attach=attach)
    pts = [App.Vector(float(p[0]), float(p[1]), 0) for p in control_points]
    if len(pts) < 2:
        raise ToolError("'control_points' needs at least two [x, y] pairs.")
    curve = Part.BSplineCurve()
    curve.interpolate(pts)
    sk.addGeometry(curve, False)
    return "added B-spline %s with %d control points" % (sk.Name, len(pts))


def sketch_slot(doc, body, center, radius, length, angle=0, name=None, attach=None):
    """Add a rounded slot (two lines + two end-cap arcs) to a (new) sketch."""
    require_freecad()
    body, sk = _new_sketch(doc, body, name, attach=attach)
    cx, cy = _fpoint(center)
    R = _num(radius, "radius", 0)
    L = _num(length, "length", 0)
    a = math.radians(_num(angle, "angle"))
    if L <= 0:
        raise ToolError("'length' must be > 0 for a slot.")
    c, s = math.cos(a), math.sin(a)
    half = L / 2.0

    def wpt(lx, ly):
        # local (slot-along-X) -> world
        return (cx + lx * c - ly * s, cy + lx * s + ly * c)

    top1 = wpt(-half, R)   # A: left, +Y
    top2 = wpt(half, R)    # B: right, +Y
    bot1 = wpt(-half, -R)  # D: left, -Y
    bot2 = wpt(half, -R)   # C: right, -Y
    ctr1 = wpt(-half, 0)   # E1: left endcap center
    ctr2 = wpt(half, 0)    # E2: right endcap center

    geoms = [
        Part.LineSegment(App.Vector(top1[0], top1[1], 0),
                         App.Vector(top2[0], top2[1], 0)),
        Part.LineSegment(App.Vector(bot1[0], bot1[1], 0),
                         App.Vector(bot2[0], bot2[1], 0)),
    ]
    for cpt, start_pt, end_pt in ((ctr1, top1, bot1), (ctr2, bot2, top2)):
        s0 = math.degrees(math.atan2(start_pt[1] - cpt[1], start_pt[0] - cpt[0]))
        s1 = math.degrees(math.atan2(end_pt[1] - cpt[1], end_pt[0] - cpt[0]))
        while s1 <= s0:
            s1 += 360.0
        circle = Part.Circle(App.Vector(cpt[0], cpt[1], 0),
                             App.Vector(0, 0, 1), R)
        geoms.append(Part.ArcOfCircle(circle, math.radians(s0), math.radians(s1)))
    sk.addGeometry(geoms, False)
    return "added slot %s (R=%s, length=%s, angle=%s deg)" % (
        sk.Name, R, L, angle)


def sketch_fillet(doc, sketch, radius, edge_index1, edge_index2, name=None):
    """Round the corner between two sketch edges."""
    require_freecad()
    sk = get_object(doc, sketch)
    R = _num(radius, "radius", 0)
    try:
        sk.fillet(int(edge_index1), int(edge_index2), R)
    except AttributeError:
        raise ToolError(
            "sketch fillet is not available in this FreeCAD build - use "
            "add_fillet_feature on the solid instead."
        ) from None
    except Exception as exc:
        raise ToolError("sketch fillet failed: %s" % exc) from None
    return "rounded corner %s/%s (R=%s) in %s" % (edge_index1, edge_index2, R, sk.Name)


def sketch_chamfer(doc, sketch, size, edge_index1, edge_index2, name=None):
    require_freecad()
    raise ToolError(
        "sketch chamfer is not available in this FreeCAD build - use "
        "add_chamfer_feature on the solid instead."
    )


def sketch_construction(doc, sketch, index, construction=True):
    """Toggle a sketch geometry element between normal and construction."""
    require_freecad()
    sk = get_object(doc, sketch)
    sk.setConstruction(int(index), bool(construction))
    return "set geometry %d construction=%s in %s" % (
        index, bool(construction), sk.Name)


def add_sketch_constraint(doc, sketch, constraint_type, indices, name=None):
    """Add any Sketcher constraint by type name.

    ``indices`` is a flat list of integers passed straight to
    ``Sketcher.Constraint('<type>', *indices)``. Geometry elements are
    indexed 0..n-1; line endpoints are elements 1 (start) and 2 (end),
    circle/arc centers are element 3. Example:
    Coincident [0, 2, 1, 1], Radius [0, 10], Distance [0, 1, 1, 1, 20].
    """
    require_freecad()
    sk = get_object(doc, sketch)
    ctype = str(constraint_type).strip()
    idx = list(indices or [])
    if not ctype:
        raise ToolError("'constraint_type' is required.")
    try:
        sk.addConstraint(Sketcher.Constraint(ctype, *idx))
    except Exception as exc:
        raise ToolError(
            "bad constraint %s with indices %s: %s" % (ctype, idx, exc)
        ) from None
    return "added %s constraint (%s) to %s" % (ctype, idx, sk.Name)


# ---------------------------------------------------------------------------
# PartDesign additive primitives
# ---------------------------------------------------------------------------

def _add_primitive(doc, body, ftype, name, props, position=None):
    require_freecad()
    body = get_object(doc, body)
    feat = body.newObject(ftype, unique_name(doc, name or ftype.split("::")[-1]))
    for k, v in props.items():
        setattr(feat, k, v)
    if position is not None:
        from celidusai_tools import placement as _pl
        pl = _pl(position)
        if pl is not None:
            feat.Placement = pl
    dims = ", ".join("%s=%s" % (k, v) for k, v in props.items())
    _advance_tip(body, feat)
    return "added %s %s (%s) to %s" % (ftype.split("::")[-1], feat.Name, dims, body.Name)


def add_box(doc, body, length, width, height, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::AdditiveBox", name,
                          {"Length": _num(length, "length", 0),
                           "Width": _num(width, "width", 0),
                           "Height": _num(height, "height", 0)}, position)


def add_cylinder(doc, body, radius, height, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::AdditiveCylinder", name,
                          {"Radius": _num(radius, "radius", 0),
                           "Height": _num(height, "height", 0)}, position)


def add_sphere(doc, body, radius, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::AdditiveSphere", name,
                          {"Radius": _num(radius, "radius", 0)}, position)


def add_cone(doc, body, radius1, radius2, height, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::AdditiveCone", name,
                          {"Radius1": _num(radius1, "radius1", 0),
                           "Radius2": _num(radius2, "radius2", 0),
                           "Height": _num(height, "height", 0)}, position)


def add_ellipsoid(doc, body, radius1, radius2, radius3, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::AdditiveEllipsoid", name,
                          {"Radius1": _num(radius1, "radius1", 0),
                           "Radius2": _num(radius2, "radius2", 0),
                           "Radius3": _num(radius3, "radius3", 0)}, position)


def add_prism(doc, body, circumradius, height, polygon=6, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::AdditivePrism", name,
                          {"Polygon": int(_num(polygon, "polygon", 3)),
                           "Circumradius": _num(circumradius, "circumradius", 0),
                           "Height": _num(height, "height", 0)}, position)


def add_wedge(doc, body, xmin, xmax, ymin, ymax, zmin, zmax,
              x2min, x2max, z2min, z2max, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::AdditiveWedge", name,
                          {"Xmin": _num(xmin, "xmin"), "Xmax": _num(xmax, "xmax"),
                           "Ymin": _num(ymin, "ymin"), "Ymax": _num(ymax, "ymax"),
                           "Zmin": _num(zmin, "zmin"), "Zmax": _num(zmax, "zmax"),
                           "X2min": _num(x2min, "x2min"), "X2max": _num(x2max, "x2max"),
                           "Z2min": _num(z2min, "z2min"), "Z2max": _num(z2max, "z2max")},
                          position)


def add_torus(doc, body, radius1, radius2, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::AdditiveTorus", name,
                          {"Radius1": _num(radius1, "radius1", 0),
                           "Radius2": _num(radius2, "radius2", 0)}, position)


def add_helix(doc, body, sketch, pitch, height, left_handed=False, name=None):
    """Add a helix feature: sweeps the given sketch profile around an axis."""
    require_freecad()
    body = get_object(doc, body)
    sk = get_object(doc, sketch)
    feat = body.newObject("PartDesign::AdditiveHelix",
                          unique_name(doc, name or "Helix"))
    feat.Profile = (sk, [""])
    feat.Pitch = _num(pitch, "pitch", 0)
    feat.Height = _num(height, "height", 0)
    feat.LeftHanded = bool(left_handed)
    _advance_tip(body, feat)
    return "added AdditiveHelix %s (pitch %s, height %s) to %s" % (
        feat.Name, pitch, height, body.Name)


# ---------------------------------------------------------------------------
# PartDesign subtractive features
# ---------------------------------------------------------------------------

def add_groove(doc, body, sketch, angle=360, name=None):
    require_freecad()
    body = get_object(doc, body)
    sk = get_object(doc, sketch)
    feat = body.newObject("PartDesign::Groove", unique_name(doc, name or "Groove"))
    feat.Profile = (sk, [""])
    feat.Angle = _num(angle, "angle", 0)
    feat.Reversed = True
    _advance_tip(body, feat)
    return "added Groove %s (%s deg) to %s" % (feat.Name, angle, body.Name)


def add_sub_box(doc, body, length, width, height, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::SubtractiveBox", name,
                          {"Length": _num(length, "length", 0),
                           "Width": _num(width, "width", 0),
                           "Height": _num(height, "height", 0)}, position)


def add_sub_cylinder(doc, body, radius, height, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::SubtractiveCylinder", name,
                          {"Radius": _num(radius, "radius", 0),
                           "Height": _num(height, "height", 0)}, position)


def add_sub_sphere(doc, body, radius, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::SubtractiveSphere", name,
                          {"Radius": _num(radius, "radius", 0)}, position)


def add_sub_cone(doc, body, radius1, radius2, height, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::SubtractiveCone", name,
                          {"Radius1": _num(radius1, "radius1", 0),
                           "Radius2": _num(radius2, "radius2", 0),
                           "Height": _num(height, "height", 0)}, position)


def add_sub_prism(doc, body, circumradius, height, polygon=6, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::SubtractivePrism", name,
                          {"Polygon": int(_num(polygon, "polygon", 3)),
                           "Circumradius": _num(circumradius, "circumradius", 0),
                           "Height": _num(height, "height", 0)}, position)


def add_sub_torus(doc, body, radius1, radius2, position=None, name=None):
    return _add_primitive(doc, body, "PartDesign::SubtractiveTorus", name,
                          {"Radius1": _num(radius1, "radius1", 0),
                           "Radius2": _num(radius2, "radius2", 0)}, position)


def add_sub_helix(doc, body, sketch, pitch, height, left_handed=False, name=None):
    require_freecad()
    body = get_object(doc, body)
    sk = get_object(doc, sketch)
    feat = body.newObject("PartDesign::SubtractiveHelix",
                          unique_name(doc, name or "SubHelix"))
    feat.Profile = (sk, [""])
    feat.Pitch = _num(pitch, "pitch", 0)
    feat.Height = _num(height, "height", 0)
    feat.LeftHanded = bool(left_handed)
    _advance_tip(body, feat)
    return "added SubtractiveHelix %s (pitch %s, height %s) to %s" % (
        feat.Name, pitch, height, body.Name)


def add_sub_pipe(doc, body, sketch, path, name=None):
    """Cut a sweep of ``sketch`` along the ``path`` sketch out of the body."""
    require_freecad()
    body = get_object(doc, body)
    profile = get_object(doc, sketch)
    pathsk = get_object(doc, path)
    feat = body.newObject("PartDesign::SubtractivePipe",
                          unique_name(doc, name or "SubPipe"))
    feat.Profile = (profile, [""])
    feat.Spine = (pathsk, [""])
    feat.Solid = True
    _advance_tip(body, feat)
    return "swept %s along %s -> %s (cut)" % (profile.Name, pathsk.Name, feat.Name)


def add_sub_loft(doc, body, sketch1, sketch2, name=None):
    """Cut a loft between two sketch profiles out of the body."""
    require_freecad()
    body = get_object(doc, body)
    s1 = get_object(doc, sketch1)
    s2 = get_object(doc, sketch2)
    feat = body.newObject("PartDesign::SubtractiveLoft",
                          unique_name(doc, name or "SubLoft"))
    feat.Profile = [(s1, [""]), (s2, [""])]
    feat.Solid = True
    _advance_tip(body, feat)
    return "lofted %s and %s -> %s (cut)" % (s1.Name, s2.Name, feat.Name)


# ---------------------------------------------------------------------------
# PartDesign Hole / dress-up
# ---------------------------------------------------------------------------

def _recompute(doc):
    """Recompute the document so shape-reading features see valid base shapes.
    FreeCAD leaves newly built features with a NULL shape until a recompute,
    which breaks features that validate their base TopoShape eagerly (Hole)."""
    try:
        doc.recompute()
    except Exception:  # noqa: BLE001
        pass


def _advance_tip(body, feat):
    """Make ``feat`` the body's Tip. In this FreeCAD build, body.newObject()
    does not reliably advance the tip for dress-up / pattern / subtractive
    features, so the solid silently stays at the previous feature. Setting the
    Tip property explicitly fixes that (verified: b.Tip = pp applies a polar
    pattern that otherwise never reaches the body solid)."""
    try:
        body.Tip = feat
    except Exception:  # noqa: BLE001
        pass


def add_hole_feature(doc, body, sketch, diameter, depth, threaded=False, name=None):
    """Add a PartDesign Hole feature (drills the sketch profile in the body)."""
    require_freecad()
    body = get_object(doc, body)
    sk = get_object(doc, sketch)
    _recompute(body.Document)
    feat = body.newObject("PartDesign::Hole", unique_name(doc, name or "Hole"))
    feat.Profile = (sk, [""])
    feat.Diameter = _num(diameter, "diameter", 0)
    feat.Depth = _num(depth, "depth", 0)
    feat.Threaded = bool(threaded)
    _advance_tip(body, feat)
    return "added Hole feature %s (D=%s, depth=%s%s) to %s" % (
        feat.Name, diameter, depth, " threaded" if threaded else "", body.Name)


def _feature_obj(body, feature):
    obj = get_object(body.Document, feature)
    return obj


def add_fillet_feature(doc, body, feature, radius, edges=None, name=None):
    """Add a PartDesign Fillet feature to an existing feature in the body."""
    require_freecad()
    body = get_object(doc, body)
    feat = body.newObject("PartDesign::Fillet", unique_name(doc, name or "Fillet"))
    base = _feature_obj(body, feature)
    edge_list = ["Edge%d" % int(e) for e in (edges or [])]
    if edge_list:
        feat.Base = (base, edge_list)
    else:
        feat.UseAllEdges = True
    feat.Radius = _num(radius, "radius", 0)
    _advance_tip(body, feat)
    return "added Fillet feature %s (R=%s on %s) to %s" % (
        feat.Name, radius, feature, body.Name)


def add_chamfer_feature(doc, body, feature, size, edges=None, name=None):
    """Add a PartDesign Chamfer feature to an existing feature in the body."""
    require_freecad()
    body = get_object(doc, body)
    feat = body.newObject("PartDesign::Chamfer", unique_name(doc, name or "Chamfer"))
    base = _feature_obj(body, feature)
    edge_list = ["Edge%d" % int(e) for e in (edges or [])]
    if edge_list:
        feat.Base = (base, edge_list)
    else:
        feat.UseAllEdges = True
    feat.Size = _num(size, "size", 0)
    _advance_tip(body, feat)
    return "added Chamfer feature %s (size=%s on %s) to %s" % (
        feat.Name, size, feature, body.Name)


def add_draft(doc, body, feature, angle, neutral_plane=None,
              pull_direction=None, reversed=False, name=None):
    """Add a PartDesign Draft feature (taper) to a feature in the body."""
    require_freecad()
    body = get_object(doc, body)
    base = _feature_obj(body, feature)
    feat = body.newObject("PartDesign::Draft", unique_name(doc, name or "Draft"))
    feat.BaseFeature = base
    feat.Angle = _num(angle, "angle")
    if neutral_plane is not None:
        feat.NeutralPlane = (base, [str(neutral_plane)])
    if pull_direction is not None:
        feat.PullDirection = (base, [str(pull_direction)])
    feat.Reversed = bool(reversed)
    _advance_tip(body, feat)
    return "added Draft feature %s (angle=%s on %s) to %s" % (
        feat.Name, angle, feature, body.Name)


def add_thickness(doc, body, feature, thickness, faces=None, name=None):
    """Add a PartDesign Thickness (shell) feature to a feature in the body."""
    require_freecad()
    body = get_object(doc, body)
    base = _feature_obj(body, feature)
    feat = body.newObject("PartDesign::Thickness", unique_name(doc, name or "Thickness"))
    feat.BaseFeature = base
    feat.Value = _num(thickness, "thickness", 0)
    feat.Mode = "Skin"
    if faces:
        try:
            feat.Faces = (base, ["Face%d" % int(f) for f in faces])
        except Exception:
            pass
    _advance_tip(body, feat)
    return "added Thickness feature %s (%s mm on %s) to %s" % (
        feat.Name, thickness, feature, body.Name)


# ---------------------------------------------------------------------------
# PartDesign patterns / boolean / clone
# ---------------------------------------------------------------------------

def add_linear_pattern(doc, body, feature, direction="X", length=100,
                       occurrences=3, name=None):
    require_freecad()
    body = get_object(doc, body)
    base = _feature_obj(body, feature)
    axis = _axis_obj(body, direction)
    feat = body.newObject("PartDesign::LinearPattern",
                          unique_name(doc, name or "LinearPattern"))
    feat.Originals = [base]
    feat.Direction = (axis, [''])
    feat.Length = _num(length, "length", 0)
    feat.Occurrences = int(_num(occurrences, "occurrences", 2))
    _advance_tip(body, feat)
    return "added LinearPattern %s (along %s, %s mm x %s) to %s" % (
        feat.Name, str(direction).upper(), length, occurrences, body.Name)


def add_polar_pattern(doc, body, feature, angle=360, occurrences=6,
                      axis="Z", name=None):
    require_freecad()
    body = get_object(doc, body)
    base = _feature_obj(body, feature)
    ax = _axis_obj(body, axis)
    feat = body.newObject("PartDesign::PolarPattern",
                          unique_name(doc, name or "PolarPattern"))
    feat.Originals = [base]
    feat.Axis = (ax, [''])
    feat.Angle = _num(angle, "angle", 0)
    feat.Occurrences = int(_num(occurrences, "occurrences", 2))
    _advance_tip(body, feat)
    return "added PolarPattern %s (around %s, %s deg x %s) to %s" % (
        feat.Name, str(axis).upper(), angle, occurrences, body.Name)


def add_mirror(doc, body, feature, plane="XZ", name=None):
    require_freecad()
    body = get_object(doc, body)
    base = _feature_obj(body, feature)
    pl = _plane_obj(body, plane)
    feat = body.newObject("PartDesign::Mirrored", unique_name(doc, name or "Mirror"))
    feat.Originals = [base]
    feat.MirrorPlane = (pl, [''])
    _advance_tip(body, feat)
    return "added Mirrored %s (across %s plane) to %s" % (
        feat.Name, str(plane).upper(), body.Name)


def add_multitransform(doc, body, feature, transforms, name=None):
    """Combine existing pattern features (names from add_linear_pattern /
    add_polar_pattern / add_mirror) into one MultiTransform feature."""
    require_freecad()
    body = get_object(doc, body)
    base = _feature_obj(body, feature)
    feat = body.newObject("PartDesign::MultiTransform",
                          unique_name(doc, name or "MultiTransform"))
    feat.Originals = [base]
    items = []
    for t in transforms or []:
        items.append(get_object(doc, str(t)))
    if not items:
        raise ToolError("'transforms' must list at least one pattern name.")
    feat.Transformations = items
    _advance_tip(body, feat)
    return "added MultiTransform %s (%s) to %s" % (
        feat.Name, ", ".join(str(t) for t in transforms), body.Name)


def add_pd_boolean(doc, body, operation="Fuse", tool_bodies=None, name=None):
    """Boolean of the body against other PartDesign bodies (Fuse|Cut|Common)."""
    require_freecad()
    body = get_object(doc, body)
    feat = body.newObject("PartDesign::Boolean", unique_name(doc, name or "Boolean"))
    op = str(operation).capitalize()
    if op not in ("Fuse", "Cut", "Common"):
        raise ToolError("'operation' must be Fuse, Cut or Common, got %r." % operation)
    feat.Type = op
    tools = [get_object(doc, t) for t in (tool_bodies or [])]
    if not tools:
        raise ToolError("'tool_bodies' must list at least one body name.")
    feat.Group = tools
    _advance_tip(body, feat)
    return "added Boolean %s (%s %s) to %s" % (
        feat.Name, op, ", ".join(t.Name for t in tools), body.Name)


def add_clone(doc, body, source, name=None):
    require_freecad()
    raise ToolError(
        "PartDesign::Clone is not available in this FreeCAD build "
        "(not a document object type) - use a ShapeBinder or copy instead."
    )


# ---------------------------------------------------------------------------
# Registry / schema export
# ---------------------------------------------------------------------------

N = {"type": "number", "description": "mm"}
S = {"type": "string"}
XY = {"type": "array", "items": {"type": "number"},
      "minItems": 2, "maxItems": 2, "description": "[x, y] in mm"}
POS = {"type": "array", "items": {"type": "number"},
       "minItems": 3, "maxItems": 3, "description": "[x, y, z] in mm"}


def extrude_sketch(doc, sketch, length, direction=(0, 0, 1), name=None):
    """Extrude a 2D sketch into a solid (Part workbench, Part::Extrusion).

    Turns a profile sketch into a solid used for Part-workbench booleans
    (cut/fuse/common) - the classic 'machining' workflow seen in the
    EngineBlock example, where construction profiles are extruded and then
    boolean-cut from the stock block."""
    require_freecad()
    sk = get_object(doc, sketch)
    if not len(sk.Geometry):
        raise ToolError("Sketch %s has no geometry to extrude." % sk.Name)
    H = _num(length, "length", 0)
    d = vec(list(direction)) if isinstance(direction, (list, tuple)) else \
        {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1),
         "-X": (-1, 0, 0), "-Y": (0, -1, 0), "-Z": (0, 0, -1)}.get(
            str(direction).upper(), (0, 0, 1))
    ext = doc.addObject("Part::Extrusion", unique_name(doc, name or "Extrude"))
    ext.Base = sk
    ext.Dir = vec(list(d))
    ext.LengthFwd = H
    ext.Solid = True
    return "extruded sketch %s to %s (solid, %s mm)" % (sk.Name, ext.Name, H)


def mirror_object(doc, source, axis="X", base=(0, 0, 0), name=None):
    """Mirror an existing solid across a plane (Part workbench, Part::Mirroring).

    The plane is defined by ``axis`` (X/Y/Z) giving the plane's normal and
    ``base`` [x, y, z] a point on the plane. Used to make symmetric halves of
    a part (EngineBlock-style), then fused together."""
    require_freecad()
    src = get_object(doc, source)
    norm = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}.get(
        str(axis).upper())
    if norm is None:
        raise ToolError("'axis' must be 'X', 'Y' or 'Z', got %r." % axis)
    src.Document.recompute()
    if not (src.Shape and src.Shape.Solids):
        raise ToolError("%s has no solid shape to mirror." % source)
    mir = doc.addObject("Part::Mirroring", unique_name(doc, name or "Mirror"))
    mir.Source = src
    mir.Base = vec(list(base))
    mir.Normal = vec(list(norm))
    return "mirrored %s across %s plane -> %s" % (src.Name, axis.upper(), mir.Name)


def fuse_many(doc, objects, name=None):
    """Fuse several objects into one solid in a single step (Part::MultiFuse).
    objects is a list of object names. Booleans the shapes - the first solid
    wins placement."""
    require_freecad()
    objs = [get_object(doc, o) for o in (objects or [])]
    if len(objs) < 2:
        raise ToolError("'objects' needs at least two object names to fuse.")
    fused = doc.addObject("Part::MultiFuse", unique_name(doc, name or "Fusion"))
    fused.Shapes = objs
    return "fused %d objects into %s" % (len(objs), fused.Name)


def feature_tools():
    tools = {}

    def reg(name, description, fn, params, required=None):
        tools[name] = _tool(name, description, fn, params, required)

    reg("sketch_point", "Add a standalone point to a sketch (unsupported in "
        "this FreeCAD build).", sketch_point, {"body": S, "point": XY}, ["body", "point"])

    reg("sketch_line", "Add a line segment to a new sketch in a Body. start/"
        "end are [x, y] in mm. Returns the sketch name to reference in "
        "add_pad/add_pocket/add_groove/add_hole_feature.", sketch_line,
        {"body": S, "start": XY, "end": XY, "name": S,
         "construction": {"type": "boolean"}}, ["body", "start", "end"])

    reg("sketch_polyline", "Add a chain of connected line segments to a new "
        "sketch. points is a list of [x, y] pairs.", sketch_polyline,
        {"body": S, "points": {"type": "array", "items": XY}, "name": S},
        ["body", "points"])

    reg("sketch_arc", "Add a circular arc to a new sketch. center is [x, y], "
        "radius in mm, start_angle/end_angle in degrees (CCW from +X).",
        sketch_arc,
        {"body": S, "center": XY, "radius": N, "start_angle": N,
         "end_angle": N, "name": S, "construction": {"type": "boolean"}},
        ["body", "center", "radius", "start_angle", "end_angle"])

    reg("sketch_ellipse", "Add an ellipse to a new sketch. center [x, y], "
        "major_radius/minor_radius in mm.", sketch_ellipse,
        {"body": S, "center": XY, "major_radius": N, "minor_radius": N,
         "name": S, "construction": {"type": "boolean"}},
        ["body", "center", "major_radius", "minor_radius"])

    reg("sketch_hyperbola", "Add a hyperbola (unsupported in this FreeCAD "
        "build).", sketch_hyperbola,
        {"body": S, "center": XY, "major_radius": N, "minor_radius": N},
        ["body", "center", "major_radius", "minor_radius"])

    reg("sketch_parabola", "Add a parabola (unsupported in this FreeCAD "
        "build).", sketch_parabola,
        {"body": S, "center": XY, "focal": N}, ["body", "center", "focal"])

    reg("sketch_bspline", "Add a B-spline curve through the given control "
        "points (list of [x, y]) to a new sketch.", sketch_bspline,
        {"body": S,
         "control_points": {"type": "array", "items": XY}, "name": S},
        ["body", "control_points"])

    reg("sketch_slot", "Add a rounded slot (two straight sides + two "
        "half-circle end caps) to a new sketch. center [x, y], radius of the "
        "end caps, total length, angle in degrees.", sketch_slot,
        {"body": S, "center": XY, "radius": N, "length": N, "angle": N,
         "name": S}, ["body", "center", "radius", "length"])

    reg("sketch_fillet", "Round the corner between two sketch edges. "
        "edge_index1/edge_index2 are geometry indices, radius in mm.",
        sketch_fillet,
        {"sketch": S, "radius": N, "edge_index1": N, "edge_index2": N,
         "name": S}, ["sketch", "radius", "edge_index1", "edge_index2"])

    reg("sketch_chamfer", "Bevel a sketch corner (unsupported in this FreeCAD "
        "build).", sketch_chamfer,
        {"sketch": S, "size": N, "edge_index1": N, "edge_index2": N},
        ["sketch", "size", "edge_index1", "edge_index2"])

    reg("sketch_construction", "Toggle a sketch geometry element between "
        "normal and construction. index is the geometry index.",
        sketch_construction,
        {"sketch": S, "index": N,
         "construction": {"type": "boolean"}}, ["sketch", "index"])

    reg("add_sketch_constraint", "Add any Sketcher constraint by type name to "
        "a sketch. constraint_type is e.g. Coincident, Tangent, Perpendicular, "
        "Parallel, Equal, Symmetric, Angle, Distance, DistanceX, DistanceY, "
        "Radius, Diameter, PointOnObject, Horizontal, Vertical, Block, Lock, "
        "SnellsLaw, InternalAlignment. indices is the flat int list passed to "
        "Sketcher.Constraint - line endpoints are 1 (start)/2 (end), circle/"
        "arc centers are 3. Radius needs only [geoId, value]; Distance needs "
        "[geo1, pt1, geo2, pt2, value].", add_sketch_constraint,
        {"sketch": S, "constraint_type": S,
         "indices": {"type": "array", "items": {"type": "number"}}},
        ["sketch", "constraint_type", "indices"])

    # --- additive primitives ---
    reg("add_box", "Add a PartDesign AdditiveBox primitive feature to a Body "
        "(length/width/height mm, optional position [x,y,z]).",
        add_box, {"body": S, "length": N, "width": N, "height": N,
                  "position": POS, "name": S}, ["body", "length", "width", "height"])

    reg("add_cylinder", "Add a PartDesign AdditiveCylinder primitive (radius/"
        "height mm).", add_cylinder,
        {"body": S, "radius": N, "height": N, "position": POS, "name": S},
        ["body", "radius", "height"])

    reg("add_sphere", "Add a PartDesign AdditiveSphere primitive (radius mm).",
        add_sphere, {"body": S, "radius": N, "position": POS, "name": S},
        ["body", "radius"])

    reg("add_cone", "Add a PartDesign AdditiveCone primitive (radius1/radius2/"
        "height mm).", add_cone,
        {"body": S, "radius1": N, "radius2": N, "height": N,
         "position": POS, "name": S}, ["body", "radius1", "radius2", "height"])

    reg("add_ellipsoid", "Add a PartDesign AdditiveEllipsoid primitive "
        "(three radii mm).", add_ellipsoid,
        {"body": S, "radius1": N, "radius2": N, "radius3": N,
         "position": POS, "name": S}, ["body", "radius1", "radius2", "radius3"])

    reg("add_prism", "Add a PartDesign AdditivePrism (regular polygon prism): "
        "circumradius mm, height mm, polygon = number of sides (default 6).",
        add_prism,
        {"body": S, "circumradius": N, "height": N, "polygon": N,
         "position": POS, "name": S}, ["body", "circumradius", "height"])

    reg("add_wedge", "Add a PartDesign AdditiveWedge primitive (10 bounds in "
        "mm: xmin xmax ymin ymax zmin zmax x2min x2max z2min z2max).",
        add_wedge,
        {"body": S, "xmin": N, "xmax": N, "ymin": N, "ymax": N,
         "zmin": N, "zmax": N, "x2min": N, "x2max": N, "z2min": N,
         "z2max": N, "position": POS, "name": S},
        ["body", "xmin", "xmax", "ymin", "ymax", "zmin", "zmax",
         "x2min", "x2max", "z2min", "z2max"])

    reg("add_torus", "Add a PartDesign AdditiveTorus primitive (radius1 major/"
        "radius2 minor mm).", add_torus,
        {"body": S, "radius1": N, "radius2": N, "position": POS, "name": S},
        ["body", "radius1", "radius2"])

    reg("add_helix", "Add a PartDesign AdditiveHelix: sweeps the given sketch "
        "profile (circle) up a helix with pitch/height mm.",
        add_helix,
        {"body": S, "sketch": S, "pitch": N, "height": N,
         "left_handed": {"type": "boolean"}, "name": S},
        ["body", "sketch", "pitch", "height"])

    # --- subtractive features ---
    reg("add_groove", "Add a PartDesign Groove (subtractive revolution): "
        "revolves the sketch profile by angle degrees to cut material.",
        add_groove,
        {"body": S, "sketch": S, "angle": N, "name": S},
        ["body", "sketch"])

    reg("add_sub_box", "Add a PartDesign SubtractiveBox primitive (cuts a box "
        "out of the body).", add_sub_box,
        {"body": S, "length": N, "width": N, "height": N, "position": POS,
         "name": S}, ["body", "length", "width", "height"])

    reg("add_sub_cylinder", "Add a PartDesign SubtractiveCylinder primitive.",
        add_sub_cylinder,
        {"body": S, "radius": N, "height": N, "position": POS, "name": S},
        ["body", "radius", "height"])

    reg("add_sub_sphere", "Add a PartDesign SubtractiveSphere primitive.",
        add_sub_sphere, {"body": S, "radius": N, "position": POS, "name": S},
        ["body", "radius"])

    reg("add_sub_cone", "Add a PartDesign SubtractiveCone primitive.",
        add_sub_cone,
        {"body": S, "radius1": N, "radius2": N, "height": N, "position": POS,
         "name": S}, ["body", "radius1", "radius2", "height"])

    reg("add_sub_prism", "Add a PartDesign SubtractivePrism primitive.",
        add_sub_prism,
        {"body": S, "circumradius": N, "height": N, "polygon": N,
         "position": POS, "name": S}, ["body", "circumradius", "height"])

    reg("add_sub_torus", "Add a PartDesign SubtractiveTorus primitive.",
        add_sub_torus,
        {"body": S, "radius1": N, "radius2": N, "position": POS, "name": S},
        ["body", "radius1", "radius2"])

    reg("add_sub_helix", "Add a PartDesign SubtractiveHelix (cuts a helix of "
        "the sketch profile).", add_sub_helix,
        {"body": S, "sketch": S, "pitch": N, "height": N,
         "left_handed": {"type": "boolean"}, "name": S},
        ["body", "sketch", "pitch", "height"])

    reg("add_sub_pipe", "Add a PartDesign SubtractivePipe (cut a sweep of "
        "sketch along the path sketch out of the body).", add_sub_pipe,
        {"body": S, "sketch": S, "path": S, "name": S},
        ["body", "sketch", "path"])

    reg("add_sub_loft", "Add a PartDesign SubtractiveLoft (cut a loft between "
        "two sketch profiles out of the body).", add_sub_loft,
        {"body": S, "sketch1": S, "sketch2": S, "name": S},
        ["body", "sketch1", "sketch2"])

    # --- hole + dress-up ---
    reg("add_hole_feature", "Add a PartDesign Hole feature that drills the "
        "given sketch profile (a circle) into the body. diameter/depth mm, "
        "threaded optional.", add_hole_feature,
        {"body": S, "sketch": S, "diameter": N, "depth": N,
         "threaded": {"type": "boolean"}, "name": S},
        ["body", "sketch", "diameter", "depth"])

    reg("add_fillet_feature", "Add a PartDesign Fillet feature rounding the "
        "edges of an existing feature (by name) in the Body. radius mm, edges "
        "optional list of edge indices; omit edges to round all.",
        add_fillet_feature,
        {"body": S, "feature": S, "radius": N,
         "edges": {"type": "array", "items": {"type": "number"}}, "name": S},
        ["body", "feature", "radius"])

    reg("add_chamfer_feature", "Add a PartDesign Chamfer feature beveling the "
        "edges of an existing feature in the Body. size mm, edges optional. "
        "Known kernel quirk: a Chamfer created AFTER a Fillet produces a NULL "
        "shape in FreeCAD 1.1.1 - chamfer BEFORE any fillet, or only one of "
        "the two.", add_chamfer_feature,
        {"body": S, "feature": S, "size": N,
         "edges": {"type": "array", "items": {"type": "number"}}, "name": S},
        ["body", "feature", "size"])

    reg("add_draft", "Add a PartDesign Draft (taper) to a feature: angle in "
        "degrees, optional neutral_plane/pull_direction face names.",
        add_draft,
        {"body": S, "feature": S, "angle": N,
         "neutral_plane": S, "pull_direction": S,
         "reversed": {"type": "boolean"}, "name": S},
        ["body", "feature", "angle"])

    reg("add_thickness", "Add a PartDesign Thickness (shell) feature to a "
        "feature in the Body. thickness mm, optional faces list to open.",
        add_thickness,
        {"body": S, "feature": S, "thickness": N,
         "faces": {"type": "array", "items": {"type": "number"}}, "name": S},
        ["body", "feature", "thickness"])

    # --- patterns / boolean / clone ---
    reg("add_linear_pattern", "Repeat a feature along a straight line: "
        "direction 'X'/'Y'/'Z', length mm, occurrences count.",
        add_linear_pattern,
        {"body": S, "feature": S, "direction": S, "length": N,
         "occurrences": N, "name": S},
        ["body", "feature", "length", "occurrences"])

    reg("add_polar_pattern", "Repeat a feature around an axis: axis 'X'/'Y'/"
        "'Z', angle degrees, occurrences count.", add_polar_pattern,
        {"body": S, "feature": S, "angle": N, "occurrences": N,
         "axis": S, "name": S},
        ["body", "feature", "angle", "occurrences"])

    reg("add_mirror", "Mirror a feature across a body datum plane: plane "
        "'XY'/'XZ'/'YZ'.", add_mirror,
        {"body": S, "feature": S, "plane": S, "name": S},
        ["body", "feature"])

    reg("add_multitransform", "Combine existing pattern features (names "
        "returned by add_linear_pattern/add_polar_pattern/add_mirror) into "
        "one MultiTransform. transforms is a list of those names.",
        add_multitransform,
        {"body": S, "feature": S,
         "transforms": {"type": "array", "items": S}, "name": S},
        ["body", "feature", "transforms"])

    reg("add_pd_boolean", "Boolean of this Body against other PartDesign "
        "bodies: operation Fuse|Cut|Common, tool_bodies list of body names.",
        add_pd_boolean,
        {"body": S, "operation": S,
         "tool_bodies": {"type": "array", "items": S}, "name": S},
        ["body", "operation", "tool_bodies"])

    reg("add_clone", "Clone a body (unsupported in this FreeCAD build).",
        add_clone, {"body": S, "source": S}, ["body", "source"])

    # --- Part workbench: complex-model machining (EngineBlock-style) ---
    reg("extrude_sketch", "Extrude a 2D sketch into a solid (Part::Extrusion). "
        "Use with cut/fuse/common to machine complex cross-sections out of a "
        "stock block: sketch a profile, extrude it, then cut the result from "
        "the solid.", extrude_sketch,
        {"sketch": S, "length": N, "direction": S,
         "name": S}, ["sketch", "length"])

    reg("mirror_object", "Mirror an existing solid across a plane to make a "
        "symmetric half (Part::Mirroring). axis X/Y/Z is the plane normal, "
        "base [x,y,z] is a point on the plane (default origin). Fuse the "
        "mirrored copy back for a symmetric part.", mirror_object,
        {"source": S, "axis": S, "base": POS, "name": S}, ["source", "axis"])

    reg("fuse_many", "Fuse two or more objects into one solid in a single "
        "step (Part::MultiFuse). objects is a list of object names.",
        fuse_many, {"objects": {"type": "array", "items": S}, "name": S},
        ["objects"])

    return tools
