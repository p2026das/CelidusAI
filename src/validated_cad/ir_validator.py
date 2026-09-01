# -*- coding: utf-8 -*-
"""CAD IR validation (architecture section 1).

Every AI-produced IR record must pass this gate BEFORE anything is compiled or
executed. The validator rejects:

  * malformed operations (non-dict, missing/blank type)
  * invalid / unsupported operation types (never executed)
  * missing required parameters
  * non-numeric / non-finite / impossible dimensions (negative or zero
    lengths, radius >= half the plate, zero wall, degenerate pads, ...)
  * invalid dependencies / boolean operands that reference objects that do
    not exist in the operation list

It is pure validation - it never executes code and never mutates the record.
"""

import json
import math
import os

from generators.freecad_generator import (
    _PRIMITIVE_OPS, _SKETCH_OPS, _BOOKKEEPING_OPS,
)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCHEMA_PATH = os.path.join(ROOT, "schemas", "cad_schema.json")

# The operation vocabulary the deterministic compiler can build.
SUPPORTED_OPS = (_PRIMITIVE_OPS | _SKETCH_OPS | {
    "fuse", "fuse_many", "cut", "common", "common_many",
    "add_pad", "add_pocket", "add_revolve", "add_loft", "add_sweep",
    "add_hole", "add_fillet", "add_chamfer",
    "add_linear_pattern", "add_polar_pattern", "mirror_object",
} | _BOOKKEEPING_OPS)

# Ops that must carry operands via op["booleans"] (or op["dependencies"]).
_BOOLEAN_OPS = {"fuse", "fuse_many", "cut", "common", "common_many"}

# Required parameters per op type (semantic, stricter than the schema).
_REQUIRED = {
    "create_box": ["length", "width", "height"],
    "create_cylinder": ["radius", "height"],
    "create_sphere": ["radius"],
    "create_cone": ["radius1", "radius2", "height"],
    "create_torus": ["major_radius", "minor_radius"],
    "sketch_rectangle": ["length", "width"],
    "sketch_circle": ["radius"],
    "sketch_polyline": ["points"],
    "sketch_slot": ["radius", "length"],
    "add_pad": ["length"],
    "add_pocket": ["length"],
    "add_revolve": ["angle"],
    "add_loft": ["sections"],
    "add_sweep": ["profile", "path"],
    "add_hole": ["radius", "depth"],
    "add_fillet": ["radius"],
    "add_chamfer": ["size"],
    "add_linear_pattern": ["occurrences", "length"],
    "add_polar_pattern": ["occurrences", "angle"],
    "mirror_object": ["plane", "point"],
}

_POSITIVE_DIMS = {
    "create_box": ("length", "width", "height"),
    "create_cylinder": ("radius", "height"),
    "create_sphere": ("radius",),
    "create_cone": ("radius1", "radius2", "height"),
    "create_torus": ("major_radius", "minor_radius"),
    "sketch_rectangle": ("length", "width"),
    "sketch_circle": ("radius",),
    "sketch_slot": ("radius", "length"),
    "add_pad": ("length",),
    "add_pocket": ("length",),
    "add_hole": ("radius", "depth"),
    "add_fillet": ("radius",),
    "add_chamfer": ("size",),
    "add_linear_pattern": ("length",),
}

# required parameters that legitimately hold references / list values and are
# therefore exempt from the numeric-finite check (schema allows arrays now)
_NON_NUMERIC_KEYS = {
    "sketch", "sections", "profile", "path", "plane", "point",
}


def _num(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        f = float(v)
        return f if math.isfinite(f) else None
    return None


class IRValidationResult:
    def __init__(self, issues):
        self.issues = issues  # list of dicts

    @property
    def valid(self):
        return not self.issues

    def to_dict(self):
        return {"valid": self.valid, "issues": self.issues}


def validate_ir(record):
    """Return IRValidationResult. Pure: no execution, no mutation."""
    issues = []

    # ---- structural / schema -----------------------------------------
    if not isinstance(record, dict):
        return IRValidationResult([{"error_type": "malformed_record",
                                    "message": "record is not an object"}])
    try:
        import jsonschema
        schema = json.load(open(SCHEMA_PATH, encoding="utf-8"))
        try:
            jsonschema.validate(record, schema)
        except Exception as exc:  # noqa: BLE001
            issues.append({"error_type": "schema_violation",
                           "message": str(exc)[:200]})
    except ImportError:
        pass

    ops = record.get("operations") or []
    if not isinstance(ops, list) or not ops:
        issues.append({"error_type": "missing_operations",
                       "message": "record has no operations"})
        return IRValidationResult(issues)

    names = []
    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            issues.append({"error_type": "malformed_operation",
                           "message": "operation %d is not an object" % i})
            continue
        otype = op.get("type")
        if not isinstance(otype, str) or not otype:
            issues.append({"error_type": "malformed_operation",
                           "message": "operation %d has no type" % i})
            continue
        if otype not in SUPPORTED_OPS:
            issues.append({"error_type": "unsupported_operation",
                           "op_index": i, "op_type": otype,
                           "message": "operation type %r is not compiler-"
                                      "supported" % otype})
            continue
        name = op.get("name")
        names.append(name or ("#%d" % i))

        params = op.get("parameters")
        if params is None or not isinstance(params, dict):
            if otype not in _BOOLEAN_OPS and otype not in _BOOKKEEPING_OPS:
                issues.append({"error_type": "missing_parameters",
                               "op_index": i, "op_type": otype,
                               "message": "%s has no parameters dict" % otype})
            continue

        for key in _REQUIRED.get(otype, ()):
            if key not in params or params[key] is None:
                issues.append({"error_type": "missing_parameter",
                               "op_index": i, "op_type": otype,
                               "parameter": key,
                               "message": "%s[%d] missing required parameter "
                                          "%r" % (otype, i, key)})
                continue
            if key in _NON_NUMERIC_KEYS:
                continue
            val = _num(params[key])
            if val is None:
                issues.append({"error_type": "invalid_parameter",
                               "op_index": i, "op_type": otype,
                               "parameter": key,
                               "message": "%s[%d] parameter %r is not a finite "
                                          "number: %r" % (otype, i, key,
                                                          params[key])})

        for key in _POSITIVE_DIMS.get(otype, ()):
            val = _num(params.get(key))
            if val is not None and val <= 0:
                issues.append({"error_type": "impossible_dimension",
                               "op_index": i, "op_type": otype,
                               "parameter": key, "value": val,
                               "message": "%s[%d] %s=%.6g must be > 0"
                                          % (otype, i, key, val)})

        # pattern occurrence sanity
        if otype in ("add_linear_pattern", "add_polar_pattern"):
            occ = _num(params.get("occurrences"))
            if occ is not None and (occ < 2 or occ != int(occ)):
                issues.append({"error_type": "impossible_dimension",
                               "op_index": i, "op_type": otype,
                               "parameter": "occurrences", "value": occ,
                               "message": "occurrences must be an integer >= 2"})
        if otype == "add_revolve":
            ang = _num(params.get("angle"))
            if ang is not None and not (0 < ang <= 360):
                issues.append({"error_type": "impossible_dimension",
                               "op_index": i, "op_type": otype,
                               "parameter": "angle", "value": ang,
                               "message": "revolve angle must be in (0, 360]"})

        # cross-dimension impossibility: hole/radius vs plate size
        if otype == "add_hole":
            r = _num(params.get("radius"))
            d = _num(params.get("depth"))
            base = ops[0] if ops else {}
            if r is not None and base.get("type") == "create_box":
                bl, bw = _num((base.get("parameters") or {}).get("length")), \
                    _num((base.get("parameters") or {}).get("width"))
                if bl and bw and 2 * r >= min(bl, bw):
                    issues.append({"error_type": "impossible_dimension",
                                   "op_index": i, "op_type": otype,
                                   "parameter": "radius", "value": r,
                                   "message": "hole radius %.6g leaves zero "
                                              "wall (plate %.6g x %.6g)"
                                              % (r, bl, bw)})

    # ---- dependencies / boolean operands -----------------------------
    name_set = {n for n in names if n}
    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            continue
        otype = op.get("type")
        if otype in _BOOLEAN_OPS:
            operands = op.get("booleans")
            if not isinstance(operands, list) or len(operands) < 2:
                issues.append({"error_type": "invalid_dependency",
                               "op_index": i, "op_type": otype,
                               "message": "%s needs >= 2 boolean operands"
                                          % otype})
                continue
            for operand in operands:
                if operand not in name_set:
                    issues.append({"error_type": "invalid_dependency",
                                   "op_index": i, "op_type": otype,
                                   "operand": operand,
                                   "message": "%s references unknown object "
                                              "%r" % (otype, operand)})
        # sketch/pad feature references
        for key in ("sketch", "profile", "path"):
            ref = op.get("parameters", {}).get(key) if isinstance(
                op.get("parameters"), dict) else None
            if isinstance(ref, str) and ref not in name_set:
                issues.append({"error_type": "invalid_dependency",
                               "op_index": i, "op_type": otype,
                               "operand": ref,
                               "message": "%s references unknown object %r"
                                          % (otype, ref)})

    return IRValidationResult(issues)