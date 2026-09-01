# Dataset Expansion Report

## Summary

| Metric | Value |
| --- | --- |
| Total usable examples | 677 |
| Train | 599 |
| Validation | 49 |
| Test | 29 |

## Examples by source

| Source | Count |
| --- | --- |
| freecad_fcstd | 533 |
| synthetic | 100 |
| user_build | 25 |
| build123d | 19 |

## Examples by design family

| Family | Count |
| --- | --- |
| Electronics Parts | 155 |
| Mechanical Parts | 112 |
| Electrical Parts | 54 |
| Architectural Parts | 44 |
| Industrial Design | 43 |
| Generic objects | 39 |
| user_builds | 25 |
| Logistics | 24 |
| build123d concepts | 19 |
| HVAC | 14 |
| Medical Parts | 14 |
| mounting_plate | 10 |
| flange | 10 |
| shaft | 10 |
| pipe | 10 |
| hollow_box | 10 |
| dumbbell | 10 |
| table | 10 |
| bracket | 10 |
| cone | 10 |
| washer | 10 |
| Pipes and tubes | 8 |
| Computing | 7 |
| uncategorized | 6 |
| Electro-pneumatic | 4 |
| Sports | 3 |
| DummiesAndSculptures | 2 |
| Robots | 2 |
| Symbols | 1 |
| Topography | 1 |

## Examples by difficulty

| Level | Count |
| --- | --- |
| L1 | 33 |
| L2 | 44 |
| L3 | 34 |
| L4 | 77 |
| L5 | 216 |
| L6 | 273 |

## Quality

| Metric | Value |
| --- | --- |
| Duplicates removed | 2594 |
| Invalid examples | 0 |
| Requiring manual review | 76 |
| % with real FreeCAD validation | 17.1 % |
| % with feature history | 100.0 % |
| % with parameters | 88.8 % |
| % with NL descriptions | 100.0 % |
| % with FreeCAD code | 17.1 % |

## Source audit

| Item | Value |
| --- | --- |
| library_total | 3120 |
| library_with_dims | 2090 |
| library_convertible | 3111 |
| library_unique_recipes | 531 |
| library_recipes_total | 3120 |
| user_builds_total | 82 |
| user_builds_convertible | 64 |
| composite_tools | 40 |
| build123d_concepts | 21 |

## Training recommendation (P100 16 GB)

**Verdict:** HOLD - not enough validated code-bearing examples yet; prioritize FreeCAD-validating the library subset before spending GPU time

| Setting | Value |
| --- | --- |
| base_model | Qwen2.5-3B-Instruct (4-bit QLoRA, FP16 - Pascal has no bf16; fallback 1.5B for faster iteration) |
| max_seq_length | 1024 |
| per_device_batch_size | 2 |
| gradient_accumulation_steps | 8 |
| effective_batch_size | 16 |
| lora_r | 8 |
| lora_alpha | 16 |
| lora_dropout | 0.05 |
| learning_rate | 0.0002 |
| epochs | 3 |
| estimated_vram_gb | ~10-13 of 16 GB |
| estimated_training_time_min | ~20-40 min on P100 for 3 epochs at seq 1024, bs 2 x accum 8 |

Rationale: 677 total examples, 17.1% with FreeCAD code, 17.1% with real geometry validation; 489 high-difficulty (L5+)
