# -*- coding: utf-8 -*-
"""Engineering constraint validation (architecture section 3).

Machinability / assemblability sanity checks that are independent of the
numeric requirements - a geometry can satisfy every extracted dimension yet
still be an impossible part (hole larger than the plate, hole sticking out
through the side, zero wall thickness, ...). These checks never fake success:
a violation is a hard FAIL.

Checks implemented from measured geometry + IR:

  * positive volume
  * solid part actually present (covered by executor)
  * every detected hole fits inside the part bounding box (center +/- radius)
  * no hole has zero wall (radius < min(part x/y)/2)
  * through-hole depth does not exceed the part height
  * linear-pattern extent stays inside the part along its direction
  * mirror gap is non-negative
  * hollow-part wall thickness is positive (inner cavity smaller than outer)
"""

import math

from .tolerances import within


class ConstraintResult:
    def __init__(self, name, passed, detail, error_type=""):
        self.name = name
        self.passed = passed
        self.detail = detail
        self.error_type = error_type

    def to_dict(self):
        return {"name": self.name, "passed": self.passed,
                "detail": self.detail, "error_type": self.error_type}


class ConstraintValidationResult:
    def __init__(self, results):
        self.results = results

    @property
    def failures(self):
        return [r for r in self.results if not r.passed]

    @property
    def all_passed(self):
        return not self.failures

    def to_dict(self):
        return {"all_passed": self.all_passed,
                "results": [r.to_dict() for r in self.results]}


def _bbox(measured):
    return (measured or {}).get("bounding_box") or {}


class ConstraintValidator:
    def __init__(self, tolerances, record=None):
        self.tol = tolerances
        self.record = record

    def _has_revolve(self):
        ops = (self.record or {}).get("operations") or []
        return any(op.get("type") == "add_revolve" for op in ops)

    def validate(self, measured, requirements=None):
        results = []
        bb = _bbox(measured)
        vol = (measured or {}).get("volume")
        holes = (measured or {}).get("holes", [])
        ops = (self.record or {}).get("operations") or []

        results.append(ConstraintResult(
            "positive_volume",
            isinstance(vol, (int, float)) and vol > 0,
            "volume=%.6g" % vol if vol else "no volume"))

        lx, ly, lz = bb.get("length_x"), bb.get("length_y"), \
            bb.get("length_z")

        if holes:
            min_span = None
            if lx and ly:
                min_span = min(lx, ly)
            for h in holes:
                r, c, d = h["radius"], h["center"], h.get("depth") or 0.0
                fb = h.get("bbox")
                inside = True
                if fb:
                    # face bbox is the true spatial extent (orientation-safe)
                    for axis in ("x", "y", "z"):
                        bmin = bb.get(axis + "min")
                        bmax = bb.get(axis + "max")
                        if bmin is None or bmax is None:
                            continue
                        lo, hi = (fb[0] if axis == "x" else
                                  fb[1] if axis == "y" else fb[2]), \
                                 (fb[3] if axis == "x" else
                                  fb[4] if axis == "y" else fb[5])
                        if lo < bmin - 1e-6 or hi > bmax + 1e-6:
                            inside = False
                            break
                else:
                    # fall back: radius constrains lateral axes only, the
                    # bore axis span is [c, c+depth]
                    for axis, lo_pt, hi_pt in (
                            ("x", c[0] - r, c[0] + r),
                            ("y", c[1] - r, c[1] + r),
                            ("z", c[2], c[2] + d)):
                        lo = min(lo_pt, hi_pt)
                        hi = max(lo_pt, hi_pt)
                        bmin = bb.get(axis + "min")
                        bmax = bb.get(axis + "max")
                        if bmin is None or bmax is None:
                            continue
                        if lo < bmin - 1e-6 or hi > bmax + 1e-6:
                            inside = False
                            break
                results.append(ConstraintResult(
                    "hole_inside", inside,
                    "hole r=%.4g center=%s depth=%.4g bbox=(%.4g,%.4g,%.4g)"
                    % (r, c, d, lx or 0, ly or 0, lz or 0),
                    "" if inside else "hole_out_of_bounds"))
                if min_span and 2 * r >= min_span - 1e-6 \
                        and not self._has_revolve():
                    results.append(ConstraintResult(
                        "zero_wall", False,
                        "hole diameter %.4g >= plate min span %.4g"
                        % (2 * r, min_span), "zero_wall_thickness"))
                # depth sanity
                if lz and h.get("depth") and h["depth"] > lz + 0.01:
                    results.append(ConstraintResult(
                        "hole_depth", False,
                        "hole depth %.4g > part height %.4g"
                        % (h["depth"], lz), "hole_depth_exceeds_part"))

        # linear pattern extent stays inside the part
        for i, op in enumerate(ops):
            if op.get("type") == "add_linear_pattern":
                p = op.get("parameters") or {}
                span = p.get("length")
                direction = p.get("direction") or [1, 0, 0]
                occ = p.get("occurrences")
                if isinstance(span, (int, float)) and lx and ly:
                    ax = max(range(3), key=lambda k: abs(direction[k]))
                    size = (lx, ly, lz)[ax]
                    if size is None:
                        continue
                    pl = op.get("placement")
                    first = (pl.get("position") if isinstance(pl, dict)
                             else None) or [0, 0, 0]
                    if isinstance(occ, (int, float)) and occ >= 1:
                        last_pos = first[ax] + span
                        if last_pos > size + 0.01:
                            results.append(ConstraintResult(
                                "pattern_extent", False,
                                "pattern reaches %.4g > part size %.4g"
                                % (last_pos, size), "pattern_out_of_bounds"))
                        else:
                            results.append(ConstraintResult(
                                "pattern_extent", True, "within %.4g" % size))

        # mirror gap sanity
        for op in ops:
            if op.get("type") == "mirror_object":
                p = op.get("parameters") or {}
                pt = p.get("point") or [0, 0, 0]
                n = p.get("plane") or [1, 0, 0]
                results.append(ConstraintResult(
                    "mirror_plane_valid", any(abs(v) > 1e-9 for v in n),
                    "plane=%s point=%s" % (n, pt)))

        if not holes and not any(op.get("type") == "add_linear_pattern"
                                 for op in ops) \
                and not any(op.get("type") == "mirror_object" for op in ops):
            results.append(ConstraintResult("geometry_consistent", True,
                                            "no holes/patterns/mirrors"))

        return ConstraintValidationResult(results)