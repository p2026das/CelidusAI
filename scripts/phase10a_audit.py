# -*- coding: utf-8 -*-
"""Phase 10A recovery + compile-level audit.

Deterministic recovery applied before generation:
  1. sketch geometry synthesis (generators/sketch_geometry.py) for
     sketch-family ops with no geometry (op params first, record params next)
  2. degenerate boolean repair (operands inferred from prior solids in
     creation order, unambiguous)
  3. add_revolve / add_hole missing-length recovery from record params
  4. alias ops (add_hole_feature -> add_hole, add_fillet_feature ->
     add_fillet, add_chamfer_feature -> add_chamfer) when params exist

The audit classifies every expanded_v2 record:
  A  compiles with the current generator (stored code or regenerated)
  B  does not compile today but compiles after deterministic recovery
  C  partially representable (recovery removes some blockers but at least
     one blocking op has no deterministic path)
  D  not representable (blocking op has no recoverable data)
  E  invalid / ambiguous / structurally broken

Compile-level only; real FreeCAD execution happens in the execution phase.
"""

import copy
import json
import os
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from generators.freecad_generator import generate, UnsupportedOperation  # noqa: E402
from generators.sketch_geometry import synthesize_sketch_geometry  # noqa: E402

SPLITS = ("train", "validation", "test")
SRC = os.path.join(ROOT, "data", "expanded_v2")
OUT = os.path.join(ROOT, "reports")

BOOKKEEPING = {"new_body", "create_part", "link", "set_color", "set_material",
               "edit_existing", "move_by", "rename_object", "reset_doc"}
SKETCH_OPS = {"sketch", "sketch_rectangle", "sketch_circle", "sketch_line",
              "sketch_arc", "sketch_polyline", "sketch_slot",
              "sketch_regular_polygon"}
ALIAS = {"add_hole_feature": "add_hole", "add_fillet_feature": "add_fillet",
         "add_chamfer_feature": "add_chamfer"}

# op types the generator emits code for (besides sketch/boolean/primitive)
FEATURE_OPS = {"add_pad", "add_pocket", "add_revolve", "add_loft", "add_sweep",
               "add_hole", "add_fillet", "add_chamfer", "add_linear_pattern",
               "add_polar_pattern", "mirror_object", "add_groove",
               "add_draft", "add_thickness", "add_multitransform",
               "add_prism", "add_cylinder"}
PRIMITIVE_OPS = {"create_box", "create_cylinder", "create_sphere",
                 "create_cone", "create_torus"}
BOOL_OPS = {"fuse", "fuse_many", "cut", "common", "common_many"}
SOLID_OPS = PRIMITIVE_OPS | FEATURE_OPS
EXTENDABLE = {"add_multitransform", "add_groove", "add_draft",
              "add_thickness", "sketch_regular_polygon", "sketch_spline",
              "add_prism", "add_cylinder"}
NON_GEOMETRY = {"add_text", "sketch_text"}


def _has_concrete(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) \
        or (isinstance(v, str) and v.strip().lower() != "unknown")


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


def _alias_op(op):
    """Return (op, aliased_type) when op is an aliasable feature op with the
    params its real form needs, else (op, None)."""
    t = op["type"]
    if t not in ALIAS:
        return op, None
    real = ALIAS[t]
    p = op.get("parameters") or {}
    need = {"add_hole": ("radius", "diameter"), "add_fillet": ("radius",),
            "add_chamfer": ("size",)}
    if not any(_has_concrete(p.get(k)) for k in need[real]):
        return op, None
    return op, real


def _repair_booleans(record):
    """Return a copy with inferred booleans filled for boolean ops that have
    an empty booleans/dependencies list. Uses creation-order fallback: prior
    solids in IR order. Unambiguous because the generator's _resolve_deps
    does the same. Returns (copy, missing) where missing is True when any
    boolean op still has <2 resolvable operands."""
    work = copy.deepcopy(record)
    created = 0
    for op in work.get("operations") or []:
        t = op["type"]
        if t in BOOL_OPS:
            refs = op.get("booleans") or op.get("dependencies") or []
            if not refs:
                op["booleans"] = ["__prior__"] * max(2, created)
            if created < 2:
                return work, True
            created = max(0, created - 1)
        elif t in SOLID_OPS:
            created += 1
        elif t in BOOKKEEPING or t in SKETCH_OPS:
            continue
        else:
            created += 1
    return work, False


def _sketch_profile_count(record):
    """Number of sketch-family ops that already have resolvable geometry or
    concrete synthesizable dimensions."""
    n = 0
    for op in record.get("operations") or []:
        if op["type"] in SKETCH_OPS:
            n += 1
    return n


def _recover_sketch_params(record):
    """Record-level params that could synthesize ONE profile for a generic
    sketch op. Returns (kind, params) or None when ambiguous/missing."""
    rp = record.get("parameters") or {}
    length, width = _num(rp, "length"), _num(rp, "width")
    radius = _num(rp, "radius")
    if length is not None and width is not None and length > 0 and width > 0:
        return "sketch_rectangle", {"length": length, "width": width,
                                    "cx": _num(rp, "cx") or 0.0,
                                    "cy": _num(rp, "cy") or 0.0}
    if radius is not None and radius > 0:
        return "sketch_circle", {"radius": radius,
                                 "cx": _num(rp, "cx") or 0.0,
                                 "cy": _num(rp, "cy") or 0.0}
    return None, None


def _try_generate(work):
    try:
        code = generate(work)
        if code:
            return True, None
        return False, "empty code"
    except UnsupportedOperation as exc:
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001
        return False, "%s: %s" % (type(exc).__name__, exc)


def classify(rec):
    """Return (class, reason, recovered_copy). Compile-level recovery applied
    deterministically; FreeCAD validation happens later."""
    ops = rec.get("operations") or []
    if not ops:
        return "E", "empty operations list", None
    if not all(isinstance(o, dict) and isinstance(o.get("type"), str)
               and o["type"] for o in ops):
        return "E", "malformed operations", None

    # already executable?
    ok, reason = _try_generate(rec)
    if ok:
        return "A", "compiles with current generator", rec

    # deterministic recovery
    work = copy.deepcopy(rec)
    blocks = []

    # 1. alias feature ops
    new_ops = []
    for op in work.get("operations") or []:
        op2, real = _alias_op(op)
        if real:
            op2 = copy.deepcopy(op2)
            op2["type"] = real
        new_ops.append(op2)
    work["operations"] = new_ops

    # 2. sketch geometry synthesis for every synthesizable sketch op
    n_sketch = 0
    for op in work.get("operations") or []:
        if op["type"] in SKETCH_OPS:
            n_sketch += 1
    from generators.sketch_geometry import inject_sketch_geometry
    synth_needed = []
    for op in work.get("operations") or []:
        if op["type"] in SKETCH_OPS:
            try:
                geo = synthesize_sketch_geometry(work, op, op.get("name"))
                work, _ = inject_sketch_geometry(work, op, None, geo)
            except UnsupportedOperation:
                synth_needed.append(op["type"])
    if synth_needed:
        blocks.append("sketch geometry missing (op(s): %s)"
                      % ", ".join(sorted(set(synth_needed))))

    # 3. degenerate boolean repair
    work, bad_bool = _repair_booleans(work)
    if bad_bool:
        blocks.append("degenerate boolean (fewer than 2 prior solids)")

    # 4. feature ops needing a profile / params
    for op in work.get("operations") or []:
        t = op["type"]
        p = op.get("parameters") or {}
        if t == "add_revolve":
            # revolve needs a profile + angle; length not needed for revolve
            pass
        if t == "add_pad" and not _has_concrete(p.get("length")):
            rl = _num(work.get("parameters") or {}, "length")
            if rl and rl > 0:
                op["parameters"]["length"] = rl
            else:
                blocks.append("add_pad missing positive length")
        if t == "add_pocket" and not _has_concrete(p.get("length")):
            blocks.append("add_pocket missing positive length")
        if t == "add_loft":
            secs = p.get("sections")
            if not (isinstance(secs, (list, tuple)) and len(secs) >= 2):
                blocks.append("add_loft without >=2 sections")
        if t == "add_sweep":
            if not (p.get("profile") and p.get("path")):
                blocks.append("add_sweep without profile+path")
        if t == "add_hole":
            if not (_has_concrete(p.get("depth")) or _has_concrete(p.get("length"))
                    or p.get("through")):
                # recover from record params
                rp = work.get("parameters") or {}
                if _has_concrete(rp.get("depth")):
                    op["parameters"]["depth"] = rp["depth"]
                else:
                    blocks.append("add_hole missing depth (and not through)")

    # 5. extendable ops with no deterministic path
    otypes = [o["type"] for o in work.get("operations") or []]
    ext = [t for t in otypes if t in EXTENDABLE]
    if ext:
        blocks.append("extendable op(s) with uncertain params: %s"
                      % ", ".join(sorted(set(ext))))
    ng = [t for t in otypes if t in NON_GEOMETRY]
    if ng:
        blocks.append("non-geometry op(s): %s" % ", ".join(sorted(set(ng))))
    unsupported = [t for t in otypes
                   if t not in BOOKKEEPING and t not in SKETCH_OPS
                   and t not in ALIAS and t not in EXTENDABLE
                   and t not in NON_GEOMETRY and t not in PRIMITIVE_OPS
                   and t not in BOOL_OPS and t not in FEATURE_OPS]
    if unsupported:
        blocks.append("unsupported op(s): %s" % ", ".join(sorted(set(unsupported))))

    ok, reason2 = _try_generate(work)
    if ok:
        return "B", "compiles after deterministic recovery", work
    if blocks:
        return "C", "; ".join(blocks), work
    return "D", reason2 or "no deterministic path", work


def main():
    rows = []
    for split in SPLITS:
        path = os.path.join(SRC, "%s.jsonl" % split)
        for line in open(path, encoding="utf-8"):
            if not line.strip():
                continue
            rec = json.loads(line)
            cls, reason, recovered = classify(rec)
            rows.append({
                "split": split,
                "part": rec.get("part"),
                "source_kind": rec.get("source", {}).get("kind", ""),
                "class": cls,
                "reason": reason,
                "has_code": bool(rec.get("freecad_code")
                                 and isinstance(rec["freecad_code"], str)
                                 and rec["freecad_code"].strip()
                                 and rec["freecad_code"].strip() != "unknown"),
                "op_types": sorted({o["type"] for o in rec.get("operations") or []}),
                "feature_count": len(rec.get("operations") or []),
                "has_expected_geometry": any(
                    isinstance(v, (int, float))
                    for v in (rec.get("expected_geometry") or {}).get("bounding_box", {}).values())
                or isinstance((rec.get("expected_geometry") or {}).get("volume"),
                              (int, float)),
            })

    by_split = defaultdict(Counter)
    by_class_source = defaultdict(Counter)
    for r in rows:
        by_split[r["split"]][r["class"]] += 1
        by_class_source[r["class"]][r["source_kind"]] += 1

    total = len(rows)
    counts = Counter(r["class"] for r in rows)
    executable = counts.get("A", 0)
    recoverable = counts.get("B", 0)
    current_pct = 100.0 * executable / total if total else 0.0
    max_pct = 100.0 * (executable + recoverable) / total if total else 0.0

    summary = {
        "total": total,
        "per_split": {k: dict(v) for k, v in by_split.items()},
        "class_counts": dict(counts),
        "class_by_source": {k: dict(v) for k, v in by_class_source.items()},
        "already_executable": executable,
        "missing_code_recoverable": recoverable,
        "partially_representable": counts.get("C", 0),
        "not_representable": counts.get("D", 0),
        "invalid_ambiguous": counts.get("E", 0),
        "current_executable_percent": round(current_pct, 2),
        "max_recoverable_percent": round(max_pct, 2),
        "rows": rows,
    }

    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "executable_coverage_v2.json"), "w",
              encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1)

    md = ["# Executable Coverage Inventory - expanded_v2 (Phase 10A)\n",
          "\nEvery one of the %d expanded_v2 records classified at compile "
          "level (real FreeCAD execution happens in the execution phase).\n" % total,
          "\n| Class | Meaning |\n|---|---|\n",
          "| A | already executable (compiles with current generator) |\n",
          "| B | IR exists, code missing, recoverable (params/creation-order "
          "inference) |\n",
          "| C | partially representable (some ops blocked) |\n",
          "| D | currently not representable |\n",
          "| E | invalid / ambiguous |\n",
          "\n## Totals\n\n",
          "| Metric | Value |\n|---|---|\n",
          "| total | %d |\n" % total,
          "| already executable (A) | %d |\n" % executable,
          "| missing code, recoverable (B) | %d |\n" % recoverable,
          "| partially representable (C) | %d |\n" % counts.get("C", 0),
          "| not representable (D) | %d |\n" % counts.get("D", 0),
          "| invalid / ambiguous (E) | %d |\n" % counts.get("E", 0),
          "| current executable coverage | %.2f%% |\n" % current_pct,
          "| max recoverable coverage | %.2f%% |\n" % max_pct,
          "\n## Per split\n\n| Split | A | B | C | D | E |\n|---|---|---|---|---|---|\n"]
    for split in SPLITS:
        c = by_split[split]
        md.append("| %s | %d | %d | %d | %d | %d |\n" % (
            split, c["A"], c["B"], c["C"], c["D"], c["E"]))
    md.append("\n## Class by source kind\n\n| Class | source | count |\n"
              "|---|---|---|\n")
    for cls, srcs in sorted(by_class_source.items()):
        for src, n in sorted(srcs.items()):
            md.append("| %s | %s | %d |\n" % (cls, src, n))
    md.append("\n## Top blocking reasons (C/D)\n\n")
    reasons = Counter(r["reason"] for r in rows
                      if r["class"] in ("C", "D"))
    for reason, n in reasons.most_common(12):
        md.append("- `%s`: %d\n" % (reason, n))
    with open(os.path.join(OUT, "executable_coverage_v2.md"), "w",
              encoding="utf-8") as fh:
        fh.writelines(md)

    print(json.dumps({"total": total, "class_counts": dict(counts),
                      "current_pct": round(current_pct, 2),
                      "max_pct": round(max_pct, 2)}))
    print("wrote reports/executable_coverage_v2.{json,md}")


if __name__ == "__main__":
    main()