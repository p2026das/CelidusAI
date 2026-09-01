# -*- coding: utf-8 -*-
"""Explicit, configurable engineering tolerances (architecture section 5).

CAD values are never compared with naive exact equality. Every geometric
comparison goes through ToleranceConfig. Tolerances are explicit in the
configuration and adjustable per validation run.

Default profile (mm/deg):

  dimension_mm      0.001   absolute - length, width, height, thickness
  radius_mm         0.001   absolute - radii / hole diameters (checked as
                           diameter via 2*radius)
  position_mm       0.01    absolute - hole centers, bolt circles, placements
  angle_deg         0.01    absolute - revolve/polar angles
  volume_fraction   0.001   RELATIVE (1e-3 of the expected volume)
  surface_area_fraction 0.005  RELATIVE
  count             exact   integer equality (holes, occurrences, features)

The relative checks also carry an absolute floor so tiny parts never fail on
rounding noise (e.g. a 0.5 mm^3 solid may differ by < 1e-3 relative).
"""

from dataclasses import dataclass, asdict, field


@dataclass
class ToleranceConfig:
    dimension_mm: float = 0.001
    radius_mm: float = 0.001
    position_mm: float = 0.01
    angle_deg: float = 0.01
    volume_fraction: float = 0.001
    volume_abs_mm3: float = 1e-3
    surface_area_fraction: float = 0.005
    surface_area_abs_mm2: float = 1e-3
    count: bool = True  # integer quantities compare exactly

    @classmethod
    def from_dict(cls, d):
        known = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in (d or {}).items() if k in known})

    def to_dict(self):
        return asdict(self)


def _rel_close(actual, expected, fraction, floor):
    diff = abs(actual - expected)
    return diff <= floor or diff <= fraction * abs(expected)


def within(actual, expected, kind, tol):
    """Return (passed: bool, tolerance_string). `kind` selects the tolerance
    class (dimension/radius/position/angle/volume/surface_area/count)."""
    if kind == "dimension":
        return abs(actual - expected) <= tol.dimension_mm, \
            "±%.6f mm" % tol.dimension_mm
    if kind == "radius":
        return abs(actual - expected) <= tol.radius_mm, \
            "±%.6f mm" % tol.radius_mm
    if kind == "position":
        return abs(actual - expected) <= tol.position_mm, \
            "±%.6f mm" % tol.position_mm
    if kind == "angle":
        return abs(actual - expected) <= tol.angle_deg, \
            "±%.6f deg" % tol.angle_deg
    if kind == "volume":
        ok = _rel_close(actual, expected, tol.volume_fraction,
                        tol.volume_abs_mm3)
        return ok, "±%.4g%% rel" % (100 * tol.volume_fraction)
    if kind == "surface_area":
        ok = _rel_close(actual, expected, tol.surface_area_fraction,
                        tol.surface_area_abs_mm2)
        return ok, "±%.4g%% rel" % (100 * tol.surface_area_fraction)
    if kind == "count":
        return int(actual) == int(expected), "exact integer"
    raise ValueError("unknown tolerance kind %r" % kind)


# Named check kinds used by the geometry validator.
DIMENSION = "dimension"
RADIUS = "radius"
POSITION = "position"
ANGLE = "angle"
VOLUME = "volume"
SURFACE_AREA = "surface_area"
COUNT = "count"