# Phase 10A — Implementation Tasks

## Task 1 — Coverage audit (R1)

Create `scripts/phase10a_audit.py`.

- Load all 588 records from `data/expanded_v2/{train,validation,test}.jsonl`.
- For each record classify `freecad_code` as `has_code` or `no_code`.
- For each `no_code` record, attempt `generators.freecad_generator.generate(record)` and classify the root cause from the exception message or IR fields:
  `missing_sketch_geometry` / `missing_parameters` / `degenerate_boolean` / `unsupported_op` / `unknown_other`.
- Aggregate by root cause, op family, source kind, classification (A/B/C), difficulty, design family.
- Write `reports/code_coverage_before.json` and `reports/code_coverage_before.md`.
- Print a summary to stdout.
- No data files are modified by this script.

**Acceptance**: script runs to completion; both report files exist and contain counts matching the known baseline (train 92/527 has_code, val 23/33, test 17/28).

---

## Task 2 — Sketch geometry synthesis module (R3)

Create `generators/sketch_geometry.py`.

Implement `synthesize_sketch_geometry(record, op) -> list[dict]`:
- For `sketch_rectangle`: extract `length` and `width` from `record['parameters']` (with fallback to `op['parameters']`). Raise `UnsupportedOperation` if either is absent or non-numeric. Return one sketch entry with 4 LineSegment geometry items, corners at `(±L/2, ±W/2, 0)`, closed.
- For `sketch_circle`: extract `radius`. Raise `UnsupportedOperation` if absent/non-numeric. Return one sketch entry with a Circle geometry item.
- For `sketch_slot`: extract `slot_length` and `slot_width`. Raise if absent/non-numeric. Return one sketch entry with a Slot geometry item.
- For all other op types: raise `UnsupportedOperation("no synthesis rule for op type <type>")`.

Write unit tests in `tests/test_generator_extended.py`:
- rectangle synthesis produces correct corner coordinates
- circle synthesis produces correct radius
- slot synthesis produces correct dimensions
- missing parameter raises `UnsupportedOperation`
- unknown op type raises `UnsupportedOperation`

**Acceptance**: `pytest tests/test_generator_extended.py` passes; no other test files are broken.

---

## Task 3 — Generator verification and extension (R4)

In `generators/freecad_generator.py`:

3a. Verify that the sketch profile resolution path in `_resolve_profile()` reads injected `sketches[]` entries correctly (i.e. entries added by Task 2's synthesizer are found by `_sketch_from_record()`). Write a unit test that injects a synthesized rectangle sketch into a record and calls `generate()`.

3b. If `sketch_regular_polygon` appears in ≥ 3 training records (confirmed by Task 1 audit): add `_emit_sketch_regular_polygon(op, ctx)`. Required parameters: `sides` (int ≥ 3), `radius` (float > 0). Compute vertex coordinates deterministically (vertex 0 at angle 0). Add unit test.

3c. If `add_groove` appears in ≥ 5 training records: add `_emit_add_groove(op, ctx)` — a revolve-and-cut: extrude the profile, revolve around the axis, then subtract from the base solid. Required parameters: same as `add_revolve` plus the base solid reference. Add unit test.

3d. For all other unsupported op types found by the Task 1 audit: confirm the generator raises a descriptive `UnsupportedOperation` (not a generic Python error). Fix any ops that raise bare `AttributeError` or `KeyError` instead.

3e. Run `pytest tests/` to confirm zero regressions across all existing tests.

**Acceptance**: `pytest tests/` green; new handlers present for op types meeting the count threshold; all other unsupported ops raise `UnsupportedOperation`.

---

## Task 4 — Code generation and FreeCAD validation loop (R7, R8, R9)

Create `scripts/phase10a_generate.py`.

4a. Load root-cause classifications from Task 1 output (or recompute inline).

4b. Implement the per-record pipeline:
  1. Skip `has_code` records (already validated in prior phases).
  2. For `missing_parameters`: write to `data/coverage_blocked/<part>.json`; continue.
  3. For `degenerate_boolean`: attempt operand inference from prior solids; if unresolvable, write to `coverage_blocked/`.
  4. For `missing_sketch_geometry`: call `sketch_geometry.synthesize_sketch_geometry()`; inject into working record copy; if `UnsupportedOperation`, write to `coverage_blocked/`.
  5. For `unsupported_op`: write to `coverage_blocked/`; continue.
  6. Call `generate(working_record)`.
  7. Execute in FreeCAD via `execute_and_measure()`.
  8. On success: store (enriched_record, measured_geometry).
  9. On failure: classify failure type; attempt repair (max 3 total attempts); on final failure write to `coverage_blocked/`.

4c. Persist the validated training-ready set to a working file
`data/qlora_v2/.generation_cache.jsonl` (one record per line, includes
`freecad_code` and `measured_geometry`). This file is consumed by Task 5
and deleted after `manifest.json` is written.

4d. On completion write `reports/code_coverage_after.json` and
`reports/code_coverage_after.md`.

4e. Support `--dry-run` flag: classifies every record and reports what
*would* happen without executing FreeCAD (useful for pre-flight checks).

4f. Support `--limit N` flag for incremental testing.

**Acceptance**: script runs without crash; `data/coverage_blocked/` exists; `reports/code_coverage_after.{json,md}` exist; generation cache is non-empty.

---

## Task 5 — Dataset quality checks and qlora_v2 assembly (R10, R11)

Create `scripts/phase10a_assemble.py`.

5a. Load training-ready records from the Task 4 generation cache plus the
existing `has_code` records from `expanded_v2` (re-execute each existing
`has_code` record in FreeCAD to re-confirm it still passes — do not skip
this step).

5b. Run `leakage_checker.check_splits({'train': [...], 'validation': [...]})`.
Fail loudly (exit 1) if any duplicate category is non-zero.

5c. Run benchmark leakage check: for each training-ready record compute its
normalised instruction, parameters fingerprint, and op-sequence fingerprint;
compare against all 185 benchmark records. Fail loudly if any match found.

5d. Resolve any geometry duplicates flagged by R10.3 (log kept/removed
decision in report; keep the record with more concrete `expected_geometry`).

5e. Split into train/validation (~90/10; minimum 10 validation records).
Use deterministic ordering (sort by `part` name) before splitting so the
split is reproducible.

5f. Map each record to the qlora_v2 output schema (R11.2). Validate all
required fields are present and non-empty for every record.

5g. Write `data/qlora_v2/train.jsonl`, `data/qlora_v2/validation.jsonl`,
`data/qlora_v2/manifest.json`.

5h. Delete the `.generation_cache.jsonl` working file.

**Acceptance**: both JSONL files exist; every record has all 7 required fields; manifest `coverage_pct == 100.0` (or the script exits 1 with explanation).

---

## Task 6 — Final validation pass (R12)

Create `scripts/phase10a_final_validate.py`.

6a. Read `data/qlora_v2/train.jsonl` and `data/qlora_v2/validation.jsonl`
from disk (not from any in-memory cache).

6b. For every record, extract `FREECAD_CODE` and execute it through
`execute_and_measure()`. This is a fully independent re-execution.

6c. Confirm for each record:
- execution succeeds
- shape is valid
- volume matches `expected_geometry.volume` within tolerance
- bounding box matches within tolerance

6d. Accumulate counts: total, passed, failed, geometry_failures.

6e. Re-run benchmark leakage check and intra-split duplicate check on the
written JSONL files.

6f. Write `reports/final_training_dataset_validation.json` and
`reports/final_training_dataset_validation.md`.

6g. Print to stdout:

```
QLORA_DATASET_READY = TRUE
```

if and only if:
- `executable_count == total_count`
- `validated_count == total_count`
- `benchmark_leakage == 0`
- `duplicate_count == 0`
- `freecad_failures == 0`
- `geometry_failures == 0`

Otherwise print:

```
QLORA_DATASET_READY = FALSE
Failing conditions:
  - <condition 1>
  - <condition 2>
  ...
```

**Acceptance**: both report files exist; the READY line is printed; if FALSE the failing conditions are listed precisely.

---

## Task 7 — Integration test and end-to-end run

7a. Run the full pipeline in order:
```
python scripts/phase10a_audit.py
python scripts/phase10a_generate.py --dry-run
python scripts/phase10a_generate.py
python scripts/phase10a_assemble.py
python scripts/phase10a_final_validate.py
```

7b. Confirm `QLORA_DATASET_READY = TRUE` is printed, or — if honest
execution shows it cannot be achieved — confirm the failure report
accurately lists blocked records and exact reasons.

7c. Confirm `data/benchmark_v2/` was not modified at any point.

7d. Confirm the full `pytest tests/` suite still passes.

**Acceptance**: all four scripts run to completion without crash; final
validation report exists; READY status is printed; benchmark is clean;
test suite green.
