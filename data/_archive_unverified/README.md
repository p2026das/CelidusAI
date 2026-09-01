# Archived Unverified / Superseded Data (moved 2026-08-28)

Nothing in this folder is used for training. Everything here is either
unverified, superseded by `data/final_verified/`, or debug/intermediate
artifacts. Kept only for provenance — safe to delete if space is needed.

## The ONLY training data (outside this folder)

- `data/final_verified/{train,validation,test}.jsonl` — 415 records,
  100% executed + geometry-validated + constraint-validated in headless
  FreeCAD 1.1.1, 0 errors (see `reports/final_verified_report.md`)
- `celidusai_ir_training.jsonl` (repo root) — 415 SFT examples exported
  from final_verified; upload this to Kaggle
- `data/benchmark_v2/` — evaluation benchmark (never modify, never train on)

## Source data kept for regeneration (outside this folder)

- `data/expanded_v2/` — original 588-record dataset
- `data/phase10a_generated.jsonl` — generated code for all 588
  (input to scripts/final_verify.py)
- `data/reparsed_cache.jsonl` + `data/reparsed_fcstd/` — reparsed FCStd
  geometry (~224 MB)
- `data/{train,validation,test}.jsonl` — original curated sets
- `data/build123d_clean/`, `data/cadquery_clean/` — small verified sources

## What is archived here

| Item | Why archived |
|---|---|
| expanded_v3/ | validation_result strings unreliable (469 claimed validated, 177 true) |
| expanded_v4/, verified_combined/, expanded_clean*/, expanded_proven/, expanded/, coverage_blocked/ | superseded by final_verified |
| validated_cad_outputs/, audit/ | intermediate/failed audit outputs (1-byte files) |
| phase10a_executed/merged/validated.jsonl | intermediate results, superseded by final_verified/verified.jsonl + rejected.jsonl |
| root_files/training_data*.jsonl | old tool-call format from memory.db, NOT execution-verified |
| root_files/celidusai_ir_training_OLD_unverified.jsonl | previous export mixed unverified sources (710 examples, 26 dup instructions) |
| root_files/_dbg*, _tmp*, _test*, _debug* | debug scratch files |
| *.log, verify_output.txt, reparse_log*.txt, kaggle_log.txt | old run logs |
