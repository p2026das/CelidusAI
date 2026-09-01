# -*- coding: utf-8 -*-
"""Reconstruct faithful canonical CAD-IR for freecad_fcstd library parts.

The local ``data/reparsed_cache.jsonl`` already contains, for each library
part, the FULL feature tree as canonical-IR operations (add_pad, add_pocket,
add_hole, cut, fuse_many, ...) together with solved sketch geometry. These ops
are far richer than the lossy expanded_v2 IR (which omits holes/pockets), so
reconstructing from them reproduces the true source geometry.

The only defect in the reparsed ops is that boolean/feature *dependencies*
sometimes reference raw FreeCAD object names (e.g. ``Wire069``, ``Origin008``,
``XY`` datum planes, ``VarSet``/``Prop`` spreadsheets) instead of the actual
solid/sketch operation names. This module fixes those references so the existing
deterministic generator can compile and FreeCAD can reproduce the part.
"""

import copy
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

PRIMITIVE_OPS = {"create_box", "create_cylinder", "create_sphere",
                 "create_cone", "create_torus"}
FEATURE_OPS = {"add_pad", "add_pocket", "add_revolve", "add_loft", "add_sweep",
               "add_hole", "add_fillet", "add_chamfer", "add_linear_pattern",
               "add_polar_pattern", "mirror_object", "add_groove",
               "add_draft", "add_thickness", "add_multitransform",
               "add_cylinder"}
BOOL_OPS = {"fuse", "fuse_many", "cut", "common", "common_many"}
SOLID_OPS = PRIMITIVE_OPS | FEATURE_OPS | BOOL_OPS
BOOKKEEPING = {"new_body", "create_part", "link", "set_color", "set_material",
               "edit_existing", "move_by", "rename_object", "reset_doc"}

# Dependency tokens that are datums / parameters / containers, never solids.
_DATUM_PREFIXES = ("VarSet", "Prop", "Spreadsheet", "Origin", "Datum", "XY",
                  "XZ", "YZ", "Body", "Base", "Master", "SketchPlane", "Axis",
                  "Plane", "LCS", "Expression", "Group", "PartDesign")
_SKETCH_LIKE = ("Wire", "Rectangle", "Arc", "Sketch", "Circle", "Line")


def _is_datum(name):
    if not isinstance(name, str):
        return True
    for p in _DATUM_PREFIXES:
        if name.startswith(p):
            return True
    return False


def _is_sketch_like(name):
    return isinstance(name, str) and any(
        name.startswith(p) for p in _SKETCH_LIKE)


def _load_cache():
    path = os.path.join(ROOT, "data", "reparsed_cache.jsonl")
    out = {}
    if not os.path.exists(path):
        return out
    for line in open(path, encoding="utf-8"):
        if not line.strip():
            continue
        r = json.loads(line)
        out[r.get("part")] = r
    return out


def _load_expanded_v2():
    out = {}
    base = os.path.join(ROOT, "data", "expanded_v2")
    for split in ("train", "validation", "test"):
        p = os.path.join(base, "%s.jsonl" % split)
        if not os.path.exists(p):
            continue
        for line in open(p, encoding="utf-8"):
            if not line.strip():
                continue
            r = json.loads(line)
            out[r.get("part")] = r
    return out


_CACHE = None
_EV2 = None


def _reconstruct_deps(ops):
    """Return a list of rewritten operation dicts with fixed dependencies."""
    by_name = {}
    for i, o in enumerate(ops):
        nm = o.get("name") or "%s_%d" % (o.get("type"), i)
        by_name.setdefault(nm, o)
    sketch_names = {s.get("name") for s in _SKETCHS}
    solid_names = {nm for nm, o in by_name.items()
                   if o.get("type") in SOLID_OPS}
    # also treat sketches as resolvable targets for feature ops
    last_solids = []

    out = []
    for i, o in enumerate(ops):
        o = copy.deepcopy(o)
        otype = o.get("type")
        nm = o.get("name") or "%s_%d" % (otype, i)
        o["name"] = nm
        raw_deps = list(o.get("dependencies") or o.get("booleans") or [])
        if otype in BOOL_OPS:
            resolved = []
            for d in raw_deps:
                if d == nm:
                    continue
                if d in by_name and by_name[d].get("type") in SOLID_OPS:
                    resolved.append(d)
                # datum / param / sketch refs are not boolean operands
            # fill remaining from most-recent solids (positional)
            for s in reversed(last_solids):
                if len(resolved) >= 2:
                    break
                if s != nm and s not in resolved:
                    resolved.append(s)
            if len(resolved) >= 2:
                o["dependencies"] = resolved[:2]
                if "booleans" in o:
                    del o["booleans"]
            else:
                # leave what we have; generator will fall back to order
                o["dependencies"] = resolved
        elif otype in FEATURE_OPS:
            resolved = []
            for d in raw_deps:
                if d == nm:
                    continue
                if d in by_name and (by_name[d].get("type") in SOLID_OPS
                                     or by_name[d].get("type") in BOOKKEEPING):
                    resolved.append(d)
                elif d in sketch_names:
                    resolved.append(d)
                elif _is_sketch_like(d) and sketch_names:
                    # map any sketch-like ref to an available sketch
                    resolved.append(sorted(sketch_names)[0])
                # drop datum/param refs silently
            if resolved:
                o["dependencies"] = resolved
                if "booleans" in o:
                    del o["booleans"]
        else:
            # bookkeeping / sketch ops: keep as-is
            pass
        if otype in SOLID_OPS:
            last_solids.append(nm)
        out.append(o)
    return out


def reconstruct_record(part):
    """Return a canonical-IR record built from the reparsed feature tree.

    Falls back to None if no reparsed data exists for ``part``.
    """
    global _CACHE, _EV2, _SKETCHS
    if _CACHE is None:
        _CACHE = _load_cache()
    if _EV2 is None:
        _EV2 = _load_expanded_v2()
    rp = _CACHE.get(part)
    if not rp:
        return None
    _SKETCHS = [s for s in (rp.get("sketches") or [])
                if s.get("geometry") and isinstance(s["geometry"], list)
                and len(s["geometry"]) > 0]
    ops = [o for o in (rp.get("operations") or [])
           if isinstance(o, dict) and isinstance(o.get("type"), str)]
    if not ops or not _SKETCHS:
        return None
    fixed_ops = _reconstruct_deps(ops)
    ev2 = _EV2.get(part) or {}
    params = dict(ev2.get("parameters") or {})
    params.update({k: v for k, v in (rp.get("parameters") or {}).items()
                   if isinstance(v, (int, float, str))})
    rec = {
        "part": part,
        "instruction": ev2.get("instruction", "") or rp.get("instruction", ""),
        "parameters": params,
        "operations": fixed_ops,
        "sketches": _SKETCHS,
        "expected_geometry": ev2.get("expected_geometry") or rp.get(
            "expected_geometry") or {},
        "cad_plan": ev2.get("cad_plan") or rp.get("cad_plan") or [],
        "source": ev2.get("source") or rp.get("source") or {},
        "difficulty": ev2.get("difficulty", 0),
    }
    return rec
