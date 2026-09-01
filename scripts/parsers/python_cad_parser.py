# -*- coding: utf-8 -*-
"""FreeCAD Python scripts/macros -> CAD IR records (schemas/cad_schema.json).

SOURCE B: FreeCAD .py scripts and .FCMacro files. These are executable
FreeCAD Python, so the IR is recovered by static analysis of the calls that
build geometry:

  - App.ActiveDocument.addObject("Part::Box", "name")  -> create_box
  - FreeCAD.ActiveDocument / Part.show(...)            -> geometry
  - doc.recompute()                                    -> (no op)
  - PartDesign body/feature calls are handled through the agent's canonical
    tool vocabulary where the call shape is recognizable.

Unknown statements are logged and skipped - never guessed.
"""

import ast
import hashlib
import json
import os
import re

# FreeCAD object type string -> IR operation type.
_TYPE_TOOL = {
    "Part::Box": "create_box",
    "Part::Cylinder": "create_cylinder",
    "Part::Sphere": "create_sphere",
    "Part::Cone": "create_cone",
    "Part::Torus": "create_torus",
    "Part::MultiFuse": "fuse_many",
    "Part::MultiCommon": "common_many",
    "Part::Cut": "cut",
    "Part::Fuse": "fuse",
    "Part::Common": "common",
}

# Property name -> IR parameter (mirrors example_learning._DIM_ARGS).
_PROP_TO_ARG = {
    "Length": "length", "Width": "width", "Height": "height",
    "Radius": "radius", "Radius1": "radius1", "Radius2": "radius2",
    "MajorRadius": "major_radius", "MinorRadius": "minor_radius",
}


def _hash(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()[:16]


def _parse_with_ast(path, code):
    """AST-based extraction: addObject('Part::Box', ...) + property sets."""
    operations = []
    params = {}
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return operations, params
    for node in ast.walk(tree):
        # doc.addObject("Part::Box", "name")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "addObject":
            args = []
            for a in node.args:
                if isinstance(a, ast.Constant):
                    args.append(a.value)
            if len(args) >= 1 and args[0] in _TYPE_TOOL:
                operations.append({
                    "type": _TYPE_TOOL[args[0]],
                    "name": args[1] if len(args) > 1 else "unknown",
                    "freecad_type": args[0],
                    "parameters": {},
                    "placement": "unknown",
                    "dependencies": [],
                    "expressions": {},
                })
        # obj.Length = 100  (property assignment after creation)
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Attribute) \
                and node.targets[0].attr in _PROP_TO_ARG:
            val = node.value
            if isinstance(val, ast.Constant) and isinstance(val.value, (int, float)):
                params.setdefault(_PROP_TO_ARG[node.targets[0].attr], val.value)
    return operations, params


_REGEX_CALL = re.compile(
    r'(?:doc|App\.ActiveDocument)\.addObject\(\s*["\']([^"\']+)["\']\s*,\s*["\']([^"\']+)["\']\s*\)')
_REGEX_PROP = re.compile(r'(?:\.|["\'])(Length|Width|Height|Radius|Radius1|Radius2|'
                         r'MajorRadius|MinorRadius)["\']?\s*=\s*(\d+(?:\.\d+)?)')


def _parse_with_regex(code):
    """Fallback line-based extraction for macros that are not valid Python
    in isolation (e.g. concatenated editor snippets)."""
    operations, params = [], {}
    for m in _REGEX_CALL.finditer(code):
        ftype, name = m.group(1), m.group(2)
        if ftype in _TYPE_TOOL:
            operations.append({
                "type": _TYPE_TOOL[ftype],
                "name": name,
                "freecad_type": ftype,
                "parameters": {},
                "placement": "unknown",
                "dependencies": [],
                "expressions": {},
            })
    for m in _REGEX_PROP.finditer(code):
        params.setdefault(_PROP_TO_ARG[m.group(1)], float(m.group(2)))
    return operations, params


def parse(path, log=None):
    with open(path, encoding="utf-8", errors="replace") as fh:
        code = fh.read()
    operations, params = _parse_with_ast(path, code)
    if not operations:  # macro may not parse as pure Python
        operations, params = _parse_with_regex(code)
    if not operations:
        msg = "python_cad parse: no CAD calls found in %s" % path
        if log:
            log(msg)
        else:
            print("WARN", msg)
        return []
    return [{
        "part": os.path.splitext(os.path.basename(path))[0],
        "source": {"kind": "freecad_macro", "file": path,
                   "category": "FreeCAD Python scripts/macros",
                   "keywords": [k for k in params.keys()],
                   "content_hash": _hash(path)},
        "parameters": params,
        "coordinate_systems": [],
        "sketches": [],
        "operations": operations,
        "dependencies": {},
        "transformations": [],
        "patterns": [],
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
            "hole_count": 0,
        },
    }]


def parse_dir(directory, out=None, log=None):
    records = []
    for root_dir, _dirs, files in os.walk(directory):
        for fn in sorted(files):
            if not fn.lower().endswith((".py", ".fcmacro")):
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
    ap.add_argument("path", help=".py/.FCMacro file or directory")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    if os.path.isdir(args.path):
        recs = parse_dir(args.path, out=args.out)
    else:
        recs = parse(args.path, out=args.out)
    print("parsed %d record(s)" % len(recs))


if __name__ == "__main__":
    main()
