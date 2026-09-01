# Independent Audit — CelidusAI Text-to-CAD Pipeline

Date: 2026-08-18. Every number below was recomputed from the actual repository
and `~/.celidusai/memory.db` during this audit. No prior report was trusted
without verification. No training, no Kaggle GPU, no data modified.

## 1. Executive summary

The Phase-1 deliverables exist and mostly hold up under independent verification:

- The **100-example benchmark dataset is real, reproducible, and validated**:
  70/20/10 split, zero malformed/missing/duplicate records, byte-identical
  regeneration from seed 42, and **100/100 generated scripts execute in real
  headless FreeCAD** with measured volume and bounding box matching the
  expected geometry (10/10 test examples at 0.0% volume error).
- **74/74 tests pass** (0 failed, 0 skipped, 0 errored).
- The claimed repository counts are real: **3,120 library parts, 3,209 build
  sequences, 40 composite tools, 21 build123d concepts** — all confirmed
  directly in the SQLite memory database.

However, the audit found issues the previous reports did not disclose:

1. **A confirmed train/test leakage in the expanded dataset** (`data/expanded/`,
   the set slated for QLoRA): the test example `user_build_368 "Create a round
   table"` is byte-identical in instruction to two training examples
   (`user_build_7`, `user_build_29`). The prior "zero leaks" claim is **false**
   for the expanded set.
2. **Test-set novelty is limited by design**: in the benchmark, all 10 test
   op-signatures appear in training (same family, different dimensions). The
   test set measures *dimension generalization within 10 known families*, not
   generalization to unseen designs.
3. **Only 17.1% of the expanded set (116/677) carries executable FreeCAD
   code**; 13.9% of training (83/599). A QLoRA run on the expanded set would
   mostly teach IR planning, not validated code generation.
4. The **generator supports only 8 operation types** (primitives + fuse/cut);
   `common` raises `UnsupportedOperation`, and every sketch-based op
   (`add_pad`, `add_hole`, `add_pocket`, `add_revolve`, `add_fillet`,
   `add_chamfer`, `add_loft`, `add_sweep`) raises. The IR schema is open
   (unconstrained string op types), so representability of those ops is
   nominal, not executable.
5. The `data/raw/` and `data/processed/` directories and `data_sources/*`
   are scaffolding (empty/README-only) — the 100-example set is synthetic and
   bypasses the raw→processed ingestion path.

**Decision: NO-GO for QLoRA on the expanded dataset as it stands** (blockers
in section 17). The clean 100-example benchmark alone would support a strictly
scoped code-generation proof-of-concept, but it is not the dataset slated for
training.

## 2. Repository verification

| Item | Status |
|---|---|
| `repository_analysis.md` | exists (14.6 KB) |
| `schemas/cad_schema.json` | exists, valid draft-07 JSON |
| `scripts/parsers/` (registry + freecad, build123d, python_cad) | exists; all 3 parsers import and run |
| `generators/freecad_generator.py` | exists; deterministic; executes in FreeCAD |
| `scripts/generate_dataset.py` | exists; reproduces the dataset byte-identically |
| `scripts/validate_dataset.py` | exists; reports 100 valid / 0 invalid / 0 duplicates |
| `data/train.jsonl`, `data/validation.jsonl`, `data/test.jsonl` | exist; 70/20/10 |
| `data/expanded/{train,validation,test}.jsonl` | exist; 599/49/29 |
| `reports/dataset_report.{json,md}` | exist; numbers match recomputation |
| `reports/dataset_expansion_report.{json,md}` | exist |
| `tests/` (test_parsers, test_learn, test_server, ...) | exist; 74/74 pass |

Unused / duplicated / scaffolding:
- `data/raw/` and `data/processed/` are **empty** — created but never populated.
- `data_sources/{freecad,build123d,custom}/` contain only READMEs; no source
  files are ingested there (library data lives in `~/.celidusai/memory.db`).
- `.freebuff/verify_dataset.py`, `.freebuff/audit_*` are audit scratch files
  (this audit), not part of the pipeline.

## 3. Dataset verification (100-example benchmark)

Computed from the actual JSONL files:

| Metric | Result |
|---|---|
| Total | 100 |
| Train / Validation / Test | 70 / 20 / 10 |
| Malformed records | 0 |
| Records missing required fields | 0 |
| Empty operations / cad_plan / freecad_code | 0 |
| Design families | 10 (10 each): mounting_plate, flange, shaft, pipe, hollow_box, dumbbell, table, bracket, cone, washer |
| Source distribution | 100 synthetic |

## 4. Duplicate / leakage verification

Benchmark (data/train|validation|test.jsonl):
- Exact-duplicate records: **0**
- Duplicate instructions: **0**
- Duplicate parameter sets: **0**
- Duplicate expected_geometry: **0**
- Identical (op,param) sequences: **0**
- Cross-split overlap (normalized instruction / params / geometry):
  train∩test = 0, train∩val = 0, val∩test = 0
- **Op-signature overlap**: all 10 test signatures appear in train and in val —
  every family's test example shares its feature recipe with the training
  examples of the same family (different dimensions). This is by design
  (family-balanced splits by variation index), but it means the test set is a
  **dimension-generalization test, not an unseen-task test**.

Expanded dataset (data/expanded, the QLoRA-slated set):
- **Confirmed exact leak**: test `user_build_368 "Create a round table"` ↔
  train `user_build_7` / `user_build_29` (identical instruction, same design).
- Op-signature: 9/19 test recipes also appear in train (includes the 10
  synthetic family tests by design plus user-build overlaps).
- Part names never repeat across splits (0 exact part-name collisions).

## 5. FreeCAD validation

Executed every one of the 100 generated scripts in real headless FreeCAD 1.1.1
(OCC 7.8.1), then measured the produced shape:

| Metric | Result |
|---|---|
| Scripts executed OK | 100/100 |
| Shape present & valid | 100/100 |
| Volume within 1% of expected | 100/100 (test set: 0.0% error) |
| Bounding box within 0.5 mm | 100/100 |
| Overall PASS | **100 / 0 FAIL / 0 ERROR** |

Test examples (10/10 PASS, all with solids=1):

| Part | Exec | Shape | Vol%err | BBox | Result |
|---|---|---|---|---|---|
| mounting_plate_009 | OK | valid | 0.0 | 167×98×6 exact | PASS |
| flange_009 | OK | valid | 0.0 | 144×144×20 exact | PASS |
| shaft_009 | OK | valid | 0.0 | 24×24×121 exact | PASS |
| pipe_009 | OK | valid | 0.0 | 80×80×69 exact | PASS |
| hollow_box_009 | OK | valid | 0.0 | 131×73×60 exact | PASS |
| dumbbell_009 | OK | valid | 0.0 | 126×40×40 exact | PASS |
| table_009 | OK | valid | 0.0 | 169×385×122 exact | PASS |
| bracket_009 | OK | valid | 0.0 | 65×26×123 exact | PASS |
| cone_009 | OK | valid | 0.0 | 20×20×48 exact | PASS |
| washer_009 | OK | valid | 0.0 | 34×34×2 exact | PASS |

Machine-readable results: `reports/independent_validation.{json,md}`.

## 6. CAD IR verification

The schema (`schemas/cad_schema.json`) is an **open schema**: operation `type`
is an unconstrained string and `additionalProperties: true` at both record and
operation level. Consequently it can *nominally* represent every operation in
the audit checklist — primitives, cut, fuse, common, holes, patterns,
transformations, sketches, constraints, extrude, revolve, fillet, chamfer,
loft, sweep, dependencies, feature order — **but only because the vocabulary
is unconstrained**. There is no enumerated op-type list in the schema and no
structural validation that op parameters are consistent with op type.

Representability verdict (honest):
- Represented AND executed by the pipeline: create_box, create_cylinder,
  create_sphere, create_cone, create_torus, cut, fuse, fuse_many.
- Representable in the IR but **UNSUPPORTED by the generator** (raise
  `UnsupportedOperation`): common/common_many, add_pad, add_hole, add_pocket,
  add_revolve, add_fillet, add_chamfer, add_loft, add_sweep, add_polar_pattern,
  add_linear_pattern, mirror_object, sketch ops.
- The 100-example dataset uses only 6 types: create_box, create_cylinder,
  create_sphere, create_cone, cut, fuse_many.

## 7. Generator verification

- **Deterministic**: identical IR → identical output (verified).
- **Never silently drops**: every unsupported type raises
  `UnsupportedOperation` (verified for 7 types including `common`).
- **Executable**: all 100 generated scripts built valid solids in FreeCAD
  (section 5).
- Coordinate handling: placement position honored; rotation used only as the
  cylinder/cone direction axis; defaults to +Z when "unknown" (documented).
- Hardcoded assumptions: primitives only; axis-angle rotation only; expected
  geometry analytic only for primitive-only records (returns None otherwise —
  the dataset generator computes its own expected geometry).
- Parameter mapping: verified correct for all 10 families via FreeCAD
  measurement (0.0% volume error on test set).

## 8. Data-generator verification

- **Reproducible**: re-running `generate_dataset(per_family=10, seed=42)`
  into a temp dir produces byte-identical train/validation/test files.
- Parameter ranges and validity rules verified in source: holes stay inside
  plates (edge margin, `hole_d ≤ min(l,w) − 2·edge − 2`), inner radii < outer,
  wall thickness < half the smallest side, table top sits on legs with no
  overlap, bracket arm overlaps base corner (accounted), dumbbell lens
  intersection formula `4π/3·(R³ − (R²−r²)^1.5)`.
- Analytic volume/bbox formulas verified against FreeCAD measurements (0.0%
  error on test set; all 100 within 1%).
- Deterministic seeded RNG (seed 42, per-family offsets).

## 9. Library parts (claimed 3,120) — verified

- **3,120 rows** confirmed in `example_learnings` (memory.db). 19 categories
  (Mechanical Parts 2,491; Electronics 202; Architectural 107; ...).
- Each row: `file` (library-relative path), `recipe` (ordered feature history
  as op names), `dims` (per-tool parameter values), `category`, `keywords`.
- **545 distinct recipes** — 2,575 rows are recipe-duplicates (e.g. 1,335
  single-op parts, mostly bolt-clearance cylinders).
- **2,090/3,120 (67%) carry dims**. 50-part stratified sample: 37/50 with dims.
- Not stored: placements, sketch geometry, constraints, full dimension sets.
  Many sketch-based parts have only partial dims (e.g. an ISO4762 M6 screw
  stores only `add_pocket.length`), so full parameter recovery is impossible
  from the stored data; those parameters must be marked unknown.
- IR-convertible: yes, as ordered feature sequences (that is what the expanded
  set does). Executable FreeCAD code: only **29 distinct fully-parameterized
  recipes** (~446 rows) are code-generatable with the current generator.
- Verdict: library parts are **B-class** (trainable after transformation);
  they are not, as stored, complete text→code training pairs.

## 10. Build sequences (claimed 3,209) — verified

- **3,209 rows** confirmed in `build_seqs` (columns: id, seq, recipe with
  arguments+resolved values, prompt, created).
- Composition: **3,113 library-learned rows** (redundant with the library
  parts) + **96 user-prompt rows across 39 distinct prompts** (gearbox
  housing ×15, round table ×11, crank shaft ×8, "make it bigger" ×9, flange ×7,
  etc.). Many rows are rebuilds/retries of the same designs.
- Seq length: min 1, median 3, max 266.
- Content: ordered operations with resolved parameters — feature history,
  operations, parameters, and (for user builds) natural-language prompts are
  present. Dependencies and placements are not stored per step.
- Verdict: "build sequence" ≠ "training example". The 96 user-prompt rows are
  the only directly usable text→CAD seeds; the 3,113 library rows duplicate
  the library parts.

## 11. Composite tools (claimed 40) — verified

- **40 rows** confirmed in `learned_tools` (name, definition JSON, times_used,
  created). Each definition contains the composite's op sequence + parameter
  names (e.g. `build_body_circle_pad_hole_feature`).
- They are reusable, parameterized recipes mined from repeated builds; they
  map onto IR operation sequences and are useful as knowledge, but they add no
  geometry beyond the build sequences they were mined from — they are not
  independent training examples.

## 12. build123d (claimed 21 concepts) — verified

- **21 rows** confirmed in `cad_knowledge` (key, keywords, concept text,
  idiom, recipe, dims, source="build123d"). These are concept seeds
  (rectangular_plate, hole_through, extruded_profile, fillet, chamfer, ...).
- The build123d **parser** was exercised on 8 standard build123d snippets:
  Box, Hole, PolarLocations, extrude, fillet, loft, CounterBoreHole, sweep all
  convert to IR operations/patterns correctly (returns a list of records).
  Minor quirk: `fillet` is emitted before the box in op order for one snippet
  (order not source-relative in that case).
- Verdict: build123d contributes **concept knowledge (C-class)**, not
  FreeCAD-executable training examples; the 19 build123d records in the
  expanded train set carry `freecad_code: unknown`.

## 13. Data quality classification

| Class | Benchmark 100 | Expanded 677 |
|---|---|---|
| A — directly trainable (validated code) | **100** | **116** (100 synthetic + 16 upgraded library) |
| B — trainable after transformation | 0 | **542** (library feature histories w/o code) |
| C — CAD knowledge only (build123d) | 0 | **19** |
| D — invalid/unusable | 0 | **0** |

Reports: `reports/data_quality_audit.{json,md}`.

## 14. QLoRA readiness (computed from actual records)

Expanded 677 (the training-slated set):
- train 599 / val 49 / test 29
- Instruction length: mean 118 chars (~30 tokens), max 219 chars (~55 tokens)
- Output (`freecad_code`): mean 108 chars, max 3,956 chars (~989 tokens) —
  the max is a long library record
- Max combined sequence ≈ **~1,050 tokens** → seq length 2048 is safe
- Executable code coverage: train 83/599 (13.9%), val 23/49
- Sources in train: freecad_fcstd 504, synthetic 70, build123d 19, user_build 6
- Difficulty in train: L1 25, L2 31, L3 29, L4 68, L5 192, L6 254

Assessment: the expanded set is large enough in raw count but **not yet
appropriate as the code-generation training set** because ~86% of train has no
executable code and the test set has one confirmed leak.

## 15. Test suite (claimed 74/74) — verified

```
74 passed in 23.49s   (0 failed, 0 skipped, 0 errored)
```

Confirmed by an independent `pytest` run on 2026-08-18.

## 16. Engineering validity

The pipeline validates **code validity, FreeCAD execution validity, geometry
validity (shape/volume/bbox), and dimensional validity** — and nothing more.
No engineering (stress/load/DFM/FEA/CFD) or manufacturing claims are made
anywhere in the dataset or reports. The distinction is correctly maintained;
the audit found no overclaiming.

## 17. GO / NO-GO

**NO-GO** for the first QLoRA experiment on the current expanded dataset.
Exact blockers:

1. **Train/test leakage**: `user_build_368 "Create a round table"` (test) is
   instruction-identical to train examples `user_build_7`/`user_build_29`.
   The prior "zero leakage" claim is false for the expanded set.
2. **Test-set novelty**: 9/19 expanded test recipes (and all 10 benchmark test
   recipes) appear in train — the test measures dimension generalization
   within known families, not unseen tasks.
3. **Code coverage**: only 116/677 (17.1%) examples carry executable FreeCAD
   code; a QLoRA run would mostly learn to emit IR plans with
   `freecad_code: unknown`, with no validation signal for ~83% of training.
4. **Generator coverage**: sketch-based ops (pad/pocket/revolve/hole/fillet/
   pattern) are unexecutable, which is why the 542 B-class library examples
   cannot yet become validated code examples.

The clean 100-example benchmark alone (70 train examples, all validated) could
support a strictly-scoped code-generation PoC, but it is not the set the
expansion pipeline produced for training, and 70 examples is marginal.

## 18. Risks

- Open IR schema (unconstrained op vocabulary) means schema conformance is a
  weak guarantee; op/parameter consistency is enforced only by the generator
  at execution time.
- Library dims are partial; dimensions not stored must stay "unknown" —
  scaling the dataset risks silently turning unknown into invented values.
- `data/raw`/`data/processed` ingestion path is unimplemented; the synthetic
  pipeline bypasses it.
- Reproducibility currently holds only for the seeded synthetic generator, not
  for the memory.db-derived expansion (DB contents change as builds happen).
- P100 (CC 6.0): 4-bit QLoRA is viable, but FP16 only (no bf16), ~10–13 GB of
  16 GB for a 3B model, per the Phase-1 analysis — unchanged by this audit.

## 19. Bottom line

Phase 1's claims that were independently verified: repository structure,
100-example dataset integrity and reproducibility, 100/100 real-FreeCAD
validation, 74/74 tests, and all four memory-db source counts. Claims that
failed verification: "zero leakage" in the expanded dataset (1 exact leak
found) and, implicitly, the readiness of the expanded set for a first QLoRA
run (only ~14% of train has executable code; test set is not genuinely unseen).
