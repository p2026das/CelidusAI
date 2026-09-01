# -*- coding: utf-8 -*-
"""Requirement extraction (architecture section 4).

The user prompt is parsed into explicit, named engineering requirements that
the geometry validator later compares against measured FreeCAD geometry.

Two sources are combined:

  * record ``parameters``  - authoritative design intent when present
    (the benchmark records carry exactly the dimensions the instruction
    encodes), and
  * free-form instruction text - scanned for ``<number> <unit>`` values and
    count phrases ("four Ø8 holes"); this is the primary source for
    production prompts that carry no parameters dict.

Every requirement carries the metadata needed to (a) measure it against the
resulting geometry (kind, axis), (b) repair the IR deterministically
(op_index, param_key), and (c) compute an independent analytical volume
cross-check where the family is derivable.

Nothing is guessed: requirements that cannot be mapped to a measurable
property are marked ``checkable=False`` and reported as *unverified* rather
than silently passing.
"""

import math
import re

from .tolerances import (DIMENSION, RADIUS, POSITION, ANGLE, VOLUME, COUNT)


class Requirement:
    __slots__ = ("name", "kind", "expected", "unit", "tol_kind", "axis",
                 "op_index", "param_key", "checkable", "source", "is_diameter")

    def __init__(self, name, kind, expected, unit="mm", tol_kind=None,
                 axis=None, op_index=None, param_key=None, checkable=True,
                 source="parameters", is_diameter=False):
        self.name = name
        self.kind = kind            # semantic kind (see _KIND_TO_TOL)
        self.expected = float(expected)
        self.unit = unit
        self.tol_kind = tol_kind or _KIND_TO_TOL.get(kind, DIMENSION)
        self.axis = axis
        self.op_index = op_index
        self.param_key = param_key
        self.checkable = checkable
        self.source = source
        self.is_diameter = is_diameter

    def to_dict(self):
        return {"name": self.name, "kind": self.kind,
                "expected": self.expected, "unit": self.unit,
                "tol_kind": self.tol_kind, "axis": self.axis,
                "op_index": self.op_index, "param_key": self.param_key,
                "checkable": self.checkable, "source": self.source,
                "is_diameter": self.is_diameter}


_KIND_TO_TOL = {
    "dimension": DIMENSION, "radius": RADIUS, "hole_diameter": RADIUS,
    "hole_radius": RADIUS, "position": POSITION, "angle": ANGLE,
    "count": COUNT, "volume": VOLUME, "surface_area": "surface_area",
}


# ---------------------------------------------------------------------------
# parameter-name -> requirement kind
# ---------------------------------------------------------------------------

def _kind_from_param(name):
    n = name.lower()
    if "hole_diameter" in n or "hole_d" in n:
        return "hole_diameter"
    if "hole_radius" in n or "hole_r" in n:
        return "hole_radius"
    if "bolt_circle" in n:
        return "position"
    if n in ("outer_radius", "inner_radius", "radius", "radius1", "radius2",
             "disk_radius", "ring_radius", "seat_radius", "pedestal_radius",
             "leg_radius", "bar_radius", "sphere_radius", "profile_radius",
             "bottom_radius", "top_radius", "bore_radius", "fillet_radius",
             "cone_radius", "cone_top_radius", "cylinder_radius",
             "chamfer_size") or n.endswith("_radius"):
        return "radius"
    if n in ("hole_count", "occurrences", "pattern_count", "count"):
        return "count"
    if n == "angle":
        return "angle"
    if n in ("volume",):
        return "volume"
    if n == "surface_area":
        return "surface_area"
    if n in ("length", "width", "thickness", "height", "depth",
             "wall_thickness", "gap", "offset") or n.endswith("_length") \
            or n.endswith("_width") or n.endswith("_height") \
            or n.endswith("_thickness"):
        return "dimension"
    return None


def _axis_from_name(name):
    n = name.lower()
    if n.endswith("width") or n == "width":
        return "y"
    if n.endswith(("height", "thickness", "depth")):
        return "z"
    return "x"


# ---------------------------------------------------------------------------
# instruction-text scanning
# ---------------------------------------------------------------------------

_NUMBER = r"(\d+(?:\.\d+)?)"
_NUMWORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
             "eight": 8, "twelve": 12, "single": 1}
_PH = r"(?:\{[^}]*\}\s*)?"  # optional {placeholder} in template prompts
_COUNT_RE = re.compile(
    r"(?i)\b(one|two|three|four|five|six|eight|twelve|single|\d+)\s+"
    + _PH + r"(?:[o0]\s*)?" + _PH + r"(?:\d+(?:\.\d+)?\s*)?" + _PH
    + r"(?:(?:mm|deg)\s*)?" + _PH + r"(?:[o0]\s*)?" + _PH
    + r"(?:\d+(?:\.\d+)?\s*)?" + _PH
    + r"(holes?|radius holes?|bolt holes?|occurrences?|legs?|repetitions?|times)\b")
_VALUE_RE = re.compile(
    r"(?i)\b" + _NUMBER + r"\s*(mm|deg|degree|degrees|°|millimet(?:er|ers))\b")
# Explicit diameter indicators: "⌀12", "Ø12", "diameter 12", "bore 12",
# "drilled hole 12". Captures the numeric value as a hole diameter even when
# the bare value regex would otherwise miss it or mislabel it.
_DIAMETER_RE = re.compile(
    r"(?i)(?:⌀|Ø|diameter|bore|drilled\s+hole|drill)\s*" + _NUMBER)
# Metric threads: "M6" -> 6 mm major diameter hole.
_THREAD_RE = re.compile(r"(?i)\bM(\d+(?:\.\d+)?)\b")
_WORD = re.compile(r"[a-zA-Z][a-zA-Z\-]*")


_DELIM = set(" ,;:.()[]\n\t\r")


def _context(text, span, window=5):
    """Words immediately before/after a match span (for label classification).

    The window is clipped at the nearest clause delimiter (comma, semicolon,
    parenthesis, ...) on each side so that a number in a *different* clause
    (e.g. "86.0 mm radius, 19.0 mm thick") cannot pollute the label of the
    value being classified. Only the words in the same clause as the value are
    used for nearest-word classification.
    """
    s0, s1 = span
    pre_seg = text[max(0, s0 - 90):s0]
    for i in range(len(pre_seg) - 1, -1, -1):
        if pre_seg[i] in _DELIM:
            pre_seg = pre_seg[i + 1:]
            break
    post_seg = text[s1:s1 + 60]
    for i in range(len(post_seg)):
        if post_seg[i] in _DELIM:
            post_seg = post_seg[:i]
            break
    before = _WORD.findall(pre_seg)
    after = _WORD.findall(post_seg)
    return before[-window:], after[:window]


_NEAR_WORD = {
    "outer radius": ("outer_radius", "radius", None),
    "inner radius": ("inner_radius", "radius", None),
    "bore": ("inner_radius", "radius", None),
    "bolt hole": ("hole_diameter", "hole_diameter", None),
    "bolt": ("hole_diameter", "hole_diameter", None),
    "holes": ("hole_diameter", "hole_diameter", None),
    "hole": ("hole_diameter", "hole_diameter", None),
    "radius": ("radius", "radius", None),
    "diameter": ("hole_diameter", "hole_diameter", None),
    "thick": ("thickness", "dimension", "z"),
    "thickness": ("thickness", "dimension", "z"),
    "depth": ("depth", "dimension", "z"),
    "high": ("height", "dimension", "z"),
    "tall": ("height", "dimension", "z"),
    "height": ("height", "dimension", "z"),
    "long": ("length", "dimension", "x"),
    "length": ("length", "dimension", "x"),
    "wide": ("width", "dimension", "y"),
    "width": ("width", "dimension", "y"),
    "wall": ("wall_thickness", "dimension", "z"),
    "gap": ("gap", "dimension", "x"),
}


def _classify_value(pre, post):
    """Classify a <number><unit> match into (name, kind, axis) or None.

    The keyword nearest to the value wins (a "width 80 mm" match must not be
    re-labelled by an unrelated "length 120 mm" earlier in the sentence), so
    the immediately preceding and following words are consulted first; the
    wider context only disambiguates compound phrases (outer radius, bolt
    hole)."""
    nearest = []
    if pre:
        nearest.append(pre[-1])
    if post:
        nearest.append(post[0])
    near = " ".join(nearest).lower()
    ctx = " ".join(pre + post).lower()
    # Multi-word phrases take precedence over single keywords so that a
    # "bolt circle" is measured as a position (bolt-circle radius), not as a
    # hole diameter, and a "bore"/"drilled hole" is a diameter.
    if "bolt circle" in ctx or "pitch circle" in ctx:
        return ("bolt_circle_radius", "position", None)
    if "bolt hole" in ctx:
        return ("hole_diameter", "hole_diameter", None)
    if "drilled hole" in ctx or "drill" in ctx:
        return ("hole_diameter", "hole_diameter", None)
    for kw, res in _NEAR_WORD.items():
        if kw in near:
            return res
    words = ctx
    for kw, res in _NEAR_WORD.items():
        if kw in words:
            return res
    return None


def extract_from_text(instruction):
    """Scan a prompt for numeric requirements + counts."""
    reqs = []
    for m in _DIAMETER_RE.finditer(instruction):
        value = float(m.group(1))
        reqs.append(Requirement("hole_diameter", "hole_diameter", value,
                                unit="mm", source="text"))
    for m in _THREAD_RE.finditer(instruction):
        value = float(m.group(1))  # M6 -> 6 mm major diameter
        reqs.append(Requirement("hole_diameter", "hole_diameter", value,
                                unit="mm", source="text"))
    for m in _VALUE_RE.finditer(instruction):
        value = float(m.group(1))
        unit = m.group(2).lower()
        pre, post = _context(instruction, m.span())
        is_deg = "deg" in unit or "°" in unit or "degree" in unit
        if is_deg:
            # angular values only count when they describe a feature sweep
            # (revolve/sweep angle); "rotated N degrees" is orientation.
            if any(w in ("rotated", "rotate", "rotation", "rotating")
                   for w in pre):
                continue
            if not any(w in ("revolve", "sweep", "angle", "sweeps")
                       for w in pre + post):
                continue
            name, kind, axis = "angle", "angle", None
        else:
            cls = _classify_value(pre, post)
            if cls is None:
                continue
            name, kind, axis = cls
            if kind == "hole_diameter":
                name = "hole_diameter"
        reqs.append(Requirement(name, kind, value,
                                unit=("deg" if "deg" in unit or "°" in unit
                                      else "mm"),
                                axis=axis, source="text"))
    for m in _COUNT_RE.finditer(instruction):
        raw = m.group(1)
        if raw.lower() in _NUMWORDS:
            count = _NUMWORDS[raw.lower()]
        else:
            count = int(raw)
        reqs.append(Requirement("hole_count", "count", count,
                                tol_kind=COUNT, source="text"))
    return reqs


# ---------------------------------------------------------------------------
# record parameters -> requirements
# ---------------------------------------------------------------------------

def extract_from_parameters(parameters):
    reqs = []
    for name, value in (parameters or {}).items():
        kind = _kind_from_param(name)
        if kind is None:
            continue
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        if kind == "hole_radius":
            reqs.append(Requirement("hole_diameter", "hole_diameter",
                                    2 * float(value), source="parameters",
                                    is_diameter=True))
        elif kind == "count":
            reqs.append(Requirement(name, "count", float(value),
                                    tol_kind=COUNT, source="parameters"))
        elif kind == "position":
            reqs.append(Requirement(name, "position", float(value),
                                    source="parameters"))
        else:
            reqs.append(Requirement(name, kind, float(value),
                                    axis=_axis_from_name(name),
                                    source="parameters"))
    return reqs


# ---------------------------------------------------------------------------
# IR mapping: point requirements at the operation that governs them
# ---------------------------------------------------------------------------

_OP_AXIS = {
    "create_box": {"length": "x", "width": "y", "height": "z"},
    "create_cylinder": {"height": "z", "radius": "d"},
    "create_cone": {"height": "z", "radius1": "d", "radius2": "d"},
    "create_sphere": {"radius": "d"},
    "create_torus": {"major_radius": "d", "minor_radius": "d"},
    "sketch_rectangle": {"length": "x", "width": "y"},
    "sketch_slot": {"length": "x", "radius": "y"},
    "add_pad": {"length": "z"},
    "add_pocket": {"length": "z"},
    "add_loft": {"height": "z"},
    "add_sweep": {"length": "z"},
    "add_revolve": {"angle": None, "sketch": None},
    "add_linear_pattern": {"occurrences": None, "length": "x"},
    "add_polar_pattern": {"occurrences": None, "angle": None},
    "mirror_object": {},
    "add_fillet": {"radius": None},
    "add_chamfer": {"size": None},
    "add_hole": {"radius": "d", "depth": "z"},
}

_ALIAS = {
    "length": ("length", "height"), "width": ("width",),
    "thickness": ("thickness", "height"), "height": ("height", "length"),
    "depth": ("depth", "length"),
    "radius": ("radius", "radius1", "radius2", "major_radius"),
    "outer_radius": ("radius", "radius1"),
    "inner_radius": ("radius", "radius2"),
}

# requirement name -> candidate IR parameter keys, used for value-aware
# mapping onto the op that actually governs the dimension.
_PARAM_ALIAS = {
    "length": ("length", "height", "depth"),
    "width": ("width",),
    "thickness": ("thickness", "height", "depth"),
    "height": ("height", "length"),
    "depth": ("depth", "length"),
    "wall_thickness": ("wall_thickness", "thickness", "height"),
    "ring_thickness": ("thickness", "height"),
    "seat_thickness": ("thickness", "height"),
    "top_thickness": ("thickness", "height"),
    "base_height": ("height", "length"),
    "leg_height": ("height", "length"),
    "cone_height": ("height", "length"),
    "bar_length": ("length", "height"),
    "slot_length": ("length", "height"),
    "slot_width": ("width",),
    "top_length": ("length", "height"),
    "top_width": ("width",),
    "frame_width": ("width",),
    "pattern_length": ("length", "height"),
    "offset": ("offset", "length", "width"),
    "radius": ("radius", "radius1", "radius2", "major_radius"),
    "outer_radius": ("radius", "radius1", "major_radius"),
    "inner_radius": ("radius", "radius2"),
    "bar_radius": ("radius", "radius1"),
    "leg_radius": ("radius", "radius1"),
    "seat_radius": ("radius", "radius1"),
    "disk_radius": ("radius", "radius1"),
    "pedestal_radius": ("radius", "radius1"),
    "sphere_radius": ("radius", "radius1"),
    "cone_radius": ("radius", "radius1"),
    "cone_top_radius": ("radius", "radius2"),
    "pocket_radius": ("radius",),
    "hole_diameter": ("radius",),
}

_AXIS_BY_KEY = {
    "length": "x", "width": "y", "height": "z", "thickness": "z",
    "depth": "z", "wall_thickness": "z", "offset": "x",
}


def _num(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return None


def _closest_op(req, ops, param_keys, diameter=False):
    """Op whose named parameter value is closest to the requirement value.
    Returns (op_index, param_key) or None."""
    best = None
    for i, op in enumerate(ops):
        p = op.get("parameters") or {}
        if not isinstance(p, dict):
            continue
        for key in param_keys:
            v = _num(p.get(key))
            if v is None:
                continue
            target = req.expected / 2.0 if diameter else req.expected
            d = abs(v - target)
            if best is None or d < best[0]:
                best = (d, i, key)
    return None if best is None else (best[1], best[2])


def map_to_ir(reqs, record):
    """Attach op_index / param_key / axis / is_diameter to each requirement by
    inspecting the IR operations. When ground-truth values are available the
    op whose parameter value matches the requirement is preferred (fixes
    multi-op ambiguity such as a base box vs a patterned pad); otherwise the
    first candidate op is used so the repair loop still has a handle. Axes are
    corrected for feature rotations; a requirement that cannot be measured is
    marked checkable=False (reported, never silently passed)."""
    ops = record.get("operations") or []
    for req in reqs:
        if req.kind == "count":
            if req.name == "hole_count":
                req.checkable = True  # measured from bore topology
                continue
            hit = _closest_op(req, ops, ("occurrences",))
            if hit is not None:
                req.op_index, req.param_key = hit
                req.checkable = True
            continue
        if req.kind == "angle":
            hit = _closest_op(req, ops, ("angle",))
            if hit is not None:
                req.op_index, req.param_key = hit
                req.checkable = True
            continue
        if req.kind == "position":
            # bolt-circle / pitch-circle radius is measured from the detected
            # hole centers in the validator - it does not need an IR op
            # parameter and is genuinely measurable (not unverifiable).
            req.checkable = True
            continue
        if req.kind in ("radius", "hole_diameter"):
            keys = _PARAM_ALIAS.get(req.name, ("radius",))
            hit = _closest_op(req, ops, keys, diameter=req.kind == "hole_diameter")
            if hit is not None:
                req.op_index, req.param_key = hit
                req.is_diameter = req.kind == "hole_diameter"
            req.checkable = True
            continue
        # dimension
        keys = _PARAM_ALIAS.get(req.name, (req.name,))
        hit = _closest_op(req, ops, keys)
        if hit is not None:
            i, key = hit
            req.op_index, req.param_key = i, key
            axes = _OP_AXIS.get(ops[i].get("type"), {})
            axis = axes.get(key)
            if axis is None:
                axis = _AXIS_BY_KEY.get(key)
            p = ops[i].get("parameters") or {}
            req.axis = _effective_axis(axis, ops[i], p)
            req.checkable = True
            continue
        req.checkable = False
    return reqs


def _effective_axis(axis, op, params):
    """Axis of a dimension after applying the operation's placement rotation.
    Returns 'x'/'y'/'z' or None when the axis is not aligned to a world axis
    (then the requirement cannot be measured from the bounding box)."""
    if axis is None or axis == "d":
        return None
    vec = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0),
           "z": (0.0, 0.0, 1.0)}[axis]
    pl = op.get("placement") or {}
    rot = pl.get("rotation") if isinstance(pl, dict) else None
    if not isinstance(rot, dict) or "unknown" in str(rot):
        return axis
    ax = rot.get("axis")
    ang = rot.get("angle")
    if not isinstance(ax, (list, tuple)) or len(ax) != 3 \
            or not isinstance(ang, (int, float)):
        return axis
    length = math.sqrt(sum(v * v for v in ax))
    if length < 1e-9:
        return axis
    ux, uy, uz = (float(v) / length for v in ax)
    theta = math.radians(float(ang))
    c, s = math.cos(theta), math.sin(theta)
    # Rodrigues rotation
    rx = (c + ux * ux * (1 - c)) * vec[0] + \
         (ux * uy * (1 - c) - uz * s) * vec[1] + \
         (ux * uz * (1 - c) + uy * s) * vec[2]
    ry = (uy * ux * (1 - c) + uz * s) * vec[0] + \
         (c + uy * uy * (1 - c)) * vec[1] + \
         (uy * uz * (1 - c) - ux * s) * vec[2]
    rz = (uz * ux * (1 - c) - uy * s) * vec[0] + \
         (uz * uy * (1 - c) + ux * s) * vec[1] + \
         (c + uz * uz * (1 - c)) * vec[2]
    best = max(("x", abs(rx)), ("y", abs(ry)), ("z", abs(rz)),
               key=lambda t: t[1])
    if best[1] < 0.9999:
        return None
    return best[0]


# ---------------------------------------------------------------------------
# analytical volume cross-check (independent engineering check)
# ---------------------------------------------------------------------------

def derive_analytical_volume(reqs, record=None):
    """Expected volume from the requirements for known design families, or
    None when not derivable. Independent of any recorded expected_geometry.
    Compositions whose final volume cannot be derived from operand params
    (fuse/common, pad patterns that ADD material, pockets/fillets/chamfers,
    lofts/sweeps) return None so the reproducibility pass carries the check."""
    by = {}
    for r in reqs:
        if r.checkable and r.expected and r.expected > 0:
            by[r.name.lower()] = r.expected

    def g(*names):
        for n in names:
            if n in by:
                return by[n]
        return None

    pi = math.pi
    length, width = g("length"), g("width")
    height = g("height", "thickness")
    radius = g("radius", "outer_radius", "disk_radius", "seat_radius")
    inner = g("inner_radius", "bore_radius")
    hd = g("hole_diameter")
    hr = g("hole_radius", "pocket_radius")
    occ = g("hole_count", "occurrences")
    wall = g("wall_thickness")
    frame = g("frame_width", "ring_thickness")
    r1, r2 = g("radius1"), g("radius2")

    if record:
        types = [op.get("type") for op in record.get("operations") or []]
        if any(t in ("fuse_many", "common", "common_many", "add_loft",
                     "add_sweep", "add_revolve", "add_fillet", "add_chamfer",
                     "add_pocket")
               for t in types):
            return None
        # a pattern that does not feed a cut ADDS material (pad patterns)
        has_pattern = any(t in ("add_linear_pattern", "add_polar_pattern")
                          for t in types)
        if has_pattern and "cut" not in types:
            return None
        # a hole feature without any pattern means exactly one hole;
        # a pocket's depth is unknown so its volume is not derived
        if occ is None and not has_pattern:
            if hd or g("hole_radius"):
                occ = 1
            elif g("pocket_radius"):
                return None
    if height is None and radius:
        height = g("length")  # axially-symmetric parts may call it length

    # a pattern whose holes would clip the outer wall removes less material
    # than the analytic cylinder subtraction assumes - not derivable
    bcr = g("bolt_circle_radius")
    if bcr is None:
        bcr = next((r.expected for r in reqs
                    if r.name.lower() == "bolt_circle_radius"), None)
    if bcr and hr and radius and bcr + hr > radius:
        return None
    if bcr and hd and radius and bcr + hd / 2.0 > radius:
        return None

    if length and width and height:
        if wall:
            inner_l = max(0.0, length - 2 * wall)
            inner_w = max(0.0, width - 2 * wall)
            inner_h = max(0.0, height - 2 * wall)
            if inner_l and inner_w and inner_h:
                return (length * width * height
                        - inner_l * inner_w * inner_h), "hollow_box"
        if frame:
            inner_l = max(0.0, length - 2 * frame)
            inner_w = max(0.0, width - 2 * frame)
            if inner_l and inner_w:
                return (length * width * height
                        - inner_l * inner_w * height), "frame"
        vol = length * width * height
        if hd and occ:
            r = hd / 2.0
            vol -= occ * pi * r * r * height
        elif hr and occ:
            vol -= occ * pi * hr * hr * height
        elif (hd or hr) and occ is None:
            return None  # single blind pocket / unknown depth
        return vol, "box" if (not hd and not hr) else "plate_with_holes"

    if radius and height:
        base = pi * radius * radius * height
        if inner and inner < radius:
            base = pi * (radius * radius - inner * inner) * height
            label = "pipe"
        else:
            label = "cylinder"
        if hd and occ:
            base -= occ * pi * (hd / 2.0) ** 2 * height
            label = "flange"
        elif hr and occ:
            base -= occ * pi * hr * hr * height
            label = "polar_disk"
        return base, label

    if r1 and r2 and height:
        return pi / 3.0 * height * (r1 * r1 + r1 * r2 + r2 * r2), "cone"

    if radius and inner and height:
        return pi * (radius * radius - inner * inner) * height, "washer"

    if radius and not height and not inner:
        return 4.0 / 3.0 * pi * radius ** 3, "sphere"

    return None


def extract_requirements(record):
    """Full extraction: parameters (authoritative) + instruction text + IR
    mapping + analytical volume. Returns (requirements, text_requirements)."""
    reqs = extract_from_parameters(record.get("parameters") or {})
    text_reqs = extract_from_text(record.get("instruction") or "")
    by_key = {(r.kind, round(r.expected, 3)): r for r in reqs}
    for t in text_reqs:
        key = (t.kind, round(t.expected, 3))
        if key not in by_key and not any(
                r.name == t.name and abs(r.expected - t.expected) < 1e-6
                for r in reqs):
            reqs.append(t)
    reqs = map_to_ir(reqs, record)

    analyt = derive_analytical_volume(reqs, record)
    if analyt is not None:
        vol, label = analyt
        reqs.append(Requirement("analytical_volume", "volume", vol,
                                tol_kind=VOLUME, checkable=True,
                                source="analytic:%s" % label))
    return reqs, text_reqs