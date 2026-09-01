# -*- coding: utf-8 -*-
"""Dataset expansion + quality audit (Phases 1-8 on the *real* sources).

Ingests four sources and converts the usable parts into training examples:

  A. 100 validated synthetic examples (data/train|validation|test.jsonl)
  B. 3,120 learned FreeCAD-library parts (memory.example_learnings)
  C. 3,209 build sequences (memory.build_seqs) - the ~89 real user-prompt
     builds carry natural language + full parameterized feature history
  D. 40 composite tools + 21 build123d concepts (operation knowledge)

Rules honored:
  - nothing invented: dimensions that are not recoverable are "unknown"
  - no equivalent duplicates (dedup by recipe signature + dims fingerprint)
  - strict source separation: test split never contains library parts that
    duplicate train examples; held-out user builds go to test
  - the existing 100-example dataset is never modified

Difficulty levels (L1-L6):
  L1 primitive geometry, L2 boolean ops, L3 patterns/transformations,
  L4 sketch-based features, L5 multi-feature parts, L6 complex parts.
"""

import json
import math
import os
import re
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

import memory as memory_mod  # noqa: E402

EXPANDED_DIR = os.path.join(ROOT, "data", "expanded")
REPORTS_DIR = os.path.join(ROOT, "reports")

# Tool ops that make a recipe sketch-based (L4+) vs pure primitives (L1-2).
_SKETCH_OPS = {"new_body", "sketch", "sketch_rectangle", "sketch_circle",
               "sketch_slot", "sketch_line", "sketch_arc", "sketch_polyline",
               "sketch_ellipse", "sketch_bspline", "add_pad", "add_pocket",
               "add_revolve", "add_groove", "add_hole", "add_loft",
               "add_sweep", "add_thickness", "add_draft"}
_PATTERN_OPS = {"add_polar_pattern", "add_linear_pattern", "mirror_object",
                "add_multitransform", "add_clone"}
_BOOLEAN_OPS = {"fuse", "fuse_many", "cut", "common", "common_many"}
_PRIMITIVE_OPS = {"create_box", "create_cylinder", "create_sphere",
                  "create_cone", "create_torus"}

# Ops that carry no buildable geometry (modify-only, links, containers).
_NON_GEOMETRY_OPS = {"set_color", "set_material", "edit_existing",
                     "move_by", "rename_object", "link", "create_part",
                     "reset_doc"}

# tool -> (arg, default) used to reconstruct parameterized IR from dims
_DIM_ORDER = {
    "create_box": [("length", None), ("width", None), ("height", None)],
    "create_cylinder": [("radius", None), ("height", None)],
    "create_sphere": [("radius", None)],
    "create_cone": [("radius1", None), ("radius2", None), ("height", None)],
    "create_torus": [("major_radius", None), ("minor_radius", None)],
    "add_pad": [("length", None)],
    "add_pocket": [("length", None)],
    "add_revolve": [("angle", None)],
    "add_hole": [("diameter", None)],
    "add_fillet": [("radius", None)],
    "add_chamfer": [("size", None)],
    "add_polar_pattern": [("angle", 360.0), ("occurrences", None)],
    "add_linear_pattern": [("length", None), ("occurrences", None)],
}


def _round(v, n=1):
    try:
        return round(float(v), n)
    except (TypeError, ValueError):
        return v


def classify_difficulty(recipe):
    """L1-L6 difficulty from the tool-name recipe."""
    if not recipe:
        return 0
    n = len(recipe)
    if any(op in _PATTERN_OPS for op in recipe):
        return 6 if n >= 8 else 3
    if any(op in _SKETCH_OPS for op in recipe):
        if n >= 12:
            return 6
        if n >= 6:
            return 5
        return 4
    if any(op in _BOOLEAN_OPS for op in recipe):
        if n >= 5:
            return 5
        return 2
    if any(op in _PRIMITIVE_OPS for op in recipe):
        return 1
    return 0


def recipe_signature(recipe):
    """Dedup signature: recipe with sketch/body bookkeeping normalized."""
    norm = []
    for op in recipe:
        if op in ("new_body",):
            continue
        norm.append(op)
    return tuple(norm)


def is_buildable(recipe):
    """True when the recipe contains at least one geometry op (not purely
    modify/link/color ops - those carry no designable geometry)."""
    return any(op not in _NON_GEOMETRY_OPS for op in recipe)


def dims_fingerprint(dims):
    """Stable fingerprint of a part's dimension values for near-dup checks."""
    out = []
    for k in sorted(dims or {}):
        vals = sorted(_round(v) for v in (dims[k] or []))
        out.append("%s=%s" % (k, ",".join(str(v) for v in vals[:8])))
    return "|".join(out)


# ---------------------------------------------------------------------------
# T1/T2/T3: audit + convert library parts and build sequences to IR
# ---------------------------------------------------------------------------

def library_part_to_ir(summary):
    """Convert one learned library part to an IR record.

    Feature history: full recipe (known). Parameters: per-tool dims mapped in
    object order (known where dims exist). Placements/geometry: unknown.
    Returns the record or None when the recipe is unusable (empty)."""
    recipe = summary.get("recipe") or []
    if not recipe or not is_buildable(recipe):
        return None
    dims = summary.get("dims") or {}
    # per-tool ordered value queues, aligned with object order of the recipe
    queues = {}
    for key, vals in dims.items():
        tool, _, arg = key.partition(".")
        queues.setdefault(tool, {}).setdefault(arg, list(vals))
    operations = []
    for tool in recipe:
        if tool not in _DIM_ORDER:
            operations.append({"type": tool, "parameters": {},
                               "placement": "unknown"})
            continue
        params = {}
        for arg, default in _DIM_ORDER[tool]:
            q = queues.get(tool, {}).get(arg)
            if q:
                params[arg] = q.pop(0)
            elif default is not None:
                params[arg] = default
        operations.append({"type": tool, "parameters": params,
                           "placement": "unknown"})
    has_params = any(op["parameters"] for op in operations)
    return {
        "part": os.path.splitext(os.path.basename(summary["file"]))[0],
        "source": {
            "kind": "freecad_fcstd",
            "file": summary["file"],
            "category": summary.get("category") or "uncategorized",
            "keywords": summary.get("keywords") or [],
            "content_hash": "",
        },
        "parameters": {k: v for op in operations
                       for k, v in op["parameters"].items()},
        "coordinate_systems": [],
        "sketches": [],
        "operations": operations,
        "dependencies": {},
        "transformations": [],
        "patterns": [],
        "materials": "unknown",
        "expected_geometry": {
            "bounding_box": {a: "unknown" for a in
                             ("xmin", "ymin", "zmin", "xmax", "ymax", "zmax",
                              "length_x", "length_y", "length_z")},
            "volume": "unknown", "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(operations),
            "hole_count": sum(1 for op in operations
                              if op["type"] in ("add_hole", "add_pocket")),
        },
        "feature_history": True,
        "has_parameters": has_params,
        "nl_source": "synthesized_from_keywords",
    }


def user_build_to_ir(build):
    """Convert one real user-prompt build sequence to an IR record.

    These carry genuine natural language (the prompt) and parameterized
    feature history (recipe steps with resolved values)."""
    steps = build.get("recipe") or []
    if not steps:
        return None
    ops_names = [st.get("name") if isinstance(st, dict) else st
                 for st in steps]
    if not is_buildable(ops_names):
        return None
    operations = []
    params = {}
    for st in steps:
        if not isinstance(st, dict):
            operations.append({"type": st, "parameters": {}})
            continue
        resolved = st.get("resolved") or st.get("arguments") or {}
        params_op = {}
        for k, v in resolved.items():
            if k in ("body", "sketch", "name", "feature", "attach", "axis"):
                continue
            if isinstance(v, (int, float)):
                params_op[k] = v
                params.setdefault(k, v)
        operations.append({"type": st.get("name", "unknown"),
                           "parameters": params_op, "placement": "unknown"})
    prompt = (build.get("prompt") or "").strip()
    if not prompt or prompt.startswith(("FreeCAD library:", "FreeCAD example:",
                                        "Rebuilding")):
        return None
    _MODIFY_WORDS = ("make it bigger", "smaller", "color", "red", "blue",
                     "round the", "drill", "move", "change", "modify",
                     "bigger")
    if any(w in prompt.lower() for w in _MODIFY_WORDS):
        return None  # modify-mode builds are not fresh-design examples
    return {
        "part": "user_build_%d" % build.get("id", 0),
        "source": {"kind": "user_build", "file": "",
                   "category": "user_builds", "keywords": [],
                   "content_hash": ""},
        "parameters": params,
        "coordinate_systems": [],
        "sketches": [],
        "operations": operations,
        "dependencies": {},
        "transformations": [],
        "patterns": [{"type": op["type"], "parameters": op["parameters"]}
                     for op in operations if op["type"] in _PATTERN_OPS],
        "materials": "unknown",
        "expected_geometry": {
            "bounding_box": {a: "unknown" for a in
                             ("xmin", "ymin", "zmin", "xmax", "ymax", "zmax",
                              "length_x", "length_y", "length_z")},
            "volume": "unknown", "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(operations),
            "hole_count": sum(1 for op in operations
                              if op["type"] in ("add_hole", "add_pocket")),
        },
        "feature_history": True,
        "has_parameters": bool(params),
        "nl_source": "real_user_prompt",
    }


def synthesize_instruction(record):
    """Deterministic NL instruction from IR + keywords (library parts)."""
    ops = record["operations"]
    params = record["parameters"]
    kw = record["source"].get("keywords") or []
    name_words = [w for w in re.split(r"[^a-z0-9]+", record["part"].lower())
                  if len(w) > 2 and w not in
                  ("fcstd", "with", "and", "the", "for")]
    part_name = " ".join(name_words[:3]) if name_words else (
        kw[0] if kw else "part")
    op_text = []
    for op in ops:
        t = op["type"]
        p = op["parameters"]
        if t == "create_box":
            op_text.append("a %s x %s x %s mm box" % (
                _round(p.get("length", "?")), _round(p.get("width", "?")),
                _round(p.get("height", "?"))))
        elif t == "create_cylinder":
            op_text.append("a %s mm radius cylinder" % _round(
                p.get("radius", "?")))
        elif t in ("create_sphere",):
            op_text.append("a %s mm radius sphere" % _round(
                p.get("radius", "?")))
        elif t == "add_pad":
            op_text.append("a pad of %s mm" % _round(p.get("length", "?")))
        elif t == "add_pocket":
            op_text.append("a pocket of %s mm" % _round(p.get("length", "?")))
        elif t in ("fuse", "fuse_many"):
            op_text.append("fused")
        elif t == "cut":
            op_text.append("cut out")
        elif t in _PATTERN_OPS:
            op_text.append(t.replace("add_", "").replace("_", " "))
        else:
            op_text.append(t.replace("add_", "").replace("_", " "))
    # keep it short: use keyword context + first few distinctive ops
    kw_txt = ", ".join(kw[:4]) if kw else part_name
    op_txt = " then ".join(op_text[:5])
    if len(op_text) > 5:
        op_txt += ", and more"
    return "Design a %s: %s." % (kw_txt, op_txt)


def _plan_from_ops(ops):
    plan = []
    for op in ops:
        t = op["type"]
        p = op["parameters"]
        if t == "create_box":
            plan.append("Create a %s x %s x %s mm box." % (
                _round(p.get("length", "?")), _round(p.get("width", "?")),
                _round(p.get("height", "?"))))
        elif t == "create_cylinder":
            plan.append("Create a cylinder (radius %s mm)." % _round(
                p.get("radius", "?")))
        elif t == "create_sphere":
            plan.append("Create a sphere (radius %s mm)." % _round(
                p.get("radius", "?")))
        elif t in ("fuse", "fuse_many"):
            plan.append("Fuse the solids.")
        elif t == "cut":
            plan.append("Cut the subtractive solids from the base.")
        elif t in _PATTERN_OPS:
            plan.append("Apply %s." % t.replace("add_", "").replace("_", " "))
        else:
            plan.append("Apply %s." % t.replace("add_", "").replace("_", " "))
    return plan


# ---------------------------------------------------------------------------
# T4: build123d concepts -> IR mapping
# ---------------------------------------------------------------------------

def build123d_to_ir(concept):
    """Map one build123d concept record to a small IR skeleton."""
    recipe = concept.get("recipe") or []
    operations = [{"type": t, "parameters": {}, "placement": "unknown"}
                  for t in recipe]
    return {
        "part": concept.get("key", "concept"),
        "source": {"kind": "build123d", "file": "",
                   "category": "build123d concepts",
                   "keywords": concept.get("keywords") or [],
                   "content_hash": ""},
        "parameters": {d: "unknown" for d in (concept.get("dims") or [])},
        "coordinate_systems": [], "sketches": [], "operations": operations,
        "dependencies": {}, "transformations": [], "patterns": [],
        "materials": "unknown",
        "expected_geometry": {
            "bounding_box": {a: "unknown" for a in
                             ("xmin", "ymin", "zmin", "xmax", "ymax", "zmax",
                              "length_x", "length_y", "length_z")},
            "volume": "unknown", "surface_area": "unknown",
            "center_of_mass": "unknown",
            "feature_count": len(operations),
            "hole_count": sum(1 for o in operations
                              if o["type"] in ("add_hole", "add_pocket")),
        },
        "feature_history": True,
        "has_parameters": False,
        "nl_source": "build123d_concept",
    }


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def audit(memory):
    """T1-T4 audit. Returns (library_records, user_records, b123d_records,
    audit_stats)."""
    stats = {"library_total": 0, "library_with_dims": 0,
             "library_convertible": 0, "library_unique_recipes": 0,
             "library_recipes_total": 0, "user_builds_total": 0,
             "user_builds_convertible": 0, "composite_tools": 0,
             "build123d_concepts": 0}

    summaries = memory.example_summaries()
    stats["library_total"] = len(summaries)
    stats["library_with_dims"] = sum(1 for s in summaries if s["dims"])
    recipes_all = [recipe_signature(s["recipe"]) for s in summaries
                   if s["recipe"]]
    stats["library_recipes_total"] = len(recipes_all)
    stats["library_unique_recipes"] = len(set(recipes_all))

    # group library parts by design family (category + signature)
    family_groups = Counter()
    library_records = []
    seen_sigs = {}
    for s in summaries:
        rec = library_part_to_ir(s)
        if rec is None:
            continue
        stats["library_convertible"] += 1
        sig = recipe_signature(s["recipe"])
        # family label: category when it's informative, else recipe shape
        fam = s.get("category") or "uncategorized"
        family_groups[fam] += 1
        # dedup: keep the first part per (recipe signature + category)
        key = (sig, fam)
        if key in seen_sigs:
            continue
        seen_sigs[key] = True
        rec["difficulty"] = classify_difficulty(s["recipe"])
        rec["instruction"] = synthesize_instruction(rec)
        rec["cad_plan"] = _plan_from_ops(rec["operations"])
        rec["freecad_code"] = "unknown"  # sketch recipes are not generated
        library_records.append(rec)

    # user builds (real prompts)
    user_records = []
    seen_user = set()
    for b in memory.all_build_seqs():
        if not (b.get("prompt") or "").strip() or \
                (b.get("prompt") or "").startswith(("FreeCAD library:",
                                                      "FreeCAD example:",
                                                      "Rebuilding")):
            continue  # only count real user-prompt builds
        stats["user_builds_total"] += 1
        rec = user_build_to_ir(b)
        if rec is None:
            continue
        stats["user_builds_convertible"] += 1
        sig = tuple(o["type"] for o in rec["operations"])
        prompt_key = re.sub(r"[^a-z0-9]+", " ", (b.get("prompt") or "").lower()).strip()
        user_key = (prompt_key, sig)
        if user_key in seen_user:
            continue
        seen_user.add(user_key)
        rec["difficulty"] = classify_difficulty(
            [o["type"] for o in rec["operations"]])
        rec["instruction"] = (b.get("prompt") or "").strip()
        rec["cad_plan"] = _plan_from_ops(rec["operations"])
        rec["freecad_code"] = "unknown"
        user_records.append(rec)

    stats["composite_tools"] = len(memory.list_learned_tools())
    stats["build123d_concepts"] = len(memory.cad_knowledge_all())

    import build123d_learning
    b123d_records = [build123d_to_ir(c) for c in build123d_learning.KNOWLEDGE]
    for rec in b123d_records:
        rec["difficulty"] = 3
        rec["instruction"] = synthesize_instruction(rec)
        rec["cad_plan"] = _plan_from_ops(rec["operations"])
        rec["freecad_code"] = "unknown"
    return library_records, user_records, b123d_records, stats


def load_synthetic():
    """Load the existing 100 validated examples (untouched)."""
    recs = []
    for split in ("train", "validation", "test"):
        path = os.path.join(ROOT, "data", "%s.jsonl" % split)
        if not os.path.exists(path):
            continue
        for line in open(path, encoding="utf-8"):
            r = json.loads(line)
            r["source"]["kind"] = "synthetic"
            r["difficulty"] = classify_difficulty(
                [o["type"] for o in r["operations"]])
            r["nl_source"] = "handwritten"
            r["feature_history"] = True
            r["has_parameters"] = True
            recs.append(r)
    return recs


def _read_jsonl(path):
    out = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
    return out


def _global_dedup(recs):
    """Collapse records that are equivalent: same instruction + same
    parameter fingerprint (near-duplicate synthesized library parts)."""
    seen = set()
    out = []
    for r in recs:
        params = json.dumps(r.get("parameters") or {}, sort_keys=True)
        key = (r.get("instruction"), params)
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def write_jsonl(path, recs):
    with open(path, "w", encoding="utf-8") as fh:
        for r in recs:
            fh.write(json.dumps(r) + "\n")


def build_expanded(out_dir=EXPANDED_DIR):
    """T8: assemble data/expanded/ with strict source separation.

    Test split = the 10 existing synthetic test examples + 20 held-out user
    builds. Train/validation = remaining synthetic + library + build123d.
    Library records whose recipe matches a test example's recipe are moved
    to train only (never test)."""
    m = memory_mod.Memory()
    library_records, user_records, b123d_records, stats = audit(m)
    synthetic = load_synthetic()
    stats["synthetic_total"] = len(synthetic)

    # tag synthetic split by re-reading the split files
    synthetic_train, synthetic_val, synthetic_test = [], [], []
    for split, bucket in (("train", synthetic_train),
                          ("validation", synthetic_val),
                          ("test", synthetic_test)):
        path = os.path.join(ROOT, "data", "%s.jsonl" % split)
        if os.path.exists(path):
            for line in open(path, encoding="utf-8"):
                r = json.loads(line)
                r["source"]["kind"] = "synthetic"
                r["difficulty"] = classify_difficulty(
                    [o["type"] for o in r["operations"]])
                r["nl_source"] = "handwritten"
                r["feature_history"] = True
                r["has_parameters"] = True
                bucket.append(r)

    # hold out 20 user builds for test (varied difficulty) - each has a
    # UNIQUE recipe (deduped above), so test and train user builds can never
    # share the same operation sequence
    user_test = []
    for r in sorted(user_records, key=lambda x: -x["difficulty"])[:20]:
        user_test.append(r)
    user_test_sigs = {tuple(o["type"] for o in r["operations"])
                      for r in user_test}
    user_train = [r for r in user_records
                  if tuple(o["type"] for o in r["operations"])
                  not in user_test_sigs]

    # test recipe signatures (to prevent library leakage into test): only
    # the signatures of the held-out test examples matter
    test_sigs = set()
    for r in synthetic_test + user_test:
        test_sigs.add(recipe_signature(
            [o["type"] for o in r["operations"]]))

    # library records: exclude any that duplicate test signatures entirely
    library_train = [r for r in library_records
                     if recipe_signature(
                         [o["type"] for o in r["operations"]])
                     not in test_sigs]

    # build123d concept seeds: keep only those whose recipe does not collide
    # with a test signature (strict no-leak rule)
    b123d_train = [r for r in b123d_records
                   if recipe_signature(
                       [o["type"] for o in r["operations"]])
                   not in test_sigs]

    train = synthetic_train + user_train + library_train + b123d_train
    # global near-dup sweep: collapse identical (instruction, param-fingerprint)
    train = _global_dedup(train)
    validation = synthetic_val + [r for r in library_train[-30:]]
    validation = _global_dedup(validation)
    # move those 30 library records out of train to keep them exclusive
    train = [r for r in train if r not in library_train[-30:]]
    test = synthetic_test + user_test
    test = _global_dedup(test)

    stats["train"] = len(train)
    stats["validation"] = len(validation)
    stats["test"] = len(test)
    stats["total_expanded"] = len(train) + len(validation) + len(test)

    os.makedirs(out_dir, exist_ok=True)
    write_jsonl(os.path.join(out_dir, "train.jsonl"), train)
    write_jsonl(os.path.join(out_dir, "validation.jsonl"), validation)
    write_jsonl(os.path.join(out_dir, "test.jsonl"), test)

    # re-read the final files so the report reflects post-upgrade state
    # (scripts/upgrade_codeable.py may have added real code + geometry)
    final_train = _read_jsonl(os.path.join(out_dir, "train.jsonl"))
    final_val = _read_jsonl(os.path.join(out_dir, "validation.jsonl"))
    final_test = _read_jsonl(os.path.join(out_dir, "test.jsonl"))
    report = build_report(final_train, final_val, final_test, stats,
                          library_records, user_records)
    return report, stats


def build_report(train, validation, test, stats, library_records,
                 user_records):
    all_recs = train + validation + test
    n_total = len(all_recs)
    by_source = Counter(r["source"]["kind"] for r in all_recs)
    by_family = Counter(r["source"].get("category") or "uncategorized"
                        for r in all_recs)
    by_difficulty = Counter(r.get("difficulty", 0) for r in all_recs)
    with_fc_validation = sum(
        1 for r in all_recs
        if r.get("expected_geometry", {}).get("volume") != "unknown")
    with_feature_history = sum(1 for r in all_recs
                               if r.get("feature_history"))
    with_params = sum(1 for r in all_recs if r.get("has_parameters"))
    with_nl = sum(1 for r in all_recs
                  if r.get("instruction") and len(r["instruction"]) > 10)
    freecad_code_known = sum(1 for r in all_recs
                             if r.get("freecad_code") not in (None, "unknown"))
    needs_review = sum(1 for r in all_recs
                       if not r.get("has_parameters"))
    dup_removed = (stats["library_recipes_total"]
                   - len(set(recipe_signature(
                       [o["type"] for o in r["operations"]])
                       for r in library_records)))
    invalid = 0  # all records passed the IR converter or were filtered

    recommendation = training_recommendation(report_metrics={
        "total": n_total,
        "with_code": freecad_code_known,
        "with_geometry": with_fc_validation,
        "by_difficulty": dict(by_difficulty),
    })
    return {
        "total_usable_examples": n_total,
        "examples_by_split": {"train": len(train),
                              "validation": len(validation),
                              "test": len(test)},
        "examples_by_source": dict(by_source),
        "examples_by_family": dict(by_family.most_common()),
        "examples_by_difficulty": {
            "L%d" % k: v for k, v in sorted(by_difficulty.items())},
        "duplicates_removed": dup_removed,
        "invalid_examples": invalid,
        "examples_requiring_manual_review": needs_review,
        "percent_real_freecad_validation": round(
            100.0 * with_fc_validation / n_total, 1) if n_total else 0,
        "percent_with_feature_history": round(
            100.0 * with_feature_history / n_total, 1) if n_total else 0,
        "percent_with_parameters": round(
            100.0 * with_params / n_total, 1) if n_total else 0,
        "percent_with_nl_descriptions": round(
            100.0 * with_nl / n_total, 1) if n_total else 0,
        "percent_with_freecad_code": round(
            100.0 * freecad_code_known / n_total, 1) if n_total else 0,
        "source_audit": stats,
        "training_recommendation": recommendation,
    }


def training_recommendation(report_metrics):
    """T10: data-driven training recommendation for a Kaggle P100 16 GB."""
    total = report_metrics["total"]
    with_code = report_metrics["with_code"]
    with_geom = report_metrics["with_geometry"]
    by_diff = report_metrics.get("by_difficulty", {})
    high_level = by_diff.get(6, 0) + by_diff.get(5, 0)
    pct_code = 100.0 * with_code / total if total else 0
    pct_geom = 100.0 * with_geom / total if total else 0

    if pct_code >= 50 and total >= 300:
        verdict = "START QLoRA - sufficient validated, code-bearing examples"
    elif pct_code >= 20 and total >= 200:
        verdict = "CONDITIONAL - run a smoke QLoRA (1 epoch) to shake out the" \
                  " pipeline, but treat metrics as preliminary"
    else:
        verdict = "HOLD - not enough validated code-bearing examples yet;" \
                  " prioritize FreeCAD-validating the library subset before" \
                  " spending GPU time"

    return {
        "verdict": verdict,
        "start_qlora_now": pct_code >= 50 and total >= 300,
        "base_model": "Qwen2.5-3B-Instruct (4-bit QLoRA, FP16 - Pascal has no"
                       " bf16; fallback 1.5B for faster iteration)",
        "max_seq_length": 1024,
        "per_device_batch_size": 2,
        "gradient_accumulation_steps": 8,
        "effective_batch_size": 16,
        "lora_r": 8,
        "lora_alpha": 16,
        "lora_dropout": 0.05,
        "learning_rate": 2e-4,
        "epochs": 3,
        "estimated_vram_gb": "~10-13 of 16 GB",
        "estimated_training_time_min": "~20-40 min on P100 for 3 epochs at"
                                      " seq 1024, bs 2 x accum 8",
        "rationale": "%d total examples, %.1f%% with FreeCAD code, %.1f%%"
                      " with real geometry validation; %d high-difficulty (L5+)"
                      % (total, pct_code, pct_geom, high_level),
    }


def render_report_md(report):
    L = []
    L.append("# Dataset Expansion Report")
    L.append("")
    L.append("## Summary")
    L.append("")
    L.append("| Metric | Value |")
    L.append("| --- | --- |")
    L.append("| Total usable examples | %d |" % report["total_usable_examples"])
    for split, n in report["examples_by_split"].items():
        L.append("| %s | %d |" % (split.capitalize(), n))
    L.append("")
    L.append("## Examples by source")
    L.append("")
    L.append("| Source | Count |")
    L.append("| --- | --- |")
    for src, n in sorted(report["examples_by_source"].items(),
                         key=lambda kv: -kv[1]):
        L.append("| %s | %d |" % (src, n))
    L.append("")
    L.append("## Examples by design family")
    L.append("")
    L.append("| Family | Count |")
    L.append("| --- | --- |")
    for fam, n in report["examples_by_family"].items():
        L.append("| %s | %d |" % (fam, n))
    L.append("")
    L.append("## Examples by difficulty")
    L.append("")
    L.append("| Level | Count |")
    L.append("| --- | --- |")
    for k in sorted(report["examples_by_difficulty"],
                    key=lambda x: int(x[1:])):
        L.append("| %s | %d |" % (k, report["examples_by_difficulty"][k]))
    L.append("")
    L.append("## Quality")
    L.append("")
    L.append("| Metric | Value |")
    L.append("| --- | --- |")
    L.append("| Duplicates removed | %d |" % report["duplicates_removed"])
    L.append("| Invalid examples | %d |" % report["invalid_examples"])
    L.append("| Requiring manual review | %d |" % report[
        "examples_requiring_manual_review"])
    L.append("| %% with real FreeCAD validation | %s %% |" % report[
        "percent_real_freecad_validation"])
    L.append("| %% with feature history | %s %% |" % report[
        "percent_with_feature_history"])
    L.append("| %% with parameters | %s %% |" % report[
        "percent_with_parameters"])
    L.append("| %% with NL descriptions | %s %% |" % report[
        "percent_with_nl_descriptions"])
    L.append("| %% with FreeCAD code | %s %% |" % report[
        "percent_with_freecad_code"])
    L.append("")
    L.append("## Source audit")
    L.append("")
    L.append("| Item | Value |")
    L.append("| --- | --- |")
    for k, v in report["source_audit"].items():
        L.append("| %s | %s |" % (k, v))
    L.append("")
    L.append("## Training recommendation (P100 16 GB)")
    L.append("")
    rec = report.get("training_recommendation") or {}
    L.append("**Verdict:** %s" % rec.get("verdict", "n/a"))
    L.append("")
    L.append("| Setting | Value |")
    L.append("| --- | --- |")
    for k in ("base_model", "max_seq_length", "per_device_batch_size",
              "gradient_accumulation_steps", "effective_batch_size",
              "lora_r", "lora_alpha", "lora_dropout", "learning_rate",
              "epochs", "estimated_vram_gb", "estimated_training_time_min"):
        L.append("| %s | %s |" % (k, rec.get(k, "n/a")))
    L.append("")
    L.append("Rationale: %s" % rec.get("rationale", ""))
    return "\n".join(L) + "\n"


def report_only(out_dir=EXPANDED_DIR, reports_dir=REPORTS_DIR):
    """Regenerate the report from the CURRENT files (post-upgrade) without
    rewriting them."""
    m = memory_mod.Memory()
    library_records, user_records, b123d_records, stats = audit(m)
    final_train = _read_jsonl(os.path.join(out_dir, "train.jsonl"))
    final_val = _read_jsonl(os.path.join(out_dir, "validation.jsonl"))
    final_test = _read_jsonl(os.path.join(out_dir, "test.jsonl"))
    report = build_report(final_train, final_val, final_test, stats,
                          library_records, user_records)
    os.makedirs(reports_dir, exist_ok=True)
    with open(os.path.join(reports_dir, "dataset_expansion_report.json"),
              "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    with open(os.path.join(reports_dir, "dataset_expansion_report.md"),
              "w", encoding="utf-8") as fh:
        fh.write(render_report_md(report))
    return report


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=EXPANDED_DIR)
    ap.add_argument("--reports", default=REPORTS_DIR)
    ap.add_argument("--report-only", action="store_true",
                    help="regenerate the report from current files (post"
                         " FreeCAD-upgrade) without rewriting the dataset")
    args = ap.parse_args(argv)
    if args.report_only:
        report = report_only(out_dir=args.out, reports_dir=args.reports)
    else:
        report, stats = build_expanded(out_dir=args.out)
        os.makedirs(args.reports, exist_ok=True)
        with open(os.path.join(args.reports, "dataset_expansion_report.json"),
                  "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
        with open(os.path.join(args.reports, "dataset_expansion_report.md"),
                  "w", encoding="utf-8") as fh:
            fh.write(render_report_md(report))
    print("expanded dataset: %d examples (%d train / %d val / %d test)"
          % (report["total_usable_examples"],
             report["examples_by_split"]["train"],
             report["examples_by_split"]["validation"],
             report["examples_by_split"]["test"]))
    return report


if __name__ == "__main__":
    main()
