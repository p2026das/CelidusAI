# -*- coding: utf-8 -*-
"""Phase 10A: Batch runner using subprocess for FreeCAD execution.

Spawns FreeCAD Python subprocesses in batches of N records.
If a batch crashes, retries one-at-a-time to isolate the crashing record.

Usage (system python):
    python scripts/phase10a_batch_runner.py [--batch-size N]
"""

import json
import logging
import os
import subprocess
import sys
import time
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

logger = logging.getLogger(__name__)

# Configurable via env var; falls back to a sensible Windows default.
FREECAD_PYTHON = os.environ.get(
    "FREECAD_PYTHON",
    os.path.join("D:", os.sep, "FreeCAD_1.1.1-Windows-x86_64-py311",
                "FreeCAD_1.1.1-Windows-x86_64-py311", "bin", "python.exe"))
GENERATED = os.path.join(ROOT, "data", "phase10a_generated.jsonl")
EXECUTED = os.path.join(ROOT, "data", "phase10a_executed.jsonl")
WORKER_SCRIPT = os.path.join(ROOT, "scripts", "phase10a_worker.py")


def run_batch(records, batch_id, timeout=300):
    """Run a batch of records through the FreeCAD worker subprocess."""
    input_path = os.path.join(ROOT, "data", "_batch_in_%d.jsonl" % batch_id)
    output_path = os.path.join(ROOT, "data", "_batch_out_%d.jsonl" % batch_id)

    with open(input_path, "w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    success = False
    proc = None
    try:
        proc = subprocess.run(
            [FREECAD_PYTHON, WORKER_SCRIPT, input_path, output_path],
            timeout=timeout,
            capture_output=True,
            text=True,
            cwd=ROOT,
        )
        success = (proc.returncode == 0)
        if not success and proc.stderr:
            logger.error("Batch %d FreeCAD subprocess exited %d: %s",
                         batch_id, proc.returncode,
                         proc.stderr[:500])
    except subprocess.TimeoutExpired:
        logger.warning("Batch %d timed out after %ds", batch_id, timeout)
    except FileNotFoundError:
        logger.critical("FreeCAD Python not found at %s — set FREECAD_PYTHON env var",
                        FREECAD_PYTHON)
        raise
    except Exception as exc:
        logger.exception("Batch %d unexpected error: %s", batch_id, exc)

    results = []
    if os.path.exists(output_path):
        for line in open(output_path, encoding="utf-8"):
            if line.strip():
                try:
                    results.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    logger.warning("Batch %d: skipping malformed JSON line: %s",
                                   batch_id, exc)

    # Cleanup temp files (use try/finally to guarantee cleanup on crash)
    for p in (input_path, output_path):
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError as exc:
            logger.warning("Failed to clean up temp file %s: %s", p, exc)

    return results, success


def make_crash_result(rec):
    """Make a result dict for a record that crashes FreeCAD."""
    return {
        "part": rec.get("part", "unknown"),
        "_split": rec.get("_split"),
        "class": rec.get("class"),
        "instruction": rec.get("instruction"),
        "parameters": rec.get("parameters"),
        "operations": rec.get("operations"),
        "sketches": rec.get("sketches"),
        "expected_geometry": rec.get("expected_geometry"),
        "cad_plan": rec.get("cad_plan"),
        "source": rec.get("source"),
        "difficulty": rec.get("difficulty"),
        "status": "interpreter_crash",
        "error": "FreeCAD interpreter crashed on this record",
        "executable": False,
    }


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    batch_size = 20
    for i, arg in enumerate(sys.argv[1:], 1):
        if arg == "--batch-size" and i + 1 < len(sys.argv):
            batch_size = int(sys.argv[i + 1])
        if arg == "--freecad-python" and i + 1 < len(sys.argv):
            FREECAD_PYTHON = sys.argv[i + 1]

    # Load records
    records = []
    for line in open(GENERATED, encoding="utf-8"):
        if line.strip():
            records.append(json.loads(line))

    total = len(records)
    compilable = sum(1 for r in records
                     if r.get("compile_ok") and r.get("freecad_code"))
    print("Phase 10A Batch Runner", flush=True)
    print("Total: %d, Compilable: %d, Batch size: %d" % (
        total, compilable, batch_size), flush=True)
    print("FreeCAD: %s" % FREECAD_PYTHON, flush=True)
    print("Worker:  %s" % WORKER_SCRIPT, flush=True)
    print("", flush=True)

    all_results = []
    t0 = time.time()
    batch_num = 0
    idx = 0

    while idx < total:
        batch = records[idx:idx + batch_size]
        batch_num += 1

        results, success = run_batch(batch, batch_num, timeout=120)

        if success and len(results) == len(batch):
            all_results.extend(results)
            idx += batch_size
        else:
            # Batch failed or incomplete
            print("  Batch %d (records %d-%d) failed (%d/%d). "
                  "Retrying individually..." % (
                      batch_num, idx, idx + len(batch) - 1,
                      len(results), len(batch)), flush=True)

            got_parts = set()
            for r in results:
                got_parts.add(r.get("part"))
                all_results.append(r)

            for j, rec in enumerate(batch):
                part = rec.get("part", "unknown")
                if part in got_parts:
                    continue
                single_results, single_ok = run_batch(
                    [rec], batch_num * 1000 + j, timeout=45)
                if single_ok and single_results:
                    all_results.extend(single_results)
                else:
                    all_results.append(make_crash_result(rec))
                    print("    CRASH: %s" % part, flush=True)
            idx += batch_size

        # Progress
        if batch_num % 3 == 0:
            elapsed = time.time() - t0
            stats = Counter(r.get("status") for r in all_results)
            te = stats.get("pass", 0) + stats.get("pass_execution_only", 0)
            print("  [%d/%d] pass=%d exec_only=%d "
                  "fail=%d compile_fail=%d (%.0fs)" % (
                      min(idx, total), total,
                      stats.get("pass", 0),
                      stats.get("pass_execution_only", 0),
                      stats.get("execution_failed", 0) +
                      stats.get("execution_crashed", 0) +
                      stats.get("interpreter_crash", 0),
                      stats.get("compile_failed", 0),
                      elapsed), flush=True)

    # Write final output
    with open(EXECUTED, "w", encoding="utf-8") as fh:
        for r in all_results:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    # Final stats
    stats = Counter(r.get("status") for r in all_results)
    total_exec = stats.get("pass", 0) + stats.get("pass_execution_only", 0)
    total_processed = len(all_results)
    elapsed = time.time() - t0

    print("", flush=True)
    print("=" * 60, flush=True)
    print("EXECUTION COMPLETE (%.1fs)" % elapsed, flush=True)
    print("=" * 60, flush=True)
    print("Processed:          %d" % total_processed, flush=True)
    print("Pass (full geo):    %d" % stats.get("pass", 0), flush=True)
    print("Pass (exec only):   %d" % stats.get("pass_execution_only", 0), flush=True)
    print("Execution failed:   %d" % stats.get("execution_failed", 0), flush=True)
    print("Execution crashed:  %d" % stats.get("execution_crashed", 0), flush=True)
    print("Interpreter crash:  %d" % stats.get("interpreter_crash", 0), flush=True)
    print("Invalid shape:      %d" % stats.get("invalid_shape", 0), flush=True)
    print("Compile failed:     %d" % stats.get("compile_failed", 0), flush=True)
    print("EXECUTABLE TOTAL:   %d / %d (%.1f%%)" % (
        total_exec, total_processed,
        100.0 * total_exec / total_processed if total_processed else 0),
        flush=True)

    # Write done marker
    with open(os.path.join(ROOT, "data", "phase10a_exec_done.txt"), "w") as f:
        f.write("done: pass=%d exec_only=%d total=%d coverage=%.1f%%\n" % (
            stats.get("pass", 0), stats.get("pass_execution_only", 0),
            total_processed,
            100.0 * total_exec / total_processed if total_processed else 0))
    print("Done.", flush=True)
