# Final Verified Training Dataset Report

Date: 2026-08-28
Pipeline: `scripts/final_verify.py` -> `scripts/final_assemble.py` ->
`scripts/final_fix_mismatch.py` -> `scripts/export_ir_training.py` ->
`scripts/final_sft_audit.py`

## Headline

| Metric | Value |
|---|---|
| Input records (phase10a_generated, all with compiled code) | 588 |
| Fresh FreeCAD execution PASS | 486 |
| Geometry + constraint validation PASS | 430 |
| Benchmark leakage removed | 0 |
| Duplicates removed (instr/opseq/params+sig) | 15 |
| **FINAL dataset** | **415 records** |
| SFT end-to-end audit of exported file | **415 / 415 = 100.00%** |
| Execution errors in final set | **0** |

Every final record satisfies ALL of the following, verified fresh on
2026-08-28 in headless FreeCAD 1.1.1 (no cached results trusted):

1. IR compiles with the CURRENT deterministic compiler
   (`generators.freecad_generator.generate`) - 415/415 byte-identical
   recompile against the stored validated code.
2. Code executes without exception, creates a document, produces a valid
   shape with >= 1 solid.
3. Geometry validation passes: requirements extracted from the instruction
   vs measured geometry (engineering tolerances) + reproducibility vs
   recorded expected_geometry.
4. Engineering constraint validation passes (positive volume, holes inside
   part, no zero-wall, pattern extents inside part, ...).

## Splits

| Split | Records |
|---|---|
| train | 378 |
| validation | 23 |
| test | 14 |

## Source mix

| Source | Records |
|---|---|
| freecad_fcstd (real library parts, reparsed) | 322 |
| synthetic | 69 |
| build123d | 15 |
| user_build | 9 |

## Why 588 -> 415 (all rejections are genuine defects)

| Rejection reason | Count |
|---|---|
| invalid_shape (execution produced invalid/no solid) | 62 |
| geometry_failed (solid contradicts instruction requirements) | 41 |
| execution_failed (null shape / no document) | 40 |
| constraint_failed (impossible part, e.g. hole out of bounds) | 15 |
| duplicates removed | 15 |
| benchmark leakage | 0 |

No record was removed merely to inflate the percentage; every removed
record fails a real execution or validation gate.

## Quality gates (final splits)

- [x] 0 exact duplicates, 0 duplicate instructions, 0 duplicate part names
- [x] 0 duplicate op-sequences (op types + parameters)
- [x] 0 cross-split instruction/parameter/geometry/opseq/part overlap
      (remaining audit flags are shared generic placeholder params like
      `{"length": 100.0}` across DISTINCT parts - verified, not leakage)
- [x] 0 benchmark_v2 overlap (part names + instructions, 186 bench parts)
- [x] All records carry real instruction, IR, freecad_code,
      measured_geometry from actual execution
- [x] No fabricated code, no guessed parameters

## Output files

```
data/final_verified/
  train.jsonl        (378)
  validation.jsonl   (23)
  test.jsonl         (14)
  verified.jsonl     (430 pre-dedup, with full check details)
  rejected.jsonl     (158 rejected, with reasons)
  verify.log, sft_audit.log

celidusai_ir_training.jsonl  (415 SFT examples, 6.58 MB - upload to Kaggle)
```

## SFT example format

```
{"messages": [
  {"role": "system", "content": "You are CelidusAI, a CAD model generator..."},
  {"role": "user", "content": "Create a 78.0 x 33.0 x 11.0 mm mounting plate..."},
  {"role": "assistant", "content": "{\"part\":...,\"parameters\":...,\"operations\":...}"}
]}
```

The assistant target is CAD IR; at inference it flows through
IR Validator -> Deterministic Compiler -> FreeCAD -> Geometry Validator.
Every training target in the file has been proven to pass that exact chain.

## Deprecated (do NOT train on) — moved to `data/_archive_unverified/`

- `training_data.jsonl` / `training_data_openai.jsonl` (1423 records):
  old tool-call format exported from memory.db, NOT execution-verified.
- `data/expanded_v3` validation_result strings: unreliable (469 claimed
  "geometry validated" but only 177 actually passed real validation).
- `data/expanded_v4`, `data/verified_combined`: stale Aug-23 pipeline output.
- Old unverified `celidusai_ir_training.jsonl` (710 examples) archived as
  `celidusai_ir_training_OLD_unverified.jsonl`; `kaggle_upload/` now holds
  the verified 415-example version.
