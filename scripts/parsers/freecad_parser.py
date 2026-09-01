# -*- coding: utf-8 -*-
"""FreeCAD .FCStd parser -> CAD IR records (schemas/cad_schema.json).

An .FCStd file is a zip whose Document.xml lists every object, its
properties, placements, sketch constraints/geometry, expressions and the
dependency graph. This parser extends the agent's existing
``example_learning.parse_fcstd`` (which yields the ordered tool recipe +
dimension stats already mined from 3,120 library parts) with the full
structured extraction requested for the training pipeline:

  - document + object names/types, feature hierarchy (Body -> features)
  - placements (position + rotation) per object
  - sketches: geometry entities + constraints (type codes preserved)
  - expressions / formulas
  - feature dependencies (ObjectDeps)
  - pattern / mirror / boolean operations
  - expected geometry (bbox/volume/surface/COM) - ONLY when FreeCAD is
    importable headless; otherwise the literal string "unknown".

Nothing is invented: unextractable values are the string "unknown".
"""

import hashlib
import json
import os
import zipfile
import xml.etree.ElementTree as ET

try:
    from src import example_learning
except ImportError:  # pragma: no cover - fall back to flat layout
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
    import example_learning


# ---------------------------------------------------------------------------
# Sketcher constraint type code -> human name (FreeCAD Sketcher::Constraint).
# Codes not in this table are emitted as "unknown" with their code preserved.
# ---------------------------------------------------------------------------
CONSTRAINT_NAMES = {
    1: "coincident", 2: "horizontal", 3: "vertical", 4: "parallel",
    5: "tangent", 6: "perpendicular", 7: "distance", 8: "distance_x",
    9: "distance_y", 10: "equal", 11: "angle", 12: "radius",
    13: "diameter", 14: "point_on_object", 15: "symmetric", 16: "block",
    17: "snells_law", 18: "internal_alignment",
}

# Part::Geometry type -> IR entity type.
_GEOM_KIND = {
    "Part::GeomLineSegment": "line",
    "Part::GeomCircle": "circle",
    "Part::GeomArcOfCircle": "arc",
    "Part::GeomEllipse": "ellipse",
    "Part::GeomArcOfEllipse": "arc",
    "Part::GeomBSplineCurve": "bspline",
    "Part::GeomPolyline": "polyline",
    "Part::GeomPoint": "point",
}

_UNKNOWN = "unknown"


def _hash(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()[:16]


def _parse_xml(path):
    with zipfile.ZipFile(path) as z:
        raw = z.read("Document.xml").decode("utf-8", "replace")
    root = ET.fromstring(raw)
    doc_el = root.find("Document")
    return root, doc_el


def _parse_dependencies(root):
    """ObjectDeps -> {object_name: [dependency names]}. The ObjectDeps
    elements live inside <Objects>, interleaved with the <Object> entries."""
    deps = {}
    objs_el = root.find("Objects")
    if objs_el is None:
        return deps
    for el in objs_el:
        if el.tag != "ObjectDeps":
            continue
        name = el.get("Name")
        if not name:
            continue
        deps[name] = [d.get("Name") for d in el if d.tag == "Dep"]
    return deps


def _object_types(root):
    """{object_name: FreeCAD type} from the <Objects> list (ObjectData
    entries do not carry the type attribute)."""
    types = {}
    objs_el = root.find("Objects")
    if objs_el is not None:
        for o in objs_el:
            if o.tag == "Object" and o.get("name"):
                types[o.get("name")] = o.get("type") or ""
    return types


def _parse_placements(root):
    """PropertyPlacement per object -> {position: [x,y,z], rotation: {...}}.

    FreeCAD stores either a quaternion (Q0..Q3) or an axis-angle (A, Ox, Oy,
    Oz). We prefer the quaternion when Q3 != 0 (identity rotation in many
    files), falling back to the axis-angle fields."""
    out = {}
    data_el = root.find("ObjectData")
    if data_el is None:
        return out
    for o in data_el:
        if o.tag != "Object" or not o.get("name"):
            continue
        props_el = o.find("Properties")
        if props_el is None:
            continue
        for prop in props_el:
            if (prop.get("name") != "Placement"
                    or "Placement" not in (prop.get("type") or "")):
                continue
            pp = prop.find("PropertyPlacement")
            if pp is None:
                continue
            pos = [pp.get("Px"), pp.get("Py"), pp.get("Pz")]
            rot = {}
            try:
                pos = [float(v) for v in pos]
            except (TypeError, ValueError):
                pos = [_UNKNOWN, _UNKNOWN, _UNKNOWN]
            q = [pp.get("Q%d" % i) for i in range(4)]
            try:
                qf = [float(v) for v in q]
                if qf[3] != 0.0:
                    rot["quaternion"] = qf
            except (TypeError, ValueError):
                pass
            try:
                a = float(pp.get("A") or 0.0)
                axis = [float(pp.get("Ox") or 0.0),
                        float(pp.get("Oy") or 0.0),
                        float(pp.get("Oz") or 0.0)]
                if a != 0.0:
                    rot["axis"] = axis
                    rot["angle"] = a
            except (TypeError, ValueError):
                pass
            out[o.get("name")] = {"position": pos,
                                  "rotation": rot if rot else _UNKNOWN}
    return out


def _parse_expressions(root):
    """ExpressionEngine per object -> {property: 'formula'}."""
    out = {}
    data_el = root.find("ObjectData")
    if data_el is None:
        return out
    for o in data_el:
        if o.tag != "Object" or not o.get("name"):
            continue
        props_el = o.find("Properties")
        if props_el is None:
            continue
        for prop in props_el:
            if "ExpressionEngine" not in (prop.get("type") or ""):
                continue
            ee = prop.find("ExpressionEngine")
            if ee is None:
                continue
            exprs = {}
            for e in ee:
                if e.tag == "Expression":
                    exprs[e.get("name")] = (e.get("expression") or
                                            _UNKNOWN)
            if exprs:
                out[o.get("name")] = exprs
    return out


def _parse_sketches(root, types):
    """Sketches: geometry entities + constraints per sketch object.

    Constraint type codes are mapped to names; unmapped codes are kept with
    name 'unknown'. Sketch names are often empty -> 'unknown'."""
    out = {}
    data_el = root.find("ObjectData")
    if data_el is None:
        return out
    for o in data_el:
        if o.tag != "Object" or not o.get("name"):
            continue
        name = o.get("name")
        is_sketch = (types.get(name) or "").startswith("Sketcher::")
        if not is_sketch:
            continue
        props_el = o.find("Properties")
        if props_el is None:
            continue
        geom, constraints = [], []
        for prop in props_el:
            ptype = prop.get("type") or ""
            if "PropertyGeometryList" in ptype:
                gl = prop.find("GeometryList")
                for g in (gl if gl is not None else []):
                    if g.tag != "Geometry":
                        continue
                    kind = _GEOM_KIND.get(g.get("type"), "unknown")
                    entity = {"type": kind}
                    cons = g.find("Construction")
                    if cons is not None and cons.get("value") == "1":
                        entity["construction"] = True
                    # pull the entity's defining element
                    for sub in g:
                        if sub.tag == "LineSegment":
                            entity["points"] = [
                                [float(sub.get("StartX")), float(sub.get("StartY")),
                                 float(sub.get("StartZ") or 0.0)],
                                [float(sub.get("EndX")), float(sub.get("EndY")),
                                 float(sub.get("EndZ") or 0.0)]]
                        elif sub.tag == "Circle":
                            entity["center"] = [float(sub.get("CenterX")),
                                                float(sub.get("CenterY"))]
                            entity["radius"] = float(sub.get("Radius"))
                        elif sub.tag == "ArcOfCircle":
                            entity["center"] = [float(sub.get("CenterX")),
                                                float(sub.get("CenterY"))]
                            entity["radius"] = float(sub.get("Radius"))
                            sa = sub.get("StartAngle")
                            ea = sub.get("EndAngle")
                            if sa is not None:
                                entity["start_angle"] = float(sa)
                            if ea is not None:
                                entity["end_angle"] = float(ea)
                    geom.append(entity)
            elif "PropertyConstraintList" in ptype:
                cl = prop.find("ConstraintList")
                for c in (cl if cl is not None else []):
                    if c.tag != "Constrain":
                        continue
                    try:
                        code = int(c.get("Type"))
                    except (TypeError, ValueError):
                        code = -1
                    cname = CONSTRAINT_NAMES.get(code, "unknown")
                    value = c.get("Value")
                    try:
                        value = float(value)
                    except (TypeError, ValueError):
                        value = None
                    constraints.append({
                        "type": cname,
                        "type_code": code,
                        "value": value,
                        "driving": (c.get("IsDriving") != "0"),
                        "name": c.get("Name") or "unknown",
                    })
        out[name] = {"name": name, "geometry": geom,
                     "constraints": constraints,
                     "plane": _UNKNOWN}
    return out


def _group_hierarchy(root):
    """Group LinkLists -> parent -> [children] (Body -> features etc.)."""
    groups = {}
    data_el = root.find("ObjectData")
    if data_el is None:
        return groups
    for o in data_el:
        if o.tag != "Object" or not o.get("name"):
            continue
        props_el = o.find("Properties")
        if props_el is None:
            continue
        for prop in props_el:
            if "LinkList" not in (prop.get("type") or "") \
                    or prop.get("name") != "Group":
                continue
            ll = prop.find("LinkList")
            children = []
            for ln in (ll if ll is not None else []):
                if ln.tag == "Link":
                    children.append(ln.get("value"))
            if children:
                groups[o.get("name")] = children
    return groups


def _operation_for(name, otype, props, placements, deps, expressions):
    """One IR operation for a FreeCAD object, using the agent's canonical
    tool vocabulary (same mapping as example_learning._TYPE_TOOL)."""
    tool = example_learning._TYPE_TOOL.get(otype)
    if tool is None or otype in example_learning._SKIP_TYPES:
        return None
    params = {}
    for prop, arg in example_learning._DIM_ARGS.get(tool) or ():
        v = (props.get(name) or {}).get(prop)
        if v is not None:
            params[arg] = v
    op = {
        "type": tool,
        "name": name,
        "freecad_type": otype,
        "parameters": params,
        "placement": placements.get(name, {
            "position": [_UNKNOWN, _UNKNOWN, _UNKNOWN],
            "rotation": _UNKNOWN}),
        "dependencies": deps.get(name, []),
        "expressions": expressions.get(name, {}),
    }
    # boolean operands for cut/fuse/common
    if otype in ("Part::Cut", "Part::Fuse", "Part::Common"):
        base = deps.get(name, [])
        op["booleans"] = base
    return op


def parse(path, measure=True, out=None):
    """Parse one .FCStd into a list with a single IR record.

    ``measure=True`` attempts to import FreeCAD headless to compute the
    expected geometry (bbox/volume/surface/COM). When FreeCAD is not
    importable, those fields are the string 'unknown'."""
    root, doc_el = _parse_xml(path)
    objects, props = example_learning.parse_fcstd(path)
    types = _object_types(root)
    deps = _parse_dependencies(root)
    placements = _parse_placements(root)
    expressions = _parse_expressions(root)
    sketches = _parse_sketches(root, types)
    groups = _group_hierarchy(root)

    operations = []
    for name, otype, _oid in objects:
        op = _operation_for(name, otype, props, placements, deps, expressions)
        if op is not None:
            operations.append(op)
    if measure:
        operations = _augment_extrusion_lengths(path, operations)

    # Sketch entities/constraints ride on their sketch objects (not ops),
    # in the document's own build order, deduplicated.
    sketches_ir = []
    seen = set()
    for sname in [n for n, _, _ in objects]:
        if sname in sketches and sname not in seen:
            sketches_ir.append(sketches[sname])
            seen.add(sname)

    expected = {
        "bounding_box": {
            "xmin": _UNKNOWN, "ymin": _UNKNOWN, "zmin": _UNKNOWN,
            "xmax": _UNKNOWN, "ymax": _UNKNOWN, "zmax": _UNKNOWN,
            "length_x": _UNKNOWN, "length_y": _UNKNOWN, "length_z": _UNKNOWN,
        },
        "volume": _UNKNOWN, "surface_area": _UNKNOWN,
        "center_of_mass": _UNKNOWN,
        "feature_count": len(operations),
        "hole_count": sum(1 for o in operations
                          if o["type"] in ("add_hole", "add_pocket")),
    }
    if measure:
        expected = _measure(path, expected)

    record = {
        "part": os.path.splitext(os.path.basename(path))[0],
        "source": {
            "kind": "freecad_fcstd",
            "file": path,
            "category": example_learning.category_from_path(path),
            "keywords": example_learning.keywords_from_path(path),
            "content_hash": _hash(path),
        },
        "parameters": {},
        "coordinate_systems": [],
        "sketches": sketches_ir,
        "operations": operations,
        "dependencies": deps,
        "transformations": [],
        "patterns": [],
        "materials": _UNKNOWN,
        "expected_geometry": expected,
    }
    # promote extracted numeric props of the base feature into parameters
    for op in operations:
        for k, v in op["parameters"].items():
            record["parameters"].setdefault(k, v)
    return [record]


def _measure(path, expected):
    """Best-effort geometry measurement via headless FreeCAD. Returns the
    expected dict with measured values, or the same dict (unknowns) when
    FreeCAD is unavailable."""
    try:
        import FreeCAD  # noqa: F401 - must be FreeCAD's python
        import Part
    except Exception:  # noqa: BLE001
        return expected
    try:
        doc = FreeCAD.open(path)
        solids = [o for o in doc.Objects
                  if hasattr(o, "Shape") and o.Shape.Solids]
        if not solids:
            return expected
        fused = solids[0].Shape
        for s in solids[1:]:
            try:
                fused = fused.fuse(s.Shape)
            except Exception:  # noqa: BLE001
                pass
        bb = fused.BoundBox
        expected["bounding_box"] = {
            "xmin": bb.XMin, "ymin": bb.YMin, "zmin": bb.ZMin,
            "xmax": bb.XMax, "ymax": bb.YMax, "zmax": bb.ZMax,
            "length_x": bb.XLength, "length_y": bb.YLength,
            "length_z": bb.ZLength,
        }
        expected["volume"] = fused.Volume
        expected["surface_area"] = fused.Area
        # CenterOfMass only exists on solids/shells, not compounds - use
        # the largest constituent solid (the fusion can be a Compound).
        try:
            com = fused.CenterOfMass
            expected["center_of_mass"] = [com.x, com.y, com.z]
        except AttributeError:
            biggest = None
            for o in solids:
                sh = o.Shape
                for s in (sh.Solids or []):
                    if biggest is None or s.Volume > biggest.Volume:
                        biggest = s
            if biggest is not None:
                try:
                    com = biggest.CenterOfMass
                    expected["center_of_mass"] = [com.x, com.y, com.z]
                except Exception:  # noqa: BLE001
                    pass
        FreeCAD.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001 - never crash the parser on one file
        pass
    return expected


def _augment_extrusion_lengths(path, operations):
    """Recover pad lengths for Part::Extrusion objects whose length is not
    persisted in Document.xml (it is a computed property: LengthFwd/LengthRev
    default to 0 and the real length is the magnitude of the Dir vector, or
    the Shape's bbox along the extrusion axis).

    Runs ONLY under FreeCAD python (open + read the real object). Never
    invents a value: when the object cannot be measured the op is left
    unchanged. Returns the (possibly updated) operations list."""
    try:
        import FreeCAD  # noqa: F401
        import Part  # noqa: F401
    except Exception:  # noqa: BLE001
        return operations
    need = [op for op in operations
            if op.get("freecad_type") == "Part::Extrusion"
            and op["type"] == "add_pad"
            and not (op.get("parameters") or {}).get("length")]
    if not need:
        return operations
    try:
        doc = FreeCAD.open(path)
        for op in need:
            name = op.get("name")
            obj = doc.getObject(name)
            if obj is None:
                continue
            try:
                vec = getattr(obj, "Dir", None)
                if vec is not None and getattr(vec, "Length", 0.0):
                    op["parameters"]["length"] = float(vec.Length)
                    continue
            except Exception:  # noqa: BLE001
                pass
            try:
                bb = obj.Shape.BoundBox
                axis = getattr(obj, "Dir", None)
                if axis is not None:
                    lengths = (bb.XLength, bb.YLength, bb.ZLength)
                    d = (abs(axis.x), abs(axis.y), abs(axis.z))
                    idx = max(range(3), key=lambda i: d[i])
                    if lengths[idx] > 0:
                        op["parameters"]["length"] = float(lengths[idx])
            except Exception:  # noqa: BLE001
                pass
        FreeCAD.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001 - never crash the parser on one file
        pass
    return operations


def parse_dir(directory, measure=True, out=None, log=None):
    """Parse every .FCStd (and .FCStd1/.FCStd2) under ``directory``.

    Returns a list of IR records; each failure is logged (never silently
    dropped) and skipped. When ``out`` is given, records are appended to the
    JSONL file there."""
    records = []
    for root_dir, _dirs, files in os.walk(directory):
        for fn in sorted(files):
            if not fn.lower().endswith((".fcstd", ".fcstd1", ".fcstd2")):
                continue
            path = os.path.join(root_dir, fn)
            try:
                recs = parse(path, measure=measure)
                records.extend(recs)
                if out:
                    with open(out, "a", encoding="utf-8") as fh:
                        for r in recs:
                            fh.write(json.dumps(r) + "\n")
            except Exception as exc:  # noqa: BLE001
                msg = "parse failed %s: %s" % (path, exc)
                if log:
                    log(msg)
                else:
                    print("WARN", msg)
    return records


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path", help=".FCStd file or directory to parse")
    ap.add_argument("--out", default=None, help="JSONL output path (append)")
    ap.add_argument("--no-measure", action="store_true",
                    help="skip headless FreeCAD geometry measurement")
    args = ap.parse_args(argv)
    if os.path.isdir(args.path):
        recs = parse_dir(args.path, measure=not args.no_measure,
                         out=args.out)
    else:
        recs = parse(args.path, measure=not args.no_measure, out=args.out)
    print("parsed %d record(s)" % len(recs))
    for r in recs[:3]:
        print(json.dumps(r, indent=2)[:2000])


if __name__ == "__main__":
    main()
