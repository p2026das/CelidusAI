# -*- coding: utf-8 -*-
"""Dataset validator (Phase 5).

Checks every JSONL example in data/{train,validation,test}.jsonl for:

  - malformed JSON
  - missing required fields (instruction, parameters, cad_plan, cad_ir
    operations, freecad_code, expected_geometry)
  - invalid/duplicate parameters
  - duplicate examples (by instruction + parameter fingerprint)
  - invalid FreeCAD code (syntax check via ast.parse)
  - impossible dimensions (non-positive, hole > plate, inner >= outer, wall
    >= half smallest side, holes outside plate bounds)
  - contradictory instructions vs parameters (parsed numbers must match the
    stated parameters)
  - missing expected geometry

Writes machine-readable reports/dataset_report.json and a human-readable
reports/dataset_report.md, including total/valid/invalid/duplicate counts,
missing-field tallies, source distribution and the flagged examples.
"""

import ast
import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DATA_DIR = os.path.join(ROOT, "data")
REPORTS_DIR = os.path.join(ROOT, "reports")

REQUIRED = ["instruction", "parameters", "cad_plan", "operations",
            "freecad_code", "expected_geometry"]
REQUIRED_OPS = ["type", "parameters"]
REQUIRED_GEO = ["bounding_box", "volume", "feature_count"]


def load_examples(path):
    """[(line_no, record)] - malformed lines are returned as None records."""
    out = []
    with open(path, encoding="utf-8") as fh:
        for i, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                out.append((i, json.loads(line)))
            except json.JSONDecodeError:
                out.append((i, None))
    return out


def check_example(rec):
    """Return a list of issue strings for one example ([] = valid)."""
    issues = []
    for field in REQUIRED:
        if field not in rec:
            issues.append("missing field: %s" % field)
            continue
    if "parameters" in rec and not isinstance(rec["parameters"], dict):
        issues.append("parameters is not an object")
    if "operations" in rec:
        if not isinstance(rec["operations"], list) or not rec["operations"]:
            issues.append("operations missing or empty")
        else:
            prim = {}
            structural = set()
            for op in rec["operations"]:
                if not isinstance(op, dict) or "type" not in op:
                    issues.append("operation without type")
                    continue
                otype = op["type"]
                if otype in ("create_box", "create_cylinder", "create_cone",
                             "create_sphere", "create_torus"):
                    if not op.get("parameters"):
                        issues.append("primitive %s without parameters" % otype)
                    continue  # repeated primitives (e.g. 4 holes) are fine
                if otype in structural:
                    issues.append("duplicate structural op: %s" % otype)
                structural.add(otype)
    if "expected_geometry" in rec:
        eg = rec["expected_geometry"]
        for field in REQUIRED_GEO:
            if field not in eg:
                issues.append("expected_geometry missing: %s" % field)
        if isinstance(eg.get("bounding_box"), dict):
            bb = eg["bounding_box"]
            for axis in ("length_x", "length_y", "length_z"):
                v = bb.get(axis)
                if v is None or v == "unknown":
                    issues.append("bbox %s unknown" % axis)
                elif isinstance(v, (int, float)) and v <= 0:
                    issues.append("bbox %s non-positive (%s)" % (axis, v))
        vol = eg.get("volume")
        if vol is not None and vol != "unknown":
            if isinstance(vol, (int, float)) and vol <= 0:
                issues.append("volume non-positive (%s)" % vol)
    if "freecad_code" in rec and isinstance(rec["freecad_code"], str):
        try:
            ast.parse(rec["freecad_code"])
        except SyntaxError as exc:
            issues.append("freecad_code syntax error: %s" % exc)
    issues.extend(_check_dimensions(rec))
    issues.extend(_check_instruction_params(rec))
    return issues


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return None
    return None


def _check_dimensions(rec):
    issues = []
    params = rec.get("parameters") or {}
    ops = rec.get("operations") or []
    # non-positive / nonsensical parameters
    for k, v in params.items():
        nv = _num(v)
        if nv is not None and nv <= 0:
            issues.append("parameter %s non-positive (%s)" % (k, v))
    # inner radius < outer radius (pipe/washer)
    outer = _num(params.get("outer_radius"))
    inner = _num(params.get("inner_radius"))
    if outer is not None and inner is not None and inner >= outer:
        issues.append("inner_radius >= outer_radius (%s >= %s)"
                      % (inner, outer))
    # holes must fit inside the plate: hole_d < min(length, width)
    length = _num(params.get("length"))
    width = _num(params.get("width"))
    hole_d = _num(params.get("hole_diameter"))
    if hole_d is not None:
        if length is not None and hole_d >= length:
            issues.append("hole_diameter >= length (%s >= %s)"
                          % (hole_d, length))
        if width is not None and hole_d >= width:
            issues.append("hole_diameter >= width (%s >= %s)"
                          % (hole_d, width))
        if params.get("family") != "flange" and hole_d is not None \
                and hole_d < 0:
            issues.append("negative hole diameter")
    # wall thickness < half smallest side
    wall = _num(params.get("wall_thickness"))
    sides = [v for v in (_num(params.get("length")),
                         _num(params.get("width")),
                         _num(params.get("height"))) if v is not None]
    if wall is not None and sides and wall * 2 >= min(sides):
        issues.append("wall_thickness too large for box (%s)" % wall)
    # hole positions inside plate (mounting plate family: corners at edge)
    if rec.get("source", {}).get("category") == "mounting_plate":
        edge = 10
        for op in ops:
            if op.get("type") == "create_cylinder":
                pos = (op.get("placement") or {}).get("position")
                if isinstance(pos, (list, tuple)) and len(pos) >= 2:
                    cx, cy = pos[0], pos[1]
                    if not (edge <= cx <= (length or 0) - edge) \
                            or not (edge <= cy <= (width or 0) - edge):
                        issues.append("hole outside plate: (%s, %s)" % (cx, cy))
    return issues


def _check_instruction_params(rec):
    """Extract numbers from the instruction and compare with parameters:
    every parameter value should appear (approx) in the instruction. Radius
    params are also accepted via their diameter (=2x) form, and vice versa."""
    issues = []
    instruction = (rec.get("instruction") or "").lower()
    if not instruction:
        return ["empty instruction"]
    params = rec.get("parameters") or {}
    for k, v in params.items():
        nv = _num(v)
        if nv is None or k in ("hole_count", "count", "feature_count"):
            continue
        # round to 1 decimal and check presence of the number
        token = ("%.1f" % nv).rstrip("0").rstrip(".")
        alt = str(int(nv))
        # diameter form for radii (and radius form for diameters)
        doubled = ("%.1f" % (2 * nv)).rstrip("0").rstrip(".")
        halved = ("%.1f" % (nv / 2)).rstrip("0").rstrip(".")
        present = (token in instruction or alt in instruction
                   or doubled in instruction or halved in instruction)
        if not present and nv >= 1:
            issues.append("instruction contradicts parameter %s=%s"
                          % (k, v))
    return issues


def dedupe_key(rec):
    params = rec.get("parameters") or {}
    return json.dumps([rec.get("instruction"),
                       sorted((k, v) for k, v in params.items()
                              if isinstance(v, (int, float)))],
                      sort_keys=True)


def run(out_dir=DATA_DIR, reports_dir=REPORTS_DIR):
    os.makedirs(reports_dir, exist_ok=True)
    report = {
        "total_examples": 0, "valid_examples": 0, "invalid_examples": 0,
        "duplicates": 0, "missing_fields": {}, "source_distribution": {},
        "families": {}, "issues": [], "examples_by_split": {},
        "checks": ["malformed json", "missing fields", "duplicates",
                   "freecad syntax", "impossible dimensions",
                   "contradictory instructions", "expected geometry"],
    }
    seen = {}
    split_files = {
        "train": os.path.join(out_dir, "train.jsonl"),
        "validation": os.path.join(out_dir, "validation.jsonl"),
        "test": os.path.join(out_dir, "test.jsonl"),
    }
    all_issues = []
    for split, path in split_files.items():
        if not os.path.exists(path):
            report["examples_by_split"][split] = 0
            continue
        loaded = load_examples(path)
        report["examples_by_split"][split] = len(loaded)
        report["total_examples"] += len(loaded)
        for line_no, rec in loaded:
            if rec is None:
                all_issues.append({"split": split, "line": line_no,
                                   "issue": "malformed JSON"})
                report["invalid_examples"] += 1
                continue
            key = dedupe_key(rec)
            if key in seen:
                report["duplicates"] += 1
                all_issues.append({"split": split, "line": line_no,
                                   "issue": "duplicate of line %d"
                                   % seen[key]})
            seen[key] = line_no
            src = (rec.get("source") or {}).get("kind", "unknown")
            report["source_distribution"][src] = \
                report["source_distribution"].get(src, 0) + 1
            fam = (rec.get("source") or {}).get("category", "unknown")
            report["families"][fam] = report["families"].get(fam, 0) + 1
            issues = check_example(rec)
            if issues:
                report["invalid_examples"] += 1
                for msg in issues:
                    field = msg.split(":")[0]
                    report["missing_fields"][field] = \
                        report["missing_fields"].get(field, 0) + 1
                    all_issues.append({"split": split, "line": line_no,
                                       "issue": msg,
                                       "part": rec.get("part")})
            else:
                report["valid_examples"] += 1
    report["issues"] = all_issues[:200]
    report["issue_total"] = len(all_issues)
    report["missing_fields"] = dict(sorted(
        report["missing_fields"].items(), key=lambda kv: -kv[1]))

    json_path = os.path.join(reports_dir, "dataset_report.json")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    md = _render_md(report)
    md_path = os.path.join(reports_dir, "dataset_report.md")
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(md)
    return report, json_path, md_path


def _render_md(report):
    lines = ["# Dataset Validation Report", ""]
    lines.append("Generated by `scripts/validate_dataset.py`.")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append("| Metric | Value |")
    lines.append("| --- | --- |")
    lines.append("| Total examples | %d |" % report["total_examples"])
    lines.append("| Valid examples | %d |" % report["valid_examples"])
    lines.append("| Invalid examples | %d |" % report["invalid_examples"])
    lines.append("| Duplicates | %d |" % report["duplicates"])
    lines.append("| Total issues | %d |" % report["issue_total"])
    for split, n in report["examples_by_split"].items():
        lines.append("| %s split | %d |" % (split.capitalize(), n))
    lines.append("")
    lines.append("## Checks performed")
    lines.append("")
    for c in report["checks"]:
        lines.append("- %s" % c)
    lines.append("")
    lines.append("## Source distribution")
    lines.append("")
    lines.append("| Source | Examples |")
    lines.append("| --- | --- |")
    for src, n in sorted(report["source_distribution"].items(),
                         key=lambda kv: -kv[1]):
        lines.append("| %s | %d |" % (src, n))
    lines.append("")
    lines.append("## Design families")
    lines.append("")
    lines.append("| Family | Examples |")
    lines.append("| --- | --- |")
    for fam, n in sorted(report["families"].items(), key=lambda kv: -kv[1]):
        lines.append("| %s | %d |" % (fam, n))
    lines.append("")
    lines.append("## Missing / invalid fields")
    lines.append("")
    if report["missing_fields"]:
        lines.append("| Field | Count |")
        lines.append("| --- | --- |")
        for field, n in report["missing_fields"].items():
            lines.append("| %s | %d |" % (field, n))
    else:
        lines.append("_none_")
    lines.append("")
    lines.append("## First issues")
    lines.append("")
    if report["issues"]:
        lines.append("| Split | Line | Issue | Part |")
        lines.append("| --- | --- | --- | --- |")
        for it in report["issues"][:50]:
            lines.append("| %s | %d | %s | %s |" % (
                it["split"], it["line"], it["issue"], it.get("part", "")))
    else:
        lines.append("_none_")
    return "\n".join(lines) + "\n"


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", default=DATA_DIR)
    ap.add_argument("--reports", default=REPORTS_DIR)
    args = ap.parse_args(argv)
    report, jp, mp = run(out_dir=args.data, reports_dir=args.reports)
    print("dataset report: %d total, %d valid, %d invalid, %d duplicates"
          % (report["total_examples"], report["valid_examples"],
             report["invalid_examples"], report["duplicates"]))
    print("json:", jp)
    print("md:", mp)


if __name__ == "__main__":
    main()
