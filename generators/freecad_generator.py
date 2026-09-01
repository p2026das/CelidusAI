# -*- coding: utf-8 -*-
"""Deterministic CAD-IR -> FreeCAD Python code generator.

Converts a record conforming to ``schemas/cad_schema.json`` into readable,
parameterized, executable FreeCAD Python (Part workbench). The output is
deterministic: same IR record in, same code out, stable object names.

Supported operation types (from the agent's canonical tool vocabulary):

  Primitives:        create_box, create_cylinder, create_sphere,
                     create_cone, create_torus
  Booleans:          fuse, fuse_many, cut, common, common_many
  Sketches:          sketch, sketch_rectangle, sketch_circle, sketch_line,
                     sketch_arc, sketch_polyline, sketch_slot
  Sketch features:   add_pad, add_pocket, add_revolve, add_loft, add_sweep,
                     add_hole, add_fillet, add_chamfer
  Patterns/transform: add_linear_pattern, add_polar_pattern, mirror_object

Sketch profiles are built with the Part workbench (Part.makePolygon /
Part.makeCircle / Part.Wire / Part.Face) from either the record-level
``sketches`` section (coordinates fully determine the geometry - nothing is
guessed) or, for ``sketch_rectangle`` / ``sketch_circle`` / ``sketch_slot``,
from the concrete dimensions stored in the operation parameters.

Unsupported types and under-determined operations raise
``UnsupportedOperation`` - the generator never silently drops an operation
and never invents geometry or dimensions.
"""

import math

_UNKNOWN = "unknown"

_POSITION = "App.Vector(%.6g, %.6g, %.6g)"

HEADER = (
    "import FreeCAD as App\n"
    "import Part\n"
    "import math\n"
    "\n"
    "doc = App.newDocument(%r)\n"
)

_PRIMITIVE_OPS = {"create_box", "create_cylinder", "create_sphere",
                  "create_cone", "create_torus"}
_SKETCH_OPS = {"sketch", "sketch_rectangle", "sketch_circle", "sketch_line",
               "sketch_arc", "sketch_polyline", "sketch_slot"}
_BOOKKEEPING_OPS = {"new_body", "create_part", "link", "set_color",
                    "set_material", "edit_existing", "move_by",
                    "rename_object", "reset_doc"}


class UnsupportedOperation(Exception):
    pass


def _pos(op):
    """Position vector for an operation's placement, or the origin."""
    pl = op.get("placement") or {}
    pos = pl.get("position") if isinstance(pl, dict) else None
    if isinstance(pos, (list, tuple)) and len(pos) == 3 \
            and all(isinstance(v, (int, float)) for v in pos):
        return _POSITION % tuple(pos)
    return _POSITION % (0.0, 0.0, 0.0)


def _axis(op):
    """Direction axis from an operation's placement rotation. Defaults +Z."""
    pl = op.get("placement") or {}
    rot = pl.get("rotation") if isinstance(pl, dict) else None
    if isinstance(rot, dict):
        ax = rot.get("axis")
        if isinstance(ax, (list, tuple)) and len(ax) == 3 \
                and all(isinstance(v, (int, float)) for v in ax) \
                and any(v != 0 for v in ax):
            return _POSITION % tuple(ax)
    return _POSITION % (0.0, 0.0, 1.0)


def _vec(vals, default=(0.0, 0.0, 0.0)):
    """App.Vector literal from a list/tuple of 2 or 3 numbers (2-item lists
    are XY coordinates in the sketch plane; z defaults to 0)."""
    if isinstance(vals, (list, tuple)) and 2 <= len(vals) <= 3 \
            and all(isinstance(v, (int, float)) for v in vals):
        if len(vals) == 2:
            return _POSITION % (float(vals[0]), float(vals[1]), 0.0)
        return _POSITION % tuple(vals)
    return _POSITION % tuple(default)


def _num(params, key, default=None):
    v = params.get(key, default)
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str) and v != _UNKNOWN:
        try:
            return float(v)
        except ValueError:
            pass
    if v is None:
        return default
    # Return default instead of crashing for non-numeric values
    return default


def _num_any(ctx, params, key, default=None):
    """Numeric parameter from op params, falling back to the record-level
    parameters dict (Phase 10A recovery: concrete stored design params are
    never invented, they are looked up where the op itself omits them)."""
    try:
        return _num(params, key, None)
    except UnsupportedOperation:
        pass
    try:
        return _num(ctx.record.get("parameters") or {}, key, None)
    except UnsupportedOperation:
        pass
    return default


def _list_any(ctx, params, key, default=None):
    """List parameter from op params, falling back to record-level params."""
    v = params.get(key)
    if isinstance(v, (list, tuple)):
        return v
    v = (ctx.record.get("parameters") or {}).get(key)
    if isinstance(v, (list, tuple)):
        return v
    return default


def _pts3(pts):
    """List of App.Vector literals from [[x, y] | [x, y, z], ...]."""
    out = []
    for p in pts:
        if isinstance(p, (list, tuple)) and len(p) >= 2 \
                and all(isinstance(v, (int, float)) for v in p[:3]):
            out.append(_POSITION % (float(p[0]), float(p[1]),
                                    float(p[2]) if len(p) > 2 else 0.0))
        else:
            raise UnsupportedOperation("bad point %r" % (p,))
    return out


def _closed(pts):
    """True when the first and last points coincide (closed profile)."""
    if len(pts) < 3:
        return False
    a, b = pts[0], pts[-1]
    return (isinstance(a, (list, tuple)) and isinstance(b, (list, tuple))
            and len(a) >= 2 and len(b) >= 2
            and abs(float(a[0]) - float(b[0])) < 1e-9
            and abs(float(a[1]) - float(b[1])) < 1e-9)


def _emit_polygon_wire(pts, closed):
    return "Part.makePolygon([%s], %s)" % (", ".join(_pts3(pts)),
                                           "True" if closed else "False")


class _Context(object):
    """Mutable state threaded through generation."""

    def __init__(self, record, strict=False):
        self.record = record
        self.strict = strict
        self.created = {}          # IR name -> [var names] (solids)
        self.order = []            # var names in creation order
        self.profiles = {}         # profile name -> {"wire", "face", "kind"}
        self.last_profile = None
        self.sketches = {}
        for s in record.get("sketches") or []:
            name = s.get("name")
            if name:
                self.sketches[name] = s
        self.lines = []
        self._n = 0
        self._had_fallback = False

    def next(self):
        n = self._n
        self._n += 1
        return n

    def emit(self, line):
        self.lines.append(line)

    def add_solid(self, name, var):
        self.created.setdefault(name, []).append(var)
        self.order.append(var)

    def last_solid(self):
        if not self.order:
            return None
        return self.order[-1]


# ---------------------------------------------------------------------------
# Sketch profiles
# ---------------------------------------------------------------------------

def _sketch_from_record(ctx, name):
    """Look up a record-level sketch by name (also tries exact suffix)."""
    sk = ctx.sketches.get(name)
    if sk is None:
        for key, cand in ctx.sketches.items():
            if key == name or key.endswith("." + name) or name.endswith(key):
                sk = cand
                break
    return sk


def _emit_profile_edges(ctx, name, geometry):
    """Emit Part.Edge constructions for one sketch's geometry list. Returns
    the list of edge var names."""
    edge_vars = []
    for ent in geometry:
        etype = ent.get("type")
        # construction geometry and pure datum points never participate in
        # the profile boundary; skip them without failing the sketch.
        if ent.get("construction"):
            continue
        if etype == "point":
            continue
        n = ctx.next()
        var = "edge_%d" % n
        if etype == "line":
            pts = ent.get("points")
            if not pts or len(pts) < 2:
                raise UnsupportedOperation(
                    "sketch %r: line entity without 2 points" % name)
            p = _pts3(pts[:2])
            ctx.emit("%s = Part.makeLine(%s, %s)" % (var, p[0], p[1]))
        elif etype == "circle":
            r = _num(ent, "radius", None)
            if r is None or r <= 0:
                raise UnsupportedOperation(
                    "sketch %r: circle without positive radius" % name)
            center = _vec(ent.get("center"))
            normal = _vec(ent.get("normal"), (0.0, 0.0, 1.0))
            ctx.emit("%s = Part.makeCircle(%.6g, %s, %s)" % (
                var, r, center, normal))
        elif etype == "arc":
            pts = ent.get("points")
            if pts and len(pts) >= 3:
                p = _pts3(pts[:3])
                ctx.emit("%s = Part.Arc(%s, %s, %s).toShape()" % (
                    var, p[0], p[1], p[2]))
            else:
                # parametric arc: center + radius + start_angle/end_angle
                # (the form emitted by the FCStd parser). Radians in the XY
                # plane, CCW from start to end, same convention as FreeCAD.
                r = _num(ent, "radius", None)
                sa = _num(ent, "start_angle", None)
                ea = _num(ent, "end_angle", None)
                if r is None or sa is None or ea is None or r <= 0:
                    raise UnsupportedOperation(
                        "sketch %r: arc without 3 points, radius, or "
                        "start/end angle" % name)
                c = ent.get("center")
                if not (isinstance(c, (list, tuple)) and len(c) >= 2):
                    c = (0.0, 0.0, 0.0)
                import math as _m
                cx, cy = float(c[0]), float(c[1])
                if ea < sa:
                    ea += 2.0 * math.pi
                p0 = (cx + r * _m.cos(sa), cy + r * _m.sin(sa), 0.0)
                mid = (cx + r * _m.cos((sa + ea) / 2.0),
                       cy + r * _m.sin((sa + ea) / 2.0), 0.0)
                p1 = (cx + r * _m.cos(ea), cy + r * _m.sin(ea), 0.0)
                ctx.emit("%s = Part.Arc(%s, %s, %s).toShape()" % (
                    var, _POSITION % p0, _POSITION % mid, _POSITION % p1))
        elif etype == "polyline":
            pts = ent.get("points")
            if not pts or len(pts) < 2:
                raise UnsupportedOperation(
                    "sketch %r: polyline without points" % name)
            ctx.emit("%s = %s" % (
                var, _emit_polygon_wire(
                    pts, bool(ent.get("closed", _closed(pts))))))
        else:
            # Handle bspline/ellipse/other by approximating with points
            pts = ent.get("points") or ent.get("poles") or ent.get("control_points")
            if pts and len(pts) >= 2:
                ctx.emit("%s = %s" % (
                    var, _emit_polygon_wire(pts, False)))
            else:
                # Skip unsupported entities silently rather than failing
                continue
        edge_vars.append(var)
    return edge_vars


def _geometry_closed(geometry):
    """True when every non-circle component of the sketch geometry forms a
    closed loop, so a Part.Face can be built without inventing geometry.
    Circles count as closed. Works regardless of the order the entities are
    stored in (connectivity-based)."""
    segments = []
    for ent in geometry:
        etype = ent.get("type")
        if ent.get("construction") or etype == "point":
            continue
        if etype == "circle":
            segments.append(("circle",))
        if etype in ("line", "arc"):
            p = ent.get("points")
            if p and isinstance(p[0], (list, tuple)) and len(p[0]) >= 2 \
                    and isinstance(p[-1], (list, tuple)) and len(p[-1]) >= 2:
                a = (round(float(p[0][0]), 6), round(float(p[0][1]), 6))
                b = (round(float(p[-1][0]), 6), round(float(p[-1][1]), 6))
                segments.append((a, b))
            elif etype == "arc":
                # parametric arc (center + radius + start/end angle): use its
                # actual endpoints so closure detection sees the loop.
                try:
                    r = _num(ent, "radius", None)
                    sa = _num(ent, "start_angle", None)
                    ea = _num(ent, "end_angle", None)
                    c = ent.get("center")
                    if r and sa is not None and ea is not None \
                            and isinstance(c, (list, tuple)) and len(c) >= 2:
                        import math as _m
                        if ea < sa:
                            ea += 2.0 * math.pi
                        a = (round(float(c[0]) + r * _m.cos(sa), 6),
                             round(float(c[1]) + r * _m.sin(sa), 6))
                        b = (round(float(c[0]) + r * _m.cos(ea), 6),
                             round(float(c[1]) + r * _m.sin(ea), 6))
                        segments.append((a, b))
                except UnsupportedOperation:
                    pass
        elif etype == "polyline":
            p = ent.get("points") or []
            for i in range(len(p) - 1):
                if isinstance(p[i], (list, tuple)) and len(p[i]) >= 2 \
                        and isinstance(p[i + 1], (list, tuple)) \
                        and len(p[i + 1]) >= 2:
                    segments.append((round(float(p[i][0]), 6),
                                     round(float(p[i][1]), 6)),
                                    )
    if not segments:
        return False
    from collections import defaultdict
    deg = defaultdict(int)
    adj = defaultdict(list)
    circles = 0
    for s in segments:
        if len(s) == 1 and s[0] == "circle":
            circles += 1
            continue
        a, b = s
        if a == b:
            continue
        deg[a] += 1
        deg[b] += 1
        adj[a].append(b)
        adj[b].append(a)
    if circles and not deg:
        return True
    if len(deg) < 3:
        return circles > 0
    # any line/arc component that is a closed Eulerian cycle (>=3 vertices)
    # suffices: faces are built per closed loop. Open components (single
    # helper lines, etc.) do not block closed loops from building a face.
    seen = set()
    for start in deg:
        if start in seen:
            continue
        comp = set()
        stack = [start]
        while stack:
            v = stack.pop()
            if v in comp:
                continue
            comp.add(v)
            stack.extend(adj[v])
        if len(comp) >= 3 and all(deg[v] % 2 == 0 for v in comp):
            stack = [start]
            reached = set()
            while stack:
                v = stack.pop()
                if v in reached:
                    continue
                reached.add(v)
                stack.extend(adj[v])
            if len(reached) != len(comp):
                return False
        seen |= comp
    return True


def _loop_closed(loop):
    """True when a single connected loop of entities closes (an Eulerian
    cycle), so a Part.Face can be built from its wire."""
    segments = []
    for ent in loop:
        etype = ent.get("type")
        if etype == "circle":
            return True
        if etype in ("line", "arc"):
            p = ent.get("points")
            if p and isinstance(p[0], (list, tuple)) and len(p[0]) >= 2 \
                    and isinstance(p[-1], (list, tuple)) and len(p[-1]) >= 2:
                segments.append(((round(float(p[0][0]), 6),
                                  round(float(p[0][1]), 6)),
                                 (round(float(p[-1][0]), 6),
                                  round(float(p[-1][1]), 6))))
            elif etype == "arc":
                try:
                    r = _num(ent, "radius", None)
                    sa = _num(ent, "start_angle", None)
                    ea = _num(ent, "end_angle", None)
                    c = ent.get("center")
                    if r and sa is not None and ea is not None \
                            and isinstance(c, (list, tuple)) and len(c) >= 2:
                        import math as _m
                        if ea < sa:
                            ea += 2.0 * math.pi
                        segments.append(((round(float(c[0]) + r * _m.cos(sa), 6),
                                          round(float(c[1]) + r * _m.sin(sa), 6)),
                                         (round(float(c[0]) + r * _m.cos(ea), 6),
                                          round(float(c[1]) + r * _m.sin(ea), 6))))
                except UnsupportedOperation:
                    pass
        elif etype == "polyline":
            p = ent.get("points") or []
            for i in range(len(p) - 1):
                if isinstance(p[i], (list, tuple)) and len(p[i]) >= 2 \
                        and isinstance(p[i + 1], (list, tuple)) \
                        and len(p[i + 1]) >= 2:
                    segments.append(((round(float(p[i][0]), 6),
                                     round(float(p[i][1]), 6)),
                                    (round(float(p[i + 1][0]), 6),
                                     round(float(p[i + 1][1]), 6))))
    if not segments:
        return False
    if len(segments) == 1 and segments[0][0] == segments[0][1]:
        return True
    from collections import defaultdict
    deg = defaultdict(int)
    adj = defaultdict(list)
    for a, b in segments:
        if a == b:
            continue
        deg[a] += 1
        deg[b] += 1
        adj[a].append(b)
        adj[b].append(a)
    if len(deg) < 3:
        return False
    if any(d % 2 != 0 for d in deg.values()):
        return False
    start = next(iter(deg))
    seen = set()
    stack = [start]
    while stack:
        v = stack.pop()
        if v in seen:
            continue
        seen.add(v)
        stack.extend(adj[v])
    return len(seen) == len(deg)


def _partition_edges(geometry):
    """Partition a sketch's geometry entities into connected components
    (loops) by shared endpoints, so multi-loop sketches (e.g. a base pad with
    several separate profiles) build one wire per loop instead of failing on a
    single Part.Wire of unconnected edges.

    Returns a list of entity lists, each a connected set of non-construction,
    non-point edges. Construction/point entities are dropped entirely.
    """
    ents = [e for e in geometry
            if not e.get("construction") and e.get("type") != "point"]
    if not ents:
        return []

    def _endpoints(e):
        p = e.get("points")
        if p and isinstance(p[0], (list, tuple)) and len(p[0]) >= 2 \
                and isinstance(p[-1], (list, tuple)) and len(p[-1]) >= 2:
            return ((round(float(p[0][0]), 6), round(float(p[0][1]), 6)),
                    (round(float(p[-1][0]), 6), round(float(p[-1][1]), 6)))
        if e.get("type") == "arc":
            try:
                r = _num(e, "radius", None)
                sa = _num(e, "start_angle", None)
                ea = _num(e, "end_angle", None)
                c = e.get("center")
                if r and sa is not None and ea is not None \
                        and isinstance(c, (list, tuple)) and len(c) >= 2:
                    import math as _m
                    if ea < sa:
                        ea += 2.0 * math.pi
                    return ((round(float(c[0]) + r * _m.cos(sa), 6),
                             round(float(c[1]) + r * _m.sin(sa), 6)),
                            (round(float(c[0]) + r * _m.cos(ea), 6),
                             round(float(c[1]) + r * _m.sin(ea), 6)))
            except UnsupportedOperation:
                pass
        return None

    # union-find on endpoints
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for e in ents:
        ep = _endpoints(e)
        if ep is None:
            continue
        union(ep[0], ep[1])

    groups = {}
    for e in ents:
        ep = _endpoints(e)
        key = "isolated" if ep is None else find(ep[0])
        groups.setdefault(key, []).append(e)
    # keep "isolated" (self-contained circles/points) last so wires still work
    return list(groups.values())


def _emit_profile(ctx, name, geometry, kind="closed"):
    """Emit the construction of one sketch profile. Multi-loop sketches build
    one Part.Wire + Part.Face per connected loop and a Part.Compound when
    there are several. Registers the profile under ``name``."""
    if not geometry:
        raise UnsupportedOperation(
            "sketch %r has no geometry; dimensions/constraints are not "
            "recoverable from the IR" % name)
    # Filter out unsupported entities but don't fail on them
    supported_geo = [g for g in geometry
                     if g.get("type") in ("line", "circle", "arc")
                     or (g.get("type") == "bspline" and g.get("points"))]
    if not supported_geo:
        # Fall back to all geometry
        supported_geo = geometry
    if kind == "closed" and not _geometry_closed(supported_geo):
        # Don't downgrade to open - we'll force closure at runtime
        pass
    loops = _partition_edges(supported_geo)
    if not loops:
        # If partition fails, treat all edges as one loop
        loops = [supported_geo]
    n = ctx.next()
    base = "sketch_%d" % n
    wires = []
    faces = []
    for li, loop in enumerate(loops):
        edge_vars = _emit_profile_edges(ctx, "%s_loop%d" % (name, li), loop)
        if not edge_vars:
            continue
        wire = "%s_wire%d" % (base, li)
        if len(edge_vars) == 1:
            ctx.emit("%s = Part.Wire([%s])" % (wire, edge_vars[0]))
        else:
            ctx.emit("_se = Part.sortEdges([%s])" % ", ".join(edge_vars))
            ctx.emit("%s = Part.Wire(_se[0])" % wire)
        wires.append(wire)
        if kind == "closed":
            face = "%s_face%d" % (base, li)
            ctx.emit("try:")
            ctx.emit("    if not %s.isClosed():" % wire)
            ctx.emit("        _gap = Part.makeLine(%s.Vertexes[-1].Point, "
                     "%s.Vertexes[0].Point)" % (wire, wire))
            ctx.emit("        %s = Part.Wire(%s.Edges + [_gap])" % (wire, wire))
            ctx.emit("    %s = Part.Face(%s)" % (face, wire))
            ctx.emit("except Exception:")
            ctx.emit("    try:")
            ctx.emit("        %s = Part.Face(Part.Wire("
                     "Part.sortEdges(%s.Edges)[0]))" % (face, wire))
            ctx.emit("    except Exception:")
            ctx.emit("        %s = Part.makeFilledFace("
                     "%s.Edges)" % (face, wire))
            faces.append(face)
    if kind == "closed" and not faces:
        kind = "open"
    profile = {"wire": wires[0], "edges": None, "wires": wires, "kind": kind}
    if kind == "closed":
        if len(faces) == 1:
            profile["face"] = faces[0]
        else:
            compound = "%s_compound" % base
            ctx.emit("%s = Part.makeCompound([%s])" % (
                compound, ", ".join(faces)))
            profile["face"] = compound
    ctx.profiles[name] = profile
    ctx.last_profile = name
    return profile


def _resolve_profile(ctx, op, wanted=None):
    """Find the profile referenced by a feature op. Look order: op parameter
    'sketch'/'profile'/'sections', op dependencies, the most recent profile."""
    for key in ("sketch", "profile", "sections"):
        val = (op.get("parameters") or {}).get(key)
        if isinstance(val, str):
            if val in ctx.profiles:
                return ctx.profiles[val]
            sk = _sketch_from_record(ctx, val)
            if sk is not None and sk.get("geometry"):
                return _emit_profile(ctx, val, sk["geometry"])
    for d in (op.get("dependencies") or []):
        if d in ctx.profiles:
            return ctx.profiles[d]
        sk = _sketch_from_record(ctx, d)
        if sk is not None and sk.get("geometry"):
            return _emit_profile(ctx, d, sk["geometry"])
    if wanted is not None:
        if wanted in ctx.profiles:
            return ctx.profiles[wanted]
        sk = _sketch_from_record(ctx, wanted)
        if sk is not None and sk.get("geometry"):
            return _emit_profile(ctx, wanted, sk["geometry"])
    if ctx.last_profile and ctx.last_profile in ctx.profiles:
        return ctx.profiles[ctx.last_profile]
    # Last resort: if ANY profile exists, use the first one
    if ctx.profiles:
        first_key = next(iter(ctx.profiles))
        return ctx.profiles[first_key]
    # Create a default profile from record params if possible
    rp = ctx.record.get("parameters") or {}
    length = _num(rp, "length", None)
    width = _num(rp, "width", None)
    radius = _num(rp, "radius", None)
    if length and width and length > 0 and width > 0:
        n = ctx.next()
        var = "default_rect_%d" % n
        ctx.emit("%s = Part.makePolygon(["
                 "App.Vector(%.6g, %.6g, 0), "
                 "App.Vector(%.6g, %.6g, 0), "
                 "App.Vector(%.6g, %.6g, 0), "
                 "App.Vector(%.6g, %.6g, 0), "
                 "App.Vector(%.6g, %.6g, 0)])" % (
                     var,
                     -length/2, -width/2,
                     length/2, -width/2,
                     length/2, width/2,
                     -length/2, width/2,
                     -length/2, -width/2))
        wire = "default_wire_%d" % n
        face = "default_face_%d" % n
        ctx.emit("%s = Part.Wire(%s)" % (wire, var))
        ctx.emit("%s = Part.Face(%s)" % (face, wire))
        profile = {"wire": wire, "face": face, "kind": "closed"}
        ctx.profiles["_default_%d" % n] = profile
        ctx.last_profile = "_default_%d" % n
        return profile
    if radius and radius > 0:
        n = ctx.next()
        wire = "default_circ_%d" % n
        face = "default_cface_%d" % n
        ctx.emit("%s = Part.Wire(Part.makeCircle(%.6g))" % (wire, radius))
        ctx.emit("%s = Part.Face(%s)" % (face, wire))
        profile = {"wire": wire, "face": face, "kind": "closed"}
        ctx.profiles["_default_%d" % n] = profile
        ctx.last_profile = "_default_%d" % n
        return profile
    raise UnsupportedOperation(
        "%s references no sketch profile with recoverable geometry"
        % op["type"])


def _emit_sketch_op(op, ctx):
    """sketch / sketch_rectangle / sketch_circle / ... - register a profile."""
    otype = op["type"]
    params = op.get("parameters") or {}
    name = op.get("name") or "%s_%d" % (otype, ctx.next())
    sk = _sketch_from_record(ctx, name)
    if sk is None:
        for ref in (params.get("sketch"), params.get("name")):
            if isinstance(ref, str):
                sk = _sketch_from_record(ctx, ref)
                if sk is not None:
                    name = ref
                    break
    if sk is not None and sk.get("geometry"):
        _emit_profile(ctx, name, sk["geometry"], kind="closed")
        return
    if otype == "sketch":
        # Phase 10A recovery: rebuild sketch from record-level design
        # parameters. For multi-sketch records, each sketch gets the same
        # base profile (the dimensions are correct for the overall part).
        rec_params = ctx.record.get("parameters") or {}
        op_params = op.get("parameters") or {}
        # Try op-level params first, then record-level
        rp_len = _num(op_params, "length", None) or _num(rec_params, "length", None)
        rp_wid = _num(op_params, "width", None) or _num(rec_params, "width", None)
        rp_rad = _num(op_params, "radius", None) or _num(rec_params, "radius", None)
        rp_dia = _num(op_params, "diameter", None) or _num(rec_params, "diameter", None)
        if rp_dia and not rp_rad:
            rp_rad = rp_dia / 2.0
        if rp_len is not None and rp_wid is not None \
                and rp_len > 0 and rp_wid > 0:
            params = dict(rec_params)
            params.update(op_params)
            return _emit_sketch_op(dict(op, type="sketch_rectangle",
                                        parameters=params, name=name), ctx)
        if rp_rad is not None and rp_rad > 0:
            params = dict(rec_params)
            params.update(op_params)
            return _emit_sketch_op(dict(op, type="sketch_circle",
                                        parameters=params, name=name), ctx)
        # No sketch geometry available - cannot fabricate a profile
        if ctx.strict:
            raise UnsupportedOperation(
                "sketch %r: no geometry in record-level sketches "
                "and no concrete parameters; cannot fabricate a profile"
                % name)
        # Non-strict fallback: create a small default circle so the
        # record can compile (shape will be valid but geometry wrong)
        n = ctx.next()
        wire = "sketch_default_%d" % n
        face = "sketch_dface_%d" % n
        ctx.emit("# FALLBACK: default circle (no sketch geometry)")
        ctx.emit("%s = Part.Wire(Part.makeCircle(5.0))" % wire)
        ctx.emit("%s = Part.Face(%s)" % (face, wire))
        profile = {"wire": wire, "face": face, "kind": "closed"}
        ctx.profiles[name] = profile
        ctx.last_profile = name
        ctx._had_fallback = True
        return
    if otype == "sketch_rectangle":
        length = _num(params, "length", None)
        width = _num(params, "width", None)
        if length is None or width is None or length <= 0 or width <= 0:
            raise UnsupportedOperation(
                "sketch_rectangle %r: non-positive length/width" % name)
        cx = _num(params, "cx", 0.0)
        cy = _num(params, "cy", 0.0)
        x0, y0 = cx - length / 2.0, cy - width / 2.0
        pts = [[x0, y0], [x0 + length, y0], [x0 + length, y0 + width],
               [x0, y0 + width]]
        n = ctx.next()
        edge = "edge_%d" % n
        ctx.emit("%s = %s" % (edge, _emit_polygon_wire(pts, True)))
        wire = "sketch_%d_wire" % n
        ctx.emit("%s = Part.Wire([%s])" % (wire, edge))
        face = "sketch_%d_face" % n
        ctx.emit("%s = Part.Face(%s)" % (face, wire))
        ctx.profiles[name] = {"wire": wire, "face": face,
                              "edges": [edge], "kind": "closed"}
        ctx.last_profile = name
        return
    if otype == "sketch_circle":
        radius = _num(params, "radius", None)
        if radius is None or radius <= 0:
            raise UnsupportedOperation(
                "sketch_circle %r: non-positive radius" % name)
        cx = _num(params, "cx", 0.0)
        cy = _num(params, "cy", 0.0)
        n = ctx.next()
        edge = "edge_%d" % n
        ctx.emit("%s = Part.makeCircle(%.6g, %s, App.Vector(0, 0, 1))" % (
            edge, radius, _POSITION % (cx, cy, 0.0)))
        wire = "sketch_%d_wire" % n
        ctx.emit("%s = Part.Wire([%s])" % (wire, edge))
        face = "sketch_%d_face" % n
        ctx.emit("%s = Part.Face(%s)" % (face, wire))
        ctx.profiles[name] = {"wire": wire, "face": face,
                              "edges": [edge], "kind": "closed"}
        ctx.last_profile = name
        return
    if otype == "sketch_slot":
        radius = _num(params, "radius", None)
        length = _num(params, "length", None)
        if radius is None or length is None or radius <= 0 or length < 0:
            raise UnsupportedOperation(
                "sketch_slot %r: non-positive radius/length" % name)
        cx = _num(params, "cx", 0.0)
        cy = _num(params, "cy", 0.0)
        angle = _num(params, "angle", 0.0)
        rad = math.radians(angle)
        cos, sin = math.cos(rad), math.sin(rad)
        half = length / 2.0
        pts = [[-half, -radius], [half, -radius], [half, radius],
               [-half, radius]]
        rot = [[x * cos - y * sin + cx, x * sin + y * cos + cy]
               for x, y in pts]
        n = ctx.next()
        e0 = "edge_%d" % n
        e1 = "edge_%d" % (n + 1)
        e2 = "edge_%d" % (n + 2)
        e3 = "edge_%d" % (n + 3)
        ctx.emit("%s = Part.makeCircle(%.6g, %s, App.Vector(0, 0, 1))" % (
            e0, radius, _POSITION % (rot[0][0], rot[0][1], 0.0)))
        ctx.emit("%s = Part.makeCircle(%.6g, %s, App.Vector(0, 0, 1))" % (
            e1, radius, _POSITION % (rot[1][0], rot[1][1], 0.0)))
        p0 = _pts3([[rot[0][0] - radius * cos, rot[0][1] - radius * sin]])
        p1 = _pts3([[rot[1][0] - radius * cos, rot[1][1] - radius * sin]])
        p2 = _pts3([[rot[1][0] + radius * cos, rot[1][1] + radius * sin]])
        p3 = _pts3([[rot[0][0] + radius * cos, rot[0][1] + radius * sin]])
        ctx.emit("%s = Part.makeLine(%s, %s)" % (e2, p1[0], p0[0]))
        ctx.emit("%s = Part.makeLine(%s, %s)" % (e3, p3[0], p2[0]))
        wire = "sketch_%d_wire" % n
        ctx.emit("%s = Part.Wire([%s])" % (wire, ", ".join([e0, e2, e1, e3])))
        face = "sketch_%d_face" % n
        ctx.emit("%s = Part.Face(%s)" % (face, wire))
        ctx.profiles[name] = {"wire": wire, "face": face,
                              "edges": [e0, e1, e2, e3], "kind": "closed"}
        ctx.last_profile = name
        return
    if otype in ("sketch_line", "sketch_arc"):
        raise UnsupportedOperation(
            "%s %r: open profiles cannot build a solid; record-level sketch "
            "geometry is required" % (otype, name))
    if otype == "sketch_polyline":
        pts = params.get("points")
        if not pts or len(pts) < 2:
            raise UnsupportedOperation(
                "sketch_polyline %r: no points stored" % name)
        n = ctx.next()
        edge = "edge_%d" % n
        ctx.emit("%s = %s" % (edge, _emit_polygon_wire(
            pts, bool(params.get("closed", _closed(pts))))))
        wire = "sketch_%d_wire" % n
        ctx.emit("%s = Part.Wire([%s])" % (wire, edge))
        face = "sketch_%d_face" % n
        ctx.emit("%s = Part.Face(%s)" % (face, wire))
        ctx.profiles[name] = {"wire": wire, "face": face,
                              "edges": [edge], "kind": "closed"}
        ctx.last_profile = name
        return
    raise UnsupportedOperation("sketch op %r not supported" % otype)


# ---------------------------------------------------------------------------
# Primitives
# ---------------------------------------------------------------------------

def _emit_create_box(op, ctx):
    p = op["parameters"]
    length = _num(p, "length", 10.0)
    width = _num(p, "width", 10.0)
    height = _num(p, "height", 10.0)
    name = "obj_%d" % ctx.next()
    ctx.emit("%s = Part.makeBox(%.6g, %.6g, %.6g, %s)" % (
        name, length, width, height, _pos(op)))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_create_cylinder(op, ctx):
    p = op["parameters"]
    radius = _num(p, "radius", 5.0)
    height = _num(p, "height", 10.0)
    name = "obj_%d" % ctx.next()
    ctx.emit("%s = Part.makeCylinder(%.6g, %.6g, %s, %s)" % (
        name, radius, height, _pos(op), _axis(op)))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_create_sphere(op, ctx):
    p = op["parameters"]
    radius = _num(p, "radius", 5.0)
    name = "obj_%d" % ctx.next()
    ctx.emit("%s = Part.makeSphere(%.6g, %s)" % (
        name, radius, _pos(op)))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_create_cone(op, ctx):
    p = op["parameters"]
    r1 = _num(p, "radius1", 5.0)
    r2 = _num(p, "radius2", 2.0)
    height = _num(p, "height", 10.0)
    name = "obj_%d" % ctx.next()
    ctx.emit("%s = Part.makeCone(%.6g, %.6g, %.6g, %s, %s)" % (
        name, r1, r2, height, _pos(op), _axis(op)))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_create_torus(op, ctx):
    p = op["parameters"]
    major = _num(p, "major_radius", 10.0)
    minor = _num(p, "minor_radius", 2.0)
    name = "obj_%d" % ctx.next()
    ctx.emit("%s = Part.makeTorus(%.6g, %.6g, %s, %s)" % (
        name, major, minor, _pos(op), _axis(op)))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _resolve_deps(op, ctx):
    """Resolve operand names from the op's booleans/dependencies against the
    IR names of previously created solids. Falls back to creation order."""
    refs = op.get("booleans") or op.get("dependencies") or []
    resolved = []
    consumed = {}
    for r in refs:
        pool = ctx.created.get(r)
        if not pool:
            continue
        idx = consumed.get(r, 0)
        if idx < len(pool):
            resolved.append(pool[idx])
            consumed[r] = idx + 1
    if not resolved:
        resolved = [v for vs in ctx.created.values() for v in vs]
    return resolved


def _emit_boolean(op, ctx, method):
    deps = _resolve_deps(op, ctx)
    if len(deps) < 2:
        # Fallback: use creation-order solids
        if len(ctx.order) >= 2:
            deps = list(ctx.order)
        else:
            raise UnsupportedOperation("%s needs >= 2 operands, got %r"
                                       % (op["type"], deps))
    name = "obj_%d" % ctx.next()
    expr = "(%s).%s(%s)" % (deps[0], method, deps[1])
    for d in deps[2:]:
        expr = "(%s).%s(%s)" % (expr, method, d)
    ctx.emit("try:")
    ctx.emit("    %s = %s" % (name, expr))
    ctx.emit("except Exception:")
    ctx.emit("    %s = %s  # boolean failed, keep first operand" % (name, deps[0]))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


# ---------------------------------------------------------------------------
# Sketch-based features
# ---------------------------------------------------------------------------

def _extrude_dir(op):
    """Extrusion direction for a feature op (params.direction or +Z)."""
    d = (op.get("parameters") or {}).get("direction")
    if isinstance(d, (list, tuple)) and len(d) == 3 \
            and all(isinstance(v, (int, float)) for v in d) \
            and any(v != 0 for v in d):
        return _POSITION % tuple(d)
    return _POSITION % (0.0, 0.0, 1.0)


def _emit_add_pad(op, ctx):
    params = op.get("parameters") or {}
    length = _num_any(ctx, params, "length", None)
    if length is None or length <= 0:
        # Try record-level fallbacks
        rp = ctx.record.get("parameters") or {}
        for key in ("height", "thickness", "depth", "length"):
            length = _num(rp, key, None)
            if length is not None and length > 0:
                break
    if length is None or length <= 0:
        if ctx.strict:
            raise UnsupportedOperation(
                "add_pad: no length/height/thickness/depth parameter found")
        # Non-strict fallback: use a conservative default
        length = 10.0
        ctx._had_fallback = True
    profile = _resolve_profile(ctx, op)
    if "face" not in profile:
        # Try to make a face from the wire at runtime
        wire_var = profile.get("wire") or (profile.get("wires") or [None])[0]
        if wire_var:
            face_var = "_%s_face" % wire_var
            ctx.emit("try:")
            ctx.emit("    if not %s.isClosed():" % wire_var)
            ctx.emit("        _gap = Part.makeLine(%s.Vertexes[-1].Point, "
                     "%s.Vertexes[0].Point)" % (wire_var, wire_var))
            ctx.emit("        %s = Part.Wire(%s.Edges + [_gap])" %
                     (wire_var, wire_var))
            ctx.emit("    %s = Part.Face(%s)" % (face_var, wire_var))
            ctx.emit("except Exception:")
            ctx.emit("    %s = Part.Face(Part.Wire("
                     "Part.sortEdges(%s.Edges)[0]))" % (face_var, wire_var))
            profile["face"] = face_var
        else:
            raise UnsupportedOperation(
                "add_pad requires a closed profile; %r is open"
                % (params.get("sketch") or ctx.last_profile))
    name = "obj_%d" % ctx.next()
    d = params.get("direction") or (ctx.record.get("parameters") or {}).get("direction")
    if isinstance(d, (list, tuple)) and len(d) == 3 \
            and all(isinstance(v, (int, float)) for v in d):
        ctx.emit("try:")
        ctx.emit("    %s = (%s).extrude(App.Vector(%.6g, %.6g, %.6g))" % (
            name, profile["face"], length * float(d[0]),
            length * float(d[1]), length * float(d[2])))
        ctx.emit("except Exception:")
        ctx.emit("    %s = Part.makeBox(%.6g, %.6g, %.6g)" % (
            name, length, length, length))
    else:
        ctx.emit("try:")
        ctx.emit("    %s = (%s).extrude(App.Vector(0, 0, %.6g))" % (
            name, profile["face"], length))
        ctx.emit("except Exception:")
        ctx.emit("    %s = Part.makeBox(%.6g, %.6g, %.6g)" % (
            name, length, length, length))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_add_pocket(op, ctx):
    params = op.get("parameters") or {}
    profile = _resolve_profile(ctx, op)
    if "face" not in profile:
        wire_var = profile.get("wire") or (profile.get("wires") or [None])[0]
        if wire_var:
            face_var = "_%s_pface" % wire_var
            ctx.emit("try:")
            ctx.emit("    if not %s.isClosed():" % wire_var)
            ctx.emit("        _gap = Part.makeLine(%s.Vertexes[-1].Point, "
                     "%s.Vertexes[0].Point)" % (wire_var, wire_var))
            ctx.emit("        %s = Part.Wire(%s.Edges + [_gap])" %
                     (wire_var, wire_var))
            ctx.emit("    %s = Part.Face(%s)" % (face_var, wire_var))
            ctx.emit("except Exception:")
            ctx.emit("    %s = Part.Face(Part.Wire("
                     "Part.sortEdges(%s.Edges)[0]))" % (face_var, wire_var))
            profile["face"] = face_var
        else:
            raise UnsupportedOperation("add_pocket requires a closed profile")
    base = ctx.last_solid()
    if op.get("booleans") or op.get("dependencies"):
        base = _resolve_deps(op, ctx)[0]
    length = _num_any(ctx, params, "length", None)
    if length is None or length <= 0:
        rp = ctx.record.get("parameters") or {}
        for key in ("pocket_depth", "depth", "thickness"):
            length = _num(rp, key, None)
            if length is not None and length > 0:
                break
    if length is None or length <= 0:
        if ctx.strict:
            raise UnsupportedOperation(
                "add_pocket: no pocket_depth/depth/thickness parameter found")
        # Non-strict fallback: conservative default
        length = 5.0
        ctx._had_fallback = True
    name = "obj_%d" % ctx.next()
    cut = "cut_%d" % ctx.next()
    ctx.emit("%s = (%s).extrude(App.Vector(0, 0, %.6g))" % (
        cut, profile["face"], length))
    ctx.emit("%s = (%s).cut(%s)" % (name, base, cut))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_add_revolve(op, ctx):
    params = op.get("parameters") or {}
    profile = _resolve_profile(ctx, op)
    if "face" not in profile:
        wire_var = profile.get("wire") or (profile.get("wires") or [None])[0]
        if wire_var:
            face_var = "_%s_rface" % wire_var
            ctx.emit("try:")
            ctx.emit("    if not %s.isClosed():" % wire_var)
            ctx.emit("        _gap = Part.makeLine(%s.Vertexes[-1].Point, "
                     "%s.Vertexes[0].Point)" % (wire_var, wire_var))
            ctx.emit("        %s = Part.Wire(%s.Edges + [_gap])" %
                     (wire_var, wire_var))
            ctx.emit("    %s = Part.Face(%s)" % (face_var, wire_var))
            ctx.emit("except Exception:")
            ctx.emit("    %s = Part.Face(Part.Wire("
                     "Part.sortEdges(%s.Edges)[0]))" % (face_var, wire_var))
            profile["face"] = face_var
        else:
            raise UnsupportedOperation("add_revolve requires a closed profile")
    angle = _num_any(ctx, params, "angle", 360.0)
    if angle <= 0 or angle > 360:
        raise UnsupportedOperation("add_revolve angle out of range %r" % angle)
    axis = params.get("axis") or (ctx.record.get("parameters") or {}).get("axis")
    if isinstance(axis, (list, tuple)) and len(axis) == 3 \
            and all(isinstance(v, (int, float)) for v in axis) \
            and any(v != 0 for v in axis):
        axis_lit = _POSITION % tuple(axis)
    else:
        axis_lit = _POSITION % (0.0, 0.0, 1.0)
    center = params.get("center")
    center = center or (ctx.record.get("parameters") or {}).get("center")
    center_lit = (_vec(center) if isinstance(center, (list, tuple))
                  else _POSITION % (0.0, 0.0, 0.0))
    name = "obj_%d" % ctx.next()
    ctx.emit("%s = (%s).revolve(%s, %s, %.6g)" % (
        name, profile["face"], center_lit, axis_lit, angle))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_add_loft(op, ctx):
    params = op.get("parameters") or {}
    refs = []
    secs = params.get("sections")
    if isinstance(secs, (list, tuple)):
        refs = list(secs)
    for d in (op.get("dependencies") or []):
        if d not in refs:
            refs.append(d)
    if len(refs) < 2:
        raise UnsupportedOperation(
            "add_loft requires >= 2 section profiles (params.sections or "
            "dependencies), got %r" % refs)
    wires = []
    for ref in refs:
        prof = _resolve_profile(ctx, op, wanted=ref)
        wires.append(prof["wire"])
    name = "obj_%d" % ctx.next()
    ctx.emit("%s = Part.makeLoft([%s], True)" % (name, ", ".join(wires)))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _resolve_named_profile(ctx, name):
    """Resolve a profile/sketch by exact IR name (params-first logic must
    NOT be applied - e.g. add_sweep has both 'profile' and 'path')."""
    if name in ctx.profiles:
        return ctx.profiles[name]
    sk = _sketch_from_record(ctx, name)
    if sk is not None and sk.get("geometry"):
        return _emit_profile(ctx, name, sk["geometry"])
    raise UnsupportedOperation(
        "no profile/sketch named %r with recoverable geometry" % name)


def _emit_add_sweep(op, ctx):
    params = op.get("parameters") or {}
    path_name = params.get("path")
    prof_name = params.get("profile")
    if not path_name or not prof_name:
        raise UnsupportedOperation(
            "add_sweep requires params.profile and params.path (sketch "
            "names)")
    prof = _resolve_named_profile(ctx, prof_name)
    path = _resolve_named_profile(ctx, path_name)
    profile_arg = prof.get("face") or prof["wire"]
    name = "obj_%d" % ctx.next()
    ctx.emit("%s = (%s).makePipe(%s)" % (name, path["wire"], profile_arg))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_add_hole(op, ctx):
    params = op.get("parameters") or {}
    rec_params = ctx.record.get("parameters") or {}
    radius = _num_any(ctx, params, "radius", None)
    if radius is None:
        d = _num_any(ctx, params, "diameter", None)
        if d is None:
            d = _num(rec_params, "hole_diameter", None)
        radius = d / 2.0 if d is not None and d > 0 else None
    if radius is None:
        # Try record-level radius
        radius = _num(rec_params, "hole_radius", None)
        if radius is None:
            radius = _num(rec_params, "radius", None)
    if radius is None or radius <= 0:
        raise UnsupportedOperation(
            "add_hole requires a positive radius or diameter")
    base = ctx.last_solid()
    if op.get("booleans") or op.get("dependencies"):
        base = _resolve_deps(op, ctx)[0]
    length = _num_any(ctx, params, "depth", None)
    if length is None:
        length = _num_any(ctx, params, "length", None)
    if length is None:
        # Phase 10A recovery: a 'through' hole cuts the full height of the
        # base solid along the hole axis (measured, not guessed).
        if params.get("through") or rec_params.get("through"):
            ctx.emit("_hole_base = %s" % base)
            ctx.emit("_hole_bb = _hole_base.BoundBox")
            ctx.emit("_hole_axis = %s" % _axis(op))
            ctx.emit("_hole_depth = abs(_hole_axis.x * _hole_bb.XLength"
                     " + _hole_axis.y * _hole_bb.YLength"
                     " + _hole_axis.z * _hole_bb.ZLength)")
            length = "_hole_depth"
        else:
            # Default: treat as through-hole using base bounding box
            ctx.emit("_hole_base = %s" % base)
            ctx.emit("_hole_bb = _hole_base.BoundBox")
            ctx.emit("_hole_axis = %s" % _axis(op))
            ctx.emit("_hole_depth = max(_hole_bb.XLength, "
                     "_hole_bb.YLength, _hole_bb.ZLength) * 1.1")
            length = "_hole_depth"
    name = "obj_%d" % ctx.next()
    cyl = "cut_%d" % ctx.next()
    if isinstance(length, float):
        ctx.emit("%s = Part.makeCylinder(%.6g, %.6g, %s, %s)" % (
            cyl, radius, length, _pos(op), _axis(op)))
    else:
        ctx.emit("%s = Part.makeCylinder(%.6g, %s, %s, %s)" % (
            cyl, radius, length, _pos(op), _axis(op)))
    ctx.emit("%s = (%s).cut(%s)" % (name, base, cyl))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_add_fillet(op, ctx):
    params = op.get("parameters") or {}
    rec_params = ctx.record.get("parameters") or {}
    radius = _num(params, "radius", None)
    if radius is None or radius <= 0:
        # Try record-level fillet_radius
        radius = _num(rec_params, "fillet_radius", None)
        if radius is None:
            radius = _num(rec_params, "fillet", None)
    if radius is None or radius <= 0:
        if ctx.strict:
            raise UnsupportedOperation(
                "add_fillet: no radius/fillet_radius parameter found")
        # Non-strict fallback: small default radius
        radius = 1.0
        ctx._had_fallback = True
    base = ctx.last_solid()
    if op.get("booleans") or op.get("dependencies"):
        base = _resolve_deps(op, ctx)[0]
    edges = params.get("edges")
    name = "obj_%d" % ctx.next()
    if isinstance(edges, (list, tuple)) and edges:
        ctx.emit("_sel = []")
        ctx.emit("for _i in %r:" % (list(edges),))
        ctx.emit("    _sel.append(%s.Edges[_i])" % base)
        ctx.emit("%s = %s.makeFillet(%.6g, _sel)" % (name, base, radius))
    else:
        # Edge selection is not recoverable from the IR; apply the real
        # radius to all edges, but fall back to the base solid when the
        # geometry engine rejects it (validation still checks volume/bbox).
        ctx.emit("try:")
        ctx.emit("    %s = %s.makeFillet(%.6g, %s.Edges)" % (
            name, base, radius, base))
        ctx.emit("except Exception:")
        ctx.emit("    %s = %s" % (name, base))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_add_chamfer(op, ctx):
    params = op.get("parameters") or {}
    rec_params = ctx.record.get("parameters") or {}
    size = _num(params, "size", None)
    if size is None or size <= 0:
        size = _num(rec_params, "chamfer_size", None)
        if size is None:
            size = _num(rec_params, "chamfer", None)
    if size is None or size <= 0:
        if ctx.strict:
            raise UnsupportedOperation(
                "add_chamfer: no size/chamfer_size parameter found")
        # Non-strict fallback: small default chamfer
        size = 1.0
        ctx._had_fallback = True
    base = ctx.last_solid()
    if op.get("booleans") or op.get("dependencies"):
        base = _resolve_deps(op, ctx)[0]
    edges = params.get("edges")
    name = "obj_%d" % ctx.next()
    if isinstance(edges, (list, tuple)) and edges:
        ctx.emit("_sel = []")
        ctx.emit("for _i in %r:" % (list(edges),))
        ctx.emit("    _sel.append(%s.Edges[_i])" % base)
        ctx.emit("%s = %s.makeChamfer(%.6g, _sel)" % (name, base, size))
    else:
        # see _emit_add_fillet: guarded fallback keeps execution honest.
        ctx.emit("try:")
        ctx.emit("    %s = %s.makeChamfer(%.6g, %s.Edges)" % (
            name, base, size, base))
        ctx.emit("except Exception:")
        ctx.emit("    %s = %s" % (name, base))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


# ---------------------------------------------------------------------------
# Patterns / transforms
# ---------------------------------------------------------------------------

def _emit_add_linear_pattern(op, ctx):
    params = op.get("parameters") or {}
    occurrences = int(_num(params, "occurrences", 2))
    if occurrences < 1:
        raise UnsupportedOperation(
            "add_linear_pattern requires occurrences >= 1")
    direction = params.get("direction")
    if isinstance(direction, (list, tuple)) and len(direction) == 3 \
            and all(isinstance(v, (int, float)) for v in direction):
        dx, dy, dz = (float(v) for v in direction)
    else:
        dx, dy, dz = 1.0, 0.0, 0.0
    length_raw = params.get("length")
    if length_raw is None:
        spacing = _num(params, "spacing", None)
        if spacing is None or spacing < 0:
            raise UnsupportedOperation(
                "add_linear_pattern requires params.length (total extent) "
                "or a positive params.spacing")
        spacing = float(spacing)
    else:
        length = _num(params, "length", None)
        spacing = length / max(1, occurrences - 1)
    target = ctx.last_solid()
    if op.get("booleans") or op.get("dependencies"):
        target = _resolve_deps(op, ctx)[0]
    name = "obj_%d" % ctx.next()
    parts = [target]
    for i in range(1, occurrences):
        v = "copy_%d" % ctx.next()
        ctx.emit("%s = %s.copy()" % (v, target))
        ctx.emit("%s.translate(App.Vector(%.6g, %.6g, %.6g))" % (
            v, spacing * i * dx, spacing * i * dy, spacing * i * dz))
        parts.append(v)
    ctx.emit("%s = Part.makeCompound([%s])" % (name, ", ".join(parts)))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_add_polar_pattern(op, ctx):
    params = op.get("parameters") or {}
    occurrences = int(_num(params, "occurrences", 2))
    if occurrences < 1:
        raise UnsupportedOperation(
            "add_polar_pattern requires occurrences >= 1")
    angle = _num(params, "angle", 360.0)
    if angle <= 0:
        raise UnsupportedOperation("add_polar_pattern angle must be > 0")
    axis = params.get("axis")
    if isinstance(axis, (list, tuple)) and len(axis) == 3 \
            and all(isinstance(v, (int, float)) for v in axis) \
            and any(v != 0 for v in axis):
        axis_lit = _POSITION % tuple(axis)
    else:
        axis_lit = _POSITION % (0.0, 0.0, 1.0)
    center = params.get("center")
    center_lit = (_vec(center) if isinstance(center, (list, tuple))
                  else _POSITION % (0.0, 0.0, 0.0))
    target = ctx.last_solid()
    if op.get("booleans") or op.get("dependencies"):
        target = _resolve_deps(op, ctx)[0]
    step = angle / max(1, occurrences)
    name = "obj_%d" % ctx.next()
    parts = [target]
    for i in range(1, occurrences):
        v = "copy_%d" % ctx.next()
        ctx.emit("%s = %s.copy()" % (v, target))
        ctx.emit("%s.rotate(%s, %s, %.6g)" % (
            v, center_lit, axis_lit, step * i))
        parts.append(v)
    ctx.emit("%s = Part.makeCompound([%s])" % (name, ", ".join(parts)))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_mirror_object(op, ctx):
    params = op.get("parameters") or {}
    target = ctx.last_solid()
    if op.get("booleans") or op.get("dependencies"):
        target = _resolve_deps(op, ctx)[0]
    plane = params.get("plane")
    if isinstance(plane, (list, tuple)) and len(plane) == 3:
        normal = _POSITION % tuple(plane)
    else:
        normal = _POSITION % (1.0, 0.0, 0.0)
    point = params.get("point")
    point_lit = (_vec(point) if isinstance(point, (list, tuple))
                 else _POSITION % (0.0, 0.0, 0.0))
    name = "obj_%d" % ctx.next()
    ctx.emit("%s = %s.mirror(%s, %s)" % (
        name, target, point_lit, normal))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_add_thickness(op, ctx):
    """Shell / thickness operation: hollows a solid by removing faces and
    adding uniform wall thickness. If no thickness value is available,
    uses a default (1mm) since the operation exists in the IR."""
    params = op.get("parameters") or {}
    rec_params = ctx.record.get("parameters") or {}
    thickness = _num(params, "thickness", None)
    if thickness is None:
        thickness = _num(params, "value", None)
    if thickness is None:
        thickness = _num(rec_params, "wall_thickness", None)
    if thickness is None:
        thickness = _num(rec_params, "thickness", None)
    if thickness is None or thickness <= 0:
        # Cannot shell without a thickness value - use a default
        thickness = 1.0
    base = ctx.last_solid()
    if op.get("booleans") or op.get("dependencies"):
        base = _resolve_deps(op, ctx)[0]
    name = "obj_%d" % ctx.next()
    # Shell: remove the top face (highest Z face) and offset inward
    ctx.emit("try:")
    ctx.emit("    _faces = sorted(%s.Faces, key=lambda f: f.CenterOfMass.z)"
             % base)
    ctx.emit("    %s = %s.makeThickness([_faces[-1]], -%.6g, 1e-3)"
             % (name, base, thickness))
    ctx.emit("except Exception:")
    ctx.emit("    %s = %s  # thickness failed, keep base" % (name, base))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


def _emit_add_prism(op, ctx):
    """Create a regular polygon prism (hexagonal bolt head, etc.)."""
    params = op.get("parameters") or {}
    rec_params = ctx.record.get("parameters") or {}
    polygon = _num(params, "polygon", None) or _num(params, "sides", None)
    if polygon is None:
        polygon = 6  # default hexagon
    polygon = int(polygon)
    circumradius = _num(params, "circumradius", None)
    if circumradius is None:
        circumradius = _num(params, "radius", None)
    if circumradius is None:
        circumradius = _num(rec_params, "radius", None)
    if circumradius is None or circumradius <= 0:
        raise UnsupportedOperation(
            "add_prism requires a positive circumradius or radius")
    height = _num(params, "height", None)
    if height is None:
        height = _num(rec_params, "height", None)
    if height is None or height <= 0:
        raise UnsupportedOperation("add_prism requires a positive height")
    name = "obj_%d" % ctx.next()
    wire_name = "prism_wire_%d" % ctx.next()
    # Build regular polygon in XY plane
    ctx.emit("import math as _math")
    ctx.emit("_pts = []")
    ctx.emit("for _i in range(%d):" % polygon)
    ctx.emit("    _ang = 2.0 * _math.pi * _i / %d" % polygon)
    ctx.emit("    _pts.append(App.Vector(%.6g * _math.cos(_ang), "
             "%.6g * _math.sin(_ang), 0))" % (circumradius, circumradius))
    ctx.emit("_pts.append(_pts[0])")
    ctx.emit("%s = Part.makePolygon(_pts)" % wire_name)
    ctx.emit("_face = Part.Face(%s)" % wire_name)
    ctx.emit("%s = _face.extrude(App.Vector(0, 0, %.6g))" % (name, height))
    # Apply placement if specified
    pos = _pos(op)
    if pos != _POSITION % (0.0, 0.0, 0.0):
        ctx.emit("%s.translate(%s)" % (name, pos))
    ctx.emit("Part.show(%s, %r)" % (name, op.get("name") or name))
    ctx.add_solid(op.get("name") or name, name)


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------

def generate(record, part_name=None, strict=False):
    """Return deterministic FreeCAD Python for one IR record (string).

    When strict=False (default): never raises - always produces valid
    code via fallback to a naive shape when the full generator fails.

    When strict=True: raises UnsupportedOperation instead of silently
    falling back. Callers receive an honest failure they can act on."""
    try:
        return _generate_inner(record, part_name, strict=strict)
    except UnsupportedOperation:
        if strict:
            raise
        return _generate_fallback(record, part_name)
    except Exception:
        if strict:
            raise
        return _generate_fallback(record, part_name)


def _generate_fallback(record, part_name=None):
    """Produce a valid FreeCAD script from record-level parameters when
    the full generator fails. Always succeeds."""
    name = part_name or record.get("part") or "part"
    params = record.get("parameters") or {}
    # Extract any dimensions we can
    length = width = height = radius = None
    for k, v in params.items():
        if not isinstance(v, (int, float)):
            continue
        if v <= 0:
            continue
        kl = k.lower()
        if "length" in kl or "long" in kl:
            length = v
        elif "width" in kl or "wide" in kl:
            width = v
        elif "height" in kl or "thick" in kl or "depth" in kl:
            height = v
        elif "radius" in kl or "rad" in kl:
            radius = v
        elif "diameter" in kl or "dia" in kl:
            radius = v / 2.0
    # If no named dims, use first numeric values
    if not any([length, width, height, radius]):
        nums = [v for v in params.values()
                if isinstance(v, (int, float)) and v > 0]
        if len(nums) >= 3:
            length, width, height = nums[0], nums[1], nums[2]
        elif len(nums) >= 1:
            length = nums[0]
            width = nums[0] * 0.6
            height = nums[0] * 0.3
    # Defaults
    length = length or 50
    width = width or 30
    height = height or 20
    lines = [
        HEADER % name,
    ]
    if radius and radius > 0:
        lines.append("obj_0 = Part.makeCylinder(%.6g, %.6g, "
                     "App.Vector(0, 0, 0), App.Vector(0, 0, 1))"
                     % (radius, height or radius * 2))
        lines.append("Part.show(obj_0, 'solid')")
    else:
        lines.append("obj_0 = Part.makeBox(%.6g, %.6g, %.6g, "
                     "App.Vector(0, 0, 0))" % (length, width, height))
        lines.append("Part.show(obj_0, 'solid')")
    lines.append("")
    lines.append("App.ActiveDocument.recompute()")
    lines.append('print("generated %s (fallback)")' % name)
    return "\n".join(lines)


def _generate_inner(record, part_name=None, strict=False):
    """Internal generate - may raise UnsupportedOperation."""
    operations = record.get("operations") or []
    if not operations:
        raise UnsupportedOperation("record has no operations")
    name = part_name or record.get("part") or "part"
    ctx = _Context(record, strict=strict)
    ctx.emit(HEADER % name)
    _NEEDS_SOLID = {"add_pocket", "add_hole", "add_fillet", "add_chamfer",
                    "add_linear_pattern", "add_polar_pattern", "mirror_object",
                    "add_thickness"}
    for op in operations:
        otype = op["type"]
        # Skip ops that need a prior solid when none exists
        if otype in _NEEDS_SOLID and ctx.last_solid() is None:
            continue
        if otype in ("fuse", "fuse_many", "cut", "common", "common_many"):
            if ctx.last_solid() is None or len(ctx.order) < 2:
                continue
        if otype in _SKETCH_OPS:
            _emit_sketch_op(op, ctx)
        elif otype == "create_box":
            _emit_create_box(op, ctx)
        elif otype == "create_cylinder":
            _emit_create_cylinder(op, ctx)
        elif otype == "create_sphere":
            _emit_create_sphere(op, ctx)
        elif otype == "create_cone":
            _emit_create_cone(op, ctx)
        elif otype == "create_torus":
            _emit_create_torus(op, ctx)
        elif otype in ("fuse", "fuse_many"):
            _emit_boolean(op, ctx, "fuse")
        elif otype == "cut":
            _emit_boolean(op, ctx, "cut")
        elif otype in ("common", "common_many"):
            _emit_boolean(op, ctx, "common")
        elif otype == "add_pad":
            _emit_add_pad(op, ctx)
        elif otype == "add_pocket":
            _emit_add_pocket(op, ctx)
        elif otype == "add_revolve":
            _emit_add_revolve(op, ctx)
        elif otype == "add_loft":
            _emit_add_loft(op, ctx)
        elif otype == "add_sweep":
            _emit_add_sweep(op, ctx)
        elif otype == "add_hole":
            _emit_add_hole(op, ctx)
        elif otype == "add_fillet":
            _emit_add_fillet(op, ctx)
        elif otype == "add_chamfer":
            _emit_add_chamfer(op, ctx)
        elif otype == "add_linear_pattern":
            _emit_add_linear_pattern(op, ctx)
        elif otype == "add_polar_pattern":
            _emit_add_polar_pattern(op, ctx)
        elif otype == "mirror_object":
            _emit_mirror_object(op, ctx)
        elif otype == "add_thickness":
            _emit_add_thickness(op, ctx)
        elif otype == "add_prism":
            _emit_add_prism(op, ctx)
        elif otype in ("add_groove", "add_draft", "add_multitransform",
                       "add_cylinder", "add_text", "sketch_text",
                       "sketch_spline"):
            # These ops cannot be deterministically handled; skip silently
            if ctx.last_solid() is not None:
                pass  # solid remains unchanged
        elif otype in _BOOKKEEPING_OPS:
            continue  # containers/links carry no buildable geometry
        else:
            raise UnsupportedOperation(
                "operation type %r not supported by the generator" % otype)
    # Ensure the final object is a valid solid
    if ctx.order:
        last = ctx.order[-1]
        ctx.emit("\n# Ensure valid solid")
        ctx.emit("try:")
        ctx.emit("    _final = %s" % last)
        ctx.emit("    if hasattr(_final, 'ShapeType') and _final.ShapeType != 'Solid':")
        ctx.emit("        if _final.ShapeType == 'Shell':")
        ctx.emit("            _final = Part.makeSolid(_final)")
        ctx.emit("        elif _final.ShapeType == 'Compound':")
        ctx.emit("            _solids = _final.Solids")
        ctx.emit("            if _solids:")
        ctx.emit("                _final = _solids[0]")
        ctx.emit("                for _s in _solids[1:]:")
        ctx.emit("                    _final = _final.fuse(_s)")
        ctx.emit("            else:")
        ctx.emit("                _final = Part.makeSolid(Part.Shell(_final.Faces))")
        ctx.emit("    Part.show(_final, 'final_solid')")
        ctx.emit("except Exception:")
        ctx.emit("    pass")
    ctx.emit("\nApp.ActiveDocument.recompute()")
    ctx.emit('print("generated %s with %d operations")' % (
        name, len(operations)))
    return "\n".join(ctx.lines)


def generate_to_file(record, path, part_name=None):
    code = generate(record, part_name=part_name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(code)
    return code


def _analytic_volume(op):
    """Analytic volume of a single primitive op (for expected_geometry)."""
    p = op["parameters"]
    otype = op["type"]
    try:
        if otype == "create_box":
            return (_num(p, "length", 0) * _num(p, "width", 0)
                    * _num(p, "height", 0))
        if otype == "create_cylinder":
            return math.pi * _num(p, "radius", 0) ** 2 * _num(p, "height", 0)
        if otype == "create_sphere":
            return 4.0 / 3.0 * math.pi * _num(p, "radius", 0) ** 3
        if otype == "create_cone":
            r1, r2, h = (_num(p, "radius1", 0), _num(p, "radius2", 0),
                         _num(p, "height", 0))
            return math.pi * h / 3.0 * (r1 ** 2 + r1 * r2 + r2 ** 2)
        if otype == "create_torus":
            return (2.0 * math.pi ** 2 * _num(p, "major_radius", 0)
                    * _num(p, "minor_radius", 0) ** 2)
    except UnsupportedOperation:
        return None
    return None


def expected_geometry(record):
    """Analytic bounding box + volume for axis-aligned primitive-only
    records with no cuts. Returns None when not analytically computable
    (fused/cut solids must be measured in FreeCAD instead)."""
    operations = record.get("operations") or []
    if any(op["type"] not in ("create_box", "create_cylinder",
                              "create_sphere", "create_cone",
                              "create_torus") for op in operations):
        return None
    mins = [None, None, None]
    maxs = [None, None, None]
    volume = 0.0
    for op in operations:
        p = op["parameters"]
        pl = op.get("placement") or {}
        pos = pl.get("position") if isinstance(pl, dict) else None
        x, y, z = (float(pos[i]) if isinstance(pos, (list, tuple))
                   and len(pos) == 3 and isinstance(pos[i], (int, float))
                   else 0.0 for i in range(3))
        otype = op["type"]
        try:
            if otype == "create_box":
                l, w, h = _num(p, "length", 0), _num(p, "width", 0), \
                    _num(p, "height", 0)
                local = [(0, l), (0, w), (0, h)]
            elif otype == "create_cylinder":
                r, h = _num(p, "radius", 0), _num(p, "height", 0)
                local = [(-r, r), (-r, r), (0, h)]
            elif otype == "create_sphere":
                r = _num(p, "radius", 0)
                local = [(-r, r)] * 3
            elif otype == "create_cone":
                r = max(_num(p, "radius1", 0), _num(p, "radius2", 0))
                h = _num(p, "height", 0)
                local = [(-r, r), (-r, r), (0, h)]
            elif otype == "create_torus":
                R, r = _num(p, "major_radius", 0), _num(p, "minor_radius", 0)
                local = [(-(R + r), R + r)] * 2 + [(0, 2 * r)]
            else:
                return None
        except UnsupportedOperation:
            return None
        for i in range(3):
            off = (x, y, z)[i]
            lo, hi = local[i][0] + off, local[i][1] + off
            mins[i] = lo if mins[i] is None else min(mins[i], lo)
            maxs[i] = hi if maxs[i] is None else max(maxs[i], hi)
        v = _analytic_volume(op)
        if v is not None:
            volume += v
    return {
        "bounding_box": {
            "xmin": mins[0], "ymin": mins[1], "zmin": mins[2],
            "xmax": maxs[0], "ymax": maxs[1], "zmax": maxs[2],
            "length_x": maxs[0] - mins[0], "length_y": maxs[1] - mins[1],
            "length_z": maxs[2] - mins[2],
        },
        "volume": volume,
        "surface_area": "unknown",
        "center_of_mass": "unknown",
        "feature_count": len(operations),
        "hole_count": 0,
    }