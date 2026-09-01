# -*- coding: utf-8 -*-
"""Sketch geometry recovery for Phase 10A.

Given a CAD-IR record whose operations contain generic ``sketch`` ops with no
record-level ``sketches[].geometry`` and no parameters, deterministically
synthesize closed 2D profiles from concrete record-level design parameters.

Hard rule: geometry is only ever synthesized from concrete numeric parameters
stored in the record. Values are never invented; if the required parameter is
missing / "unknown" / non-numeric, ``UnsupportedOperation`` is raised and the
record is classified as needing clarification.

Coordinate conventions match ``generators/freecad_generator.py``:
  * sketch_rectangle -> 4 ``line`` entities, closed, XY plane, centered on cx,cy
  * sketch_circle    -> 1 ``circle`` entity (radius, center)
  * sketch_slot      -> circle + line geometry (radius, length)
  * generic sketch   -> rectangle from length+width, circle from radius, or
    a slot from slot_length/slot_width when the record params say so.
"""

import copy

from generators.freecad_generator import UnsupportedOperation


def _num(params, key):
    v = params.get(key)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if isinstance(v, str) and v.strip().lower() != "unknown":
        try:
            return float(v)
        except ValueError:
            return None
    return None


def _rect_geometry(length, width, cx=0.0, cy=0.0):
    x0, y0 = cx - length / 2.0, cy - width / 2.0
    pts = [[x0, y0], [x0 + length, y0], [x0 + length, y0 + width],
           [x0, y0 + width], [x0, y0]]
    return [{"type": "line", "points": [pts[i], pts[i + 1]]}
            for i in range(4)]


def _circle_geometry(radius, cx=0.0, cy=0.0):
    return [{"type": "circle", "radius": radius,
             "center": [cx, cy, 0.0]}]


def _slot_geometry(radius, length, cx=0.0, cy=0.0):
    half = length / 2.0
    # two semicircle caps + two straight sides, closed in X
    return [
        {"type": "circle", "radius": radius,
         "center": [cx - half, cy, 0.0]},
        {"type": "circle", "radius": radius,
         "center": [cx + half, cy, 0.0]},
        {"type": "line", "points": [[cx - half, cy - radius, 0.0],
                                    [cx + half, cy - radius, 0.0]]},
        {"type": "line", "points": [[cx + half, cy + radius, 0.0],
                                    [cx - half, cy + radius, 0.0]]},
    ]


def _regular_polygon_geometry(sides, radius, cx=0.0, cy=0.0):
    import math
    pts = []
    for i in range(sides):
        ang = 2.0 * math.pi * i / sides
        pts.append([cx + radius * math.cos(ang), cy + radius * math.sin(ang)])
    pts.append(pts[0])
    return [{"type": "line", "points": [pts[i], pts[i + 1]]}
            for i in range(sides)]


def synthesize_sketch_geometry(record, op, name=None):
    """Return a list of geometry entries for one sketch-family op, or raise
    UnsupportedOperation. ``op`` is the operation dict; record-level params
    are consulted (op params first, then record params)."""
    otype = op["type"]
    p = op.get("parameters") or {}
    rp = record.get("parameters") or {}
    params = dict(rp)
    params.update({k: v for k, v in p.items() if v is not None})
    cx = _num(params, "cx") or 0.0
    cy = _num(params, "cy") or 0.0

    if otype == "sketch_rectangle":
        length, width = _num(params, "length"), _num(params, "width")
        if length is None or width is None or length <= 0 or width <= 0:
            raise UnsupportedOperation(
                "sketch_rectangle requires concrete length+width; got %r, %r"
                % (length, width))
        return _rect_geometry(length, width, cx, cy)

    if otype == "sketch_circle":
        radius = _num(params, "radius")
        if radius is None or radius <= 0:
            raise UnsupportedOperation(
                "sketch_circle requires concrete radius; got %r" % radius)
        return _circle_geometry(radius, cx, cy)

    if otype == "sketch_slot":
        radius = _num(params, "radius")
        length = _num(params, "length")
        if radius is None or length is None or radius <= 0 or length < 0:
            raise UnsupportedOperation(
                "sketch_slot requires concrete radius+length; got %r, %r"
                % (radius, length))
        return _slot_geometry(radius, length, cx, cy)

    if otype == "sketch_regular_polygon":
        sides = _num(params, "sides")
        radius = _num(params, "radius")
        if sides is None or radius is None or sides < 3 or radius <= 0:
            raise UnsupportedOperation(
                "sketch_regular_polygon requires sides>=3 + radius")
        return _regular_polygon_geometry(int(sides), radius, cx, cy)

    if otype == "sketch":
        # generic sketch: recover from whichever concrete profile the record
        # stores. Preference: rectangle (length+width) > circle (radius) >
        # slot (slot_length/slot_width or radius+length).
        length, width = _num(params, "length"), _num(params, "width")
        radius = _num(params, "radius")
        if length is not None and width is not None and length > 0 \
                and width > 0:
            return _rect_geometry(length, width, cx, cy)
        if radius is not None and radius > 0:
            return _circle_geometry(radius, cx, cy)
        sl, sw = _num(params, "slot_length"), _num(params, "slot_width")
        if sl is not None and sw is not None and sl > 0 and sw > 0:
            return _slot_geometry(sw / 2.0, sl, cx, cy)
        raise UnsupportedOperation(
            "sketch %r: no geometry stored and no concrete recoverable "
            "dimensions (need length+width, radius, or slot_length+slot_width)"
            % (name or "sketch"))

    raise UnsupportedOperation("sketch op %r not synthesizable" % otype)


def inject_sketch_geometry(record, op, name=None, geometry=None):
    """Return a deep copy of ``record`` with synthesized geometry attached to
    a sketches[] entry that the generator can resolve. Returns (copy, name).
    """
    work = copy.deepcopy(record)
    if geometry is None:
        geometry = synthesize_sketch_geometry(record, op, name)
    if name is None:
        # Assign a deterministic per-op name and set it on the op so the
        # generator resolves it directly (freecad_generator._emit_sketch_op
        # uses op["name"] before falling back to its global ctx.next()
        # counter, which cannot be predicted statically).
        if op.get("name"):
            name = op["name"]
        else:
            idx = sum(1 for o in (record.get("operations") or [])
                      if o.get("type") == op["type"] and o is not op)
            name = "%s_%d" % (op["type"], idx)
    # set the name on the matching op in the copy
    for o in work.get("operations") or []:
        if o is not None and not o.get("name") and o.get("type") == op["type"] \
                and o.get("parameters") == op.get("parameters"):
            o["name"] = name
            break
    entry_name = name
    # match an existing sketch entry by name, else append a new one
    sketches = work.setdefault("sketches", [])
    for s in sketches:
        if s.get("name") == entry_name:
            s["geometry"] = geometry
            return work, entry_name
    sketches.append({"name": entry_name, "plane": "XY", "geometry": geometry})
    return work, entry_name