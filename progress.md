# Progress Log — Phase 10A

## Session 1 (2026-08-20)
- Explored repo: expanded_v2 (588 records), generator, validated_cad package,
  FreeCAD 1.1.1 headless confirmed working.
- Existing compile-level inventory: A=146, B=33, C=409.
- Existing design/spec docs reviewed (phase10a-design.md, phase-10a-qlora-coverage.md).

## Session 2 (2026-08-20)
- Source recovery strategy: expanded_v2 records lost sketch geometry during
  ingestion; re-parsing the real library .FCStd files recovers it legitimately.
- Library files downloadable via curl (urllib fails WinError 10054); tree in
  fclib_tree.json (3201 parts, sha/size/url).
- Fixed sketch-injection naming bug in generators/sketch_geometry.py; audit
  now A=154, B=86, C=336, D=12, max_pct 40.82% (reports/executable_coverage_v2).
- scripts/phase10a_reparse.py: download+re-parse 307/313 sketch-blocked target
  records -> data/reparsed_cache.jsonl (0 parse failures, 6 no source). Files
  cached sha-keyed in data/reparsed_fcstd/ (~171 MB, 304 files).
- Parser: ArcOfCircle now captures start_angle/end_angle; _NUMERIC_TYPES extended
  (PropertyQuantity/Constraint/Area/Volume).
- example_learning: Part::Extrusion -> add_pad; _DIM_ARGS add_pad reads
  Length/LengthFwd.
- Generator: parametric-arc emission; connectivity-based _geometry_closed (per
  component, so multi-loop sketches count as closed); _partition_edges builds one
  wire+face per connected loop and a Part.Compound when several; skips
  construction/point entities; _num returns default on None.
- scripts/phase10a_patch_cache.py (FreeCAD python): recovers Part::Extrusion
  pad lengths from the real Dir vector (143 lengths patched; LengthFwd/Rev are
  computed props not persisted in Document.xml).
- Compile-level on the 307 re-parsed records: 106 -> 126 -> 135 -> 167 -> 181
  (59.0%). Combined with A=154: 335/588 records compile (57.0%).
- Remaining blockers: boolean operands (cut/fuse < 2, ~24), open profile
  (remaining ~35), no solid created yet (8), unsupported ops
  (add_multitransform/draft/groove/thickness ~25), add_hole depth (6), bspline
  entities, no_profile_ref (10).

## Session 3 (2026-08-28) — Final verified dataset (100% pass, 0 errors)
- Audit found expanded_v3 validation_result strings unreliable (469 claimed
  geometry-validated; real execution showed only 177). Root training file
  celidusai_ir_training.jsonl mixed unverified sources + 26 dup instructions.
- Fixed src/validated_cad/constraints.py crash: placement="unknown" (str)
  in 2673 ops broke ConstraintValidator (now guarded via isinstance).
- scripts/final_verify.py: fresh headless re-execution of all 588 generated
  records + full gate (execution, shape, GeometryValidator WITH record,
  ConstraintValidator). Result: 430 pass; 62 invalid_shape, 41
  geometry_failed, 40 execution_failed, 15 constraint_failed.
- scripts/final_assemble.py: benchmark leakage 0; removed 15 true
  duplicates (params-only matches across distinct parts kept - verified
  different geometry/ops/instructions). Splits: train 378 / val 23 / test 14.
- scripts/final_fix_mismatch.py: 12 records had code from an older generator
  version; recompiled with current compiler, re-executed, all 12 pass.
  Now 415/415 recompile byte-identical to validated code.
- Rewrote scripts/export_ir_training.py to source ONLY data/final_verified
  (dropped stale 30-op limit that excluded 47 verified complex parts).
  celidusai_ir_training.jsonl = 415 examples, 6.58 MB.
- scripts/final_sft_audit.py: end-to-end audit of the exported SFT file:
  parse assistant IR -> compile -> execute -> validate = 415/415 (100.00%),
  0 errors. Report: reports/final_verified_report.md.
- Cleanup: all unverified/superseded/debug data moved (not deleted) to
  data/_archive_unverified/ (60 MB) with README. data/ now holds only
  final_verified, benchmark_v2, and regeneration sources. kaggle_upload/
  updated with the verified 415-example celidusai_ir_training.jsonl.