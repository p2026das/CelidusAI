# CelidusAI Data/Compiler Pipeline — Final Summary

Status: all phases complete. 89/89 tests pass. Reports and datasets regenerated and
verified end-to-end.

## Delivered artifacts

| Artifact | Location |
|---|---|
| Cleaned, classified, validated training set | `data/expanded_v2/{train,validation,test}.jsonl` (588 records) |
| Novel evaluation benchmark | `data/benchmark_v2/test.jsonl` (185 records) |
| Extended JSON schema | `schemas/cad_schema.json` |
| Extended FreeCAD generator (18 op families, backward-compatible) | `generators/freecad_generator.py` |
| Pipeline scripts | `scripts/{validate_ops,leakage_audit,classify_expanded,assemble_expanded_v2,qlora_readiness,generate_benchmark_v2,validate_benchmark_v2}.py` |
| Reports | `reports/*.{json,md}` |

## Validation, executed in real headless FreeCAD 1.1.1

- **Operation harness**: 41/41 cases PASS (`freecad_operation_validation.md`) covering
  sketch (6), pad, pocket, revolve, loft, sweep, hole, fillet, chamfer, linear/polar
  pattern, mirror, fuse/cut/common(+many), placement.
- **benchmark_v2**: 185/186 candidates measured; the single failure
  (`benchmark_c_pad_fillet_003`) is an OCC edge case (fillet radius = half plate
  thickness) and was dropped honestly — never passed off as valid.
- **expanded_v2**: 131 A-class records re-executed headlessly and carry measured
  geometry; schema conformance 0 failures; residual duplicate categories 0.

## Data quality

- Leakage audit found 89 contaminated records (train −72, validation −16, test −1),
  including the confirmed round-table trio (`user_build_7`, `user_build_29` →
  `user_build_368`). Zero code-bearing records were lost.
- benchmark_v2 has 0 instruction and 0 op+param-sequence collisions against the
  training set; TEST-A/B/C cover parameter generalization, composition and operation
  families with no part-name collisions.

## Classification (Phase G) and difficulty (Phase I/J)

- A (directly trainable, measured geometry): **131**  — B (trainable after
  transformation: supported ops, missing dims, never invented): **378** — C (CAD
  knowledge only, unsupported op types / build123d): **79** — D (invalid): **0**.
- Train difficulty mix: L1 26, L2 30, L3 7, L4 72, L5 178, L6 212 (+2 unclassified).

## QLoRA readiness (Phase M)

- Max combined instruction+output length across every split: **1,623 tokens** — fits
  the 2,048 sequence budget with margin.
- Train code coverage 17.5% (92/527) with measured-geometry examples.

## Reproducing

```powershell
# 1. generator operation validation (FreeCAD python)
& "D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\bin\python.exe" scripts\freecad_validate_ops.py

# 2. leakage audit
python scripts\leakage_audit.py

# 3. classification (FreeCAD python)
& "D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\bin\python.exe" scripts\classify_expanded.py

# 4. assemble expanded_v2 + report
python scripts\assemble_expanded_v2.py

# 5. benchmark_v2 build + measure (FreeCAD python)
python scripts\generate_benchmark_v2.py
& "D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\bin\python.exe" scripts\validate_benchmark_v2.py

# 6. QLoRA readiness
python scripts\qlora_readiness.py

# 7. full test suite
python -m pytest tests\ -q
```

The original benchmark files (`data/train|validation|test.jsonl`) are untouched and
byte-identical regeneration is asserted by the test suite.