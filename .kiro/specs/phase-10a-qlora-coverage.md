# Phase 10A — 100% Executable FreeCAD Training Coverage

## Overview

The current `data/expanded_v2/` dataset has 132 of 588 records (22.4%) with
executable FreeCAD Python code. The remaining 456 records carry
`freecad_code = "unknown"`, which makes them unsuitable for QLoRA training.
This spec drives every decision needed to reach 100% executable, 100%
FreeCAD-validated coverage in a final `data/qlora_v2/` dataset.

`data/benchmark_v2/` is **completely isolated** throughout. It is never
read for code generation, never used as training targets, and never tuned
against.

---

## Requirements

### R1 — Coverage audit before any changes

Before modifying any data, produce a baseline snapshot of the current state.

**R1.1** Read all three splits of `data/expanded_v2/` (train 527, val 33,
test 28 = 588 total). For every record, classify its
`freecad_code` field as:
- `has_code`: non-empty string that is not `"unknown"`
- `no_code`: absent, null, empty, or the literal `"unknown"`

**R1.2** For every `no_code` record, classify the *root cause* using the
generator and IR data (no FreeCAD execution at this stage):
- `missing_sketch_geometry`: op requires a profile (`add_pad`,
  `add_pocket`, `add_revolve`, `add_sweep`, `add_loft`) but the
  record's `sketches` list contains no `geometry` entries
- `missing_parameters`: at least one parameter required by the generator
  (radius, length, width, height, etc.) is `None`, `"unknown"`, or absent
- `degenerate_boolean`: a boolean op (`fuse`, `cut`, `common`, etc.) has
  an empty `booleans`/`dependencies` list and no prior solids in IR order
- `unsupported_op`: the operation type is not in the generator's
  supported set and cannot be synthesized (e.g. `add_groove`,
  `add_multitransform`, `add_draft`, `add_text`, `sketch_spline`)
- `unknown_other`: does not fit the above categories

**R1.3** For every `no_code` record also report:
- operation list
- operation families present
- source kind (`freecad_fcstd`, `synthetic`, `build123d`, `user_build`)
- classification (A/B/C)
- difficulty (L1-L6)

**R1.4** Write:
- `reports/code_coverage_before.json` — machine-readable breakdown
- `reports/code_coverage_before.md` — human-readable summary table

The report must include: total records, records with code, records without
code, coverage percentage, root-cause distribution, operation-family
distribution, design-family distribution, and list of all unsupported
operation types found.

---

### R2 — Benchmark isolation is enforced at all times

**R2.1** No script in Phase 10A reads `data/benchmark_v2/` for any
purpose other than leakage checking.

**R2.2** Leakage checking against `benchmark_v2` is performed before any
record is admitted to `data/qlora_v2/`.

**R2.3** Any record whose instruction, parameters, or op-sequence matches a
benchmark record is **permanently excluded** from the training dataset.

---

### R3 — Sketch geometry recovery

The root cause of the majority of missing code is that `sketches[].geometry`
was never populated when FreeCAD `.FCStd` library parts were converted to IR.

**R3.1** For each B-class record whose only obstacle is
`missing_sketch_geometry`, attempt to synthesize a closed 2D profile from
the record's existing concrete parameters and op context:

- If `sketch_rectangle` precedes `add_pad`/`add_pocket`: the rectangle is
  `length × width` mm centered at the origin; coordinates are computed
  from the record's `parameters.length` and `parameters.width` (no
  invention — both must be concrete numeric values).
- If `sketch_circle` precedes `add_pad`/`add_pocket`/`add_revolve`: the
  circle uses `parameters.radius` (must be a concrete numeric value; it
  must not be invented).
- If `sketch_slot` precedes `add_pad`: use `parameters.slot_length` and
  `parameters.slot_width` (both must be present and numeric).
- For a generic `sketch` op with no further context: require that the
  record's `sketches` list already contains at least one entry with a
  non-empty `geometry` list; do not synthesize free-form geometry.

**R3.2** If the required parameter is absent, null, `"unknown"`, or
non-numeric: classify the record as `NEEDS_CLARIFICATION` and move it to
`data/coverage_blocked/`. Do not invent a value. Report the exact
missing parameter name.

**R3.3** Recovered sketch coordinates are injected into the record's
`sketches` list (a new entry or an update to an existing empty entry)
before the generator is called. The original record's other fields are not
modified.

**R3.4** The recovery logic must be deterministic: the same input record
always produces the same coordinates.

---

### R4 — Generator extension for new operation families

Where records have an operation type that is supported in name by the
current generator but fails due to inadequate coverage (e.g. missing
sub-cases, edge conditions), the generator is extended. Generator changes
must not change the output for any currently-passing record (no regressions).

**R4.1** New operation handlers must follow the same pattern as existing
ones: raise `UnsupportedOperation` with a descriptive message rather than
silently producing bad code.

**R4.2** Every new handler must have at least one unit test in
`tests/test_parsers.py` or a new `tests/test_generator_extended.py` that
verifies:
- correct code is emitted for a concrete example
- `UnsupportedOperation` is raised when required parameters are missing

**R4.3** Priority order for new handlers (address in this order):
1. `add_fillet` — already exists; validate it covers edge-list syntax
2. `add_chamfer` — already exists; validate it covers edge-list syntax
3. `add_linear_pattern` — already exists; validate step-distance vs length
4. `add_polar_pattern` — already exists; validate angle/occurrences
5. `mirror_object` — already exists; validate plane specification
6. `sketch_regular_polygon` — new: polygon by side count + radius
7. `add_groove` — new (if cost-justified by count): revolve-cut variant
8. `add_thickness` — new (if cost-justified by count): shell from solid
9. `add_prism` — new (if count > 5): regular prism by side count + radius

Do not implement a new handler for a type that appears in fewer than 3
records in the training data unless implementing it achieves the minimum
needed to close the gap to 100%.

**R4.4** Unsupported op types that cannot be auto-synthesized and appear
only in records that are otherwise recoverable through other means are
noted in the final report. The records containing them are moved to
`data/coverage_blocked/` if they cannot be completed by any other path.

---

### R5 — Missing-parameter handling

**R5.1** A record with one or more parameters that are `None`,
`"unknown"`, or absent is classified `NEEDS_CLARIFICATION` and written to
`data/coverage_blocked/<part_name>.json` with a machine-readable annotation:

```json
{
  "part": "...",
  "status": "NEEDS_CLARIFICATION",
  "missing": ["radius", "height"],
  "note": "Cannot generate FreeCAD code without numeric values for: radius, height"
}
```

**R5.2** These records are excluded from `data/qlora_v2/`. They are counted
in the final report under `missing_parameters` and are not counted toward
the 100% target.

**R5.3** The total count of `NEEDS_CLARIFICATION` records and the exact
parameters they are missing must appear in `reports/code_coverage_before.md`
and in `reports/final_training_dataset_validation.md`.

---

### R6 — Degenerate boolean repair

**R6.1** For boolean op records where `booleans`/`dependencies` is empty:
check whether prior solids in the operation list can serve as operands.
If two or more prior solids exist and can be unambiguously ordered, inject
them as the `booleans` list before calling the generator (do not modify
the record on disk — only in memory during code generation).

**R6.2** If the operand set cannot be unambiguously resolved (e.g. a `cut`
with only one prior solid, or zero prior solids), classify as
`NEEDS_CLARIFICATION`.

---

### R7 — Deterministic FreeCAD code generation

For every eligible `no_code` record (not in `NEEDS_CLARIFICATION`, not
`unsupported_op` with no known workaround):

**R7.1** Call `generators.freecad_generator.generate(record)` with the
(possibly sketch-enriched) record. Do not patch the generator with
heuristics that produce code by guessing dimensions.

**R7.2** If `UnsupportedOperation` is raised: catch it, classify the
record, move to `data/coverage_blocked/` if needed, log the exact exception
message.

**R7.3** The generated code string is stored in memory only at this stage.
It is **not** written back to `expanded_v2` and does not become
`freecad_code` in the training record until it passes FreeCAD validation
(see R8).

---

### R8 — FreeCAD validation (the only gate to training-ready status)

The only criterion for a record being training-ready is: executed in real
headless FreeCAD AND all geometry checks pass. "Generated" and "syntactically
correct" are not sufficient.

**R8.1** Execute every generated code string in headless FreeCAD using the
existing `src/validated_cad/executor.execute_and_measure()` infrastructure.
FreeCAD path: `D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\bin\python.exe`

**R8.2** For each execution, verify all of the following. A record only
passes when **every** applicable check passes:
- Script executes without Python exception
- FreeCAD document is created
- At least one shape exists in the document
- Shape is valid (`shape.isValid()`)
- Solid count ≥ 1
- Volume > 0
- Bounding box is finite and non-degenerate
- Dimensions (bounding box extents) match the record's expected dimensions
  within the tolerance defined in `src/validated_cad/tolerances.py`
- Feature count matches `expected_geometry.feature_count` if the record
  has a concrete feature count
- Hole count matches `expected_geometry.hole_count` if the record
  specifies holes
- Placement matches `operations[].placement` for ops with concrete positions

**R8.3** On first-pass validation success:
- Record the measured geometry: `bounding_box`, `volume`, `surface_area`,
  `center_of_mass`, `hole_count`
- Set `validation_result = "FREECAD_EXECUTED_GEOMETRY_VALIDATED"`
- The generated code is now training-ready

**R8.4** `expected_geometry` for new records:
- Use the measured values from R8.3 as `expected_geometry` (ground truth
  comes from the actual FreeCAD measurement, not from analytic formulas or
  from prior "unknown" placeholders)
- Do not use "unknown" for any geometry field in a training-ready record

---

### R9 — Repair loop

**R9.1** If a record fails FreeCAD validation, classify the failure
reason before attempting repair:
- `generator_bug`: code raises an exception attributable to a generator
  coding error (wrong API call, wrong argument order)
- `ir_problem`: the IR record's parameters are contradictory or produce
  geometry that cannot pass the checks even with correct code
- `unsupported_op_runtime`: the op is code-generated but FreeCAD itself
  rejects it (e.g. Part.makeLoft with incompatible profiles)
- `parameter_problem`: a numeric parameter produces degenerate geometry
  (zero volume, self-intersecting shape)
- `freecad_api_problem`: the generated call signature is wrong for
  FreeCAD 1.1.1
- `geometry_problem`: shape is created but fails `isValid()` or has
  zero-area faces
- `dataset_problem`: the source IR record is fundamentally incorrect
  (wrong op type for the stated intent)

**R9.2** Repair strategy per failure type:
- `generator_bug`: fix the generator; regenerate; re-validate. This counts
  as attempt 2.
- `freecad_api_problem`: fix the generator call signature for FreeCAD 1.1.1;
  regenerate; re-validate.
- `parameter_problem`: if the problematic parameter value comes from the
  record (not invented by the generator), classify as `NEEDS_CLARIFICATION`.
  Do not adjust parameter values.
- `ir_problem` / `dataset_problem`: move to `data/coverage_blocked/` with
  a detailed annotation. Do not silently drop.
- `geometry_problem`: attempt one repair pass via `validated_cad.repair.repair_ir()`;
  if still failing after one repair, move to `data/coverage_blocked/`.

**R9.3** Maximum 3 total attempts per record (initial + 2 repair). After
3 failures, classify the record, move to `data/coverage_blocked/`, and log
the full failure chain.

**R9.4** Do not silently remove records from the count. Every record that
starts in `expanded_v2` must appear in exactly one of:
- `data/qlora_v2/` (training-ready, validated)
- `data/coverage_blocked/` (NEEDS_CLARIFICATION or permanently unresolvable)
- `reports/code_coverage_after.json` under `unsupported_ops`
  (op type has no generator support and no reasonable workaround)

---

### R10 — Dataset quality after code generation

After all code generation and validation is complete, run the full quality
suite before assembling `data/qlora_v2/`.

**R10.1** Run `scripts/leakage_checker.check_splits()` on the
training-ready records (train + validation splits). Required result:
- 0 exact duplicates
- 0 instruction duplicates
- 0 parameter duplicates (among concrete-parameter records)
- 0 op-sequence duplicates
- 0 cross-split instruction overlaps

**R10.2** Run benchmark leakage check: compare every training-ready record
against all 185 records in `data/benchmark_v2/test.jsonl` on instruction,
parameters, op-sequence, and part-name. Required result: 0 matches.

**R10.3** Run geometry duplicate detection: if two training-ready records
have identical measured geometry (bounding box + volume), flag for manual
review. They are not automatically dropped — if they differ in instruction
or IR they may both be kept, but the decision must be logged.

**R10.4** Any residual duplicates found in R10.1–R10.3 must be resolved
(the lower-priority duplicate removed) before the qlora_v2 dataset is
assembled. Do not weaken any leakage rule to manufacture a passing report.

---

### R11 — Final qlora_v2 dataset assembly

**R11.1** Create `data/qlora_v2/` containing:
- `train.jsonl`
- `validation.jsonl`
- `manifest.json`

**R11.2** Every record in `data/qlora_v2/` must contain all of:
- `instruction` — natural-language CAD instruction (non-empty string)
- `parameters` — dict with at least one concrete numeric value
- `CAD_IR` — the full operations list from the expanded_v2 record
- `CAD_PLAN` — the `cad_plan` step list from the expanded_v2 record
- `FREECAD_CODE` — the validated FreeCAD Python string
- `expected_geometry` — measured geometry dict with no "unknown" values
- `validation_result` — `"FREECAD_EXECUTED_GEOMETRY_VALIDATED"`

**R11.3** No record in `data/qlora_v2/` may have:
- `FREECAD_CODE = "unknown"` or absent
- `validation_result` set to anything other than
  `"FREECAD_EXECUTED_GEOMETRY_VALIDATED"`
- `expected_geometry` containing any `"unknown"` value

**R11.4** The `manifest.json` must record:
- `created_at` (ISO 8601 timestamp)
- `train_count`, `validation_count`, `total_count`
- `executable_count` (must equal `total_count`)
- `validated_count` (must equal `total_count`)
- `benchmark_leakage` (must be 0)
- `duplicate_count` (must be 0)
- `coverage_pct` (must be 100.0)
- `source_expanded_v2_counts` — how many came from each split of expanded_v2
- `blocked_count` — how many records went to `data/coverage_blocked/`
- `qlora_dataset_ready` — boolean, true only when all conditions are met

**R11.5** The train/validation split ratio in `data/qlora_v2/` must
approximate 90/10. If the validated record count is small, a minimum of
10 validation records is required.

---

### R12 — Final validation report

**R12.1** Execute every record in `data/qlora_v2/` through headless FreeCAD
a second time (independent of the generation-time validation) to confirm
the dataset is internally consistent and the code has not been corrupted
during serialization.

**R12.2** Write:
- `reports/final_training_dataset_validation.json` — machine-readable
- `reports/final_training_dataset_validation.md` — human-readable

Both must contain:
- total records
- train records
- validation records
- executable records (must equal total)
- validated records (must equal total)
- coverage percentage (must be 100.0)
- duplicate count (must be 0)
- benchmark leakage count (must be 0)
- FreeCAD execution failures
- geometry validation failures
- unsupported operation types and counts
- missing parameter records and counts
- `QLORA_DATASET_READY` = TRUE or FALSE with rationale

**R12.3** `QLORA_DATASET_READY = TRUE` is printed **only** when all of the
following are simultaneously true:
- `executable_count == total_count`
- `validated_count == total_count`
- `benchmark_leakage == 0`
- `duplicate_count == 0`
- `freecad_failures == 0`
- `geometry_failures == 0`

Otherwise, `QLORA_DATASET_READY = FALSE` is printed with a specific list
of the failing conditions.

---

### R13 — QLoRA notebook (gated)

The Kaggle QLoRA training notebook is prepared **only** after
`QLORA_DATASET_READY = TRUE` is confirmed. No training job is submitted
and no GPU quota is consumed until R12.3 is satisfied.

---

## Non-requirements / explicit exclusions

- Do **not** modify `data/benchmark_v2/` in any way
- Do **not** invent parameter values (no random fills, no "reasonable
  defaults" for missing dimensions)
- Do **not** use LLM output as FreeCAD code (all code comes from the
  deterministic generator only)
- Do **not** copy benchmark examples into training
- Do **not** weaken any leakage detection rule
- Do **not** start GPU training before R12.3 is satisfied
- Do **not** count `NEEDS_CLARIFICATION` records as part of the 100% target
- Do **not** silently drop records — every record disposition must be logged

---

## Success condition

```
QLORA_DATASET_READY = TRUE

when:
  executable_code_records == total_qlora_records     (100%)
  validated_freecad_code_records == total_qlora_records (100%)
  benchmark_leakage == 0
  duplicate_count == 0
  final_dataset_validation == PASS
```

If honest execution of these requirements cannot achieve 100%, the final
report must state:
- exact count of records in `data/coverage_blocked/`
- exact reasons why each blocked record cannot be completed
- whether the shortfall is due to missing source data, unsupported ops,
  or fundamentally incorrect IR

`QLORA_DATASET_READY = FALSE` is the correct output in that case.
