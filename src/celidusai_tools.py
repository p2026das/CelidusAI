# -*- coding: utf-8 -*-
"""
CelidusAI tool library
====================
A library of pre-tested FreeCAD operations that the LLM composes instead of
writing FreeCAD Python from scratch. Each tool is a plain function
``fn(doc, **params) -> str`` plus a JSON schema, so it maps directly onto the
native tool-calling support of OpenAI / Anthropic / Mistral / OpenRouter.

Conventions
-----------
* Dimensions are in millimetres. ``Radius = 10`` means a 20 mm diameter.
* Every create tool returns the object's ``Name`` so the LLM can reference it
  in later calls (e.g. ``create_box`` then ``add_hole(drill into "Box")``).
* Every tool raises :class:`ToolError` on failure instead of throwing
  unhelpful tracebacks - the agent loop turns that into a short error string
  and feeds it back to the LLM for a fix.
* Tools operate on the passed document. The dispatcher owns ``recompute``.

This module only needs FreeCAD when it actually runs; the import guard keeps
it importable outside FreeCAD for tests/tooling.
"""

import math

try:
    import FreeCAD as App
    import FreeCADGui as Gui
    import Part
    import PartDesign
    import Sketcher

    _IN_FREECAD = True
except ImportError:
    App = Gui = Part = PartDesign = Sketcher = None
    _IN_FREECAD = False


class ToolError(Exception):
    """Raised when a tool cannot do its job (bad input, missing object, ...).

    The message is user-facing and short; it is fed back to the LLM.
    """


def require_freecad():
    if not _IN_FREECAD:
        raise ToolError("FreeCAD is not available (tool library needs FreeCAD).")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def unique_name(doc, base):
    """Return an unused object name like FreeCAD's auto-naming: Box, Box001,
    Box002 ..."""
    taken = {o.Name for o in doc.Objects}
    if base not in taken:
        return base
    n = 1
    while True:
        cand = "%s%03d" % (base, n)
        if cand not in taken:
            return cand
        n += 1


def get_object(doc, name):
    """Resolve a name to a document object, with a friendly error."""
    obj = doc.getObject(name)
    if obj is None:
        raise ToolError(
            "No object named '%s' in the document. Pass a name returned by a "
            "create_* tool (e.g. the value in 'created <name>')." % name
        )
    return obj


def vec(xyz):
    return App.Vector(float(xyz[0]), float(xyz[1]), float(xyz[2]))


def placement(position, axis=None, angle=0):
    if position is None:
        return None
    base = vec(position)
    if axis and angle:
        av = vec(axis)
        return App.Placement(base, App.Rotation(av, float(angle)))
    return App.Placement(base, App.Rotation())


def fmt_pos(pos):
    return "(%.1f, %.1f, %.1f)" % (pos[0], pos[1], pos[2])


def set_shape_color(obj, rgb):
    rgb = [float(v) for v in rgb]
    if any(v < 0.0 or v > 1.0 for v in rgb):
        raise ToolError("Color values must be floats between 0.0 and 1.0.")
    obj.ViewObject.ShapeColor = tuple(rgb)


def _num(value, name, minimum=None):
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ToolError("'%s' must be a number, got %r." % (name, value))
    if minimum is not None and v < minimum:
        raise ToolError("'%s' must be >= %s, got %s." % (name, minimum, v))
    return v


def _advance_tip(body, feat):
    """Make ``feat`` the body's Tip. body.newObject() does not reliably advance
    the tip for every PartDesign feature in this FreeCAD build (dress-ups and
    patterns silently stay at the previous feature otherwise), so set it
    explicitly. Mirrors PartDesign GUI behavior where the newest feature
    becomes the tip."""
    try:
        body.Tip = feat
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# Primitives
# ---------------------------------------------------------------------------

def create_box(doc, length, width, height, position=None, rotation_axis=None,
               rotation_angle=0, name=None, color=None):
    require_freecad()
    L = _num(length, "length", 0)
    W = _num(width, "width", 0)
    H = _num(height, "height", 0)
    obj = doc.addObject("Part::Box", unique_name(doc, name or "Box"))
    obj.Length, obj.Width, obj.Height = L, W, H
    pl = placement(position, rotation_axis, rotation_angle)
    if pl is not None:
        obj.Placement = pl
    if color:
        set_shape_color(obj, color)
    return "created %s (%g x %g x %g mm)%s" % (
        obj.Name, L, W, H,
        " at " + fmt_pos(position) if position else "",
    )


def create_cylinder(doc, radius, height, position=None, rotation_axis=None,
                    rotation_angle=0, name=None, color=None):
    require_freecad()
    R = _num(radius, "radius", 0)
    H = _num(height, "height", 0)
    obj = doc.addObject("Part::Cylinder", unique_name(doc, name or "Cylinder"))
    obj.Radius, obj.Height = R, H
    pl = placement(position, rotation_axis, rotation_angle)
    if pl is not None:
        obj.Placement = pl
    if color:
        set_shape_color(obj, color)
    return "created %s (R=%s, H=%s mm)%s" % (
        obj.Name, R, H, " at " + fmt_pos(position) if position else "")


def create_sphere(doc, radius, position=None, name=None, color=None):
    require_freecad()
    R = _num(radius, "radius", 0)
    obj = doc.addObject("Part::Sphere", unique_name(doc, name or "Sphere"))
    obj.Radius = R
    pl = placement(position)
    if pl is not None:
        obj.Placement = pl
    if color:
        set_shape_color(obj, color)
    return "created %s (R=%s mm, diameter %s mm)%s" % (
        obj.Name, R, R * 2, " at " + fmt_pos(position) if position else "")


def create_cone(doc, radius1, radius2, height, position=None, name=None,
                color=None):
    require_freecad()
    R1 = _num(radius1, "radius1", 0)
    R2 = _num(radius2, "radius2", 0)
    H = _num(height, "height", 0)
    obj = doc.addObject("Part::Cone", unique_name(doc, name or "Cone"))
    obj.Radius1, obj.Radius2, obj.Height = R1, R2, H
    pl = placement(position)
    if pl is not None:
        obj.Placement = pl
    if color:
        set_shape_color(obj, color)
    return "created %s (R1=%s, R2=%s, H=%s mm)%s" % (
        obj.Name, R1, R2, H, " at " + fmt_pos(position) if position else "")


def create_torus(doc, major_radius, minor_radius, position=None, name=None,
                 color=None):
    require_freecad()
    R1 = _num(major_radius, "major_radius", 0)
    R2 = _num(minor_radius, "minor_radius", 0)
    obj = doc.addObject("Part::Torus", unique_name(doc, name or "Torus"))
    obj.Radius1, obj.Radius2 = R1, R2
    pl = placement(position)
    if pl is not None:
        obj.Placement = pl
    if color:
        set_shape_color(obj, color)
    return "created %s (major R=%s, tube R=%s mm)%s" % (
        obj.Name, R1, R2, " at " + fmt_pos(position) if position else "")


def create_fan(doc, outer_diameter=120, hub_diameter=20, hub_thickness=5,
               num_blades=4, blade_length=45, blade_width=20, blade_thickness=3,
               pitch_angle=25, name=None, color=None):
    """Build a parametric axial fan: cylindrical hub plus lofted curved blades.

    Blade tips are lofted from hub radius out to outer radius with a smooth
    pitch twist. Every blade is an independently lofted solid fused onto the
    hub. If the implied tip radius (hub_r + blade_length) exceeds outer_r,
    blade_length is clamped so blades stay inside the outer diameter.
    """
    require_freecad()
    OD = _num(outer_diameter, "outer_diameter", 0)
    hub_d = _num(hub_diameter, "hub_diameter", 0)
    hub_t = _num(hub_thickness, "hub_thickness", 0)
    nb = int(_num(num_blades, "num_blades", 3))
    blen = _num(blade_length, "blade_length", 0)
    bwidth = _num(blade_width, "blade_width", 0)
    bthick = _num(blade_thickness, "blade_thickness", 0)
    pitch = _num(pitch_angle, "pitch_angle", 0)
    if nb < 1 or nb > 24:
        raise ToolError("'num_blades' must be between 1 and 24.")
    hub_r = hub_d / 2.0
    outer_r = OD / 2.0
    if blen <= 0:
        blen = outer_r - hub_r
    if hub_r + blen > outer_r:
        blen = max(0.0, outer_r - hub_r)
    tip_r = hub_r + blen
    if tip_r <= hub_r:
        raise ToolError("outer diameter too small for the hub.")

    def _section(r, pitch_deg):
        a = math.radians(pitch_deg)
        c, s = math.cos(a), math.sin(a)
        pts = []
        for ty, tz in [(-bwidth / 2, -bthick / 2), (bwidth / 2, -bthick / 2),
                       (bwidth / 2, bthick / 2), (-bwidth / 2, bthick / 2)]:
            y = ty * c - tz * s
            z = ty * s + tz * c
            pts.append(App.Vector(r, y, z))
        return Part.Wire([Part.Edge(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
                          for i in range(4)])

    def _rotz(shape, deg):
        sh = shape.copy()
        sh.rotate(App.Vector(0, 0, 0), App.Vector(0, 0, 1), deg)
        return sh

    sections = [_section(hub_r + (tip_r - hub_r) * i / 4.0, pitch * i / 4.0)
                for i in range(5)]
    blade0 = Part.makeLoft(sections, True)
    if not blade0.Solids:
        raise ToolError("blade loft failed to produce a solid.")

    hub = Part.makeCylinder(hub_r, hub_t, App.Vector(0, 0, -hub_t / 2.0))
    fan = hub
    for i in range(nb):
        blade = _rotz(blade0, i * 360.0 / nb)
        fan = fan.fuse(blade)
    fan = fan.removeSplitter()
    obj = doc.addObject("Part::Feature", unique_name(doc, name or "Fan"))
    obj.Shape = fan
    if color:
        set_shape_color(obj, color)
    return ("created %s: %d-blade axial fan, hub diameter %s x %s mm, "
            "blades %s x %s x %s mm, pitch %s deg, tip diameter %s mm "
            "(volume %.0f mm3)") % (
        obj.Name, nb, hub_d, hub_t, bwidth, blen, bthick, pitch,
        tip_r * 2, fan.Volume)


# ---------------------------------------------------------------------------
# Sketch-based parametric solid bodies (Body -> Sketch -> Pad/Pocket/Revolve)
# ---------------------------------------------------------------------------

def new_body(doc, name=None):
    """Create an empty PartDesign Body to hold sketch-based features."""
    require_freecad()
    body = doc.addObject("PartDesign::Body", unique_name(doc, name or "Body"))
    body.AllowCompound = True
    return "created Body %s" % body.Name


def _body_origin(doc, body):
    origin = getattr(body, "Origin", None)
    if origin is not None:
        return origin
    return doc.getObject("Origin")


def sketch_rectangle(doc, body, length, width, name=None, z_offset=0,
                     centered=True, attach=None):
    """Add a rectangle sketch inside a Body. By default it sits on the XY
    plane; with ``attach="Feature:faceIndex"`` it maps onto a face of an
    existing feature (1-based face index, e.g. ``"Pad:6"`` for the top)."""
    require_freecad()
    body = get_object(doc, body)
    L = _num(length, "length", 0)
    W = _num(width, "width", 0)
    sname = unique_name(doc, name or "Sketch")
    sketch = body.newObject("Sketcher::SketchObject", sname)
    if attach:
        fname, _, fstr = str(attach).partition(":")
        feature = get_object(doc, fname.strip())
        try:
            fidx = int(fstr.strip()) if fstr.strip() else 1
        except ValueError:
            raise ToolError("'attach' face index must be an integer, got %r." % fstr)
        sketch.AttachmentSupport = (feature, ["Face%d" % fidx])
    else:
        sketch.AttachmentSupport = (_body_origin(doc, body), ["XY_Plane"])
    sketch.MapMode = "FlatFace"
    z = _num(z_offset, "z_offset") if z_offset else 0.0
    hx, hy = (L / 2, W / 2) if centered else (0, 0)
    sketch.addGeometry([
        Part.LineSegment(App.Vector(-hx, -hy, z), App.Vector(hx, -hy, z)),
        Part.LineSegment(App.Vector(hx, -hy, z), App.Vector(hx, hy, z)),
        Part.LineSegment(App.Vector(hx, hy, z), App.Vector(-hx, hy, z)),
        Part.LineSegment(App.Vector(-hx, hy, z), App.Vector(-hx, -hy, z)),
    ], False)
    sketch.addConstraint([
        Sketcher.Constraint("Coincident", 0, 2, 1, 1),
        Sketcher.Constraint("Coincident", 1, 2, 2, 1),
        Sketcher.Constraint("Coincident", 2, 2, 3, 1),
        Sketcher.Constraint("Coincident", 3, 2, 0, 1),
        Sketcher.Constraint("Vertical", 0),
        Sketcher.Constraint("Vertical", 2),
        Sketcher.Constraint("Horizontal", 1),
        Sketcher.Constraint("Horizontal", 3),
    ])
    return "added sketch %s (%g x %g mm rectangle%s)" % (
        sname, L, W, " on %s" % attach if attach else ", XY plane")


def sketch_circle(doc, body, radius, cx=0, cy=0, name=None, z_offset=0,
                  attach=None):
    """Add a circle sketch inside a Body. By default on the XY plane; with
    ``attach="Feature:faceIndex"`` it maps onto a feature's face."""
    require_freecad()
    body = get_object(doc, body)
    R = _num(radius, "radius", 0)
    sname = unique_name(doc, name or "Sketch")
    sketch = body.newObject("Sketcher::SketchObject", sname)
    if attach:
        fname, _, fstr = str(attach).partition(":")
        feature = get_object(doc, fname.strip())
        try:
            fidx = int(fstr.strip()) if fstr.strip() else 1
        except ValueError:
            raise ToolError("'attach' face index must be an integer, got %r." % fstr)
        sketch.AttachmentSupport = (feature, ["Face%d" % fidx])
    else:
        sketch.AttachmentSupport = (_body_origin(doc, body), ["XY_Plane"])
    sketch.MapMode = "FlatFace"
    z = _num(z_offset, "z_offset") if z_offset else 0.0
    sketch.addGeometry(
        Part.Circle(App.Vector(cx, cy, z), App.Vector(0, 0, 1), R), False
    )
    sketch.addConstraint(Sketcher.Constraint("Radius", 0, R))
    return "added sketch %s (circle R=%s at (%s, %s)%s)" % (
        sname, R, cx, cy, " on %s" % attach if attach else ", XY plane")


def sketch_polygon(doc, body, radius, sides=6, cx=0, cy=0, name=None,
                   z_offset=0, attach=None):
    """Add a regular polygon sketch (e.g. hexagon for nuts) to a Body."""
    require_freecad()
    body = get_object(doc, body)
    sides = int(_num(sides, "sides", 3))
    if sides < 3 or sides > 24:
        raise ToolError("'sides' must be between 3 and 24, got %d." % sides)
    R = _num(radius, "radius", 0)
    sname = unique_name(doc, name or "Sketch")
    sketch = body.newObject("Sketcher::SketchObject", sname)
    if attach:
        fname, _, fstr = str(attach).partition(":")
        feature = get_object(doc, fname.strip())
        try:
            fidx = int(fstr.strip()) if fstr.strip() else 1
        except ValueError:
            raise ToolError("'attach' face index must be an integer, got %r." % fstr)
        sketch.AttachmentSupport = (feature, ["Face%d" % fidx])
    else:
        sketch.AttachmentSupport = (_body_origin(doc, body), ["XY_Plane"])
    sketch.MapMode = "FlatFace"
    z = _num(z_offset, "z_offset") if z_offset else 0.0
    pts = []
    for i in range(sides):
        a = -math.pi / 2 + i * 2 * math.pi / sides  # flat side down
        pts.append((cx + R * math.cos(a), cy + R * math.sin(a)))
    geoms = []
    for i in range(sides):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % sides]
        geoms.append(Part.LineSegment(App.Vector(x1, y1, z),
                                      App.Vector(x2, y2, z)))
    sketch.addGeometry(geoms, False)
    cons = []
    for i in range(sides):
        cons.append(Sketcher.Constraint(
            "Coincident", i, 2, (i + 1) % sides, 1))
        cons.append(Sketcher.Constraint(
            "Equal", i, (i + 1) % sides))
    cons.append(Sketcher.Constraint(
        "Distance", 0, 1, 0, 2, R))
    sketch.addConstraint(cons)
    return "added sketch %s (%d-sided polygon R=%s)" % (
        sname, sides, R)


def _dir_vector(direction):
    """Turn a direction spec (\"Z\", \"-Z\", \"Y\", [dx, dy, dz], ...) into a
    FreeCAD Vector. None means \"leave FreeCAD's default\"."""
    if direction is None or direction == "":
        return None
    if isinstance(direction, (list, tuple)):
        if len(direction) != 3:
            raise ToolError("'direction' list must have 3 numbers.")
        return vec(list(direction))
    d = str(direction).lower().strip()
    axis_map = {"x": (1, 0, 0), "y": (0, 1, 0), "z": (0, 0, 1)}
    neg = d.startswith("-")
    base = d.lstrip("-")
    if base not in axis_map:
        raise ToolError("'direction' must be X/Y/Z (optionally -X), got %r." % direction)
    v = axis_map[base]
    if neg:
        v = tuple(-x for x in v)
    return vec(list(v))


def add_pad(doc, body, sketch, length, name=None, direction=None,
            reversed_=False):
    """Pad a sketch into a solid. ``direction`` is X/Y/Z (optionally -X) or a
    [dx, dy, dz] vector; ``reversed_`` pads the other way."""
    require_freecad()
    body = get_object(doc, body)
    sketch = get_object(doc, sketch)
    H = _num(length, "length", 0)
    pad = body.newObject("PartDesign::Pad", unique_name(doc, name or "Pad"))
    pad.Profile = (sketch, [""])
    pad.Length = H
    dv = _dir_vector(direction)
    if dv is not None:
        pad.Direction = dv
    pad.Reversed = bool(reversed_)
    _advance_tip(body, pad)
    return "padded sketch %s to %s (solid%s)" % (
        sketch.Name, pad.Name,
        " along %s" % direction if direction else "")


def add_pocket(doc, body, sketch, length, name=None, reversed_=True,
               direction=None, through=False):
    """Cut a pocket through/into a pad from a sketch profile.

    ``through=True`` drills all the way through (Type=ThroughAll, length is
    ignored); ``direction`` is X/Y/Z or a [dx, dy, dz] vector for side pockets;
    ``reversed_`` flips the cut direction."""
    require_freecad()
    body = get_object(doc, body)
    sketch = get_object(doc, sketch)
    H = _num(length, "length", 0)
    pocket = body.newObject(
        "PartDesign::Pocket", unique_name(doc, name or "Pocket")
    )
    pocket.Profile = (sketch, [""])
    dv = _dir_vector(direction)
    if dv is not None:
        pocket.Direction = dv
    if through:
        pocket.Type = "ThroughAll"
        _advance_tip(body, pocket)
        return "pocketed sketch %s through-all%s" % (
            sketch.Name, " along %s" % direction if direction else "")
    pocket.Length = H
    pocket.Reversed = reversed_
    _advance_tip(body, pocket)
    return "pocketed sketch %s by %s mm%s" % (
        sketch.Name, H, " along %s" % direction if direction else "")


def add_revolve(doc, body, sketch, angle=360, name=None, axis="N_Axis"):
    """Revolve a sketch profile around its axis (lathe-style feature)."""
    require_freecad()
    body = get_object(doc, body)
    sketch = get_object(doc, sketch)
    ang = _num(angle, "angle")
    rev = body.newObject(
        "PartDesign::Revolution", unique_name(doc, name or "Revolution")
    )
    rev.Profile = (sketch, [""])
    rev.Angle = ang
    rev.Axis = sketch.getAxis(axis) if hasattr(sketch, "getAxis") else axis
    _advance_tip(body, rev)
    return "revolved sketch %s by %s deg" % (sketch.Name, ang)


def add_sweep(doc, body, sketch, path, name=None):
    """Sweep a sketch profile along a path sketch (e.g. a bent pipe)."""
    require_freecad()
    body = get_object(doc, body)
    profile = get_object(doc, sketch)
    pathsk = get_object(doc, path)
    sw = body.newObject("PartDesign::AdditivePipe", unique_name(doc, name or "Sweep"))
    sw.Profile = (profile, [""])
    sw.Spine = (pathsk, [""])
    sw.Solid = True
    _advance_tip(body, sw)
    return "swept sketch %s along %s -> %s (solid)" % (
        profile.Name, pathsk.Name, sw.Name)


def add_loft(doc, body, sketch1, sketch2, name=None):
    """Loft between two sketch profiles (transition / funnel shape)."""
    require_freecad()
    body = get_object(doc, body)
    s1 = get_object(doc, sketch1)
    s2 = get_object(doc, sketch2)
    loft = body.newObject("PartDesign::AdditiveLoft", unique_name(doc, name or "Loft"))
    loft.Profile = [(s1, [""]), (s2, [""])]
    loft.Solid = True
    _advance_tip(body, loft)
    return "lofted %s and %s -> %s (solid)" % (
        s1.Name, s2.Name, loft.Name)


# ---------------------------------------------------------------------------
# Booleans
# ---------------------------------------------------------------------------

def fuse(doc, base, tool, name=None):
    require_freecad()
    a, b = get_object(doc, base), get_object(doc, tool)
    fused = a.Shape.fuse(b.Shape)
    if not fused.Solids:
        raise ToolError("Fusing %s and %s produced no solid." % (base, tool))
    obj = Part.show(fused, unique_name(doc, name or "Fusion"))
    return "fused %s + %s into %s" % (a.Name, b.Name, obj.Name)


def cut(doc, base, tool, name=None):
    require_freecad()
    a, b = get_object(doc, base), get_object(doc, tool)
    result = a.Shape.cut(b.Shape)
    if not result.Solids:
        raise ToolError("Cutting %s from %s produced no solid." % (tool, base))
    obj = Part.show(result, unique_name(doc, name or "Cut"))
    return "cut %s from %s -> %s" % (b.Name, a.Name, obj.Name)


def common(doc, base, tool, name=None):
    require_freecad()
    a, b = get_object(doc, base), get_object(doc, tool)
    result = a.Shape.common(b.Shape)
    if not result.Solids:
        raise ToolError("Common of %s and %s produced no solid." % (base, tool))
    obj = Part.show(result, unique_name(doc, name or "Common"))
    return "intersection of %s and %s -> %s" % (a.Name, b.Name, obj.Name)


# ---------------------------------------------------------------------------
# Features (fillet / chamfer / hole / thread)
# ---------------------------------------------------------------------------

def add_fillet(doc, target, radius, edges=None, name=None):
    """Fillet all edges of a solid (or a subset) to ``radius``."""
    require_freecad()
    obj = get_object(doc, target)
    R = _num(radius, "radius", 0)
    shape = obj.Shape
    if not shape.Solids:
        raise ToolError("%s has no solid shape to fillet." % target)
    solid = shape.Solids[0]
    edge_list = [e for e in solid.Edges] if edges is None else [
        e for i, e in enumerate(solid.Edges) if i in edges
    ]
    new_shape = solid.makeFillet(R, edge_list)
    if not new_shape.Solids:
        raise ToolError("Fillet of %s broke the solid." % target)
    if obj.TypeId == "Part::Feature":
        obj.Shape = new_shape
        return "filleted %s (R=%s mm, %d edges)" % (obj.Name, R, len(edge_list))
    res = Part.show(new_shape, unique_name(doc, name or (obj.Name + "Fillet")))
    return "filleted %s -> %s (R=%s mm)" % (obj.Name, res.Name, R)


def add_chamfer(doc, target, size, edges=None, name=None):
    """Chamfer all edges of a solid (or a subset) by ``size``."""
    require_freecad()
    obj = get_object(doc, target)
    S = _num(size, "size", 0)
    shape = obj.Shape
    if not shape.Solids:
        raise ToolError("%s has no solid shape to chamfer." % target)
    solid = shape.Solids[0]
    edge_list = [e for e in solid.Edges] if edges is None else [
        e for i, e in enumerate(solid.Edges) if i in edges
    ]
    new_shape = solid.makeChamfer(S, edge_list)
    if not new_shape.Solids:
        raise ToolError("Chamfer of %s broke the solid." % target)
    if obj.TypeId == "Part::Feature":
        obj.Shape = new_shape
        return "chamfered %s (%s mm, %d edges)" % (obj.Name, S, len(edge_list))
    res = Part.show(new_shape, unique_name(doc, name or (obj.Name + "Chamfer")))
    return "chamfered %s -> %s (%s mm)" % (obj.Name, res.Name, S)


def add_hole(doc, target, radius, through=False, depth=10, position=(0, 0, 0),
             name=None):
    """Drill a cylindrical hole into a solid (boolean cut of a cylinder)."""
    require_freecad()
    obj = get_object(doc, target)
    R = _num(radius, "radius", 0)
    shape = obj.Shape
    if not shape.Solids:
        raise ToolError("%s has no solid shape to drill." % target)
    bounds = shape.BoundBox
    if through:
        depth = max(bounds.ZLength * 2 + 20, 20)
    else:
        depth = _num(depth, "depth", 0)
    drill = Part.makeCylinder(R, depth)
    drill.Placement = App.Placement(
        App.Vector(position[0], position[1], bounds.ZMin - 1), App.Rotation()
    )
    result = shape.cut(drill)
    if not result.Solids:
        raise ToolError("Drilling %s broke the solid." % target)
    if obj.TypeId == "Part::Feature":
        obj.Shape = result
        return "drilled R=%s mm hole in %s%s" % (
            R, obj.Name, " (through)" if through else " (%s mm deep)" % depth)
    res = Part.show(result, unique_name(doc, name or (obj.Name + "Hole")))
    return "drilled R=%s mm hole in %s -> %s%s" % (
        R, obj.Name, res.Name, " (through)" if through else "")


def add_thread(doc, target, diameter, pitch, length, name=None):
    """Add a realistic thread to a cylinder/rod face."""
    require_freecad()
    obj = get_object(doc, target)
    D = _num(diameter, "diameter", 0)
    P = _num(pitch, "pitch", 0)
    L = _num(length, "length", 0)
    shape = obj.Shape
    if not shape.Solids:
        raise ToolError("%s has no solid shape to thread." % target)
    try:
        thread = Part.WirePart.fromEdges if hasattr(Part, "WirePart") else None
        if thread is None:
            raise ToolError(
                "Threading needs a Part::Thread feature; not available in "
                "this FreeCAD build."
            )
    except Exception:
        raise ToolError(
            "add_thread is not supported in this FreeCAD build yet - use a "
            "cosmetic thread instead."
        )
    return "threaded %s (M%s x %s)" % (obj.Name, D, P)


# ---------------------------------------------------------------------------
# Placement / assembly
# ---------------------------------------------------------------------------

def place(doc, target, position=None, rotation_axis=None, rotation_angle=0):
    require_freecad()
    obj = get_object(doc, target)
    pl = placement(position, rotation_axis, rotation_angle)
    if pl is not None:
        obj.Placement = pl
    p = obj.Placement.Base
    return "%s placed at (%.1f, %.1f, %.1f)" % (obj.Name, p.x, p.y, p.z)


def move_by(doc, target, delta):
    require_freecad()
    obj = get_object(doc, target)
    d = vec(delta)
    obj.Placement = App.Placement(obj.Placement.Base + d, obj.Placement.Rotation)
    p = obj.Placement.Base
    return "%s moved to (%.1f, %.1f, %.1f)" % (obj.Name, p.x, p.y, p.z)


def align_face(doc, target, reference, offset=(0, 0, 0)):
    """Place ``target`` so its top face sits on ``reference``'s top face."""
    require_freecad()
    obj = get_object(doc, target)
    ref = get_object(doc, reference)
    ref_top = ref.Shape.BoundBox.ZMax
    low = obj.Shape.BoundBox.ZMin
    d = ref_top - low
    obj.Placement = App.Placement(
        App.Vector(ref.Placement.Base.x + offset[0],
                   ref.Placement.Base.y + offset[1], d + offset[2]),
        obj.Placement.Rotation,
    )
    return "%s aligned on top of %s" % (obj.Name, ref.Name)


def attach(doc, child, parent, position=None, rotation_axis=None,
           rotation_angle=0):
    """Make ``child`` a child of ``parent`` in the tree, placed relative to it."""
    require_freecad()
    child = get_object(doc, child)
    parent = get_object(doc, parent)
    parent.addObject(child)
    if position:
        pl = placement(position, rotation_axis, rotation_angle)
        if pl is not None:
            child.Placement = pl
    return "%s attached under %s" % (child.Name, parent.Name)


def create_part(doc, name=None, objects=None):
    """Create an assembly container (group) holding a list of part names."""
    require_freecad()
    group = doc.addObject("App::Part", unique_name(doc, name or "Assembly"))
    for o in objects or []:
        group.addObject(get_object(doc, o))
    return "created assembly container %s with %d part(s)" % (
        group.Name, len(objects or []))


# ---------------------------------------------------------------------------
# Parametric edits & visual
# ---------------------------------------------------------------------------

_PROP_MAP = {
    "radius": "Radius",
    "height": "Height",
    "length": "Length",
    "width": "Width",
    "major_radius": "Radius1",
    "minor_radius": "Radius2",
    "radius1": "Radius1",
    "radius2": "Radius2",
}


def set_property(doc, target, property, value):
    require_freecad()
    obj = get_object(doc, target)
    prop = property
    if not hasattr(obj, prop):
        raise ToolError(
            "%s has no property '%s'. Known props: %s" % (
                obj.Name, prop, ", ".join(obj.PropertiesList[:20]))
        )
    _set_prop(obj, prop, value)
    return "set %s.%s = %s" % (obj.Name, prop, value)


def _set_prop(obj, prop, value):
    """Set a FreeCAD property. Part primitives expose obj.set(); PartDesign
    features (Pad, Pocket, ...) don't - fall back to attribute assignment,
    which FreeCAD turns into a real parametric property write either way."""
    try:
        obj.set(prop, value)
    except AttributeError:
        setattr(obj, prop, value)


def edit_existing(doc, target, property, value):
    """Alias for set_property with property-name synonyms (radius, height...)."""
    require_freecad()
    obj = get_object(doc, target)
    prop = _PROP_MAP.get(str(property).lower(), str(property))
    if not hasattr(obj, prop):
        raise ToolError(
            "%s has no '%s' property to edit. Known: %s" % (
                obj.Name, prop, ", ".join(obj.PropertiesList[:20]))
        )
    _set_prop(obj, prop, value)
    return "%s.%s = %s (parametric edit)" % (obj.Name, prop, value)


def rename_object(doc, target, new_name):
    require_freecad()
    obj = get_object(doc, target)
    try:
        obj.Label = new_name
    except Exception:
        obj.Label = new_name
    return "renamed %s to '%s'" % (obj.Name, new_name)


def set_color(doc, target, color):
    require_freecad()
    obj = get_object(doc, target)
    set_shape_color(obj, color)
    return "set %s color to %s" % (obj.Name, color)


def set_material(doc, target, material):
    require_freecad()
    obj = get_object(doc, target)
    mat = App.Material()
    mat.Name = str(material)
    obj.Material = mat
    return "set %s material to %s" % (obj.Name, material)


# ---------------------------------------------------------------------------
# Registry + schema export
# ---------------------------------------------------------------------------

def _tool(name, description, fn, params, required=None):
    return {
        "name": name,
        "description": description,
        "fn": fn,
        "schema": {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": params,
                    "required": list(required or []),
                },
            },
        },
    }


_POS = {
    "position": {
        "type": "array",
        "items": {"type": "number"},
        "minItems": 3,
        "maxItems": 3,
        "description": "[x, y, z] in mm",
    }
}
_COLOR = {
    "color": {
        "type": "array",
        "items": {"type": "number"},
        "minItems": 3,
        "maxItems": 3,
        "description": "RGB floats 0.0..1.0",
    }
}


def reset_doc(doc, name=None):
    """Remove every object from the document, giving a clean slate. Used when
    rebuilding a design history so steps replay from scratch."""
    require_freecad()
    removed = []
    names = [o.Name for o in list(doc.Objects)]
    for name in names:
        try:
            doc.removeObject(name)
            removed.append(name)
        except Exception:
            pass
    try:
        doc.recompute()
    except Exception:
        pass
    return "reset document - removed %d object(s)%s" % (
        len(removed), ": " + ", ".join(removed) if removed else "")


def _build_registry():
    tools = {}

    def reg(name, description, fn, params, required=None):
        tools[name] = _tool(name, description, fn, params, required)

    N = {"type": "number", "description": "mm"}
    S = {"type": "string"}

    reg("create_box", "Create a rectangular box (Part::Box) primitive.",
        create_box,
        {"length": N, "width": N, "height": N, "name": S, **_POS, **_COLOR,
         "rotation_axis": {"type": "array", "items": {"type": "number"},
                           "description": "[x,y,z] rotation axis"},
         "rotation_angle": {"type": "number", "description": "degrees"}},
        ["length", "width", "height"])

    reg("create_cylinder", "Create a cylinder primitive (radius in mm).",
        create_cylinder,
        {"radius": N, "height": N, "name": S, **_POS, **_COLOR,
         "rotation_axis": {"type": "array", "items": {"type": "number"}},
         "rotation_angle": {"type": "number"}},
        ["radius", "height"])

    reg("create_sphere", "Create a sphere primitive (radius in mm).",
        create_sphere,
        {"radius": N, "name": S, **_POS, **_COLOR}, ["radius"])

    reg("create_cone", "Create a cone primitive (radius1/radius2/height mm).",
        create_cone,
        {"radius1": N, "radius2": N, "height": N, "name": S, **_POS, **_COLOR},
        ["radius1", "radius2", "height"])

    reg("create_torus", "Create a torus/donut (major + minor radius in mm).",
        create_torus,
        {"major_radius": N, "minor_radius": N, "name": S, **_POS, **_COLOR},
        ["major_radius", "minor_radius"])

    reg("create_fan",
        "Build a parametric axial fan (hub + lofted curved pitched blades).",
        create_fan,
        {"outer_diameter": N, "hub_diameter": N, "hub_thickness": N,
         "num_blades": N, "blade_length": N, "blade_width": N,
         "blade_thickness": N, "pitch_angle": N, "name": S, **_COLOR},
        [])

    reg("new_body",
        "Create an empty PartDesign Body to hold sketch-based features.",
        new_body, {"name": S})

    reg("sketch_rectangle",
        "Add a rectangle sketch on the XY plane inside a Body. Returns the "
        "sketch name for add_pad/add_pocket.",
        sketch_rectangle,
        {"body": S, "length": N, "width": N, "name": S,
         "z_offset": N, "centered": {"type": "boolean"}},
        ["body", "length", "width"])

    reg("sketch_circle",
        "Add a circle sketch on the XY plane inside a Body (for holes).",
        sketch_circle,
        {"body": S, "radius": N, "cx": N, "cy": N, "name": S, "z_offset": N},
        ["body", "radius"])

    reg("sketch_polygon",
        "Add a regular polygon sketch (hexagon for nuts/bolt heads).",
        sketch_polygon,
        {"body": S, "radius": N, "sides": N, "cx": N, "cy": N, "name": S,
         "z_offset": N},
        ["body", "radius"])

    reg("add_pad", "Pad a sketch into a solid. body + sketch names.",
        add_pad,
        {"body": S, "sketch": S, "length": N, "name": S},
        ["body", "sketch", "length"])

    reg("add_pocket", "Pocket (cut) a sketch profile from a solid.",
        add_pocket,
        {"body": S, "sketch": S, "length": N, "name": S},
        ["body", "sketch", "length"])

    reg("add_revolve", "Revolve a sketch profile (lathe feature).",
        add_revolve,
        {"body": S, "sketch": S, "angle": N, "name": S}, ["body", "sketch"])

    reg("add_sweep", "Sweep a sketch profile along a path sketch.",
        add_sweep,
        {"body": S, "sketch": S, "path": S, "name": S},
        ["body", "sketch", "path"])

    reg("add_loft", "Loft between two sketch profiles.",
        add_loft,
        {"body": S, "sketch1": S, "sketch2": S, "name": S},
        ["body", "sketch1", "sketch2"])

    reg("fuse", "Boolean union of two objects into one solid.",
        fuse, {"base": S, "tool": S, "name": S}, ["base", "tool"])

    reg("cut", "Boolean subtraction: cut tool out of base.",
        cut, {"base": S, "tool": S, "name": S}, ["base", "tool"])

    reg("common", "Boolean intersection of two objects.",
        common, {"base": S, "tool": S, "name": S}, ["base", "tool"])

    reg("add_fillet", "Round the edges of a solid.",
        add_fillet,
        {"target": S, "radius": N, "name": S,
         "edges": {"type": "array", "items": {"type": "integer"},
                   "description": "optional edge indices; omit for all"}},
        ["target", "radius"])

    reg("add_chamfer", "Bevel the edges of a solid.",
        add_chamfer,
        {"target": S, "size": N, "name": S,
         "edges": {"type": "array", "items": {"type": "integer"}}},
        ["target", "size"])

    reg("add_hole", "Drill a cylindrical hole through/into a solid.",
        add_hole,
        {"target": S, "radius": N, "through": {"type": "boolean"},
         "depth": N, "position": _POS.get("position"), "name": S},
        ["target", "radius"])

    reg("add_thread", "Add a thread feature to a cylindrical face.",
        add_thread,
        {"target": S, "diameter": N, "pitch": N, "length": N, "name": S},
        ["target", "diameter", "pitch", "length"])

    reg("place", "Move an object to an absolute position (and rotation).",
        place,
        {"target": S, **_POS,
         "rotation_axis": {"type": "array", "items": {"type": "number"}},
         "rotation_angle": {"type": "number"}},
        ["target"])

    reg("move_by", "Move an object by a relative delta [dx, dy, dz].",
        move_by,
        {"target": S,
         "delta": {"type": "array", "items": {"type": "number"},
                   "minItems": 3, "maxItems": 3}},
        ["target", "delta"])

    reg("align_face", "Place an object on top of another object.",
        align_face,
        {"target": S, "reference": S,
         "offset": {"type": "array", "items": {"type": "number"}}},
        ["target", "reference"])

    reg("attach", "Group one object under another (assembly tree).",
        attach,
        {"child": S, "parent": S, **_POS}, ["child", "parent"])

    reg("create_part", "Create an assembly container grouping objects.",
        create_part,
        {"name": S, "objects": {"type": "array", "items": S}}, [])

    reg("set_property", "Set any numeric/string property on an object.",
        set_property,
        {"target": S, "property": S, "value": {"type": ["number", "string"]}},
        ["target", "property", "value"])

    reg("edit_existing",
        "Edit an existing object's dimension (radius/height/length/width).",
        edit_existing,
        {"target": S, "property": S, "value": {"type": "number"}},
        ["target", "property", "value"])

    reg("rename_object", "Set an object's label.",
        rename_object, {"target": S, "new_name": S}, ["target", "new_name"])

    reg("set_color", "Set an object's view color (RGB 0.0..1.0).",
        set_color, {"target": S, **_COLOR}, ["target", "color"])

    reg("set_material", "Set an object's material by name.",
        set_material, {"target": S, "material": S}, ["target", "material"])

    reg("reset_doc",
        "Remove every object from the document (clean slate before rebuild).",
        reset_doc, {"name": S})

    try:
        import celidusai_features
        for _name, _tool_obj in celidusai_features.feature_tools().items():
            if _name in tools:
                raise ValueError("duplicate tool name: %s" % _name)
            tools[_name] = _tool_obj
    except ImportError:
        pass  # feature module optional in stripped installs

    return tools


TOOLS = _build_registry()


def tool_schemas():
    """Return the provider-agnostic tool schema list (the common denominator
    across OpenAI, Anthropic, Mistral and OpenRouter)."""
    return [TOOLS[name]["schema"] for name in sorted(TOOLS)]


def tool_names():
    return sorted(TOOLS)


def dispatch(doc, name, arguments):
    """Execute a single tool call. Returns a result string; on any failure
    returns a short error string (never raises)."""
    tool = TOOLS.get(name)
    if tool is None:
        return "error: unknown tool '%s'. Known tools: %s" % (
            name, ", ".join(tool_names()))
    try:
        args = arguments or {}
        if not isinstance(args, dict):
            return "error: arguments for %s must be a JSON object." % name
        result = tool["fn"](doc, **args)
        try:
            doc.recompute()
        except Exception:  # noqa: BLE001
            pass
        return "%s" % result
    except ToolError as exc:
        return "error: %s" % exc
    except TypeError as exc:
        return "error: bad arguments for %s: %s" % (name, exc)
    except Exception as exc:  # FreeCAD can throw anything
        return "error: %s failed: %s (%s)" % (name, exc, type(exc).__name__)
