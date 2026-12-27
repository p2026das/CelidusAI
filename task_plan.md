# Task Plan — Phase 10A: Raise Executable FreeCAD Training Coverage to 85-100%

## Goal
Produce `data/expanded_v3/` where >=85% of records are REAL, EXECUTABLE,
FreeCAD-VALIDATED training data (Natural Language -> CAD IR -> FreeCAD Code).
No QLoRA training yet. benchmark_v2 must remain fully isolated.

## Current state (verified)
- `data/expanded_v2/` = 588 records (train 527, validation 33, test 28)
- FreeCAD headless works via FreeCAD's bundled Python (`FREECAD_PYTHON`/`FREECAD_EXE`)
- `generators/freecad_generator.py` — deterministic IR->FreeCAD generator
- `src/validated_cad/` — executor, geometry_validator, requirements, tolerances,
  compiler, repair, ir_validator (all runnable under FreeCAD python)
- Existing classification reports: reports/executable_coverage_v2.{json,md}
  (A=146, B=33, C=409) — compile-level only, needs real execution
- Existing design docs: docs/superpowers/specs/2026-08-19-phase10a-design.md,
  .kiro/specs/phase-10a-qlora-coverage.md

## Success criterion
- expanded_v3 executable+validated coverage >= 85% (target 95%+, chase 100%)
- 0 benchmark leakage, 0 duplicates, no weakened validation
- No fabricated FreeCAD code; only executed code counts

## Phases
- [ ] Phase 1: Inventory & classification audit of expanded_v2 (all 588)
- [ ] Phase 2: Extended generator (sketch synthesis + missing op handlers)
- [ ] Phase 3: Deterministic code generation for all eligible B/C records
- [ ] Phase 4: Real headless FreeCAD execution + measurement
- [ ] Phase 5: Geometry validation vs expected geometry (engineering tolerances)
- [ ] Phase 6: Automatic repair loop (max 3 attempts per record)
- [ ] Phase 7: Assemble data/expanded_v3 (train/validation/test), no benchmark leakage
- [ ] Phase 8: Quality gate (schema, duplicates, leakage, deterministic regen, exec)
- [ ] Phase 9: Final reports (coverage, operation coverage, non-generatable roadmap)

## Hard rules
- Never modify data/benchmark_v2/
- Never fabricate FreeCAD code; unexecuted code never counted
- Never invent parameter values (missing params -> blocked, not guessed)
- No LLM-invented arbitrary code where deterministic generation is possible
- Do not remove difficult records merely to inflate the percentage

## Next step
Phase 1: write and run the expanded_v3 audit (classification + root-cause),
informed by existing build_v3_inventory.py but driven by actual generator behavior.