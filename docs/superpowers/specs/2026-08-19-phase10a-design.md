# Phase 10A Design — 100% Executable FreeCAD Training Coverage

## Context

The `data/expanded_v2/` dataset has 588 records.  132 (22.4%) carry real
FreeCAD code; 456 carry `freecad_code = "unknown"`.  The goal is to produce
`data/qlora_v2/` where every record has executed-and-validated FreeCAD Python.

Benchmark `data/benchmark_v2/` (185 records) is completely isolated throughout.

FreeCAD 1.1.1 is available headlessly at:
`D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\bin\python.exe`

---

## Root-Cause Analysis (pre-implementation)

Based on static analysis of all 456 `no_code` records across the three splits:

| Root cause | Approx count | Resolution path |
|---|---|---|
| `missing_sketch_geometry` — sketch op with no `geometry` in `sketches[]` | ~393 | Synthesize closed 2D profile from concrete params (R3) |
| `unsupported_op` — `add_groove`, `add_multitransform`, `add_draft`, `add_text`, `sketch_spline`, etc. | ~42 | Extend generator (R4) or move to `coverage_blocked/` |
| `missing_parameters` — `radius=None`, `length=None`, etc. | ~10 | `NEEDS_CLARIFICATION` → `coverage_blocked/` (R5) |
| `degenerate_boolean` — `booleans=[]` on cut/fuse op | ~7 | Infer operands from prior solids (R6) |
| `unknown_other` | ~4 | Individual inspection |

The vast majority (~84%) are recoverable via sketch geometry synthesis.

---

## Architecture

### New scripts / modules to create

```
scripts/
  phase10a_audit.py          # R1: coverage audit, writes code_coverage_before.*
  phase10a_generate.py       # R3-R9: code generation + FreeCAD validation loop
  phase10a_assemble.py       # R10-R11: quality checks + qlora_v2 assembly
  phase10a_final_validate.py # R12: second-pass FreeCAD execution + final report

generators/
  sketch_geometry.py         # R3: 2D profile coordinate synthesis
  freecad_generator.py       # R4: extended with new op handlers (in-place)

data/
  coverage_blocked/          # R5, R6, R9: unresolvable records
  qlora_v2/                  # R11: final training dataset
    train.jsonl
    validation.jsonl
    manifest.json

reports/
  code_coverage_before.json  # R1
  code_coverage_before.md    # R1
  code_coverage_after.json   # post-generation state
  code_coverage_after.md
  final_training_dataset_validation.json  # R12
  final_training_dataset_validation.md    # R12
```

---

## Module design

### `generators/sketch_geometry.py`

Single public function:

```python
def synthesize_sketch_geometry(record: dict, op: dict) -> list[dict]:
    """
    Given an IR record and one of its sketch-type operations, return a list
    of geometry entries suitable for injection into record['sketches'].

    Supported op types: sketch_rectangle, sketch_circle, sketch_slot.
    For a generic 'sketch' op, returns [] (cannot synthesize without coords).

    Raises UnsupportedOperation if the required parameters are not present
    and numeric in record['parameters'].
    """
```

Coordinate conventions (identical to what the generator expects):
- `sketch_rectangle`: 4 LineSegment entries, closed, XY-plane, centered at
  origin. Corner points: `(±L/2, ±W/2, 0)`.
  Requires: `record['parameters']['length']` and `record['parameters']['width']`
  (both concrete floats).
- `sketch_circle`: 1 Circle entry.
  Requires: `record['parameters']['radius']` (concrete float).
- `sketch_slot`: 1 Slot entry (two semicircles + two lines).
  Requires: `record['parameters']['slot_length']` and
  `record['parameters']['slot_width']` (both concrete floats).

The output format mirrors what `freecad_generator._sketch_from_record()` reads:

```python
[{
  "name": "<op['name'] or op['type']>",
  "plane": "XY",
  "geometry": [
    {"type": "LineSegment", "start": [x1,y1,0], "end": [x2,y2,0]},
    ...
  ]
}]
```

### `scripts/phase10a_audit.py`

Standalone script, no side effects.

```
usage: python scripts/phase10a_audit.py
output: reports/code_coverage_before.{json,md}
```

Algorithm:
1. Load all three splits from `data/expanded_v2/`.
2. For each record, determine `has_code` or `no_code`.
3. For each `no_code` record, call `_classify_root_cause(record)`:
   - Try `generate(record)` in a try/except. If it raises
     `UnsupportedOperation(msg)`:
     - If op type is not in the generator's known set → `unsupported_op`
     - If "non-numeric parameter" in msg → `missing_parameters`
     - If "closed profile" in msg → `missing_sketch_geometry`
     - Else → `unknown_other`
   - If no exception but `freecad_code` is `"unknown"` → `missing_sketch_geometry`
     (this catches records the generator refuses before reaching the op)
   - After sketches are examined: if `booleans=[]` on a boolean op →
     `degenerate_boolean`
4. Aggregate counts by root cause, op type, source kind, classification,
   difficulty, design family.
5. Write `reports/code_coverage_before.json` and
   `reports/code_coverage_before.md`.

### `scripts/phase10a_generate.py`

The main generation + validation pipeline.

```
usage: python scripts/phase10a_generate.py [--dry-run] [--limit N]
output:
  data/coverage_blocked/<part>.json  (blocked records)
  reports/code_coverage_after.json
  reports/code_coverage_after.md
  in-memory: list of (record, generated_code, measured_geometry) tuples
  (written to disk by phase10a_assemble.py)
```

Algorithm per record (all `no_code` records from `expanded_v2` train+val
splits, ordered by root-cause: `missing_sketch_geometry` first,
`degenerate_boolean` second, `missing_parameters` last):

```
1. Determine root cause (same logic as audit, cached from phase10a_audit.py)
2. If missing_parameters: move to coverage_blocked/; continue
3. If unsupported_op with no workaround: log + continue
4. If missing_sketch_geometry:
   a. Call sketch_geometry.synthesize_sketch_geometry(record, op)
   b. If UnsupportedOperation: classify NEEDS_CLARIFICATION; move to
      coverage_blocked/; continue
   c. Inject returned geometry into a working copy of the record
      (do not modify expanded_v2 on disk)
5. If degenerate_boolean:
   a. Attempt operand inference from prior solids in op list
   b. If unresolvable: NEEDS_CLARIFICATION; coverage_blocked/
   c. Inject inferred booleans into working copy
6. Call generate(working_copy)
   a. If UnsupportedOperation: classify; coverage_blocked/; continue
7. Validate with FreeCAD (attempt loop, max 3):
   a. execute_and_measure(code)
   b. If ok and all geometry checks pass: mark training-ready
   c. Else: classify failure; attempt repair; retry
   d. After 3 failures: coverage_blocked/
8. On success: store (working_copy_with_code, measured_geometry)
```

### `scripts/phase10a_assemble.py`

Assembles `data/qlora_v2/` from the validated set.

```
usage: python scripts/phase10a_assemble.py
prerequisites: phase10a_generate.py must have run and produced its output
output:
  data/qlora_v2/train.jsonl
  data/qlora_v2/validation.jsonl
  data/qlora_v2/manifest.json
```

Algorithm:
1. Load all training-ready records from phase10a_generate output.
2. Add the 132 existing `has_code` records from `expanded_v2` (already
   validated in previous phases — re-run FreeCAD on each to confirm).
3. Run `leakage_checker.check_splits()` across train + validation.
4. Run benchmark leakage check against `data/benchmark_v2/test.jsonl`.
5. Remove any duplicates (dedup policy: keep lower-index, log removed).
6. Split into train/validation at ~90/10 with minimum 10 validation records.
7. Build each output record in the required qlora_v2 schema:
   ```json
   {
     "instruction": "...",
     "parameters": {...},
     "CAD_IR": [...],
     "CAD_PLAN": [...],
     "FREECAD_CODE": "...",
     "expected_geometry": {...},
     "validation_result": "FREECAD_EXECUTED_GEOMETRY_VALIDATED"
   }
   ```
8. Write jsonl files.
9. Write manifest.json.

### `scripts/phase10a_final_validate.py`

Re-runs FreeCAD on every record in `data/qlora_v2/` from the written JSONL
files (independent execution from the generated-code cache) to confirm
no serialization corruption occurred.

```
usage: python scripts/phase10a_final_validate.py
output:
  reports/final_training_dataset_validation.json
  reports/final_training_dataset_validation.md
  (prints QLORA_DATASET_READY = TRUE|FALSE)
```

---

## Generator extension plan (`generators/freecad_generator.py`)

Based on the root-cause breakdown, the generator already supports the
operations needed by the vast majority of B-class records. Extensions needed:

| Op type | Current status | Action |
|---|---|---|
| `sketch_rectangle` | Supported | Verify sketch injection path works |
| `sketch_circle` | Supported | Verify sketch injection path works |
| `sketch_slot` | Supported | Verify |
| `add_pad`, `add_pocket`, `add_revolve` | Supported | Profile resolution — verify it reads injected `sketches[]` entries |
| `add_fillet`, `add_chamfer` | Supported | Verify edge-list parameter accepted |
| `add_linear_pattern`, `add_polar_pattern` | Supported | Verify |
| `mirror_object` | Supported | Verify |
| `sketch_regular_polygon` | Not supported | New handler (if > 3 records) |
| `add_groove` | Not supported | New handler (if > 5 records) |
| `add_thickness` | Not supported | New handler (if > 3 records) |
| `add_multitransform` | Not supported | Likely insufficient records; classify blocked |
| `add_draft` | Not supported | Classify blocked |
| `add_text` | Not supported | Classify blocked (not geometry-bearing for training) |
| `sketch_spline` | Not supported | Classify blocked (no coordinate data in IR) |

---

## Data-flow diagram

```
data/expanded_v2/
  ├── train.jsonl (527)        ─┐
  ├── validation.jsonl (33)     ├─ phase10a_audit.py ──→ reports/code_coverage_before.*
  └── test.jsonl (28)          ─┘
                                          │
                                          ▼
                               phase10a_generate.py
                                ├── sketch_geometry.py (profile synthesis)
                                ├── freecad_generator.generate() (code generation)
                                └── executor.execute_and_measure() (FreeCAD validation)
                                          │
                            ┌─────────────┴────────────┐
                            ▼                          ▼
                    training-ready set          data/coverage_blocked/
                    (code + measured geo)       (NEEDS_CLARIFICATION,
                                                unsupported_op, repair failures)
                            │
                            ▼
                   phase10a_assemble.py
                   ├── leakage_checker (intra-split + cross-split)
                   ├── benchmark leakage check (data/benchmark_v2/)
                   └── qlora_v2 schema mapping
                            │
                            ▼
                   data/qlora_v2/
                   ├── train.jsonl
                   ├── validation.jsonl
                   └── manifest.json
                            │
                            ▼
                   phase10a_final_validate.py (second FreeCAD pass)
                            │
                            ▼
                   reports/final_training_dataset_validation.*
                   QLORA_DATASET_READY = TRUE | FALSE
```

---

## FreeCAD execution environment

All FreeCAD execution uses the subprocess approach already established in
`src/validated_cad/executor.py`. The generated code is passed as a string
to `exec()` inside the FreeCAD Python environment. No new subprocess wrapper
is needed.

Parallelism: FreeCAD Python is not thread-safe. Generation + validation runs
sequentially per record. Estimated throughput: ~2–5 records/minute. Expected
total time for 456 records: 1.5–4 hours.

---

## Risk register

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Sketch parameter not in `record['parameters']` but only in `operations[].parameters` | Medium | Some synthesis fails | Check `op['parameters']` as fallback before `record['parameters']` |
| FreeCAD geometry invalid for thin-wall or near-zero extrusion | Medium | Repair loop triggers | Catch in step 7c; classify `parameter_problem` |
| Sketch profile plane mismatch (XZ vs XY) for revolve | Low | Revolve solid wrong orientation | Default to XZ for revolve profiles when `add_revolve` follows |
| Benchmark leakage introduced by new code | Very Low | Must exclude contaminated records | R10.2 hard check with zero-tolerance |
| ~42 unsupported-op records drag coverage below 100% | Certain | Coverage < 100% if included | Move to `coverage_blocked/`; 100% target applies to `qlora_v2` only, not to all of `expanded_v2` |
