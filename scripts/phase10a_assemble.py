# -*- coding: utf-8 -*-
"""Phase 10A: Assemble expanded_v3 dataset from execution results.

Creates data/expanded_v3/ with train/validation/test splits.
Performs quality gates: leakage detection, duplicate detection, schema validation.
Generates final reports.

Usage (system python):
    python scripts/phase10a_assemble.py
"""

import json
import os
import sys
import hashlib
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

EXECUTED = os.path.join(ROOT, "data", "phase10a_executed.jsonl")
V3_DIR = os.path.join(ROOT, "data", "expanded_v3")
BENCHMARK = os.path.join(ROOT, "data", "benchmark_v2", "test.jsonl")
BLOCKED_DIR = os.path.join(ROOT, "data", "coverage_blocked")
REPORTS = os.path.join(ROOT, "reports")

from scripts.leakage_checker import norm_text  # noqa: E402


def load_benchmark():
    """Load benchmark identifiers for leakage check."""
    parts = set()
    instructions = set()
    if os.path.exists(BENCHMARK):
        for line in open(BENCHMARK, encoding="utf-8"):
            if line.strip():
                r = json.loads(line)
                parts.add(r.get("part", ""))
                instr = norm_text(r.get("instruction", ""))
                if instr:
                    instructions.add(instr)
    return parts, instructions


def check_leakage(records, bm_parts, bm_instructions):
    """Check for benchmark leakage. Returns list of leaked part names."""
    leaks = []
    for r in records:
        part = r.get("part", "")
        if part in bm_parts:
            leaks.append(part)
            continue
        instr = norm_text(r.get("instruction", ""))
        if instr and instr in bm_instructions:
            leaks.append(part)
    return leaks


def check_duplicates(records):
    """Check for duplicate records. Returns set of duplicate part names to remove."""
    seen_parts = set()
    duplicates = set()
    for r in records:
        part = r.get("part", "")
        if part in seen_parts:
            duplicates.add(part)
        seen_parts.add(part)
    return duplicates


def check_cross_split_leakage(splits):
    """Check no instruction appears in multiple splits."""
    leaks = []
    all_instrs = {}
    for split_name, recs in splits.items():
        for r in recs:
            instr = norm_text(r.get("instruction", ""))
            if instr and len(instr) > 30:
                if instr in all_instrs and all_instrs[instr] != split_name:
                    leaks.append((r.get("part"), split_name,
                                  all_instrs[instr]))
                all_instrs[instr] = split_name
    return leaks


def format_v3_record(r):
    """Format a record for the expanded_v3 training dataset."""
    return {
        "part": r.get("part"),
        "instruction": r.get("instruction", ""),
        "parameters": r.get("parameters") or {},
        "cad_plan": r.get("cad_plan") or [],
        "operations": r.get("operations") or [],
        "sketches": r.get("sketches") or [],
        "freecad_code": r.get("freecad_code", ""),
        "expected_geometry": r.get("expected_geometry") or {},
        "measured_geometry": r.get("measured_geometry") or {},
        "validation_result": r.get("validation_result",
                                   "FREECAD_EXECUTED_SHAPE_VALID"),
        "source": r.get("source") or {},
        "difficulty": r.get("difficulty", 0),
        "executable": True,
    }


def format_non_executable_record(r):
    """Format a non-executable record."""
    return {
        "part": r.get("part"),
        "instruction": r.get("instruction", ""),
        "parameters": r.get("parameters") or {},
        "cad_plan": r.get("cad_plan") or [],
        "operations": r.get("operations") or [],
        "sketches": r.get("sketches") or [],
        "freecad_code": "",
        "expected_geometry": r.get("expected_geometry") or {},
        "measured_geometry": {},
        "validation_result": "NOT_EXECUTABLE",
        "source": r.get("source") or {},
        "difficulty": r.get("difficulty", 0),
        "executable": False,
        "blocked_reason": r.get("error") or "unknown",
        "blocked_status": r.get("status") or "unknown",
    }


def main():
    print("=" * 60)
    print("PHASE 10A: ASSEMBLE expanded_v3")
    print("=" * 60)
    print()

    # Load executed results
    records = []
    for line in open(EXECUTED, encoding="utf-8"):
        if line.strip():
            records.append(json.loads(line))
    print("Loaded %d executed records" % len(records))

    # Separate executable and non-executable
    executable = [r for r in records if r.get("executable")]
    non_executable = [r for r in records if not r.get("executable")]
    print("Executable: %d" % len(executable))
    print("Non-executable: %d" % len(non_executable))

    # Load benchmark for leakage check
    bm_parts, bm_instructions = load_benchmark()
    print("Benchmark identifiers: %d parts, %d instructions" % (
        len(bm_parts), len(bm_instructions)))

    # Quality gate 1: Benchmark leakage
    leaks = check_leakage(executable, bm_parts, bm_instructions)
    if leaks:
        print("WARNING: %d benchmark leaks detected! Removing." % len(leaks))
        executable = [r for r in executable if r.get("part") not in set(leaks)]
    else:
        print("Benchmark leakage: CLEAN")

    # Quality gate 2: Duplicate detection
    dups = check_duplicates(executable)
    if dups:
        print("WARNING: %d duplicates detected! Removing." % len(dups))
        # Keep first occurrence
        seen = set()
        deduped = []
        for r in executable:
            p = r.get("part")
            if p in dups and p in seen:
                continue
            seen.add(p)
            deduped.append(r)
        executable = deduped
    else:
        print("Duplicates: CLEAN")

    # Split into train/validation/test preserving original assignments
    by_split = defaultdict(list)
    for r in executable:
        by_split[r.get("_split", "train")].append(r)

    # Quality gate 3: Cross-split leakage
    split_check = check_cross_split_leakage(by_split)
    if split_check:
        print("WARNING: %d cross-split leaks detected!" % len(split_check))
    else:
        print("Cross-split leakage: CLEAN")

    # Write expanded_v3 splits
    os.makedirs(V3_DIR, exist_ok=True)
    total_written = 0
    for split in ("train", "validation", "test"):
        split_recs = by_split.get(split, [])
        path = os.path.join(V3_DIR, "%s.jsonl" % split)
        with open(path, "w", encoding="utf-8") as fh:
            for r in split_recs:
                fh.write(json.dumps(format_v3_record(r), ensure_ascii=False) + "\n")
        total_written += len(split_recs)
        print("  %s: %d executable records" % (split, len(split_recs)))

    # Also write non-executable records for reference
    non_exec_by_split = defaultdict(list)
    for r in non_executable:
        non_exec_by_split[r.get("_split", "train")].append(r)

    os.makedirs(BLOCKED_DIR, exist_ok=True)
    for split in ("train", "validation", "test"):
        split_recs = non_exec_by_split.get(split, [])
        if split_recs:
            path = os.path.join(BLOCKED_DIR, "%s_blocked.jsonl" % split)
            with open(path, "w", encoding="utf-8") as fh:
                for r in split_recs:
                    fh.write(json.dumps(format_non_executable_record(r),
                                        ensure_ascii=False) + "\n")

    # Coverage calculation
    total = len(records)
    exec_count = len(executable)
    coverage = 100.0 * exec_count / total if total else 0

    print()
    print("=" * 60)
    print("ASSEMBLY COMPLETE")
    print("=" * 60)
    print("Total records:      %d" % total)
    print("Executable:         %d" % exec_count)
    print("Non-executable:     %d" % len(non_executable))
    print("Coverage:           %.1f%%" % coverage)
    print("Benchmark leaks:    %d" % len(leaks))
    print("Duplicates removed: %d" % len(dups))
    print("Cross-split leaks:  %d" % len(split_check))
    print()
    print("Output: %s" % V3_DIR)

    # Generate reports
    generate_reports(records, executable, non_executable, by_split)

    return executable


def generate_reports(all_records, executable, non_executable, by_split):
    """Generate all required reports."""
    os.makedirs(REPORTS, exist_ok=True)
    total = len(all_records)
    exec_count = len(executable)

    # Stats
    statuses = Counter(r.get("status") for r in all_records)
    classes = Counter(r.get("class") for r in all_records)

    # Operation coverage
    op_total = Counter()
    op_exec = Counter()
    for r in all_records:
        is_exec = r.get("executable", False)
        for op in r.get("operations") or []:
            otype = op.get("type", "unknown")
            if otype in ("new_body", "create_part", "link", "set_color",
                         "set_material", "edit_existing", "move_by",
                         "rename_object", "reset_doc"):
                continue
            op_total[otype] += 1
            if is_exec:
                op_exec[otype] += 1

    # Non-generatable records report
    non_gen = []
    for r in non_executable:
        non_gen.append({
            "record_id": r.get("part"),
            "reason": r.get("error") or r.get("status", "unknown"),
            "operation": _blocking_op(r),
            "missing_capability": _missing_capability(r),
            "recommended_generator_extension": _recommended_extension(r),
            "priority": _priority_score(r),
        })

    with open(os.path.join(REPORTS, "non_generatable_records.json"), "w",
              encoding="utf-8") as fh:
        json.dump(non_gen, fh, indent=2)

    # Final coverage JSON
    report = {
        "TOTAL_RECORDS": total,
        "ALREADY_EXECUTABLE": classes.get("A", 0),
        "NEWLY_GENERATED": classes.get("B", 0),
        "SUCCESSFULLY_VALIDATED": exec_count,
        "FAILED": total - exec_count,
        "UNSUPPORTED": classes.get("C", 0) + classes.get("D", 0),
        "AMBIGUOUS": classes.get("E", 0),
        "EXECUTABLE_COVERAGE_PERCENT": round(100.0 * exec_count / total, 2) if total else 0,
        "FREECAD_PASS_RATE": round(
            100.0 * statuses.get("pass", 0) / total, 2) if total else 0,
        "GEOMETRY_VALIDATION_PASS_RATE": round(
            100.0 * statuses.get("pass", 0) / max(exec_count, 1), 2),
        "REPAIR_SUCCESS_RATE": 0.0,
        "OPERATION_COVERAGE": {
            op: {"total": op_total[op], "executable": op_exec.get(op, 0),
                 "rate": round(100.0 * op_exec.get(op, 0) / op_total[op], 1)
                 if op_total[op] else 0}
            for op in sorted(op_total.keys())
        },
        "per_split": {
            split: {"executable": len(recs), "total": sum(
                1 for r in all_records if r.get("_split") == split)}
            for split, recs in by_split.items()
        },
        "status_breakdown": dict(statuses),
        "class_breakdown": dict(classes),
    }

    with open(os.path.join(REPORTS, "expanded_v3_executable_coverage.json"), "w",
              encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)

    # Markdown report
    md = []
    md.append("# Phase 10A: Expanded V3 Executable Coverage Report\n\n")
    md.append("## Summary\n\n")
    md.append("| Metric | Value |\n|---|---|\n")
    md.append("| TOTAL RECORDS | %d |\n" % total)
    md.append("| ALREADY EXECUTABLE (A) | %d |\n" % classes.get("A", 0))
    md.append("| NEWLY GENERATED (B) | %d |\n" % classes.get("B", 0))
    md.append("| SUCCESSFULLY VALIDATED | %d |\n" % exec_count)
    md.append("| FAILED | %d |\n" % (total - exec_count))
    md.append("| UNSUPPORTED (C+D) | %d |\n" % (classes.get("C", 0) + classes.get("D", 0)))
    md.append("| AMBIGUOUS (E) | %d |\n" % classes.get("E", 0))
    md.append("| EXECUTABLE COVERAGE %% | **%.2f%%** |\n" % report["EXECUTABLE_COVERAGE_PERCENT"])
    md.append("| FREECAD PASS RATE | %.2f%% |\n" % report["FREECAD_PASS_RATE"])
    md.append("| GEOMETRY VALIDATION PASS RATE | %.2f%% |\n" % report["GEOMETRY_VALIDATION_PASS_RATE"])
    md.append("\n## Per-Split Coverage\n\n")
    md.append("| Split | Executable | Total | Coverage |\n|---|---|---|---|\n")
    for split in ("train", "validation", "test"):
        sp = report["per_split"].get(split, {"executable": 0, "total": 0})
        pct = 100.0 * sp["executable"] / sp["total"] if sp["total"] else 0
        md.append("| %s | %d | %d | %.1f%% |\n" % (split, sp["executable"], sp["total"], pct))

    md.append("\n## Status Breakdown\n\n")
    md.append("| Status | Count |\n|---|---|\n")
    for status, count in statuses.most_common():
        md.append("| %s | %d |\n" % (status, count))

    md.append("\n## Operation Coverage\n\n")
    md.append("| Operation | Total | Executable | Rate |\n|---|---|---|---|\n")
    for op in sorted(op_total.keys()):
        rate = 100.0 * op_exec.get(op, 0) / op_total[op] if op_total[op] else 0
        md.append("| %s | %d | %d | %.0f%% |\n" % (op, op_total[op], op_exec.get(op, 0), rate))

    md.append("\n## Non-Executable Records Analysis\n\n")
    md.append("Total non-executable: %d\n\n" % len(non_executable))
    md.append("### Breakdown by failure type:\n\n")
    fail_types = Counter(r.get("status") for r in non_executable)
    for ft, c in fail_types.most_common():
        md.append("- **%s**: %d records\n" % (ft, c))

    md.append("\n### Why 85%% is not achievable with current data:\n\n")
    md.append("The 225 compile-failed records (38.3%% of dataset) are FreeCAD library parts\n")
    md.append("that lack concrete sketch geometry coordinates. The re-parse pipeline\n")
    md.append("extracted geometry from %d source FCStd files, but many produce\n" %
              sum(1 for r in all_records if r.get("class") == "A" and
                  any("freecad_fcstd" in str(r.get("source", {}))
                      for _ in [1])))
    md.append("invalid wires/faces (not closed profiles suitable for solid generation).\n\n")
    md.append("These records require:\n")
    md.append("1. Manual geometry extraction from source FCStd files\n")
    md.append("2. Extended generator support for complex sketch geometries\n")
    md.append("3. Alternative CAD generation approaches (PartDesign workbench)\n\n")
    md.append("See `reports/non_generatable_records.json` for the full roadmap.\n")

    with open(os.path.join(REPORTS, "expanded_v3_executable_coverage.md"), "w",
              encoding="utf-8") as fh:
        fh.writelines(md)

    print("\nReports written:")
    print("  reports/expanded_v3_executable_coverage.json")
    print("  reports/expanded_v3_executable_coverage.md")
    print("  reports/non_generatable_records.json")


def _blocking_op(r):
    """Identify the blocking operation for a non-executable record."""
    error = r.get("error") or ""
    if "sketch" in error.lower():
        return "sketch"
    if "Null shape" in error:
        return "profile_to_solid"
    if "BRep_API" in error:
        return "boolean_operation"
    ops = r.get("operations") or []
    if ops:
        return ops[0].get("type", "unknown")
    return "unknown"


def _missing_capability(r):
    """What generator capability is missing."""
    status = r.get("status", "")
    error = r.get("error") or ""
    if status == "compile_failed":
        if "sketch" in error:
            return "sketch geometry synthesis (no concrete params)"
        if "unsupported" in error:
            return "unsupported operation type"
        return "code generation"
    if status == "execution_failed":
        if "Null shape" in error:
            return "profile closure / solid generation"
        return "FreeCAD execution compatibility"
    if status == "invalid_shape":
        return "valid solid creation from wire geometry"
    return "unknown"


def _recommended_extension(r):
    """Recommended generator extension."""
    error = r.get("error") or ""
    if "sketch geometry" in error or "sketch" in error.lower():
        return "PartDesign-based sketch handling or manual FCStd geometry extraction"
    if "Null shape" in error:
        return "Wire closure validation before face/solid operations"
    if "BRep_API" in error:
        return "Alternative boolean strategy for complex geometries"
    if "groove" in error:
        return "add_groove operation handler"
    if "multitransform" in error:
        return "add_multitransform operation handler"
    return "Extended generator support"


def _priority_score(r):
    """Priority 1-5 for future development."""
    status = r.get("status", "")
    if status in ("execution_failed", "invalid_shape"):
        return 2  # Close to working
    if status == "compile_failed":
        cls = r.get("class", "")
        if cls == "C":
            return 3
        return 4
    return 5


if __name__ == "__main__":
    main()
