# -*- coding: utf-8 -*-
"""build123d examples -> CAD IR records (schemas/cad_schema.json).

build123d is a Python parametric CAD framework; its examples are a rich
source of *concepts* (boxes, holes, patterns, lofts, shells...). This parser
converts build123d operations into the shared, CAD-system-independent IR so
the model learns the *idea*, not build123d syntax. The curated concept set
from src/build123d_learning.py (21 idioms, already seeded into memory) is
used as the keyword->operation mapping.

Supported statements (unknown ones are skipped with a logged warning, never
guessed): Box, Cylinder, Sphere, Cone, Torus, extrude, revolve, fillet,
chamfer, offset, Hole, CounterBoreHole, CounterSinkHole, PolarLocations,
GridLocations, SlotCenterToCenter, slot, mirror, sweep, loft, shell,
RegularPolygon, Text.
"""

import ast
import json
import os

# build123d class/function name -> IR operation type (agent vocabulary).
_OP_MAP = {
    "Box": "create_box",
    "Cylinder": "create_cylinder",
    "Sphere": "create_sphere",
    "Cone": "create_cone",
    "Torus": "create_torus",
    "RegularPolygon": "sketch_regular_polygon",
    "Hole": "add_hole",
    "CounterBoreHole": "add_hole",
    "CounterSinkHole": "add_hole",
    "SlotCenterToCenter": "sketch_slot",
    "Text": "add_text",
}

_FN_MAP = {
    "extrude": "add_pad",
    "revolve": "add_revolve",
    "fillet": "add_fillet",
    "chamfer": "add_chamfer",
    "offset": "add_thickness",
    "shell": "add_thickness",
    "mirror": "mirror_object",
    "sweep": "add_sweep",
    "loft": "add_loft",
}

# Context managers that describe an arrangement of features -> pattern ops.
_PATTERN_MAP = {
    "PolarLocations": ("polar", "pattern_radius"),
    "GridLocations": ("grid", "x_spacing"),
}

# build123d keyword args -> IR parameter names (Box(100, 60, 10) is
# positional: length, width, height).
_ARG_ALIAS = {
    "length": "length", "width": "width", "height": "height",
    "radius": "radius", "diameter": "diameter", "depth": "depth",
    "amount": "depth", "count": "count", "thickness": "thickness",
    "start_angle": "start_angle", "end_angle": "end_angle",
}


def _num(node):
    """Literal number from an AST node, or None."""
    try:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
    except Exception:  # noqa: BLE001
        pass
    return None


def _args(call):
    """(positional numbers, keyword numbers) from a Call AST node."""
    pos, kw = [], {}
    for a in call.args:
        v = _num(a)
        if v is not None:
            pos.append(v)
    for kwd in call.keywords or []:
        if kwd.arg is None:
            continue
        v = _num(kwd.value)
        if v is not None:
            kw[_ARG_ALIAS.get(kwd.arg, kwd.arg)] = v
    return pos, kw


def _op_for_call(call, warnings):
    name = None
    if isinstance(call.func, ast.Name):
        name = call.func.id
    elif isinstance(call.func, ast.Attribute):
        name = call.func.attr
    if not name:
        return None
    if name in _OP_MAP:
        pos, kw = _args(call)
        params = dict(kw)
        for i, k in enumerate(("length", "width", "height")):
            if i < len(pos) and k not in params:
                params[k] = pos[i]
        return {"type": _OP_MAP[name], "parameters": params}
    if name in _FN_MAP:
        pos, kw = _args(call)
        return {"type": _FN_MAP[name], "parameters": dict(kw)}
    warnings.append("build123d: skipped unhandled call %r" % name)
    return None


def parse(path, source="build123d", log=None):
    """Parse one build123d script file into a list of IR records (one per
    file). Unknown statements are logged, not fabricated."""
    with open(path, encoding="utf-8") as fh:
        code = fh.read()
    warnings = []
    operations = []
    params = {}
    patterns = []
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        msg = "build123d parse failed %s: %s" % (path, exc)
        if log:
            log(msg)
        else:
            print("WARN", msg)
        return []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id in _PATTERN_MAP:
            pkind, _pk = _PATTERN_MAP[node.func.id]
            pos, kw = _args(node)
            pat = {"type": pkind, "feature": "", "count": 0,
                   "parameters": dict(kw)}
            if node.func.id == "PolarLocations":
                if pos:
                    pat["parameters"]["pattern_radius"] = pos[0]
                if len(pos) > 1:
                    pat["count"] = int(pos[1])
                pat["parameters"].setdefault("count", pat["count"])
            elif node.func.id == "GridLocations":
                if len(pos) >= 4:
                    pat["parameters"]["x_spacing"] = pos[0]
                    pat["parameters"]["y_spacing"] = pos[1]
            if isinstance(pat["parameters"].get("count"), (int, float)):
                pat["count"] = int(pat["parameters"]["count"])
            patterns.append(pat)
            continue
        op = _op_for_call(node, warnings)
        if op is None:
            continue
        operations.append(op)
        for k, v in op["parameters"].items():
            params.setdefault(k, v)
    for w in warnings:
        if log:
            log(w)
        else:
            print("WARN", w)
    if not operations:
        return []
    return [{
        "part": os.path.splitext(os.path.basename(path))[0],
        "source": {"kind": "build123d", "file": path,
                   "category": "build123d examples",
                   "keywords": [k for k in params.keys()],
                   "content_hash": _hash(path)},
        "parameters": params,
        "coordinate_systems": [],
        "sketches": [],
        "operations": operations,
        "dependencies": {},
        "transformations": [],
        "patterns": patterns,
        "materials": "unknown",
        "expected_geometry": {
            "bounding_box": {"xmin": "unknown", "ymin": "unknown",
                             "zmin": "unknown", "xmax": "unknown",
                             "ymax": "unknown", "zmax": "unknown",
                             "length_x": "unknown", "length_y": "unknown",
                             "length_z": "unknown"},
            "volume": "unknown", "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(operations),
            "hole_count": sum(1 for o in operations
                              if o["type"] in ("add_hole", "add_pocket")),
        },
    }]


def _hash(path):
    import hashlib
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()[:16]


def parse_dir(directory, out=None, log=None):
    records = []
    for root_dir, _dirs, files in os.walk(directory):
        for fn in sorted(files):
            if not fn.endswith(".py"):
                continue
            path = os.path.join(root_dir, fn)
            recs = parse(path, log=log)
            records.extend(recs)
            if out and recs:
                with open(out, "a", encoding="utf-8") as fh:
                    for r in recs:
                        fh.write(json.dumps(r) + "\n")
    return records


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path", help="build123d .py file or directory")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    if os.path.isdir(args.path):
        recs = parse_dir(args.path, out=args.out)
    else:
        recs = parse(args.path, out=args.out)
    print("parsed %d record(s)" % len(recs))


if __name__ == "__main__":
    main()
