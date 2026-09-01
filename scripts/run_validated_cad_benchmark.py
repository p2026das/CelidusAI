# -*- coding: utf-8 -*-
"""Run the validated-CAD benchmark over benchmark_v2 (Phase: architecture 8).

Run with FreeCAD's python so real headless execution + FCStd export work:
  <freecad>/bin/python.exe scripts/run_validated_cad_benchmark.py

Exercises the full chain (IR validator -> deterministic compiler -> real
FreeCAD execution -> geometry validator -> engineering constraints -> repair
loop) for every example in data/benchmark_v2/test.jsonl in two model
configurations (deterministic_gold and fault_injection) and writes
reports/validated_cad_system_report.{json,md}. PASSing examples are exported
to data/validated_cad_outputs/ (the only path that produces .FCStd).
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

from validated_cad.benchmark import (  # noqa: E402
    run_benchmark, aggregate, write_reports)
from validated_cad.pipeline import ValidatedCadPipeline  # noqa: E402
from validated_cad.tolerances import ToleranceConfig  # noqa: E402

BENCH = os.path.join(ROOT, "data", "benchmark_v2", "test.jsonl")
OUT_PREFIX = os.path.join(ROOT, "reports", "validated_cad_system_report")
EXPORT_DIR = os.path.join(ROOT, "data", "validated_cad_outputs")
MAX_ATTEMPTS = 3


def main():
    records = [json.loads(l) for l in open(BENCH, encoding="utf-8")
               if l.strip()]
    print("benchmark records:", len(records))

    pipeline = ValidatedCadPipeline(
        tolerances=ToleranceConfig(),
        export_dir=EXPORT_DIR,
        max_repair_attempts=MAX_ATTEMPTS)

    telemetry = run_benchmark(records, pipeline, export_dir=EXPORT_DIR,
                              max_attempts=MAX_ATTEMPTS)
    summary = aggregate(telemetry)
    out = write_reports(telemetry, summary, OUT_PREFIX,
                        benchmark_path=BENCH,
                        command=" ".join(sys.argv))

    for config, s in summary.items():
        print("%s: model first-attempt %.1f%% | system validated %.1f%% "
              "| avg repair %.2f | max %d" % (
                  config,
                  100 * s["model_accuracy_first_attempt"]["rate"],
                  100 * s["final_validated_success_rate"]["rate"],
                  s["repair"]["average_repair_attempts"],
                  s["repair"]["max_repair_attempts"]))
    print("wrote", out)


if __name__ == "__main__":
    main()