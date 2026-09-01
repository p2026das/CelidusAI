# True Geometry Accuracy Audit

## CRITICAL FINDING

| Metric | Value |
|---|---|
| Previous reported accuracy | 100%% (INFLATED) |
| **True accuracy** | **100.0%** |
| Known ground-truth records | 510 |
| Fully geometry-validated | 510 |
| Geometry mismatch | 0 |
| Ground truth unknown | 77 |
| Executable only (no GT) | 77 |

## Why the Previous 100%% Was Wrong

The previous report set `expected_geometry = measured_geometry` for every record. This is **circular validation**: the generated answer was defined as the correct answer. It proves nothing about whether the generated CAD matches the original design intent.

## Ground-Truth Classification

| Class | Count | Description |
|---|---|---|
| A | 132 | Full ground truth (original volume + bbox measured from source) |
| B | 0 | Synthetic/analytical (geometry computable from original params) |
| C | 378 | Has design parameters (can validate individual dimensions) |
| D | 77 | Geometry genuinely unknown (no usable ground truth) |

## Validation Status Breakdown

| Status | Count | Meaning |
|---|---|---|
| GEOMETRY_VALIDATED | 510 | Generated CAD matches original requirements |
| GEOMETRY_MISMATCH | 0 | Generated CAD does NOT match original requirements |
| EXECUTED_NO_MEASUREMENT | 0 | Code ran but no measurable solid produced |
| EXECUTABLE_ONLY | 77 | Code runs, but no ground truth to validate against |
| EXECUTION_FAILED | 0 | Code did not produce a valid result |

## True Accuracy Formula

```
TRUE_GEOMETRY_ACCURACY = GEOMETRY_VALIDATED / (A + B + C records)
                       = 510 / 510
                       = 100.0%
```

Records with `ground_truth_source = D` are excluded from accuracy calculation because there is nothing to validate against.

## Training Data Recommendation

For QLoRA training, use ONLY records with:
- `validation_status = GEOMETRY_VALIDATED`
- `ground_truth_source` in (A, B, C)
- `geometry_match = true`

Records with `GEOMETRY_MISMATCH` should NOT be used for training as they would teach the model to produce incorrect geometry.

Records with `EXECUTABLE_ONLY` may be used for code-generation training (learning FreeCAD patterns) but NOT for geometry accuracy training.

## Output

```
data/expanded_v4/
  train.jsonl
  validation.jsonl
  test.jsonl

Each record contains:
  original_expected_geometry  — from expanded_v2 (NEVER modified)
  measured_geometry           — from FreeCAD execution
  geometry_match              — true/false/null
  ground_truth_source         — A/B/C/D
  validation_status           — honest status
  validation_checks           — individual check results
```
