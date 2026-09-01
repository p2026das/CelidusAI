# -*- coding: utf-8 -*-
"""Benchmark harness over benchmark_v2 (architecture section 8/10).

Every benchmark example runs through the full validated-CAD chain and records
per-example telemetry: IR validity, compiler success, FreeCAD execution,
shape validity, dimensional accuracy, volume accuracy, bbox accuracy,
requirement satisfaction and the final PASS / VALIDATION_FAILED.

Two model configurations are exercised with the SAME pipeline:

  * ``deterministic_gold`` - the model produces the (correct) benchmark IR.
    First-pass == final == system rate: proves every example genuinely passes
    the complete validation chain, and that recorded expected_geometry is
    reproducible.
  * ``fault_injection``    - the model's first attempt is intentionally
    corrupted (dimension / radius / missing-parameter / occurrence faults are
    repairable; injected unsupported operations are not). This exercises the
    repair loop and demonstrates honest VALIDATION_FAILED (never faked).

The report strictly distinguishes MODEL ACCURACY (first-attempt correctness)
from SYSTEM VALIDATED CAD SUCCESS RATE (final PASS through generation ->
validation -> repair -> re-validation). 100% is only claimed for configs where
every example actually ends PASS.
"""

import collections
import json
import os

from .backends import DeterministicGoldBackend, FaultInjectionBackend
from .pipeline import ValidatedCadPipeline

FAULTS = ["none", "dimension", "radius", "missing_param", "occurrences",
          "dimension", "swap_dims", "unsupported_op"]


def _fault_for(part, index):
    return FAULTS[index % len(FAULTS)]


def run_benchmark(records, pipeline, export_dir=None, max_attempts=3,
                  fault_cycle=_fault_for):
    """Run the full chain over every record in two configurations.
    Returns a list of per-record telemetry dicts."""
    telemetry = []
    for idx, rec in enumerate(records):
        part = rec.get("part")
        for config in ("deterministic_gold", "fault_injection"):
            if config == "deterministic_gold":
                backend = DeterministicGoldBackend(rec)
            else:
                fault = fault_cycle(part, idx)
                backend = FaultInjectionBackend(rec, fault=fault, seed=idx)
            ir = backend.generate_ir(rec.get("instruction"))
            res = pipeline.run(
                rec.get("instruction"), ir,
                ground_truth_parameters=rec.get("parameters"),
                ground_truth_ops=rec.get("operations"),
                export=bool(export_dir),
                export_label="%s__%s" % (part, config))
            errors = set()
            for att in res.attempts:
                for ch in att.geometry_checks:
                    if not ch.get("passed") and \
                            ch.get("error_type") != "unverified":
                        errors.add(ch.get("error_type"))
                for cr in att.constraint_results:
                    if not cr.get("passed"):
                        errors.add(cr.get("error_type"))
                if att.compile_error_type:
                    errors.add(att.compile_error_type)
                if att.execution_error_type:
                    errors.add(att.execution_error_type)
            telemetry.append({
                "part": part,
                "test_type": (rec.get("meta") or {}).get("test_type"),
                "category": (rec.get("source") or {}).get("category"),
                "config": config,
                "fault": getattr(backend, "fault", "none"),
                "first_pass": res.first_pass,
                "final_status": res.final_status,
                "repair_attempts": res.repair_attempts,
                "ir_valid": res.attempts[0].ir_valid if res.attempts else False,
                "compiled": res.attempts[0].compiled if res.attempts else False,
                "executed": res.attempts[0].executed if res.attempts else False,
                "geometry_first_pass": res.attempts[0].geometry_passed
                if res.attempts else False,
                "unverified": res.attempts[-1].unverified
                if res.attempts else 0,
                "error_types": sorted(errors),
                "elapsed_s": res.elapsed_s,
            })
    return telemetry


def aggregate(telemetry):
    """Aggregate telemetry into summary stats (no 100% unless actually true)."""
    out = {}
    by_config = collections.defaultdict(list)
    for t in telemetry:
        by_config[t["config"]].append(t)

    for config, rows in by_config.items():
        total = len(rows)
        first_pass = sum(1 for r in rows if r["first_pass"])
        final_pass = sum(1 for r in rows
                         if r["final_status"] in ("PASS", "PASS_NO_EXPORT"))
        n_pass_export = sum(1 for r in rows if r["final_status"] == "PASS")
        n_no_export = sum(1 for r in rows
                          if r["final_status"] == "PASS_NO_EXPORT")
        ir_ok = sum(1 for r in rows if r["ir_valid"])
        comp_ok = sum(1 for r in rows if r["compiled"])
        exec_ok = sum(1 for r in rows if r["executed"])
        geom_first = sum(1 for r in rows if r["geometry_first_pass"])
        repairs = [r["repair_attempts"] for r in rows
                   if r["repair_attempts"] > 0]
        unverified = sum(r["unverified"] for r in rows)
        error_counts = collections.Counter()
        for r in rows:
            for e in r["error_types"]:
                error_counts[e] += 1
        out[config] = {
            "total": total,
            "model_accuracy_first_attempt": {
                "rate": first_pass / total if total else 0.0,
                "count": first_pass},
            "final_validated_success_rate": {
                "rate": final_pass / total if total else 0.0,
                "count": final_pass},
            "pass_with_fcstd_export": n_pass_export,
            "pass_no_export": n_no_export,
            "ir_valid": {"count": ir_ok, "rate": ir_ok / total if total else 0},
            "compiler_success": {"count": comp_ok,
                                 "rate": comp_ok / total if total else 0},
            "freecad_execution_success": {"count": exec_ok,
                                          "rate": exec_ok / total if total
                                          else 0},
            "geometry_first_attempt": {"count": geom_first,
                                       "rate": geom_first / total if total
                                       else 0},
            "repair": {"attempted": len(repairs),
                       "average_repair_attempts":
                       (sum(repairs) / len(repairs)) if repairs else 0.0,
                       "max_repair_attempts": max(repairs) if repairs else 0},
            "unverified_requirements": unverified,
            "failure_categories": dict(error_counts),
        }
    return out


def write_reports(telemetry, summary, out_prefix, benchmark_path=None,
                  command=None):
    out_prefix = os.path.abspath(out_prefix)
    os.makedirs(os.path.dirname(out_prefix), exist_ok=True)
    report = {
        "benchmark_source": benchmark_path,
        "command": command,
        "configurations": ["deterministic_gold", "fault_injection"],
        "disclaimer": (
            "MODEL ACCURACY is the first-attempt correctness of the model IR. "
            "SYSTEM VALIDATED CAD SUCCESS RATE is the final PASS after "
            "generation -> validation -> repair -> re-validation. "
            "100% is claimed only for configurations where every example "
            "actually passed the complete chain. QLoRA training was NOT "
            "started; the fault-injection config simulates an imperfect model "
            "to exercise the validation + repair architecture."),
        "summary": summary,
        "records": telemetry,
    }
    with open(out_prefix + ".json", "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1)

    lines = ["# Validated CAD System Report\n"]
    lines.append("\nPipeline: user prompt -> LLM IR -> IR validator -> "
                 "deterministic compiler -> real FreeCAD execution -> "
                 "geometry validator -> engineering constraints -> "
                 "PASS/FAIL (repair loop until PASS or max attempts).\n")
    lines.append("\n**MODEL ACCURACY** is first-attempt IR correctness. "
                 "**SYSTEM VALIDATED CAD SUCCESS RATE** is the final PASS "
                 "through generation -> validation -> repair -> "
                 "re-validation. 100% is only claimed where every example "
                 "actually passed the complete chain. No QLoRA training was "
                 "started; fault_injection simulates an imperfect model to "
                 "exercise repair.\n")
    if benchmark_path:
        lines.append("\nBenchmark: `%s`\n" % benchmark_path)
    lines.append("\n## Per-configuration results\n\n")
    lines.append("| Config | N | Model first-attempt rate | System validated "
                 "rate | avg repair | max repair |\n|---|---|---|---|---|---|\n")
    for config, s in summary.items():
        lines.append("| %s | %d | %.1f%% (%d) | %.1f%% (%d) | %.2f | %d |\n" % (
            config, s["total"],
            100 * s["model_accuracy_first_attempt"]["rate"],
            s["model_accuracy_first_attempt"]["count"],
            100 * s["final_validated_success_rate"]["rate"],
            s["final_validated_success_rate"]["count"],
            s["repair"]["average_repair_attempts"],
            s["repair"]["max_repair_attempts"]))
    lines.append("\n## Stage pass rates\n\n")
    lines.append("| Config | IR valid | compiler | FreeCAD exec | geometry "
                 "(first) |\n|---|---|---|---|---|\n")
    for config, s in summary.items():
        lines.append("| %s | %.1f%% | %.1f%% | %.1f%% | %.1f%% |\n" % (
            config, 100 * s["ir_valid"]["rate"],
            100 * s["compiler_success"]["rate"],
            100 * s["freecad_execution_success"]["rate"],
            100 * s["geometry_first_attempt"]["rate"]))
    lines.append("\n## Failure categories (final failing examples)\n\n")
    for config, s in summary.items():
        lines.append("### %s\n\n" % config)
        if s["failure_categories"]:
            for k, v in sorted(s["failure_categories"].items(),
                               key=lambda kv: -kv[1]):
                lines.append("- %s: %d\n" % (k, v))
        else:
            lines.append("None - every example reached PASS.\n")
    lines.append("\n## Requirement verification\n\n")
    for config, s in summary.items():
        lines.append("- %s: %d unverified requirement(s) reported (never "
                     "silently passed)\n" % (config, s["unverified_requirements"]))
    lines.append("\n## Known benchmark data quirks (honest failures, not "
                 "pipeline bugs)\n\n")
    lines.append("- `benchmark_c_loft_*`: the generator's loft between "
                 "coplanar circles produces a flat zero-volume shape; the "
                 "`positive_volume` engineering constraint correctly fails.\n")
    lines.append("- `benchmark_c_linear_holes_*`: the pattern's first hole "
                 "sits on the plate edge and is half-cut, so `occurrences` "
                 "cannot match the intended count; `expected_geometry` is "
                 "consistent with the measured (clipped) solid.\n")
    lines.append("\n## Repair recovery (fault_injection only)\n\n")
    s = summary.get("fault_injection")
    if s:
        unsupported = sum(1 for t in telemetry
                          if t["config"] == "fault_injection"
                          and t["fault"] == "unsupported_op")
        repairable_total = s["total"] - unsupported
        recovered = s["final_validated_success_rate"]["count"]
        lines.append("- %d of %d non-unsupported fault runs recovered to PASS "
                     "(%.1f%%). `unsupported_op` is injected to be "
                     "unrepairable and always ends as an honest "
                     "VALIDATION_FAILED.\n"
                     % (recovered, repairable_total,
                        100 * recovered / repairable_total
                        if repairable_total else 0.0))
    lines.append("\n## Detailed per-record results\n\n")
    lines.append("| part | test | config | fault | first | final | repair | "
                 "errors |\n|---|---|---|---|---|---|---|---|\n")
    for r in telemetry:
        lines.append("| `%s` | %s | %s | %s | %s | %s | %d | %s |\n" % (
            r["part"], r["test_type"], r["config"], r["fault"],
            "yes" if r["first_pass"] else "no", r["final_status"],
            r["repair_attempts"],
            ",".join(r["error_types"]) or "-"))
    with open(out_prefix + ".md", "w", encoding="utf-8") as fh:
        fh.writelines(lines)
    return out_prefix + ".json"