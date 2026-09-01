# -*- coding: utf-8 -*-
"""Learn design patterns and dimension heuristics from FreeCAD's built-in
example files (.FCStd) so future designs start from real-world idioms.

An .FCStd file is a zip archive; its Document.xml lists every object and its
properties, so examples can be mined WITHOUT FreeCAD running. The derived
feature recipes feed into the same self-authoring pipeline used for real
builds (memory.build_seqs -> recurring-window mining -> composite tools) and
the dimension stats back the model's "design primer".
"""

import math
import os
import re
import zipfile
import xml.etree.ElementTree as ET

# FreeCAD object type -> our tool vocabulary (None = bookkeeping, skip).
_TYPE_TOOL = {
    "Part::Box": "create_box",
    "Part::Cylinder": "create_cylinder",
    "Part::Sphere": "create_sphere",
    "Part::Cone": "create_cone",
    "Part::Torus": "create_torus",
    "PartDesign::Body": "new_body",
    "Sketcher::SketchObject": "sketch",
    "PartDesign::Pad": "add_pad",
    "Part::Extrusion": "add_pad",
    "PartDesign::Pocket": "add_pocket",
    "PartDesign::Revolution": "add_revolve",
    "PartDesign::Groove": "add_groove",
    "PartDesign::Hole": "add_hole",
    "PartDesign::Fillet": "add_fillet",
    "PartDesign::Chamfer": "add_chamfer",
    "PartDesign::Thickness": "add_thickness",
    "PartDesign::Draft": "add_draft",
    "PartDesign::LinearPattern": "add_linear_pattern",
    "PartDesign::PolarPattern": "add_polar_pattern",
    "PartDesign::MultiTransform": "add_multitransform",
    "PartDesign::Mirrored": "mirror_object",
    "Part::MultiFuse": "fuse_many",
    "Part::MultiCommon": "common_many",
    "Part::Cut": "cut",
    "Part::Fuse": "fuse",
    "Part::Common": "common",
    "App::Part": "create_part",
    "App::Link": "link",
}

# Tool -> [(FreeCAD property, our argument)] so we can recreate concrete
# tool calls with the example's real dimensions as defaults.
_DIM_ARGS = {
    "create_box": [("Length", "length"), ("Width", "width"), ("Height", "height")],
    "create_cylinder": [("Radius", "radius"), ("Height", "height")],
    "create_sphere": [("Radius", "radius")],
    "create_cone": [("Radius1", "radius1"), ("Radius2", "radius2"),
                    ("Height", "height")],
    "create_torus": [("MajorRadius", "major_radius"),
                     ("MinorRadius", "minor_radius")],
    "add_pad": [("Length", "length"), ("LengthFwd", "length")],
    "add_pocket": [("Length", "length")],
    "add_revolve": [("Angle", "angle")],
    "add_hole": [("Diameter", "diameter")],
    "add_fillet": [("Radius", "radius")],
    "add_chamfer": [("Size", "size")],
    "add_polar_pattern": [("Angle", "angle"), ("Count", "occurrences")],
    "add_linear_pattern": [("Length", "length"), ("Count", "occurrences")],
}

_SKIP_TYPES = {"App::Origin", "App::Line", "App::Plane", "App::Point"}

_NUMERIC_TYPES = ("PropertyLength", "PropertyDistance", "PropertyAngle",
                  "PropertyFloat", "PropertyInteger", "PropertyPercent",
                  "PropertyQuantity", "PropertyQuantityConstraint",
                  "PropertyArea", "PropertyVolume")


def _num(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _prop_value(prop):
    """Numeric value of a FreeCAD XML property, or None. Values live in
    child elements like <Float value="..."/> / <Integer value="..."/> (or
    occasionally the element text for old file versions)."""
    ptype = prop.get("type") or ""
    if not any(n in ptype for n in _NUMERIC_TYPES) and prop.get("name") not in (
            "Diameter", "Size", "Count"):
        return None
    for tag in ("Float", "Integer"):
        el = prop.find(tag)
        if el is not None and el.get("value"):
            return _num(el.get("value"))
    return _num((prop.text or "").strip())


def parse_fcstd(path):
    """Return (objects, props) for an .FCStd file.

    objects = [(name, type, id)] ordered by the document's own object id
    (the feature build order); props = {name: {property: numeric value}}.
    """
    with zipfile.ZipFile(path) as z:
        xml = z.read("Document.xml").decode("utf-8", "replace")
    root = ET.fromstring(xml)
    objects = []
    objs_el = root.find("Objects")
    for o in (objs_el if objs_el is not None else []):
        if o.tag != "Object":
            continue  # <ObjectDeps> entries precede <Object> entries
        try:
            oid = int(o.get("id"))
        except (TypeError, ValueError):
            oid = 0
        objects.append((o.get("name"), o.get("type"), oid))
    objects.sort(key=lambda t: t[2])
    props = {}
    data_el = root.find("ObjectData")
    for o in (data_el if data_el is not None else []):
        name = o.get("name")
        if not name:
            continue
        out = {}
        props_el = o.find("Properties")
        for prop in (props_el if props_el is not None else []):
            pname = prop.get("name")
            if not pname:
                continue
            v = _prop_value(prop)
            if v is not None:
                out[pname] = v
        if out:
            props[name] = out
    return objects, props


def extract_example(path):
    """Summarise one example: ordered tool recipe + concrete args + dims.

    Returns {recipe: [tool names], steps: [{name, arguments, resolved}],
    dims: {(tool, arg): [values]}, objects: [types]}."""
    objects, props = parse_fcstd(path)
    recipe = []
    steps = []
    dims = {}
    for name, otype, _oid in objects:
        tool = _TYPE_TOOL.get(otype)
        if tool is None or otype in _SKIP_TYPES:
            continue
        args = {}
        for prop, arg in _DIM_ARGS.get(tool) or ():
            v = (props.get(name) or {}).get(prop)
            if v is not None:
                args[arg] = v
                dims.setdefault(tool + "." + arg, []).append(v)
        recipe.append(tool)
        steps.append({"name": tool, "arguments": args, "resolved": args})
    return {
        "recipe": recipe,
        "steps": steps,
        "dims": dims,
        "objects": [t for _, t, _ in objects],
    }


_STOP = {"a", "an", "the", "and", "or", "of", "to", "for", "with",
         "in", "on", "part", "parts", "model", "models", "design",
         "fcstd", "parametric", "bim", "block", "blocks", "profile"}


def category_from_path(path):
    """Category = the top-level directory the part lives in (library part
    paths are like 'Architectural Parts/Bathroom/Cabinet.FCStd'), else the
    file's own name."""
    p = path.replace("\\", "/")
    parts = [x for x in p.split("/") if x]
    if len(parts) >= 2:
        return parts[0]
    return os.path.splitext(os.path.basename(path))[0]


def keywords_from_path(path):
    """Keywords from the part's file name and its directory trail - e.g.
    'Architectural Parts/Bathroom/Bathroom_cabinet_sink.FCStd' ->
    ['bathroom', 'cabinet', 'sink']. Underscores/dashes split into words."""
    p = path.replace("\\", "/")
    bits = []
    for seg in [x for x in p.split("/") if x][:-1]:
        bits.append(seg)
    bits.append(os.path.splitext(os.path.basename(path))[0])
    words = []
    for bit in bits:
        for w in re.split(r"[^A-Za-z0-9]+", bit):
            w = w.lower()
            if len(w) >= 3 and w not in _STOP:
                words.append(w)
    # de-dupe, keep order
    seen = set()
    out = []
    for w in words:
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def find_examples_dir(freecad_hints):
    """Locate FreeCAD's data/examples dir from executable hints, or from the
    CELIDUSAI_EXAMPLES_DIR env var. Returns a path or None."""
    env = os.environ.get("CELIDUSAI_EXAMPLES_DIR")
    if env:
        return env if os.path.isdir(env) else None
    for hint in freecad_hints:
        if not hint:
            continue
        cand = os.path.normpath(
            os.path.join(os.path.dirname(hint), "..", "data", "examples"))
        if os.path.isdir(cand):
            return cand
    return None


def _percentile(vals, p):
    """Linear-interpolation percentile of a sorted list (p in 0..100),
    numpy-style - the median of [15, 25] is 20, not the nearest element."""
    if not vals:
        return 0.0
    rank = p / 100.0 * (len(vals) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return vals[lo]
    frac = rank - lo
    return vals[lo] * (1.0 - frac) + vals[hi] * frac


def format_primer(summaries, max_idioms=6, max_ranges=8):
    """Compact 'design primer' text for the model, from example summaries.
    Category-aware: when parts come from a library with categories, the
    idioms are grouped under their category so the model sees the design
    domain of each pattern ("Architectural Parts" vs "Mechanical")."""
    if not summaries:
        return ""
    has_categories = any(s.get("category") for s in summaries)
    if has_categories:
        by_cat = {}
        for s in summaries:
            cat = s.get("category") or "uncategorized"
            by_cat.setdefault(cat, []).append(s)
        idioms = []
        for cat in sorted(by_cat, key=lambda c: -len(by_cat[c])):
            for s in by_cat[cat][:2]:
                rec = s["recipe"]
                if not rec:
                    continue
                idioms.append("[%s] %s: %s" % (
                    cat, s["file"],
                    " -> ".join(rec[:6]) + ("..." if len(rec) > 6 else "")))
            if len(idioms) >= max_idioms:
                break
    else:
        idioms = []
        for s in summaries:
            rec = s["recipe"]
            if not rec:
                continue
            idioms.append("%s: %s" % (
                s["file"],
                " -> ".join(rec[:6]) + ("..." if len(rec) > 6 else "")))
            if len(idioms) >= max_idioms:
                break
    # Aggregate dimensions across EVERY learned part, grouped by tool and
    # ordered by evidence (how many samples back each range), so the most
    # common dimensions across the whole library show first.
    agg = {}
    n_per_key = {}
    for s in summaries:
        for key, vals in (s["dims"] or {}).items():
            agg.setdefault(key, []).extend(vals)
            n_per_key[key] = n_per_key.get(key, 0) + len(vals)
    tool_dims = {}
    for key in agg:
        tool_dims.setdefault(key.split(".")[0], []).append(key)
    for tool in tool_dims:
        tool_dims[tool].sort(key=lambda k: (-n_per_key.get(k, 0), k))
    tools = sorted(tool_dims,
                   key=lambda t: -sum(n_per_key.get(k, 0) for k in tool_dims[t]))
    ranges = []
    for tool in tools:
        for key in tool_dims[tool]:
            vals = sorted(agg[key])
            lo, med, hi = _percentile(vals, 0), _percentile(vals, 50), \
                _percentile(vals, 100)
            ranges.append("%s %g/%g/%g (n=%d)" % (key, lo, med, hi,
                                                   n_per_key[key]))
            if len(ranges) >= max_ranges:
                break
        if len(ranges) >= max_ranges:
            break
    parts = ["DESIGN PRIMER - learned from FreeCAD's example library (%d files):"
             % len(summaries)]
    if idioms:
        parts.append("feature idioms: " + "; ".join(idioms))
    if ranges:
        parts.append("typical dimensions (mm, min/median/max, n=samples): "
                     + ", ".join(ranges))
    return "\n".join(parts)
