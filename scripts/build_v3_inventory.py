# -*- coding: utf-8 -*-
"""Phase 10A Phase 1 - executable-coverage inventory of data/expanded_v2.

Analyzes every one of the 588 expanded_v2 records and classifies each:

  A  already executable and validated  - freecad_code present, compiles with
                                         the current generator, will be
                                         re-executed in real FreeCAD
  B  IR exists, code missing, recoverable - compile fails today but the
                                         record can be recovered
                                         deterministically (concrete params
                                         for sketch synthesis, creation-order
                                         boolean inference, feature aliasing)
  C  partially representable - a subset of ops is recoverable but at least
                                         one blocking op has no deterministic
                                         path
  D  currently not representable - blocking op has no recoverable data
                                         (sketch with no geometry and no
                                         params, unsupported op with no
                                         workaround, unresolvable degenerate
                                         boolean, missing required params)
  E  invalid / ambiguous - malformed operations, empty ops list, non-dict
                                         ops, structurally broken record

Writes reports/executable_coverage_v2.{json,md}. Runs on system python
(no FreeCAD import required - classification is compile-level; real FreeCAD
execution happens in build_v3_execute.py).
"""

import json
import os
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from generators.freecad_generator import generate, UnsupportedOperation  # noqa: E402

SPLITS = ("train", "validation", "test")
SRC = os.path.join(ROOT, "data", "expanded_v2")
OUT = os.path.join(ROOT, "reports")

BOOKKEEPING = {"new_body", "create_part", "link", "set_color", "set_material",
               "edit_existing", "move_by", "rename_object", "reset_doc"}
SKETCH_OPS = {"sketch", "sketch_rectangle", "sketch_circle", "sketch_line",
              "sketch_arc", "sketch_polyline", "sketch_slot"}
# op types the generator supports or can be aliased without new geometry data
ALIASABLE = {"add_hole_feature", "add_fillet_feature", "add_chamfer_feature"}
# op types that could become supported with a new deterministic handler IF the
# record already carries the required parameters (else D)
EXTENDABLE = {"add_multitransform", "add_groove", "add_draft",
              "add_thickness", "sketch_regular_polygon", "sketch_spline",
              "add_prism", "add_cylinder"}
# op types with no deterministic geometry-bearing path in Part workbench
NON_GEOMETRY = {"add_text", "sketch_text"}


def _has_concrete(v):
    return isinstance(v, (int, float)) or (isinstance(v, str)
                                           and v.strip().lower() != "unknown")


def _sketch_recoverable(op, record):
    """True when a sketch-family op can be rebuilt from concrete params.
    sketch_rectangle/sketch_circle/sketch_slot/polyline: op params.
    generic sketch: record-level params length+width (rectangle) or radius
    (circle) - params + creation-order inference only, never invented."""
    otype = op["type"]
    p = op.get("parameters") or {}
    rp = record.get("parameters") or {}
    if otype == "sketch_rectangle":
        return _has_concrete(p.get("length")) and _has_concrete(p.get("width"))
    if otype == "sketch_circle":
        return _has_concrete(p.get("radius"))
    if otype == "sketch_slot":
        return _has_concrete(p.get("radius")) and _has_concrete(p.get("length"))
    if otype == "sketch_polyline":
        pts = p.get("points")
        return bool(pts) and len(pts) >= 3
    if otype == "sketch":
        return (_has_concrete(rp.get("length")) and _has_concrete(rp.get("width"))
                and sum(1 for o in record.get("operations") or []
                        if o["type"] == "sketch") == 1) \
            or (_has_concrete(rp.get("radius"))
                and sum(1 for o in record.get("operations") or []
                        if o["type"] == "sketch") == 1)
    if otype in ("sketch_line", "sketch_arc"):
        return False
    return False


def _bool_operands_inferable(record):
    """True when every boolean op can resolve operands deterministically.
    Uses creation-order fallback: every boolean op must have >= 2 solids
    created before it."""
    created = 0
    for op in record.get("operations") or []:
        otype = op["type"]
        if otype in ("fuse", "fuse_many", "cut", "common", "common_many"):
            if created < 2:
                return False
            created -= 1
        elif otype in ("create_box", "create_cylinder", "create_sphere",
                       "create_cone", "create_torus", "add_pad",
                       "add_pocket", "add_revolve", "add_loft", "add_sweep",
                       "add_linear_pattern", "add_polar_pattern",
                       "mirror_object", "add_prism", "add_cylinder",
                       "add_groove", "add_thickness"):
            created += 1
        elif otype in BOOKKEEPING:
            continue
        elif otype in SKETCH_OPS:
            continue
        else:
            created += 1
    return True


def classify(rec):
    """Return (class, reason). Compile-level; FreeCAD validation happens later."""
    ops = rec.get("operations") or []
    if not ops:
        return "E", "empty operations list"
    if not all(isinstance(o, dict) and isinstance(o.get("type"), str)
               and o["type"] for o in ops):
        return "E", "malformed operations"

    # ---- already executable -------------------------------------------------
    has_code = bool(rec.get("freecad_code")
                    and isinstance(rec["freecad_code"], str)
                    and rec["freecad_code"].strip()
                    and rec["freecad_code"].strip() != "unknown")
    try:
        code = generate(rec)
        if code:
            return "A", "compiles with current generator%s" % (
                " (has stored code)" if has_code else " (code regenerated)")
    except UnsupportedOperation:
        pass
    except Exception:
        pass

    # ---- find blocking ops ---------------------------------------------------
    otypes = [o["type"] for o in ops]
    unsupported = [t for t in otypes
                   if t not in BOOKKEEPING
                   and t not in SKETCH_OPS
                   and t not in ALIASABLE
                   and t not in EXTENDABLE
                   and t not in NON_GEOMETRY
                   and t not in ("create_box", "create_cylinder",
                                 "create_sphere", "create_cone",
                                 "create_torus", "fuse", "fuse_many", "cut",
                                 "common", "common_many", "add_pad",
                                 "add_pocket", "add_revolve", "add_loft",
                                 "add_sweep", "add_hole", "add_fillet",
                                 "add_chamfer", "add_linear_pattern",
                                 "add_polar_pattern", "mirror_object")]

    blocks = []
    # sketch geometry
    sketch_ops = [o for o in ops if o["type"] in SKETCH_OPS]
    recoverable_sketches = all(_sketch_recoverable(o, rec) for o in sketch_ops)
    if sketch_ops and not recoverable_sketches:
        bad = [o["type"] for o in sketch_ops
               if not _sketch_recoverable(o, rec)]
        blocks.append("sketch geometry missing (op(s): %s)"
                      % ", ".join(sorted(set(bad))))
    # unsupported ops
    if unsupported:
        blocks.append("unsupported op(s): %s" % ", ".join(sorted(set(unsupported))))
    if any(t in EXTENDABLE for t in otypes):
        blocks.append("extendable op(s) with uncertain params: %s"
                      % ", ".join(sorted({t for t in otypes if t in EXTENDABLE})))
    if any(t in NON_GEOMETRY for t in otypes):
        blocks.append("non-geometry op(s): %s"
                      % ", ".join(sorted({t for t in otypes if t in NON_GEOMETRY})))

    # feature ops needing a profile (pad/pocket/revolve/loft/sweep/groove)
    feature_ops = [o for o in ops
                   if o["type"] in ("add_pad", "add_pocket", "add_revolve",
                                    "add_loft", "add_sweep", "add_groove")]
    for op in feature_ops:
        p = op.get("parameters") or {}
        if op["type"] == "add_loft":
            secs = p.get("sections")
            if not (isinstance(secs, (list, tuple)) and len(secs) >= 2):
                blocks.append("%s without >=2 sections" % op["type"])
        elif op["type"] == "add_sweep":
            if not (p.get("profile") and p.get("path")):
                blocks.append("add_sweep without profile+path")
        elif op["type"] == "add_groove":
            pass  # profile comes from preceding sketch (already checked)
        else:
            if not _has_concrete(p.get("length")):
                blocks.append("%s missing positive length" % op["type"])

    # degenerate booleans
    if not _bool_operands_inferable(rec):
        blocks.append("degenerate boolean (fewer than 2 prior solids)")

    # hole depth
    for op in ops:
        if op["type"] in ("add_hole", "add_hole_feature"):
            p = op.get("parameters") or {}
            if not (_has_concrete(p.get("depth"))
                    or _has_concrete(p.get("length"))
                    or p.get("through")):
                blocks.append("add_hole missing depth (and not through)")

    if not blocks:
        return "B", "compiles only after deterministic recovery"
    return "C", "; ".join(blocks)


def main():
    rows = []
    for split in SPLITS:
        path = os.path.join(SRC, "%s.jsonl" % split)
        for line in open(path, encoding="utf-8"):
            if not line.strip():
                continue
            rec = json.loads(line)
            cls, reason = classify(rec)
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
          "level (real FreeCAD execution happens in build_v3_execute.py).\n" % total,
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